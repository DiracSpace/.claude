"""Builders for the tests: a synthetic outbox with a planted, known error, in every dump format, and a BSON encoder.

Nothing here reads real data. The planted error mirrors a real incident: a bulk job deactivates every user of one tenant
within a second, nobody reactivates them, and one user is later re-assigned by hand and still stays inactive.

Expected answers, which the tests assert:
  USERS                50 users are deactivated, all inside one second of one minute
  later re-add         1 of them (TARGET_USER) later gets an organization-added event
  reactivation         0 users raise UserTenantStatusActivatedEvent, unless `reactivate=True`
"""
import csv
import datetime
import json
import struct
import sys
import uuid
from typing import Any

sys.dont_write_bytecode = True  # keep the skill directory unchanged

UTC = datetime.timezone.utc
USERS = 50
TENANT = "52c0ffee0000000000000000000000aa"
BULK_START = datetime.datetime(2026, 10, 26, 21, 36, 20, tzinfo=UTC)
READD_AT = datetime.datetime(2026, 10, 29, 23, 12, 18, tzinfo=UTC)
TARGET_USER = uuid.UUID(int=1)

DEACTIVATED = "UserTenantStatusDeActivatedEvent"
ACTIVATED = "UserTenantStatusActivatedEvent"
REMOVED = "UserEducationOrganizationRemovedBulkWithStaffClassificationsEvent"
ADDED = "UserEducationOrganizationAddedWithStaffClassificationsEvent"
UPDATED = "UserUpdatedEvent"
LOGGED_IN = "UserLoggedInEvent"


def iso(moment: datetime.datetime) -> str:
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{moment.microsecond // 1000:03d}Z"


def _hex(number: int, salt: int = 0) -> str:
    return uuid.UUID(int=(salt << 64) + number).hex


def _event(shape: str, name: str, aggregate: str, correlation: str, when: datetime.datetime, payload: dict[str, Any], key: str) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False)
    if shape == "identity":
        return {
            "_id": key,
            "CorrelationId": correlation,
            "Headers": {"aggregateId": aggregate, "destination": "edgraph.identity-svc-outbox", "eventname": name},
            "MessageType": f"EdGraph.Services.Identity.Application.Events.User.{name}, EdGraph.Services.Identity.Application",
            "SerializedMessage": body,
            "SentAt": when,
            "ProcessedAt": when,
        }
    return {"_id": key, "eventName": name, "aggregateId": aggregate, "correlationId": correlation, "occurredAt": when, "serializedMessage": body}


def planted_outbox(shape: str = "identity", reactivate: bool = False) -> list[dict[str, Any]]:
    """The documents of one outbox collection, in time order. `shape` is `identity` (PascalCase, Headers) or `camel`."""
    docs: list[dict[str, Any]] = []
    counter = 0

    def add(name: str, aggregate: str, when: datetime.datetime, payload: dict[str, Any]) -> None:
        nonlocal counter
        counter += 1
        docs.append(_event(shape, name, aggregate, _hex(counter, 7), when, payload, _hex(counter, 9)))

    for index in range(USERS):
        user = uuid.UUID(int=index + 1)
        step = datetime.timedelta(milliseconds=index * 10)
        add(REMOVED, _hex(index + 1, 3), BULK_START - datetime.timedelta(seconds=20) + step, {"id": str(uuid.UUID(int=(3 << 64) + index + 1)), "userId": str(user), "tenantId": TENANT})
        add(DEACTIVATED, user.hex, BULK_START + step, {"id": str(user), "status": "inactive", "tenantId": TENANT})
    for hour in range(15):  # background traffic, nowhere near a burst
        add(LOGGED_IN, _hex(1000 + hour), BULK_START - datetime.timedelta(hours=hour + 1), {"id": str(uuid.UUID(int=1000 + hour)), "tenantId": TENANT})
    if reactivate:
        for index in range(USERS):
            user = uuid.UUID(int=index + 1)
            add(ACTIVATED, user.hex, BULK_START + datetime.timedelta(days=1, milliseconds=index * 300000), {"id": str(user), "status": "active", "tenantId": TENANT})
    add(ADDED, _hex(99, 3), READD_AT, {"id": str(uuid.UUID(int=(3 << 64) + 99)), "userId": str(TARGET_USER), "tenantId": TENANT, "organization": "Similar Bullock ES"})
    add(UPDATED, TARGET_USER.hex, READD_AT + datetime.timedelta(milliseconds=24), {"id": str(TARGET_USER), "firstName": "JOSÉ", "tenants": [{"tenantId": TENANT, "status": "inactive"}]})
    docs.sort(key=lambda d: d.get("SentAt") or d["occurredAt"])
    return docs


