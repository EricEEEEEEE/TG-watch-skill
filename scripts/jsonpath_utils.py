"""Canonical, unambiguous JSONPath helpers for source-bound visual evidence.

The supported subset is deliberately small: root ``$``, identifier keys via
dot notation, arbitrary string keys via JSON-quoted bracket notation, and
non-negative list indices. Every accepted path has exactly one canonical
serialization so keys containing dots, brackets, quotes, backslashes, spaces,
or the empty string cannot collide with structural paths.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Mapping, Tuple, Union


JsonPathToken = Union[str, int]
_SAFE_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*\Z")


def canonical_source_value(value: Any) -> str:
    """Serialize one source value identically in inspector and validator."""

    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("source values must not contain non-finite numbers")
    if isinstance(value, (Mapping, list)):
        try:
            return json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("source value must be strict JSON") from exc
    return str(value)


def canonical_source_json(value: Any) -> str:
    """Serialize a strict JSON value while preserving its JSON type."""

    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("source value must be strict JSON") from exc


def append_key(path: str, key: str) -> str:
    if not isinstance(key, str):
        raise TypeError("JSON object keys must be strings")
    if _SAFE_KEY_RE.fullmatch(key):
        return path + "." + key
    return path + "[" + json.dumps(key, ensure_ascii=False) + "]"


def append_index(path: str, index: int) -> str:
    if not isinstance(index, int) or isinstance(index, bool) or index < 0:
        raise ValueError("JSONPath index must be a non-negative integer")
    return "%s[%d]" % (path, index)


def encode_jsonpath(tokens: Tuple[JsonPathToken, ...]) -> str:
    path = "$"
    for token in tokens:
        path = (
            append_index(path, token)
            if isinstance(token, int)
            else append_key(path, token)
        )
    return path


def parse_jsonpath(path: str, *, require_canonical: bool = True) -> Tuple[JsonPathToken, ...]:
    if not isinstance(path, str) or not path:
        raise ValueError("JSONPath must be a non-empty string")
    if path == "$":
        return ()
    if not path.startswith("$"):
        raise ValueError("JSONPath must start at root $")

    tokens = []
    offset = 1
    decoder = json.JSONDecoder()
    while offset < len(path):
        marker = path[offset]
        if marker == ".":
            match = re.match(r"[A-Za-z_][A-Za-z0-9_-]*", path[offset + 1 :])
            if match is None:
                raise ValueError("unsupported JSONPath syntax %s" % path)
            token = match.group(0)
            tokens.append(token)
            offset += 1 + len(token)
            continue
        if marker != "[":
            raise ValueError("unsupported JSONPath syntax %s" % path)
        body = path[offset + 1 :]
        index_match = re.match(r"(0|[1-9][0-9]*)\]", body)
        if index_match is not None:
            tokens.append(int(index_match.group(1)))
            offset += 1 + index_match.end()
            continue
        if not body.startswith('"'):
            raise ValueError("unsupported JSONPath syntax %s" % path)
        try:
            decoded, consumed = decoder.raw_decode(body)
        except json.JSONDecodeError as exc:
            raise ValueError("unsupported JSONPath syntax %s" % path) from exc
        close = offset + 1 + consumed
        if (
            not isinstance(decoded, str)
            or close >= len(path)
            or path[close] != "]"
        ):
            raise ValueError("unsupported JSONPath syntax %s" % path)
        tokens.append(decoded)
        offset = close + 1

    result = tuple(tokens)
    if require_canonical and encode_jsonpath(result) != path:
        raise ValueError("JSONPath is not canonical: %s" % path)
    return result


def canonicalize_legacy_jsonpath(path: str) -> str:
    """Migrate the unambiguous subset accepted by VisualSpec 1.0.

    Legacy dot segments could contain non-ASCII or spaces, and quoted bracket
    keys could use single quotes. Dots still retain their historical meaning
    as structural separators; literal dotted keys must already be bracketed.
    """

    try:
        return encode_jsonpath(parse_jsonpath(path))
    except (TypeError, ValueError):
        pass
    if not isinstance(path, str) or not path.startswith("$"):
        raise ValueError("legacy JSONPath must start at root $")
    if path == "$":
        return path

    tokens = []
    offset = 1
    while offset < len(path):
        marker = path[offset]
        if marker == ".":
            end = offset + 1
            while end < len(path) and path[end] not in ".[":
                end += 1
            token = path[offset + 1 : end]
            if not token:
                raise ValueError("legacy JSONPath contains an empty dot segment")
            tokens.append(token)
            offset = end
            continue
        if marker != "[":
            raise ValueError("unsupported legacy JSONPath syntax %s" % path)
        start = offset + 1
        if start < len(path) and path[start] in ("'", '"'):
            quote = path[start]
            quote_end = path.find(quote, start + 1)
            if (
                quote_end < 0
                or quote_end + 1 >= len(path)
                or path[quote_end + 1] != "]"
            ):
                raise ValueError("unsupported legacy JSONPath syntax %s" % path)
            token = path[start + 1 : quote_end]
            if not token:
                raise ValueError("legacy quoted JSONPath key must not be empty")
            tokens.append(token)
            close = quote_end + 1
        else:
            close = path.find("]", start)
            if close < 0:
                raise ValueError("unsupported legacy JSONPath syntax %s" % path)
            body = path[start:close]
            if not re.fullmatch(r"[0-9]+", body):
                raise ValueError("unsupported legacy JSONPath syntax %s" % path)
            tokens.append(int(body))
        offset = close + 1
    return encode_jsonpath(tuple(tokens))


def resolve_jsonpath(payload: Any, path: str) -> Any:
    current = payload
    for token in parse_jsonpath(path):
        if isinstance(token, int):
            if (
                isinstance(current, (str, bytes))
                or not isinstance(current, list)
                or token >= len(current)
            ):
                raise KeyError("JSONPath does not resolve: %s" % path)
            current = current[token]
        else:
            if not isinstance(current, Mapping) or token not in current:
                raise KeyError("JSONPath does not resolve: %s" % path)
            current = current[token]
    return current


def is_canonical_jsonpath(path: str, *, allow_root: bool = True) -> bool:
    try:
        tokens = parse_jsonpath(path)
    except (TypeError, ValueError):
        return False
    return allow_root or bool(tokens)


def jsonpath_ancestry_overlaps(
    left: str,
    right: str,
    *,
    allow_root: bool = False,
) -> bool:
    """Return true when either canonical path is an ancestor of the other.

    Motion provenance uses this relation in both generated and deterministic
    pipelines: a renderer/claim may bind the whole state collection, one exact
    state, or a factual member inside that state. Sibling paths never overlap.
    Root ownership is rejected by default because ``$`` is too broad to prove
    that a particular visual state was actually consumed.
    """

    left_tokens = parse_jsonpath(left)
    right_tokens = parse_jsonpath(right)
    if not allow_root and (not left_tokens or not right_tokens):
        return False
    shared = min(len(left_tokens), len(right_tokens))
    return left_tokens[:shared] == right_tokens[:shared]
