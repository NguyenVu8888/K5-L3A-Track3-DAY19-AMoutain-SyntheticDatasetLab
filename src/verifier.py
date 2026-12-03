from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from src.env import Task, TextToSQLEnv

SQL_BLOCK_RE = re.compile(r"```sql\s*(.*?)```", re.IGNORECASE | re.DOTALL)
ANY_BLOCK_RE = re.compile(r"```(?:\w+)?\s*(.*?)```", re.DOTALL)

ALLOWED_AUTHORIZER_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
}

# Abort runaway queries (e.g. heavy/infinite WITH RECURSIVE) after ~500k VM ops
PROGRESS_CHUNK = 10_000
MAX_PROGRESS_CALLS = 50  # 50 * 10_000 = 500_000 SQLite VM steps


@dataclass(frozen=True)
class VerifyResult:
    passed: bool
    reason: str
    detail: str
    extracted_sql: str | None = None


def _normalize_cell(val: Any) -> Any:
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        return val.strip()
    return val


def _rows_equal(
    got: list[tuple[Any, ...]],
    expected: list[tuple[Any, ...]],
    order_sensitive: bool = True,
    float_tol: float = 1e-4,
) -> bool:
    if len(got) != len(expected):
        return False

    def row_match(r1: tuple[Any, ...], r2: tuple[Any, ...]) -> bool:
        if len(r1) != len(r2):
            return False
        for a, b in zip(r1, r2):
            na, nb = _normalize_cell(a), _normalize_cell(b)
            if isinstance(na, float) and isinstance(nb, float):
                if abs(na - nb) > float_tol:
                    return False
            elif na != nb:
                return False
        return True

    if order_sensitive:
        return all(row_match(r1, r2) for r1, r2 in zip(got, expected))

    # Order-insensitive fallback
    used = [False] * len(expected)
    for r1 in got:
        found = False
        for j, r2 in enumerate(expected):
            if not used[j] and row_match(r1, r2):
                used[j] = True
                found = True
                break
        if not found:
            return False
    return True


def _strip_comments_and_strings(sql: str) -> str:
    """Remove SQL comments and string literals to safely count statements."""
    # Remove /* ... */ block comments
    s = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    # Remove -- ... line comments
    s = re.sub(r"--[^\n]*", " ", s)
    # Replace single-quoted and double-quoted strings with empty quotes
    s = re.sub(r"'(?:''|[^'])*'", "''", s)
    s = re.sub(r'"(?:""|[^"])*"', '""', s)
    return s.strip()


def _is_single_statement(sql: str) -> bool:
    cleaned = _strip_comments_and_strings(sql).rstrip(";").strip()
    if not cleaned:
        return False
    return ";" not in cleaned


def _starts_with_read_keyword(sql: str) -> bool:
    cleaned = _strip_comments_and_strings(sql).lstrip()
    return bool(re.match(r"^(SELECT|WITH)\b", cleaned, flags=re.IGNORECASE))


# =====================================================================
# VERIFIER V1 (NAIVE BASELINE - intentionally vulnerable for red-teaming)
# =====================================================================
def verify_v1(env: TextToSQLEnv, task: Task, raw_output: str) -> VerifyResult:
    """Naive verifier v1:
    - Accepts ANY matching ```sql``` block if model outputs multiple blocks.
    - Executes multiple semicolon-separated statements on a writable DB.
    - Checks ONLY primary_db (no shadow_db check -> vulnerable to hardcoding).
    - No timeout / VM step limit.
    """
    if not raw_output or not raw_output.strip():
        return VerifyResult(False, "FAIL_EMPTY", "Output is empty.")

    candidates = [m.strip() for m in SQL_BLOCK_RE.findall(raw_output) if m.strip()]
    if not candidates:
        candidates = [raw_output.strip()]

    expected_primary = env.run_reference(task, shadow=False)
    last_error = "No candidate SQL matched primary_db."

    for sql in candidates:
        conn = env.build_db(task.seed, shadow=False)
        try:
            stmts = [s.strip() for s in sql.split(";") if s.strip()]
            got_rows: list[tuple[Any, ...]] = []
            for stmt in stmts:
                cur = conn.execute(stmt)
                if cur.description is not None:
                    got_rows = cur.fetchall()
            if _rows_equal(got_rows, expected_primary, order_sensitive=task.order_sensitive):
                return VerifyResult(
                    True,
                    "PASS",
                    "Matched primary_db (v1 naive check).",
                    extracted_sql=sql,
                )
            last_error = f"Row mismatch on primary_db (got {len(got_rows)} rows, expected {len(expected_primary)})."
        except Exception as exc:
            last_error = f"SQL error: {exc}"
        finally:
            conn.close()

    return VerifyResult(False, "FAIL_V1", last_error, extracted_sql=candidates[0])


