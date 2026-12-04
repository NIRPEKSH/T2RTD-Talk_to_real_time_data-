"""Schema discovery and the versioned semantic context.

Discovery is deliberately OFF the request path:
  * `t2rtd refresh-context` reads live metadata (as the restricted reader role, so it can
    only see what the API can see), merges the reviewed business context YAML, and writes a
    versioned JSON file.
  * The API loads that file once at startup and caches it. At startup it also compares the
    live structural fingerprint with the file and reports drift via /api/health, but it never
    silently rebuilds the context.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import yaml

SCHEMA = "hr"

_COLUMNS_SQL = """
SELECT c.table_name, c.column_name, c.data_type, c.is_nullable, c.ordinal_position,
       t.table_type
FROM information_schema.columns c
JOIN information_schema.tables t
  ON t.table_schema = c.table_schema AND t.table_name = c.table_name
WHERE c.table_schema = %s
ORDER BY c.table_name, c.ordinal_position
"""

_CONSTRAINTS_SQL = """
SELECT rel.relname AS table_name, con.contype,
       ARRAY(SELECT att.attname FROM unnest(con.conkey) WITH ORDINALITY k(n, ord)
             JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = k.n
             ORDER BY k.ord) AS columns,
       frel.relname AS ref_table,
       ARRAY(SELECT att.attname FROM unnest(con.confkey) WITH ORDINALITY k(n, ord)
             JOIN pg_attribute att ON att.attrelid = con.confrelid AND att.attnum = k.n
             ORDER BY k.ord) AS ref_columns
FROM pg_constraint con
JOIN pg_class rel ON rel.oid = con.conrelid
JOIN pg_namespace ns ON ns.oid = rel.relnamespace
LEFT JOIN pg_class frel ON frel.oid = con.confrelid
WHERE ns.nspname = %s AND con.contype IN ('p', 'f')
ORDER BY rel.relname, con.conname
"""


def discover(conn: psycopg.Connection, approved: list[str]) -> dict:
    relations: dict[str, dict] = {}
    with conn.cursor() as cur:
        cur.execute(_COLUMNS_SQL, (SCHEMA,))
        for table, column, dtype, nullable, _pos, ttype in cur.fetchall():
            if table not in approved:
                continue
            rel = relations.setdefault(
                table,
                {
                    "kind": "view" if ttype == "VIEW" else "table",
                    "columns": [],
                    "primary_key": [],
                    "foreign_keys": [],
                },
            )
            rel["columns"].append(
                {"name": column, "type": dtype, "nullable": nullable == "YES"}
            )
        cur.execute(_CONSTRAINTS_SQL, (SCHEMA,))
        for table, contype, cols, ref_table, ref_cols in cur.fetchall():
            if table not in relations:
                continue
            if contype == "p":
                relations[table]["primary_key"] = list(cols)
            elif ref_table in relations:
                relations[table]["foreign_keys"].append(
                    {"columns": list(cols), "references": f"{ref_table}({', '.join(ref_cols)})"}
                )
    return relations


def structural_fingerprint(relations: dict) -> str:
    canonical = json.dumps(relations, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def build_context(conn: psycopg.Connection, business_path: Path) -> dict:
    business = yaml.safe_load(business_path.read_text())
    approved = list(business["approved_relations"].keys())
    relations = discover(conn, approved)
    missing = sorted(set(approved) - set(relations))
    if missing:
        raise RuntimeError(
            f"Approved relations not visible to the reader role: {missing}. "
            "Run `t2rtd setup-db` first."
        )
    for name, rel in relations.items():
        rel["description"] = business["approved_relations"][name]
    fingerprint = structural_fingerprint({k: relations[k] for k in sorted(relations)})
    business_hash = hashlib.sha256(business_path.read_bytes()).hexdigest()[:12]
    return {
        "context_version": f"s{fingerprint}-b{business['version']}-{business_hash}",
        "schema_fingerprint": fingerprint,
        "business_version": business["version"],
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "dialect": business["dialect"],
        "schema": business["schema"],
        "relations": relations,
        "conventions": business["conventions"],
        "definitions": business["definitions"],
        "join_rules": business["join_rules"],
        "tie_breaking": business["tie_breaking"],
        "synonyms": business["synonyms"],
        "unsupported_or_ambiguous": business["unsupported_or_ambiguous"],
        "examples": business["examples"],
    }


@dataclass(frozen=True)
class SemanticContext:
    raw: dict

    @property
    def version(self) -> str:
        return self.raw["context_version"]

    @property
    def relations(self) -> dict[str, dict]:
        return self.raw["relations"]

    def columns_of(self, relation: str) -> set[str]:
        return {c["name"] for c in self.relations[relation]["columns"]}

    def all_columns(self) -> set[str]:
        return {c["name"] for r in self.relations.values() for c in r["columns"]}

    def column_types(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for r in self.relations.values():
            for c in r["columns"]:
                out[c["name"]] = c["type"]
        return out

    def prompt_text(self) -> str:
        """Compact, deterministic rendering for the planner prompt (cache friendly)."""
        r = self.raw
        lines = [f"Dialect: PostgreSQL. All relations are in schema `{r['schema']}`, which is the search_path; refer to them unqualified.", ""]
        lines.append("## Relations")
        for name in sorted(r["relations"]):
            rel = r["relations"][name]
            cols = ", ".join(f"{c['name']} {c['type']}" for c in rel["columns"])
            lines.append(f"- {name} ({rel['kind']}): {rel['description']}")
            lines.append(f"  columns: {cols}")
            if rel["primary_key"]:
                lines.append(f"  primary key: ({', '.join(rel['primary_key'])})")
            for fk in rel["foreign_keys"]:
                lines.append(f"  foreign key: ({', '.join(fk['columns'])}) -> {fk['references']}")
        for title, key in (
            ("Conventions", "conventions"),
            ("Join rules", "join_rules"),
            ("Tie breaking", "tie_breaking"),
        ):
            lines += ["", f"## {title}"] + [f"- {x}" for x in r[key]]
        lines += ["", "## Business definitions"]
        lines += [f"- {k}: {v}" for k, v in r["definitions"].items()]
        lines += ["", "## Synonyms"]
        lines += [f"- {k} -> {v}" for k, v in r["synonyms"].items()]
        lines += ["", "## Unsupported or ambiguous terms (ask for clarification)"]
        lines += [f"- {x['term']}: {x['reason']}" for x in r["unsupported_or_ambiguous"]]
        lines += ["", "## Reviewed examples"]
        for ex in r["examples"]:
            lines.append(f"- Q: {ex['question']}")
            lines.append(f"  SQL: {ex['sql']}")
            if ex.get("params"):
                lines.append(f"  params: {json.dumps(ex['params'])}")
        return "\n".join(lines)


def load_context(path: Path) -> SemanticContext:
    if not path.exists():
        raise FileNotFoundError(
            f"Semantic context {path} not found. Run `uv run t2rtd refresh-context`."
        )
    return SemanticContext(json.loads(path.read_text()))
