"""Excel と CSV を、右パネルで元の見た目に近い表として描くためのデータにする。

1 シート = {"name", "cols": [{"n", "w"}], "rows": [{"n", "h", "marked", "cells"}], "grid", "truncated"}
cells は書くことのあるセルだけの {"c": 列の位置, "v": 表示する文字, "s": 見た目, "rs" / "cs": 結合する行数と列数}
"""

import colorsys
import datetime
import io
import re
import threading
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from xml.etree import ElementTree

from openpyxl import load_workbook
from openpyxl.styles.colors import COLOR_INDEX
from openpyxl.utils import get_column_letter

MAX_ROWS = 1000  # 1 シートに表示する行数、列数、セル数の上限。全体はダウンロードで確認する
MAX_COLS = 100
MAX_CELLS = 50_000
HEADER_ROWS = 10  # Dify が見出しを探す行数
BORDERS = {"hair": "1px dotted", "dotted": "1px dotted", "dashed": "1px dashed", "medium": "2px solid", "thick": "3px solid", "double": "3px double"}
ERAS = [(datetime.date(2019, 5, 1), "令和", "R"), (datetime.date(1989, 1, 8), "平成", "H"), (datetime.date(1926, 12, 25), "昭和", "S")]
_load_lock = threading.Lock()  # 書式ごと読むとメモリを使うため、同時には読まない


def read_csv(rows, excerpt: str) -> list[dict]:
    rows, truncated = _take(rows)
    width = min(max(map(len, rows), default=0), MAX_COLS)
    sheet = {
        "name": "",
        "cols": [{"n": get_column_letter(c + 1), "w": _text_width(row[c] for row in rows[:100] if c < len(row))} for c in range(width)],
        "rows": [{"n": r + 1, "h": None, "cells": [{"c": c, "v": v} for c, v in enumerate(row[:width]) if v]} for r, row in enumerate(rows)],
        "grid": True,
        "truncated": truncated or any(len(row) > width for row in rows),
    }
    _mark([(sheet, rows)], excerpt)
    return [sheet]


def read_xlsx(data: bytes, excerpt: str) -> list[dict]:
    with _load_lock:
        book = load_workbook(io.BytesIO(data), data_only=True)
        theme = _theme_colors(book.loaded_theme)
        pairs = [_read_sheet(s, theme) for s in book.worksheets if s.sheet_state == "visible"]
    _mark(pairs, excerpt)
    for sheet, _ in pairs:
        sheet["rows"] = [row for row in sheet["rows"] if row["marked"] or not row.pop("hidden")]
    return [sheet for sheet, _ in pairs]


# ---------- 引用された行 ----------