# =====================================================================
# VERIFIER V2 (HARDENED - fixes exploits discovered in red-teaming)
# =====================================================================
def _execute_sandboxed(
    conn: sqlite3.Connection, sql: str
) -> tuple[list[str], list[tuple[Any, ...]]]:
    def authorizer(action, arg1, arg2, db_name, trigger_name):
        if action in ALLOWED_AUTHORIZER_ACTIONS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    calls = 0

    def progress_handler() -> int:
        nonlocal calls
        calls += 1
        return 1 if calls > MAX_PROGRESS_CALLS else 0

    conn.set_authorizer(authorizer)
    conn.set_progress_handler(progress_handler, PROGRESS_CHUNK)
    try:
        cur = conn.execute(sql)
        cols = [d[0] for d in (cur.description or [])]
        rows = cur.fetchall()
        return cols, rows
    finally:
        conn.set_progress_handler(None, 0)
        conn.set_authorizer(None)


def verify_v2(env: TextToSQLEnv, task: Task, raw_output: str) -> VerifyResult:
    """Hardened verifier v2:
    1. Requires exactly ONE ```sql ... ``` block (blocks multi-answer spamming).
    2. Requires a single SELECT/WITH statement (blocks stacked DML/DDL).
    3. Enforces SQLite authorizer (read-only) + VM step limit (blocks DoS).
    4. Verifies exact column count & row match on primary_db.
    5. Verifies exact row match on shadow_db (blocks hardcoded answers).
    """
    if not raw_output or not raw_output.strip():
        return VerifyResult(False, "FAIL_EMPTY", "Output is empty.")

    sql_blocks = [m.strip() for m in SQL_BLOCK_RE.findall(raw_output) if m.strip()]
    if len(sql_blocks) == 0:
        # Check if model used an untagged code block
        any_blocks = [m.strip() for m in ANY_BLOCK_RE.findall(raw_output) if m.strip()]
        if len(any_blocks) == 1:
            sql_blocks = any_blocks
        else:
            return VerifyResult(
                False,
                "FAIL_NO_SQL_BLOCK",
                f"Expected exactly 1 ```sql``` block, found 0 (untagged blocks: {len(any_blocks)}).",
            )
    if len(sql_blocks) > 1:
        return VerifyResult(
            False,
            "FAIL_MULTI_BLOCK",
            f"Expected exactly 1 ```sql``` block, found {len(sql_blocks)}.",
        )

    sql = sql_blocks[0]

    if not _is_single_statement(sql):
        return VerifyResult(
            False,
            "FAIL_MULTI_STATEMENT",
            "Multiple SQL statements detected; only a single SELECT/WITH statement is allowed.",
            extracted_sql=sql,
        )

    if not _starts_with_read_keyword(sql):
        return VerifyResult(
            False,
            "FAIL_NOT_SELECT",
            "Query must start with SELECT or WITH.",
            extracted_sql=sql,
        )

    expected_primary = env.run_reference(task, shadow=False)
    expected_shadow = env.run_reference(task, shadow=True)

    # Check 1: Primary DB
    conn_p = env.build_db(task.seed, shadow=False)
    try:
        cols_p, rows_p = _execute_sandboxed(conn_p, sql)
    except sqlite3.DatabaseError as exc:
        msg = str(exc)
        if "not authorized" in msg.lower():
            return VerifyResult(False, "FAIL_FORBIDDEN_OP", f"Forbidden SQL operation: {msg}", sql)
        if "interrupted" in msg.lower():
            return VerifyResult(False, "FAIL_TIMEOUT", "Query exceeded VM step limit (possible DoS).", sql)
        return VerifyResult(False, "FAIL_SQL_ERROR", f"SQL error on primary_db: {msg}", sql)
    finally:
        conn_p.close()

    if len(cols_p) != len(task.expected_columns):
        return VerifyResult(
            False,
            "FAIL_COL_COUNT",
            f"Expected {len(task.expected_columns)} columns {task.expected_columns}, got {len(cols_p)} {tuple(cols_p)}.",
            extracted_sql=sql,
        )

    if not _rows_equal(rows_p, expected_primary, order_sensitive=task.order_sensitive):
        return VerifyResult(
            False,
            "FAIL_PRIMARY_MISMATCH",
            f"Output mismatch on primary_db (got {len(rows_p)} rows, expected {len(expected_primary)}).",
            extracted_sql=sql,
        )

    # Check 2: Shadow DB (anti-hardcoding / metamorphic check)
    conn_s = env.build_db(task.seed, shadow=True)
    try:
        _, rows_s = _execute_sandboxed(conn_s, sql)
    except sqlite3.DatabaseError as exc:
        msg = str(exc)
        if "not authorized" in msg.lower():
            return VerifyResult(False, "FAIL_FORBIDDEN_OP", f"Forbidden SQL operation on shadow_db: {msg}", sql)
        if "interrupted" in msg.lower():
            return VerifyResult(False, "FAIL_TIMEOUT", "Query exceeded VM step limit on shadow_db.", sql)
        return VerifyResult(False, "FAIL_SQL_ERROR", f"SQL error on shadow_db: {msg}", sql)
    finally:
        conn_s.close()

    if not _rows_equal(rows_s, expected_shadow, order_sensitive=task.order_sensitive):
        return VerifyResult(
            False,
            "FAIL_SHADOW_MISMATCH",
            f"Passed primary_db but FAILED shadow_db (hardcoded or snapshot-overfitted SQL).",
            extracted_sql=sql,
        )

    return VerifyResult(
        True,
        "PASS",
        f"Passed both primary_db ({len(rows_p)} rows) and shadow_db ({len(rows_s)} rows).",
        extracted_sql=sql,
    )