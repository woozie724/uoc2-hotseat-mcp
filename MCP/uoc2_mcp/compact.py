"""Optional, lossless columnar encoding for high-volume MCP list data.

This is a wire/presentation optimisation only.  It never removes fields,
reorders rows, deduplicates records or changes an action object.  The bridge
still performs its normal native validation; callers can decode a table back
to the exact original list of dicts before selecting an action.
"""

from __future__ import annotations

import json
from itertools import groupby
from typing import Any


TABLE_FORMAT = "uoc2.table.v1"
TABLE_KEY = "__uoc2_table__"
COMPACT_META_KEY = "_compact"
COMPACT_NOTE = (
    "Lossless tables: each blocks[] entry has either plain=[row,...] or "
    "shared={fixed fields}, columns=[...], rows=[[values in column order],...]. "
    "Rebuild a table row as {**shared, **dict(zip(columns,row))}; blocks stay in order. "
    "Fields, duplicates, nulls and row order are unchanged. Original detailed JSON is "
    "available by omitting compact=true."
)


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=False)


def _same(left: Any, right: Any) -> bool:
    # A strict JSON comparison distinguishes true/1 and preserves null values.
    return _dump(left) == _dump(right)


def pack_rows(items: Any) -> Any:
    """Encode a list of dict rows only if the result is shorter on the wire."""
    if (
        not isinstance(items, list)
        or not items
        or not all(isinstance(row, dict) for row in items)
    ):
        return items
    blocks: list[dict[str, Any]] = []
    for keys, grouped in groupby(items, key=tuple):
        rows = list(grouped)
        fixed = {
            key: rows[0][key]
            for key in keys
            if all(_same(row[key], rows[0][key]) for row in rows)
        }
        columns = [key for key in keys if key not in fixed]
        table = {
            "shared": fixed,
            "columns": columns,
            "rows": [[row[key] for key in columns] for row in rows],
        }
        blocks.append(table if len(_dump(table)) < len(_dump(rows)) else {"plain": rows})
    candidate = {TABLE_KEY: TABLE_FORMAT, "blocks": blocks}
    return candidate if len(_dump(candidate)) < len(_dump(items)) else items


def unpack_rows(value: Any) -> Any:
    """Inverse of pack_rows; returns the original list (or non-table input)."""
    if not isinstance(value, dict) or value.get(TABLE_KEY) != TABLE_FORMAT:
        return value
    blocks = value.get("blocks")
    if not isinstance(blocks, list):
        raise ValueError("compact table blocks must be a list")
    result: list[Any] = []
    for block in blocks:
        if not isinstance(block, dict):
            raise ValueError("compact table block must be an object")
        if "plain" in block:
            plain = block["plain"]
            if not isinstance(plain, list):
                raise ValueError("compact plain block must contain a list")
            result.extend(plain)
            continue
        shared = block.get("shared")
        columns = block.get("columns")
        rows = block.get("rows")
        if not isinstance(shared, dict) or not isinstance(columns, list) or not isinstance(rows, list):
            raise ValueError("compact column block requires shared, columns and rows")
        for values in rows:
            if not isinstance(values, list) or len(values) != len(columns):
                raise ValueError("compact row width does not match columns")
            result.append({**shared, **dict(zip(columns, values, strict=True))})
    return result


def compact_data(data: Any) -> Any:
    """Encode top-level list fields (and strategic options group lists)."""
    if not isinstance(data, dict):
        return data
    result = dict(data)
    for key, value in data.items():
        if isinstance(value, list):
            result[key] = pack_rows(value)
        elif key == "options" and isinstance(value, dict):
            result[key] = {
                group: pack_rows(rows) if isinstance(rows, list) else rows
                for group, rows in value.items()
            }
    result[COMPACT_META_KEY] = {
        "format": TABLE_FORMAT,
        "lossless": True,
    }
    # Tiny shortlists can save a handful of bytes but tokenize worse because
    # of table headers.  Require a material 10% wire saving; otherwise return
    # the original detailed JSON so compact=true never inflates short replies.
    original_length = len(_dump(data))
    if len(_dump(result)) > int(original_length * 0.90):
        return data
    return result


def decode_data(data: Any) -> Any:
    """Decode compact_data output back to its canonical JSON-equivalent form."""
    if not isinstance(data, dict):
        return data
    result: dict[str, Any] = {}
    for key, value in data.items():
        if key == COMPACT_META_KEY:
            continue
        if isinstance(value, list):
            result[key] = unpack_rows(value)
        elif isinstance(value, dict) and value.get(TABLE_KEY) == TABLE_FORMAT:
            result[key] = unpack_rows(value)
        elif key == "options" and isinstance(value, dict):
            result[key] = {
                group: unpack_rows(rows) if isinstance(rows, dict) else rows
                for group, rows in value.items()
            }
        else:
            result[key] = value
    return result
