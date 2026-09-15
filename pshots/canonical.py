"""canonical.py — one byte sequence per value, so a hash names content.

FIRST-PARTY MODULE (Pshots P0). docs/pshots/EDITPLAN_V1.md §3.

An EditPlan's hash is the name of the render it describes. Two encoders that
disagree about key order, whitespace or how a number is spelled would give one
plan two names, and "is this the render we already have?" would get a wrong
answer. So the encoding is pinned here, and nowhere else:

* UTF-8, keys sorted, separators "," and ":", no whitespace;
* integers only. A float anywhere is refused: its spelling is an
  implementation detail, and its value is rarely the number that was meant.
  Times are integer samples, frames or microseconds instead;
* integers within +/-(2**53 - 1), so JavaScript reads the number Python wrote;
* strings must already be NFC. Normalising here would make two different
  documents hash alike; refusing makes the builder normalise on the way in;
* no NaN or Infinity, and no duplicate keys when parsing.
"""

import hashlib
import json
import unicodedata

MAX_SAFE_INTEGER = 2 ** 53 - 1


class CanonicalError(ValueError):
    """A value canonical JSON cannot carry. `code` is a validation problem code."""

    def __init__(self, code: str, path: str, message: str):
        super().__init__(f"{path}: {message}")
        self.code = code
        self.path = path
        self.message = message


def check_canonical(value, path: str = "$") -> None:
    """Raise CanonicalError for the first value, in document order, that
    canonical JSON cannot carry. Iterative, so a hostile nesting depth cannot
    turn a validation question into a RecursionError."""
    stack = [(value, path)]
    while stack:
        item, where = stack.pop()
        if item is None or isinstance(item, bool):
            continue
        if isinstance(item, int):
            if abs(item) > MAX_SAFE_INTEGER:
                raise CanonicalError("plan.not_canonical", where,
                                     "integer is outside the JSON-safe range")
            continue
        if isinstance(item, float):
            raise CanonicalError("plan.float_forbidden", where,
                                 "floating-point numbers are not allowed")
        if isinstance(item, str):
            if unicodedata.normalize("NFC", item) != item:
                raise CanonicalError("plan.not_canonical", where,
                                     "string is not NFC-normalised")
            continue
        if isinstance(item, (list, tuple)):
            for index in range(len(item) - 1, -1, -1):
                stack.append((item[index], f"{where}[{index}]"))
            continue
        if isinstance(item, dict):
            for key in item:
                if not isinstance(key, str):
                    raise CanonicalError("plan.not_canonical", where,
                                         "object keys must be strings")
                if unicodedata.normalize("NFC", key) != key:
                    raise CanonicalError("plan.not_canonical", where,
                                         "object key is not NFC-normalised")
            for key in sorted(item, reverse=True):
                stack.append((item[key], f"{where}.{key}"))
            continue
        raise CanonicalError("plan.wrong_type", where,
                             f"{type(item).__name__} is not a JSON value")


def canonical_json(value) -> bytes:
    """The canonical UTF-8 encoding of a JSON value."""
    check_canonical(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def canonical_sha256(value) -> str:
    """Lowercase hex sha256 of the canonical encoding."""
    return hashlib.sha256(canonical_json(value)).hexdigest()


def _refuse_float(text):
    raise CanonicalError("plan.float_forbidden", "$",
                         f"number {text} is not an integer")


def _refuse_constant(text):
    raise CanonicalError("plan.float_forbidden", "$", f"{text} is not allowed")


def _unique_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise CanonicalError("plan.not_canonical", "$",
                                 f"duplicate key {key!r}")
        seen[key] = value
    return seen


def parse_canonical_json(data):
    """Parse stored JSON under the same rules it was written with."""
    if isinstance(data, (bytes, bytearray)):
        data = bytes(data).decode("utf-8")
    value = json.loads(data, parse_float=_refuse_float,
                       parse_constant=_refuse_constant,
                       object_pairs_hook=_unique_keys)
    check_canonical(value)
    return value
