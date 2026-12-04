"""Demo-only fault injection for the repair path.

Takes a valid planned query and deliberately breaks it so it still PASSES the SQL policy but
FAILS at execution with a repairable error. Responses produced this way are labelled
`fault_injection`, and the UI shows "Injected fault (demo)". It is never applied unless the
request asks for it and the server enables it.
"""

from __future__ import annotations

import pglast
from pglast import ast

from t2rtd.sqlpolicy import _walk


def inject_undefined_column(sql: str, relation_columns: dict[str, set[str]]) -> tuple[str, str]:
    """Swap one column qualifier to another alias whose relation lacks that column, e.g.
    `d.dept_name` -> `cde.dept_name` (PostgreSQL error 42703 undefined_column).
    Falls back to a division-by-zero probe (22012) if no such swap exists."""
    root = pglast.parse_sql(sql)[0].stmt
    alias_rel: dict[str, str] = {}
    for node in _walk(root):
        if isinstance(node, ast.RangeVar) and node.relname in relation_columns:
            alias = node.alias.aliasname if node.alias else node.relname
            alias_rel[alias] = node.relname
    refs = [
        n for n in _walk(root)
        if isinstance(n, ast.ColumnRef) and len(n.fields) == 2
        and isinstance(n.fields[1], ast.String) and n.fields[0].sval in alias_rel
    ]
    for ref in sorted(refs, key=lambda r: r.location):
        qual, col = ref.fields[0].sval, ref.fields[1].sval
        for other, rel in alias_rel.items():
            if other != qual and col not in relation_columns[rel]:
                loc = ref.location
                if sql[loc: loc + len(qual) + 1] == f"{qual}.":
                    broken = sql[:loc] + f"{other}." + sql[loc + len(qual) + 1:]
                    return broken, f"replaced {qual}.{col} with {other}.{col}"
    probe = f"SELECT * FROM (\n{sql}\n) AS t2rtd_fault_probe WHERE 1 / 0 = 1"
    return probe, "wrapped the query in a division-by-zero probe"
