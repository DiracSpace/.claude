"""The `postgres` kind: the tier gate for SQL, and the read through the driver."""

import importlib
import re
from collections.abc import Callable, Sequence
from typing import Any

from model import MAX_ROWS, Environment, RefusedError, Target
from output import fit, hint

STATEMENT_TIMEOUT_MS = 30_000
# Statements a nonprod --write may never run: schema changes, permission changes, mass removal, and anything that
# runs code the statement text does not show (a DO block's body, a procedure, a prepared statement).
FORBIDDEN_WRITE_WORDS = re.compile(
    r"\b(delete|truncate|drop|alter|create|grant|revoke|copy|merge|vacuum|reindex|cluster|comment|security"
    r"|do(?!\s+(?:nothing|update)\b)|call|execute|prepare|lock|refresh|reassign|import)\b",
    re.IGNORECASE,
)

SQL_TOKEN = re.compile(
    r"""(?P<line>--[^\n]*)"""
    r"""|(?P<block>/\*)"""
    r"""|(?P<escape>[Ee]'(?:[^'\\]|\\.|'')*'?)"""
    r"""|(?P<string>'(?:[^']|'')*'?)"""
    r"""|(?P<identifier>"(?:[^"]|"")*"?)"""
    r"""|(?P<dollar>\$(?:[A-Za-z_][A-Za-z_0-9]*)?\$)""",
    re.DOTALL,
)


def strip_sql(sql: str) -> str:
    """The SQL without comments, string literals and quoted identifiers, so a keyword or `;` inside them is not
    mistaken for code. One left-to-right pass: whichever opens first wins, so `'--'` is a string, not a comment.

    Block comments nest, as in Postgres. An unterminated comment or literal swallows the rest, as Postgres would
    refuse it anyway.
    """
    out: list[str] = []
    position: int = 0
    while (match := SQL_TOKEN.search(sql, position)) is not None:
        out.append(sql[position : match.start()])
        kind: str | None = match.lastgroup
        end: int = match.end()
        if kind == "block":
            depth: int = 1
            while depth and end < len(sql):
                if sql.startswith("/*", end):
                    depth, end = depth + 1, end + 2
                elif sql.startswith("*/", end):
                    depth, end = depth - 1, end + 2
                else:
                    end += 1
            out.append(" ")
        elif kind == "dollar":
            closing: int = sql.find(match.group(), end)
            end = len(sql) if closing < 0 else closing + len(match.group())
            out.append("''")
        elif kind == "line":
            out.append(" ")
        else:
            out.append('""' if kind == "identifier" else "''")
        position = end
    out.append(sql[position:])
    return "".join(out)


def statements_of(sql: str) -> list[str]:
    """The SQL's statements, stripped of comments and literals, without empty ones."""
    return [statement.strip() for statement in strip_sql(sql).split(";") if statement.strip()]


def gate(environment: Environment, sql: str, *, approved: bool, write: bool) -> bool:
    """Whether the session is read-only. Raises RefusedError when the tier forbids the call.

    Exactly one statement is allowed: several in one call could COMMIT the read-only transaction and BEGIN READ WRITE.
    """
    statements: list[str] = statements_of(sql)
    if len(statements) != 1:
        raise RefusedError("send exactly one SQL statement per query")
    statement: str = statements[0]
    if environment.tier == "production":
        if write:
            raise RefusedError(f"{environment.world}/{environment.name} is production: writes are never allowed")
        if not approved:
            raise RefusedError(
                f"{environment.world}/{environment.name} is production: ask the user once this session, naming it,"
                " then pass --approved"
            )
    if not write:
        # One statement inside a READ ONLY transaction cannot leave it: a COMMIT or SET would only take effect after
        # the statement, and the connection closes then.
        return True
    if environment.tier == "nonprod":
        refuse_destructive(environment, statement)
    return False


def refuse_destructive(environment: Environment, statement: str) -> None:
    label: str = f"{environment.world}/{environment.name}"
    found: re.Match[str] | None = FORBIDDEN_WRITE_WORDS.search(statement)
    if found:
        raise RefusedError(f"{label} allows only non-destructive writes; refused because of {found.group(1).upper()}")
    # An UPDATE with no WHERE rewrites every row: destructive in effect, though it deletes nothing.
    # An upsert's ON CONFLICT DO UPDATE touches only the conflicting row, so it is not that UPDATE.
    plain: str = re.sub(r"\bdo\s+update\b", " ", statement, flags=re.IGNORECASE)
    if re.search(r"\bupdate\b", plain, re.IGNORECASE) and not re.search(r"\bwhere\b", plain, re.IGNORECASE):
        raise RefusedError(f"{label} allows only non-destructive writes; refused an UPDATE without WHERE")


def run_postgres(
    *, host: str, port: int, target: Target, password: str, sql: str, read_only: bool, connect: Callable[..., Any]
) -> dict[str, Any]:
    options: str = f"-c statement_timeout={STATEMENT_TIMEOUT_MS}"
    if read_only:
        options += " -c default_transaction_read_only=on"
    with connect(
        host=host,
        port=port,
        dbname=target.database,
        user=target.user,
        password=password,
        options=options,
        connect_timeout=15,
        application_name="remote-env",
    ) as connection:
        connection.read_only = read_only
        with connection.cursor() as cursor:
            cursor.execute(sql)
            if cursor.description is None:
                result: dict[str, Any] = {"columns": [], "rows": [], "row_count": cursor.rowcount, "truncated": False}
            else:
                columns: list[str] = [column.name for column in cursor.description]
                fetched: list[Sequence[Any]] = cursor.fetchmany(MAX_ROWS + 1)
                found: list[dict[str, Any]] = [dict(zip(columns, row, strict=True)) for row in fetched[:MAX_ROWS]]
                rows: list[dict[str, Any]] = fit(found)
                result = {
                    "columns": columns,
                    "rows": rows,
                    "row_count": len(rows),
                    "truncated": len(rows) < len(fetched),
                }
                if len(rows) < len(found):
                    advice: str = "select fewer columns, shorten long ones with left(), or aggregate"
                    result["hint"] = hint(len(rows), len(found), advice)
        if not read_only:
            connection.commit()
    return result


def postgres_connect() -> Callable[..., Any]:
    # Imported only here, so list, check and the tests run without the driver installed.
    return importlib.import_module("psycopg").connect
