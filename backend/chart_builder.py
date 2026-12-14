"""
Chart suggestion and data-preparation engine.

Given an Excel workbook (sheets -> DataFrames) and optionally a question,
this module:
  1. Analyses the data to suggest the most informative chart types.
  2. Prepares ready-to-render Chart.js payloads for the frontend.
  3. Exposes `build_chart` and `auto_chart_from_question` helpers.

Supported chart types
---------------------
bar         - categorical column vs numeric column(s)
grouped_bar - multi-series bar comparison
line        - date/ordered column vs numeric column(s)
pie         - distribution of a categorical column
scatter     - two numeric columns
histogram   - single numeric column value distribution
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd

from backend.excel_reader import _serialize_cell

# ---------------------------------------------------------------------------
# Colour palette used by Chart.js (matches the UI theme)
# ---------------------------------------------------------------------------
_PALETTE = [
    "rgba(99,102,241,0.82)",   # indigo
    "rgba(34,211,238,0.82)",   # cyan
    "rgba(168,85,247,0.82)",   # violet
    "rgba(52,211,153,0.82)",   # green
    "rgba(251,191,36,0.82)",   # yellow
    "rgba(248,113,113,0.82)",  # red
    "rgba(14,165,233,0.82)",   # sky
    "rgba(251,146,60,0.82)",   # orange
    "rgba(167,139,250,0.82)",  # purple
    "rgba(94,234,212,0.82)",   # teal
]
_BORDER_PALETTE = [c.replace("0.82", "1") for c in _PALETTE]

# Column patterns that are index/serial columns - never use as a default chart metric
_INDEX_COL_RE = re.compile(
    r"^(sl\.?\s*no\.?|sr\.?\s*no\.?|s\.?\s*no\.?|no\.?|id|row\s*no|index|#)$",
    re.IGNORECASE,
)

_SUMMARY_LABELS = {"total", "grand total", "sub total", "subtotal", "overall"}


def _is_index_col(col_name: str) -> bool:
    return bool(_INDEX_COL_RE.match(str(col_name).strip()))


def _metric_num_cols(df: pd.DataFrame) -> List[str]:
    """Numeric columns that are actual metrics (not serial-number cols)."""
    return [c for c in df.select_dtypes(include="number").columns if not _is_index_col(c)]


def _resolve_col(df: pd.DataFrame, col_name: str) -> str:
    """Resolve a column name cleanly, ignoring surrounding whitespace/case differences."""
    if col_name in df.columns:
        return col_name
    target = str(col_name).strip().lower()
    for c in df.columns:
        if str(c).strip().lower() == target:
            return c
    raise ValueError(f"Column '{col_name}' not found in worksheet.")


def _safe_label(val: Any) -> str:
    s = _serialize_cell(val)
    if s is None:
        return "N/A"
    return str(s)[:60]


def _format_num(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "N/A"
    fval = float(value)
    if fval.is_integer():
        return f"{int(fval):,}"
    return f"{fval:,.2f}".rstrip("0").rstrip(".")


def _is_date_like(series: pd.Series) -> bool:
    """Return True if the column looks like dates / ordered periods."""
    dtype_str = str(series.dtype)
    if "datetime" in dtype_str:
        return True
    sample = series.dropna().astype(str).head(10)
    date_patterns = [
        r"\d{4}-\d{2}-\d{2}",    # 2024-04-01
        r"\d{2}/\d{2}/\d{4}",    # 01/04/2024
        r"[A-Za-z]{3}-\d{2}",    # Apr-25
        r"Q[1-4]\s*\d{4}",       # Q1 2024
        r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b",
        r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\b",
    ]
    hits = sum(
        1
        for v in sample
        if any(re.search(p, v, re.IGNORECASE) for p in date_patterns)
    )
    return hits >= min(2, len(sample)) and len(sample) > 0


def _is_month_col(series: pd.Series) -> bool:
    """Return True if the column looks like a 'Month' column."""
    name_lower = str(series.name).strip().lower()
    if "month" in name_lower or "period" in name_lower:
        return True
    return _is_date_like(series)


def _cardinality(series: pd.Series, dropna: bool = True) -> int:
    s = series.dropna() if dropna else series
    return int(s.nunique())


def _extract_col_tokens(col_name: str) -> set:
    return set(re.findall(r"[a-z0-9]+", str(col_name).strip().lower()))


def _normalize_chart_question(question: str) -> str:
    """Expand common business synonyms so chart axis selection matches workbook headers."""
    normalizations = [
        (r"\brevenue\b", "sales"),
        (r"\bturnover\b", "sales"),
        (r"\bcustomers?\b", "clients"),
        (r"\bexpenditure\b", "cost"),
        (r"\bspending\b", "cost"),
    ]
    out = question
    for pat, repl in normalizations:
        out = re.sub(pat, repl, out, flags=re.IGNORECASE)
    return out


def _question_col_scores(question: str, df: pd.DataFrame) -> Dict[str, float]:
    """
    Score each metric column in df by how well it matches the question text.
    Returns {col_name: score} for metric (non-index) numeric columns.
    """
    norm_q = _normalize_chart_question(question)
    q_lower = norm_q.lower()
    q_tokens = set(re.findall(r"[a-z0-9]+", q_lower))
    scores: Dict[str, float] = {}
    metric_cols = _metric_num_cols(df)
    for col in metric_cols:
        col_clean = str(col).strip().lower()
        col_tokens = _extract_col_tokens(col_clean)
        overlap = q_tokens & col_tokens
        if not overlap:
            scores[col] = 0.0
            continue
        exact_phrase = bool(re.search(rf"(?<![a-z0-9]){re.escape(col_clean)}(?![a-z0-9])", q_lower))
        all_tokens_present = col_tokens <= q_tokens
        score = float(len(overlap))
        if all_tokens_present:
            score += 4.0 + len(col_tokens)
        if exact_phrase:
            score += 6.0
        # Prefer aggregate "Total ..." metric columns over partial sub-streams when tied
        if col_clean.startswith("total "):
            score += 0.5
        scores[col] = score
    return scores


def _pick_y_cols(question: str, df: pd.DataFrame, max_y: int = 3) -> List[str]:
    """
    Pick the best Y-axis metric columns for a chart, guided by question keywords.
    Splits compound metric clauses ('Total sales and Profit') to avoid polluting
    exact matches with unrelated partial matches.
    """
    metric_cols = _metric_num_cols(df)
    if not metric_cols:
        return []

    if question.strip():
        clauses = [
            part.strip()
            for part in re.split(r"\b(?:and|&|vs\.?|versus)\b|,", question, flags=re.IGNORECASE)
            if part.strip()
        ]
        selected: List[str] = []
        if len(clauses) > 1:
            for clause in clauses:
                c_scores = _question_col_scores(clause, df)
                best_col, best_score = max(c_scores.items(), key=lambda x: x[1], default=(None, 0.0))
                if best_col is not None and best_score > 0 and best_col not in selected:
                    selected.append(best_col)
            if selected:
                return selected[:max_y]

    scores = _question_col_scores(question, df)
    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    positive = [(c, s) for c, s in ranked if s > 0]
    if positive:
        # If there is a strong/exact match (>= 5.0), keep only strong matches
        # instead of adding low-score partial matches like "Delivery Sales".
        strong = [c for c, s in positive if s >= 5.0]
        if strong:
            return strong[:max_y]
        return [positive[0][0]]

    return [ranked[0][0]] if ranked else []


# ---------------------------------------------------------------------------
# Suggestion engine
# ---------------------------------------------------------------------------

def suggest_charts(
    sheets: Dict[str, pd.DataFrame],
    question: Optional[str] = None,
    max_suggestions: int = 6,
    sheet_name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Return a ranked list of chart suggestions across all sheets (or a single sheet).
    """
    suggestions: List[Dict[str, Any]] = []
    q_lower = (question or "").lower()

    if sheet_name is not None:
        if sheet_name not in sheets:
            raise ValueError(f"Sheet '{sheet_name}' not found in workbook.")
        target_sheets = {sheet_name: sheets[sheet_name]}
    else:
        target_sheets = sheets

    for sname, df in target_sheets.items():
        if df.empty or len(df.columns) < 2:
            continue

        num_cols = _metric_num_cols(df)
        cat_cols = [
            c for c in df.select_dtypes(exclude="number").columns
            if 2 <= _cardinality(df[c]) <= 50 and not _is_index_col(c)
        ]
        date_cols = [c for c in df.columns if _is_month_col(df[c]) and not _is_index_col(c)]
        low_cat_cols = [c for c in cat_cols if _cardinality(df[c]) <= 12]

        if not num_cols:
            continue

        y_question = question or ""
        y_cols_ranked = _pick_y_cols(y_question, df, max_y=3)
        best_y = y_cols_ranked[:1] if y_cols_ranked else num_cols[:1]

        # --- Line: date/month x numeric(s) ---
        if date_cols and num_cols:
            date_col = date_cols[0]
            y_line = y_cols_ranked[:2] if y_cols_ranked else num_cols[:2]
            priority = 92
            if any(t in q_lower for t in _extract_col_tokens(date_col)):
                priority += 10
            if any(any(t in q_lower for t in _extract_col_tokens(c)) for c in y_line):
                priority += 10
            suggestions.append({
                "type": "line",
                "sheet": sname,
                "x_col": date_col,
                "y_cols": y_line,
                "agg": "sum",
                "title": f"{', '.join(y_line)} over {date_col}",
                "description": f"Line chart showing trend of {', '.join(y_line)}.",
                "priority": priority,
            })

        # --- Bar: categorical x numeric ---
        if cat_cols:
            best_cat = date_cols[0] if date_cols and date_cols[0] in cat_cols else min(
                cat_cols, key=lambda c: _cardinality(df[c])
            )
            priority = 90
            if any(t in q_lower for t in _extract_col_tokens(best_cat)):
                priority += 10
            if any(t in q_lower for t in _extract_col_tokens(best_y[0])):
                priority += 10
            suggestions.append({
                "type": "bar",
                "sheet": sname,
                "x_col": best_cat,
                "y_cols": best_y,
                "agg": "sum",
                "title": f"{best_y[0]} by {best_cat}",
                "description": f"Bar chart of {best_y[0]} grouped by {best_cat}.",
                "priority": priority,
            })

        # --- Pie: low-cardinality categorical distribution ---
        if low_cat_cols and num_cols:
            pie_choice = None
            pie_num = None
            for pie_cat in low_cat_cols:
                for candidate in y_cols_ranked + [c for c in num_cols if c not in y_cols_ranked]:
                    grouped = _aggregate_series(
                        df, pie_cat, [candidate], agg="sum", max_groups=max(len(df), 1)
                    )
                    values = grouped[candidate].dropna()
                    if not values.empty and values.ge(0).all() and values.gt(0).any():
                        pie_choice = pie_cat
                        pie_num = candidate
                        break
                if pie_choice:
                    break
            if pie_choice and pie_num:
                suggestions.append({
                    "type": "pie",
                    "sheet": sname,
                    "x_col": pie_choice,
                    "y_cols": [pie_num],
                    "agg": "sum",
                    "title": f"Distribution of {pie_num} by {pie_choice}",
                    "description": f"Pie chart of {pie_num} share per {pie_choice}.",
                    "priority": 75,
                })

        # --- Scatter: two numeric columns ---
        if len(num_cols) >= 2:
            suggestions.append({
                "type": "scatter",
                "sheet": sname,
                "x_col": num_cols[0],
                "y_cols": [num_cols[1]],
                "agg": "sum",
                "title": f"{num_cols[1]} vs {num_cols[0]}",
                "description": "Scatter plot to explore correlation.",
                "priority": 65,
            })

        # --- Histogram: single numeric distribution ---
        if num_cols:
            suggestions.append({
                "type": "histogram",
                "sheet": sname,
                "x_col": best_y[0],
                "y_cols": [],
                "agg": "count",
                "title": f"Distribution of {best_y[0]}",
                "description": f"Frequency distribution of {best_y[0]}.",
                "priority": 60,
            })

    suggestions.sort(key=lambda s: s["priority"], reverse=True)
    return suggestions[:max_suggestions]


