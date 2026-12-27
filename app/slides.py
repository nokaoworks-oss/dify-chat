"""PowerPoint（pptx）を、右パネルで元の見た目に近いスライドとして描くためのデータにする。

{"width", "height", "images": {名前: data URL}, "slides": [{"n", "background", "shapes": [図形]}], "truncated"}
図形 = {"x", "y", "w", "h"（px）, "rotate", "shape", "fill", "line", "image", "text", "table", "note"} のうち、あるものだけ
"""

import base64
import colorsys
import io
import posixpath
import zipfile
from xml.etree import ElementTree

MAX_SLIDES = 200  # 全体はダウンロードで確認する
PX = 9525  # 1 px あたりの EMU（Office の長さの単位）
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
IMAGES = {"png": "png", "jpg": "jpeg", "jpeg": "jpeg", "gif": "gif", "bmp": "bmp", "webp": "webp", "svg": "svg+xml"}
ALIGNS = {"ctr": "center", "r": "right", "just": "justify", "dist": "justify"}


class _Part:
    """スライド、レイアウト、マスターなど、zip の中の 1 ファイル。"""

    def __init__(self, archive: zipfile.ZipFile, path: str):
        self.path = path
        self.xml = ElementTree.fromstring(archive.read(path))
        folder, name = posixpath.split(path)
        self.links, self.kinds = {}, {}
        rels = f"{folder}/_rels/{name}.rels"
        if rels in archive.namelist():
            for rel in ElementTree.fromstring(archive.read(rels)):
                if rel.get("TargetMode") != "External":
                    target = posixpath.normpath(posixpath.join("/", folder, rel.get("Target"))).lstrip("/")
                    self.links[rel.get("Id")] = target
                    self.kinds.setdefault(rel.get("Type").rsplit("/", 1)[-1], target)


