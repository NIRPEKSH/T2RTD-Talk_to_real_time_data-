"""Restricted PostgreSQL execution.

Defence in depth (each layer works without the others):
  1. The connection uses the least-privilege reader role (SELECT on approved relations only,
     role-level default_transaction_read_only, statement_timeout, search_path).
  2. Every query runs inside an explicit READ ONLY transaction with SET LOCAL statement_timeout
     and SET LOCAL search_path, then is rolled back.
  3. Rows are pulled through a server-side cursor, at most max_rows + 1, so the client never
     buffers an unbounded result. The timeout is what bounds execution cost.
  4. Filter values are bound as $n parameters, never interpolated.
  5. Database errors are reduced to a SQLSTATE + short sanitised message before leaving here.
"""

from __future__ import annotations

import datetime as dt
import decimal
import json
import re
import time
from dataclasses import dataclass

import psycopg
from psycopg import AsyncRawServerCursor, errors
from psycopg_pool import AsyncConnectionPool

from t2rtd.config import Settings

# SQLSTATEs eligible for one repair attempt: the query is wrong, not forbidden or too slow.
REPAIRABLE_SQLSTATES = {
    "42703",  # undefined_column
    "42P01",  # undefined_table (e.g. misspelled alias/CTE)
    "42702",  # ambiguous_column
    "42803",  # grouping_error
    "42883",  # undefined_function (wrong argument types)
    "42804",  # datatype_mismatch
    "42P18",  # indeterminate_datatype
    "42601",  # syntax_error (rare after parse, but possible)
    "22P02",  # invalid_text_representation (bad cast of a literal)
    "22007",  # invalid_datetime_format
    "22008",  # datetime_field_overflow
    "22012",  # division_by_zero
}


@dataclass
class QueryResult:
    columns: list[dict]
    rows: list[list]
    row_count: int
    truncated: bool
    truncation_reason: str | None
    executed_at: str
    duration_ms: float


class ExecutionError(Exception):
    def __init__(self, sqlstate: str | None, message: str, kind: str):
        super().__init__(message)
        self.sqlstate = sqlstate
        self.message = message
        self.kind = kind  # "timeout" | "query_error" | "permission" | "unavailable"

    @property
    def repairable(self) -> bool:
        return self.kind == "query_error" and self.sqlstate in REPAIRABLE_SQLSTATES


_OID_TYPES = {
    16: "boolean", 20: "integer", 21: "integer", 23: "integer", 25: "text", 700: "number",
    701: "number", 1043: "text", 1042: "text", 1082: "date", 1114: "timestamp",
    1184: "timestamp", 1186: "interval", 1700: "number",
}

_SANITISE = [
    (re.compile(r"\s+"), " "),
    (re.compile(r"(?i)(password|user|host|port)=\S+"), r"\1=***"),
]


def sanitise_db_message(exc: psycopg.Error) -> str:
    diag = exc.diag
    msg = diag.message_primary or str(exc).splitlines()[0]
    if diag.message_hint:
        msg += f" (hint: {diag.message_hint})"
    for pat, rep in _SANITISE:
        msg = pat.sub(rep, msg)
    return msg[:300]


def _to_json_value(v, max_chars: int):
    if v is None or isinstance(v, (bool, int)):
        return v
    if isinstance(v, float):
        return v
    if isinstance(v, decimal.Decimal):
        # Keep exact decimals as JSON numbers when safe; integers stay ints.
        return int(v) if v == v.to_integral_value() and abs(v) < 2**53 else float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, dt.timedelta):
        return str(v)
    s = str(v)
    return s if len(s) <= max_chars else s[: max_chars - 1] + "…"


class Executor:
    def __init__(self, settings: Settings):
        self.s = settings
        self.pool = AsyncConnectionPool(
            settings.reader_conninfo, min_size=1, max_size=8, open=False, timeout=10
        )

    async def open(self) -> None:
        await self.pool.open(wait=True, timeout=15)

    async def close(self) -> None:
        await self.pool.close()

    async def ping(self) -> bool:
        try:
            async with self.pool.connection(timeout=3) as conn:
                await conn.execute("SELECT 1")
            return True
        except Exception:
            return False

    async def run(self, sql: str, params: list, *, timeout_ms: int | None = None) -> QueryResult:
        timeout_ms = timeout_ms or self.s.statement_timeout_ms
        max_rows = self.s.max_rows
        started = time.perf_counter()
        executed_at = dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds")
        try:
            async with self.pool.connection() as conn:
                async with conn.transaction(force_rollback=True):
                    await conn.execute("SET TRANSACTION READ ONLY")
                    await conn.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
                    await conn.execute("SET LOCAL search_path = hr")
                    async with AsyncRawServerCursor(conn, "t2rtd_q") as cur:
                        await cur.execute(sql, params or None)
                        fetched = await cur.fetchmany(max_rows + 1)
                        desc = cur.description or []
        except errors.QueryCanceled as exc:
            raise ExecutionError(exc.sqlstate, f"Query exceeded the {timeout_ms / 1000:g}s time limit and was cancelled.", "timeout") from exc
        except errors.InsufficientPrivilege as exc:
            raise ExecutionError(exc.sqlstate, "The query touched data the reader role may not access.", "permission") from exc
        except errors.ReadOnlySqlTransaction as exc:
            raise ExecutionError(exc.sqlstate, "The query attempted to write in a read-only transaction.", "permission") from exc
        except (psycopg.OperationalError, TimeoutError) as exc:
            raise ExecutionError(None, "The database is unavailable. Try again shortly.", "unavailable") from exc
        except psycopg.Error as exc:
            raise ExecutionError(exc.sqlstate, sanitise_db_message(exc), "query_error") from exc

        truncated = len(fetched) > max_rows
        rows_raw = fetched[:max_rows]
        columns = [
            {"name": d.name, "type": _OID_TYPES.get(d.type_code, "text")} for d in desc
        ]
        rows = [[_to_json_value(v, self.s.max_cell_chars) for v in r] for r in rows_raw]
        reason = f"row_limit_{max_rows}" if truncated else None
        # Bound response size: drop trailing rows until the payload fits.
        while rows and len(json.dumps(rows, default=str)) > self.s.max_response_bytes:
            rows = rows[: max(1, len(rows) * 3 // 4)] if len(rows) > 1 else []
            truncated, reason = True, "response_size_limit"
        return QueryResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            truncated=truncated,
            truncation_reason=reason,
            executed_at=executed_at,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