# ---------------------------------------------------------------------------
# Chart data builders
# ---------------------------------------------------------------------------

def _aggregate_series(
    df: pd.DataFrame,
    x_col: str,
    y_cols: List[str],
    agg: str = "sum",
    max_groups: int = 40,
) -> pd.DataFrame:
    """Group `df` by `x_col` and aggregate `y_cols` while preserving natural order."""
    agg_fn = {"sum": "sum", "mean": "mean", "count": "count"}.get(agg, "sum")
    work = df.copy()
    # Filter summary rows like "Total" / "Grand Total" if present in categorical x_col
    work = work[~work[x_col].astype(str).str.strip().str.lower().isin(_SUMMARY_LABELS)]
    if work.empty:
        work = df.copy()

    if agg_fn == "count" and x_col in y_cols:
        grouped = work.groupby(x_col, dropna=False).size().reset_index(name="__count__")
        for col in y_cols:
            grouped[col] = grouped["__count__"]
        grouped = grouped.drop(columns=["__count__"])
    else:
        if x_col in y_cols:
            raise ValueError("X-axis and Y-axis must be different columns.")
        if agg_fn in {"sum", "mean"}:
            for col in y_cols:
                numeric = pd.to_numeric(work[col], errors="coerce")
                if numeric.dropna().empty:
                    raise ValueError(f"Column '{col}' must be numeric for '{agg_fn}' aggregation.")
                work[col] = numeric
        grouped = work.groupby(x_col, dropna=False)[y_cols].agg(agg_fn).reset_index()

    original_order = [str(v) for v in work[x_col].dropna().unique()]
    order_map = {v: i for i, v in enumerate(original_order)}
    grouped["_sort_key"] = grouped[x_col].astype(str).map(order_map).fillna(999999)
    grouped = grouped.sort_values("_sort_key").drop(columns=["_sort_key"]).reset_index(drop=True)
    return grouped.head(max_groups)


