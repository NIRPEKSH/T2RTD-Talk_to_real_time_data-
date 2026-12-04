"""Reference checks.

1. Reference SQL (hand-written, base tables) must equal the expected answers computed in
   pure Python from the generator. Two independent paths to the same numbers.
2. Data invariants behind the business definitions hold in the database.
3. Every replay-fixture plan for a demo data question, run through the real policy and
   executor, matches the reference result: same row count, ordering, column count, values
   (numeric tolerance 0.005), no duplicates.
"""

from decimal import Decimal

import pytest

from t2rtd.planner import ReplayPlanner
from t2rtd.service import convert_params
from t2rtd.sqlpolicy import SqlPolicy

TOL = 0.005


def _as_rows(expected_list: list[dict]) -> list[list]:
    return [list(r.values()) for r in expected_list]


def _eq(a, b) -> bool:
    if isinstance(a, (int, float, Decimal)) and isinstance(b, (int, float, Decimal, str)):
        try:
            return abs(float(a) - float(b)) <= TOL
        except ValueError:
            return False
    if isinstance(b, (int, float)) and isinstance(a, str):
        return _eq(b, a)
    return a == b


def assert_rows_match(actual: list[list], expected: list[list]):
    assert len(actual) == len(expected), f"row count {len(actual)} != {len(expected)}"
    for i, (ra, re_) in enumerate(zip(actual, expected, strict=True)):
        assert len(ra) == len(re_), f"row {i}: column count {len(ra)} != {len(re_)}"
        for j, (a, b) in enumerate(zip(ra, re_, strict=True)):
            assert _eq(a, b), f"row {i} col {j}: {a!r} != {b!r}"
    assert len({tuple(map(str, r)) for r in actual}) == len(actual), "duplicate rows"


REF_TO_EXPECTED = {
    "q1_headcount_by_department": "q1_headcount_by_department",
    "q4_avg_current_salary_by_department": "q4_avg_current_salary_by_department",
    "q5_highest_avg_salary_department": "q5_highest_avg_salary_department",
    "q6_top5_current_salaries": "q6_top5_current_salaries",
    "q7_hires_per_year_1985_1990": "q7_hires_per_year_1985_1990",
}


@pytest.mark.parametrize("ref", sorted(REF_TO_EXPECTED))
async def test_reference_sql_matches_python_expected(ref, reference_sql, expected, executor, ctx):
    sql = reference_sql[ref]
    assert SqlPolicy.from_context(ctx).validate(sql).ok
    res = await executor.run(sql, [])
    assert_rows_match(res.rows, _as_rows(expected[REF_TO_EXPECTED[ref]]))


async def test_invariants(executor, expected):
    one = lambda r: r.rows[0][0]  # noqa: E731
    # Each current employee has exactly one current department and one current salary.
    assert one(await executor.run("SELECT COUNT(*) - COUNT(DISTINCT emp_no) AS d FROM current_dept_emp", [])) == 0
    assert one(await executor.run(
        "SELECT COUNT(*) AS n FROM current_dept_emp c WHERE NOT EXISTS (SELECT 1 FROM current_salaries s WHERE s.emp_no = c.emp_no)", [])) == 0
    assert one(await executor.run(
        "SELECT COUNT(*) AS n FROM current_salaries s WHERE NOT EXISTS (SELECT 1 FROM current_dept_emp c WHERE c.emp_no = s.emp_no)", [])) == 0
    assert one(await executor.run("SELECT COUNT(*) AS n FROM current_dept_emp", [])) == expected["facts"]["current_employees"]
    # Nothing is dated after the as-of date except the current marker.
    assert one(await executor.run(
        "SELECT COUNT(*) AS n FROM salaries WHERE to_date > DATE '2002-08-01' AND to_date <> DATE '9999-01-01'", [])) == 0
    # The top-five tie exists and straddles ranks 5 and 6.
    tie = expected["facts"]["salary_tie"]
    rows = (await executor.run(
        "SELECT emp_no FROM current_salaries WHERE salary = $1 ORDER BY emp_no", [tie["salary"]])).rows
    assert [r[0] for r in rows] == tie["emp_nos"]
    # Every demo year has hires (so a plain GROUP BY cannot silently drop a year).
    assert len(expected["q7_hires_per_year_1985_1990"]) == 6
    assert all(r["hires"] > 0 for r in expected["q7_hires_per_year_1985_1990"])


DEMO_FIXTURES = {
    "How many people currently work in each department? List the largest departments first.": "q1_headcount_by_department",
    "What is the average current annual salary in each department, counting only currently assigned employees? Round to two decimal places, list the highest first, and show a bar chart.": "q4_avg_current_salary_by_department",
    "Which of those departments has the highest average salary?": "q5_highest_avg_salary_department",
    "Show the five highest-paid currently assigned employees, with employee ID, first name, last name, department and current annual salary. Break salary ties by employee ID, smallest first.": "q6_top5_current_salaries",
    "Show a line chart of how many employees were hired each year from 1985 through 1990, including historical employees.": "q7_hires_per_year_1985_1990",
}


@pytest.mark.parametrize("question", sorted(DEMO_FIXTURES))
async def test_replay_fixture_sql_matches_reference(question, settings, reference_sql, executor, ctx):
    planner = ReplayPlanner(settings.replay_fixtures_path)
    plan = (await planner.plan(question, [])).plan
    params = convert_params(plan.params)
    assert SqlPolicy.from_context(ctx).validate(plan.sql, len(params)).ok
    got = await executor.run(plan.sql, params)
    ref = await executor.run(reference_sql[DEMO_FIXTURES[question]], [])
    assert_rows_match(got.rows, ref.rows)
