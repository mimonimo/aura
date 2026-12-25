"""한글 작업본의 표 서식 — 학교 서식에서 캔 표 모양(머리줄·라벨 칸·선·글자)을 입히고, 담당자 요청대로 고친다.

기준(학교 서식·문서 1,459건의 표 20,441개 채굴, 10-22):
- 머리줄·라벨 칸은 옅은 회색 음영(#E5E5E5 가 가장 흔함)·가운데 정렬, 머리줄 글자는 굵게. 본문 칸은 음영 없음.
- 선은 안쪽 0.12mm·바깥 0.4mm 실선(머리줄 아래 이중선은 고를 수 있음), 글자는 10pt, 칸 여백 510/141.
- 한 칸 상자(【작성방법】·※ 안내)는 0.12mm 점선, 양쪽 정렬.

입히기는 표마다 칸의 쓰임을 보고(머리줄=첫 행이 모두 글이고 아래 행이 있음, 라벨=글 있는 칸 오른쪽이 빈 칸·필드) 정한다.
모양(테두리·글자·문단)은 header.xml 에 새 항목으로 더하고 같은 모양은 다시 쓴다 — 양식에 원래 있던 모양은 건드리지 않는다.
"""
from __future__ import annotations

import contextvars
import io
import re
import zipfile
from copy import copy as _zcopy   # 읽는 zip 의 ZipInfo 를 writestr 에 그대로 주면 위치 값이 새 zip 것으로 바뀌어 읽던 zip 을 다시 못 읽는다(11-27)
from xml.sax.saxutils import escape

from zzaimy.export import house_style as hs
from zzaimy.export.house_style import DIAGRAM_FILLS, HOUSE, diagram_lines  # noqa: F401 — 기준값은 공용 모듈 한 곳(독스와 같이 씀)

BORDER_WIDTHS = ["0.1 mm", "0.12 mm", "0.15 mm", "0.2 mm", "0.25 mm", "0.3 mm", "0.4 mm", "0.5 mm", "0.6 mm", "0.7 mm",
                 "1.0 mm", "1.5 mm", "2.0 mm", "3.0 mm", "4.0 mm", "5.0 mm"]
ALIGNS = {"가운데": "CENTER", "왼쪽": "LEFT", "오른쪽": "RIGHT", "양쪽": "JUSTIFY",
          "CENTER": "CENTER", "LEFT": "LEFT", "RIGHT": "RIGHT", "JUSTIFY": "JUSTIFY"}
_TBL = re.compile(r"<hp:tbl\b(?:(?!<hp:tbl\b).)*?</hp:tbl>", re.S)          # 안쪽(중첩 없는) 표
_TC = re.compile(r"<hp:tc\b.*?</hp:tc>", re.S)
_TR = re.compile(r"<hp:tr\b.*?</hp:tr>", re.S)


def _text(x: str) -> str:
    x = re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", x, flags=re.S)       # 필드 안내 글은 칸 글이 아니다
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", x)).strip()


_short = hs.short_value          # 가운데에 둘 값 — 기호·숫자·금액·날짜, 여섯 글자 이하


def _width(w: str) -> str:
    """'0.4', '0.4mm', 0.4 → 한글이 아는 가장 가까운 굵기('0.4 mm')."""
    try:
        v = float(re.sub(r"[^\d.]", "", str(w)) or 0)
    except ValueError:
        return HOUSE["inner"]
    return min(BORDER_WIDTHS, key=lambda b: abs(float(b.split()[0]) - v))


# 칸 음영 색 이름 — 글이 읽히는 옅은 색만(진한 바탕에 검정 글은 안 읽힌다)
NAMED_FILLS = {"회색": "#E5E5E5", "연회색": "#F2F2F2", "진회색": "#D6D6D6", "파랑": "#E0E5FA", "파란색": "#E0E5FA", "파랑색": "#E0E5FA",
               "연파랑": "#DFEAF5", "하늘색": "#DFEAF5", "노랑": "#FFF2CC", "노란색": "#FFF2CC", "연두": "#E2EFDA", "연두색": "#E2EFDA",
               "초록": "#E2EFDA", "초록색": "#E2EFDA", "녹색": "#E2EFDA", "주황": "#FCE4D6", "주황색": "#FCE4D6", "분홍": "#FBE5EC",
               "분홍색": "#FBE5EC", "보라": "#E8E0F0", "보라색": "#E8E0F0", "없음": "none", "흰색": "none", "투명": "none"}


def color_value(c) -> str | None:
    """색 글 → #RRGGBB·none, 모르는 색이면 None(담당자에게 되묻는다)."""
    c = str(c or "").strip()
    if c in NAMED_FILLS:
        return NAMED_FILLS[c]
    if re.fullmatch(r"#?[0-9A-Fa-f]{6}", c):
        return "#" + c.lstrip("#").upper()
    return "none" if c.lower() in ("none", "") else None


def _color(c: str) -> str:
    v = color_value(c)
    return v if v is not None else HOUSE["head_fill"]


