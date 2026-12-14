from typing import Any, Dict, List
import pandas as pd

from backend.excel_reader import _serialize_cell, compute_missing_counts


def _format_cell_for_text(value: Any) -> str:
    """Format a cell value cleanly for embedding and retrieval text."""
    serialized = _serialize_cell(value)
    if serialized is None or (isinstance(serialized, str) and serialized.strip() == ""):
        return "EMPTY"
    return str(serialized)


def build_sheet_summary_chunk(sheet_name: str, df: pd.DataFrame) -> Dict[str, Any]:
    """Create a descriptive metadata chunk summarizing an Excel sheet."""
    row_count = int(len(df))
    col_names = [str(c) for c in df.columns]
    missing_counts = compute_missing_counts(df)
    missing_cols = [f"{col} ({cnt} empty)" for col, cnt in missing_counts.items() if cnt > 0]

    numeric_cols = df.select_dtypes(include="number").columns.tolist()
    numeric_highlights: List[str] = []
    for col in numeric_cols[:8]:
        series = df[col].dropna()
        if not series.empty:
            numeric_highlights.append(
                f"{col}: min={series.min():.4g}, max={series.max():.4g}, avg={series.mean():.4g}"
            )

    parts = [
        f"Sheet Summary for '{sheet_name}'",
        f"Total Records: {row_count}",
        f"Total Columns: {len(col_names)}",
        f"Columns: {', '.join(col_names)}",
        f"Column Types: {', '.join(f'{c} ({df[c].dtype})' for c in col_names)}",
    ]
    if missing_cols:
        parts.append(f"Columns with empty values: {', '.join(missing_cols)}")
    else:
        parts.append("Columns with empty values: None")

    if numeric_highlights:
        parts.append(f"Numeric Highlights: {'; '.join(numeric_highlights)}")

    return {
        "chunk_id": f"{sheet_name}::summary",
        "chunk_type": "summary",
        "sheet_name": sheet_name,
        "row_number": None,
        "text": " | ".join(parts),
        "row_data": {
            "sheet_name": sheet_name,
            "row_count": row_count,
            "columns": col_names,
            "missing_counts": missing_counts,
        },
    }


def process_sheets_to_chunks(sheets: Dict[str, pd.DataFrame]) -> List[Dict[str, Any]]:
    """Convert all Excel sheets and rows into searchable text chunks with metadata."""
    chunks: List[Dict[str, Any]] = []

    for sheet_name, df in sheets.items():
        chunks.append(build_sheet_summary_chunk(sheet_name, df))
        excel_rows = df.attrs.get("excel_rows", list(range(2, len(df) + 2)))

        for idx, (_, row) in enumerate(df.iterrows()):
            excel_row = int(excel_rows[idx]) if idx < len(excel_rows) else idx + 2
            row_pairs: List[str] = []
            row_data: Dict[str, Any] = {}

            for col in df.columns:
                col_str = str(col)
                raw_val = row[col]
                row_data[col_str] = _serialize_cell(raw_val)
                row_pairs.append(f"{col_str}: {_format_cell_for_text(raw_val)}")

            chunk_text = f"Sheet: {sheet_name} | Row: {excel_row} | " + " | ".join(row_pairs)
            chunks.append(
                {
                    "chunk_id": f"{sheet_name}::row::{excel_row}",
                    "chunk_type": "row",
                    "sheet_name": sheet_name,
                    "row_number": excel_row,
                    "text": chunk_text,
                    "row_data": row_data,
                }
            )

    return chunks
