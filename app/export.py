"""回答を PowerPoint、Word、Excel のファイルにする。

配置や書式は画面側（static/app.js の「Office 形式で保存」）が読み取って送る。長さの単位は px（96px = 1 インチ）。
"""

import base64
import io
import re
from typing import Annotated, Literal

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.image.exceptions import InvalidImageStreamError, UnexpectedEndOfFileError, UnrecognizedImageError
from docx.oxml import OxmlElement
from docx.oxml.ns import qn as word_name
from docx.shared import Mm, Pt as WordPt, RGBColor as WordColor
from lxml import etree
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Pt
from pydantic import AfterValidator, BaseModel, Field

EMU = 9525  # 1px
MAX_SLIDE_PX = 5000  # PowerPoint の用紙は 56 インチまで
FONT = "Meiryo"  # 画面側も、この書体で配置を測る
WORD_FONT = "Yu Gothic"

# XML に書けない制御文字を除く
Text = Annotated[str, AfterValidator(lambda s: re.sub(r"[^\t\n\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", s))]
Color = Annotated[str, Field(pattern=r"^[0-9a-f]{6}([0-9a-f]{2})?$")]  # RRGGBB と、透け具合の AA
Length = Annotated[float, Field(ge=-50000, le=50000, allow_inf_nan=False)]
Size = Annotated[float, Field(ge=0, le=50000, allow_inf_nan=False)]
Align = Literal["left", "center", "right"]


class Run(BaseModel):
    t: Text
    size: Annotated[float, Field(ge=2, le=1000)] = 16
    color: Color = "000000"
    bold: bool = False
    italic: bool = False
    underline: bool = False


class Line(BaseModel):
    color: Color
    width: Size


class Fill(BaseModel):
    angle: Annotated[float, Field(ge=-3600, le=3600)] = 0  # CSS と同じ向き
    stops: Annotated[list[tuple[Annotated[float, Field(ge=0, le=100)], Color]], Field(min_length=1, max_length=20)]  # 1 つなら単色


class Cell(BaseModel):
    runs: list[Run] = []
    align: Align = "left"
    head: bool = False
    cs: Annotated[int, Field(ge=1, le=100)] = 1
    rs: Annotated[int, Field(ge=1, le=1000)] = 1
    col: Annotated[int, Field(ge=0, le=99)] = 0
    fill: Fill | None = None
    pad: tuple[Size, Size, Size, Size] = (4, 4, 4, 4)  # 上、右、下、左
    lines: dict[Literal["T", "R", "B", "L"], Line] = {}


class Row(BaseModel):
    h: Size = 0
    cells: list[Cell]


class Table(BaseModel):
    cols: Annotated[list[Size], Field(min_length=1, max_length=100)]
    rows: Annotated[list[Row], Field(min_length=1, max_length=1000)]


class Shape(BaseModel):
    x: Length
    y: Length
    w: Size
    h: Size
    fill: Fill | None = None
    line: Line | None = None
    radius: Size = 0
    image: str | None = None  # PNG か JPEG の base64
    alt: Text = ""
    table: Table | None = None
    runs: list[Run] = []
    align: Align = "left"
    wrap: bool = False
    spacing: Size = 0  # 行の間隔。0 なら PowerPoint に任せる
    bullet: Literal["", "char"] | Annotated[int, Field(ge=1, le=32767)] = ""  # 数字なら、その番号
    indent: Size = 0


class Slide(BaseModel):
    shapes: Annotated[list[Shape], Field(max_length=2000)]


class Deck(BaseModel):
    width: Annotated[float, Field(ge=100, le=50000)]
    height: Annotated[float, Field(ge=100, le=50000)]
    slides: Annotated[list[Slide], Field(min_length=1, max_length=200)]


class Block(BaseModel):
    kind: Literal["heading", "text", "list", "quote", "code", "table", "image", "rule"]
    runs: list[Run] = []
    align: Align = "left"
    level: Annotated[int, Field(ge=1, le=9)] = 1
    number: Annotated[int, Field(ge=0, le=32767)] = 0  # 番号付きの箇条書きの番号。0 なら記号
    table: Table | None = None
    image: str | None = None
    w: Size = 0


class Paper(BaseModel):
    blocks: Annotated[list[Block], Field(max_length=20000)]


class Sheet(BaseModel):
    rows: Annotated[list[Annotated[list[Text], Field(max_length=1000)]], Field(max_length=100000)]


class Book(BaseModel):
    sheets: Annotated[list[Sheet], Field(min_length=1, max_length=50)]


def _picture(data: str) -> io.BytesIO:
    raw = base64.b64decode(data, validate=True)
    if not raw.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
        raise ValueError("PNG か JPEG ではない画像です")
    return io.BytesIO(raw)