class _Header:
    """header.xml 에 테두리·글자·문단 모양을 더한다. 같은 모양이 이미 있으면(새로 만든 것이든 양식에 원래 있던 것이든) 그 id 를 다시 쓴다 —
    같은 서식을 두 번 입혀도 header 가 늘지 않고 결과가 같다(멱등)."""

    GROUP_ITEM = {"borderFills": "borderFill", "charProperties": "charPr", "paraProperties": "paraPr"}

    def __init__(self, xml: str):
        self.xml = xml
        self.cache: dict[tuple, str] = {}
        self._index: dict[str, dict[str, str]] = {}

    def _next_id(self, tag: str) -> int:
        return max([int(x) for x in re.findall(rf'<hh:{tag}\b[^>]*?\bid="(\d+)"', self.xml)] or [0]) + 1

    @staticmethod
    def _norm(body: str) -> str:
        return re.sub(r'\bid="\d+"', "", body, count=1)

    def _items(self, group: str) -> dict[str, str]:
        """모양 몸통(id 뺀 것) → id. 처음 부를 때 한 번 읽고 더할 때마다 고친다."""
        if group not in self._index:
            item = self.GROUP_ITEM[group]
            blk = re.search(rf"<hh:{group}\b.*?</hh:{group}>", self.xml, re.S)
            idx: dict[str, str] = {}
            for m in re.finditer(rf'<hh:{item}\b[^>]*?\bid="(\d+)"[^>]*>.*?</hh:{item}>', blk.group(0) if blk else "", re.S):
                idx.setdefault(self._norm(m.group(0)), m.group(1))
            self._index[group] = idx
        return self._index[group]

    def char_plain(self, base: str) -> str:
        """글자 모양 base 를 본문 꼴로 — 검정 글씨·기울임 없음. 이미 그렇다면 그대로, 아니면 그 둘만 바꾼 복제(같은 것이 있으면 그 id).
        서식의 견본·작성방법 글(파랑·빨강·기울임) 자리에 쓴 값과 본문이 그 꼴을 물려받아 완성본이 파란 기울임으로 남던 것(11-12 특성화 재현)."""
        key = ("plain", str(base))
        if key in self.cache:
            return self.cache[key]
        m = re.search(rf'<hh:charPr\b[^>]*?\bid="{base}"[^>]*>.*?</hh:charPr>', self.xml, re.S)
        if not m:
            self.cache[key] = str(base)
            return str(base)
        body = m.group(0)
        col = re.search(r'\btextColor="#([0-9A-Fa-f]{6})"', body)
        colored = bool(col and col.group(1).upper() != "000000")
        italic = "<hh:italic" in body
        if not colored and not italic:
            self.cache[key] = str(base)
            return str(base)
        body = re.sub(r'\btextColor="#[0-9A-Fa-f]{6}"', 'textColor="#000000"', body, count=1)
        body = re.sub(r"<hh:italic\b[^>]*/>", "", body)
        body = re.sub(r'\bid="\d+"', f'id="{self._next_id("charPr")}"', body, count=1)
        new_id = self._append("charProperties", body)
        self.cache[key] = new_id
        return new_id

    _LANGS = ("HANGUL", "LATIN", "HANJA", "JAPANESE", "OTHER", "SYMBOL", "USER")

    def font_id(self, face: str, lang: str) -> str:
        """그 언어 글꼴 목록에서 face 의 id — 없으면 목록 끝에 더한다(같은 글꼴은 한 번만)."""
        blk = re.search(rf'<hh:fontface lang="{lang}"[^>]*>.*?</hh:fontface>', self.xml, re.S)
        if not blk:
            return "0"
        hit = re.search(rf'<hh:font id="(\d+)" face="{re.escape(face)}"', blk.group(0))
        if hit:
            return hit.group(1)
        n = len(re.findall(r"<hh:font\b", blk.group(0)))
        font = (f'<hh:font id="{n}" face="{face}" type="TTF" isEmbedded="0"><hh:typeInfo familyType="FCAT_GOTHIC" weight="6" '
                f'proportion="0" contrast="0" strokeVariation="1" armStyle="1" letterform="1" midline="1" xHeight="1"/></hh:font>')
        body = blk.group(0).replace("</hh:fontface>", font + "</hh:fontface>")
        body = re.sub(r'\bfontCnt="\d+"', f'fontCnt="{n + 1}"', body, count=1)
        self.xml = self.xml[:blk.start()] + body + self.xml[blk.end():]
        return str(n)

    def char_like(self, base: str, font: str | None = None, pt: float | None = None, bold: bool | None = None) -> str:
        """글자 모양 base 를 글꼴·크기·굵기만 바꾼 복제 — 기관 서식 프로필(house_profile)을 새 문단·표 칸에 입힐 때.
        색·기울임은 본문 꼴(검정·바로)로. 바꿀 것이 없으면 base 그대로, 같은 몸통이 있으면 그 id."""
        key = ("like", str(base), font, pt, bold)
        if key in self.cache:
            return self.cache[key]
        m = re.search(rf'<hh:charPr\b[^>]*?\bid="{base}"[^>]*>.*?</hh:charPr>', self.xml, re.S)
        if not m:
            self.cache[key] = str(base)
            return str(base)
        body = m.group(0)
        if pt:
            body = re.sub(r'\bheight="\d+"', f'height="{int(round(pt * 100))}"', body, count=1)
        if font:
            ids = {lang: self.font_id(font, lang) for lang in self._LANGS}
            body = re.sub(r"<hh:fontRef\b[^>]*/>", '<hh:fontRef ' + " ".join(f'{k.lower()}="{v}"' for k, v in ids.items()) + "/>", body, count=1)
        if bold is True and "<hh:bold" not in body:
            # 요소 차례(offset·italic 다음, underline 앞)를 지킨다 — 한글은 차례가 틀린 글자 모양을 무시할 수 있다
            body = (re.sub(r"(<hh:underline\b)", r"<hh:bold/>\1", body, count=1) if "<hh:underline" in body
                    else body.replace("</hh:charPr>", "<hh:bold/></hh:charPr>"))
        elif bold is False:
            body = re.sub(r"<hh:bold\b[^>]*/>", "", body)
        body = re.sub(r'\btextColor="#[0-9A-Fa-f]{6}"', 'textColor="#000000"', body, count=1)
        body = re.sub(r"<hh:italic\b[^>]*/>", "", body)
        if body == m.group(0):
            self.cache[key] = str(base)
            return str(base)
        body = re.sub(r'\bid="\d+"', f'id="{self._next_id("charPr")}"', body, count=1)
        new_id = self._append("charProperties", body)
        self.cache[key] = new_id
        return new_id

    def char_black(self, base: str) -> str:
        """글자 모양 base 를 검정 글씨로 — 이미 검정(또는 색 없음)이면 그대로, 아니면 색만 검정인 복제(같은 것이 있으면 그 id).
        서식의 견본 글(파랑·빨강)이 든 칸·필드에 값을 넣으면 그 색을 물려받아 완성본 값이 파랗게 남던 것(11-12 특성화 재현)."""
        key = ("black", str(base))
        if key in self.cache:
            return self.cache[key]
        m = re.search(rf'<hh:charPr\b[^>]*?\bid="{base}"[^>]*>.*?</hh:charPr>', self.xml, re.S)
        col = re.search(r'\btextColor="#([0-9A-Fa-f]{6})"', m.group(0)) if m else None
        if not m or not col or col.group(1) == "000000":
            self.cache[key] = str(base)
            return str(base)
        body = re.sub(r'\btextColor="#[0-9A-Fa-f]{6}"', 'textColor="#000000"', m.group(0), count=1)
        body = re.sub(r'\bid="\d+"', f'id="{self._next_id("charPr")}"', body, count=1)
        new_id = self._append("charProperties", body)
        self.cache[key] = new_id
        return new_id

    def _append(self, group: str, body: str) -> str:
        """모양 하나를 더한다 — 같은 몸통이 있으면 더하지 않고 그 id. 돌려주는 것은 쓸 id."""
        key = self._norm(body)
        have = self._items(group).get(key)
        if have is not None:
            return have
        close = self.xml.find(f"</hh:{group}>")
        if close < 0:
            raise ValueError(f"header 에 {group} 목록이 없다")
        self.xml = self.xml[:close] + body + self.xml[close:]
        item = self.GROUP_ITEM[group]
        blk = re.search(rf"<hh:{group}\b.*?</hh:{group}>", self.xml, re.S)
        n = len(re.findall(rf"<hh:{item}\b", blk.group(0)))            # 실제 항목 수로(앞선 도구가 틀리게 적은 수도 바로잡힘)
        m = re.search(rf'(<hh:{group}\b[^>]*\bitemCnt=")(\d+)(")', self.xml)
        if m:
            self.xml = self.xml[:m.start(2)] + str(n) + self.xml[m.end(2):]
        new_id = re.search(r'\bid="(\d+)"', body).group(1)
        self._items(group)[key] = new_id
        return new_id

    def border(self, left: str, right: str, top: str, bottom: str, fill: str, kind: str = "SOLID",
               bottom_kind: str = "", color: str = "#000000", top_kind: str = "") -> str:
        key = ("bf", left, right, top, bottom, fill, kind, bottom_kind, color, top_kind)
        if key in self.cache:
            return self.cache[key]
        i = str(self._next_id("borderFill"))

        def side(name: str, w: str, k: str) -> str:
            return f'<hh:{name} type="{k if w else "NONE"}" width="{w or "0.1 mm"}" color="{color}"/>'
        brush = (f'<hc:fillBrush><hc:winBrush faceColor="{fill}" hatchColor="#999999" alpha="0"/></hc:fillBrush>'
                 if fill and fill != "none" else "")
        body = (f'<hh:borderFill id="{i}" threeD="0" shadow="0" centerLine="NONE" breakCellSeparateLine="0">'
                '<hh:slash type="NONE" Crooked="0" isCounter="0"/><hh:backSlash type="NONE" Crooked="0" isCounter="0"/>'
                + side("leftBorder", left, kind) + side("rightBorder", right, kind) + side("topBorder", top, top_kind or kind)
                + side("bottomBorder", bottom, bottom_kind or kind)
                + '<hh:diagonal type="SOLID" width="0.1 mm" color="#000000"/>' + brush + "</hh:borderFill>")
        i = self._append("borderFills", body)
        self.cache[key] = i
        return i

    def char(self, base: str, *, bold: bool | None = None, pt: float | None = None, color: str = "",
             spacing: int | None = None) -> str:
        """글자 모양 복제 — 굵게·크기(pt)·색·자간(%)."""
        key = ("cp", base, bold, pt, color, spacing)
        if key in self.cache:
            return self.cache[key]
        m = re.search(rf'<hh:charPr\b[^>]*?\bid="{base}"[^>]*>.*?</hh:charPr>', self.xml, re.S)
        if not m:
            return base
        body = m.group(0)
        i = str(self._next_id("charPr"))
        body = re.sub(r'\bid="\d+"', f'id="{i}"', body, count=1)
        if pt:
            body = re.sub(r'\bheight="\d+"', f'height="{int(round(pt * 100))}"', body, count=1)
        if color:
            body = re.sub(r'\btextColor="[^"]*"', f'textColor="{color}"', body, count=1)
        if spacing is not None:
            body = re.sub(r'(<hh:spacing\b)[^>]*?(/?>)', lambda s_: s_.group(1) + "".join(
                f' {k}="{int(spacing)}"' for k in ("hangul", "latin", "hanja", "japanese", "other", "symbol", "user")) + s_.group(2),
                body, count=1)
        if bold is True and "<hh:bold/>" not in body:
            body = body.replace("<hh:underline", "<hh:bold/><hh:underline", 1) if "<hh:underline" in body \
                else body.replace("</hh:charPr>", "<hh:bold/></hh:charPr>", 1)
        elif bold is False:
            body = body.replace("<hh:bold/>", "")
        i = self._append("charProperties", body)
        self.cache[key] = i
        return i

    def para(self, base: str, align: str) -> str:
        return self.para_style(base, align=align)

    def para_style(self, base: str, *, align: str = "", line: int | None = None, before: float | None = None,
                   after: float | None = None, border: str = "", border_offset: int = 0, keep_next: bool | None = None,
                   indent: float | None = None) -> str:
        """문단 모양 복제 — 정렬, 줄 간격(%), 위·아래 간격(pt), 첫 줄 들여쓰기(indent, pt), 문단 테두리(border = borderFill id, 아래 선 같은 장식), 다음 문단과 함께.
        간격은 한글 규칙대로 기본(default) 판에 HWPUNIT 두 배 값, 글자 단위(case) 판에 그 반을 쓴다(webhwp_write._LevelStyles 와 같다)."""
        key = ("pp", base, align, line, before, after, border, border_offset, keep_next, indent)
        if key in self.cache:
            return self.cache[key]
        m = re.search(rf'<hh:paraPr\b[^>]*?\bid="{base}"[^>]*>.*?</hh:paraPr>', self.xml, re.S)
        if not m:
            return base
        body0 = body = m.group(0)
        if align:
            body = re.sub(r'(<hh:align horizontal=")[A-Z_]+', rf"\g<1>{align}", body, count=1)

        def fix(block: str, div: int) -> str:
            if line is not None:
                block = re.sub(r'(<hh:lineSpacing type=")[A-Z_]+(" value=")-?\d+', rf"\g<1>PERCENT\g<2>{int(line)}", block, count=1)
            if before is not None:
                block = re.sub(r'(<hc:prev value=")-?\d+', rf"\g<1>{int(round(before * 200)) // div}", block, count=1)
            if after is not None:
                block = re.sub(r'(<hc:next value=")-?\d+', rf"\g<1>{int(round(after * 200)) // div}", block, count=1)
            if indent is not None:
                block = re.sub(r'(<hc:intent value=")-?\d+', rf"\g<1>{int(round(indent * 200)) // div}", block, count=1)
            return block
        case = re.search(r"<hp:case\b.*?</hp:case>", body, re.S)
        if case:
            body = body[:case.start()] + fix(case.group(0), 2) + body[case.end():]
        dflt = re.search(r"<hp:default>.*?</hp:default>", body, re.S)
        if dflt:
            body = body[:dflt.start()] + fix(dflt.group(0), 1) + body[dflt.end():]
        if not case and not dflt:
            body = fix(body, 1)
        if border:
            if "<hh:border " in body:
                body = re.sub(r'<hh:border\b[^>]*/>', f'<hh:border borderFillIDRef="{border}" offsetLeft="0" offsetRight="0" '
                              f'offsetTop="{border_offset}" offsetBottom="{border_offset}" connect="0" ignoreMargin="0"/>', body, count=1)
            else:
                body = body.replace("</hh:paraPr>", f'<hh:border borderFillIDRef="{border}" offsetLeft="0" offsetRight="0" '
                                    f'offsetTop="{border_offset}" offsetBottom="{border_offset}" connect="0" ignoreMargin="0"/></hh:paraPr>', 1)
        if keep_next is not None:
            body = re.sub(r'(\bkeepWithNext=")\d', rf"\g<1>{1 if keep_next else 0}", body, count=1)
        if body == body0:
            self.cache[key] = base
            return base
        body = re.sub(r'\bid="\d+"', f'id="{self._next_id("paraPr")}"', body, count=1)
        i = self._append("paraProperties", body)
        self.cache[key] = i
        return i


