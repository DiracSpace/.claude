"""Source-scanning helpers shared by the fix-*.py scripts that edit C# text.

They work on a *code mask* -- one flag per character, 0 inside a comment, string or
character literal -- so a brace, parenthesis or keyword in a string never counts.
"""


class Skip(Exception):
    """A site a script will not edit. The message is the reason."""


def _string_start(text, i):
    """Index of the opening quote of the string literal whose prefix starts at `i`,
    or None when `i` does not start one (an `@identifier`, say)."""
    j = i
    while j < len(text) and text[j] in "$@":
        j += 1
    return j if j < len(text) and text[j] == '"' else None


def _char_end(text, i):
    """Index just past the character literal starting at `i`."""
    k = i + 1
    while k < len(text) and text[k] != "'" and text[k] != "\n":
        k += 2 if text[k] == "\\" else 1
    return min(k + 1, len(text))


def _string_end(text, i):
    """Index just past the string literal whose prefix starts at `i`.

    Interpolation holes are walked, so a string literal nested in a hole, as in
    `$"{(a ? "x" : "y")}"`, does not end the outer string early."""
    n = len(text)
    j = _string_start(text, i)
    prefix = text[i:j]
    verbatim, interpolated = "@" in prefix, "$" in prefix
    quotes = 1
    while j + quotes < n and text[j + quotes] == '"':
        quotes += 1
    if quotes >= 3:  # raw string literal: ends at a run of the same length
        end = text.find('"' * quotes, j + quotes)
        return n if end < 0 else end + quotes
    k = j + 1
    depth = 0
    while k < n:
        c = text[k]
        nxt = text[k + 1] if k + 1 < n else ""
        if depth > 0:  # inside an interpolation hole: code, with nested literals
            if c == "'":
                k = _char_end(text, k)
            elif c in '$@"' and _string_start(text, k) is not None:
                k = _string_end(text, k)
            else:
                depth += (c == "{") - (c == "}")
                k += 1
        elif interpolated and c == "{":
            if nxt == "{":
                k += 2
            else:
                depth = 1
                k += 1
        elif interpolated and c == "}" and nxt == "}":
            k += 2
        elif verbatim and c == '"' and nxt == '"':
            k += 2
        elif not verbatim and c == "\\":
            k += 2
        elif c == '"':
            return k + 1
        elif c == "\n" and not verbatim:
            return k
        else:
            k += 1
    return n


def code_mask(text, comments=None):
    """A bytearray the length of `text`: 1 where the character is code, 0 inside a
    comment, string or character literal. An interpolated string counts as a string
    throughout, its holes included.

    When `comments` is a list, each comment's (start, end) span is appended to it."""
    mask = bytearray(b"\x01") * len(text)
    n = len(text)
    i = 0

    def blank(start, end):
        for k in range(start, min(end, n)):
            mask[k] = 0

    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            end = text.find("\n", i)
            end = n if end < 0 else end
            blank(i, end)
            if comments is not None:
                comments.append((i, end))
            i = end
        elif c == "/" and nxt == "*":
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            blank(i, end)
            if comments is not None:
                comments.append((i, end))
            i = end
        elif c in "$@\"" and _string_start(text, i) is not None:
            end = _string_end(text, i)
            blank(i, end)
            i = end
        elif c == "'":
            end = _char_end(text, i)
            blank(i, end)
            i = end
        else:
            i += 1
    return mask


def find_open_paren(text, mask, pos):
    """Index of the `(` that opens the parameter list containing `pos`, or None."""
    depth = 0
    for i in range(pos - 1, -1, -1):
        if not mask[i]:
            continue
        c = text[i]
        if c == ")":
            depth += 1
        elif c == "(":
            if depth == 0:
                return i
            depth -= 1
        elif c in "{};" and depth == 0:
            return None
    return None


def find_body(text, mask, open_idx):
    """(kind, body_start, end) of the declaration whose parameter list opens at
    `open_idx`: kind is "block" or "expression", `end` is just past the body.
    Raises Skip when the member has none."""
    n = len(text)
    depth = 0
    i = open_idx
    while i < n:  # the parameter list itself
        if mask[i]:
            if text[i] == "(":
                depth += 1
            elif text[i] == ")":
                depth -= 1
                if depth == 0:
                    i += 1
                    break
        i += 1
    depth = 0
    while i < n:  # up to the body: skip `: base(...)` and `where T : new()`
        if mask[i]:
            c = text[i]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            elif depth == 0 and c == ";":
                raise Skip("the member has no body (interface, abstract, extern or partial)")
            elif depth == 0 and c == "{":
                return "block", i, _match_brace(text, mask, i)
            elif depth == 0 and c == "=" and text[i + 1:i + 2] == ">":
                return "expression", i, _expression_end(text, mask, i + 2)
        i += 1
    raise Skip("could not find the end of the member")


def _match_brace(text, mask, start):
    depth = 0
    for i in range(start, len(text)):
        if mask[i]:
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    return i + 1
    raise Skip("unbalanced braces after the parameter list")


def _expression_end(text, mask, start):
    depth = 0
    for i in range(start, len(text)):
        if mask[i]:
            c = text[i]
            if c in "({[":
                depth += 1
            elif c in ")}]":
                depth -= 1
            elif c == ";" and depth == 0:
                return i + 1
    raise Skip("unterminated expression body")


def header_start(text, mask, open_idx):
    """Start of the declaration header: just past the previous `;`, `{` or `}`."""
    for i in range(open_idx - 1, -1, -1):
        if mask[i] and text[i] in ";{}":
            return i + 1
    return 0
