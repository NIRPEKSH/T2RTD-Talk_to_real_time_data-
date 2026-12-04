"""Deterministic SQL policy: the model proposes SQL, this module decides whether it may run.

Parsing uses pglast, which embeds libpg_query, i.e. PostgreSQL's own parser. That removes the
classic "validator parses it one way, the database another" gap.

The check is an allowlist over the full AST, applied recursively (CTEs, subqueries, set
operations, nested expressions, window clauses, ...):
  * exactly one statement, and it must be a plain SELECT;
  * every AST node type must be on an allowlist (so INSERT/UPDATE/DELETE/MERGE, modifying
    CTEs, DDL, COPY, DO, CALL, SET, function-in-FROM, TABLESAMPLE, etc. are rejected by
    construction, not by a denylist);
  * no SELECT INTO, no FOR UPDATE/SHARE, no WITH RECURSIVE;
  * relations must be approved (schema `hr` or unqualified) or a CTE defined in the query;
  * column references must be approved columns or names defined inside the query (aliases,
    CTE / derived-table columns); system columns such as ctid/xmin are rejected;
  * function calls and type casts must be on allowlists;
  * $n parameters must be numbered 1..len(params) and each supplied param must be used.

The database role is independently restricted (read-only, SELECT on approved relations,
timeout), so a validator bug alone is not enough to modify data.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pglast
from pglast import ast
from pglast.enums import SQLValueFunctionOp

MAX_SQL_CHARS = 8000

ALLOWED_NODES: set[type] = {
    ast.RawStmt, ast.SelectStmt, ast.ResTarget, ast.ColumnRef, ast.String, ast.Integer,
    ast.Float, ast.Boolean, ast.A_Const, ast.A_Expr, ast.BoolExpr, ast.FuncCall, ast.TypeCast,
    ast.TypeName, ast.RangeVar, ast.JoinExpr, ast.Alias, ast.SortBy, ast.A_Star, ast.SubLink,
    ast.CaseExpr, ast.CaseWhen, ast.CoalesceExpr, ast.NullTest, ast.BooleanTest,
    ast.WithClause, ast.CommonTableExpr, ast.RangeSubselect, ast.ParamRef,
    ast.SQLValueFunction, ast.WindowDef, ast.MinMaxExpr, ast.GroupingSet,
}

ALLOWED_FUNCTIONS: set[str] = {
    # aggregates
    "count", "sum", "avg", "min", "max", "stddev", "stddev_samp", "stddev_pop", "variance",
    "var_samp", "var_pop", "percentile_cont", "percentile_disc", "mode", "string_agg",
    "bool_and", "bool_or",
    # window
    "row_number", "rank", "dense_rank", "percent_rank", "cume_dist", "ntile", "lag", "lead",
    "first_value", "last_value",
    # numeric
    "round", "abs", "ceil", "ceiling", "floor", "trunc", "nullif",
    # text
    "lower", "upper", "initcap", "length", "char_length", "concat", "concat_ws", "btrim",
    "ltrim", "rtrim", "substring", "substr", "left", "right", "position", "replace",
    # date/time
    "extract", "date_part", "date_trunc", "age", "make_date", "to_char",
}

ALLOWED_TYPES: set[str] = {
    "int", "int2", "int4", "int8", "integer", "bigint", "smallint", "numeric", "decimal",
    "float4", "float8", "real", "text", "varchar", "bpchar", "char", "date", "timestamp",
    "timestamptz", "interval", "bool", "boolean",
}

ALLOWED_SQL_VALUE_FUNCS = {
    SQLValueFunctionOp.SVFOP_CURRENT_DATE,
    SQLValueFunctionOp.SVFOP_CURRENT_TIMESTAMP,
    SQLValueFunctionOp.SVFOP_CURRENT_TIMESTAMP_N,
}

SYSTEM_COLUMNS = {"ctid", "xmin", "xmax", "cmin", "cmax", "tableoid", "oid"}


@dataclass
class Violation:
    code: str
    message: str


@dataclass
class ValidationResult:
    ok: bool
    violations: list[Violation] = field(default_factory=list)
    relations: set[str] = field(default_factory=set)
    functions: set[str] = field(default_factory=set)

    def summary(self) -> str:
        return "; ".join(f"{v.code}: {v.message}" for v in self.violations)


class SqlPolicy:
    def __init__(self, relations: dict[str, set[str]], schema: str = "hr"):
        self.relations = relations
        self.schema = schema
        self.columns = set().union(*relations.values()) if relations else set()

    @classmethod
    def from_context(cls, ctx) -> SqlPolicy:
        return cls({name: ctx.columns_of(name) for name in ctx.relations}, ctx.raw["schema"])

    def validate(self, sql: str, n_params: int = 0) -> ValidationResult:
        res = ValidationResult(ok=False)
        v = res.violations
        if not sql or not sql.strip():
            v.append(Violation("empty", "No SQL was provided."))
            return res
        if len(sql) > MAX_SQL_CHARS:
            v.append(Violation("too_long", f"SQL exceeds {MAX_SQL_CHARS} characters."))
            return res
        try:
            stmts = pglast.parse_sql(sql)
        except pglast.parser.ParseError as exc:
            v.append(Violation("parse_error", f"SQL does not parse: {exc}"))
            return res
        if len(stmts) != 1:
            v.append(Violation("multiple_statements", f"Expected one statement, got {len(stmts)}."))
            return res
        root = stmts[0].stmt
        if not isinstance(root, ast.SelectStmt):
            v.append(Violation("not_select", f"Only SELECT is allowed, got {type(root).__name__}."))
            return res
        if root.valuesLists:
            v.append(Violation("values_only", "Bare VALUES statements are not allowed."))

        defined_names = self._collect_defined_names(root)
        cte_names = defined_names["ctes"]
        local_cols = defined_names["columns"]
        rel_aliases = defined_names["aliases"] | cte_names | set(self.relations)
        params_seen: set[int] = set()

        for node in _walk(root):
            t = type(node)
            if t not in ALLOWED_NODES:
                v.append(Violation("node_not_allowed", f"SQL construct {t.__name__} is not allowed."))
                continue
            if t is ast.SelectStmt:
                if node.intoClause is not None:
                    v.append(Violation("select_into", "SELECT INTO is not allowed."))
                if node.lockingClause:
                    v.append(Violation("locking_clause", "FOR UPDATE/SHARE is not allowed."))
                if node.withClause is not None and node.withClause.recursive:
                    v.append(Violation("recursive_cte", "WITH RECURSIVE is not allowed."))
            elif t is ast.CommonTableExpr:
                if not isinstance(node.ctequery, ast.SelectStmt):
                    v.append(Violation("modifying_cte", "Only SELECT is allowed inside WITH."))
            elif t is ast.RangeVar:
                self._check_relation(node, cte_names, res)
            elif t is ast.ColumnRef:
                self._check_column(node, local_cols, rel_aliases, v)
            elif t is ast.FuncCall:
                self._check_function(node, res)
            elif t is ast.TypeName:
                name = node.names[-1].sval.lower()
                schema = node.names[0].sval.lower() if len(node.names) > 1 else "pg_catalog"
                if schema != "pg_catalog" or name not in ALLOWED_TYPES or node.setof:
                    v.append(Violation("type_not_allowed", f"Type {name!r} is not allowed."))
            elif t is ast.SQLValueFunction:
                if node.op not in ALLOWED_SQL_VALUE_FUNCS:
                    v.append(Violation("function_not_allowed", f"{node.op.name} is not allowed."))
            elif t is ast.ParamRef:
                params_seen.add(node.number)

        expected = set(range(1, n_params + 1))
        if params_seen - expected:
            v.append(Violation("param_mismatch", f"SQL uses ${max(params_seen)} but only {n_params} params were supplied."))
        elif expected - params_seen:
            v.append(Violation("param_mismatch", "A supplied parameter is never used in the SQL."))

        res.ok = not v
        return res

    # -- helpers ---------------------------------------------------------------------------

    def _collect_defined_names(self, root: ast.Node) -> dict[str, set[str]]:
        ctes: set[str] = set()
        cols: set[str] = set()
        aliases: set[str] = set()
        for node in _walk(root):
            if isinstance(node, ast.CommonTableExpr):
                ctes.add(node.ctename.lower())
                for c in node.aliascolnames or ():
                    cols.add(c.sval.lower())
            elif isinstance(node, ast.ResTarget) and node.name:
                cols.add(node.name.lower())
            elif isinstance(node, ast.Alias):
                aliases.add(node.aliasname.lower())
                for c in node.colnames or ():
                    cols.add(c.sval.lower())
        return {"ctes": ctes, "columns": cols, "aliases": aliases}

    def _check_relation(self, node: ast.RangeVar, ctes: set[str], res: ValidationResult) -> None:
        name = node.relname.lower()
        if node.catalogname:
            res.violations.append(Violation("relation_not_allowed", "Cross-database names are not allowed."))
            return
        if node.schemaname:
            if node.schemaname.lower() != self.schema or name not in self.relations:
                res.violations.append(
                    Violation("relation_not_allowed", f"Relation {node.schemaname}.{name} is not approved.")
                )
                return
        elif name not in self.relations and name not in ctes:
            res.violations.append(Violation("relation_not_allowed", f"Relation {name!r} is not approved."))
            return
        if not node.inh:
            res.violations.append(Violation("node_not_allowed", "ONLY is not allowed."))
        res.relations.add(name)

    def _check_column(self, node: ast.ColumnRef, local_cols: set[str], rel_aliases: set[str], v) -> None:
        fields = node.fields
        last = fields[-1]
        if isinstance(last, ast.A_Star):
            names = [f.sval.lower() for f in fields[:-1]]
        else:
            names = [f.sval.lower() for f in fields]
            col = names[-1]
            if col in SYSTEM_COLUMNS:
                v.append(Violation("column_not_allowed", f"System column {col!r} is not allowed."))
                return
            if col not in self.columns and col not in local_cols:
                v.append(Violation("column_not_allowed", f"Column {col!r} is not an approved column."))
                return
            names = names[:-1]
        # qualifiers: [rel] or [schema, rel]
        if len(names) == 1 and names[0] not in rel_aliases:
            v.append(Violation("column_not_allowed", f"Unknown relation qualifier {names[0]!r}."))
        elif len(names) == 2 and (names[0] != self.schema or names[1] not in self.relations):
            v.append(Violation("column_not_allowed", f"Qualifier {'.'.join(names)!r} is not approved."))
        elif len(names) > 2:
            v.append(Violation("column_not_allowed", "Over-qualified column reference."))

    def _check_function(self, node: ast.FuncCall, res: ValidationResult) -> None:
        parts = [p.sval.lower() for p in node.funcname]
        name = parts[-1]
        schema_ok = len(parts) == 1 or (len(parts) == 2 and parts[0] == "pg_catalog")
        if not schema_ok or name not in ALLOWED_FUNCTIONS:
            res.violations.append(
                Violation("function_not_allowed", f"Function {'.'.join(parts)!r} is not allowed.")
            )
            return
        if node.func_variadic:
            res.violations.append(Violation("function_not_allowed", "VARIADIC calls are not allowed."))
        res.functions.add(name)


def _walk(node):
    """Yield every AST node (depth-first), including nodes nested in lists/tuples."""
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, (list, tuple)):
            stack.extend(cur)
            continue
        if not isinstance(cur, ast.Node):
            continue
        yield cur
        for attr in cur.__slots__:
            if attr in ("location", "stmt_location", "stmt_len"):
                continue
            val = getattr(cur, attr, None)
            if isinstance(val, (ast.Node, list, tuple)):
                stack.append(val)


def pretty(sql: str) -> str:
    try:
        return pglast.prettify(sql)
    except Exception:  # display helper only
        return sql