def _cells(tbl: str) -> list[dict]:
    out = []
    for tc in _TC.finditer(tbl):
        x = tc.group(0)
        a = re.search(r'<hp:cellAddr colAddr="(\d+)" rowAddr="(\d+)"', x)
        sp = re.search(r'<hp:cellSpan colSpan="(\d+)" rowSpan="(\d+)"', x)
        if not a:
            continue
        out.append({"s": tc.start(), "e": tc.end(), "xml": x, "c": int(a.group(1)), "r": int(a.group(2)),
                    "cs": int(sp.group(1)) if sp else 1, "rs": int(sp.group(2)) if sp else 1,
                    "text": _text(x), "field": "fieldBegin" in x})
    return out


def roles(tbl: str) -> dict[tuple[int, int], str]:
    """칸(행, 열) → 'head'·'label'·'body'·'box'. 머리줄=첫 행이 모두 글이고 아래 행이 있을 때, 라벨=글 있는 칸 바로 오른쪽이 빈 칸·필드."""
    return hs.cell_roles(_cells(tbl))


def _head_texts(cells: list[dict], rl: dict) -> dict[int, str]:
    """열 → 그 열을 덮는 머리줄 글(여러 줄이면 이어서) — 값 칸 정렬(금액 칸 오른쪽)의 단서."""
    out: dict[int, str] = {}
    for c in sorted(cells, key=lambda c: (c["r"], c["c"])):
        if rl.get((c["r"], c["c"])) != "head":
            continue
        for j in range(c["c"], c["c"] + c["cs"]):
            out[j] = (out.get(j, "") + " " + c["text"]).strip()
    return out


def kind_opts(cells: list[dict], rl: dict, kind: str = "auto", head_rows: int | None = None, given: dict | None = None) -> tuple[str, dict]:
    """표 갈래(export/table_kinds)를 가려 그 갈래 디자인(app/table_styles — 실문서에서 캔 값 → 갈래 기본값)을 style_table 값으로.
    kind: auto(칸 글로 가림) 또는 갈래 이름. given: 담당자·빌더가 준 값 — 그 키는 갈래 값이 덮지 않는다(쓰는 쪽에서 위에 얹는다)."""
    from zzaimy.app import table_styles as tsty
    from zzaimy.export import table_kinds as tk
    nrows = max(c["r"] + c["rs"] for c in cells)
    ncols = max(c["c"] + c["cs"] for c in cells)
    grid = [[""] * ncols for _ in range(nrows)]
    for c in cells:
        grid[c["r"]][c["c"]] = c["text"]
    hr = head_rows if head_rows is not None else max([c["r"] + c["rs"] for c in cells if rl.get((c["r"], c["c"])) == "head"] or [0])
    if head_rows is None and ncols == 2 and hr and tk.head_rows_of(grid) == 0:
        hr = 0                                            # 2열 「라벨 | 값」 표의 첫 행은 머리줄이 아니다(요약표)
    k, f = tk.classify(grid, hr)
    if kind and kind not in ("auto", "") and kind in tk.KINDS:
        k = kind
    d = tsty.design(k)
    o = {"head_fill": d["head_fill"], "head_bold": d["head_bold"], "head_align": d["head_align"],
         "label_fill": d["label_fill"], "label_align": d["label_align"], "label_bold": d.get("label_bold"),
         "total_fill": d["total_fill"], "total_bold": d["total_bold"], "outer": d["outer"], "inner": d["inner"],
         "head_bottom": d["head_rule"], "min_row_h": d["row_h"], "col_align": d["align"], "labels_only": True, "kind_name": k,
         "head_rows": hr}
    for key in ("outer_tb", "outer_lr"):
        if d.get(key):
            o[key] = d[key]
    if d.get("head_pt"):
        o["head_pt"] = d["head_pt"]
    if d.get("body_pt"):
        o["body_pt"] = d["body_pt"]
    if ncols >= 6 and not any(x in (given or {}) for x in ("font_pt", "body_pt")):
        # 열이 많은 촘촘한 자료 표는 한 단계 작게(열 폭을 잴 때도 9pt — hwpx_fill.DENSE_COLS)
        o["body_pt"] = min(float(o.get("body_pt") or HOUSE["font_pt"]), 9.0)
        o["head_pt"] = min(float(o.get("head_pt") or HOUSE["font_pt"]), 9.0)
    # 라벨 칸 — 요약·비교표처럼 첫 열이 라벨인 갈래(음영이 있을 때), 4열 요약표는 셋째 열도
    labels = []
    if str(d["label_fill"]) != "none" and f["types"] and f["types"][0] in ("label", "text", "empty"):
        lab_cols = [0, 2] if k == "summary" and ncols == 4 else [0]
        totals = set(f["total_rows"])
        labels = [[c["r"], c["c"]] for c in cells if c["c"] in lab_cols and c["r"] >= hr and c["r"] not in totals and c["text"]]
    o["labels"] = labels
    return k, o