def _build_bar_data(
    df: pd.DataFrame,
    x_col: str,
    y_cols: List[str],
    *,
    max_groups: int = 40,
    agg: str = "sum",
) -> Tuple[Dict[str, Any], pd.DataFrame]:
    grouped = _aggregate_series(df, x_col, y_cols, agg=agg, max_groups=max_groups)
    labels = [_safe_label(v) for v in grouped[x_col]]
    datasets = []
    for i, col in enumerate(y_cols):
        datasets.append({
            "label": str(col).strip(),
            "data": [round(float(v), 4) if pd.notna(v) else 0 for v in grouped[col]],
            "backgroundColor": _PALETTE[i % len(_PALETTE)],
            "borderColor": _BORDER_PALETTE[i % len(_BORDER_PALETTE)],
            "borderWidth": 1,
        })
    return {"type": "bar", "data": {"labels": labels, "datasets": datasets}}, grouped


def _build_line_data(
    df: pd.DataFrame,
    x_col: str,
    y_cols: List[str],
    *,
    max_points: int = 60,
    agg: str = "sum",
) -> Tuple[Dict[str, Any], pd.DataFrame]:
    if df[x_col].duplicated().any():
        work = _aggregate_series(df, x_col, y_cols, agg=agg, max_groups=max_points)
    else:
        if x_col in y_cols:
            raise ValueError("X-axis and Y-axis must be different columns.")
        work = df[[x_col] + y_cols].dropna(subset=[x_col]).copy()
        for col in y_cols:
            numeric = pd.to_numeric(work[col], errors="coerce")
            if numeric.dropna().empty:
                raise ValueError(f"Column '{col}' must be numeric for line charts.")
            work[col] = numeric
        work = work.head(max_points).reset_index(drop=True)

    if _is_month_col(work[x_col]):
        values = work[x_col]
        parsed_dates = pd.to_datetime(values, format="mixed", errors="coerce")
        if parsed_dates.notna().all():
            work = work.assign(__period_order=parsed_dates).sort_values(
                "__period_order", kind="stable"
            ).drop(columns="__period_order").reset_index(drop=True)
        else:
            month_order = {
                name: month
                for month, names in enumerate(
                    [
                        ("jan", "january"), ("feb", "february"), ("mar", "march"),
                        ("apr", "april"), ("may",), ("jun", "june"), ("jul", "july"),
                        ("aug", "august"), ("sep", "sept", "september"),
                        ("oct", "october"), ("nov", "november"), ("dec", "december"),
                    ],
                    start=1,
                )
                for name in names
            }
            month_numbers = values.astype(str).str.strip().str.lower().map(month_order)
            if month_numbers.notna().all():
                work = work.assign(__period_order=month_numbers).sort_values(
                    "__period_order", kind="stable"
                ).drop(columns="__period_order").reset_index(drop=True)

    labels = [_safe_label(v) for v in work[x_col]]
    datasets = []
    for i, col in enumerate(y_cols):
        datasets.append({
            "label": str(col).strip(),
            "data": [round(float(v), 4) if pd.notna(v) else None for v in work[col]],
            "borderColor": _BORDER_PALETTE[i % len(_BORDER_PALETTE)],
            "backgroundColor": _PALETTE[i % len(_PALETTE)],
            "fill": False,
            "tension": 0.3,
            "pointRadius": 4,
            "borderWidth": 2.5,
        })
    return {"type": "line", "data": {"labels": labels, "datasets": datasets}}, work


