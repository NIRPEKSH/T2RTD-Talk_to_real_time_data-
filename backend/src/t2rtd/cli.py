"""Operator CLI: `uv run t2rtd <command>`.

  setup-db         Create schema, load deterministic seed data, (re)create the reader role.
  reset-db         Same as setup-db (drops and recreates the hr schema; idempotent).
  refresh-context  Rebuild context/semantic_context.json from live metadata + reviewed YAML.
  write-expected   Recompute reference/expected/expected_answers.json from the generator.
  check            Print connectivity + policy facts (role privileges, timeouts).

Only setup-db/reset-db use the privileged admin connection.
"""

from __future__ import annotations

import argparse
import json
import sys

import psycopg
from psycopg import sql

from t2rtd import seed
from t2rtd.config import REPO_ROOT, get_settings
from t2rtd.context import build_context

APPROVED = [
    "employees", "departments", "dept_emp", "dept_manager", "titles", "salaries",
    "current_dept_emp", "current_salaries",
]


def _admin() -> psycopg.Connection:
    s = get_settings()
    return psycopg.connect(s.admin_database_url.get_secret_value(), autocommit=False)


def setup_db() -> None:
    s = get_settings()
    ds = seed.generate()
    schema_sql = (REPO_ROOT / "db" / "schema.sql").read_text()
    with _admin() as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql)
            for table, cols in (
                ("departments", "dept_no, dept_name"),
                ("employees", "emp_no, birth_date, first_name, last_name, gender, hire_date"),
                ("dept_emp", "emp_no, dept_no, from_date, to_date"),
                ("dept_manager", "emp_no, dept_no, from_date, to_date"),
                ("titles", "emp_no, title, from_date, to_date"),
                ("salaries", "emp_no, salary, from_date, to_date"),
            ):
                rows = getattr(ds, table)
                with cur.copy(f"COPY hr.{table} ({cols}) FROM STDIN") as cp:
                    for r in rows:
                        cp.write_row(r)
                print(f"  loaded hr.{table}: {len(rows)} rows")
            _create_reader_role(cur, s)
        conn.commit()
    with _admin() as conn:
        conn.autocommit = True
        conn.execute("ANALYZE hr.employees, hr.departments, hr.dept_emp, hr.dept_manager, hr.titles, hr.salaries")
    write_expected(ds)
    print("Database ready. Next: `uv run t2rtd refresh-context`.")


def _create_reader_role(cur: psycopg.Cursor, s) -> None:
    role = sql.Identifier(s.reader_role)
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (s.reader_role,))
    if cur.fetchone() is None:
        cur.execute(sql.SQL("CREATE ROLE {} LOGIN").format(role))
    cur.execute(
        sql.SQL(
            "ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT "
            "NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 20 PASSWORD {}"
        ).format(role, sql.Literal(s.reader_password.get_secret_value()))
    )
    db = sql.Identifier(s.database_name)
    # Nobody but the owner may create objects in public; reader gets nothing there.
    cur.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(db))
    cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(db, role))
    cur.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM {}").format(role))
    cur.execute(sql.SQL("GRANT USAGE ON SCHEMA hr TO {}").format(role))
    for rel in APPROVED:
        cur.execute(sql.SQL("GRANT SELECT ON hr.{} TO {}").format(sql.Identifier(rel), role))
    # Session defaults enforced by the server for this role, independent of the app.
    for setting, value in (
        ("default_transaction_read_only", "on"),
        ("statement_timeout", f"{s.statement_timeout_ms}ms"),
        ("idle_in_transaction_session_timeout", "15s"),
        ("search_path", "hr"),
        ("lock_timeout", "2s"),
    ):
        cur.execute(
            sql.SQL("ALTER ROLE {} SET {} = {}").format(role, sql.Identifier(setting), sql.Literal(value))
        )
    print(f"  reader role {s.reader_role!r}: SELECT on {len(APPROVED)} approved relations only")


def write_expected(ds: seed.Dataset | None = None) -> None:
    ds = ds or seed.generate()
    out = REPO_ROOT / "reference" / "expected" / "expected_answers.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(seed.expected_answers(ds), indent=2) + "\n")
    print(f"  wrote {out.relative_to(REPO_ROOT)}")


def refresh_context() -> None:
    s = get_settings()
    with psycopg.connect(s.reader_conninfo) as conn:
        ctx = build_context(conn, s.business_context_path)
    s.context_path.write_text(json.dumps(ctx, indent=2) + "\n")
    print(f"Wrote {s.context_path.relative_to(REPO_ROOT)} version={ctx['context_version']}")


def check() -> None:
    s = get_settings()
    with psycopg.connect(s.reader_conninfo) as conn:
        for q in (
            "SELECT current_user",
            "SHOW default_transaction_read_only",
            "SHOW statement_timeout",
            "SHOW search_path",
            "SELECT count(*) FROM current_dept_emp",
        ):
            print(f"{q:45} -> {conn.execute(q).fetchone()[0]}")
    print(f"planner={s.planner} model={s.model} anthropic_key_present={s.anthropic_key_present()}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="t2rtd")
    p.add_argument(
        "command",
        choices=["setup-db", "reset-db", "refresh-context", "write-expected", "check"],
    )
    args = p.parse_args(argv)
    {
        "setup-db": setup_db,
        "reset-db": setup_db,
        "refresh-context": refresh_context,
        "write-expected": write_expected,
        "check": check,
    }[args.command]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
