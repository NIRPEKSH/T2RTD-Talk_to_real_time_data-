"""Deterministic synthetic HR dataset + independently computed expected answers.

The generator is seeded, so every run produces byte-identical data. Values are NOT copied
from the original employees sample database; they are freshly generated, and the
expected answers for the demo questions are recomputed here in plain Python (no SQL),
so they are an independent check on the reference SQL.

Conventions preserved from the original schema shape:
  * to_date = 9999-01-01 marks the current record in dept_emp, dept_manager, titles, salaries.
  * Salaries are annual gross amounts in whole US dollars.
  * History is "as of" DATA_AS_OF; nothing is dated after it except the 9999 marker.
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

SEED = 20261204
N_EMPLOYEES = 4000
FIRST_EMP_NO = 10001
CURRENT = date(9999, 1, 1)
DATA_AS_OF = date(2002, 8, 1)
HIRE_START = date(1985, 1, 1)
HIRE_END = date(1999, 12, 31)

DEPARTMENTS = [
    ("d001", "Marketing", 0.07, 62000),
    ("d002", "Finance", 0.06, 60000),
    ("d003", "Human Resources", 0.05, 52000),
    ("d004", "Production", 0.22, 50000),
    ("d005", "Development", 0.26, 54000),
    ("d006", "Quality Management", 0.06, 51000),
    ("d007", "Sales", 0.16, 66000),
    ("d008", "Research", 0.06, 55000),
    ("d009", "Customer Service", 0.06, 49000),
]

FIRST_NAMES = [
    "Aiko", "Bram", "Carmen", "Dmitri", "Elena", "Farid", "Greta", "Hugo", "Ines", "Jonas",
    "Kavya", "Leon", "Maren", "Nils", "Olga", "Priya", "Quentin", "Rosa", "Sven", "Tara",
    "Umar", "Vera", "Wim", "Xenia", "Yusuf", "Zora", "Anil", "Bea", "Chen", "Dalia",
    "Emil", "Fiona", "Goran", "Hana", "Ivo", "Jana", "Kenji", "Lina", "Mateo", "Nora",
]
LAST_NAMES = [
    "Abara", "Bergman", "Castell", "Dunmore", "Eriksen", "Falco", "Gattis", "Hollis", "Ivers",
    "Jaroszek", "Kalnin", "Lindqvist", "Morrow", "Nakata", "Okonjo", "Pellan", "Quarles",
    "Rasmus", "Sandoval", "Teague", "Ulrich", "Vasquez", "Whitlow", "Yarrow", "Zelenko",
    "Achterberg", "Brightwell", "Corrado", "Delacroix", "Esposito",
]
TITLE_PATHS = {
    "d005": ["Assistant Engineer", "Engineer", "Senior Engineer"],
    "d006": ["Assistant Engineer", "Engineer", "Senior Engineer"],
    "d008": ["Engineer", "Senior Engineer", "Technique Leader"],
}
DEFAULT_TITLE_PATH = ["Staff", "Senior Staff"]


@dataclass
class Dataset:
    departments: list[tuple] = field(default_factory=list)
    employees: list[tuple] = field(default_factory=list)
    dept_emp: list[tuple] = field(default_factory=list)
    dept_manager: list[tuple] = field(default_factory=list)
    titles: list[tuple] = field(default_factory=list)
    salaries: list[tuple] = field(default_factory=list)
    notes: dict = field(default_factory=dict)


def _rand_date(rng: random.Random, start: date, end: date) -> date:
    return start + timedelta(days=rng.randint(0, (end - start).days))


def _add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year + years, day=28)


def generate(seed: int = SEED, n: int = N_EMPLOYEES) -> Dataset:
    rng = random.Random(seed)
    ds = Dataset()
    ds.departments = [(d, name) for d, name, _, _ in DEPARTMENTS]
    dept_weights = [w for _, _, w, _ in DEPARTMENTS]
    dept_base = {d: base for d, _, _, base in DEPARTMENTS}

    for i in range(n):
        emp_no = FIRST_EMP_NO + i
        hire = _rand_date(rng, HIRE_START, HIRE_END)
        birth = _rand_date(rng, date(1952, 1, 1), date(1965, 12, 31))
        gender = rng.choice("MF")
        ds.employees.append(
            (emp_no, birth, rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES), gender, hire)
        )

        # ~13% have left the company by DATA_AS_OF (all their records end on leave date).
        leave: date | None = None
        if rng.random() < 0.13:
            earliest = hire + timedelta(days=200)
            if earliest < DATA_AS_OF - timedelta(days=30):
                leave = _rand_date(rng, earliest, DATA_AS_OF - timedelta(days=1))
        end_marker = leave or CURRENT

        # Department assignments: ~10% transfer once.
        dept = rng.choices([d for d, *_ in DEPARTMENTS], weights=dept_weights)[0]
        transfer: date | None = None
        last_day = leave or DATA_AS_OF
        if rng.random() < 0.10 and (last_day - hire).days > 400:
            transfer = _rand_date(rng, hire + timedelta(days=180), last_day - timedelta(days=60))
        if transfer:
            new_dept = rng.choice([d for d, *_ in DEPARTMENTS if d != dept])
            ds.dept_emp.append((emp_no, dept, hire, transfer))
            ds.dept_emp.append((emp_no, new_dept, transfer, end_marker))
            dept = new_dept
        else:
            ds.dept_emp.append((emp_no, dept, hire, end_marker))

        # Titles: one promotion for ~45%.
        path = TITLE_PATHS.get(dept, DEFAULT_TITLE_PATH)
        level = 0 if rng.random() < 0.7 else 1
        promo: date | None = None
        if level + 1 < len(path) and rng.random() < 0.45 and (last_day - hire).days > 900:
            promo = _rand_date(rng, hire + timedelta(days=700), last_day - timedelta(days=30))
        if promo:
            ds.titles.append((emp_no, path[level], hire, promo))
            ds.titles.append((emp_no, path[level + 1], promo, end_marker))
        else:
            ds.titles.append((emp_no, path[level], hire, end_marker))

        # Salaries: one row per year of service, 0-7% annual raises.
        salary = int(dept_base[dept] * rng.uniform(0.8, 1.35))
        start = hire
        while True:
            nxt = _add_years(start, 1)
            stop = leave if leave else DATA_AS_OF
            if nxt >= stop:
                ds.salaries.append((emp_no, salary, start, leave if leave else CURRENT))
                break
            ds.salaries.append((emp_no, salary, start, nxt))
            start = nxt
            salary = int(salary * (1 + rng.uniform(0.0, 0.07)))

    _inject_salary_tie(ds)
    _assign_managers(ds, rng)
    return ds


def _inject_salary_tie(ds: Dataset) -> None:
    """Make ranks 5 and 6 of current salaries tie exactly, so the top-five question
    genuinely depends on the 'break ties by employee ID' rule."""
    current = [(s, e, i) for i, (e, s, _f, t) in enumerate(ds.salaries) if t == CURRENT]
    current.sort(key=lambda r: (-r[0], r[1]))
    s5, e5, _ = current[4]
    _s6, e6, i6 = current[5]
    emp, _sal, f, t = ds.salaries[i6]
    ds.salaries[i6] = (emp, s5, f, t)
    ds.notes["salary_tie"] = {"salary": s5, "emp_nos": sorted([e5, e6])}


def _assign_managers(ds: Dataset, rng: random.Random) -> None:
    """2-3 managers per department over time; the current one is a current member."""
    current_members: dict[str, list[int]] = defaultdict(list)
    for e, d, _f, t in ds.dept_emp:
        if t == CURRENT:
            current_members[d].append(e)
    for d, _name in ds.departments:
        members = sorted(current_members[d])
        k = rng.choice([2, 3])
        chosen = rng.sample(members, k)
        bounds = [date(1985, 1, 1)] + sorted(
            _rand_date(rng, date(1988, 1, 1), date(2001, 12, 31)) for _ in range(k - 1)
        )
        for idx, emp in enumerate(chosen):
            to = bounds[idx + 1] if idx + 1 < k else CURRENT
            ds.dept_manager.append((emp, d, bounds[idx], to))


# --------------------------------------------------------------------------------------
# Independent expected answers (pure Python, no SQL). Used to check the reference SQL.
# --------------------------------------------------------------------------------------

def _round2(num: Decimal) -> Decimal:
    return num.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def expected_answers(ds: Dataset) -> dict:
    dept_name = dict(ds.departments)
    emp = {e[0]: e for e in ds.employees}
    cur_dept = {e: d for e, d, _f, t in ds.dept_emp if t == CURRENT}
    cur_sal = {e: s for e, s, _f, t in ds.salaries if t == CURRENT}

    headcount = Counter(cur_dept.values())
    q1 = sorted(
        ({"dept_name": dept_name[d], "employee_count": c} for d, c in headcount.items()),
        key=lambda r: (-r["employee_count"], r["dept_name"]),
    )

    sums: dict[str, int] = defaultdict(int)
    counts: dict[str, int] = defaultdict(int)
    for e, d in cur_dept.items():
        sums[d] += cur_sal[e]
        counts[d] += 1
    q4 = sorted(
        (
            {
                "dept_name": dept_name[d],
                "avg_salary": str(_round2(Decimal(sums[d]) / Decimal(counts[d]))),
            }
            for d in sums
        ),
        key=lambda r: (-Decimal(r["avg_salary"]), r["dept_name"]),
    )

    top = sorted(cur_dept, key=lambda e: (-cur_sal[e], e))[:5]
    q6 = [
        {
            "emp_no": e,
            "first_name": emp[e][2],
            "last_name": emp[e][3],
            "dept_name": dept_name[cur_dept[e]],
            "salary": cur_sal[e],
        }
        for e in top
    ]

    hires = Counter(e[5].year for e in ds.employees if 1985 <= e[5].year <= 1990)
    q7 = [{"hire_year": y, "hires": hires.get(y, 0)} for y in range(1985, 1991)]

    return {
        "q1_headcount_by_department": q1,
        "q4_avg_current_salary_by_department": q4,
        "q5_highest_avg_salary_department": q4[:1],
        "q6_top5_current_salaries": q6,
        "q7_hires_per_year_1985_1990": q7,
        "facts": {
            "employees_total": len(ds.employees),
            "current_employees": len(cur_dept),
            "salary_tie": ds.notes.get("salary_tie"),
            "data_as_of": DATA_AS_OF.isoformat(),
            "seed": SEED,
        },
    }
