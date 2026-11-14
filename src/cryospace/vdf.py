"""Parser for Valve's KeyValues text format (``.vdf`` / ``.acf`` files).

Steam stores library folders, app manifests and per-user config in this format.
Keys are case-insensitive in Steam, so lookups go through :func:`get`.
"""

from __future__ import annotations

from collections.abc import Iterator

VdfDict = dict[str, "str | VdfDict"]

_ESCAPES = {"\\": "\\", '"': '"', "n": "\n", "t": "\t"}


class VdfError(ValueError):
    """Raised when the text is not well-formed KeyValues."""


def _tokens(text: str) -> Iterator[tuple[str, bool]]:
    """Yield ``(token, is_string)``; braces are yielded as non-string tokens."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif c == "/" and text.startswith("//", i):
            nl = text.find("\n", i)
            i = n if nl < 0 else nl + 1
        elif c in "{}":
            yield c, False
            i += 1
        elif c == '"':
            i += 1
            out: list[str] = []
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    out.append(_ESCAPES.get(nxt, "\\" + nxt))
                    i += 2
                else:
                    out.append(text[i])
                    i += 1
            if i >= n:
                raise VdfError("unterminated string")
            i += 1
            yield "".join(out), True
        elif c == "[":
            # Platform conditional such as [$WIN32]; Steam's own files rarely use them.
            end = text.find("]", i)
            i = n if end < 0 else end + 1
        else:
            start = i
            while i < n and not text[i].isspace() and text[i] not in '{}"':
                i += 1
            yield text[start:i], True


def parse(text: str) -> VdfDict:
    """Parse KeyValues text into nested dicts. Duplicate keys: last wins."""
    root: VdfDict = {}
    stack: list[VdfDict] = [root]
    pending_key: str | None = None
    for tok, is_string in _tokens(text):
        if is_string:
            if pending_key is None:
                pending_key = tok
            else:
                stack[-1][pending_key] = tok
                pending_key = None
        elif tok == "{":
            if pending_key is None:
                raise VdfError("block without a key")
            child: VdfDict = {}
            stack[-1][pending_key] = child
            stack.append(child)
            pending_key = None
        else:  # "}"
            if len(stack) == 1:
                raise VdfError("unexpected '}'")
            stack.pop()
    if len(stack) != 1:
        raise VdfError("unbalanced braces")
    return root


def get(node: str | VdfDict | None, *keys: str) -> str | VdfDict | None:
    """Follow ``keys`` case-insensitively; ``None`` if any step is missing."""
    for key in keys:
        if not isinstance(node, dict):
            return None
        if key in node:
            node = node[key]
            continue
        lowered = key.lower()
        node = next((v for k, v in node.items() if k.lower() == lowered), None)
    return node


def get_str(node: str | VdfDict | None, *keys: str) -> str | None:
    """Like :func:`get` but only returns string leaves."""
    value = get(node, *keys)
    return value if isinstance(value, str) else None


def get_dict(node: str | VdfDict | None, *keys: str) -> VdfDict:
    """Like :func:`get` but returns an empty dict for anything that isn't a block."""
    value = get(node, *keys)
    return value if isinstance(value, dict) else {}