def _build_pie_data(
    df: pd.DataFrame,
    x_col: str,
    y_col: str,
    *,
    max_slices: int = 12,
    agg: str = "sum",
) -> Tuple[Dict[str, Any], pd.DataFrame]:
    grouped = _aggregate_series(df, x_col, [y_col], agg=agg, max_groups=max(len(df), 1))
    if (grouped[y_col].dropna() < 0).any():
        raise ValueError(
            f"Pie charts cannot represent negative values in '{y_col}'. Try a bar chart instead."
        )
    grouped = grouped[grouped[y_col].fillna(0) > 0]
    if grouped.empty:
        raise ValueError(f"No positive values available in '{y_col}' for a pie chart.")

    if len(grouped) > max_slices:
        visible = grouped.nlargest(max_slices - 1, y_col)
        remaining = grouped.drop(index=visible.index)
        other = pd.DataFrame(
            [{x_col: "Other (remaining)", y_col: remaining[y_col].sum()}]
        )
        grouped = pd.concat([visible, other], ignore_index=True)
    else:
        grouped = grouped.nlargest(max_slices, y_col).reset_index(drop=True)

    labels = [_safe_label(v) for v in grouped[x_col]]
    data = [round(float(v), 4) if pd.notna(v) else 0 for v in grouped[y_col]]
    return (
        {
            "type": "pie",
            "data": {
                "labels": labels,
                "datasets": [{
                    "label": str(y_col).strip(),
                    "data": data,
                    "backgroundColor": [_PALETTE[i % len(_PALETTE)] for i in range(len(labels))],
                    "borderColor": [_BORDER_PALETTE[i % len(_BORDER_PALETTE)] for i in range(len(labels))],
                    "borderWidth": 1,
                }],
            },
        },
        grouped,
    )


