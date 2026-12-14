import ast
from difflib import get_close_matches
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd

from backend.excel_reader import _serialize_cell, compute_missing_counts

logger = logging.getLogger("excel_ai.analyzer")

# ---------------------------------------------------------------------------
# Column names that are index/counter columns and should never be a metric
# ---------------------------------------------------------------------------
_INDEX_COL_PATTERNS = re.compile(
    r"^(sl\.?\s*no\.?|sr\.?\s*no\.?|s\.?\s*no\.?|no\.?|id|row\s*no|index|#)$",
    re.IGNORECASE,
)

def _is_index_col(col_name: str) -> bool:
    """Return True if column looks like a row-number/serial-number column."""
    return bool(_INDEX_COL_PATTERNS.match(str(col_name).strip()))

def _metric_num_cols(df: pd.DataFrame) -> List[str]:
    """Return numeric columns that are actual metrics (excluding index/serial cols)."""
    return [c for c in df.select_dtypes(include="number").columns if not _is_index_col(c)]


class UnsafeCodeError(ValueError):
    """Raised when generated Pandas code fails AST security validation."""


ALLOWED_BUILTINS = {
    "len": len,
    "sum": sum,
    "min": min,
    "max": max,
    "round": round,
    "abs": abs,
    "sorted": sorted,
    "list": list,
    "dict": dict,
    "tuple": tuple,
    "set": set,
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "enumerate": enumerate,
    "zip": zip,
    "any": any,
    "all": all,
}

FORBIDDEN_NAMES = {
    "__import__", "eval", "exec", "compile", "open", "input", "globals",
    "locals", "vars", "dir", "getattr", "setattr", "delattr", "os", "sys",
    "subprocess", "shutil", "pathlib", "socket", "requests", "urllib",
}

MONTH_ALIASES: Dict[str, Tuple[int, Tuple[str, ...]]] = {
    "january": (1, ("january", "jan")),
    "february": (2, ("february", "feb")),
    "march": (3, ("march", "mar")),
    "april": (4, ("april", "apr")),
    "may": (5, ("may",)),
    "june": (6, ("june", "jun")),
    "july": (7, ("july", "jul")),
    "august": (8, ("august", "aug")),
    "september": (9, ("september", "sep", "sept")),
    "october": (10, ("october", "oct")),
    "november": (11, ("november", "nov")),
    "december": (12, ("december", "dec")),
}

METRIC_SYNONYMS: Dict[str, Tuple[str, ...]] = {
    "cost": ("cost", "ctc", "expense", "expenses", "spend"),
    "sale": ("sale", "sales", "revenue", "billing", "turnover", "income", "total sales"),
    "margin": ("margin", "profit", "gm"),
}

QUERY_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "do", "does", "did", "have", "has", "had", "can", "could", "will", "would",
    "what", "which", "who", "whom", "where", "when", "why", "how", "many",
    "much", "there", "here", "this", "that", "these", "those", "thsi", "teh",
    "find", "show", "get", "list", "give", "tell", "me", "us", "all", "only",
    "just", "please", "pls", "about", "info", "information", "details", "detail",
    "for", "from", "in", "on", "at", "of", "to", "by", "with", "and", "or",
    "as", "into", "between", "records", "record", "rows", "row", "data",
    "dataset", "sheet", "excel", "file", "workbook", "table", "column",
    "columns", "value", "values", "month", "months", "employee", "employees",
    "filter", "search", "calculate", "compute", "s",
    "fetch", "please", "employee's", "employees'", "thsi", "teh",
}

SUMMARY_LABELS = {"total", "grand total", "sub total", "subtotal", "overall", "nan", "none", ""}


def _format_num(value: Any) -> str:
    """Format numeric values cleanly without trailing floating-point noise."""
    if value is None:
        return "EMPTY"
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, np.integer)):
        return f"{int(value):,}"
    if isinstance(value, (float, np.floating)):
        if pd.isna(value):
            return "EMPTY"
        fval = float(value)
        if fval.is_integer():
            return f"{int(fval):,}"
        if abs(fval) < 1:
            return f"{fval:.4f}".rstrip("0").rstrip(".")
        return f"{fval:,.2f}".rstrip("0").rstrip(".")
    return str(value)


def _format_cell_display(value: Any) -> str:
    """Format any cell value nicely for concise user-facing display."""
    serialized = _serialize_cell(value)
    if serialized is None or (isinstance(serialized, str) and serialized.strip() == ""):
        return "EMPTY"
    if isinstance(serialized, (int, float, np.integer, np.floating)):
        return _format_num(serialized)
    return str(serialized)


class _SafeAstValidator(ast.NodeVisitor):
    """Strict AST validator allowing only read-only Pandas/NumPy expressions."""

    DISALLOWED_NODES = (
        ast.Import,
        ast.ImportFrom,
        ast.Global,
        ast.Nonlocal,
        ast.ClassDef,
        ast.AsyncFunctionDef,
        ast.FunctionDef,
        ast.With,
        ast.AsyncWith,
        ast.Try,
        ast.Raise,
        ast.Delete,
        ast.While,
        ast.For,
        ast.AsyncFor,
        ast.Yield,
        ast.YieldFrom,
        ast.Await,
    )

    def generic_visit(self, node: ast.AST) -> None:
        if isinstance(node, self.DISALLOWED_NODES):
            raise UnsafeCodeError(f"Disallowed Python construct: {type(node).__name__}")
        super().generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in FORBIDDEN_NAMES or node.id.startswith("_"):
            raise UnsafeCodeError(f"Disallowed identifier: {node.id}")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr.startswith("_"):
            raise UnsafeCodeError(f"Disallowed private attribute: {node.attr}")
        if node.attr in {"to_csv", "to_excel", "to_sql", "to_pickle", "to_json", "eval", "exec"}:
            raise UnsafeCodeError(f"Disallowed method: {node.attr}")
        self.generic_visit(node)


def execute_safe_pandas_code(code: str, sheets: Dict[str, pd.DataFrame]) -> Any:
    """Validate and execute read-only Pandas analysis code on copies of sheets."""
    cleaned = (code or "").strip()
    if not cleaned:
        raise UnsafeCodeError("Empty Pandas expression.")

    try:
        tree = ast.parse(cleaned, mode="exec")
    except SyntaxError as exc:
        raise UnsafeCodeError(f"Syntax error in generated Pandas code: {exc}") from exc

    _SafeAstValidator().visit(tree)

    copied_sheets = {name: df.copy(deep=True) for name, df in sheets.items()}
    first_df = next(iter(copied_sheets.values())) if copied_sheets else pd.DataFrame()

    safe_globals: Dict[str, Any] = {
        "__builtins__": ALLOWED_BUILTINS,
        "pd": pd,
        "np": np,
    }
    safe_locals: Dict[str, Any] = {
        "sheets": copied_sheets,
        "df": first_df,
        "result": None,
    }

    compiled = compile(tree, "<pandas_sandbox>", "exec")
    exec(compiled, safe_globals, safe_locals)  # noqa: S102 - AST-validated sandbox
    return safe_locals.get("result")


