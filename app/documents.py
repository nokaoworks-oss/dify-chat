"""引用元の元ファイルを、右パネルで表示できる形に変換する。"""

import csv
import io
import logging
import unicodedata
import zipfile

import mammoth
from openpyxl import load_workbook
from pypdf import PdfReader

TEXT_EXTS = {"txt", "html", "htm", "json", "jsonl", "xml", "yaml", "yml", "log"}
MARKDOWN_EXTS = {"md", "markdown", "mdx"}
MAX_ROWS = 1000  # 表は 1 シートあたりこの行数まで表示する。全体はダウンロードで確認する
MAX_PAGES = 300  # PDF で引用箇所を探すページ数の上限
log = logging.getLogger("dify_chat")


def is_pdf(data: bytes) -> bool:
    return data.startswith(b"%PDF-")


def preview(name: str, data: bytes, excerpt: str, max_mb: int) -> dict:
    """表示用のデータ。kind は pdf / html / table / markdown / text / none（表示できない）。

    max_mb は docx と xlsx の、展開で増える大きさの上限。変換が重くなり、他の利用者の画面まで遅くなるのを防ぐ。
    """
    ext = name.rsplit(".", 1)[-1].lower()
    try:
        if is_pdf(data):
            return {"kind": "pdf", "page": _find_page_or_none(data, excerpt)}
        if ext in ("docx", "xlsx") and _expansion(data) > max_mb * 1024 * 1024:
            log.warning("source: 大きすぎるため変換しません ext=%s", ext)
            return {"kind": "none"}
        if ext == "docx":
            return {"kind": "html", "html": mammoth.convert_to_html(io.BytesIO(data)).value}
        if ext == "xlsx":
            return {"kind": "table", "sheets": _read_xlsx(data)}
        if ext in ("csv", "tsv"):
            rows = csv.reader(io.StringIO(to_text(data), newline=""), delimiter="\t" if ext == "tsv" else ",")
            return {"kind": "table", "sheets": [_sheet("", rows)]}
        if ext in MARKDOWN_EXTS:
            return {"kind": "markdown", "text": to_text(data)}
        if ext in TEXT_EXTS:
            return {"kind": "text", "text": to_text(data)}
    except Exception as e:  # 壊れたファイルなどはライブラリごとに例外が違う。表示できなくてもダウンロードはできるようにする
        log.warning("source: 変換できません ext=%s %s", ext, type(e).__name__)
    return {"kind": "none"}


def _expansion(data: bytes) -> int:
    # 画像は圧縮されてもほとんど縮まないため、画像の多い文書はこの値が大きくならない
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return sum(max(0, f.file_size - f.compress_size) for f in archive.infolist())


def to_text(data: bytes) -> str:
    """Shift_JIS などで保存された日本語ファイルも読めるようにする。"""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    for encoding in ("utf-8-sig", "cp932", "euc_jp"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


def _sheet(name: str, rows) -> dict:
    shown = []
    for row in rows:
        if len(shown) == MAX_ROWS:
            return {"name": name, "rows": shown, "truncated": True}
        shown.append(["" if cell is None else str(cell) for cell in row])
    return {"name": name, "rows": shown, "truncated": False}


def _read_xlsx(data: bytes) -> list[dict]:
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        return [_sheet(s.title, s.iter_rows(values_only=True)) for s in book.worksheets if s.sheet_state == "visible"]
    finally:
        book.close()


def _find_page_or_none(pdf: bytes, excerpt: str) -> int | None:
    try:
        return find_page(pdf, excerpt)
    except Exception as e:  # ページが分からなくても、1 ページ目から表示する
        log.warning("source: PDF のページを特定できません %s", type(e).__name__)
        return None


def _normalize(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if not c.isspace())


def find_page(pdf: bytes, excerpt: str) -> int | None:
    """抜粋が載っているページ（1 始まり）。openwebui-dify-bridge の _find_page と同じ探し方。"""
    target = _normalize(excerpt)
    if not target:
        return None
    text, page_of = "", []
    for number, page in enumerate(PdfReader(io.BytesIO(pdf)).pages, start=1):
        if number > MAX_PAGES:
            break
        part = _normalize(page.extract_text() or "")
        text += part
        page_of += [number] * len(part)
    position = text.find(target)
    # 取り出した文字に差があり完全に一致しないときは、抜粋の一部（12 文字ずつ）で探す
    offset = 0
    while position < 0 and offset + 12 <= len(target):
        position = text.find(target[offset : offset + 12])
        offset += 6
    return page_of[position] if position >= 0 else None
