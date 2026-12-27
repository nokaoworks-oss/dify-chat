"""テスト用の元ファイル。文書名 -> (中身, 引用された箇所)"""

import io
import zipfile
from pathlib import Path

from openpyxl import Workbook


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


# 見た目を確かめるためのダミー（架空の内容）。中身は tests/samples にある
SAMPLES = {
    "ダミー_備品一覧.csv": "管理番号: B-002;品名: ﾌﾟﾛｼﾞｪｸﾀｰ;数量: 3;保管場所: 2階倉庫;備考: ケーブル付き",
    "ダミー_案内ページ.html": "平日の9時から17時まで受け付けます。",
    "ダミー_貸出予定.xlsx": "貸出日: 2026-04-08 00:00:00;品名: プロジェクター;数量: 1;借りる課: 広報課;費用: 0",
    "ダミー_貸出要領.pdf": "貸出の期間は、原則として7日以内とする。",
    "ダミー_説明会.pptx": "延長は1回だけできます",
    "ダミー_利用手引.docx": "備品を壊したときは、すぐに管理担当へ連絡してください。",
}

FILES = {
    **{name: ((Path(__file__).parent / "samples" / name).read_bytes(), excerpt) for name, excerpt in SAMPLES.items()},
    "規程.pdf": (pdf(["Chapter 1 General", "Chapter 2 Travel expenses", "Chapter 3 Others"]), "Chapter 2\nTravel expenses"),
    "手引.docx": (docx(["旅費の手引", "領収書を添付する。"]), "領収書を添付する。"),
    "旅費.xlsx": (xlsx(), "区分: 宿泊;上限: 9800"),
    "一覧.csv": ("品名,数量\r\n鉛筆,10\r\n".encode("cp932"), "品名: 鉛筆;数量: 10"),
    "メモ.txt": ("申請は<b>5日前</b>まで".encode("cp932"), "申請は"),
    "案内.md": ("# 案内\n\n- 受付は**9時**から\n\n<script>window.hacked=1</script>".encode(), "受付は9時から"),
    "古い.doc": (b"\xd0\xcf\x11\xe0old", "古い形式の文書"),
    "壊れた.docx": (b"not a zip", "壊れた文書"),
}
