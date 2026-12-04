"""Deterministic validation of the model's presentation choice against the actual result.

The model chooses layout, labels and field mappings only. Values always come from the
verified result rows; this module never computes chart data, it just checks the mapping and
falls back to a table (with a visible warning) when the mapping does not fit the data.
"""

from __future__ import annotations

from t2rtd.planner.models import PresentationSpec

MAX_PIE_SLICES = 8  # matches the 8-hue categorical palette
MAX_CARDS = 24
MAX_CATEGORIES = 60


def _is_numeric_column(name: str, columns: list[dict], rows: list[list]) -> bool:
    idx = next((i for i, c in enumerate(columns) if c["name"] == name), None)
    if idx is None:
        return False
    if columns[idx]["type"] in ("integer", "number"):
        return True
    vals = [r[idx] for r in rows if r[idx] is not None]
    return bool(vals) and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals)


def table_spec(title: str, value_format: str = "text") -> PresentationSpec:
    return PresentationSpec(
        type="table", title=title, x_field=None, y_fields=[], y_label=None,
        value_format=value_format, top_n=None, pie_denominator=None, card_fields=[],
    )


def validate_presentation(
    spec: PresentationSpec, columns: list[dict], rows: list[list], *, allow_top_n: bool
) -> tuple[PresentationSpec, list[str], list[list], dict]:
    """Returns (final_spec, warnings, rows_to_show, extras)."""
    warnings: list[str] = []
    extras: dict = {}
    names = [c["name"] for c in columns]

    # top_n only applies when re-presenting an earlier ordered result.
    if spec.top_n is not None:
        if not allow_top_n:
            warnings.append("Ignored a row cut-off that only applies to re-used results.")
            spec = spec.model_copy(update={"top_n": None})
        elif spec.top_n < 1:
            warnings.append("Ignored an invalid row cut-off.")
            spec = spec.model_copy(update={"top_n": None})
        else:
            extras["rows_before_top_n"] = len(rows)
            rows = rows[: spec.top_n]

    def fallback(reason: str) -> tuple[PresentationSpec, list[str], list[list], dict]:
        warnings.append(f"Showing a table instead of a {spec.type} chart: {reason}")
        return table_spec(spec.title, spec.value_format), warnings, rows, extras

    if spec.type == "table":
        return spec, warnings, rows, extras
    if not rows:
        return fallback("the query returned no rows.")

    referenced = ([spec.x_field] if spec.x_field else []) + spec.y_fields + spec.card_fields
    missing = [f for f in referenced if f not in names]
    if missing:
        return fallback(f"the chart refers to column(s) not in the result: {', '.join(missing)}.")

    if spec.type in ("bar", "line", "pie"):
        if not spec.x_field or not spec.y_fields:
            return fallback("the chart needs a label column and a value column.")
        non_numeric = [f for f in spec.y_fields if not _is_numeric_column(f, columns, rows)]
        if non_numeric:
            return fallback(f"value column(s) are not numeric: {', '.join(non_numeric)}.")
        if len(rows) > MAX_CATEGORIES:
            return fallback(f"{len(rows)} categories are too many to chart clearly.")

    if spec.type == "pie":
        if len(spec.y_fields) != 1:
            spec = spec.model_copy(update={"y_fields": spec.y_fields[:1]})
        vi = names.index(spec.y_fields[0])
        values = [r[vi] for r in rows]
        if any(v is None for v in values):
            return fallback("a pie chart cannot show missing values.")
        if any(v < 0 for v in values):
            return fallback("a pie chart cannot show negative values.")
        if sum(values) == 0:
            return fallback("all values are zero.")
        if len(rows) > MAX_PIE_SLICES:
            return fallback(f"{len(rows)} slices are too many for a pie chart.")
        if spec.pie_denominator is None:
            spec = spec.model_copy(update={"pie_denominator": "shown_rows"})
        if spec.pie_denominator == "all_rows" and "rows_before_top_n" in extras and extras["rows_before_top_n"] != len(rows):
            # Shares of a whole we are not showing would be misleading; state the truth instead.
            spec = spec.model_copy(update={"pie_denominator": "shown_rows"})
            warnings.append("Slice shares are within the slices shown, not of the full result.")
        extras["pie_total"] = sum(values)
        extras["pie_note"] = (
            f"Shares are of the {len(rows)} categories shown (total {sum(values):,})."
            if spec.pie_denominator == "shown_rows"
            else f"Shares are of all {len(rows)} categories (total {sum(values):,})."
        )

    if spec.type == "metric":
        if len(rows) != 1:
            return fallback(f"a single-value card needs exactly one row, got {len(rows)}.")
        if not spec.y_fields:
            return fallback("the card needs a value column.")

    if spec.type == "cards":
        if len(rows) > MAX_CARDS:
            return fallback(f"{len(rows)} records are too many for cards.")
        if not spec.x_field:
            return fallback("cards need a title column.")

    return spec, warnings, rows, extras


def answer_summary(spec: PresentationSpec, columns: list[dict], rows: list[list],
                   truncated: bool) -> str:
    """A short headline derived only from verified result values."""
    names = [c["name"] for c in columns]
    if not rows:
        return "The query ran successfully and returned no rows."

    def fmt(v):
        if isinstance(v, float):
            return f"{v:,.2f}"
        if isinstance(v, int) and not isinstance(v, bool):
            return f"{v:,}"
        return str(v)

    if spec.type == "metric" and spec.y_fields:
        val = rows[0][names.index(spec.y_fields[0])]
        label = rows[0][names.index(spec.x_field)] if spec.x_field in names else None
        prefix = "$" if spec.value_format == "currency_usd" else ""
        return f"{label}: {prefix}{fmt(val)}" if label is not None else f"{prefix}{fmt(val)}"
    n = f"{len(rows)} row{'s' if len(rows) != 1 else ''}"
    if truncated:
        n = f"First {n} (result truncated)"
    label_col = spec.x_field if spec.x_field in names else None
    if label_col is None:
        # Tables often have no x_field: label with the first text column(s) of the top row.
        text_cols = [c["name"] for c in columns if c["type"] == "text"][:2]
        label = " ".join(str(rows[0][names.index(c)]) for c in text_cols) if text_cols else None
    else:
        label = rows[0][names.index(label_col)]
    if label is not None and spec.y_fields and spec.y_fields[0] in names:
        prefix = "$" if spec.value_format == "currency_usd" else ""
        return f"{n}. First: {label} ({prefix}{fmt(rows[0][names.index(spec.y_fields[0])])})."
    return f"{n}."
