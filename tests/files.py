"""テスト用の元ファイル。文書名 -> (中身, 引用された箇所)"""

import io
import zipfile

from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.util import Inches


def pdf(pages: list[str]) -> bytes:
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(len(pages)))
    objects = [
        "<</Type/Catalog/Pages 2 0 R>>",
        f"<</Type/Pages/Count {len(pages)}/Kids[{kids}]>>",
        "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    for i, text in enumerate(pages):
        content = f"BT /F1 24 Tf 60 700 Td ({text}) Tj ET"
        objects.append(f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Resources<</Font<</F1 3 0 R>>>>/Contents {5 + i * 2} 0 R>>")
        objects.append(f"<</Length {len(content)}>>stream\n{content}\nendstream")
    out, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj{body}endobj\n"
    table = "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    size = len(objects) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n{table}trailer<</Size {size}/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF"
    return out.encode("ascii")


def docx(paragraphs: list[str]) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    parts = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/document.xml": f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>',
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, text in parts.items():
            archive.writestr(name, text)
    return out.getvalue()


def xlsx() -> bytes:
    book = Workbook()
    book.active.title = "旅費"
    book.active.append(["区分", "上限"])
    book.active.append(["宿泊", 9800])
    book.create_sheet("空欄あり").append([None, "値"])
    book.create_sheet("非表示").sheet_state = "hidden"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def pptx() -> bytes:
    """箇条書き、図形と画像、表のスライドを 1 枚ずつ。"""
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(1280 / 96), Inches(720 / 96)
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "貸出"
    body = slide.placeholders[1].text_frame
    body.text = "期間は7日以内"
    for text, level in (("延長は1回だけできます", 0), ("予約がないとき", 1)):
        paragraph = body.add_paragraph()
        paragraph.text, paragraph.level = text, level
    body.add_paragraph().add_run().text = "返却日を守る"
    body.paragraphs[3].runs[0].font.color.rgb = RGBColor(0xC0, 0x39, 0x2B)

    shapes = deck.slides.add_slide(deck.slide_layouts[6]).shapes
    for i, kind in enumerate((MSO_SHAPE.ROUNDED_RECTANGLE, MSO_SHAPE.RIGHT_ARROW, MSO_SHAPE.OVAL, MSO_SHAPE.DIAMOND)):
        shapes.add_shape(kind, Inches(1 + i * 2), Inches(1), Inches(1), Inches(1))
    shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(1), Inches(3), Inches(3), Inches(3))
    image = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(image, "PNG")
    shapes.add_picture(image, Inches(1), Inches(4))

    table = deck.slides.add_slide(deck.slide_layouts[6]).shapes.add_table(2, 3, Inches(1), Inches(1), Inches(6), Inches(1)).table
    table.cell(1, 0).text = "ノートパソコン"
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


FILES = {
    "規程.pdf": (pdf(["Chapter 1 General", "Chapter 2 Travel expenses", "Chapter 3 Others"]), "Chapter 2\nTravel expenses"),
    "手引.docx": (docx(["旅費の手引", "領収書を添付する。"]), "領収書を添付する。"),
    "旅費.xlsx": (xlsx(), "区分: 宿泊;上限: 9800"),
    "一覧.csv": ("品名,数量\r\n鉛筆,10\r\n".encode("cp932"), "品名: 鉛筆;数量: 10"),
    "説明会.pptx": (pptx(), "延長は1回だけできます"),
    "案内.html": ("<h1>案内</h1><p>受付は9時から</p>".encode(), "受付は9時から"),
    "メモ.txt": ("申請は<b>5日前</b>まで".encode("cp932"), "申請は"),
    "案内.md": ("# 案内\n\n- 受付は**9時**から\n\n<script>window.hacked=1</script>".encode(), "受付は9時から"),
    "古い.doc": (b"\xd0\xcf\x11\xe0old", "古い形式の文書"),
    "壊れた.docx": (b"not a zip", "壊れた文書"),
}