def _format_pandas_result(value: Any, max_rows: int = 20) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Convert a Pandas/Python result into readable text and optional table payload."""
    if value is None:
        return "", None

    if isinstance(value, pd.DataFrame):
        if value.empty:
            return "No matching rows found.", {"columns": [str(c) for c in value.columns], "rows": []}
        excel_rows = value.attrs.get("excel_rows")
        limited = value.head(max_rows)
        rows_out: List[Dict[str, Any]] = []
        for idx, (orig_idx, row) in enumerate(limited.iterrows()):
            rec = {str(col): _serialize_cell(row[col]) for col in limited.columns}
            if excel_rows and idx < len(excel_rows):
                rec["Row"] = excel_rows[idx]
            elif isinstance(orig_idx, (int, np.integer)):
                rec["Row"] = int(orig_idx) + 2
            rows_out.append(rec)
        text = limited.to_string(index=False)
        if len(value) > max_rows:
            text += f"\n... ({len(value) - max_rows} more rows omitted)"
        return text, {"columns": [str(c) for c in limited.columns], "rows": rows_out}

    if isinstance(value, pd.Series):
        df_conv = value.reset_index()
        return _format_pandas_result(df_conv, max_rows=max_rows)

    if isinstance(value, (dict, list, tuple)):
        return str(value), None

    if hasattr(value, "item"):
        value = value.item()

    if isinstance(value, (int, float, np.integer, np.floating)):
        return _format_num(value), None

    return str(value), None


class DataAnalyzer:
    """Hybrid Pandas analysis engine supporting schema inspection and exact calculations."""

    def get_workbook_overview(self, sheets: Dict[str, pd.DataFrame]) -> Dict[str, Any]:
        """Compute exact structural and statistical metadata across all sheets."""
        overview: Dict[str, Any] = {
            "sheet_count": len(sheets),
            "total_rows": sum(int(len(df)) for df in sheets.values()),
            "sheets": {},
        }

        for sheet_name, df in sheets.items():
            missing = compute_missing_counts(df)
            numeric_stats: Dict[str, Dict[str, float]] = {}
            for col in df.select_dtypes(include="number").columns:
                series = df[col].dropna()
                if not series.empty:
                    numeric_stats[str(col)] = {
                        "count": int(series.count()),
                        "sum": float(series.sum()),
                        "mean": float(series.mean()),
                        "min": float(series.min()),
                        "max": float(series.max()),
                        "median": float(series.median()),
                    }

            categorical_samples: Dict[str, List[Any]] = {}
            for col in df.select_dtypes(exclude="number").columns:
                uniques = [_serialize_cell(v) for v in df[col].dropna().unique()[:8]]
                categorical_samples[str(col)] = uniques

            overview["sheets"][sheet_name] = {
                "row_count": int(len(df)),
                "column_count": int(len(df.columns)),
                "columns": [str(c) for c in df.columns],
                "dtypes": {str(c): str(df[c].dtype) for c in df.columns},
                "missing_counts": missing,
                "numeric_stats": numeric_stats,
                "categorical_samples": categorical_samples,
            }

        return overview

    def format_overview_for_prompt(self, overview: Dict[str, Any]) -> str:
        """Render workbook metadata concisely for LLM context."""
        lines = [
            f"Workbook Overview: {overview['sheet_count']} sheet(s), "
            f"{overview['total_rows']} total data row(s)."
        ]
        for sheet_name, info in overview["sheets"].items():
            lines.append(
                f"\nSheet '{sheet_name}': {info['row_count']} rows, "
                f"{info['column_count']} columns -> {info['columns']}"
            )
            missing_items = [f"{k}: {v}" for k, v in info["missing_counts"].items() if v > 0]
            lines.append(
                f"  Empty/Missing cells: {', '.join(missing_items) if missing_items else 'None'}"
            )
            if info["numeric_stats"]:
                stat_parts = [
                    f"{col} (sum={_format_num(st['sum'])}, avg={_format_num(st['mean'])}, "
                    f"min={_format_num(st['min'])}, max={_format_num(st['max'])})"
                    for col, st in info["numeric_stats"].items()
                ]
                lines.append(f"  Numeric Columns: {'; '.join(stat_parts)}")
            if info["categorical_samples"]:
                cat_parts = [
                    f"{col}: {vals[:5]}"
                    for col, vals in list(info["categorical_samples"].items())[:6]
                ]
                lines.append(f"  Sample Categorical Values: {'; '.join(cat_parts)}")
        return "\n".join(lines)

    def _find_target_sheets(
        self, question: str, sheets: Dict[str, pd.DataFrame]
    ) -> Dict[str, pd.DataFrame]:
        """Narrow down to a mentioned sheet if specified, else return all sheets."""
        q_lower = question.lower()
        matched = {
            name: df for name, df in sheets.items() if name.lower() in q_lower
        }
        return matched if matched else sheets

    def _tokenize(self, text: str) -> List[str]:
        """Extract clean lowercase tokens with trailing punctuation stripped."""
        return [
            t.strip("._-")
            for t in re.findall(r"[a-z0-9_.\-]+", text.lower())
            if t.strip("._-")
        ]

    def _expand_singular(self, token: str) -> set:
        forms = {token}
        if len(token) > 3 and token.endswith("ies"):
            forms.add(token[:-3] + "y")
        if len(token) > 3 and token.endswith("s"):
            forms.add(token[:-1])
        return forms

    def _match_column(self, question: str, df: pd.DataFrame) -> Optional[str]:
        """Return a uniquely matched column; avoid choosing an arbitrary partial match."""
        q_tokens = set()
        for token in self._tokenize(question):
            q_tokens |= self._expand_singular(token)

        scores: List[Tuple[int, str]] = []
        q_lower = question.lower()
        for col in df.columns:
            col_str = str(col)
            col_clean = col_str.strip()
            col_tokens = set()
            for token in self._tokenize(col_clean):
                col_tokens |= self._expand_singular(token)
            overlap = q_tokens & col_tokens
            if not overlap:
                continue
            exact = col_tokens <= q_tokens or bool(
                re.search(
                    rf"(?<![a-z0-9]){re.escape(col_clean.lower())}(?![a-z0-9])",
                    q_lower,
                )
            )
            total_bonus = 0.5 if col_clean.lower().startswith("total ") else 0.0
            scores.append((len(overlap) + (len(col_tokens) + 5 if exact else 0) + total_bonus, col_str))

        if not scores:
            return None
        highest = max(score for score, _ in scores)
        best = [column for score, column in scores if score == highest]
        return best[0] if len(best) == 1 else None

    def _select_metric_columns(
        self,
        question: str,
        norm_question: str,
        df: pd.DataFrame,
        metric_cols: List[str],
    ) -> List[str]:
        """Select the exact metric column(s) requested for groupby/chart queries."""
        if not metric_cols:
            return []

        # Split compound multi-metric clauses (e.g. "Total sales and Profit", "revenue and profit")
        clauses = [
            part.strip()
            for part in re.split(r"\b(?:and|&|vs\.?|versus)\b|,", question, flags=re.IGNORECASE)
            if part.strip()
        ]
        norm_clauses = [
            part.strip()
            for part in re.split(r"\b(?:and|&|vs\.?|versus)\b|,", norm_question, flags=re.IGNORECASE)
            if part.strip()
        ]

        selected: List[str] = []
        for raw_cl, norm_cl in zip(clauses, norm_clauses):
            col = self._match_column(raw_cl, df[metric_cols]) or self._match_column(norm_cl, df[metric_cols])
            if col and col not in selected:
                selected.append(col)

        if selected:
            return selected

        # Single-metric fallback across full question
        whole = self._match_column(question, df[metric_cols]) or self._match_column(norm_question, df[metric_cols])
        if whole:
            return [whole]

        # Ranked partial matches across metric_cols
        scored: List[Tuple[int, str]] = []
        for c in metric_cols:
            if self._match_column(question, df[[c]]) or self._match_column(norm_question, df[[c]]):
                c_tokens = set(self._tokenize(str(c).strip()))
                q_tokens = set(self._tokenize(norm_question))
                exact_bonus = 10 if c_tokens <= q_tokens else 0
                scored.append((len(c_tokens & q_tokens) + exact_bonus, c))
        scored.sort(key=lambda x: x[0], reverse=True)
        if not scored:
            return []
        top_score = scored[0][0]
        if top_score >= 10:
            return [c for s, c in scored if s >= 10][:3]
        return [c for _, c in scored[:2]]

    def _extract_month_filter(self, question: str) -> Optional[Tuple[int, Tuple[str, ...]]]:
        """Detect if the user question specifies a calendar month filter."""
        tokens = set(self._tokenize(question))
        for _full, (month_num, aliases) in MONTH_ALIASES.items():
            if any(alias in tokens for alias in aliases):
                return month_num, aliases
        return None

    def _value_matches_month(
        self, raw_val: Any, month_num: int, month_aliases: Tuple[str, ...]
    ) -> bool:
        """Check if a raw cell or header value represents the target month."""
        if raw_val is None or (isinstance(raw_val, float) and pd.isna(raw_val)):
            return False
        if hasattr(raw_val, "month") and not isinstance(raw_val, str):
            try:
                return int(raw_val.month) == month_num
            except Exception:
                pass

        val_str = str(raw_val).lower().strip()
        for alias in month_aliases:
            if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", val_str):
                return True
        # Match ISO dates like 2025-04-01 or 2025-04 or 04/2025
        mm = f"{month_num:02d}"
        if re.search(rf"(?:^\d{{4}}[-/]{mm}(?:[-/]\d{{2}})?|\b{mm}[-/]\d{{2,4}}\b)", val_str):
            return True
        return False

    def _row_matches_month(
        self, row: pd.Series, df: pd.DataFrame, month_filter: Tuple[int, Tuple[str, ...]]
    ) -> bool:
        """Check only month/period/date fields or month-specific column headers."""
        month_num, month_aliases = month_filter
        month_cols = [
            col
            for col in df.columns
            if set(self._tokenize(str(col))) & {"month", "period", "date"}
        ]
        if not month_cols:
            month_cols = [
                col
                for col in df.columns
                if self._value_matches_month(str(col), month_num, month_aliases)
            ]
            if month_cols:
                return True
        for col in month_cols:
            if self._value_matches_month(row[col], month_num, month_aliases):
                return True
        return False

    def _metric_groups_in_question(self, question: str) -> List[str]:
        """Return metric groups explicitly named by the user."""
        tokens = set(self._tokenize(question))
        groups = []
        for group, aliases in METRIC_SYNONYMS.items():
            alias_tokens = {
                expanded
                for alias in aliases
                for expanded in self._expand_singular(alias)
            }
            if tokens & alias_tokens:
                groups.append(group)
        return groups

    def _metric_columns_for_group(
        self,
        group: str,
        df: pd.DataFrame,
        month_filter: Optional[Tuple[int, Tuple[str, ...]]] = None,
    ) -> List[str]:
        aliases = {
            expanded
            for alias in METRIC_SYNONYMS[group]
            for expanded in self._expand_singular(alias)
        }
        candidate_columns = list(df.columns)
        if month_filter:
            month_num, month_aliases = month_filter
            month_columns = [
                column
                for column in df.columns
                if self._value_matches_month(str(column), month_num, month_aliases)
            ]
            if month_columns:
                candidate_columns = month_columns

        candidates: List[Tuple[int, str]] = []
        for column in candidate_columns:
            col_tokens = set()
            for token in self._tokenize(str(column)):
                col_tokens |= self._expand_singular(token)
            if month_filter:
                _month_num, month_aliases = month_filter
                month_tokens = {
                    month_token
                    for alias in month_aliases
                    for month_token in self._tokenize(alias)
                }
                col_tokens = {
                    token
                    for token in col_tokens
                    if token not in month_tokens
                }
            overlap = col_tokens & aliases
            if overlap:
                exact = col_tokens <= aliases
                candidates.append((len(overlap) + (len(col_tokens) if exact else 0), str(column)))
        if not candidates:
            return []
        highest = max(score for score, _ in candidates)
        return [column for score, column in candidates if score == highest]

    def _match_requested_columns(
        self,
        question: str,
        df: pd.DataFrame,
        month_filter: Optional[Tuple[int, Tuple[str, ...]]] = None,
    ) -> List[str]:
        """Identify all columns in `df` explicitly requested in the user query."""
        _month_num, month_aliases = month_filter if month_filter else (None, ())
        question_tokens = set(self._tokenize(question))
        q_tokens = {
            expanded
            for token in question_tokens
            if token not in QUERY_STOPWORDS and token not in month_aliases
            for expanded in self._expand_singular(token)
        }

        requested_groups = self._metric_groups_in_question(question)
        if requested_groups:
            requested: List[str] = []
            for group in requested_groups:
                group_columns = self._metric_columns_for_group(
                    group, df, month_filter
                )
                if len(group_columns) != 1:
                    return []
                requested.append(group_columns[0])
            return requested if len(requested) == len(requested_groups) else []

        if not q_tokens and not month_filter:
            return []

        exact_matches: List[str] = []
        partial_matches: List[Tuple[int, str]] = []
        for col in df.columns:
            col_str = str(col)
            if month_filter and self._value_matches_month(col_str, _month_num, month_aliases):
                continue
            col_tokens = set()
            for token in self._tokenize(col_str):
                col_tokens |= self._expand_singular(token)
            overlap = q_tokens & col_tokens
            if not overlap:
                continue
            if col_tokens <= q_tokens or re.search(
                rf"(?<![a-z0-9]){re.escape(col_str.lower())}(?![a-z0-9])",
                question.lower(),
            ):
                exact_matches.append(col_str)
            else:
                partial_matches.append((len(overlap), col_str))

        if exact_matches:
            return exact_matches
        if not partial_matches:
            return []
        highest = max(score for score, _ in partial_matches)
        best = [column for score, column in partial_matches if score == highest]
        return best if len(best) == 1 else []

    def _query_correction(self, question: str, sheets: Dict[str, pd.DataFrame]) -> Optional[str]:
        """Suggest likely spelling fixes for schema terms without auto-correcting queries."""
        identifier_terms = [
            token
            for token in self._tokenize(question)
            if any(ch.isdigit() for ch in token) and any(ch.isalpha() for ch in token)
        ]
        id_values = {
            str(value).strip()
            for df in sheets.values()
            for column in df.columns
            if any(key in str(column).lower() for key in ("id", "code", "employee"))
            for value in df[column].dropna()
            if any(ch.isdigit() for ch in str(value))
        }
        for term in identifier_terms:
            if term.casefold() in {value.casefold() for value in id_values}:
                continue
            possible_ids = get_close_matches(
                term.casefold(),
                sorted(value.casefold() for value in id_values),
                n=1,
                cutoff=0.7,
            )
            if possible_ids:
                original_id = next(
                    value for value in id_values if value.casefold() == possible_ids[0]
                )
                return (
                    f"A close ID/code match is {original_id}; please confirm it and try again."
                )

        vocabulary = {
            token
            for df in sheets.values()
            for column in df.columns
            for token in self._tokenize(str(column))
        }
        vocabulary.update(
            token
            for aliases in METRIC_SYNONYMS.values()
            for alias in aliases
            for token in self._tokenize(alias)
        )
        vocabulary.update(
            token
            for _month, aliases in MONTH_ALIASES.values()
            for alias in aliases
            for token in self._tokenize(alias)
        )

        corrected = question
        changes: List[Tuple[str, str]] = []
        for token in self._tokenize(question):
            if len(token) < 4 or token in QUERY_STOPWORDS or token in vocabulary or any(ch.isdigit() for ch in token):
                continue
            closest = get_close_matches(token, sorted(vocabulary), n=1, cutoff=0.84)
            if closest:
                changes.append((token, closest[0]))

        for wrong, right in changes:
            corrected = re.sub(
                rf"(?<![a-z0-9]){re.escape(wrong)}(?![a-z0-9])",
                right,
                corrected,
                count=1,
                flags=re.IGNORECASE,
            )
        if corrected != question:
            return f"Did you mean: “{corrected}”?"
        return None

    def _handle_entity_counting(
        self, question: str, target_sheets: Dict[str, pd.DataFrame]
    ) -> Optional[Dict[str, Any]]:
        """Handle 'how many <entities>' / 'list <entities>' by counting distinct column values."""
        q_lower = question.lower().strip()
        if not any(
            kw in q_lower
            for kw in ("how many", "number of", "count of", "total number of", "list all", "list the")
        ):
            return None

        # Strip generic count phrasing so we match the actual entity column
        cleaned_phrase = re.sub(
            r"\b(how many|number of|count of|total number of|list all|list the|are there|do we have|available|in the dataset|in this file|in this sheet)\b",
            " ",
            q_lower,
        ).strip()
        cleaned_phrase = self._normalize_question_for_matching(cleaned_phrase)
        if not cleaned_phrase:
            return None

        best_match: Optional[Tuple[int, str, str, pd.DataFrame]] = None
        for sname, df in target_sheets.items():
            # Skip numeric-only columns unless user specifically asked about an ID/code
            candidate_cols = [
                c for c in df.columns if df[c].dtype == object or "name" in str(c).lower() or "client" in str(c).lower() or "id" in str(c).lower()
            ]
            if not candidate_cols:
                candidate_cols = list(df.columns)

            matched_col = self._match_column(cleaned_phrase, df[candidate_cols])
            if not matched_col:
                continue

            # Score by column name similarity + whether sheet name also matches
            score = 10
            if any(t in sname.lower() for t in self._tokenize(cleaned_phrase)):
                score += 5
            if "name" in matched_col.lower():
                score += 2
            if best_match is None or score > best_match[0]:
                best_match = (score, sname, matched_col, df)

        if best_match is None:
            return None

        _, sname, col_name, df = best_match
        raw_vals = df[col_name].dropna().astype(str).str.strip()
        seen_lower = set()
        unique_vals: List[str] = []
        for val in raw_vals:
            val_l = val.lower()
            if val_l in SUMMARY_LABELS or val_l.startswith("total ") or val_l.startswith("grand total"):
                continue
            if val_l not in seen_lower:
                seen_lower.add(val_l)
                unique_vals.append(val)

        count = len(unique_vals)
        if count == 0:
            summary = f"No non-empty values found for '{col_name}' in '{sname}'."
        elif count <= 40:
            names_str = ", ".join(unique_vals)
            summary = f"There are {count} unique {col_name}(s) in '{sname}':\n{names_str}"
        else:
            preview = ", ".join(unique_vals[:25])
            summary = (
                f"There are {count} unique {col_name}(s) in '{sname}'.\n"
                f"First 25: {preview}, ... (+{count - 25} more)"
            )

        return {
            "intent": "entity_count",
            "handled": True,
            "sheets_used": [sname],
            "summary": summary,
            "matched_rows": [],
            "supporting_table": None,
        }

    def _search_and_project_rows(
        self,
        question: str,
        sheets: Dict[str, pd.DataFrame],
        max_rows: int = 50,
    ) -> Optional[Dict[str, Any]]:
        """Filter rows by entity/value terms (+ optional month) and project requested columns."""
        month_filter = self._extract_month_filter(question)
        month_aliases = month_filter[1] if month_filter else ()
        raw_tokens = self._tokenize(question)

        # Gather column-header tokens so we separate filter terms from requested column names
        all_col_tokens = set()
        for df in sheets.values():
            for c in df.columns:
                for t in self._tokenize(str(c)):
                    all_col_tokens |= self._expand_singular(t)

        filter_terms: List[str] = []
        for tok in raw_tokens:
            if tok in QUERY_STOPWORDS or tok in month_aliases:
                continue
            # Keep tokens that look like identifiers/values (not purely column names)
            if tok not in all_col_tokens or any(ch.isdigit() for ch in tok):
                filter_terms.append(tok)

        identifier_terms = [
            term
            for term in filter_terms
            if any(ch.isdigit() for ch in term) and any(ch.isalpha() for ch in term)
        ]
        if not filter_terms and not month_filter:
            return None

        matches: List[Dict[str, Any]] = []
        for sheet_name, df in sheets.items():
            excel_rows = df.attrs.get("excel_rows", list(range(2, len(df) + 2)))
            requested_cols = self._match_requested_columns(question, df, month_filter)

            for idx, (_, row) in enumerate(df.iterrows()):
                row_cells = [
                    str(_serialize_cell(row[c])).lower()
                    for c in df.columns
                    if _serialize_cell(row[c]) is not None
                ]
                row_values_text = " ".join(row_cells)

                if identifier_terms and not all(
                    any(
                        re.fullmatch(rf"\W*{re.escape(term)}\W*", cell, flags=re.IGNORECASE)
                        for cell in row_cells
                    )
                    for term in identifier_terms
                ):
                    continue

                entity_hits = 0
                for term in filter_terms:
                    if re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", row_values_text):
                        entity_hits += 2

                # If entity terms exist, require at least one entity match
                if filter_terms and entity_hits < len(filter_terms) * 2:
                    continue

                month_hit = (
                    self._row_matches_month(row, df, month_filter)
                    if month_filter
                    else False
                )

                # Score combines entity match + month match + requested column availability
                total_score = entity_hits * 10
                if month_filter and month_hit:
                    total_score += 25
                if requested_cols:
                    total_score += min(len(requested_cols), 4) * 3

                rec = {str(c): _serialize_cell(row[c]) for c in df.columns}
                excel_row = int(excel_rows[idx]) if idx < len(excel_rows) else idx + 2
                matches.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": excel_row,
                        "entity_hits": entity_hits,
                        "month_hit": month_hit,
                        "score": total_score,
                        "requested_cols": requested_cols,
                        "row_data": rec,
                    }
                )

        if not matches:
            return None

        # A requested month is mandatory; never return another month's rows as a fallback.
        if month_filter:
            month_matches = [m for m in matches if m["month_hit"]]
            if not month_matches:
                return None
            matches = month_matches

        matches.sort(key=lambda m: (m["entity_hits"], m["score"]), reverse=True)
        top_entity_hits = matches[0]["entity_hits"]
        matches = [m for m in matches if m["entity_hits"] == top_entity_hits][:max_rows]

        # A partial match (for example Cost without Sales) must not be mixed into
        # an answer that requests multiple fields when another sheet has them all.
        requested_col_count = max((len(m["requested_cols"]) for m in matches), default=0)
        if requested_col_count:
            matches = [
                m for m in matches
                if len(m["requested_cols"]) == requested_col_count
            ]

        # Build concise answer projecting ONLY requested columns when specified
        has_projected_cols = any(m["requested_cols"] for m in matches)
        if has_projected_cols:
            proj_cols_union: List[str] = []
            for m in matches:
                for c in m["requested_cols"]:
                    if c not in proj_cols_union:
                        proj_cols_union.append(c)

            # Identify a month/context column if present in the matching sheet
            context_cols = []
            sample_row_keys = list(matches[0]["row_data"].keys())
            for cand in sample_row_keys:
                cand_l = cand.lower()
                if cand not in proj_cols_union and any(
                    k in cand_l for k in ("month", "period", "client", "project", "name")
                ):
                    context_cols.append(cand)
                    if len(context_cols) >= 2:
                        break

            # Compute totals across matching rows for numeric projected columns
            totals: Dict[str, float] = {}
            for col in proj_cols_union:
                vals = [
                    m["row_data"].get(col)
                    for m in matches
                    if isinstance(m["row_data"].get(col), (int, float, np.integer, np.floating))
                    and not pd.isna(m["row_data"].get(col))
                ]
                if vals:
                    totals[col] = float(sum(vals))

            entity_label = " ".join(t.upper() if any(ch.isdigit() for ch in t) else t.title() for t in filter_terms)
            month_label = month_aliases[0].title() if month_aliases else ""
            subject = f"{entity_label} ({month_label})".strip() if month_label else entity_label

            if len(matches) == 1:
                m = matches[0]
                val_parts = [f"{c}: {_format_cell_display(m['row_data'].get(c))}" for c in m["requested_cols"]]
                prefix = f"{subject} — " if subject else ""
                summary_text = f"{prefix}{' | '.join(val_parts)} ({m['sheet_name']}, Row {m['row_number']})"
                display_cols = context_cols + proj_cols_union
                supporting_table = {
                    "columns": ["Sheet", "Row"] + display_cols,
                    "rows": [
                        {
                            "Sheet": m["sheet_name"],
                            "Row": m["row_number"],
                            **{c: m["row_data"].get(c) for c in display_cols},
                        }
                    ],
                }
            else:
                if totals:
                    total_str = " | ".join(f"{c}: {_format_num(v)}" for c, v in totals.items())
                    prefix = f"{subject} — " if subject else ""
                    sheets_hit = ", ".join(sorted({m["sheet_name"] for m in matches}))
                    summary_text = f"{prefix}{total_str} (sum across {len(matches)} matching row(s) in {sheets_hit})"
                else:
                    summary_text = f"{subject or 'Matching records'}: found {len(matches)} row(s)."

                display_cols = context_cols + proj_cols_union
                table_cols = ["Sheet", "Row"] + display_cols
                supporting_table = {
                    "columns": table_cols,
                    "rows": [
                        {
                            "Sheet": m["sheet_name"],
                            "Row": m["row_number"],
                            **{c: m["row_data"].get(c) for c in display_cols},
                        }
                        for m in matches
                    ],
                }

            return {
                "intent": "filtered_fields",
                "handled": True,
                "sheets_used": sorted({m["sheet_name"] for m in matches}),
                "summary": summary_text,
                "matched_rows": matches,
                "supporting_table": supporting_table,
            }

        # Standard entity / filter search (when no specific columns were requested)
        cols = list(matches[0]["row_data"].keys())
        if len(matches) == 1:
            m = matches[0]
            kv = ", ".join(
                f"{k}: {_format_cell_display(v)}"
                for k, v in m["row_data"].items()
                if v is not None
            )
            summary_text = f"{m['sheet_name']} (Row {m['row_number']}): {kv}"
            supporting_table = None
        else:
            sheets_hit = sorted({m["sheet_name"] for m in matches})
            row_nums = ", ".join(str(m["row_number"]) for m in matches[:8])
            summary_text = f"Found {len(matches)} matching record(s) in {', '.join(sheets_hit)} (Rows {row_nums})."
            supporting_table = {
                "columns": ["Sheet", "Row"] + cols,
                "rows": [
                    {"Sheet": m["sheet_name"], "Row": m["row_number"], **m["row_data"]}
                    for m in matches
                ],
            }

        return {
            "intent": "search_filter",
            "handled": True,
            "sheets_used": sorted({m["sheet_name"] for m in matches}),
            "summary": summary_text,
            "matched_rows": matches,
            "supporting_table": supporting_table,
        }

    def _normalize_question_for_matching(self, question: str) -> str:
        """Normalize question synonyms so column matching works across word variants."""
        normalizations = [
            (r"\bcustomers?\b", "clients"),
            (r"\baccounts?\b", "clients"),
            (r"\bcompanies\b", "clients"),
            (r"\bcompany\b", "client"),
            (r"\brevenue\b", "sales"),
            (r"\bearnings\b", "sales"),
            (r"\bexpenditure\b", "cost"),
            (r"\bspending\b", "cost"),
        ]
        result = question
        for pattern, replacement in normalizations:
            result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)
        return result

    def _detect_groupby_dimension(self, question: str, df: pd.DataFrame) -> Optional[str]:
        """
        Return a categorical column name if the question asks for a grouped breakdown
        (e.g. 'for each month', 'by client', 'per region', 'month-wise', 'monthly trends').
        Returns None if no groupby dimension is implied.
        """
        q_lower = self._normalize_question_for_matching(question).lower()
        groupby_patterns = [
            r"\bfor\s+each\s+(\w+)",
            r"\b(?:each|every)\s+(\w+)",
            r"\bby\s+(\w+)",
            r"\bper\s+(\w+)",
            r"\bmonthly\b",
            r"\b(\w+)[\s-]wise\b",
            r"\bbreakdown\b",
            r"\bgroup\s+by\s+(\w+)",
        ]
        candidate_tokens: List[str] = []
        for pat in groupby_patterns:
            for m in re.finditer(pat, q_lower):
                if m.lastindex:
                    candidate_tokens.append(m.group(1))
                else:
                    candidate_tokens.append(m.group(0).strip())

        if not candidate_tokens:
            return None

        token_aliases = {
            "monthly": "month",
            "daily": "date",
            "yearly": "year",
            "annual": "year",
            "quarterly": "quarter",
        }

        cat_cols = [
            c for c in df.select_dtypes(exclude="number").columns
            if 2 <= df[c].nunique(dropna=True) <= 200 and not _is_index_col(c)
        ]

        # Score candidate categorical columns
        best_col: Optional[str] = None
        best_score = 0
        for ctoken in candidate_tokens:
            norm_ctok = token_aliases.get(ctoken, ctoken)
            expanded = self._expand_singular(norm_ctok)
            for col in cat_cols:
                col_tokens = set()
                for t in self._tokenize(str(col)):
                    col_tokens |= self._expand_singular(t)
                overlap = expanded & col_tokens
                if overlap:
                    score = len(overlap) * 10 + (5 if "name" in str(col).lower() else 0)
                    if score > best_score:
                        best_score = score
                        best_col = str(col)
        return best_col

    def _detect_top_n(self, question: str) -> Optional[int]:
        """
        Detect 'top N', 'best N', 'highest-revenue clients', 'best-performing clients',
        and 'rank X by Y' patterns. Returns N, or None if not a ranking query.
        """
        q_lower = question.lower()
        m = re.search(r"\b(?:top|best|highest|leading)\s+(\d+)\b", q_lower)
        if m:
            return int(m.group(1))
        word_numbers = {
            "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
            "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
        }
        m2 = re.search(
            r"\b(?:top|best|highest|leading)\s+(one|two|three|four|five|six|seven|eight|nine|ten)\b",
            q_lower,
        )
        if m2:
            return word_numbers[m2.group(1)]

        # Plural ranking variations without an explicit number:
        # "highest-revenue clients", "best-performing clients", "rank clients by total sales"
        if re.search(r"\brank(?:ed)?\b", q_lower):
            return 10
        if re.search(
            r"\b(?:top|best|leading|highest[-\s]\w+|best[-\s]performing|top[-\s]performing)\s+"
            r"(?:clients|customers|accounts|products|projects|employees)\b",
            q_lower,
        ):
            return 5
        return None

    def _score_sheet_for_question(
        self,
        question: str,
        sname: str,
        df: pd.DataFrame,
        required_cols: Optional[List[str]] = None,
    ) -> int:
        """
        Score a sheet's relevance to a question.
        Higher = more relevant. Used to prefer the right sheet when no explicit
        sheet name is mentioned.
        """
        q_lower = question.lower()
        score = 0

        # +100 if full sheet name appears in question
        if sname.lower() in q_lower:
            score += 100

        # Partial sheet name match (including "monthly" <-> "month" / singular-plural)
        sheet_words = re.findall(r"[a-z]+", sname.lower())
        q_words = set(re.findall(r"[a-z]+", q_lower))
        expanded_q_words = set()
        for qw in q_words:
            expanded_q_words |= self._expand_singular(qw)
            if qw == "month":
                expanded_q_words.add("monthly")
        name_overlap = sum(
            1 for w in sheet_words if len(w) >= 4 and (w in expanded_q_words or self._expand_singular(w) & expanded_q_words)
        )
        score += name_overlap * 8

        # +10 for each required column present
        if required_cols:
            for col in required_cols:
                if col in df.columns:
                    score += 10

        # Aggregated / summary sheets (<= 50 rows, or named Breakdown/Summary) beat raw transaction sheets
        if len(df) <= 50:
            score += 3
        if any(tag in sname.lower() for tag in ("breakdown", "summary")):
            score += 4

        # +2 if the question contains a column name token from this sheet
        col_tokens = {t for col in df.columns for t in self._tokenize(str(col))}
        q_tokens = set(self._tokenize(q_lower)) - QUERY_STOPWORDS
        overlap = q_tokens & col_tokens
        score += len(overlap)

        return score

    def analyze_question(
        self, question: str, sheets: Dict[str, pd.DataFrame]
    ) -> Dict[str, Any]:
        """Run deterministic Pandas analysis for common analytical and lookup intents."""
        q_lower = question.lower().strip()
        target_sheets = self._find_target_sheets(question, sheets)
        overview = self.get_workbook_overview(sheets)

        # 1. Missing / Empty Data Check
        if any(kw in q_lower for kw in ("empty", "missing", "null", "blank", "nan", "incomplete")):
            findings: List[str] = []
            for sname, df in target_sheets.items():
                missing = compute_missing_counts(df)
                cols_with_missing = {c: cnt for c, cnt in missing.items() if cnt > 0}
                if cols_with_missing:
                    excel_rows = df.attrs.get("excel_rows", list(range(2, len(df) + 2)))
                    col_details = []
                    for col_name, cnt in cols_with_missing.items():
                        col_null_mask = df[col_name].isna()
                        if df[col_name].dtype == object:
                            col_null_mask = col_null_mask | df[col_name].apply(
                                lambda v: isinstance(v, str) and v.strip() == ""
                            )
                        row_nums = [
                            str(int(excel_rows[i]) if i < len(excel_rows) else i + 2)
                            for i in range(len(df))
                            if col_null_mask.iloc[i]
                        ]
                        row_hint = f" (Rows {', '.join(row_nums[:5])}{'...' if len(row_nums) > 5 else ''})" if row_nums else ""
                        col_details.append(f"{col_name}: {cnt} empty{row_hint}")
                    findings.append(f"{sname}: {', '.join(col_details)}")
                else:
                    findings.append(f"{sname}: No empty values.")

            return {
                "intent": "missing_data",
                "handled": True,
                "sheets_used": list(target_sheets.keys()),
                "summary": "\n".join(findings),
                "matched_rows": [],
                "supporting_table": None,
            }

        # 2. Record Counting (rows/records)
        if any(kw in q_lower for kw in (
            "how many records", "how many rows", "how many entries", "how many observations",
            "row count", "number of records", "number of rows", "number of entries",
            "total records",
        )):
            if len(target_sheets) == 1:
                sname, df = next(iter(target_sheets.items()))
                summary_text = f"{sname} has {len(df)} record(s)."
            else:
                parts = [f"{sname}: {len(df)}" for sname, df in target_sheets.items()]
                total = sum(len(df) for df in target_sheets.values())
                summary_text = f"Total: {total} record(s) ({', '.join(parts)})."
            return {
                "intent": "counting",
                "handled": True,
                "sheets_used": list(target_sheets.keys()),
                "summary": summary_text,
                "matched_rows": [],
                "supporting_table": None,
            }

        # 2b. Distinct Entity Counting ("how many clients are there?", "list all departments")
        # Guard: skip if question also has groupby/top-N signals — those are handled below
        _has_groupby_signal = any(kw in q_lower for kw in (
            "for each", "by month", "by client", "by region", "by category",
            "per month", "monthly", "breakdown", "group by", "wise",
        ))
        _top_n = self._detect_top_n(question)
        # Also treat 'rank ... by' pattern as a top-N signal
        if _top_n is None and re.search(r"\brank\b", q_lower):
            _top_n = 10  # default to top 10 when user just says "rank X by Y"
        if not _has_groupby_signal and _top_n is None:
            entity_count_res = self._handle_entity_counting(question, target_sheets)
            if entity_count_res is not None:
                return entity_count_res

        # 3. General File Explanation / Summary
        if any(kw in q_lower for kw in ("explain this", "summarize", "summary", "overview", "what is in this", "describe this")):
            concise_lines = [
                f"Workbook Overview ({overview['sheet_count']} sheet(s), {overview['total_rows']} total rows):"
            ]
            for sname, info in overview["sheets"].items():
                cols_str = ", ".join(info["columns"])
                missing_cols = [f"{c} ({cnt})" for c, cnt in info["missing_counts"].items() if cnt > 0]
                line = f"- {sname}: {info['row_count']} rows × {info['column_count']} cols [{cols_str}]"
                if missing_cols:
                    line += f" | Empty: {', '.join(missing_cols)}"
                concise_lines.append(line)
            return {
                "intent": "summary",
                "handled": True,
                "sheets_used": list(overview["sheets"].keys()),
                "summary": "\n".join(concise_lines),
                "matched_rows": [],
                "supporting_table": None,
            }

        # 4. Comparison across categories / groups
        if any(kw in q_lower for kw in ("compare", "comparison", "versus", "vs", "between", "by department", "by region", "by category")):
            best_candidate = None
            best_match_score = -1
            for sname, df in target_sheets.items():
                numeric_cols = _metric_num_cols(df)
                cat_cols = [c for c in df.select_dtypes(exclude="number").columns if df[c].nunique(dropna=True) <= 30]
                if not numeric_cols or not cat_cols:
                    continue

                matched_num = self._match_column(question, df[numeric_cols])
                matched_cat = self._match_column(question, df[cat_cols])
                score = (1 if matched_num else 0) + (1 if matched_cat else 0)
                score += self._score_sheet_for_question(question, sname, df)
                if score > best_match_score:
                    best_match_score = score
                    best_candidate = (
                        sname,
                        df,
                        matched_num or str(numeric_cols[0]),
                        matched_cat or str(cat_cols[0]),
                    )

            if best_candidate is not None:
                sname, df, target_num, target_cat = best_candidate
                grouped = (
                    df.groupby(target_cat, dropna=False)[target_num]
                    .agg(["count", "sum", "mean"])
                    .reset_index()
                )
                _, table = _format_pandas_result(grouped)
                group_lines = [f"{target_num} by {target_cat} ({sname}):"]
                for _, grp_row in grouped.iterrows():
                    grp_name = _serialize_cell(grp_row[target_cat]) or "EMPTY"
                    group_lines.append(
                        f"- {grp_name}: total {_format_num(grp_row['sum'])}, avg {_format_num(grp_row['mean'])} ({int(grp_row['count'])} records)"
                    )
                return {
                    "intent": "comparison",
                    "handled": True,
                    "sheets_used": [sname],
                    "summary": "\n".join(group_lines),
                    "matched_rows": [],
                    "supporting_table": table,
                }

        # 4b. GROUPBY INTENT: "total sales for each month", "sales by client", "monthly breakdown"
        # Strip explicitly mentioned sheet names before checking "breakdown" so
        # "Which month generated the highest Total sales in the Monthly Breakdown sheet?"
        # is not misclassified as a groupby query.
        q_without_sheet_names = q_lower
        for sname in sheets:
            if sname.lower() in q_without_sheet_names:
                q_without_sheet_names = q_without_sheet_names.replace(sname.lower(), " ")

        _groupby_signal = any(kw in q_without_sheet_names for kw in (
            "for each", "per month", "per client", "per region", "per category",
            "monthly", "by month", "by client", "by region", "by category",
            "breakdown", "group by", "wise",
        )) or bool(re.search(r"\bby\s+\w+|\b(?:each|every)\s+\w+", q_without_sheet_names))

        if _groupby_signal:
            norm_q = self._normalize_question_for_matching(question)
            best_groupby: Optional[Tuple[int, str, pd.DataFrame, str, List[str]]] = None
            for sname, df in target_sheets.items():
                metric_cols = _metric_num_cols(df)
                if not metric_cols:
                    continue
                dim_col = self._detect_groupby_dimension(question, df)
                if dim_col is None:
                    continue
                matched_metrics = self._select_metric_columns(question, norm_q, df, metric_cols)
                sheet_score = self._score_sheet_for_question(
                    norm_q, sname, df, required_cols=matched_metrics or None
                )
                if not matched_metrics:
                    sheet_score -= 50
                else:
                    sheet_score += len(matched_metrics) * 15
                    if "monthly" in q_lower and "month" in sname.lower():
                        sheet_score += 20
                y_cols = matched_metrics if matched_metrics else metric_cols[:1]
                if best_groupby is None or sheet_score > best_groupby[0]:
                    best_groupby = (sheet_score, sname, df, dim_col, y_cols)

            if best_groupby is not None:
                _, sname, df, dim_col, y_cols = best_groupby
                logger.debug(
                    "analyzer_trace norm_q=%r intent=groupby groupby=True top_n=%s dim=%r metrics=%r sheet=%r handler=groupby_4b",
                    norm_q, _top_n, dim_col, y_cols, sname,
                )
                agg_fn = "mean" if any(k in q_lower for k in ("average", "avg", "mean")) else "sum"
                clean_df = df[~df[dim_col].astype(str).str.strip().str.lower().isin(SUMMARY_LABELS)]
                if clean_df.empty:
                    clean_df = df
                grouped = clean_df.groupby(dim_col, dropna=False)[y_cols].agg(agg_fn).reset_index()
                # Preserve natural row order if dim_col has an ordering we can recover
                original_order = [str(v) for v in clean_df[dim_col].dropna().unique()]
                grouped["_order"] = grouped[dim_col].astype(str).map(
                    {v: i for i, v in enumerate(original_order)}
                )
                grouped = grouped.sort_values("_order").drop(columns=["_order"]).reset_index(drop=True)

                _, table = _format_pandas_result(grouped, max_rows=200)
                lines = [f"{', '.join(y_cols)} by {dim_col} ({sname}):"]
                for _, row in grouped.iterrows():
                    dim_val = _serialize_cell(row[dim_col]) or "N/A"
                    vals_str = " | ".join(
                        f"{c}: {_format_num(row[c])}" for c in y_cols
                    )
                    lines.append(f"- {dim_val}: {vals_str}")
                return {
                    "intent": "groupby",
                    "handled": True,
                    "sheets_used": [sname],
                    "summary": "\n".join(lines),
                    "matched_rows": [],
                    "supporting_table": table,
                }

        # 4c. TOP-N RANKING: "top 5 clients by sales", "highest 10 revenue clients"
        if _top_n is not None:
            best_rank: Optional[Tuple[int, str, pd.DataFrame, str, str]] = None
            norm_q = self._normalize_question_for_matching(question)
            for sname, df in target_sheets.items():
                metric_cols = _metric_num_cols(df)
                cat_cols = [
                    c for c in df.select_dtypes(exclude="number").columns
                    if 2 <= df[c].nunique(dropna=True) <= 500
                    and not _is_index_col(c)
                ]
                from backend.chart_builder import _is_month_col as _chart_is_month_col
                cat_cols = [c for c in cat_cols if not _chart_is_month_col(df[c])]
                if not metric_cols or not cat_cols:
                    continue
                matched_metric = self._match_column(norm_q, df[metric_cols])
                if not matched_metric:
                    for _group, aliases in METRIC_SYNONYMS.items():
                        if any(alias in q_lower for alias in aliases):
                            group_match = self._match_column(
                                " ".join(aliases), df[metric_cols]
                            )
                            if group_match:
                                matched_metric = group_match
                                break
                matched_cat = self._match_column(norm_q, df[cat_cols])
                if not matched_cat:
                    continue
                if not matched_metric:
                    matched_metric = metric_cols[0]
                sheet_score = self._score_sheet_for_question(
                    norm_q, sname, df, required_cols=[matched_cat, matched_metric]
                )
                if best_rank is None or sheet_score > best_rank[0]:
                    best_rank = (sheet_score, sname, df, matched_cat, matched_metric)

            if best_rank is not None:
                _, sname, df, cat_col, metric_col = best_rank
                logger.debug(
                    "analyzer_trace norm_q=%r intent=top_n groupby=False top_n=%s dim=%r metrics=%r sheet=%r handler=top_n_4c",
                    norm_q, _top_n, cat_col, [metric_col], sname,
                )
                if df[cat_col].duplicated().any():
                    agg_df = df.groupby(cat_col, dropna=False)[metric_col].sum().reset_index()
                else:
                    agg_df = df[[cat_col, metric_col]].copy()
                agg_df = agg_df[~agg_df[cat_col].astype(str).str.strip().str.lower().isin(SUMMARY_LABELS)]
                top_df = agg_df.nlargest(_top_n, metric_col).reset_index(drop=True)
                top_df.insert(0, "Rank", range(1, len(top_df) + 1))
                _, table = _format_pandas_result(top_df, max_rows=max(20, _top_n))
                lines = [f"Top {_top_n} by {metric_col} ({sname}):"]
                for _, row in top_df.iterrows():
                    lines.append(
                        f"{int(row['Rank'])}. {_serialize_cell(row[cat_col])}: {_format_num(row[metric_col])}"
                    )
                return {
                    "intent": "top_n",
                    "handled": True,
                    "sheets_used": [sname],
                    "summary": "\n".join(lines),
                    "matched_rows": [],
                    "supporting_table": table,
                }

        # 5. Aggregations: Average, Sum, Total, Min, Max, Highest, Lowest, Min+Max
        agg_intent = None
        _has_top_n_word = bool(re.search(r"\btop\s+\d+\b", q_lower)) or bool(
            re.search(r"\btop\s+(?:one|two|three|four|five|six|seven|eight|nine|ten)\b", q_lower)
        )
        has_max = bool(re.search(
            r"\b(?:highest|maximum|max|largest|best|most|greatest)\b", q_lower
        )) or (
            "top " in q_lower and not _has_top_n_word
        )
        has_min = bool(re.search(
            r"\b(?:lowest|minimum|min|smallest|cheapest)\b", q_lower
        )) or (
            "least" in q_lower and not re.search(r"\bat\s+least\b", q_lower)
        )

        if has_max and has_min:
            agg_intent = "min_max"
        elif has_max:
            agg_intent = "max"
        elif has_min:
            agg_intent = "min"
        elif any(kw in q_lower for kw in ("average", "mean", "avg")):
            agg_intent = "mean"
        elif any(kw in q_lower for kw in ("sum", "total")):
            agg_intent = "sum"

        # Before running generic column sum/max, check if query explicitly targets a summary row
        # such as "Gross Revenue (A)" or "Net Business Margin" in Management Profitability.
        if agg_intent == "sum" and not any(
            self._match_column(question, df[_metric_num_cols(df)])
            for df in target_sheets.values()
            if _metric_num_cols(df)
        ):
            search_first = self._search_and_project_rows(question, target_sheets, max_rows=20)
            if search_first is not None:
                return search_first

        if agg_intent:
            norm_q = self._normalize_question_for_matching(question)
            best_agg: Optional[Tuple[int, str, pd.DataFrame, str, Optional[str]]] = None
            which_dim_match = re.search(r"\bwhich\s+(\w+)\b", q_lower)
            which_dim_tok = which_dim_match.group(1) if which_dim_match else None

            for sname, df in target_sheets.items():
                metric_cols = _metric_num_cols(df)
                if not metric_cols:
                    continue
                target_col = self._match_column(question, df[metric_cols]) or self._match_column(norm_q, df[metric_cols])
                if not target_col:
                    continue
                sheet_score = self._score_sheet_for_question(norm_q, sname, df, required_cols=[target_col])
                cat_cols = [
                    c for c in df.select_dtypes(exclude="number").columns
                    if not _is_index_col(c)
                ]
                dim_for_agg: Optional[str] = None
                if cat_cols:
                    dim_for_agg = (
                        self._match_column(which_dim_tok, df[cat_cols])
                        if which_dim_tok
                        else self._match_column(norm_q, df[cat_cols])
                    )
                    if dim_for_agg:
                        sheet_score += 25
                        if not df[dim_for_agg].duplicated().any():
                            sheet_score += 30
                if best_agg is None or sheet_score > best_agg[0]:
                    best_agg = (sheet_score, sname, df, target_col, dim_for_agg)

            if best_agg is not None:
                _, sname, df, target_col, dim_for_agg = best_agg
                logger.debug(
                    "analyzer_trace norm_q=%r intent=%s groupby=False top_n=%s dim=%r metrics=%r sheet=%r handler=agg_5",
                    norm_q, agg_intent, _top_n, dim_for_agg, [target_col], sname,
                )

                if agg_intent == "min_max":
                    if dim_for_agg and dim_for_agg in df.columns:
                        clean_df = df[~df[dim_for_agg].astype(str).str.strip().str.lower().isin(SUMMARY_LABELS)]
                        if clean_df[dim_for_agg].duplicated().any():
                            work_df = clean_df.groupby(dim_for_agg, dropna=False)[target_col].sum().reset_index()
                        else:
                            work_df = clean_df[[dim_for_agg, target_col]].dropna(subset=[target_col]).copy()
                        max_val = work_df[target_col].max()
                        min_val = work_df[target_col].min()
                        max_rows = work_df[work_df[target_col] == max_val]
                        min_rows = work_df[work_df[target_col] == min_val]
                        max_labels = ", ".join(str(_serialize_cell(r[dim_for_agg])) for _, r in max_rows.iterrows())
                        min_labels = ", ".join(str(_serialize_cell(r[dim_for_agg])) for _, r in min_rows.iterrows())
                        table_rows = [
                            {"Extreme": "Highest", dim_for_agg: _serialize_cell(r[dim_for_agg]), target_col: _serialize_cell(r[target_col])}
                            for _, r in max_rows.iterrows()
                        ] + [
                            {"Extreme": "Lowest", dim_for_agg: _serialize_cell(r[dim_for_agg]), target_col: _serialize_cell(r[target_col])}
                            for _, r in min_rows.iterrows()
                        ]
                        return {
                            "intent": "min_max",
                            "handled": True,
                            "sheets_used": [sname],
                            "summary": (
                                f"Highest {target_col} in {sname}: {_format_num(max_val)} — {max_labels}.\n"
                                f"Lowest {target_col} in {sname}: {_format_num(min_val)} — {min_labels}."
                            ),
                            "matched_rows": [],
                            "supporting_table": {
                                "columns": ["Extreme", dim_for_agg, target_col],
                                "rows": table_rows,
                            },
                        }
                    series = df[target_col].dropna()
                    if not series.empty:
                        return {
                            "intent": "min_max",
                            "handled": True,
                            "sheets_used": [sname],
                            "summary": (
                                f"Highest {target_col} in {sname}: {_format_num(series.max())}.\n"
                                f"Lowest {target_col} in {sname}: {_format_num(series.min())}."
                            ),
                            "matched_rows": [],
                            "supporting_table": None,
                        }

                # If the user asked "which <dim> has the max/min ..." and the chosen sheet
                # has multiple rows per <dim>, aggregate by <dim> first instead of returning
                # a single transaction row.
                if agg_intent in {"max", "min"} and dim_for_agg and df[dim_for_agg].duplicated().any():
                    clean_df = df[~df[dim_for_agg].astype(str).str.strip().str.lower().isin(SUMMARY_LABELS)]
                    grouped = clean_df.groupby(dim_for_agg, dropna=False)[target_col].sum().reset_index()
                    extreme_val = grouped[target_col].max() if agg_intent == "max" else grouped[target_col].min()
                    winners = grouped[grouped[target_col] == extreme_val]
                    winners_text = ", ".join(str(_serialize_cell(r[dim_for_agg])) for _, r in winners.iterrows())
                    label = "Highest" if agg_intent == "max" else "Lowest"
                    return {
                        "intent": agg_intent,
                        "handled": True,
                        "sheets_used": [sname],
                        "summary": f"{label} {target_col} in {sname}: {_format_num(extreme_val)} — {winners_text}.",
                        "matched_rows": [],
                        "supporting_table": None,
                    }

                series = df[target_col].dropna()
                if not series.empty:
                    excel_rows = df.attrs.get("excel_rows", list(range(2, len(df) + 2)))
                    if agg_intent in {"max", "min"}:
                        extreme_val = series.max() if agg_intent == "max" else series.min()
                        mask = df[target_col] == extreme_val
                        winning_indices = df.index[mask].tolist()
                        matched_rows = []
                        label_cols = [c for c in df.select_dtypes(exclude="number").columns]
                        winners_text = []
                        for i in winning_indices[:10]:
                            row_num = int(excel_rows[i]) if i < len(excel_rows) else int(i) + 2
                            rec = {str(c): _serialize_cell(df.loc[i, c]) for c in df.columns}
                            matched_rows.append(
                                {
                                    "sheet_name": sname,
                                    "row_number": row_num,
                                    "row_data": rec,
                                }
                            )
                            label_val = next(
                                (str(rec[c]) for c in label_cols if rec.get(c) is not None),
                                f"Row {row_num}",
                            )
                            winners_text.append(f"{label_val} (Row {row_num})")
                        label = "Highest" if agg_intent == "max" else "Lowest"
                        return {
                            "intent": agg_intent,
                            "handled": True,
                            "sheets_used": [sname],
                            "summary": f"{label} {target_col} in {sname}: {_format_num(extreme_val)} — {', '.join(winners_text)}.",
                            "matched_rows": matched_rows,
                            "supporting_table": None,
                        }
                    elif agg_intent == "mean":
                        val = float(series.mean())
                        return {
                            "intent": "mean",
                            "handled": True,
                            "sheets_used": [sname],
                            "summary": f"Average {target_col} in {sname}: {_format_num(val)} (across {len(series)} records).",
                            "matched_rows": [],
                            "supporting_table": None,
                        }
                    elif agg_intent == "sum":
                        val = float(series.sum())
                        return {
                            "intent": "sum",
                            "handled": True,
                            "sheets_used": [sname],
                            "summary": f"Total {target_col} in {sname}: {_format_num(val)} (across {len(series)} records).",
                            "matched_rows": [],
                            "supporting_table": None,
                        }

        # 6. Filtered Field Projection / Exact Row Search
        search_res = self._search_and_project_rows(question, target_sheets, max_rows=20)
        if search_res is not None:
            return search_res

        correction = self._query_correction(question, sheets)
        no_match_summary = (
            "I could not find matching data for this query in the uploaded workbook."
        )
        if correction:
            no_match_summary += f" {correction}"
        logger.debug(
            "analyzer_trace norm_q=%r intent=no_match groupby=%s top_n=%s dim=None metrics=[] sheet=None handler=no_match",
            self._normalize_question_for_matching(question), _groupby_signal, _top_n,
        )
        return {
            "intent": "no_match",
            "handled": True,
            "sheets_used": [],
            "summary": no_match_summary,
            "matched_rows": [],
            "supporting_table": None,
        }