def _build_scatter_data(
    df: pd.DataFrame,
    x_col: str,
    y_col: str,
    *,
    max_points: int = 200,
) -> Tuple[Dict[str, Any], pd.DataFrame]:
    if x_col == y_col:
        raise ValueError("Scatter plot requires two different numeric columns.")
    work = df[[x_col, y_col]].copy()
    work[x_col] = pd.to_numeric(work[x_col], errors="coerce")
    work[y_col] = pd.to_numeric(work[y_col], errors="coerce")
    work = work.dropna().head(max_points)
    if work.empty:
        raise ValueError("Scatter plot requires numeric values in both X and Y columns.")
    points = [
        {"x": round(float(r[x_col]), 4), "y": round(float(r[y_col]), 4)}
        for _, r in work.iterrows()
    ]
    return (
        {
            "type": "scatter",
            "data": {
                "datasets": [{
                    "label": f"{y_col} vs {x_col}",
                    "data": points,
                    "backgroundColor": _PALETTE[0],
                    "borderColor": _BORDER_PALETTE[0],
                    "pointRadius": 4.5,
                }]
            },
        },
        work,
    )


def _build_histogram_data(
    df: pd.DataFrame,
    x_col: str,
    *,
    bins: int = 15,
) -> Tuple[Dict[str, Any], pd.DataFrame]:
    series = pd.to_numeric(df[x_col], errors="coerce").dropna()
    if series.empty:
        raise ValueError(f"Column '{x_col}' must contain numeric values for a histogram.")
    effective_bins = min(bins, max(3, int(series.nunique())))
    counts, edges = np.histogram(series.astype(float), bins=effective_bins)
    labels = [f"{_format_num(edges[i])}–{_format_num(edges[i+1])}" for i in range(len(edges) - 1)]
    hist_df = pd.DataFrame({"Bin": labels, "Frequency": counts.tolist()})
    return (
        {
            "type": "bar",
            "data": {
                "labels": labels,
                "datasets": [{
                    "label": f"Frequency of {str(x_col).strip()}",
                    "data": counts.tolist(),
                    "backgroundColor": _PALETTE[0],
                    "borderColor": _BORDER_PALETTE[0],
                    "borderWidth": 1,
                }],
            },
        },
        hist_df,
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def build_chart(
    sheets: Dict[str, pd.DataFrame],
    chart_type: str,
    sheet_name: str,
    x_col: str,
    y_cols: List[str],
    *,
    agg: str = "sum",
    title: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Build a Chart.js-compatible payload for the requested chart.
    """
    if sheet_name not in sheets:
        raise ValueError(f"Sheet '{sheet_name}' not found in workbook.")
    df = sheets[sheet_name]

    x_resolved = _resolve_col(df, x_col)
    y_resolved = [_resolve_col(df, yc) for yc in (y_cols or []) if str(yc).strip()]
    chart_type = chart_type.lower().strip()
    if agg not in {"sum", "mean", "count"}:
        raise ValueError("Aggregation must be sum, mean, or count.")

    if chart_type in ("bar", "grouped_bar"):
        if not y_resolved:
            raise ValueError("Bar chart requires at least one Y-axis column.")
        payload, table_df = _build_bar_data(df, x_resolved, y_resolved, agg=agg)

    elif chart_type == "line":
        if not y_resolved:
            raise ValueError("Line chart requires at least one Y-axis column.")
        payload, table_df = _build_line_data(df, x_resolved, y_resolved, agg=agg)

    elif chart_type == "pie":
        if not y_resolved:
            raise ValueError("Pie chart requires a Y-axis column.")
        payload, table_df = _build_pie_data(df, x_resolved, y_resolved[0], agg=agg)

    elif chart_type == "scatter":
        if not y_resolved:
            raise ValueError("Scatter chart requires a Y-axis column.")
        payload, table_df = _build_scatter_data(df, x_resolved, y_resolved[0])

    elif chart_type == "histogram":
        payload, table_df = _build_histogram_data(df, x_resolved)
        y_resolved = []

    else:
        raise ValueError(f"Unsupported chart type '{chart_type}'.")

    effective_title = title or f"{', '.join(y_resolved or [x_resolved])} – {sheet_name}"
    payload["options"] = {
        "responsive": True,
        "maintainAspectRatio": False,
        "plugins": {
            "legend": {"position": "top"},
            "title": {"display": bool(effective_title), "text": effective_title},
        },
        "scales": {} if chart_type == "pie" else {
            "x": {"ticks": {"maxRotation": 45, "autoSkip": True, "maxTicksLimit": 20}},
            "y": {"beginAtZero": chart_type != "line" and chart_type != "scatter"},
        },
    }

    supporting_rows = []
    for _, row in table_df.head(100).iterrows():
        supporting_rows.append({str(c): _serialize_cell(row[c]) for c in table_df.columns})

    if chart_type == "histogram":
        summary_text = f"Generated histogram of {x_resolved} from '{sheet_name}' ({len(table_df)} bins)."
    elif chart_type == "scatter":
        summary_text = f"Generated scatter plot of {y_resolved[0]} vs {x_resolved} from '{sheet_name}' ({len(table_df)} points)."
    else:
        lines = [f"{effective_title} ({len(table_df)} points):"]
        for _, row in table_df.head(15).iterrows():
            vals = " | ".join(f"{yc}: {_format_num(row[yc])}" for yc in y_resolved)
            lines.append(f"- {_safe_label(row[x_resolved])}: {vals}")
        summary_text = "\n".join(lines)

    return {
        "chart_type": chart_type,
        "title": effective_title,
        "sheet": sheet_name,
        "x_col": x_resolved,
        "y_cols": y_resolved,
        "agg": agg,
        "chartjs": payload,
        "supporting_table": {
            "columns": [str(c) for c in table_df.columns],
            "rows": supporting_rows,
        },
        "summary": summary_text,
    }


def auto_chart_from_question(
    question: str,
    sheets: Dict[str, pd.DataFrame],
) -> Optional[Dict[str, Any]]:
    """
    Infer and build a chart directly from a natural-language question.
    Returns None only when no visualization/trend intent is detected.
    """
    q_lower = question.lower()

    chart_keywords: Dict[str, List[str]] = {
        "line":      ["line chart", "line graph", "trend", "trends", "over time", "over months"],
        "bar":       ["bar chart", "bar graph", "bar plot"],
        "pie":       ["pie chart", "pie graph", "share of", "proportion of"],
        "scatter":   ["scatter", "correlation"],
        "histogram": ["histogram", "frequency of"],
    }
    detected_type: Optional[str] = None
    for ctype, kws in chart_keywords.items():
        if any(kw in q_lower for kw in kws):
            detected_type = ctype
            break

    if detected_type is None:
        if any(kw in q_lower for kw in ("create a chart", "make a chart", "plot ", "visuali", "graph ", "chart of", "chart for")):
            detected_type = "line" if any(k in q_lower for k in ("monthly", "by month", "over time")) else "bar"

    if not detected_type:
        return None

    target_sheets = sheets
    for sname in sheets:
        if sname.lower() in q_lower:
            target_sheets = {sname: sheets[sname]}
            break

    best: Optional[Tuple[float, str, pd.DataFrame, str, List[str]]] = None

    for sname, df in target_sheets.items():
        metric_cols = _metric_num_cols(df)
        if not metric_cols:
            continue

        # --- Pick X axis ---
        x_col: Optional[str] = None
        if any(kw in q_lower for kw in ("by month", "monthly", "over month", "per month",
                                          "by time", "over time", "trend", "trends")):
            month_cols = [c for c in df.columns if _is_month_col(df[c]) and not _is_index_col(c)]
            if month_cols:
                x_col = month_cols[0]

        if x_col is None:
            if detected_type in ("scatter", "histogram"):
                x_col = metric_cols[0]
            else:
                cat_cols = [
                    c for c in df.select_dtypes(exclude="number").columns
                    if 2 <= _cardinality(df[c]) <= 100 and not _is_index_col(c)
                ]
                best_cat_score = -1
                for col in cat_cols:
                    col_tokens = _extract_col_tokens(col)
                    score = sum(1 for t in col_tokens if t in q_lower)
                    if str(col).strip().lower() in q_lower:
                        score += 10
                    if score > best_cat_score:
                        best_cat_score = score
                        x_col = col
                if x_col is None and cat_cols:
                    x_col = cat_cols[0]

        if x_col is None:
            continue

        # --- Pick Y axis (can be multiple) ---
        y_cols = [] if detected_type == "histogram" else _pick_y_cols(question, df, max_y=3)
        if detected_type != "histogram" and not y_cols:
            continue

        # Score sheet relevance strictly by matched Y-axis & X-axis column scores
        col_scores = _question_col_scores(question, df)
        y_match_sum = sum(col_scores.get(yc, 0.0) for yc in y_cols)

        sheet_score = 0.0
        if sname.lower() in q_lower:
            sheet_score += 100.0
        if any(kw in q_lower for kw in ("by month", "monthly", "over month", "trend", "trends")):
            if "month" in sname.lower():
                sheet_score += 60.0
            if not df[x_col].duplicated().any():
                sheet_score += 20.0
        sheet_score += sum(2.0 for t in _extract_col_tokens(x_col) if t in q_lower)
        sheet_score += y_match_sum * 3.0
        if detected_type != "histogram" and y_match_sum == 0.0:
            sheet_score -= 50.0
        if len(df) <= 50:
            sheet_score += 5.0

        if best is None or sheet_score > best[0]:
            best = (sheet_score, sname, df, x_col, y_cols)

    if best is None:
        return None

    _, sname, df, x_col, y_cols = best
    agg = "mean" if any(k in q_lower for k in ("average", "avg", "mean")) else "sum"

    try:
        return build_chart(
            sheets,
            chart_type=detected_type,
            sheet_name=sname,
            x_col=x_col,
            y_cols=y_cols,
            agg=agg,
        )
    except (ValueError, KeyError):
        return None
