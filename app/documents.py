"""引用元の元ファイルを、右パネルで表示できる形に変換する。"""

import csv
import io
import logging
import re
import threading
import unicodedata
import zipfile
from ctypes import byref
from difflib import SequenceMatcher

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from . import sheets, slides

TEXT_EXTS = {"txt", "json", "jsonl", "xml", "yaml", "yml", "log"}
MARKDOWN_EXTS = {"md", "markdown", "mdx"}
MAX_PAGES = 300  # PDF で引用箇所や検索した文字を探すページ数の上限
MAX_FOUND = 1000  # PDF の中の検索で見つける数の上限
MARKER = (255, 235, 59, 255)  # 引用箇所の色（RGBA）。画面の mark と同じ黄色
FOUND = (255, 183, 77, 255)  # 検索で見つかった箇所
CURRENT = (245, 124, 0, 255)  # そのうち、いま見ている箇所
_pdfium_lock = threading.Lock()  # PDFium は同時に使えない
log = logging.getLogger("dify_chat")


def is_pdf(data: bytes) -> bool:
    return data.startswith(b"%PDF-")


def preview(name: str, data: bytes, excerpt: str, max_mb: int) -> dict:
    """表示用のデータ。kind は pdf / docx / slides / table / html / markdown / text / none（表示できない）。

    max_mb は docx、xlsx、pptx の、展開で増える大きさの上限。表示が重くなり、サーバーや利用者の画面が止まるのを防ぐ。
    """
    ext = name.rsplit(".", 1)[-1].lower()
    try:
        if is_pdf(data):
            return {"kind": "pdf", "page": mark_pdf(data, excerpt)[1]}
        if ext in ("docx", "xlsx", "pptx") and _expansion(data) > max_mb * 1024 * 1024:
            log.warning("source: 大きすぎるため変換しません ext=%s", ext)
            return {"kind": "none"}
        if ext == "docx":
            return {"kind": "docx"}  # 画面側で元ファイルを読んで描く
        if ext == "xlsx":
            return {"kind": "table", "sheets": sheets.read_xlsx(data, excerpt)}
        if ext == "pptx":
            return {"kind": "slides", **slides.read_pptx(data)}
        if ext in ("csv", "tsv"):
            rows = csv.reader(io.StringIO(to_text(data), newline=""), delimiter="\t" if ext == "tsv" else ",")
            return {"kind": "table", "sheets": sheets.read_csv(rows, excerpt)}
        if ext in ("html", "htm"):
            return {"kind": "html", "text": to_text(data)}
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


def mark_pdf(data: bytes, excerpt: str) -> tuple[bytes, int | None]:
    """引用箇所に黄色のマーカーを付けた PDF と、そのページ（1 始まり）。見つからなければ元の PDF と None。"""
    try:
        with _pdfium_lock:
            text, chars = _read_pdf(data)
        spans = _find_spans(text, excerpt)
        if not spans:
            return data, None
        marks = _marks(chars, spans)
        with _pdfium_lock:
            return _add_markers(data, marks, MARKER), min(marks) + 1
    except Exception as e:  # マーカーを付けられなくても、元の PDF は表示する
        log.warning("source: PDF の引用箇所を特定できません %s", type(e).__name__)
        return data, None


def find_in_pdf(data: bytes, text: str) -> list[int]:
    """検索した文字がある箇所の、ページ（1 始まり）の一覧。"""
    return [chars[start][0] + 1 for chars, start, _ in _search_pdf(data, text)]


def mark_found(data: bytes, text: str, current: int) -> bytes:
    """検索で見つかった箇所に印を付けた PDF。current 番目（0 始まり）は濃い色にする。"""
    found = _search_pdf(data, text)
    for color, hits in ((FOUND, found[:current] + found[current + 1 :]), (CURRENT, found[current : current + 1])):
        if hits:
            marks = _marks(hits[0][0], [(start, end) for _, start, end in hits])
            with _pdfium_lock:
                data = _add_markers(data, marks, color)
    return data


def _search_pdf(data: bytes, text: str) -> list[tuple]:
    target = _search_key(text)
    if not target:
        return []
    with _pdfium_lock:
        body, chars = _read_pdf(data, _search_key)
    # 濁点などが続くときは、「か」で「が」を見つけたことになるので除く
    pattern = re.escape(target) + "(?![\u0300-\u036f\u3099\u309a])"
    return [(chars, m.start(), m.end()) for m in re.finditer(pattern, body)][:MAX_FOUND]


