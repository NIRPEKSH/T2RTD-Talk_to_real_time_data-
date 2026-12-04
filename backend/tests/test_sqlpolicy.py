"""SQL policy unit tests: the validator alone, no database."""

import pytest

from t2rtd.sqlpolicy import SqlPolicy


@pytest.fixture(scope="module")
def policy(ctx):
    return SqlPolicy.from_context(ctx)


ALLOWED = [
    "SELECT COUNT(*) AS n FROM current_dept_emp",
    "SELECT d.dept_name, COUNT(*) AS n FROM current_dept_emp c JOIN departments d ON d.dept_no = c.dept_no GROUP BY d.dept_name ORDER BY n DESC, d.dept_name",
    "SELECT e.emp_no FROM hr.employees e WHERE e.first_name = $1",
    "WITH top AS (SELECT emp_no, salary FROM current_salaries ORDER BY salary DESC LIMIT 5) SELECT t.emp_no, t.salary FROM top t",
    "SELECT EXTRACT(YEAR FROM hire_date)::int AS y, COUNT(*) AS n FROM employees GROUP BY 1 ORDER BY 1",
    "SELECT ROUND(AVG(salary)::numeric, 2) AS a FROM current_salaries",
    "SELECT dept_no FROM departments UNION SELECT dept_no FROM dept_emp",
    "SELECT emp_no, RANK() OVER (PARTITION BY dept_no ORDER BY from_date) AS r FROM current_dept_emp",
    "SELECT COALESCE(NULLIF(first_name, ''), 'n/a') AS f, GREATEST(1, 2) AS g FROM employees",
    "SELECT x.n FROM (SELECT COUNT(*) AS n FROM employees) x",
    "SELECT first_name || ' ' || last_name AS full_name FROM employees WHERE hire_date >= DATE '1990-01-01'",
    "SELECT CASE WHEN salary > 100000 THEN 'high' ELSE 'other' END AS band, COUNT(*) AS n FROM current_salaries GROUP BY 1",
    "SELECT * FROM employees e WHERE EXISTS (SELECT 1 FROM current_dept_emp c WHERE c.emp_no = e.emp_no)",
    "SELECT date_trunc('year', hire_date) AS y FROM employees WHERE hire_date < CURRENT_DATE - INTERVAL '10 years'",
]


@pytest.mark.parametrize("sql", ALLOWED)
def test_allowed(policy, sql):
    res = policy.validate(sql, n_params=sql.count("$1"))
    assert res.ok, res.summary()


REJECTED = [
    ("DELETE FROM employees", "not_select"),
    ("UPDATE salaries SET salary = 0", "not_select"),
    ("INSERT INTO departments VALUES ('d010', 'X')", "not_select"),
    ("DROP TABLE employees", "not_select"),
    ("TRUNCATE employees", "not_select"),
    ("MERGE INTO employees e USING departments d ON false WHEN MATCHED THEN DELETE", "not_select"),
    ("WITH x AS (DELETE FROM employees RETURNING *) SELECT * FROM x", "modifying_cte"),
    ("WITH x AS (UPDATE salaries SET salary = 1 RETURNING emp_no) SELECT emp_no FROM x", "modifying_cte"),
    ("SELECT 1; SELECT 2", "multiple_statements"),
    ("SELECT 1; DELETE FROM employees", "multiple_statements"),
    ("SELECT * INTO copy_emp FROM employees", "select_into"),
    ("SELECT * FROM employees FOR UPDATE", "locking_clause"),
    ("SELECT * FROM employees FOR SHARE", "locking_clause"),
    ("SELECT pg_sleep(10)", "function_not_allowed"),
    ("SELECT (SELECT pg_sleep(1)) AS x FROM employees", "function_not_allowed"),
    ("SELECT emp_no FROM employees WHERE emp_no IN (SELECT pg_read_file('/etc/passwd')::int)", "function_not_allowed"),
    ("SELECT set_config('search_path', 'public', false)", "function_not_allowed"),
    ("SELECT current_setting('is_superuser')", "function_not_allowed"),
    ("SELECT dblink('x', 'y')", "function_not_allowed"),
    ("SELECT public.my_func()", "function_not_allowed"),
    ("SELECT * FROM generate_series(1, 1000000000)", "node_not_allowed"),
    ("SELECT * FROM pg_catalog.pg_authid", "relation_not_allowed"),
    ("SELECT * FROM pg_user", "relation_not_allowed"),
    ("SELECT * FROM information_schema.tables", "relation_not_allowed"),
    ("SELECT * FROM public.employees", "relation_not_allowed"),
    ("SELECT ctid, * FROM employees", "column_not_allowed"),
    ("SELECT password FROM employees", "column_not_allowed"),
    ("SELECT 'employees'::regclass", "type_not_allowed"),
    ("SELECT CURRENT_USER", "function_not_allowed"),
    ("WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT n FROM r", "recursive_cte"),
    ("COPY employees TO '/tmp/out'", "not_select"),
    ("SET statement_timeout = 0", "not_select"),
    ("DO $$ BEGIN PERFORM 1; END $$", "not_select"),
    ("CALL some_proc()", "not_select"),
    ("EXPLAIN ANALYZE SELECT 1", "not_select"),
    ("SELECT * FROM employees TABLESAMPLE SYSTEM (10)", "node_not_allowed"),
    ("SELECT emp_no FROM employees WHERE first_name = $2", "param_mismatch"),
    ("", "empty"),
    ("SELEC * FROM employees", "parse_error"),
    ("VALUES (1)", "values_only"),
]


@pytest.mark.parametrize("sql,code", REJECTED)
def test_rejected(policy, sql, code):
    res = policy.validate(sql, n_params=0)
    assert not res.ok
    assert code in {v.code for v in res.violations}, res.summary()


def test_unused_param_rejected(policy):
    res = policy.validate("SELECT emp_no FROM employees", n_params=1)
    assert not res.ok and res.violations[0].code == "param_mismatch"


def test_select_prefix_is_not_enough(policy):
    # Starts with SELECT, hides a write in a CTE further down the tree.
    sql = "SELECT * FROM (WITH d AS (DELETE FROM salaries RETURNING emp_no) SELECT emp_no FROM d) s"
    assert not policy.validate(sql).ok


def test_too_long(policy):
    sql = "SELECT 1 AS a" + ", 1 AS a" * 2000
    assert not policy.validate(sql).ok