def style_table(tbl: str, hdr: _Header, opts: dict | None = None) -> str:
    """표 하나에 서식을 입힌다 — opts 는 HOUSE·TABLE 을 덮는 값.
    HOUSE: head_fill·label_fill·outer·inner·head_bottom(SOLID 굵게|DOUBLE 이중선|THIN 안쪽 선과 같게)·font_pt·head_bold·head_align·body_align.
    TABLE: total_fill·zebra·num_align. 그 밖: keep_borders(양식 선·음영은 두고 글·정렬·여백만), row_height(행 높이를 이 값으로 — 새로 만든 표),
    marks([[행, 열]…] 0부터 — 일정표의 추진 기간 칸 음영), line(칸 글 줄 간격 %), plain(선·음영 없는 줄 표 — 공문 두문·결문).
    칸 쓰임: 머리줄·라벨(house_style.cell_roles), 합계 줄(첫 칸이 합계·계·소계), 금액 칸(머리가 금액·원 단위이거나 큰 수).
    kind(auto·갈래 이름·none): 표 갈래 디자인(kind_opts)을 깔고 준 값을 그 위에 — 이때 head_pt·body_pt(역할별 글자 크기),
    label_align·label_bold, total_bold, min_row_h(행 최소 높이), col_align(칸 값 꼴 → 정렬)도 읽는다. num_align 을 주면 수·금액·비율 칸에 앞선다.
    table_align(LEFT·CENTER·RIGHT): 표의 가로 자리."""
    o = {**HOUSE, **{k: hs.TABLE[k] for k in ("total_fill", "zebra", "zebra_fill", "num_align", "total_bold")}, **(opts or {})}
    cells = _cells(tbl)
    if not cells:
        return tbl
    nrows = max(c["r"] + c["rs"] for c in cells)
    ncols = max(c["c"] + c["cs"] for c in cells)
    rl = roles(tbl)
    kind = str((opts or {}).get("kind") or "")
    if kind and kind != "none" and ncols >= 2:
        # 표 갈래 디자인 — 학교 공통 모양 위에 갈래 값, 그 위에 준 값(담당자 지정·빌더가 아는 값)
        given = {k: v for k, v in (opts or {}).items() if v is not None}
        _k, ko = kind_opts(cells, rl, kind, given.get("head_rows"), given)
        if "labels" in given:
            ko.pop("labels", None)
        o = {**HOUSE, **{k: hs.TABLE[k] for k in ("total_fill", "zebra", "zebra_fill", "num_align", "total_bold")}, **ko, **given}
    o["outer"], o["inner"] = _width(o["outer"]), _width(o["inner"])
    # 바깥 선을 위아래·좌우로 따로 — 학교 표에 흔한 「좌우 열린 표」(위아래 선만). none 은 선 없음. 담당자가 outer 를 주면 네 변 모두 그 값
    edge_tb = edge_lr = o["outer"]
    if not (opts or {}).get("outer"):
        for key in ("outer_tb", "outer_lr"):
            v = o.get(key)
            if v:
                v = "" if str(v) == "none" else _width(v)
                edge_tb, edge_lr = (v, edge_lr) if key == "outer_tb" else (edge_tb, v)
    if o.get("head_rows") is not None:                  # 빌더가 아는 머리줄 수 — 짐작(첫 행이 모두 글)보다 앞선다
        hr = int(o["head_rows"])
        rl = {k: ("head" if k[0] < hr else ("body" if v == "head" else v)) for k, v in rl.items()}
    if o.get("labels_only"):                            # 빌더 표 — 라벨은 준 칸만(빈 값 칸 옆 글을 라벨로 짐작하지 않는다)
        rl = {k: ("body" if v == "label" else v) for k, v in rl.items()}
    for r, c in o.get("labels") or []:                  # 빌더가 아는 라벨 칸(요약 표의 라벨 열) — 값이 차 있어도 라벨
        if (int(r), int(c)) in rl and rl[(int(r), int(c))] != "head":
            rl[(int(r), int(c))] = "label"
    head_last = max([c["r"] + c["rs"] for c in cells if rl.get((c["r"], c["c"])) == "head"] or [0])
    heads = _head_texts(cells, rl)
    first_text = {c["r"]: c["text"] for c in cells if c["c"] == 0}
    totals = {r for r, t in first_text.items() if r >= head_last and hs.is_total(t)} if ncols > 1 else set()
    marks = {(int(r), int(c)) for r, c in (o.get("marks") or [])}
    rule = str(o.get("head_bottom") or "SOLID").upper()
    # 열마다 정렬 하나 — 칸마다 값 길이로 가르니 같은 열에서 「Qwen3.8-27B」 는 왼쪽, 「QLoRA」·「HNSW」 는 가운데로 갈렸다(12-07 캡스톤 표5).
    # 열에 긴 글 칸(가운데·오른쪽 갈래가 아닌 값)이 하나라도 있으면 그 열 값 칸은 모두 왼쪽
    left_cols: set[int] = set()
    for c_ in cells:
        if rl.get((c_["r"], c_["c"]), "body") == "body" and c_["cs"] == 1 and str(c_["text"] or "").strip() \
                and not hs.value_align(c_["text"], heads.get(c_["c"], "")) and (c_["r"], c_["c"]) not in marks:
            left_cols.add(c_["c"])
    out, pos = [], 0
    for c in cells:
        role = rl.get((c["r"], c["c"]), "body")
        x = c["xml"]
        total = c["r"] in totals
        if role == "box":                                   # 작성 안내 상자 — 점선, 작은 회색 글, 왼쪽 정렬(본문과 구별)
            bf = hdr.border(o["inner"], o["inner"], o["inner"], o["inner"], "none", hs.BOX["dash"])
            align = hs.BOX["align"]
            if o.get("row_height"):
                x = re.sub(r'(<hp:cellSz width="\d+" height=")(\d+)"', lambda m: f'{m.group(1)}{int(o["row_height"])}"', x, count=1)
        else:
            left = edge_lr if c["c"] == 0 else o["inner"]
            right = edge_lr if c["c"] + c["cs"] >= ncols else o["inner"]
            top = edge_tb if c["r"] == 0 else o["inner"]
            bottom = edge_tb if c["r"] + c["rs"] >= nrows else o["inner"]
            fill = o["head_fill"] if role == "head" else o["label_fill"] if role == "label" else "none"
            if total and role != "head":
                fill = o["total_fill"]
            elif (c["r"], c["c"]) in marks:
                fill = hs.TABLE["month_fill"]
            elif o.get("zebra") and role == "body" and (c["r"] - head_last) % 2 == 1:
                fill = o["zebra_fill"]
            bk = ""
            # 머리줄 아래 선 — 선 굵기 위계(바깥 > 머리줄 아래 > 안쪽). 바로 아래 행의 위 선도 같게(두 칸 선이 겹쳐 그려진다)
            if head_last and c["r"] + c["rs"] == head_last and role == "head" and c["r"] + c["rs"] < nrows:
                if rule == "DOUBLE":
                    bottom, bk = "0.5 mm", "DOUBLE_SLIM"
                elif rule != "THIN":
                    bottom = _width(hs.TABLE["head_rule_width"])
            tk = ""
            if head_last and c["r"] == head_last and role != "head":
                if rule == "DOUBLE":
                    top, tk = "0.5 mm", "DOUBLE_SLIM"
                elif rule != "THIN":
                    top = _width(hs.TABLE["head_rule_width"])
            if total and c["r"] > 0:                          # 합계 줄 위 선도 머리줄 아래 선 굵기
                top = _width(hs.TABLE["total_rule_width"])
            bf = hdr.border(left, right, top, bottom, _color(fill), "SOLID", bk, top_kind=tk)
            if o.get("plain"):                                # 선 없는 줄 표 — 공문 두문·결문(수신·제목·결재·시행 줄)은 표가 아니라 줄로 보인다
                bf = hdr.border("", "", "", "", "none")
            align = (o["head_align"] if role == "head" else (o.get("label_align") or o["head_align"]) if role == "label"
                     else o.get("body_align") or "")
            if o.get("plain") and role == "label":
                align = "LEFT"
            if total and role != "head" and c["c"] == 0:
                align = "CENTER"
            if role == "body" and not align and o.get("col_align") and c["text"]:
                # 갈래 디자인 — 칸 값 꼴(수·금액·비율·날짜·기호·라벨·글)마다 정렬. 담당자가 준 num_align 은 수 갈래 셋에 앞선다
                from zzaimy.export import table_kinds as tk
                vt = tk.value_type(c["text"], heads.get(c["c"], ""))
                if vt == "code":
                    align = "LEFT"                                 # 코드 칸은 왼쪽 — 가운데면 들여쓰기가 안 보이고 줄이 흩어진다(11-28 구구단 표)
                elif (opts or {}).get("num_align") and vt in ("money", "number", "percent"):
                    align = str(o["num_align"])
                else:
                    align = (o["col_align"] or {}).get(vt) or ""
            if role == "body" and not align and c["text"]:
                from zzaimy.export import table_kinds as tk_
                if tk_.is_code(c["text"]):
                    align = "LEFT"
            if role == "body" and not align:
                # 금액·큰 수는 오른쪽, 기호·짧은 값은 가운데(학교 표의 거의 모든 값 칸), 긴 글은 문단 기본
                align = hs.value_align(c["text"], heads.get(c["c"], "")) or ("CENTER" if (c["r"], c["c"]) in marks else "")
                if not align:
                    # 긴 글 칸도 왼쪽 — 문단 기본(양쪽·배분)을 두면 좁은 칸에서 줄이 꺾일 때 글자 사이가 벌어진다
                    # (「N C S 기 반」「[ 확 인 필요]」, 11-09 결과보고서). 쓸 자리(누름틀) 칸의 안내 글도 같은 까닭
                    align = "LEFT"
            if role == "body" and c["c"] in left_cols and align in ("CENTER", "") and not (total and c["c"] == 0):
                align = "LEFT"
            # 칸 여백 — 학교 표의 절반이 510/510/141/141(좌우 1.8mm). 좁으면 글이 선에 붙는다
            x = re.sub(r'(<hp:tc\b[^>]*\bhasMargin=")0', r"\g<1>1", x, count=1)
            m_ = hs.CELL_MARGIN
            x = re.sub(r'<hp:cellMargin [^>]*/>', f'<hp:cellMargin left="{m_["left"]}" right="{m_["right"]}" top="{m_["top"]}" bottom="{m_["bottom"]}"/>', x, count=1)
            # 줄 높이 — 10pt 한 줄 + 여백이 들어가게 최소 1,900(약 6.7mm). 1,200 이면 글이 위아래 선에 닿는다. row_height 를 주면 그 값(새 표)
            if o.get("row_height"):
                tall = {int(k): int(v) for k, v in (o.get("tall") or {}).items()}
                h_ = sum(tall.get(r, int(o["row_height"])) for r in range(c["r"], c["r"] + c["rs"]))
                x = re.sub(r'(<hp:cellSz width="\d+" height=")(\d+)"', lambda m: f'{m.group(1)}{h_}"', x, count=1)
            else:
                min_h = int(o.get("min_row_h") or hs.MIN_ROW_HEIGHT)
                x = re.sub(r'(<hp:cellSz width="\d+" height=")(\d+)"', lambda m: f'{m.group(1)}{max(int(m.group(2)), min_h)}"', x, count=1)
            # 기안기는 「제목 칸」(header="1")의 글자 굵기를 무시한다 — 머리줄 굵게가 보이도록 끈다
            x = re.sub(r'(<hp:tc\b[^>]*\bheader=")1', r"\g<1>0", x, count=1)
            from zzaimy.app import webhwp_flow as _fl
            if not _fl.long_cell(x):                        # 긴 글 칸(여러 문단·표)은 세로 맞춤을 두고(위 맞춤) — 가운데로 몰려 칸 위가 비었다(12-06 G)
                x = re.sub(r'(<hp:subList\b[^>]*\bvertAlign=")\w+', r"\g<1>CENTER", x, count=1)
        if not o.get("keep_borders"):                        # 양식 표 모양을 따른 표는 선·음영을 그대로 두고 글·정렬·여백만
            x = re.sub(r'(<hp:tc\b[^>]*\bborderFillIDRef=")\d+', rf"\g<1>{bf}", x, count=1)
        bold = bool(o["head_bold"]) if role == "head" else (True if total and o.get("total_bold") else
                                                            (bool(o["label_bold"]) if role == "label" and o.get("label_bold") is not None else None))
        pt = float(o["font_pt"]) if o.get("font_pt") else None
        if role == "head" and o.get("head_pt") and not (opts or {}).get("font_pt"):
            pt = float(o["head_pt"])
        elif role in ("body", "label") and o.get("body_pt") and not (opts or {}).get("font_pt"):
            pt = float(o["body_pt"])
        color = ""
        if role == "box":
            pt, color = (pt or HOUSE["font_pt"]) + hs.BOX["font_delta"], hs.BOX["color"]

        def run(m: re.Match) -> str:
            return f'{m.group(1)}{hdr.char(m.group(2), bold=bold, pt=pt, color=color)}{m.group(3)}'
        x = re.sub(r'(<hp:run\b[^>]*\bcharPrIDRef=")(\d+)(")', run, x)
        line = o.get("line")
        if align or line:
            x = re.sub(r'(<hp:p\b[^>]*\bparaPrIDRef=")(\d+)(")',
                       lambda m: f"{m.group(1)}{hdr.para_style(m.group(2), align=align, line=line)}{m.group(3)}", x)
        out.append(tbl[pos:c["s"]] + x)
        pos = c["e"]
    out.append(tbl[pos:])
    t = "".join(out)
    if head_last and not o.get("keep_borders"):           # 머리줄 있는 표는 「제목 줄 반복」을 켠다(학교 실물 표 거의 모두 켜 있음, 한글 기본값)
        t = re.sub(r'(<hp:tbl\b[^>]*\brepeatHeader=")0"', r'\g<1>1"', t, count=1)
    if o.get("row_height"):                                   # 표 높이 = 행 높이 합
        tall = {int(k): int(v) for k, v in (o.get("tall") or {}).items()}
        rows_h = sum(tall.get(r, int(o["row_height"])) for r in range(nrows))
        t = re.sub(r'(<hp:sz width="\d+" widthRelTo="\w+" height=")\d+', rf"\g<1>{rows_h}", t, count=1)
    if o.get("table_align") in ("LEFT", "CENTER", "RIGHT"):     # 표 자리(본문 폭 안 가로 위치) — 글자처럼 취급하지 않는 표만 듣는다
        t = re.sub(r'(<hp:pos\b[^>]*\bhorzAlign=")\w+', rf'\g<1>{o["table_align"]}', t, count=1)
    if o.get("keep_borders"):
        return t
    outer_bf = hdr.border(edge_lr, edge_lr, edge_tb, edge_tb, "none")
    return re.sub(r'(<hp:tbl\b[^>]*\bborderFillIDRef=")\d+', rf"\g<1>{outer_bf}", t, count=1)