def _search_key(text: str) -> str:
    """検索では、全角と半角、大文字と小文字、空白と改行の違いだけを無視する。画面側の searchKey と同じ。

    濁点を分けておくと、「ｶﾞ」のように 2 文字で書かれたものも「ガ」と同じになる。
    """
    return "".join(c for c in unicodedata.normalize("NFKD", text).lower() if c.isprintable() and not c.isspace())


def _marks(chars: list[tuple[int, int]], spans: list[tuple[int, int]]) -> dict[int, list[tuple[int, int]]]:
    """ページ -> （先頭の文字, 文字数）の一覧。"""
    marks: dict[int, list[tuple[int, int]]] = {}
    for start, end in spans:
        for page in sorted({page for page, _ in chars[start:end]}):
            indexes = [index for number, index in chars[start:end] if number == page]
            marks.setdefault(page, []).append((indexes[0], indexes[-1] - indexes[0] + 1))
    return marks


def _normalize(text: str) -> str:
    """文字と数字だけにする。改行、空白、記号は、Dify が取り出すときや整えるときに変わることがある。"""
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def _read_pdf(data: bytes, normalize=None) -> tuple[str, list[tuple[int, int]]]:
    """本文と、その 1 文字ごとの（ページ, ページ内の文字の番号）。Dify と同じ PDFium で読む。"""
    text, chars = [], []
    with pdfium.PdfDocument(data) as pdf:
        for number in range(min(len(pdf), MAX_PAGES)):
            page = pdf[number]
            words = page.get_textpage()
            for index in range(words.count_chars()):
                for c in (normalize or _normalize)(chr(pdfium_c.FPDFText_GetUnicode(words, index))):
                    text.append(c)
                    chars.append((number, index))
            words.close()
            page.close()
    return "".join(text), chars


def _find_spans(text: str, excerpt: str) -> list[tuple[int, int]]:
    target = _normalize(excerpt)
    if not target:
        return []
    # 同じ文が複数あると、どれが引用されたかは分からないため、すべてを選ぶ
    if found := [(m.start(), m.end()) for m in re.finditer(re.escape(target), text)]:
        return found
    # 完全に一致しないときは、一部（12 文字）が一致する場所を探し、その前後で一致する部分だけを選ぶ
    for offset in range(0, len(target) - 11, 6):
        start = text.find(target[offset : offset + 12])
        if start >= 0:
            begin = max(0, start - offset - 100)
            around = text[begin : begin + len(target) + 200]
            blocks = SequenceMatcher(None, around, target, autojunk=False).get_matching_blocks()
            return [(begin + b.a, begin + b.a + b.size) for b in blocks if b.size >= 6]
    return []


def _add_markers(data: bytes, marks: dict[int, list[tuple[int, int]]], color: tuple) -> bytes:
    with pdfium.PdfDocument(data) as pdf:
        for number, ranges in marks.items():
            page = pdf[number]
            words = page.get_textpage()
            rects = [words.get_rect(i) for index, count in ranges for i in range(words.count_rects(index, count))]
            note = pdfium_c.FPDFPage_CreateAnnot(page, pdfium_c.FPDF_ANNOT_HIGHLIGHT)
            pdfium_c.FPDFAnnot_SetColor(note, pdfium_c.FPDFANNOT_COLORTYPE_Color, *color)
            lefts, bottoms, rights, tops = zip(*rects)
            pdfium_c.FPDFAnnot_SetRect(note, byref(pdfium_c.FS_RECTF(min(lefts), max(tops), max(rights), min(bottoms))))
            for left, bottom, right, top in _join_lines(rects):
                points = pdfium_c.FS_QUADPOINTSF(left, top, right, top, left, bottom, right, bottom)
                pdfium_c.FPDFAnnot_AppendAttachmentPoints(note, byref(points))
            pdfium_c.FPDFPage_CloseAnnot(note)
            words.close()
            page.close()
        out = io.BytesIO()
        pdf.save(out)
    return out.getvalue()


def _join_lines(rects: list[tuple]) -> list[tuple]:
    """文字ごとに分かれた枠を、同じ行で隣り合うものどうしでつなげる。"""
    lines = []
    for left, bottom, right, top in rects:
        if lines:
            l, b, r, t = lines[-1]
            height = max(t - b, top - bottom)
            if min(t, top) - max(b, bottom) > 0 and 0 <= left - l and left - r < height:
                lines[-1] = (l, min(b, bottom), max(r, right), max(t, top))
                continue
        lines.append((left, bottom, right, top))
    return lines