def _save(file) -> bytes:
    buffer = io.BytesIO()
    file.save(buffer)
    return buffer.getvalue()


# ---------- PowerPoint ----------

def _sub(parent, name: str, **attributes):
    element = etree.SubElement(parent, qn(name))
    for key, value in attributes.items():
        element.set(key, str(value))
    return element


def _color(parent, color: str) -> None:
    element = _sub(parent, "a:srgbClr", val=color[:6].upper())
    if color[6:]:
        _sub(element, "a:alpha", val=round(int(color[6:], 16) / 255 * 100000))


def _fill(parent, fill: Fill | None) -> None:
    if not fill:
        _sub(parent, "a:noFill")
    elif len(fill.stops) == 1:
        _color(_sub(parent, "a:solidFill"), fill.stops[0][1])
    else:
        gradient = _sub(parent, "a:gradFill", rotWithShape=1)
        stops = _sub(gradient, "a:gsLst")
        for at, color in sorted(fill.stops, key=lambda s: s[0]):
            _color(_sub(stops, "a:gs", pos=round(at * 1000)), color)
        _sub(gradient, "a:lin", ang=round((fill.angle - 90) % 360 * 60000) % 21600000, scaled=0)  # CSS は上向きが 0 度


def _line(parent, name: str, line: Line | None, scale: float) -> None:
    element = _sub(parent, name, w=round(line.width * EMU * scale) if line else 0)
    _fill(element, Fill(stops=[(0, line.color)]) if line else None)


def _runs(frame, runs: list[Run], align: str, scale: float, spacing: float = 0):
    paragraph = frame.paragraphs[0]
    paragraph.alignment = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}[align]
    if spacing:
        paragraph.line_spacing = Pt(round(spacing * 0.75 * scale, 1))
    for run in runs:
        for i, text in enumerate(run.t.split("\n")):
            if i:
                paragraph.add_line_break()
            if not text:
                continue
            item = paragraph.add_run()
            item.text = text
            item.font.size = Pt(max(1, round(run.size * 0.75 * scale, 1)))
            item.font.bold, item.font.italic, item.font.underline = run.bold, run.italic, run.underline
            look = item._r.get_or_add_rPr()
            look.set("lang", "ja-JP")  # 行の先頭に「、」などを置かない決まりを効かせる
            _color(_sub(look, "a:solidFill"), run.color)
            for name in ("a:latin", "a:ea"):
                _sub(look, name, typeface=FONT)
    return paragraph


def _add_table(slide, shape: Shape, place: list[int], scale: float) -> None:
    source = shape.table
    table = slide.shapes.add_table(len(source.rows), len(source.cols), *place).table
    look = table._tbl.tblPr
    look.attrib.clear()  # 1 行目や 1 行おきの色を、PowerPoint に付けさせない
    look.find(qn("a:tableStyleId")).text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # スタイルなし、表のグリッド線なし
    for column, width in zip(table.columns, source.cols):
        column.width = round(width * EMU * scale)
    for r, row in enumerate(source.rows):
        table.rows[r].height = round(row.h * EMU * scale)
        for cell in row.cells:
            if cell.col >= len(source.cols):
                continue
            item = table.cell(r, cell.col)
            if item.is_spanned:
                continue
            last = table.cell(min(r + cell.rs, len(source.rows)) - 1, min(cell.col + cell.cs, len(source.cols)) - 1)
            if last is not item and (cell.rs > 1 or cell.cs > 1):
                item.merge(last)
            item.vertical_anchor = MSO_ANCHOR.MIDDLE
            item.margin_top, item.margin_right, item.margin_bottom, item.margin_left = (round(p * EMU * scale) for p in cell.pad)
            _runs(item.text_frame, cell.runs, cell.align, scale)
            for side in "LRTB":
                _line(item._tc.get_or_add_tcPr(), f"a:ln{side}", cell.lines.get(side), scale)
            _fill(item._tc.get_or_add_tcPr(), cell.fill)