def read_pptx(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return _Deck(archive).read()


class _Deck:
    def __init__(self, archive: zipfile.ZipFile):
        self.archive = archive
        self.parts: dict[str, _Part] = {}
        self.images: dict[str, str] = {}

    def part(self, path: str) -> _Part:
        if path not in self.parts:
            self.parts[path] = _Part(self.archive, path)
        return self.parts[path]

    def read(self) -> dict:
        book = self.part("ppt/presentation.xml")
        size = book.xml.find(P + "sldSz")
        self.defaults = book.xml.find(P + "defaultTextStyle")
        paths = [book.links[s.get(R + "id")] for s in book.xml.iterfind(f"{P}sldIdLst/{P}sldId")]
        slides = []
        for number, path in enumerate(paths[:MAX_SLIDES], start=1):
            slide = self.part(path)
            if slide.xml.get("show") != "0":  # 非表示のスライドは出さない
                slides.append({"n": number, **self.slide(slide)})
        return {
            "width": _px(size.get("cx")), "height": _px(size.get("cy")),
            "images": self.images, "slides": slides, "truncated": len(paths) > MAX_SLIDES,
        }

    def slide(self, slide: _Part) -> dict:
        self.layout = self.part(slide.kinds["slideLayout"])
        self.master = self.part(self.layout.kinds["slideMaster"])
        theme = self.part(self.master.kinds["theme"]).xml
        self.theme = {e.tag.removeprefix(A): e[0].get("lastClr") or e[0].get("val") for e in theme.iterfind(f".//{A}clrScheme/*") if len(e)}
        self.color_map = self.master.xml.find(P + "clrMap").attrib
        background = None
        for part in (slide, self.layout, self.master):
            if (found := part.xml.find(f"{P}cSld/{P}bg")) is not None:
                background = self.background(found, part)
                break
        shapes = []
        parts = [slide]
        if slide.xml.get("showMasterSp") != "0":
            parts.insert(0, self.layout)
            if self.layout.xml.get("showMasterSp") != "0":
                parts.insert(0, self.master)
        for part in parts:
            self.current = part
            shapes += self.shapes(part.xml.find(f"{P}cSld/{P}spTree"), (1, 1, 0, 0), part is slide)
        return {"background": background or {"color": "#ffffff"}, "shapes": shapes}

    def background(self, element, part: _Part) -> dict | None:
        self.current = part
        fill = element.find(P + "bgPr")
        if fill is None:
            return {"color": self.color(element.find(P + "bgRef"))}
        return self.fill(fill)

    # ---------- 図形 ----------

    def shapes(self, tree, scale: tuple, is_slide: bool) -> list[dict]:
        found = []
        for element in tree:
            if element.tag == MC + "AlternateContent":
                fallback = element.find(MC + "Fallback")
                found += self.shapes(fallback if fallback is not None else element[0], scale, is_slide)
                continue
            kind = element.tag.removeprefix(P)
            if kind not in ("sp", "pic", "cxnSp", "graphicFrame", "grpSp"):
                continue
            hidden = element.find(f"./*/{P}cNvPr")
            if hidden is not None and hidden.get("hidden") in ("1", "true"):
                continue
            if kind == "grpSp":
                box = element.find(f"{P}grpSpPr/{A}xfrm")
                inner = scale
                if box is not None and (child := box.find(A + "chExt")) is not None:
                    x, y, w, h = _box(box, scale)
                    start = box.find(A + "chOff")
                    sx = w / max(int(child.get("cx")) / PX, 0.01)
                    sy = h / max(int(child.get("cy")) / PX, 0.01)
                    inner = (sx, sy, x - int(start.get("x")) / PX * sx, y - int(start.get("y")) / PX * sy)
                found += self.shapes(element, inner, is_slide)
                continue
            holder = element.find(f"{P}nvSpPr/{P}nvPr/{P}ph")
            if holder is None:
                holder = element.find(f"{P}nvPicPr/{P}nvPr/{P}ph")
            if holder is not None and not is_slide:
                continue  # レイアウトとマスターの「タイトルを入力」などの枠は、実際のスライドには出ない
            if shape := self.shape(element, kind, holder, scale):
                found.append(shape)
        return found

    def shape(self, element, kind: str, holder, scale: tuple) -> dict | None:
        chain = [element, *self.placeholders(holder)]  # 位置や書式は、レイアウト、マスターの順に引き継ぐ
        frames = [e.find(P + "xfrm" if e is element and kind == "graphicFrame" else f"{P}spPr/{A}xfrm") for e in chain]
        frame = next((f for f in frames if f is not None and f.find(A + "off") is not None), None)
        if frame is None:
            return None
        x, y, w, h = _box(frame, scale)
        shape = {"x": round(x, 1), "y": round(y, 1), "w": round(w, 1), "h": round(h, 1)}
        if frame.get("rot"):
            shape["rotate"] = int(frame.get("rot")) / 60000
        if kind == "graphicFrame":
            table = element.find(f".//{A}tbl")
            if table is None:
                return {**shape, "note": "グラフや図（この画面には表示できません）"}
            return {**shape, "table": self.table(table, scale)}

        look = [e.find(P + "spPr") for e in chain]
        style = element.find(P + "style")
        geometry = next((g for e in look if e is not None and (g := e.find(A + "prstGeom")) is not None), None)
        shape["shape"] = geometry.get("prst") if geometry is not None else "rect"
        if kind == "cxnSp" or shape["shape"] == "line":
            shape["shape"] = "line"
            shape["flip"] = (frame.get("flipH") == "1") != (frame.get("flipV") == "1")
        fill = next((f for e in look if e is not None and (f := self.fill(e)) is not None), None)
        if fill is None and style is not None and style.find(A + "fillRef").get("idx") != "0":
            fill = {"color": self.color(style.find(A + "fillRef"))}
        if fill:
            shape["fill"] = fill
        if line := self.line(next((e for e in look if e is not None and e.find(A + "ln") is not None), None), style):
            shape["line"] = line
        if kind == "pic":
            image = self.image(element.find(P + "blipFill"))
            shape |= {"image": image} if image else {"note": "画像（この画面には表示できない形式）"}
            if image and (crop := element.find(f"{P}blipFill/{A}srcRect")) is not None and crop.attrib:
                shape["crop"] = [int(crop.get(side) or 0) / 1000 for side in "ltrb"]
        body = element.find(P + "txBody")
        if body is not None and "".join(body.itertext()).strip():
            shape["text"] = self.text(body, chain, holder, style)
        return shape if shape.keys() & {"fill", "line", "image", "text", "note"} else None

    def placeholders(self, holder) -> list:
        """スライドの枠に対応する、レイアウトとマスターの枠。"""
        if holder is None:
            return []
        kind, index = holder.get("type", "obj"), holder.get("idx", "0")
        found = []
        layout = {(ph.get("idx", "0"), ph.get("type", "obj")): sp for sp, ph in _holders(self.layout)}
        match = next((sp for (i, k), sp in layout.items() if i == index and (i != "0" or k == kind)), None)
        if match is None:
            match = next((sp for (_, k), sp in layout.items() if k == kind), None)
        if match is not None:
            found.append(match)
            kind = match.find(f".//{P}ph").get("type", "obj")
        base = "title" if kind in ("title", "ctrTitle") else kind if kind in ("dt", "ftr", "sldNum") else "body"
        return found + [sp for sp, ph in _holders(self.master) if ph.get("type") == base][:1]

    def table(self, table, scale: tuple) -> dict:
        rows = []
        for row in table.iterfind(A + "tr"):
            cells = []
            for cell in row.iterfind(A + "tc"):
                if cell.get("hMerge") or cell.get("vMerge"):
                    continue
                look = cell.find(A + "tcPr")
                item = {"rs": int(cell.get("rowSpan", 1)), "cs": int(cell.get("gridSpan", 1)), "text": self.text(cell.find(A + "txBody"), [], None, None)}
                if look is not None:
                    item["text"]["anchor"] = look.get("anchor", "t")
                    margins = (("marT", 45720), ("marR", 91440), ("marB", 45720), ("marL", 91440))
                    item["text"]["inset"] = [round(int(look.get(k, d)) / PX, 1) for k, d in margins]
                    if fill := self.fill(look):
                        item["fill"] = fill
                cells.append(item)
            rows.append({"h": round(int(row.get("h")) / PX * scale[1], 1), "cells": cells})
        look = table.find(A + "tblPr")
        accent = self.scheme("accent1")
        return {
            "cols": [round(int(c.get("w")) / PX * scale[0], 1) for c in table.iterfind(f"{A}tblGrid/{A}gridCol")],
            "rows": rows,
            # 表のスタイルの定義は読まず、標準のスタイルと同じ「見出し行はアクセント 1 の色、以降は 1 行おきに濃淡」にする
            "head": accent if look is not None and look.get("firstRow") == "1" else None,
            "band": accent if look is not None and look.get("bandRow") == "1" else None,
        }

    # ---------- 文字 ----------

    def text(self, body, chain: list, holder, style) -> dict:
        kind = holder.get("type", "obj") if holder is not None else None
        name = "titleStyle" if kind in ("title", "ctrTitle") else "otherStyle" if kind in (None, "dt", "ftr", "sldNum") else "bodyStyle"
        # 書式を探す順。先にあるものを優先する
        lists = [b.find(A + "lstStyle") for b in [body, *(e.find(P + "txBody") for e in chain[1:])] if b is not None]
        lists += [self.master.xml.find(f"{P}txStyles/{P}{name}"), self.defaults]
        frames = [b for b in [body.find(A + "bodyPr"), *(e.find(f"{P}txBody/{A}bodyPr") for e in chain[1:])] if b is not None]

        def frame(key, default):
            return next((f.get(key) for f in frames if f.get(key) is not None), default)

        fit = next((f.find(A + "normAutofit") for f in frames if f.find(A + "normAutofit") is not None), None)
        scale = int(fit.get("fontScale", 100000)) / 100000 if fit is not None else 1
        own = self.color(style.find(A + "fontRef")) if style is not None and style.find(A + "fontRef") is not None else None
        paragraphs, counts = [], {}
        for paragraph in body.iterfind(A + "p"):
            look = paragraph.find(A + "pPr")
            level = int(look.get("lvl", 0)) if look is not None else 0
            levels = [e for s in lists if s is not None and (e := s.find(f"{A}lvl{level + 1}pPr")) is not None]
            looks = ([look] if look is not None else []) + levels
            get = lambda key, default=None: next((e.get(key) for e in looks if e.get(key) is not None), default)
            item = {"runs": []}
            if align := ALIGNS.get(get("algn", "l")):
                item["align"] = align
            if left := int(get("marL", 0)) / PX:
                item["left"] = round(left, 1)
                item["indent"] = round(int(get("indent", 0)) / PX, 1)
            defaults = [e.find(A + "defRPr") for e in levels]
            for run in paragraph:
                if run.tag == A + "br":
                    item["runs"].append({"t": "\n"})
                elif run.tag in (A + "r", A + "fld") and (text := run.findtext(A + "t")):
                    item["runs"].append({"t": text, **self.run([run.find(A + "rPr"), *defaults], scale, own)})
            bullet = next((b for e in looks for b in e if b.tag in (A + "buNone", A + "buChar", A + "buAutoNum")), None)
            if bullet is not None and bullet.tag != A + "buNone" and item["runs"]:
                counts = {k: v for k, v in counts.items() if k <= level}
                counts[level] = counts.get(level, 0) + 1
                item["bullet"] = _bullet(bullet.get("char")) if bullet.tag == A + "buChar" else f"{counts[level]}."
            elif item["runs"]:
                counts = {k: v for k, v in counts.items() if k < level}
            if not item["runs"]:
                item["size"] = self.run([paragraph.find(A + "endParaRPr"), *defaults], scale, None)["size"]
            for key, tag in (("before", "spcBef"), ("after", "spcAft"), ("spacing", "lnSpc")):
                space = next((s for e in looks if (s := e.find(A + tag)) is not None), None)
                if space is not None and len(space):
                    value = int(space[0].get("val"))
                    item[key] = f"{value / 100000 * (1 if key == 'spacing' else 1.2):.2f}{'' if key == 'spacing' else 'em'}" if space[0].tag == A + "spcPct" else f"{value / 75:.1f}px"
            paragraphs.append(item)
        result = {"paragraphs": paragraphs, "anchor": frame("anchor", "t")}
        result["inset"] = [round(int(frame(k, d)) / PX, 1) for k, d in (("tIns", 45720), ("rIns", 91440), ("bIns", 45720), ("lIns", 91440))]
        if frame("vert", "horz") in ("eaVert", "wordArtVertRtl", "vert"):
            result["vertical"] = True
        if frame("wrap", "square") == "none":
            result["nowrap"] = True
        return result

    def run(self, looks: list, scale: float, own: str | None) -> dict:
        looks = [e for e in looks if e is not None]
        get = lambda key: next((e.get(key) for e in looks if e.get(key) is not None), None)
        item = {"size": round(int(get("sz") or 1800) / 75 * scale, 1)}
        if get("b") in ("1", "true"):
            item["bold"] = True
        if get("i") in ("1", "true"):
            item["italic"] = True
        if get("u") not in (None, "none"):
            item["underline"] = True
        direct = looks[0].find(A + "solidFill") if looks else None
        fill = direct if direct is not None else None
        if fill is None and own:
            item["color"] = own
        else:
            fill = next((f for e in looks if (f := e.find(A + "solidFill")) is not None), None)
            if color := self.color(fill) or self.scheme("tx1"):
                item["color"] = color
        return item

    # ---------- 色、画像 ----------

    def fill(self, element) -> dict | None:
        """塗り。指定が無ければ None、「塗りなし」なら空。"""
        for child in element:
            kind = child.tag.removeprefix(A)
            if kind == "noFill":
                return {}
            if kind == "solidFill":
                return {"color": self.color(child)}
            if kind == "gradFill":
                stops = sorted((int(s.get("pos")) / 1000, self.color(s)) for s in child.iterfind(f"{A}gsLst/{A}gs") if self.color(s))
                angle = child.find(A + "lin")
                return {"stops": stops, "angle": int(angle.get("ang", 0)) / 60000 + 90 if angle is not None else 180} if len(stops) > 1 else {}
            if kind == "blipFill":
                image = self.image(child)
                return {"image": image} if image else {}
        return None

    def line(self, look, style) -> dict | None:
        line = look.find(A + "ln") if look is not None else None
        if line is not None and line.find(A + "noFill") is not None:
            return None
        color = self.color(line.find(A + "solidFill")) if line is not None else None
        width = int(line.get("w", 9525)) / PX if line is not None else 1
        if color is None and style is not None and style.find(A + "lnRef").get("idx") != "0":
            color = self.color(style.find(A + "lnRef"))
        if color is None:
            return None
        dash = line.find(A + "prstDash") if line is not None else None
        return {"color": color, "width": round(max(width, 1), 1), "dash": dash is not None and dash.get("val") != "solid"}

    def scheme(self, name: str) -> str | None:
        value = self.theme.get(self.color_map.get(name, name))
        return f"#{value.lower()}" if value and len(value) == 6 and all(c in "0123456789abcdefABCDEF" for c in value) else None

    def color(self, parent) -> str | None:
        """solidFill などの中の色を #rrggbb（半透明なら #rrggbbaa）にする。"""
        if parent is None or not len(parent):
            return None
        element = parent[0]
        kind = element.tag.removeprefix(A)
        if kind == "schemeClr":
            base = self.scheme(element.get("val"))
        elif kind in ("srgbClr", "sysClr"):
            value = element.get("val") if kind == "srgbClr" else element.get("lastClr", "000000")
            base = f"#{int(value, 16):06x}"
        else:
            base = {"white": "#ffffff", "black": "#000000"}.get(element.get("val"))
        if base is None:
            return None
        rgb = [int(base[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        alpha = ""
        for change in element:
            name, value = change.tag.removeprefix(A), int(change.get("val", 0)) / 100000
            if name in ("lumMod", "lumOff"):
                hue, light, saturation = colorsys.rgb_to_hls(*rgb)
                light = light * value if name == "lumMod" else light + value
                rgb = list(colorsys.hls_to_rgb(hue, min(max(light, 0), 1), saturation))
            elif name == "tint":
                rgb = [v * value + 1 - value for v in rgb]
            elif name == "shade":
                rgb = [v * value for v in rgb]
            elif name == "alpha":
                alpha = f"{round(value * 255):02x}"
        return "#" + "".join(f"{round(min(max(v, 0), 1) * 255):02x}" for v in rgb) + alpha

    def image(self, blip_fill) -> str | None:
        blip = blip_fill.find(A + "blip") if blip_fill is not None else None
        path = self.current.links.get(blip.get(R + "embed")) if blip is not None else None
        kind = IMAGES.get(path.rsplit(".", 1)[-1].lower()) if path else None
        if not kind:
            return None
        if path not in self.images:
            self.images[path] = f"data:image/{kind};base64,{base64.b64encode(self.archive.read(path)).decode()}"
        return path


def _px(value: str) -> float:
    return round(int(value) / PX, 1)


def _box(frame, scale: tuple) -> tuple[float, float, float, float]:
    start, size = frame.find(A + "off"), frame.find(A + "ext")
    sx, sy, dx, dy = scale
    return int(start.get("x")) / PX * sx + dx, int(start.get("y")) / PX * sy + dy, int(size.get("cx")) / PX * sx, int(size.get("cy")) / PX * sy


def _holders(part: _Part) -> list[tuple]:
    return [(sp, ph) for sp in part.xml.iter(P + "sp") if (ph := sp.find(f"{P}nvSpPr/{P}nvPr/{P}ph")) is not None]


def _bullet(char: str) -> str:
    # 記号用のフォント（Wingdings など）の文字は、そのままでは別の文字に見える
    return {"§": "■", "Ø": "➢", "ü": "✓", "q": "□", "l": "●", "n": "■", "u": "◆"}.get(char, "•" if "\ue000" <= char <= "\uf8ff" else char)
