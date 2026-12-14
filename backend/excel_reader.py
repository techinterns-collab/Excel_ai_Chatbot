import os
from datetime import date, datetime
from typing import Any, Dict, List, Set, Tuple
import pandas as pd


class ExcelValidationError(ValueError):
    """Raised when an uploaded Excel file fails validation or parsing."""


XLSX_MAGIC = b"PK\x03\x04"
XLSX_EMPTY_MAGIC = b"PK\x05\x06"
XLS_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def get_file_extension(filename: str) -> str:
    """Return the lowercase file extension without a leading dot."""
    if not filename or "." not in filename:
        return ""
    return filename.rsplit(".", 1)[1].strip().lower()


def validate_upload_metadata(
    filename: str,
    file_size_bytes: int,
    allowed_extensions: Set[str],
    max_size_bytes: int,
) -> str:
    """Validate uploaded filename, extension, and byte size."""
    if not filename or not filename.strip():
        raise ExcelValidationError("No file was selected for upload.")

    ext = get_file_extension(filename)
    if ext not in allowed_extensions:
        allowed_str = ", ".join(sorted(f".{e}" for e in allowed_extensions))
        raise ExcelValidationError(
            f"Unsupported file format '.{ext or 'unknown'}'. Please upload {allowed_str} files only."
        )

    if file_size_bytes <= 0:
        raise ExcelValidationError("The uploaded Excel file is empty.")

    if file_size_bytes > max_size_bytes:
        max_mb = max_size_bytes / (1024 * 1024)
        raise ExcelValidationError(
            f"File size exceeds the maximum allowed limit of {max_mb:.1f} MB."
        )

    return ext


def validate_file_signature(file_path: str, extension: str) -> None:
    """Verify file magic bytes match the declared Excel format."""
    if not os.path.exists(file_path):
        raise ExcelValidationError("Uploaded file could not be found on disk.")

    with open(file_path, "rb") as f:
        header = f.read(8)

    if len(header) < 4:
        raise ExcelValidationError("The uploaded file is too small to be a valid Excel document.")

    if extension == "xlsx":
        if not (header.startswith(XLSX_MAGIC) or header.startswith(XLSX_EMPTY_MAGIC)):
            raise ExcelValidationError(
                "Invalid .xlsx file content. The file may be corrupted or renamed."
            )
    elif extension == "xls":
        if not header.startswith(XLS_MAGIC):
            raise ExcelValidationError(
                "Invalid .xls file content. The file may be corrupted or renamed."
            )


def _clean_column_names(columns: List[Any]) -> List[str]:
    """Normalize header names, replacing unnamed headers and resolving duplicates."""
    seen: Dict[str, int] = {}
    cleaned: List[str] = []

    for idx, col in enumerate(columns):
        name = "" if col is None or (isinstance(col, float) and pd.isna(col)) else str(col).strip()
        if not name or name.lower().startswith("unnamed:"):
            name = f"Column_{idx + 1}"

        if name in seen:
            seen[name] += 1
            unique_name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
            unique_name = name
        cleaned.append(unique_name)

    return cleaned


def _serialize_cell(value: Any) -> Any:
    """Convert cell values into JSON-serializable Python primitives."""
    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass

    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    if hasattr(value, "item"):
        return value.item()
    return value


def _maybe_promote_header_row(df: pd.DataFrame) -> Tuple[pd.DataFrame, int]:
    """Promote an inner header row if the top row is mostly unnamed/banner cells.

    Returns (adjusted_df, row_offset) where row_offset is added to orig_idx + 2
    to preserve exact 1-based Excel row numbers.
    """
    if df.empty or len(df.columns) == 0:
        return df, 0

    unnamed_count = sum(
        1 for c in df.columns
        if c is None or (isinstance(c, str) and c.startswith("Unnamed:")) or (isinstance(c, float) and pd.isna(c))
    )
    if unnamed_count / len(df.columns) < 0.5:
        return df, 0

    for pos in range(min(5, len(df))):
        row_vals = list(df.iloc[pos].values)
        non_null = [v for v in row_vals if v is not None and not (isinstance(v, float) and pd.isna(v)) and str(v).strip() != ""]
        str_like = [v for v in non_null if isinstance(v, str) and not v.strip().replace(".", "", 1).isdigit()]
        if len(non_null) >= max(2, int(len(df.columns) * 0.5)) and len(str_like) >= int(len(non_null) * 0.6):
            new_df = df.iloc[pos + 1 :].copy()
            new_df.columns = _clean_column_names(row_vals)
            # In raw df, header was row 1 and iloc[pos] was Excel row pos + 2,
            # so remaining rows already have their original pandas index matching Excel row idx + 2.
            return new_df, 0

    return df, 0


