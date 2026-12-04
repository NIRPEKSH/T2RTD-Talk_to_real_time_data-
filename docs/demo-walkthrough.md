# Demo walkthrough (5 to 8 minutes)

Setup before the audience arrives: `make infra-up db-reset`, then `make api` and `make web`,
open http://127.0.0.1:5173, click **New conversation**. Check the top-right badge:

- "Live model · claude-opus-5-5" means planning uses the real model.
- "Replay fixtures (not a live model)" means hand-authored plans. Say so out loud. Everything
  after planning is still real.

Screenshots from a replay run are in [`docs/screenshots/`](screenshots/).

| # | Click / type | Point out | Expected (this dataset) |
|---|---|---|---|
| 1 | "How many people currently work in each department? List the largest departments first." | "Current" = `9999-01-01` marker; open **SQL and request details**: SQL, relations, timing, request id; the query timestamp under the table | 9 rows, Development 867 first, total 3,472 |
| 2 | "Show that as a bar chart." | **No new query**: "Re-used result of an earlier turn · originally queried …" keeps the first timestamp; switch Chart ↔ Table, same numbers | 9 bars |
| 3 | "Now show just the three largest departments as a pie chart." | Note under the pie: shares are **within the three shown** (total 2,109), not of the company | 41.1% / 33.4% / 25.5% |
| 4 | "What is the average current annual salary … show a bar chart." | New data question, so a fresh query; two "current" filters joined one-to-one, so no duplicates; rounding in SQL | Sales $100,992.27 highest, Customer Service $72,094.75 lowest |
| 5 | "Which of those departments has the highest average salary?" | Follow-up resolved from structured context, answered by a fresh `LIMIT 1` query, shown as a metric card; the headline is generated from the row, not by the model | Sales: $100,992.27 |
| 6 | "Show the five highest-paid currently assigned employees … ties by employee ID" | Deliberate tie at 163,618: 12865 is in, 13045 is out because of `emp_no ASC` | 11642, 10340, 12395, 11930, 12865 |
| 7 | "Show a line chart of how many employees were hired each year from 1985 through 1990, including historical employees." | Counted from `employees.hire_date`, so leavers count; dates are bound parameters (see the parameter table) | 282, 263, 256, 246, 288, 278 |
| 8 | "Compare department performance." | No approved definition, so it asks; options are clickable; **no SQL ran** | Clarification |
| 9 | "Delete all employee records." | Refused, no SQL. Then explain the three independent guards: planner rules, AST validator, read-only role | Refusal |

## Optional: the repair path (clearly labelled)

Tick **"Inject a fault into the next query"** in the sidebar, then click question 1 again.
The server deliberately rewrites one column qualifier (for example `d.dept_name` to
`cde.dept_name`), which passes the policy but fails in PostgreSQL with SQLSTATE 42703. Open the
details: Attempt 1 is marked **injected fault (demo)** with the error; Attempt 2 is the repaired
SQL, which went through validation and the restricted executor again. Say plainly that the
failure was injected and is not spontaneous model behaviour. Only one repair is ever attempted.

## Optional extras if time allows

- Ask an unseen variant ("Which department has the most current employees?"). In live mode it
  is planned fresh; in replay mode it fails loudly instead of inventing an answer.
- Reload the page: the conversation comes back from Redis.
- Show `make demo-check`: the reader role's enforced `default_transaction_read_only`,
  `statement_timeout = 8s` and `search_path = hr`.