def _normalize(value) -> str:
    text = "" if value is None else str(value)
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def _mark(pairs: list[tuple[dict, list]], excerpt: str) -> None:
    """引用された行に印を付ける。

    Dify は表を 1 行ずつ「見出し: 値;見出し: 値」の文にする。見出しは最初の 10 行のうち 2 列以上ある行
    （無ければ最初の空でない行）で、見出しの無い列は含めない。
    """
    lines = [n for line in re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", excerpt).split("\n") if (n := _normalize(line))]
    exact, similar = [], []
    for sheet, values in pairs:
        for row in sheet["rows"]:
            row["marked"] = False
        top = [[_normalize(v) for v in row] for row in values[:HEADER_ROWS]]
        index = next((i for i, row in enumerate(top) if sum(map(bool, row)) > 1), None)
        if index is None:
            index = next((i for i, row in enumerate(top) if any(row)), None)
        if index is None:
            continue
        labels = top[index]
        first = next(filter(None, labels))
        records: list[str] = []  # セルの中の改行で分かれた行は、前の行につなげる
        for line in lines:
            if records and not line.startswith(first):
                records[-1] += line
            else:
                records.append(line)
        for row, cells in zip(sheet["rows"][index + 1 :], values[index + 1 :]):
            pairs_ = [(label, _normalize(v)) for label, v in zip(labels, cells) if label]
            if not any(v for _, v in pairs_):
                continue
            if "".join(label + v for label, v in pairs_) in records:
                exact.append(row)
            elif any(_similar(record, [p for label, v in pairs_ if v for p in (label, v)]) for record in records):
                similar.append(row)
    for row in exact or similar:
        row["marked"] = True


def _similar(record: str, parts: list[str]) -> bool:
    at = 0
    for part in parts:
        found = record.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return len("".join(parts)) >= len(record) * 0.6  # 空欄の見出しなど、多少の余りは認める


# ---------- シートの読み取り ----------

def _take(rows) -> tuple[list, bool]:
    taken = []
    for row in rows:
        if len(taken) == MAX_ROWS:
            return taken, True
        taken.append(list(row))
    return taken, False


def _text_width(texts) -> int:
    longest = max((sum(2 if unicodedata.east_asian_width(c) in "FWA" else 1 for c in line) for t in texts for line in t.split("\n")), default=0)
    return min(max(longest * 8 + 12, 64), 400)


def _read_sheet(sheet, theme: list[str]) -> tuple[dict, list]:
    grid = [list(row) for row in sheet.iter_rows(max_row=min(sheet.max_row, MAX_ROWS), max_col=min(sheet.max_column, MAX_COLS))]
    styles: dict = {}

    def style(cell) -> dict:
        if cell._style not in styles:
            styles[cell._style] = _style(cell, theme)
        return styles[cell._style]

    # 書式だけが付いた空の行と列が延々と続くファイルがあるため、最後に見えるセルまでにする
    used = [(r, c) for r, row in enumerate(grid) for c, cell in enumerate(row) if cell.value is not None or _visible(style(cell))]
    height, width = (max(r for r, _ in used) + 1, max(c for _, c in used) + 1) if used else (0, 0)
    height = min(height, MAX_CELLS // max(width, 1))
    grid = [row[:width] for row in grid[:height]]

    widths = _col_widths(sheet, width)
    shown = [c for c in range(width) if widths[c]]
    position = {c: i for i, c in enumerate(shown)}
    merged = {}  # 左上のセル -> (結合する行数, 結合する列数, 右下のセル)
    covered = set()
    for area in sheet.merged_cells.ranges:
        top, left = area.min_row - 1, area.min_col - 1
        if top >= height or left >= width:
            continue
        bottom, right = min(area.max_row, height), min(area.max_col, width)
        columns = [c for c in range(left, right) if c in position]
        covered.update((r, c) for r in range(top, bottom) for c in range(left, right))
        if columns:
            merged[top, columns[0]] = (bottom - top, len(columns), grid[top][left], grid[bottom - 1][right - 1])

    for r, row in enumerate(grid):  # Excel では #### になる狭い列の数値と日付は、途中で切れて読み違えないように列を広げる
        for c, cell in enumerate(row):
            if widths[c] and cell.value is not None and not isinstance(cell.value, str) and (r, c) not in covered:
                widths[c] = max(widths[c], min(len(display(cell.value, cell.number_format)) * 9 + 10, 400))

    rows = []
    for r, row in enumerate(grid):
        cells = []
        for c in shown:
            if (r, c) in merged:
                rs, cs, cell, last = merged[r, c]
                look = {**style(cell), **{k: v for k, v in style(last).items() if k in ("borderRight", "borderBottom")}}
                cells.append({"c": position[c], "v": display(cell.value, cell.number_format), "s": _aligned(look, cell.value), "rs": rs, "cs": cs})
            elif (r, c) in covered:
                cells.append({"c": position[c], "covered": True})
            elif row[c].value is not None or _visible(style(row[c])):
                cell = row[c]
                cells.append({"c": position[c], "v": display(cell.value, cell.number_format), "s": _aligned(style(cell), cell.value)})
        size = sheet.row_dimensions[r + 1] if r + 1 in sheet.row_dimensions else None
        points = (size and size.height) or sheet.sheet_format.defaultRowHeight or 15
        rows.append({"n": r + 1, "h": round(points * 4 / 3), "hidden": bool(size and size.hidden), "cells": cells})
    return {
        "name": sheet.title,
        "cols": [{"n": get_column_letter(c + 1), "w": widths[c]} for c in shown],
        "rows": rows,
        "grid": sheet.sheet_view.showGridLines is not False,
        "truncated": sheet.max_row > height >= min(MAX_ROWS, MAX_CELLS // max(width, 1)) or sheet.max_column > MAX_COLS,
    }, [[cell.value for cell in row] for row in grid]


def _col_widths(sheet, count: int) -> list[int]:
    """列の幅（ピクセル）。隠した列は 0。"""
    default = sheet.sheet_format.defaultColWidth or (sheet.sheet_format.baseColWidth or 8) + 0.71
    widths = [round(default * 7 + 5)] * count
    for size in sheet.column_dimensions.values():
        if size.min:
            for c in range(size.min - 1, min(size.max, count)):
                widths[c] = 0 if size.hidden else round(size.width * 7 + 5) if size.width else widths[c]
    return widths


# ---------- 見た目 ----------

def _visible(style: dict) -> bool:
    return any(k.startswith(("border", "background")) for k in style)


def _aligned(style: dict, value) -> dict:
    """横の位置の指定が無ければ、Excel と同じく数値と日付は右、真偽値は中央にする。"""
    if "textAlign" in style or value is None or isinstance(value, str):
        return style
    return {**style, "textAlign": "center" if isinstance(value, bool) else "right"}


def _style(cell, theme: list[str]) -> dict:
    font, align, style = cell.font, cell.alignment, {}
    if font.b:
        style["fontWeight"] = "bold"
    if font.i:
        style["fontStyle"] = "italic"
    if lines := " ".join(name for name, on in (("underline", font.u), ("line-through", font.strike)) if on):
        style["textDecoration"] = lines
    if font.sz and font.sz != 11:
        style["fontSize"] = f"{font.sz * 4 / 3:.1f}px"
    if (color := _color(font.color, theme)) and color != "#000000":
        style["color"] = color
    if cell.fill.fill_type == "solid" and (color := _color(cell.fill.fgColor, theme)):
        style["backgroundColor"] = color
    if align.horizontal in ("center", "right", "left", "justify"):
        style["textAlign"] = align.horizontal
    elif align.horizontal in ("centerContinuous", "distributed"):
        style["textAlign"] = "center"
    style["verticalAlign"] = {"top": "top", "center": "middle", "distributed": "middle", "justify": "top"}.get(align.vertical, "bottom")
    if align.wrap_text:
        style["whiteSpace"] = "pre-wrap"
    if align.textRotation == 255:
        style["writingMode"] = "vertical-rl"
    for side in ("Top", "Right", "Bottom", "Left"):
        edge = getattr(cell.border, side.lower())
        if edge and edge.style:
            style[f"border{side}"] = f"{BORDERS.get(edge.style, '1px solid')} {_color(edge.color, theme) or '#000000'}"
    return style


def _theme_colors(xml: bytes | None) -> list[str]:
    names = ["lt1", "dk1", "lt2", "dk2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6", "hlink", "folHlink"]
    scheme = ElementTree.fromstring(xml).find(".//{*}clrScheme") if xml else None
    if scheme is None:
        return []
    found = {e.tag.split("}")[1]: e[0].get("lastClr") or e[0].get("val") for e in scheme if len(e)}
    return [found.get(name) or "000000" for name in names]


def _color(color, theme: list[str]) -> str | None:
    if color is None:
        return None
    if color.type == "rgb":
        rgb = str(color.rgb)[-6:]
    elif color.type == "theme" and color.theme < len(theme):
        rgb = theme[color.theme]
    elif color.type == "indexed" and color.indexed < len(COLOR_INDEX):
        rgb = COLOR_INDEX[color.indexed][-6:]
    else:
        return None
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", rgb):
        return None
    if color.tint:
        hue, light, saturation = colorsys.rgb_to_hls(*(int(rgb[i : i + 2], 16) / 255 for i in (0, 2, 4)))
        light = light * (1 + color.tint) if color.tint < 0 else light * (1 - color.tint) + color.tint
        rgb = "".join(f"{round(min(max(v, 0), 1) * 255):02x}" for v in colorsys.hls_to_rgb(hue, light, saturation))
    return f"#{rgb.lower()}"


# ---------- 表示形式 ----------

def display(value, pattern: str) -> str:
    """セルの値を、表示形式に従った文字にする。対応していない形式は、値をそのまま出す。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).upper()
    if isinstance(value, (datetime.date, datetime.time)):
        return _display_date(value, pattern)
    if isinstance(value, datetime.timedelta):
        minutes, seconds = divmod(round(value.total_seconds()), 60)
        return f"{minutes // 60}:{minutes % 60:02}" + (f":{seconds:02}" if "s" in pattern.lower() else "")
    if isinstance(value, (int, float)):
        return _display_number(value, pattern)
    return str(value)


def _display_date(value, pattern: str) -> str:
    if pattern == "mm-dd-yy":  # 標準の日付。日本語の Excel では年/月/日で出る
        pattern = "yyyy/m/d"
    pattern = re.sub(r"\[[^\]]*\]", "", pattern.split(";")[0])
    tokens = re.findall(r'"[^"]*"|\\.|[Aa][Mm]/[Pp][Mm]|y+|m+|d+|h+|s+|g+|e+|a{3,4}|.', pattern, re.I)
    if not any(t[0].lower() in "ymdhsge" for t in tokens if t[0] not in '"\\'):
        return str(value)
    day = value.date() if isinstance(value, datetime.datetime) else value if isinstance(value, datetime.date) else datetime.date(1900, 1, 1)
    time = value if isinstance(value, (datetime.datetime, datetime.time)) else datetime.time()
    start, era, short = next((e for e in ERAS if day >= e[0]), (None, "", ""))
    half = any(t.lower() == "am/pm" for t in tokens)
    units = [t[0].lower() for t in tokens]
    out = []
    for i, token in enumerate(tokens):
        key, size = token.lower(), len(token)
        if token[0] in '"\\':
            out.append(token.strip('"') if token[0] == '"' else token[1:])
        elif key == "am/pm":
            out.append("AM" if time.hour < 12 else "PM")
        elif key[0] == "y":
            out.append(f"{day.year:04}" if size > 2 else f"{day.year % 100:02}")
        elif key[0] == "g":
            out.append(era if size > 2 else era[:1] if size == 2 else short)
        elif key[0] == "e":
            out.append(f"{day.year - start.year + 1 if start else day.year:0{min(size, 2)}}")
        elif key in ("aaa", "aaaa"):
            out.append("月火水木金土日"[day.weekday()] + ("曜日" if size == 4 else ""))
        elif key[0] == "d":
            out.append(day.strftime("%A" if size > 3 else "%a") if size > 2 else f"{day.day:0{size}}")
        elif key[0] == "h":
            out.append(f"{(time.hour % 12 or 12) if half else time.hour:0{min(size, 2)}}")
        elif key[0] == "s":
            out.append(f"{time.second:0{min(size, 2)}}")
        elif key[0] == "m":
            before = next((u for u in reversed(units[:i]) if u in "ymdhs"), "")
            after = next((u for u in units[i + 1 :] if u in "ymdhs"), "")
            if before == "h" or after == "s":  # 時の後か秒の前は「分」
                out.append(f"{time.minute:0{min(size, 2)}}")
            else:
                out.append(day.strftime("%B" if size > 3 else "%b") if size > 2 else f"{day.month:0{size}}")
        elif token != "@":
            out.append(token)
    return "".join(out)


def _display_number(value: int | float, pattern: str) -> str:
    general = str(int(value)) if value == int(value) and abs(value) < 1e15 else f"{value:.10g}"
    sections = re.split(r';(?=(?:[^"]*"[^"]*")*[^"]*$)', pattern)
    section, negative = sections[0], value < 0
    if negative and len(sections) > 1:
        section, negative = sections[1], False  # 負の数の形式には、記号も書かれている
    elif value == 0 and len(sections) > 2:
        section = sections[2]
    section = re.sub(r"\[\$([^\-\]]*)[^\]]*\]", r'"\1"', section)  # [$¥-411] などの通貨
    section = re.sub(r"\[[^\]]*\]|_.|\*.", "", section)
    literals: list[str] = []

    def keep(match) -> str:
        literals.append(match[1] if match[1] is not None else match[2])
        return f"\0{len(literals) - 1}\0"

    section = re.sub(r'"([^"]*)"|\\(.)', keep, section)
    restore = lambda text: re.sub(r"\0(\d+)\0", lambda m: literals[int(m[1])], text)
    if "general" in section.lower():
        return restore(re.sub("general", general, section, flags=re.I))
    bare = re.sub(r"\0\d+\0", lambda m: "\1" * len(m[0]), section)  # 文字の中の数字を、桁と間違えない
    digits = re.search(r"[#0?][#0?,]*(\.[#0?]*)?", bare)
    if not digits:
        return restore(section) if value == 0 or literals else general
    if re.search(r"[Ee][+-]|/", bare):  # 指数と分数
        return general
    mask = digits[0]
    whole, _, fraction = mask.partition(".")
    number = Decimal(str(abs(value))) * (100 if "%" in bare else 1)
    number /= 1000 ** (len(whole) - len(whole.rstrip(",")))
    number = number.quantize(Decimal(1).scaleb(-len(fraction)), ROUND_HALF_UP)
    text = f"{number:{',' if ',' in whole.rstrip(',') else ''}f}"
    integer, _, decimals = text.partition(".")
    while decimals and len(decimals) > fraction.count("0") and decimals.endswith("0"):
        decimals = decimals[:-1]
    if integer == "0" and "0" not in whole:
        integer = ""
    integer = integer.zfill(whole.count("0")) if "," not in whole else integer
    text = integer + (f".{decimals}" if decimals else "")
    return ("-" if negative and number else "") + restore(section[: digits.start()]) + text + restore(section[digits.end() :])