def read_excel_workbook(file_path: str) -> Dict[str, pd.DataFrame]:
    """Read all sheets from an .xls or .xlsx workbook into cleaned DataFrames.

    Each returned DataFrame preserves original 1-based Excel row numbers in
    `df.attrs["excel_rows"]` (assuming header row is row 1).
    """
    ext = get_file_extension(file_path)
    if ext not in {"xls", "xlsx"}:
        raise ExcelValidationError("Unsupported Excel file extension.")

    validate_file_signature(file_path, ext)
    engine = "openpyxl" if ext == "xlsx" else "xlrd"

    try:
        raw_sheets: Dict[str, pd.DataFrame] = pd.read_excel(
            file_path,
            sheet_name=None,
            engine=engine,
        )
    except ExcelValidationError:
        raise
    except Exception as exc:
        raise ExcelValidationError(f"Failed to read Excel file: {exc}") from exc

    if not raw_sheets:
        raise ExcelValidationError("The Excel workbook does not contain any sheets.")

    cleaned_sheets: Dict[str, pd.DataFrame] = {}
    non_empty_found = False

    for sheet_name, df in raw_sheets.items():
        sheet_key = str(sheet_name).strip() or "Sheet1"
        if df is None:
            continue

        df, row_offset = _maybe_promote_header_row(df.copy())
        df.columns = _clean_column_names(list(df.columns))
        df = df.dropna(how="all")

        # Preserve original Excel row numbers (index 0 => Excel row 2)
        excel_rows = [int(idx) + 2 + row_offset for idx in df.index]
        df = df.reset_index(drop=True)
        df.attrs["excel_rows"] = excel_rows

        # Trim surrounding whitespace on string columns while keeping NaNs intact
        for col in df.columns:
            if df[col].dtype == object:
                df[col] = df[col].apply(lambda v: v.strip() if isinstance(v, str) else v)

        if not df.empty or len(df.columns) > 0:
            cleaned_sheets[sheet_key] = df
        if not df.empty:
            non_empty_found = True

    if not cleaned_sheets or not non_empty_found:
        raise ExcelValidationError(
            "All sheets in the uploaded Excel file are empty. Please upload a file with data."
        )

    return cleaned_sheets


def compute_missing_counts(df: pd.DataFrame) -> Dict[str, int]:
    """Count NaN/None and whitespace-only string cells per column."""
    missing: Dict[str, int] = {}
    for col in df.columns:
        series = df[col]
        null_mask = series.isna()
        if series.dtype == object:
            empty_str_mask = series.apply(lambda v: isinstance(v, str) and v.strip() == "")
            count = int((null_mask | empty_str_mask).sum())
        else:
            count = int(null_mask.sum())
        missing[str(col)] = count
    return missing


def get_sheet_chunk(
    sheet_name: str,
    df: pd.DataFrame,
    offset: int = 0,
    limit: int = 200,
) -> Dict[str, Any]:
    """Return a paginated chunk of serialized rows for a single sheet."""
    total_rows = int(len(df))
    safe_offset = max(0, int(offset))
    safe_limit = max(1, min(int(limit), 1000))
    excel_rows = df.attrs.get("excel_rows", list(range(2, total_rows + 2)))

    chunk_df = df.iloc[safe_offset : safe_offset + safe_limit]
    rows: List[Dict[str, Any]] = []
    for rel_idx, (_, row) in enumerate(chunk_df.iterrows()):
        abs_idx = safe_offset + rel_idx
        record = {str(col): _serialize_cell(row[col]) for col in df.columns}
        record["_excel_row"] = excel_rows[abs_idx] if abs_idx < len(excel_rows) else abs_idx + 2
        rows.append(record)

    return {
        "sheet_name": sheet_name,
        "offset": safe_offset,
        "limit": safe_limit,
        "total_rows": total_rows,
        "has_more": (safe_offset + len(rows)) < total_rows,
        "rows": rows,
    }


def build_workbook_preview(
    sheets: Dict[str, pd.DataFrame],
    max_rows: int = 200,
) -> Dict[str, Any]:
    """Build a JSON-serializable summary and initial chunked row preview for all sheets."""
    sheet_previews: List[Dict[str, Any]] = []
    total_rows = 0

    for sheet_name, df in sheets.items():
        row_count = int(len(df))
        total_rows += row_count
        missing_counts = compute_missing_counts(df)
        chunk = get_sheet_chunk(sheet_name, df, offset=0, limit=max_rows)

        sheet_previews.append(
            {
                "sheet_name": sheet_name,
                "row_count": row_count,
                "column_count": int(len(df.columns)),
                "columns": [str(col) for col in df.columns],
                "dtypes": {str(col): str(df[col].dtype) for col in df.columns},
                "missing_counts": missing_counts,
                "preview_rows": chunk["rows"],
                "page_size": chunk["limit"],
                "has_more": chunk["has_more"],
                "truncated": chunk["has_more"],
            }
        )

    return {
        "sheet_count": len(sheet_previews),
        "total_rows": total_rows,
        "sheets": sheet_previews,
    }
