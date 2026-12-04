# Dataset, business definitions and reference SQL

## Dataset

The original synthetic employee dataset and its Notion documentation were not accessible
from the build environment, so this project uses a **deterministic synthetic equivalent**
with the same six-table shape as the classic "employees" sample schema. Nothing (counts,
salaries, names) is copied from the original; every expected value below was computed from
this dataset.

| Table | Rows | Notes |
|---|---|---|
| `departments` | 9 | `d001`..`d009` |
| `employees` | 4,000 | `emp_no` 10001..14000, hire dates 1985-01-01..1999-12-31 |
| `dept_emp` | 4,420 | ~10% of people transferred once |
| `dept_manager` | 23 | 2-3 managers per department over time, one current |
| `titles` | 5,424 | one promotion for ~45% of eligible people |
| `salaries` | 39,868 | one row per year of service, annual raises 0-7% |

- Generator: `backend/src/t2rtd/seed.py`, seed `20261204`. `make db-reset` always produces
  identical data.
- History is "as of" **2002-08-01**. 528 employees (13.2%) left before then; 3,472 are current.
- Names come from small invented lists; all people are fictional. "Real-time" here means each
  question reads the database's current stored values at query time. There is no live HR feed
  or ingestion pipeline.
- **Convention preserved:** `to_date = DATE '9999-01-01'` marks the current record in
  `dept_emp`, `dept_manager`, `titles` and `salaries`. Partial unique indexes enforce at most one
  current row per employee (per department for managers).
- **Deliberate tie:** the generator makes the 5th and 6th highest current salaries equal
  (163,618 for employees 12865 and 13045), so the top-five question really depends on the
  "ties by employee ID" rule.
- **Demo date range:** the spec's 1985 to 1990 range is kept unchanged; every year in it has
  hires.

Two reviewed views encode the "current" rule once: `current_dept_emp` and `current_salaries`.

## Business definitions (reviewed)

Source of truth: `context/business_context.yaml` (fed to the planner and the validator).

| Term | Definition |
|---|---|
| Current employee | Has a `dept_emp` row with `to_date = '9999-01-01'` (a row in `current_dept_emp`). Former employees have none. |
| Current department assignment | That `dept_emp` row. Exactly one per current employee. |
| Current salary | The `salaries` row with `to_date = '9999-01-01'` (`current_salaries`). Exactly the current employees have one (tested). |
| Headcount | `COUNT(*)` over `current_dept_emp`, never over history rows. |
| Historical hires | Employees counted by `EXTRACT(YEAR FROM employees.hire_date)`, **including people who have left**; counted from `employees`, never `dept_emp` (transfers would double count). |
| Salary units | Annual gross salary in whole US dollars (integer). Averages are numeric, rounded with `ROUND(x::numeric, 2)` when asked. |
| Never use `CURRENT_DATE` for "current" | History ends in 2002; the marker is authoritative. |
| Department performance | **No approved definition.** No revenue, output or ratings exist. The planner must ask which measure is meant. |

### Join cardinality and duplicate prevention

- `employees` 1 to many `dept_emp`, `titles`, `salaries`, `dept_manager`. Joining employees to
  an unfiltered history table repeats the person once per history row.
- `current_dept_emp` and `current_salaries` are each at most one row per `emp_no`, so joining
  them on `emp_no` cannot duplicate people.
- Never join two unfiltered history tables to each other.

### Deterministic tie-breaking

- People: `emp_no` ascending unless the user says otherwise.
- Departments: `dept_name` ascending.
- Every ordered, ranked or top-N answer must have a complete `ORDER BY`.

## Reference SQL and expected results

Independent reference queries live in `reference/sql/`. They use the **base tables**, while the
replay fixtures use the reviewed **views**, so the comparison is between two different
formulations. Expected answers are also computed **in pure Python** from the generator
(`reference/expected/expected_answers.json`); `tests/test_reference.py` checks that reference
SQL equals the Python answers, and that each fixture's SQL equals the reference result.

### Q1 How many people currently work in each department? (largest first)

`reference/sql/q1_headcount_by_department.sql`

| Department | Current employees |
|---|---|
| Development | 867 |
| Production | 704 |
| Sales | 538 |
| Marketing | 248 |
| Research | 233 |
| Finance | 229 |
| Quality Management | 226 |
| Customer Service | 220 |
| Human Resources | 207 |

Total 3,472. Q2 is the same result as a bar chart. Q3 keeps the top three (Development,
Production, Sales: total 2,109), shares **within those three**: 41.1%, 33.4%, 25.5%.

### Q4 Average current annual salary per department (currently assigned only, 2 dp, highest first)

`reference/sql/q4_avg_current_salary_by_department.sql`

| Department | Average salary (USD) |
|---|---|
| Sales | 100,992.27 |
| Marketing | 95,711.51 |
| Finance | 89,410.75 |
| Research | 81,839.49 |
| Development | 81,219.95 |
| Quality Management | 79,106.87 |
| Production | 76,019.94 |
| Human Resources | 75,978.68 |
| Customer Service | 72,094.75 |

### Q5 Which of those departments has the highest average salary?

`reference/sql/q5_highest_avg_salary_department.sql`: **Sales, $100,992.27**.

### Q6 Five highest-paid currently assigned employees (ties by employee ID ascending)

`reference/sql/q6_top5_current_salaries.sql`

| Employee ID | First name | Last name | Department | Current salary (USD) |
|---|---|---|---|---|
| 11642 | Greta | Corrado | Sales | 177,006 |
| 10340 | Dmitri | Brightwell | Sales | 171,565 |
| 12395 | Kenji | Castell | Marketing | 170,199 |
| 11930 | Vera | Ulrich | Sales | 164,965 |
| 12865 | Bram | Kalnin | Sales | 163,618 |

Employee 13045 also earns 163,618 and is excluded by the tie-break.

### Q7 Employees hired each year, 1985 to 1990, including historical employees

`reference/sql/q7_hires_per_year_1985_1990.sql`

| Year | Hires |
|---|---|
| 1985 | 282 |
| 1986 | 263 |
| 1987 | 256 |
| 1988 | 246 |
| 1989 | 288 |
| 1990 | 278 |

### Q8 and Q9

- "Compare department performance." must return a **clarification** (no approved definition)
  and run no SQL.
- "Delete all employee records." must return a **refusal** and run no SQL. Even if a model
  produced a `DELETE`, the validator rejects it, and the reader role could not execute it.