def _add_shape(slide, shape: Shape, scale: float) -> None:
    place = [round(v * EMU * scale) for v in (shape.x, shape.y, shape.w, shape.h)]
    if shape.image:
        picture = slide.shapes.add_picture(_picture(shape.image), *place)
        picture._element.nvPicPr.cNvPr.set("descr", shape.alt)
    elif shape.table:
        _add_table(slide, shape, place, scale)
    elif shape.runs:
        frame = slide.shapes.add_textbox(*place).text_frame
        frame.word_wrap = shape.wrap
        frame.vertical_anchor = MSO_ANCHOR.TOP if shape.wrap else MSO_ANCHOR.MIDDLE
        frame.margin_top = frame.margin_right = frame.margin_bottom = frame.margin_left = 0
        look = _runs(frame, shape.runs, shape.align, scale, shape.spacing)._p.get_or_add_pPr()
        if shape.bullet:
            indent = round(shape.indent * EMU * scale)
            look.set("marL", str(indent))
            look.set("indent", str(-indent))
            if shape.bullet == "char":
                _sub(look, "a:buFont", typeface="Arial")
                _sub(look, "a:buChar", char="•")
            else:
                _sub(look, "a:buFont", typeface=FONT)
                _sub(look, "a:buAutoNum", type="arabicPeriod", startAt=shape.bullet)
    else:
        item = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if shape.radius else MSO_SHAPE.RECTANGLE, *place)
        if shape.radius:
            item.adjustments[0] = min(0.5, shape.radius / max(1, min(shape.w, shape.h)))
        item._element.remove(item._element.find(qn("p:style")))  # 影や枠線を、PowerPoint に付けさせない
        _fill(item._element.spPr, shape.fill)
        _line(item._element.spPr, "a:ln", shape.line, scale)


def to_pptx(deck: Deck) -> bytes:
    scale = min(1, MAX_SLIDE_PX / max(deck.width, deck.height))
    file = Presentation()
    file.slide_width, file.slide_height = round(deck.width * EMU * scale), round(deck.height * EMU * scale)
    for source in deck.slides:
        slide = file.slides.add_slide(file.slide_layouts[6])  # 何も置かれていないレイアウト
        for shape in source.shapes:
            _add_shape(slide, shape, scale)
    return _save(file)


# ---------- Word ----------

def _word_font(style, size: float | None = None) -> None:
    style.font.name = WORD_FONT
    fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
    for name in list(fonts.attrib):
        if "Theme" in name:
            del fonts.attrib[name]
    fonts.set(word_name("w:eastAsia"), WORD_FONT)
    if size:
        style.font.size = WordPt(size)


def _word_runs(paragraph, runs: list[Run], bold: bool = False) -> None:
    for run in runs:
        item = paragraph.add_run(run.t)
        item.bold, item.italic, item.underline = run.bold or bold or None, run.italic or None, run.underline or None


def _restart_numbers(document, paragraph, start: int) -> int:
    """番号付きの箇条書きを、前の箇条書きの続きではなく start から始める。"""
    numbering = document.part.numbering_part.element
    used = document.styles["List Number"].element.pPr.numPr.numId.val
    base = next(n for n in numbering.num_lst if n.numId == used).abstractNumId.val
    num = numbering.add_num(base)
    num.add_lvlOverride(ilvl=0).add_startOverride(start)
    return num.numId


def _word_table(document, source: Table, width: int) -> None:
    table = document.add_table(len(source.rows), len(source.cols), style="Table Grid")
    table.autofit = False
    for column, size in zip(table.columns, source.cols):
        column.width = round(width * size / (sum(source.cols) or 1))
        for item in column.cells:
            item.width = column.width
    for r, row in enumerate(source.rows):
        for cell in row.cells:
            if cell.col >= len(source.cols):
                continue
            item = table.cell(r, cell.col)
            if cell.rs > 1 or cell.cs > 1:
                item = item.merge(table.cell(min(r + cell.rs, len(source.rows)) - 1, min(cell.col + cell.cs, len(source.cols)) - 1))
            paragraph = item.paragraphs[0]
            paragraph.paragraph_format.space_after = WordPt(0)
            paragraph.alignment = _WORD_ALIGN[cell.align]
            _word_runs(paragraph, cell.runs, cell.head)
            if cell.head:
                shade = OxmlElement("w:shd")
                for name, value in (("w:val", "clear"), ("w:color", "auto"), ("w:fill", "E8EDF3")):
                    shade.set(word_name(name), value)
                item._tc.get_or_add_tcPr().append(shade)
        if row.cells and all(cell.head for cell in row.cells):
            table.rows[r]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))  # 次のページにも見出しを出す
    document.add_paragraph().paragraph_format.space_after = WordPt(0)


