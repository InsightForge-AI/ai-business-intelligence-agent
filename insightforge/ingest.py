"""Turn an uploaded file into either a clean table or pages of text."""

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from PIL import Image

TABLE_TYPES = {".csv", ".xlsx"}
TEXT_TYPES = {".pdf", ".docx", ".txt", ".md"}
IMAGE_TYPES = {".png", ".jpg", ".jpeg"}
MAX_UNPACKED = 200 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_PAGES = 300
MAX_ROWS = 500_000
SUPPORTED = TABLE_TYPES | TEXT_TYPES | IMAGE_TYPES

_MONEY = re.compile(r"^\(?-?\s*[$€£₹]?\s*-?\d[\d,]*(\.\d+)?\s*%?\)?$")
_DATE_NAME = re.compile(r"date|month|day|time|period|week|created|ordered", re.I)
_DATE_SHAPE = re.compile(r"\d{1,4}[-/. ](\d{1,2}|[A-Za-z]{3,9})([-/. ,]+\d{1,4})?|[A-Za-z]{3,9}[ ,-]+\d{2,4}")


class IngestError(ValueError):
    """The file cannot be used. The message is safe to show to the user."""


@dataclass
class Loaded:
    table: pd.DataFrame | None = None
    pages: list[str] = field(default_factory=list)


def load(path: Path) -> Loaded:
    ext = path.suffix.lower()
    if ext not in SUPPORTED:
        raise IngestError(f"Unsupported file type '{ext}'. Use one of: {', '.join(sorted(SUPPORTED))}")
    try:
        _check_size_inside(path, ext)
        if ext in TABLE_TYPES:
            return Loaded(table=clean_table(_read_table(path, ext)))
        pages = [p.strip() for p in _read_pages(path, ext)]
    except IngestError:
        raise
    except Exception as exc:
        raise IngestError(f"Could not read this {ext} file. It may be damaged or mislabelled.") from exc
    if not any(pages) and ext not in IMAGE_TYPES:
        raise IngestError("No text was found in this file. Scanned PDFs should be uploaded as images.")
    return Loaded(pages=pages)


def _check_size_inside(path: Path, ext: str) -> None:
    """Small files can unpack into enormous ones. Refuse those before reading them."""
    if ext in (".xlsx", ".docx"):
        with zipfile.ZipFile(path) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED:
                raise IngestError("This file is too large once unpacked.")
    elif ext in IMAGE_TYPES:
        with Image.open(path) as image:
            if image.width * image.height > MAX_PIXELS:
                raise IngestError("This image is too large. Use one under 40 megapixels.")
            image.verify()


def _read_table(path: Path, ext: str) -> pd.DataFrame:
    if ext == ".xlsx":
        sheets = pd.read_excel(path, sheet_name=None)
        return max(sheets.values(), key=len)
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            header = path.read_text(encoding=encoding).split("\n", 1)[0]
        except UnicodeDecodeError:
            continue
        separator = max(",;\t|", key=header.count)
        return pd.read_csv(path, encoding=encoding, sep=separator)
    raise IngestError("The CSV is not in a readable text encoding. Save it as UTF-8 and try again.")


def _read_pages(path: Path, ext: str) -> list[str]:
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(path)
        if len(reader.pages) > MAX_PAGES:
            raise IngestError(f"This PDF has more than {MAX_PAGES} pages. Split it and try again.")
        return [page.extract_text() or "" for page in reader.pages]
    if ext == ".docx":
        import docx

        document = docx.Document(str(path))
        rows = [" | ".join(c.text for c in row.cells) for t in document.tables for row in t.rows]
        return ["\n".join([p.text for p in document.paragraphs] + rows)]
    if ext in IMAGE_TYPES:
        return [_ocr(path)]
    return [path.read_text(encoding="utf-8", errors="replace")]


_reader = None


def _ocr(path: Path) -> str:
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        return ""  # The image can still be shown to a vision model.
    global _reader
    _reader = _reader or RapidOCR()  # loading the model takes longer than reading a page
    result, _ = _reader(str(path))
    return "\n".join(_respace(line[1]) for line in result or [])


def _respace(line: str) -> str:
    """The OCR model often drops spaces. Restore the ones that are obvious from case, digits and stops."""
    line = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[a-z])(?=\d)|(?<=\d)(?=[A-Za-z]{3})|(?<=[a-z][.,:;])(?=\w)", " ", line)
    return re.sub(r"\s+", " ", line).strip()


def clean_table(df: pd.DataFrame) -> pd.DataFrame:
    """Drop empty rows/columns, and give money-like and date-like text its real type."""
    df = df.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    if df.empty:
        raise IngestError("The table has no rows.")
    if len(df) > MAX_ROWS:
        raise IngestError(f"The table has more than {MAX_ROWS:,} rows. Split it and try again.")
    df.columns = [str(c).strip() for c in df.columns]
    if df.columns.duplicated().any():
        raise IngestError("Two columns have the same name. Rename one and try again.")
    for name in df.columns:
        column = df[name]
        if pd.api.types.is_numeric_dtype(column) or pd.api.types.is_datetime64_any_dtype(column):
            continue
        text = column.dropna().astype(str).str.strip()
        if text.empty:
            continue
        if text.str.match(_MONEY).mean() > 0.95:
            df[name] = _to_number(column)
        elif _DATE_NAME.search(name) or text.str.fullmatch(_DATE_SHAPE).mean() > 0.95:
            parsed = _to_date(column)
            if parsed is not None:
                df[name] = parsed
                continue
            df[name] = column.where(column.isna(), column.astype(str).str.strip())
        else:
            df[name] = column.where(column.isna(), column.astype(str).str.strip())
    return df


def _to_number(column: pd.Series) -> pd.Series:
    text = column.astype("string").str.strip()
    negative = text.str.startswith("(") | text.str.contains("-", regex=False)
    number = pd.to_numeric(text.str.replace(r"[^\d.]", "", regex=True), errors="coerce").astype(float)
    return number.where(~negative.fillna(False).astype(bool), -number)


def _to_date(column: pd.Series) -> pd.Series | None:
    """Parse dates. Slashed dates are month-first unless some value proves the column is day-first."""
    text = column.astype("string").str.strip()
    if not text.dropna().str.contains(r"\d", regex=True).all():
        return None
    first = pd.to_numeric(text.str.extract(r"^(\d{1,2})[-/.]\d{1,2}[-/.]\d{2,4}")[0], errors="coerce")
    day_first = bool((first > 12).any())
    try:
        parsed = pd.to_datetime(text, errors="coerce", format="mixed", dayfirst=day_first)
    except (ValueError, TypeError):  # for example a mix of time zones
        return None
    if parsed.notna().sum() < 0.98 * column.notna().sum():
        return None
    return parsed.dt.tz_localize(None) if parsed.dt.tz is not None else parsed