def _json_safe(value: Any) -> Any:
    if isinstance(value, datetime.datetime):
        return {"$date": iso(value)}
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    return value


def write_json(docs: list[dict[str, Any]], path: str) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump([_json_safe(d) for d in docs], handle, ensure_ascii=False)


def write_jsonl(docs: list[dict[str, Any]], path: str) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        for doc in docs:
            handle.write(json.dumps(_json_safe(doc), ensure_ascii=False) + "\n")


def write_txt(docs: list[dict[str, Any]], path: str) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("# saved bsondump output, one document per line\n")
        for doc in docs:
            handle.write(json.dumps(_json_safe(doc), ensure_ascii=False) + "\n")


def write_csv(docs: list[dict[str, Any]], path: str) -> None:
    """A Compass-style export: nested fields become dotted columns, dates become ISO text."""
    rows = []
    for doc in docs:
        row: dict[str, str] = {}
        for key, value in doc.items():
            if isinstance(value, dict):
                row.update({f"{key}.{inner}": str(item) for inner, item in value.items()})
            elif isinstance(value, datetime.datetime):
                row[key] = iso(value)
            else:
                row[key] = str(value)
        rows.append(row)
    columns = sorted({column for row in rows for column in row})
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def _cstring(text: str) -> bytes:
    return text.encode("utf-8") + b"\x00"


def _element(name: str, value: Any) -> bytes:
    if isinstance(value, bool):
        kind, body = 0x08, b"\x01" if value else b"\x00"
    elif value is None:
        kind, body = 0x0A, b""
    elif isinstance(value, int):
        kind, body = (0x10, struct.pack("<i", value)) if -(2**31) <= value < 2**31 else (0x12, struct.pack("<q", value))
    elif isinstance(value, float):
        kind, body = 0x01, struct.pack("<d", value)
    elif isinstance(value, str):
        data = value.encode("utf-8")
        kind, body = 0x02, struct.pack("<i", len(data) + 1) + data + b"\x00"
    elif isinstance(value, datetime.datetime):
        kind, body = 0x09, struct.pack("<q", (value - datetime.datetime(1970, 1, 1, tzinfo=UTC)) // datetime.timedelta(milliseconds=1))
    elif isinstance(value, uuid.UUID):
        kind, body = 0x05, struct.pack("<i", 16) + b"\x04" + value.bytes
    elif isinstance(value, dict):
        kind, body = 0x03, bson_document(value)
    elif isinstance(value, list):
        kind, body = 0x04, bson_document({str(i): item for i, item in enumerate(value)})
    else:
        raise TypeError(f"cannot encode {type(value).__name__}")
    return bytes([kind]) + _cstring(name) + body


def bson_document(doc: dict[str, Any]) -> bytes:
    elements = b"".join(_element(key, value) for key, value in doc.items())
    return struct.pack("<i", len(elements) + 5) + elements + b"\x00"


def write_bson(docs: list[dict[str, Any]], path: str) -> None:
    with open(path, "wb") as handle:
        for doc in docs:
            handle.write(bson_document(doc))


WRITERS = {
    "json": ("edgraph.identity-svc-outbox.json", write_json),
    "jsonl": ("edgraph.identity-svc-outbox.jsonl", write_jsonl),
    "csv": ("edgraph.identity-svc-outbox.csv", write_csv),
    "txt": ("edgraph.identity-svc-outbox.txt", write_txt),
    "bson": ("identity-svc-outbox.bson", write_bson),
}