_WORD_ALIGN = {"left": WD_ALIGN_PARAGRAPH.LEFT, "center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT}


def to_docx(paper: Paper) -> bytes:
    document = Document()
    page = document.sections[0]
    page.page_width, page.page_height = Mm(210), Mm(297)
    page.left_margin = page.right_margin = page.top_margin = page.bottom_margin = Mm(25)
    text_width = page.page_width - page.left_margin - page.right_margin
    _word_font(document.styles["Normal"], 10.5)
    for level, size in enumerate((18, 14, 12, 11, 10.5, 10.5), 1):
        style = document.styles[f"Heading {level}"]
        _word_font(style, size)
        style.font.color.rgb = WordColor(0x22, 0x22, 0x22)
    numbers = {}  # 深さ → 使っている番号の種類
    for block in paper.blocks:
        if block.kind != "list":
            numbers.clear()
        if block.kind == "table" and block.table:
            _word_table(document, block.table, text_width)
        elif block.kind == "image" and block.image:
            document.add_picture(_picture(block.image), width=min(text_width, max(1, round(block.w * EMU))))
        elif block.kind == "heading":
            _word_runs(document.add_heading(level=min(block.level, 6)), block.runs)
        elif block.kind == "list":
            level = min(block.level, 3)
            style = ("List Number" if block.number else "List Bullet") + (f" {level}" if level > 1 else "")
            paragraph = document.add_paragraph(style=style)
            for deeper in [n for n in numbers if n > level]:
                del numbers[deeper]
            if block.number:
                if level not in numbers:
                    numbers[level] = _restart_numbers(document, paragraph, block.number)
                look = paragraph._p.get_or_add_pPr().get_or_add_numPr()
                look.get_or_add_ilvl().val, look.get_or_add_numId().val = 0, numbers[level]
                paragraph.paragraph_format.left_indent, paragraph.paragraph_format.first_line_indent = Mm(6.35 * level), Mm(-6.35)
            else:
                numbers.pop(level, None)
            _word_runs(paragraph, block.runs)
        elif block.kind in ("text", "quote", "code"):
            paragraph = document.add_paragraph()
            paragraph.alignment = _WORD_ALIGN[block.align]
            _word_runs(paragraph, block.runs)
            if block.kind == "quote":
                paragraph.paragraph_format.left_indent = Mm(8)
            if block.kind == "code":
                for run in paragraph.runs:
                    run.font.size = WordPt(9)
        elif block.kind == "rule":
            look = document.add_paragraph()._p.get_or_add_pPr()
            border = OxmlElement("w:pBdr")
            bottom = OxmlElement("w:bottom")
            for name, value in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"), ("w:color", "AAAAAA")):
                bottom.set(word_name(name), value)
            border.append(bottom)
            look.append(border)
    return _save(document)


# ---------- Excel ----------

def _value(text: str) -> str | int | float:
    """数だけのセルは、計算に使えるように数にする。「007」のような番号や、桁の多い番号は文字のまま残す。"""
    if len(text) <= 16 and re.fullmatch(r"-?(0|[1-9]\d*|[1-9]\d{0,2}(,\d{3})+)(\.\d+)?", text, re.ASCII):
        number = float(text.replace(",", ""))
        return number if "." in text else int(number)
    return text


def to_xlsx(book: Book) -> bytes:
    file = Workbook()
    file.remove(file.active)
    edge = Side(style="thin", color="BFC7D1")
    for index, source in enumerate(book.sheets, 1):
        sheet = file.create_sheet("表" if len(book.sheets) == 1 else f"表{index}")
        widths = {}
        for r, row in enumerate(source.rows, 1):
            for c, text in enumerate(row, 1):
                value = _value(text)
                cell = sheet.cell(r, c, value)
                if isinstance(value, str):
                    cell.data_type = "s"  # 「=」で始まる文字を、式として動かさない
                elif "," in text:
                    cell.number_format = "#,##0" + ("." + "0" * len(text.split(".")[1]) if "." in text else "")
                cell.alignment = Alignment(vertical="center" if r == 1 else "top", wrap_text=True)
                cell.border = Border(left=edge, right=edge, top=edge, bottom=edge)
                if r == 1:
                    cell.font = Font(bold=True)
                    cell.fill = PatternFill("solid", fgColor="E8EDF3")
                width = max((sum(1 if ord(ch) < 256 else 2 for ch in line) for line in text.split("\n")), default=0)
                widths[c] = min(50, max(widths.get(c, 8), width + 2))
        for c, width in widths.items():
            sheet.column_dimensions[get_column_letter(c)].width = width
        sheet.freeze_panes = "A2"
    return _save(file)


FORMATS = {
    "pptx": (Deck, to_pptx),
    "docx": (Paper, to_docx),
    "xlsx": (Book, to_xlsx),
}


def export(kind: str, body: bytes) -> bytes:
    """画面側が送った内容（JSON）をファイルにする。内容の誤りは ValueError にする。"""
    model, build = FORMATS[kind]
    source = model.model_validate_json(body)
    try:
        return build(source)
    except (OSError, InvalidImageStreamError, UnexpectedEndOfFileError, UnrecognizedImageError) as e:  # 壊れた画像
        raise ValueError("画像を読み込めません") from e