def _rewrite(data: bytes, fn) -> bytes:
    zin = zipfile.ZipFile(io.BytesIO(data))
    h0 = zin.read("Contents/header.xml").decode("utf-8")
    hdr = _Header(h0)
    new = {}
    for n in zin.namelist():
        if re.match(r"Contents/section\d+\.xml$", n):
            x = zin.read(n).decode("utf-8")
            y = fn(x, hdr, n)
            if y != x:
                new[n] = y
    if not new and hdr.xml == h0:
        return data
    new["Contents/header.xml"] = hdr.xml
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for info in zin.infolist():
            body = new[info.filename].encode("utf-8") if info.filename in new else zin.read(info.filename)
            z.writestr(_zcopy(info), body, compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def tables(data: bytes) -> list[dict]:
    """작업본의 표 목록 — 번호(1부터, 문서 차례)·크기·머리줄 글. 에이전트가 고칠 표를 짚는 데 쓴다."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    out = []
    for n in sorted(x for x in zin.namelist() if re.match(r"Contents/section\d+\.xml$", x)):
        for m in _TBL.finditer(zin.read(n).decode("utf-8")):
            cells = _cells(m.group(0))
            if not cells:
                continue
            first = [c["text"] for c in sorted(cells, key=lambda c: (c["r"], c["c"])) if c["r"] == 0]
            out.append({"no": len(out) + 1, "rows": max(c["r"] + c["rs"] for c in cells),
                        "cols": max(c["c"] + c["cs"] for c in cells), "head": " | ".join(first)[:80]})
    return out


def apply(data: bytes, which: list[int] | None = None, opts: dict | None = None, only_paras: set[str] | None = None,
          per_table: dict[int, dict] | None = None) -> bytes:
    """표에 서식 입히기 — which=표 번호(tables 의 no, 없으면 전부), only_paras=이 문단 id 들 안의 표만(AURA 가 방금 넣은 표),
    per_table={표 번호: 그 표만 덮을 값}(양식 빌더가 표 갈래마다 아는 것 — 일정표 음영 칸, 라벨 칸, 행 높이)."""
    count = [0]

    def fn(xml: str, hdr: _Header, _n: str) -> str:
        spans = []
        if only_paras:
            for pid in only_paras:
                m = re.search(rf'<hp:p id="{pid}"[^>]*>', xml)
                if m:
                    spans.append(m.start())

        def sub(m: re.Match) -> str:
            if not _cells(m.group(0)):
                return m.group(0)
            count[0] += 1
            if which and count[0] not in which:
                return m.group(0)
            if only_paras and not any(s <= m.start() and m.start() - s < 400 for s in spans):
                return m.group(0)
            return style_table(m.group(0), hdr, {**(opts or {}), **((per_table or {}).get(count[0]) or {})})
        return _TBL.sub(sub, xml)
    return _rewrite(data, fn)


# 글 갈래별 모양은 house_style.TYPE 한 곳 — 옛 이름(cover)은 표지 제목
DRESS = {"cover": "cover_title"}


def type_ids(hdr: _Header, kind: str, cp: str, pp: str) -> tuple[str, str]:
    """TYPE 갈래 하나 → (글자 모양 id, 문단 모양 id). 아래 선(rule)·위 선(rule_top)은 남색 문단 테두리로, 제목은 다음 문단과 같은 쪽에."""
    st = hs.TYPE[DRESS.get(kind, kind)]
    c = hdr.char(cp, bold=st.get("bold"), pt=st.get("pt"), color=st.get("color", ""), spacing=st.get("spacing"))
    border = ""
    if st.get("rule") or st.get("rule_top"):
        border = hdr.border("", "", _width(st["rule_top"]) if st.get("rule_top") else "", _width(st["rule"]) if st.get("rule") else "",
                            "none", color=hs.PALETTE["accent"])
    heading = kind in ("chapter", "h1", "h2", "h3", "toc_title")
    p = hdr.para_style(pp, align=st.get("align", ""), line=st.get("line"), before=st.get("before"), after=st.get("after"),
                       border=border, border_offset=0, keep_next=True if heading else None)
    return c, p


def dress(data: bytes, plan: list[tuple[str, str]]) -> bytes:
    """표 밖 문단에 글 갈래별 모양(house_style.TYPE — 표지 제목·부제·날짜·기관, 목차, 장·1·2·3단계 제목) — plan 은 문서 차례의 (글, 갈래).
    글이 같은 문단을 차례로 짚는다. 갈래 「body」 는 쓸 자리 문단이 아니라 바탕글 글자 모양 자체를 바꾼다(body_base)."""
    want = [(re.sub(r"\s+", " ", t).strip(), DRESS.get(k, k)) for t, k in plan if t.strip() and DRESS.get(k, k) in hs.TYPE]

    def fn(xml: str, hdr: _Header, _n: str) -> str:
        spans = [(m.start(), m.end()) for m in re.finditer(r"<hp:tbl\b.*?</hp:tbl>", xml, re.S)]
        out, pos, i = [], 0, 0
        for m in re.finditer(r"<hp:p\b[^>]*>(?:(?!<hp:p\b).)*?</hp:p>", xml, re.S):
            if i >= len(want):
                break
            if any(a <= m.start() < b for a, b in spans):
                continue
            if _text(m.group(0)) != want[i][0]:
                continue
            kind = want[i][1]
            i += 1
            p0 = m.group(0)
            cp = re.search(r'charPrIDRef="(\d+)"', p0)
            pp = re.search(r'paraPrIDRef="(\d+)"', p0)
            if not cp or not pp:
                continue
            c_id, p_id = type_ids(hdr, kind, cp.group(1), pp.group(1))
            x = re.sub(r'(<hp:run\b[^>]*\bcharPrIDRef=")(\d+)(")', rf"\g<1>{c_id}\3", p0)
            x = re.sub(r'(<hp:p\b[^>]*\bparaPrIDRef=")(\d+)(")', rf"\g<1>{p_id}\3", x, count=1)
            x = re.sub(r"<hp:linesegarray>.*?</hp:linesegarray>", "", x, flags=re.S)   # 모양을 바꾼 문단만 줄 배치를 다시
            out.append(xml[pos:m.start()] + x)
            pos = m.end()
        out.append(xml[pos:])
        return "".join(out)
    return _rewrite(data, fn)


def body_base(data: bytes) -> bytes:
    """바탕글(스타일 0)의 글자 크기·문단 줄 간격을 TYPE body 로 — 새로 만드는 양식에만 쓴다(본문·쓸 자리 문단이 모두 이 모양을 잇는다)."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    h = zin.read("Contents/header.xml").decode("utf-8")
    st = re.search(r'<hh:style\b[^>]*\bid="0"[^>]*>', h)
    if not st:
        return data
    cp = re.search(r'charPrIDRef="(\d+)"', st.group(0)).group(1)
    b = hs.TYPE["body"]
    h2 = re.sub(rf'(<hh:charPr\b[^>]*?\bid="{cp}"[^>]*?\bheight=")\d+', rf"\g<1>{int(b['pt'] * 100)}", h, count=1)
    if h2 == h:
        return data
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for info in zin.infolist():
            body = h2.encode("utf-8") if info.filename == "Contents/header.xml" else zin.read(info.filename)
            z.writestr(_zcopy(info), body, compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
    return buf.getvalue()


# ── 도식 ── 학교 문서의 추진체계도·흐름도는 대부분 표 칸 상자 + 화살표로 그린다(그리기 개체보다 편집·이동이 쉽고 기안기에서 그대로 고친다).
# 에이전트는 본문에 「```도식」 블록으로 줄마다 「상자 → 상자 → 상자」 를 쓰고, 줄 사이는 아래 화살표(↓)로 잇는다. 상자 하나뿐인 줄은 가로로 꽉.
# 상자 색·선·높이·여백·줄 나누기(diagram_lines)는 house_style 의 값 — 독스 도식과 같은 꼴


def diagram_table(lines: list[list[str]], hdr: _Header, pp: str, cp: str, width: int, table_id: int) -> str:
    """상자 줄 목록 → 표 XML(병합 칸·화살표 칸 테두리 없음). 열 = 상자 칸·화살표 칸 번갈아(2n-1)."""
    n = max(len(b) for b in lines)
    cols = max(2 * n - 1, 1)
    weights = [hs.DIAGRAM_WEIGHTS[0] if c % 2 == 0 else hs.DIAGRAM_WEIGHTS[1] for c in range(cols)]
    col_w = [max(int(width * w / sum(weights)), 600) for w in weights]
    none_bf = hdr.border("", "", "", "", "none")
    pc = hdr.para(pp, "CENTER")
    bold = hdr.char(cp, bold=True)
    rows, r = [], 0

    def cell(text, c, r, span, bf, char, h=hs.DIAGRAM_BOX_HEIGHT):
        w = sum(col_w[c:c + span])
        body = f'<hp:p id="0" paraPrIDRef="{pc}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="{char}"><hp:t>{escape(text)}</hp:t></hp:run></hp:p>'
        return (f'<hp:tc name="" header="0" hasMargin="0" protect="0" editable="0" dirty="0" borderFillIDRef="{bf}">'
                f'<hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" vertAlign="CENTER" linkListIDRef="0" linkListNextIDRef="0" '
                f'textWidth="0" textHeight="0" hasTextRef="0" hasNumRef="0">{body}</hp:subList>'
                f'<hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="{span}" rowSpan="1"/>'
                f'<hp:cellSz width="{w}" height="{h}"/><hp:cellMargin left="{dm}" right="{dm}" top="{dm}" bottom="{dm}"/></hp:tc>')
    dm = hs.DIAGRAM_MARGIN
    heights = 0
    for i, boxes in enumerate(lines):
        if hs._arrow_above(boxes, i):                        # 줄 사이 아래 화살표(접은 나란한 항목 줄 사이에는 없음)
            rows.append("<hp:tr>" + cell("↓", 0, r, cols, none_bf, cp, hs.DIAGRAM_ARROW_HEIGHT) + "</hp:tr>")
            r += 1
            heights += hs.DIAGRAM_ARROW_HEIGHT
        fill = DIAGRAM_FILLS[0] if i == 0 else DIAGRAM_FILLS[1]
        box_bf = hdr.border(*[hs.DIAGRAM_BORDER] * 4, fill)
        tcs = []
        if len(boxes) == 1 and not isinstance(boxes, hs.Siblings):      # 상자 하나뿐인 줄(상위 기관)은 온 폭 — 접은 항목 줄의 끝 하나는 상자 한 칸
            tcs.append(cell(boxes[0], 0, r, cols, box_bf, bold))
        else:
            # 상자 k 개를 n 칸 가운데에 — 남는 칸은 양옆 빈 칸(테두리 없음)으로
            k = len(boxes)
            lead = (n - k)                                   # 화살표 칸 포함 앞쪽 빈 열 수(상자 칸 단위로 반씩)
            c = 0
            if lead:
                tcs.append(cell("", 0, r, lead, none_bf, cp))
                c = lead
            for j, b in enumerate(boxes):
                tcs.append(cell(b, c, r, 1, box_bf, bold if i == 0 else cp))
                c += 1
                if j < k - 1:
                    tcs.append(cell("→" if hs._joined(boxes) else "", c, r, 1, none_bf, cp))
                    c += 1
            if c < cols:
                tcs.append(cell("", c, r, cols - c, none_bf, cp))
        rows.append("<hp:tr>" + "".join(tcs) + "</hp:tr>")
        r += 1
        heights += hs.DIAGRAM_BOX_HEIGHT
    tbl = (f'<hp:tbl id="{table_id}" zOrder="0" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" '
           f'pageBreak="CELL" repeatHeader="0" rowCnt="{r}" colCnt="{cols}" cellSpacing="0" borderFillIDRef="{none_bf}" noAdjust="0">'
           f'<hp:sz width="{sum(col_w)}" widthRelTo="ABSOLUTE" height="{heights}" heightRelTo="ABSOLUTE" protect="0"/>'
           f'<hp:pos treatAsChar="1" affectLSpacing="0" flowWithText="1" allowOverlap="0" holdAnchorAndSO="0" vertRelTo="PARA" horzRelTo="COLUMN" '
           f'vertAlign="TOP" horzAlign="LEFT" vertOffset="0" horzOffset="0"/>'
           f'<hp:outMargin left="0" right="0" top="283" bottom="283"/><hp:inMargin left="141" right="141" top="141" bottom="141"/>'
           + "".join(rows) + "</hp:tbl>")
    return (f'<hp:p id="0" paraPrIDRef="{pc}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
            f'<hp:run charPrIDRef="{cp}">{tbl}</hp:run><hp:run charPrIDRef="{cp}"><hp:t/></hp:run></hp:p>')


# 이 실행 맥락(요청 스레드)의 마지막 place_diagrams 에서 그림으로 못 그려 글 상자로 넣은 도식 — 쓰기 결과에 알린다.
# 모듈 전역 목록이면 동시에 쓰는 다른 사용자의 결과에 도식 글이 섞인다 — 맥락마다 따로, 쓰기 시작 때 비운다(diagram_fails_reset)
_DIAGRAM_FAILS: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar("diagram_fails", default=())


def diagram_fails_reset() -> None:
    _DIAGRAM_FAILS.set(())


def diagram_fails() -> tuple[str, ...]:
    return _DIAGRAM_FAILS.get()


def place_diagrams(data: bytes, diagrams: list[str], width: int) -> bytes:
    """write_section 이 남긴 표시 문단(⟦도식n⟧)을 도식으로 바꾼다 — 문단 id 는 그대로(다시 쓰면 지울 수 있게).
    갈래 줄(제목·열·순환·단계·위계·흐름)이 있는 도식은 그림(app/diagram, 원문을 그림 안에 담아 고쳐 그릴 수 있게),
    줄마다 「상자 → 상자」 뿐인 옛 꼴은 표 칸 도식. 그림을 못 그리면 표 칸 도식으로 떨어진다."""
    from zzaimy.app import diagram as _dg
    pngs: dict[str, bytes] = {}
    fails: list[str] = []
    for i, t in enumerate(diagrams):
        try:
            if _dg.parse(t):
                pngs[f"⟦도식{i}⟧"] = _dg.render(t)
            else:
                # 갈래 낱말 없는 긴 흐름(상자 넷 넘게)은 그림 흐름으로 — 옛 표 칸 도식은 일곱 단계를 두 줄 엇갈린 칸에 화살표 없이 놓아
                # 차례를 읽을 수 없었다(12-26 v4 1225 요청 39 중복 투자 방지 7단계 절차). 짧은 흐름은 한글에서 고치기 쉬운 표 그대로
                cs_ = _dg.chain_spec(t)
                n_ = max((len(_dg._arrow_split(ln)) for ln in t.replace("\n→", " →").replace("\n->", " ->").splitlines()), default=0)
                if cs_ and n_ >= 4 and _dg.parse(cs_):
                    pngs[f"⟦도식{i}⟧"] = _dg.render(cs_)
        except Exception as e:
            pngs.pop(f"⟦도식{i}⟧", None)
            # 갈래 줄이 있는데 못 그렸다 — 글 상자로 떨어진 것을 쓰기 결과에 알린다(12-23 v4 재회차 요청 16: 막대 도식이 KeyError 로
            # 조용히 글로 남아 모델도 몰랐다)
            if re.search(r"(?m)^\s*(?:제목|열|순환|단계|위계|흐름|막대|선|틀)\s*[:：]", t):
                fails.append(f"{(t.strip().splitlines() or [''])[0][:40]} — {type(e).__name__}: {str(e)[:80]}")
    _DIAGRAM_FAILS.set(tuple(fails))
    centers: dict[str, str] = {}

    def fn(xml: str, hdr: _Header, _n: str) -> str:
        def sub(m: re.Match) -> str:
            p = m.group(0)
            k = re.search(r"⟦도식(\d+)⟧", p)
            if not k or int(k.group(1)) >= len(diagrams):
                return p
            if f"⟦도식{k.group(1)}⟧" in pngs:                  # 그림 도식 — 표시는 두고 가운데 문단 모양만 미리 등록
                pp0 = re.search(r'paraPrIDRef="(\d+)"', p).group(1)
                centers[pp0] = hdr.para(pp0, "CENTER")
                return p
            lines = diagram_lines(diagrams[int(k.group(1))])
            if not lines:
                return ""
            pid = re.search(r'\bid="(\d+)"', p).group(1)
            pp = re.search(r'paraPrIDRef="(\d+)"', p).group(1)
            cp = re.search(r'charPrIDRef="(\d+)"', p).group(1)
            tid = int(pid) + 7
            return diagram_table(lines, hdr, pp, cp, width, tid).replace('<hp:p id="0"', f'<hp:p id="{pid}"', 1)
        return re.sub(r"<hp:p\b[^>]*>(?:(?!<hp:p\b).)*?⟦도식\d+⟧(?:(?!<hp:p\b).)*?</hp:p>", sub, xml, flags=re.S)
    out = _rewrite(data, fn)
    if pngs:
        out = _dg.place_markers(out, pngs, width, para_center=lambda pp: centers.get(pp, pp))
    return out


# ── 채운 표 다듬기(저장 때) ── 양식 표를 채운 뒤에도 보이는 어긋남만 고친다(12-06 서식 검토). 선·음영·글꼴 같은 양식 모양은 두고:
# 1) 수·금액 열은 정렬을 하나로 — 양식 표(모양 보존)는 값 갈래별 정렬을 건너뛰어 같은 열이 왼쪽·양쪽·가운데로 섞였다.
# 2) 합계 행 구분 — 머리줄에 음영이 있는 표의 마지막 「합계」 행에 음영이 없으면 합계 음영·굵게.
# 3) 열 폭 — 좁은 열에 긴 글이 세 줄 넘게 꺾이면, 한 줄로 다 드는 열(빈 열, 「➜」「①」 같은 짧은 글 열)의 남는 폭을 넘겨 준다(표 전체 폭은 그대로, 합친 칸은 열 폭의 합).
# 4) 값 칸 정렬 — 머리줄 아래 같은 열의 값 칸은 그 열의 다수 정렬로. 학번·연번·전화 같은 식별 수는 금액처럼 오른쪽에 두지 않는다(12-09).
# 5) 값 칸 글꼴·크기 — 양식 빈 칸이 칸마다 다른 글자 모양을 들고 있어도 표 값 칸의 다수 글꼴·크기로(굵게·색은 칸 것). 머리·음영·굵은 칸·합계 행은 둔다.
_NUM_VALUE = re.compile(r"[-+△▲▽]?\s*[\d,]+(?:\.\d+)?\s*(?:%|명|원|천원|백만원|억원|만원|회|건|시간|점|개|일|팀|과목|곳)?")
_PLACEHOLDER = re.compile(r"[-–—·]|확인\s*필요|\[확인\s*필요\]|해당\s*없음")
WRAP_LINES = 3            # 이 줄 수부터 「꺾인 열」
SPARE_SHARE = 0.3         # 열 폭의 이만큼 넘게 비어야 폭을 넘겨 준다
_PAD = 1020               # 칸 좌우 안 여백 어림(HWPUNIT)


def _fill_of(hdr: _Header, bid: str) -> str:
    m = re.search(rf'<hh:borderFill\b[^>]*\bid="{bid}"[^>]*>.*?</hh:borderFill>', hdr.xml, re.S)
    f = re.search(r'faceColor="([^"]+)"', m.group(0)) if m else None
    return f.group(1) if f and f.group(1).lower() not in ("none", "#ffffff") else ""


def _with_fill(hdr: _Header, bid: str, color: str) -> str:
    """테두리 모양 bid 의 선은 두고 음영만 color 로 바꾼 모양 id(같은 것이 있으면 그것)."""
    m = re.search(rf'<hh:borderFill\b[^>]*\bid="{bid}"[^>]*>.*?</hh:borderFill>', hdr.xml, re.S)
    if not m:
        return bid
    body = re.sub(r"<hc:fillBrush>.*?</hc:fillBrush>", "", m.group(0), flags=re.S)
    body = body.replace("</hh:borderFill>", f'<hc:fillBrush><hc:winBrush faceColor="{color}" hatchColor="#999999" alpha="0"/></hc:fillBrush></hh:borderFill>')
    body = re.sub(r'\bid="\d+"', f'id="{hdr._next_id("borderFill")}"', body, count=1)
    return hdr._append("borderFills", body)


def _char_hu(hdr: _Header, x: str) -> int:
    c = re.search(r'charPrIDRef="(\d+)"', x)
    m = re.search(rf'<hh:charPr\b[^>]*\bid="{c.group(1)}"[^>]*\bheight="(\d+)"', hdr.xml) if c else None
    return int(m.group(1)) if m else 1000


def _lines(text: str, avail: float, char: int) -> int:
    """칸 글이 폭 avail(HWPUNIT)에서 몇 줄로 꺾이나 — 낱말 단위로 채워 본다(문단마다)."""
    avail = max(float(avail), float(max(char, 1)))           # 아주 좁은 열(폭 ≤ 안쪽 여백)에서 아래 while 이 끝나지 않던 것 — 한 글자 폭은 둔다
    n = 0
    for para in [p for p in text.split("\n")] or [""]:
        line, cnt = 0.0, 1
        for w in para.split():
            u = hs.text_units(w) * char
            if line and line + 0.55 * char + u > avail:
                cnt, line = cnt + 1, u
            else:
                line = line + (0.55 * char if line else 0) + u
            while line > avail:                              # 한 낱말이 폭보다 길면 글자 단위로 꺾인다
                cnt, line = cnt + 1, line - avail
        n += cnt
    return n


def _cell_text_lines(x: str) -> str:
    return "\n".join(_text(p) for p in re.findall(r"<hp:p\b[^>]*>.*?</hp:p>", x, re.S))


def _rebalance(tbl: str, cells: list[dict], hdr: _Header) -> str:
    ncols = max(c["c"] + c["cs"] for c in cells)
    if ncols < 3:
        return tbl
    # 가로로 합친 칸(머리줄 「연차별 추진일정」)이 있어도 다듬는다 — 열 폭은 한 열짜리 칸에서 읽고, 합친 칸은 그 열 폭의 합으로 맞춘다.
    # 합친 칸이 하나라도 있으면 건너뛰어 총괄표의 「프로그램」 열이 두세 글자 폭으로 세로로 접혔다(12-12 v4 회차 12, 쪽 그림 점검)
    single = [c for c in cells if c["cs"] == 1]
    widths: dict[int, int] = {}
    for c in single:
        w = re.search(r'<hp:cellSz width="(\d+)"', c["xml"])
        if w:
            widths.setdefault(c["c"], int(w.group(1)))
    if len(widths) != ncols:
        return tbl
    char = max(_char_hu(hdr, c["xml"]) for c in cells)
    texts = {k: [_cell_text_lines(c["xml"]) for c in single if c["c"] == k] for k in range(ncols)}

    def lines(k: int, w: int) -> int:
        return max([_lines(t, w - _PAD, char) for t in texts[k]] or [1])

    def need(k: int, max_lines: int) -> int:
        lo, hi = _PAD + char, widths[k] * 4
        while lo < hi:                                        # 이 줄 수 안에 드는 가장 좁은 폭
            mid = (lo + hi) // 2
            if lines(k, mid) <= max_lines:
                hi = mid
            else:
                lo = mid + 1
        return lo
    floor = int(hs.TABLE["col_min_mm"] * 283.465)
    cramped = [k for k in range(ncols) if lines(k, widths[k]) >= WRAP_LINES]
    if not cramped:
        return tbl
    # 넘겨 줄 수 있는 폭 — 한 줄로 다 드는 열이 그 글(머리 낱말 포함)을 한 줄에 두고 남는 폭(하한은 지킨다)
    spare = {k: widths[k] - max(need(k, 1), floor) for k in range(ncols) if k not in cramped and lines(k, widths[k]) == 1}
    spare = {k: v for k, v in spare.items() if v >= max(2 * char, SPARE_SHARE * widths[k])}   # 눈에 띄게 빈 열만(조금 남는 열은 양식 폭 그대로)
    severe = [k for k in cramped if lines(k, widths[k]) >= 2 * WRAP_LINES]
    if not spare and severe:
        # 글자가 세로로 줄줄이 접히는 열(여섯 줄 넘게)이 있으면 — 모든 열이 같은 줄 수 안에 드는 가장 작은 줄 수를 찾아 열마다 그 줄 수에
        # 드는 폭을 준다(표 전체 폭은 그대로, 남는 폭은 지금 폭 비율로). 한 열만 넓히면 다른 열이 세로로 접혔다 — 총괄표의 「프로그램」 열이
        # 두세 글자 폭으로 12줄 꺾여 한 쪽에 행 두세 개만 들어갔다(12-12 쪽 그림 점검)
        total = sum(widths.values())
        # 열마다 가장 긴 낱말이 한 줄에 드는 폭(네 글자 이상)은 지킨다 — 「영역」 열이 세 글자 폭으로 줄자 합친 칸에 첫 줄만 보였다
        word = {k: _PAD + char * max([4] + [len(w_) for t_ in texts[k] for ln_ in (t_ if isinstance(t_, list) else [t_])
                                            for w_ in str(ln_).split()][:200]) for k in range(ncols)}
        best = None
        for t_ in range(2, max(lines(k, widths[k]) for k in range(ncols)) + 1):
            req = {k: max(need(k, t_), floor, 0 if k in severe else min(word[k], widths[k])) for k in range(ncols)}
            if sum(req.values()) <= total:
                best = req
                break
        if best is None:
            return tbl
        left = total - sum(best.values())
        new = {k: best[k] + int(left * widths[k] / total) for k in range(ncols)}
        new[max(new, key=new.get)] += total - sum(new.values())
        if max(lines(k, new[k]) for k in range(ncols)) >= max(lines(k, widths[k]) for k in range(ncols)):
            return tbl

        def sub_(m: re.Match) -> str:
            x = m.group(0)
            a_ = re.search(r'<hp:cellAddr colAddr="(\d+)"', x)
            if not a_:
                return x
            sp_ = re.search(r'<hp:cellSpan colSpan="(\d+)"', x)
            c0, cs = int(a_.group(1)), int(sp_.group(1)) if sp_ else 1
            return re.sub(r'(<hp:cellSz width=")\d+', rf"\g<1>{sum(new.get(k, 0) for k in range(c0, c0 + cs))}", x, count=1)
        return _TC.sub(sub_, tbl)
    if not spare:
        return tbl
    want = {k: max(0, need(k, 2) - widths[k]) for k in cramped}  # 두 줄 안에 들 만큼
    total_want, total_spare = sum(want.values()), sum(spare.values())
    if total_want <= 0:
        return tbl
    give = min(total_want, total_spare)
    new = dict(widths)
    for k, v in want.items():
        new[k] += int(give * v / total_want)
    for k, v in spare.items():
        new[k] -= int(give * v / total_spare)
    diff = sum(widths.values()) - sum(new.values())          # 반올림 나머지는 가장 넓은 열에
    new[max(new, key=new.get)] += diff
    if not any(lines(k, new[k]) < lines(k, widths[k]) for k in cramped):
        return tbl

    def sub(m: re.Match) -> str:
        x = m.group(0)
        a = re.search(r'<hp:cellAddr colAddr="(\d+)"', x)
        if not a:
            return x
        sp = re.search(r'<hp:cellSpan colSpan="(\d+)"', x)
        c0, cs = int(a.group(1)), int(sp.group(1)) if sp else 1
        w = sum(new.get(k, 0) for k in range(c0, c0 + cs))
        return re.sub(r'(<hp:cellSz width=")\d+', rf"\g<1>{w}", x, count=1)
    return _TC.sub(sub, tbl)


def _tidy_table(tbl: str, hdr: _Header) -> str:
    cells = _cells(tbl)
    if not cells:
        return tbl
    nrows = max(c["r"] + c["rs"] for c in cells)
    ncols = max(c["c"] + c["cs"] for c in cells)
    if nrows < 2 or ncols < 2:
        return tbl
    # 머리줄 — 채운 양식 표는 칸마다 쓸 자리 필드가 들어 있어 필드 칸을 머리줄로 안 보는 짐작(cell_roles)이 빗나간다. 글만 본다
    rl = hs.cell_roles([{**c, "field": False} for c in cells])
    head_last = max([c["r"] + c["rs"] for c in cells if rl.get((c["r"], c["c"])) == "head"] or [0])
    if not head_last:
        return tbl                                           # 머리줄 없는 표(라벨·값 배치 표)는 둔다
    heads = _head_texts(cells, rl)
    body = [c for c in cells if c["r"] >= head_last and c["cs"] == 1]
    plan: dict[tuple[int, int], dict] = {}
    # 1) 수·금액 열 정렬
    for k in range(ncols):
        vals = [c for c in body if c["c"] == k and c["text"].strip() and not _PLACEHOLDER.fullmatch(c["text"].strip())
                and not hs.is_total(c["text"])]
        if len(vals) < 2 or not all(_NUM_VALUE.fullmatch(c["text"].strip()) for c in vals):
            continue
        # 학번·연번·전화 같은 식별 수는 네 자리가 넘어도 금액이 아니다 — 더하는 수(금액·수량)만 오른쪽(12-09 인적사항 표)
        money = not hs.is_identifier([c["text"] for c in vals], heads.get(k, "")) and (
            hs.money_head(heads.get(k, "")) or any(hs.is_amount(re.sub(r"[^\d,.\-+]", "", c["text"])) for c in vals))
        want = hs.TABLE["num_align"] if money else "CENTER"
        for c in body:
            if c["c"] == k and c["text"].strip():
                plan.setdefault((c["r"], c["c"]), {})["align"] = want
    # 2) 합계 행 음영 — 머리줄에 음영이 있고 마지막 행 첫 칸이 합계인데 그 행에 음영이 없을 때
    head_fill = next((f for c in cells if c["r"] < head_last for f in [_fill_of(hdr, (re.search(r'borderFillIDRef="(\d+)"', c["xml"]) or [0, ""])[1])] if f), "")
    last = [c for c in cells if c["r"] + c["rs"] == nrows]
    first = min(last, key=lambda c: c["c"]) if last else None
    if head_fill and first and first["c"] == 0 and hs.is_total(first["text"]) and nrows > head_last + 1:
        if not any(_fill_of(hdr, (re.search(r'borderFillIDRef="(\d+)"', c["xml"]) or [0, ""])[1]) for c in last):
            for c in last:
                plan.setdefault((c["r"], c["c"]), {})["total"] = True
    # 3) 4) 값 칸 서식 하나로 — 양식의 빈 칸 문단이 저마다 다른 글자·문단 모양을 들고 있어(학년 칸만 11pt 다른 글꼴 따위)
    # 채운 값이 칸마다 들쭉날쭉했다(12-09). 머리 칸·음영 칸·굵은 칸·합계 행은 사람이 일부러 다르게 둔 것이라 두고 센다.
    _value_cell_plan(cells, rl, head_last, hdr, plan)
    out, pos = [], 0
    for c in cells:
        p_ = plan.get((c["r"], c["c"]))
        x = c["xml"]
        if p_:
            if p_.get("chars"):
                x = re.sub(r'(<hp:run\b[^>]*\bcharPrIDRef=")(\d+)(")', lambda m: f"{m.group(1)}{p_['chars'].get(m.group(2), m.group(2))}{m.group(3)}", x)
            if p_.get("align"):
                x = re.sub(r'(<hp:p\b[^>]*\bparaPrIDRef=")(\d+)(")', lambda m: f"{m.group(1)}{hdr.para_style(m.group(2), align=p_['align'])}{m.group(3)}", x)
            if p_.get("total"):
                bid = re.search(r'(<hp:tc\b[^>]*\bborderFillIDRef=")(\d+)', x)
                if bid:
                    x = x[:bid.start(2)] + _with_fill(hdr, bid.group(2), hs.TABLE["total_fill"]) + x[bid.end(2):]
                x = re.sub(r'(<hp:run\b[^>]*\bcharPrIDRef=")(\d+)(")', lambda m: f"{m.group(1)}{hdr.char(m.group(2), bold=True)}{m.group(3)}", x)
        out.append(tbl[pos:c["s"]] + x)
        pos = c["e"]
    out.append(tbl[pos:])
    t = "".join(out)
    return _rebalance(t, _cells(t), hdr)


_CHAR_LOOK = ("fontRef", "ratio", "spacing", "relSz")      # 글꼴·크기로 보이는 것 — 굵게·색·밑줄은 칸 것을 둔다


def _char_body(hdr: _Header, cid: str) -> str:
    m = re.search(rf'<hh:charPr\b[^>]*?\bid="{cid}"[^>]*>.*?</hh:charPr>', hdr.xml, re.S)
    return m.group(0) if m else ""


def _char_sig(hdr: _Header, cid: str) -> tuple[str, str] | None:
    """글자 모양 → (한글 글꼴 id, 크기). 읽지 못하면 None."""
    b = _char_body(hdr, cid)
    f = re.search(r'<hh:fontRef\b[^>]*\bhangul="(\d+)"', b)
    h = re.search(r'\bheight="(\d+)"', b)
    return (f.group(1), h.group(1)) if f and h else None


def _char_like(hdr: _Header, base: str, model: str) -> str:
    """글자 모양 base 의 굵게·색·밑줄은 두고 글꼴·크기(fontRef·height·ratio·spacing·relSz)만 model 것으로 바꾼 모양 id."""
    key = ("cl", base, model)
    if key in hdr.cache:
        return hdr.cache[key]
    b, mb = _char_body(hdr, base), _char_body(hdr, model)
    if not b or not mb:
        return base
    body = re.sub(r'\bheight="\d+"', re.search(r'\bheight="\d+"', mb).group(0), b, count=1)
    for tag in _CHAR_LOOK:
        src = re.search(rf"<hh:{tag}\b[^>]*/>", mb)
        if src:
            body = re.sub(rf"<hh:{tag}\b[^>]*/>", lambda _m: src.group(0), body, count=1)
    if hdr._norm(body) == hdr._norm(b):
        hdr.cache[key] = base
        return base
    body = re.sub(r'\bid="\d+"', f'id="{hdr._next_id("charPr")}"', body, count=1)
    i = hdr._append("charProperties", body)
    hdr.cache[key] = i
    return i


def _value_cell_plan(cells: list[dict], rl: dict, head_last: int, hdr: _Header, plan: dict) -> None:
    """머리줄 아래 값 칸을 같은 꼴로 — plan 에 (행, 열) → {"align": 열의 다수 정렬, "chars": {옛 글자 모양: 새 것}} 을 더한다.
    정렬은 열마다(1) 수 열 정렬이 정한 칸은 두고), 글꼴·크기는 표 값 칸 전체의 다수로. 다수가 반을 넘을 때만 고친다."""
    from collections import Counter
    total_rows = {c["r"] for c in cells if hs.is_total(c["text"]) and c["c"] == min(d["c"] for d in cells if d["r"] == c["r"])}
    aligns = {m.group(1): m.group(2) for m in re.finditer(
        r'<hh:paraPr\b[^>]*?\bid="(\d+)".*?<hh:align\b[^>]*\bhorizontal="(\w+)"', hdr.xml, re.S)}
    bold = {}

    def is_bold(cid: str) -> bool:
        if cid not in bold:
            bold[cid] = "<hh:bold/>" in _char_body(hdr, cid)
        return bold[cid]

    vals = []
    for c in cells:
        if c["r"] < head_last or c["cs"] != 1 or c["r"] in total_rows or rl.get((c["r"], c["c"])) == "head" or not c["text"].strip():
            continue
        bid = re.search(r'borderFillIDRef="(\d+)"', c["xml"])
        if bid and _fill_of(hdr, bid.group(1)):
            continue                                        # 음영 칸 — 라벨·구분 칸으로 일부러 다르게 둔 것
        runs = [(m.group(1), len(_text(m.group(2) or ""))) for m in re.finditer(
            r'<hp:run\b[^>]*\bcharPrIDRef="(\d+)"[^>]*?(?:/>|>(.*?)</hp:run>)', c["xml"], re.S)]
        runs = [(cid, n) for cid, n in runs if n]
        if not runs or all(is_bold(cid) for cid, _ in runs):
            continue                                        # 굵은 칸 — 소제목·강조 행
        weight = Counter()
        for cid, n in runs:
            sig = _char_sig(hdr, cid)
            if sig:
                weight[(sig, cid)] += n
        if not weight:
            continue
        (sig, cid), _ = weight.most_common(1)[0]
        pp = re.search(r'<hp:p\b[^>]*\bparaPrIDRef="(\d+)"', c["xml"])
        vals.append({"c": c, "sig": sig, "cid": cid, "runs": runs, "al": aligns.get(pp.group(1), "") if pp else ""})
    if len(vals) < 3:
        return
    # 3) 열마다 다수 정렬
    for k in sorted({v["c"]["c"] for v in vals}):
        col = [v for v in vals if v["c"]["c"] == k and v["al"]]
        if len(col) < 2 or any((v["c"]["r"], k) in plan and plan[(v["c"]["r"], k)].get("align") for v in col):
            continue
        cnt = Counter(v["al"] for v in col).most_common()
        if len(cnt) < 2 or cnt[0][1] * 2 <= len(col):
            continue
        for v in col:
            if v["al"] != cnt[0][0]:
                plan.setdefault((v["c"]["r"], k), {})["align"] = cnt[0][0]
    # 4) 표 값 칸 다수 글꼴·크기
    cnt = Counter(v["sig"] for v in vals).most_common()
    if len(cnt) < 2 or cnt[0][1] * 2 <= len(vals):
        return
    top = cnt[0][0]
    model = next(v["cid"] for v in vals if v["sig"] == top)
    for v in vals:
        x = v["c"]["xml"]
        swap = {cid: _char_like(hdr, cid, model) for cid in set(re.findall(r'<hp:run\b[^>]*\bcharPrIDRef="(\d+)"', x))
                if _char_sig(hdr, cid) not in (top, None)}
        swap = {a: b for a, b in swap.items() if a != b}
        if swap:
            plan.setdefault((v["c"]["r"], v["c"]["c"]), {})["chars"] = swap


def tidy_tables(xml: str, hdr: _Header) -> tuple[str, int]:
    """구역 xml 의 안쪽(중첩 없는) 표마다 _tidy_table — (새 xml, 바꾼 표 수). 다시 돌려도 그대로(멱등)."""
    n = [0]

    def sub(m: re.Match) -> str:
        t = _tidy_table(m.group(0), hdr)
        if t != m.group(0):
            n[0] += 1
        return t
    return _TBL.sub(sub, xml), n[0]
