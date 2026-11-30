"""A small, strict subset of OData v4 query semantics over in-memory rows.

Supported: ``$filter`` (eq ne gt ge lt le, ``and``, ``contains()``), ``$select``,
``$orderby``, ``$top``, ``$skip``, ``$count``, entity keys (single + composite) and
server-driven paging via ``@odata.nextLink``.
"""

from __future__ import annotations

import operator
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from ..sap_api import SERVICES, Row


class ODataError(Exception):
    def __init__(self, status: int, code: str, message: str, target: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.target = target


# ------------------------------------------------------------------------- $filter
_LITERAL = r"'(?:[^']|'')*'|-?\d+(?:\.\d+)?|true|false|null"
_COMPARISON = re.compile(rf"^\s*(\w+)\s+(eq|ne|gt|ge|lt|le)\s+({_LITERAL})\s*$", re.I)
_CONTAINS = re.compile(rf"^\s*contains\(\s*(\w+)\s*,\s*({_LITERAL})\s*\)\s*$", re.I)


def _literal(raw: str) -> Any:
    if raw.startswith("'"):
        return raw[1:-1].replace("''", "'")
    if raw.lower() in {"true", "false"}:
        return raw.lower() == "true"
    if raw.lower() == "null":
        return None
    return float(raw) if "." in raw else int(raw)


def _split_and(expr: str) -> list[str]:
    """Split on `` and `` outside of quoted strings."""
    parts: list[str] = []
    buf: list[str] = []
    in_str, i = False, 0
    while i < len(expr):
        ch = expr[i]
        if ch == "'":
            in_str = not in_str
        if not in_str and expr[i : i + 5].lower() == " and ":
            parts.append("".join(buf))
            buf = []
            i += 5
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return parts


def _coerce(left: Any, right: Any) -> tuple[Any, Any]:
    if isinstance(left, int | float) and isinstance(right, str):
        try:
            return left, float(right)
        except ValueError:
            return str(left), right
    if isinstance(left, str) and isinstance(right, int | float):
        return left, str(right)
    return left, right


def parse_filter(expr: str | None, fields: set[str]) -> list[tuple[str, str, Any]]:
    if not expr:
        return []
    clauses = []
    for part in _split_and(expr):
        if m := _CONTAINS.match(part):
            field, op, value = m.group(1), "contains", _literal(m.group(2))
        elif m := _COMPARISON.match(part):
            field, op, value = m.group(1), m.group(2).lower(), _literal(m.group(3))
        else:
            raise ODataError(400, "/IWBEP/CM_V4_COS/014", f"Invalid $filter expression: '{part}'")
        if field not in fields:
            raise ODataError(
                400, "/IWBEP/CM_V4_COS/027", f"Property '{field}' not found in type", "$filter"
            )
        clauses.append((field, op, value))
    return clauses


def _contains(a: Any, b: Any) -> bool:
    return str(b).lower() in str(a).lower()


_OPS: dict[str, Callable[[Any, Any], Any]] = {
    "eq": operator.eq,
    "ne": operator.ne,
    "gt": operator.gt,
    "ge": operator.ge,
    "lt": operator.lt,
    "le": operator.le,
    "contains": _contains,
}


def _matches(row: Row, clauses: list[tuple[str, str, Any]]) -> bool:
    for field, op, value in clauses:
        left, right = _coerce(row.get(field), value)
        try:
            ok = bool(_OPS[op](left, right))
        except TypeError:
            ok = False
        if not ok:
            return False
    return True


# ------------------------------------------------------------------------- keys
_KEY_SINGLE = re.compile(r"^'((?:[^']|'')*)'$")
_KEY_PAIR = re.compile(r"(\w+)\s*=\s*'((?:[^']|'')*)'")


def parse_key(raw: str, key_fields: tuple[str, ...]) -> dict[str, str]:
    raw = raw.strip()
    if m := _KEY_SINGLE.match(raw):
        if len(key_fields) != 1:
            raise ODataError(400, "/IWBEP/CM_V4_COS/030", "Composite key required")
        return {key_fields[0]: m.group(1)}
    pairs = dict(_KEY_PAIR.findall(raw))
    if set(pairs) != set(key_fields):
        raise ODataError(
            400, "/IWBEP/CM_V4_COS/030", f"Key must specify exactly: {', '.join(key_fields)}"
        )
    return pairs


# ------------------------------------------------------------------------- query
@dataclass
class QueryOptions:
    filter: str | None = None
    select: str | None = None
    orderby: str | None = None
    top: int | None = None
    skip: int = 0
    count: bool = False


@dataclass
class QueryResult:
    rows: list[Row]
    total: int
    next_skip: int | None


def _sort_key(name: str) -> Callable[[Row], tuple[bool, Any]]:
    def key(row: Row) -> tuple[bool, Any]:
        return (row.get(name) is None, row.get(name))

    return key


def run_query(rows: list[Row], opts: QueryOptions, page_cap: int) -> QueryResult:
    fields = set(rows[0]) if rows else set()
    clauses = parse_filter(opts.filter, fields)
    result = [r for r in rows if _matches(r, clauses)]

    if opts.orderby:
        for spec in reversed([s.strip() for s in opts.orderby.split(",") if s.strip()]):
            name, _, direction = spec.partition(" ")
            if fields and name not in fields:
                raise ODataError(400, "/IWBEP/CM_V4_COS/027", f"Property '{name}' not found")
            result.sort(key=_sort_key(name), reverse=direction.strip().lower() == "desc")

    total = len(result)
    if opts.skip < 0 or (opts.top is not None and opts.top < 0):
        raise ODataError(400, "/IWBEP/CM_V4_COS/011", "$top/$skip must be non-negative")
    requested = opts.top if opts.top is not None else total
    page_size = min(requested, page_cap)
    page = result[opts.skip : opts.skip + page_size]

    next_skip = None
    consumed = opts.skip + len(page)
    end_of_request = opts.skip + requested
    if len(page) == page_size and consumed < min(total, end_of_request):
        next_skip = consumed  # server truncated the page -> client must follow nextLink

    if opts.select:
        wanted = [s.strip() for s in opts.select.split(",") if s.strip()]
        unknown = [w for w in wanted if fields and w not in fields]
        if unknown:
            raise ODataError(400, "/IWBEP/CM_V4_COS/027", f"Property '{unknown[0]}' not found")
        page = [{k: r[k] for k in wanted if k in r} for r in page]
    return QueryResult(rows=page, total=total, next_skip=next_skip)


def next_link(base_path: str, opts: QueryOptions, next_skip: int) -> str:
    params: dict[str, Any] = {"$skip": next_skip}
    if opts.filter:
        params["$filter"] = opts.filter
    if opts.select:
        params["$select"] = opts.select
    if opts.orderby:
        params["$orderby"] = opts.orderby
    if opts.top is not None:
        params["$top"] = max(opts.top - (next_skip - opts.skip), 0)
    return f"{base_path}?{urlencode(params)}"


def edm_type(value: Any) -> str:
    if isinstance(value, bool):
        return "Edm.Boolean"
    if isinstance(value, int):
        return "Edm.Int32"
    if isinstance(value, float):
        return "Edm.Decimal"
    return "Edm.String"


def metadata_for(service: str, sample_rows: dict[str, list[Row]]) -> dict[str, Any]:
    """JSON rendering of $metadata (CSDL-JSON-ish) for one service."""
    sets = {}
    for entity_set, keys in SERVICES[service].items():
        rows = sample_rows.get(entity_set) or []
        props = {k: edm_type(v) for k, v in (rows[0].items() if rows else [])}
        sets[entity_set] = {"$Key": list(keys), "properties": props}
    return {"$Version": "4.0", "service": service, "entitySets": sets}
