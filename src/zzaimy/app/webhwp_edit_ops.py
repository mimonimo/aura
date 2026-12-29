"""한글 작업본 편집 도구 — 대화 에이전트가 기안기 기능(페이지 설정·표 만들기·표 편집·쪽 번호·머리말·글자·문단·각주·그림)을 쓰게 한다.

두 갈래.
- 파일 직접 고치기(A): 서버가 hwpx XML 을 고친다. 기안기가 열려 있지 않아도 된다. 고친 문단만 줄 배치 캐시(linesegarray)를 지우고
  (webhwp_fields.strip_lineseg_in 과 같은 규칙), header 의 모양 목록은 실제 항목 수로 itemCnt 를 다시 센다(webhwp_style._Header).
  고치기 전에 지금 파일을 판(.판/)으로 남기고, 고친 결과가 자가 점검(hwpx_fill.check)을 통과할 때만 저장한다 — 실패하면 파일은 그대로.
- 열린 기안기에 명령 보내기(B): 명령 줄(설정 webhwp_cmd:<id>)에 넣으면 편집 화면이 1~2초마다 가져가 기안기 동작(CreateAction·Run)으로
  실행하고 결과를 돌려준다. 동작은 기안기에서 실제로 확인한 허용 목록(LIVE_ACTIONS)만 — 파일 열기·저장·인쇄·외부 주소는 없다.

판단(무엇을 어디에 얼마나)은 에이전트가 하고, 이 모듈은 실행·관문·기록만 한다. 단위는 사람 기준 — 표의 행·열은 1부터, 길이는 mm.
HWPUNIT = mm × 283.465.
"""
from __future__ import annotations

import contextlib
import io
import json
import logging
import re
import shutil
import tempfile
import time
import zipfile
from copy import copy as _zcopy   # 읽는 zip 의 ZipInfo 를 writestr 에 그대로 주면 위치 값이 새 zip 것으로 바뀌어 읽던 zip 을 다시 못 읽는다(11-27)
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from zzaimy.app import webhwp
from zzaimy.app import webhwp_fields as wf
from zzaimy.app import webhwp_native as _nat
from zzaimy.app import webhwp_style as ws
from zzaimy.export import house_style as hs
from zzaimy.ingest import hwpx_fill as hf

MM = 283.465                                      # HWPUNIT / mm


def gate_bad(why: str) -> tuple[list[str], str] | None:
    """수치 관문 문구(「근거에 없는 수치: a, b [단위 셈 확인: …] — …」)에서 걸린 수 목록과 그 뒤 글을 가른다.
    목록은 첫 「 (」·「 [」·「 —」 앞까지다. 11-24 34차: 단위 셈 확인 꼬리까지 한 수로 읽어 이번 쓰기 칸에 없는 수로 보고
    표 고치기가 「12,000,000원」(1억 2천만 원의 10분의 1)을 그대로 넣었다."""
    m = re.match(r"근거에 없는 수치: (.+?)(?=( \(| \[| —))", why or "", re.S)
    if not m:
        return None
    return [b.strip() for b in m.group(1).split(", ") if b.strip()], why[m.end():]


def hu(mm: float) -> int:
    return int(round(float(mm) * MM))


def mm_of(v: int) -> float:
    return round(int(v) / MM, 1)


def _nfc_text(t: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFC", t)


class EditError(ValueError):
    """에이전트에게 돌려줄 까닭 — 파일은 바꾸지 않는다."""


class ArgError(EditError):
    """인자를 읽다가 생각지 못한 꼴(글 자리에 사전, 숫자 자리에 글 등)을 만났다 — 까닭을 돌려주고 파일은 그대로. 무작위 시험이 이것을 고장으로 센다."""


def _guarded(fn):
    """연산 입구 — 인자 안의 글을 문서에 넣을 수 있는 꼴로(webhwp_fields.clean_args), 생각지 못한 예외는 ArgError 로.
    연산은 바이트 → 바이트라 실패하면 들어온 파일이 그대로 남는다."""
    import functools

    @functools.wraps(fn)
    def run(data, *args):
        args = tuple(wf.clean_args(x) if isinstance(x, (dict, list, str)) else x for x in args)
        try:
            return fn(data, *args)
        except EditError:
            raise
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, zipfile.BadZipFile) as e:
            raise ArgError(f"인자를 읽지 못했다({type(e).__name__}: {str(e)[:80]}) — 도구 설명의 꼴대로 다시 준다.") from e
    return run


# 보안(자원): 한 표·한 파일의 크기 상한 — 도구를 되풀이 불러 표나 파일을 끝없이 키우지 못하게
MAX_ROWS = 300            # 표 하나의 행
MAX_COLS = 30             # 표 하나의 열
MAX_CELLS = 3000          # 표 하나의 칸
def _max_file() -> int:
    """고친 뒤 hwpx 크기 상한 — 설정(ZZAIMY_HWP_MAX_FILE_MB), 기본은 기안기 변환 서버가 받는 크기(webhwp_convert.upload_max).
    30MB 로 박아 두니 그림 많은 사업계획서(14차 31.5MB)가 넘자 그림 넣기·표 정리 같은 파일 도구가 모두 막혔다(11-16)."""
    import os as _os
    try:
        v = float(_os.environ.get("ZZAIMY_HWP_MAX_FILE_MB") or 0)
    except ValueError:
        v = 0
    if v > 0:
        return int(v * 1024 * 1024)
    from zzaimy.app import webhwp_convert
    return webhwp_convert.upload_max()


MAX_FILE = _max_file()        # 고친 뒤 hwpx 크기
MAX_UNZIPPED = 120 * 1024 * 1024  # 열 때 풀린 전체 크기


def _int(v, name: str, lo: int, hi: int, default: int | None = None) -> int:
    """숫자 인자 — 비었으면 default, 글·소수·범위 밖이면 까닭."""
    if v in (None, "") and default is not None:
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise EditError(f"{name} 는 숫자다({lo}~{hi}).")
    if f != int(f) or not lo <= int(f) <= hi:
        raise EditError(f"{name} 는 {lo}~{hi} 사이의 정수다.")
    return int(f)


# ── 용지·여백 ──
PAPERS = {"A4": (210, 297), "A3": (297, 420), "A5": (148, 210), "B4": (257, 364), "B5": (182, 257),
          "Letter": (215.9, 279.4), "Legal": (215.9, 355.6)}
# 여백 프리셋(mm) — 보통은 한글 새 문서 기본값, 좁게·넓게는 학교 문서에서 흔한 두 꼴
MARGIN_PRESETS = {
    "보통": {"top": 20, "bottom": 15, "left": 30, "right": 30, "header": 15, "footer": 15},
    "좁게": {"top": 10, "bottom": 10, "left": 15, "right": 15, "header": 10, "footer": 10},
    "넓게": {"top": 25, "bottom": 20, "left": 35, "right": 35, "header": 15, "footer": 15},
}
_MARGIN_KEYS = ("top", "bottom", "left", "right", "header", "footer", "gutter")
_GUTTER_TYPES = {"왼쪽": "LEFT_ONLY", "맞쪽": "LEFT_RIGHT", "위쪽": "TOP_BOTTOM", "LEFT_ONLY": "LEFT_ONLY",
                 "LEFT_RIGHT": "LEFT_RIGHT", "TOP_BOTTOM": "TOP_BOTTOM"}
ALIGNS = {"가운데": "CENTER", "왼쪽": "LEFT", "오른쪽": "RIGHT", "양쪽": "JUSTIFY", "배분": "DISTRIBUTE",
          "CENTER": "CENTER", "LEFT": "LEFT", "RIGHT": "RIGHT", "JUSTIFY": "JUSTIFY", "DISTRIBUTE": "DISTRIBUTE"}
VALIGNS = {"위": "TOP", "가운데": "CENTER", "아래": "BOTTOM", "TOP": "TOP", "CENTER": "CENTER", "BOTTOM": "BOTTOM"}
PAGE_NUM_POS = {"위 왼쪽": "TOP_LEFT", "위 가운데": "TOP_CENTER", "위 오른쪽": "TOP_RIGHT",
                "아래 왼쪽": "BOTTOM_LEFT", "아래 가운데": "BOTTOM_CENTER", "아래 오른쪽": "BOTTOM_RIGHT",
                "바깥 위": "OUTSIDE_TOP", "바깥 아래": "OUTSIDE_BOTTOM", "안쪽 위": "INSIDE_TOP", "안쪽 아래": "INSIDE_BOTTOM"}
PAGE_NUM_FMT = {"1": "DIGIT", "①": "CIRCLED_DIGIT", "I": "ROMAN_CAPITAL", "i": "ROMAN_SMALL", "A": "LATIN_CAPITAL",
                "a": "LATIN_SMALL", "가": "HANGUL_SYLLABLE", "一": "IDEOGRAPH"}


# ── 문서 열기·담기 ──
_SEC = re.compile(r"Contents/section(\d+)\.xml$")


class _Hdr(ws._Header):
    """webhwp_style 의 header 더하기(같은 모양은 한 번만) + 글꼴·줄 간격·여백·채움 복제."""

    def font_id(self, face: str) -> str:
        """글꼴 이름 → 글꼴 id(언어 묶음마다 같은 번호가 되게 없으면 모든 묶음에 더한다)."""
        key = ("font", face)
        if key in self.cache:
            return self.cache[key]
        groups = list(re.finditer(r'<hh:fontface\b[^>]*>.*?</hh:fontface>', self.xml, re.S))
        hit = None
        for g in groups:
            m = re.search(rf'<hh:font\b[^>]*\bid="(\d+)"[^>]*\bface="{re.escape(escape(face, {chr(34): "&quot;"}))}"', g.group(0))
            if m:
                hit = m.group(1)
                break
        if hit is not None and all(re.search(rf'<hh:font\b[^>]*\bid="{hit}"[^>]*\bface="{re.escape(face)}"', g.group(0)) for g in groups):
            self.cache[key] = hit
            return hit
        new_id = str(max([int(x) for g in groups for x in re.findall(r'<hh:font\b[^>]*\bid="(\d+)"', g.group(0))] or [-1]) + 1)
        out, pos = [], 0
        for g in groups:
            body = g.group(0)
            font = (f'<hh:font id="{new_id}" face="{escape(face, {chr(34): "&quot;"})}" type="TTF" isEmbedded="0">'
                    '<hh:typeInfo familyType="FCAT_GOTHIC" weight="6" proportion="4" contrast="0" strokeVariation="1" armStyle="1" '
                    'letterform="1" midline="1" xHeight="1"/></hh:font>')
            body = body.replace("</hh:fontface>", font + "</hh:fontface>")
            n = len(re.findall(r"<hh:font\b", body))
            body = re.sub(r'(<hh:fontface\b[^>]*\bfontCnt=")\d+', rf"\g<1>{n}", body, count=1)
            out.append(self.xml[pos:g.start()] + body)
            pos = g.end()
        out.append(self.xml[pos:])
        self.xml = "".join(out)
        self.cache[key] = new_id
        return new_id

    def char_ex(self, base: str, *, pt: float | None = None, face: str = "", bold: bool | None = None) -> str:
        key = ("cpx", base, pt, face, bold)
        if key in self.cache:
            return self.cache[key]
        m = re.search(rf'<hh:charPr\b[^>]*?\bid="{base}"[^>]*>.*?</hh:charPr>', self.xml, re.S)
        if not m:
            return base
        fid = self.font_id(face) if face else ""
        body = re.sub(r'\bid="\d+"', f'id="{self._next_id("charPr")}"', m.group(0), count=1)
        if pt:
            body = re.sub(r'\bheight="\d+"', f'height="{int(round(float(pt) * 100))}"', body, count=1)
        if fid:
            body = re.sub(r"<hh:fontRef\b[^>]*/>", f'<hh:fontRef hangul="{fid}" latin="{fid}" hanja="{fid}" japanese="{fid}" '
                          f'other="{fid}" symbol="{fid}" user="{fid}"/>', body, count=1)
        if bold is True and "<hh:bold/>" not in body:
            body = body.replace("<hh:underline", "<hh:bold/><hh:underline", 1)
        elif bold is False:
            body = body.replace("<hh:bold/>", "")
        new_id = self._append("charProperties", body)
        self.cache[key] = new_id
        return new_id

    def para_ex(self, base: str, *, align: str = "", line: int | None = None, left: int | None = None,
                indent: int | None = None) -> str:
        """문단 모양 복제 — align(가로 정렬), line(줄 간격 %), left·indent(HWPUNIT, 내어쓰기는 음수)."""
        key = ("ppx", base, align, line, left, indent)
        if key in self.cache:
            return self.cache[key]
        m = re.search(rf'<hh:paraPr\b[^>]*?\bid="{base}"[^>]*>.*?</hh:paraPr>', self.xml, re.S)
        if not m:
            return base
        body = re.sub(r'\bid="\d+"', f'id="{self._next_id("paraPr")}"', m.group(0), count=1)
        if align:
            body = re.sub(r'(<hh:align horizontal=")[A-Z_]+', rf"\g<1>{align}", body, count=1)

        def fix(block: str, div: int) -> str:
            if line is not None:
                block = re.sub(r'(<hh:lineSpacing type=")[A-Z_]+(" value=")-?\d+', rf"\g<1>PERCENT\g<2>{int(line)}", block, count=1)
            if left is not None:
                block = re.sub(r'(<hc:left value=")-?\d+', rf"\g<1>{int(left) // div}", block, count=1)
            if indent is not None:
                block = re.sub(r'(<hc:intent value=")-?\d+', rf"\g<1>{int(indent) // div}", block, count=1)
            return block
        # 한글은 HwpUnitChar 판(case)에 반값을, 기본(default)에 온값을 쓴다(webhwp_write._LevelStyles 와 같은 규칙)
        case = re.search(r"<hp:case\b.*?</hp:case>", body, re.S)
        if case:
            body = body[:case.start()] + fix(case.group(0), 2) + body[case.end():]
        dflt = re.search(r"<hp:default>.*?</hp:default>", body, re.S)
        if dflt:
            body = body[:dflt.start()] + fix(dflt.group(0), 1) + body[dflt.end():]
        if not case and not dflt:
            body = fix(body, 1)
        new_id = self._append("paraProperties", body)
        self.cache[key] = new_id
        return new_id

    def fill_clone(self, base: str, color: str) -> str:
        """테두리 모양 복제에 음영만 바꾼다(color 'none' 이면 음영 없앰)."""
        key = ("fill", base, color)
        if key in self.cache:
            return self.cache[key]
        m = re.search(rf'<hh:borderFill\b[^>]*?\bid="{base}"[^>]*>.*?</hh:borderFill>', self.xml, re.S)
        if not m:
            return self.border(ws.HOUSE["inner"], ws.HOUSE["inner"], ws.HOUSE["inner"], ws.HOUSE["inner"], color)
        body = re.sub(r'\bid="\d+"', f'id="{self._next_id("borderFill")}"', m.group(0), count=1)
        body = re.sub(r"<hc:fillBrush>.*?</hc:fillBrush>|<hh:fillInfo>.*?</hh:fillInfo>|<hh:fillInfo/>", "", body, flags=re.S)
        if color and color != "none":
            body = body.replace("</hh:borderFill>", f'<hc:fillBrush><hc:winBrush faceColor="{color}" hatchColor="#999999" alpha="0"/></hc:fillBrush></hh:borderFill>')
        new_id = self._append("borderFills", body)
        self.cache[key] = new_id
        return new_id


class _Doc:
    """hwpx 하나 — 구역 XML·header·매니페스트를 열고, 바뀐 것만 다시 담는다(항목 순서·압축 방식 유지)."""

    def __init__(self, data: bytes):
        try:
            self.zin = zipfile.ZipFile(io.BytesIO(data))
            self.raw = data
        except zipfile.BadZipFile:
            raise EditError("hwpx 파일이 아니다(옛 hwp 는 기안기에서 한 번 저장하면 hwpx 가 된다).")
        if len(data) > MAX_FILE or sum(i.file_size for i in self.zin.infolist()) > MAX_UNZIPPED:
            raise EditError("문서가 너무 커서 이 도구로 고치지 않는다(상한 초과).")
        try:
            wf.check_zip(self.zin)
        except ValueError as e:
            raise EditError(str(e))
        names = self.zin.namelist()
        self.sec_names = sorted((n for n in names if _SEC.search(n)), key=lambda n: int(_SEC.search(n).group(1)))
        if not self.sec_names or "Contents/header.xml" not in names:
            raise EditError("한글 본문(section)·header 가 없는 파일이다.")
        self.secs = {n: self.zin.read(n).decode("utf-8") for n in self.sec_names}
        hdr0 = self.zin.read("Contents/header.xml").decode("utf-8")
        try:                                              # 쪽 넘김용으로 나눈 긴 글 칸은 도구에게 한 칸으로 보인다(저장 때 다시 나눔, webhwp_flow)
            from zzaimy.app import webhwp_flow as _fl
            self.secs = {n: _fl.unflow_xml(x, hdr0)[0] for n, x in self.secs.items()}
        except Exception:
            pass
        self._orig = dict(self.secs)
        self.hdr = _Hdr(hdr0)
        self._hdr0 = self.hdr.xml
        self.hpf_name = next((n for n in names if n.endswith("content.hpf")), None)
        self.hpf = self.zin.read(self.hpf_name).decode("utf-8") if self.hpf_name else None
        self._hpf0 = self.hpf
        self.added: dict[str, bytes] = {}
        self.ids = wf._Ids([self.hdr.xml, *self.secs.values()])

    def changed(self) -> bool:
        return self.secs != self._orig or self.hdr.xml != self._hdr0 or self.hpf != self._hpf0 or bool(self.added)

    def pack(self) -> bytes:
        repl = {n: x.encode("utf-8") for n, x in self.secs.items() if x != self._orig[n]}
        if self.hdr.xml != self._hdr0:
            repl["Contents/header.xml"] = self.hdr.xml.encode("utf-8")
        if self.hpf_name and self.hpf != self._hpf0:
            repl[self.hpf_name] = self.hpf.encode("utf-8")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for info in self.zin.infolist():
                body = repl.get(info.filename)
                z.writestr(_zcopy(info), body if body is not None else self.zin.read(info.filename),
                           compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
            for name, body in self.added.items():
                z.writestr(name, body, compress_type=zipfile.ZIP_STORED)
        out = buf.getvalue()
        if len(out) > MAX_FILE:
            raise EditError("고친 결과가 너무 커서 저장하지 않는다(상한 초과).")
        return out

    def refs(self) -> tuple[str, str]:
        return hf._default_refs(self.hdr.xml)


# ── 문단 찾기 ──
_P_TOK = re.compile(r"<hp:p\b[^>]*>|</hp:p>")
_FIELD = re.compile(r'<hp:fieldBegin\b[^>]*\bid="(\d+)"[^>]*type="CLICK_HERE"[^>]*\bname="([^"]*)"')


def _paras(xml: str) -> list[tuple[int, int, int]]:
    """문단 (시작, 끝, 깊이) — 깊이 0 이 본문 문단, 표 칸·머리말 안 문단은 1 이상."""
    out, stack = [], []
    for t in _P_TOK.finditer(xml):
        if t.group(0) == "</hp:p>":
            if stack:
                s = stack.pop()
                out.append((s, t.end(), len(stack)))
        elif not t.group(0).endswith("/>"):
            stack.append(t.start())
    return sorted(out)


class _PM:
    """re.Match 꼴의 문단 조각(group(0)·start·end)."""
    __slots__ = ("_x", "_s", "_e")

    def __init__(self, x: str, s: int, e: int):
        self._x, self._s, self._e = x, s, e

    def group(self, _=0) -> str:
        return self._x[self._s:self._e]

    def start(self) -> int:
        return self._s

    def end(self) -> int:
        return self._e


def _top_ps(xml: str) -> list:
    """xml 조각의 맨 바깥 문단만 — 칸 메모(주석) 속 문단은 짝을 세어 바깥 문단 안에 둔다. 「<hp:p.*?</hp:p>」 는 메모 속 첫 </hp:p> 에서 끊겨
    메모 안내 글이 칸 문단으로 보이고, 그 반쪽 문단을 바꾸면 파일이 깨졌다(12-05 51차 E: 운영기간 칸 set_paragraph 「웰폼드 아님」)."""
    return [_PM(xml, s, e) for s, e, d in _paras(xml) if d == 0]


def _container(xml: str, pos: int) -> tuple[int, int]:
    """pos 를 품은 가장 안쪽 subList(표 칸·머리말·각주) 범위 — 없으면 문서 전체."""
    best = (0, len(xml))
    starts = []
    for t in re.finditer(r"<hp:subList\b[^>]*>|</hp:subList>", xml):
        if t.group(0).startswith("</"):
            if starts:
                s = starts.pop()
                if s <= pos < t.end() and (t.end() - s) < (best[1] - best[0]):
                    best = (s, t.end())
        else:
            starts.append(t.start())
    return best


def _siblings(xml: str, at: int) -> tuple[tuple[int, int, int], list[tuple[int, int, int]]]:
    """at 을 품은 가장 안쪽 문단과, 같은 칸(본문) 같은 깊이에서 그 뒤에 오는 문단들."""
    ps = _paras(xml)
    mine = [p for p in ps if p[0] <= at < p[1]]
    if not mine:
        raise EditError("그 자리의 문단을 찾지 못했다.")
    me = max(mine, key=lambda p: p[2])
    box = _container(xml, at)
    return me, [p for p in ps if p[2] == me[2] and p[0] >= me[1] and box[0] <= p[0] < box[1]]


_GUIDE_BOX = re.compile(r"^\s*【\s*(작성\s*방법|작성\s*요령|작성\s*가이드|유의\s*사항|작성\s*예시)")


_CELL_GUIDE_END = re.compile(r"(?:기술|작성|기재|입력|서술|제시|요약)(?:하시오|하세요|할\s*것|함|바람)?\s*[.)]?\s*$")


def _strip_guide_lead(old: str, new) -> str | None:
    """칸의 작성 안내 글(「본 사업을 통해 … 추진목표를 요약 기술」)을 값 앞 머리말로 남긴 새 값이면 안내를 뺀 값 — 아니면 None.
    27B 가 안내를 지우지 않고 「본 사업을 통해 달성하고자 하는 추진배경 및 추진목표: 코어기업 …」 처럼 이어 붙였다(12-07 v4 4번, 요약본 5칸 중 4칸).
    안내 글로 보는 것은 칸 글 끝이 「기술·작성·기재…」 인 것만, 떼는 것은 「안내 앞부분: 값」 꼴로 쌍점 앞이 안내 첫머리와 같을 때만."""
    if not isinstance(new, str) or not old or len(old) < 12 or not _CELL_GUIDE_END.search(old.strip()):
        return None
    head, sep, rest = new.partition(":")
    if not sep or not rest.strip() or len(head) > len(old) + 5:
        return None
    sq = lambda s: re.sub(r"\s+", "", s)
    h, o = sq(head), sq(old)
    k = 0
    while k < min(len(h), len(o)) and h[k] == o[k]:
        k += 1
    return rest.strip() if k >= 10 and k >= 0.6 * len(h) else None


def _mask_memos(x: str) -> tuple[str, list[str]]:
    """칸 XML 의 메모(주석) 필드 덩어리 — 메모 시작 ctrl(속에 누름틀 든 subList 를 품음)과 그 끝 ctrl — 를 자리표(\\x00M<i>\\x00)로 바꾼다.
    (자리표 박은 XML, 덩어리 목록). 메모가 없으면 (x, [])."""
    if 'type="MEMO"' not in x:
        return x, []
    spans: list[tuple[int, int]] = []
    for m in re.finditer(r'<hp:ctrl><hp:fieldBegin\b[^>]*\btype="MEMO"[^>]*\bid="(\d+)"|<hp:ctrl><hp:fieldBegin\b[^>]*\bid="(\d+)"[^>]*\btype="MEMO"', x):
        mid = m.group(1) or m.group(2)
        depth, pos = 0, m.start() + len("<hp:ctrl>")
        for t in re.finditer(r"<hp:fieldBegin\b[^>]*?(/?)>|</hp:fieldBegin>", x[pos:]):
            if t.group(0).startswith("</"):
                depth -= 1
            elif not t.group(1):
                depth += 1
            if depth == 0:
                close = x.find("</hp:ctrl>", pos + t.end())
                if close < 0:
                    break
                spans.append((m.start(), close + len("</hp:ctrl>")))
                fe = re.search(rf'<hp:ctrl><hp:fieldEnd\b[^>]*beginIDRef="{mid}"[^>]*/></hp:ctrl>', x[close:])
                if fe:
                    spans.append((close + fe.start(), close + fe.end()))
                break
    if not spans:
        return x, []
    spans.sort()
    out, memos, last = [], [], 0
    for a, b in spans:
        if a < last:
            continue
        out.append(x[last:a])
        out.append(f"\x00M{len(memos)}\x00")
        memos.append(x[a:b])
        last = b
    out.append(x[last:])
    return "".join(out), memos

def _is_guide_para(seg: str) -> bool:
    """작성방법 상자(한 칸 표)를 든 문단 — 절 제목과 절 필드 사이에 놓인다(제목 → 안내 → 쓸 자리)."""
    return "<hp:tbl" in seg and bool(_GUIDE_BOX.match(_text(seg)))


def _shown(frag: str) -> str:
    """에이전트에게 보여 줄 칸 글 — 문단·줄 나눔 자리를 띄운다. 붙이면 「…정리한다.1. 대회 개요」 로 보여 띄어쓰기가 틀렸다고 여겼다(12-02 실사용 시험).
    값 판정(단위 칸 맞추기 등)은 그대로 _text."""
    return _text(re.sub(r"</hp:p>|<hp:lineBreak\s*/>|<hp:tab\b[^>]*/>", " ", frag))


def _strip_memos(frag: str) -> str:
    """메모(주석) 필드의 속 글을 뺀다 — 양식 작성자가 칸에 단 메모(「팀번호 기재 후 팀명 기재 ex) 우리사이팀」)는 본문에 보이지 않는데
    칸 글로 읽혀, 칸을 「코드온」 으로 바꿔도 안 바뀐 것처럼 보여 같은 쓰기를 되풀이했다(12-03 32차 E). 안쪽 필드가 겹쳐 있어 짝을 세어 자른다."""
    if 'type="MEMO"' not in frag:
        return frag
    out, pos = [], 0
    for m in re.finditer(r'<hp:fieldBegin\b[^>]*type="MEMO"[^>]*>', frag):
        if m.start() < pos:
            continue
        depth, k = 1, m.end()
        for t in re.finditer(r"<hp:fieldBegin\b[^>]*?(/?)>|</hp:fieldBegin>", frag[m.end():]):
            if t.group(0).startswith("</"):
                depth -= 1
            elif not t.group(1):
                depth += 1
            if depth == 0:
                k = m.end() + t.end()
                break
        else:
            continue
        out.append(frag[pos:m.start()])
        pos = k
    out.append(frag[pos:])
    return "".join(out)


def _text(frag: str) -> str:
    frag = _strip_memos(frag)
    frag = re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", frag, flags=re.S)
    t = re.sub(r"<[^>]+>", "", frag)
    return re.sub(r"\s+", " ", t.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&").replace("&quot;", '"')).strip()


def _unq(name: str) -> str:
    return name.replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def field_names(doc: _Doc) -> list[str]:
    return [x for x in (_unq(m.group(2)) for n in doc.sec_names for m in _FIELD.finditer(doc.secs[n])) if not x.startswith("문단:")]


def match_field(names: list[str], name: str, ok=lambda n: True) -> tuple[str | None, list[str]]:
    """에이전트가 쓴 필드 이름 → (하나로 맞은 실제 이름 또는 None, 후보들). 접두사(칸:·절:·입력:·표n:)·띄어쓰기·따옴표 갈래(’‘'`)는
    같은 것으로 보고, 그래도 없으면 기간 괄호(「(’26~’27년)」)를 뺀 이름으로 — 「('26~'27년)」·괄호를 빼고 적어 필드를 못 찾았다(12-22 v4 요청 25)."""
    if name in names:
        return name, [name]
    key = lambda n: re.sub(r"[’‘`´]", "'", re.sub(r"\s+", "", re.sub(r"^(칸|절|입력|표\d+):", "", n)))
    hits = [n for n in names if key(n) == key(name) and ok(n)]
    if hits:
        return (hits[0] if len(hits) == 1 else None), hits
    loose = lambda n: re.sub(r"\([^()]*\d[^()]*년[^()]*\)", "", key(n))
    hits = [n for n in names if loose(n) == loose(name) and loose(n) != key(n) and ok(n)]
    if hits:
        return (hits[0] if len(hits) == 1 else None), hits
    # 「(2) 1단계('26~'27) 세부 추진계획#9」 ← 실제 「(2) 1단계(’26~’27년) …」: 연도 뒤 「년」 만 빠진 이름 — 못 찾아 표 지도가
    # 「표가 없다」 로 답하고 에이전트가 이미 있는 표를 한 번 더 넣었다(12-23 v4 재회차 요청 25)
    yr = lambda n: re.sub(r"(?<=\d)년", "", key(n))
    hits = [n for n in names if yr(n) == yr(name) and ok(n)]
    return (hits[0] if len(hits) == 1 else None), hits


def _resolve_field(doc: _Doc, name: str) -> str:
    """에이전트가 쓴 필드 이름 → 실제 이름(접두사·띄어쓰기·따옴표가 달라도 하나로 맞으면)."""
    hit, hits = match_field(field_names(doc), name)
    if hit:
        return hit
    raise EditError(f"필드 「{name}」 이 없다" + (f"(비슷한 것이 여럿: {', '.join(hits[:5])})" if hits else "") + " — hwp_fields 의 이름을 쓴다.")


def _find_field(doc: _Doc, name: str) -> tuple[str, int]:
    name = _resolve_field(doc, name)
    for n in doc.sec_names:
        for m in _FIELD.finditer(doc.secs[n]):
            if _unq(m.group(2)) == name:
                return n, m.start()
    raise EditError(f"필드 「{name}」 이 없다.")


def _find_text(doc: _Doc, text: str) -> tuple[str, int, int]:
    """글이 든 가장 안쪽 문단 (구역, 시작, 끝) — 본문 문단을 먼저, 없으면 표 칸 안."""
    want = re.sub(r"\s+", " ", str(text or "")).strip()
    if not want:
        raise EditError("찾을 글(after_text·text)이 비었다.")
    best = None
    for n in doc.sec_names:
        xml = doc.secs[n]
        for s, e, d in _paras(xml):
            seg = xml[s:e]
            if re.search(r"<hp:p\b", seg[1:]):                # 안쪽 문단이 있는 문단(표 문단)은 건너뛴다
                continue
            if want in _text(seg) and (best is None or d < best[3]):
                best = (n, s, e, d)
        if best and best[3] == 0:
            break
    if not best:
        if re.search(r"\[그림\b|\[image|\[표\b", want):
            # 요청 글의 「[그림 …]」 표시는 담당자가 붙인 자리 이름이지 문서에 든 글이 아니다(11-13 5차 3단계)
            raise EditError(f"「{want[:30]}」 은 요청 글의 그림 자리 표시라 문서에 없다 — 그림이 들어갈 자리를 at.field(절·칸 필드 이름)나 "
                            "그 자리 바로 앞 본문 글(after_text)로 준다.")
        raise EditError(f"「{want[:30]}」 이 든 문단을 찾지 못했다.")
    return best[0], best[1], best[2]


def _section_span(doc: _Doc, field: str) -> tuple[str, int, int]:
    """절 필드의 범위 — 필드 문단부터, 같은 칸의 뒤 문단 가운데 다음 절 제목(다음 절 필드 문단의 바로 앞) 전까지."""
    n, at = _find_field(doc, field)
    xml = doc.secs[n]
    me, sibs = _siblings(xml, at)
    end = me[1]
    for i, p in enumerate(sibs):
        seg = xml[p[0]:p[1]]
        # 다음 절 제목 — 다음 절 필드 문단 앞의 작성방법 상자들을 건너뛴 바로 앞 문단(제목 → 안내 → 쓸 자리)
        k = i + 1
        while k < len(sibs) and _is_guide_para(xml[sibs[k][0]:sibs[k][1]]):
            k += 1
        nxt = xml[sibs[k][0]:sibs[k][1]] if k < len(sibs) else ""
        if re.search(r'name="절:', seg) or re.search(r'name="절:', nxt):
            break
        end = p[1]
    return n, me[0], end


def _heading_span(doc: _Doc, field: str) -> tuple[str, int, int] | None:
    """절 필드 바로 앞 제목 문단(작성방법 상자는 건너뜀) — 같은 칸 같은 깊이에서 필드 문단 앞의 가장 가까운 문단. 없으면 None."""
    try:
        n, at = _find_field(doc, field)
    except EditError:
        return None
    xml = doc.secs[n]
    ps = _paras(xml)
    mine = [p for p in ps if p[0] <= at < p[1]]
    if not mine:
        return None
    me = max(mine, key=lambda p: p[2])
    box = _container(xml, at)
    before = [p for p in ps if p[2] == me[2] and p[1] <= me[0] and box[0] <= p[0] < box[1]]
    for p in reversed(before[-6:]):
        seg = xml[p[0]:p[1]]
        if _is_guide_para(seg) or not _text(seg).strip():
            continue
        return n, p[0], p[1]
    return None


def _anchor(doc: _Doc, at: dict | None) -> tuple[str, int, int]:
    """넣을 자리 (구역, 위치, 쓸 폭 HWPUNIT). at = {field, where: start|end} | {after_text} | {} (문서 끝)."""
    at = at if isinstance(at, dict) else {}
    if at.get("table") not in (None, ""):
        # 표 하나를 기준으로 — 그 표가 든 문단 앞(before)·뒤(after). 「요약본 표 자리에 그림」 처럼 표를 짚어 넣을 때(11-13 6차)
        n, ps, pe = _table_para_span(doc, at["table"])
        pos = ps if str(at.get("where") or "after") in ("before", "replace") else pe
        return n, pos, _width_at(doc.secs[n], max(ps - 1, 0))
    if at.get("field"):
        if str(at.get("where") or "start") == "end":
            n, _s, e = _section_span(doc, str(at["field"]))
        else:
            n, pos = _find_field(doc, str(at["field"]))
            me, _ = _siblings(doc.secs[n], pos)
            e = me[1]
        return n, e, _width_at(doc.secs[n], e - 1)
    if at.get("after_text"):
        n, _s, e = _find_text(doc, str(at["after_text"]))
        return n, e, _width_at(doc.secs[n], e - 1)
    n = doc.sec_names[-1]
    xml = doc.secs[n]
    return n, xml.rfind("</hs:sec>"), hf._text_width_hu(doc.secs[doc.sec_names[0]])


def _table_para_span(doc: _Doc, no) -> tuple[str, int, int]:
    """표 번호 → (구역, 그 표를 품은 문단 시작, 끝)."""
    t = _pick_table(doc, no)
    xml = doc.secs[t["sec"]]
    ps = xml.rfind("<hp:p ", 0, t["s"])
    pe = xml.find("</hp:p>", t["e"])
    if ps < 0 or pe < 0:
        raise EditError(f"표{t['no']}의 자리를 찾지 못했다.")
    return t["sec"], ps, pe + len("</hp:p>")


def _width_at(xml: str, at: int) -> int:
    """그 자리의 쓸 폭 — 표 칸 안이면 칸 폭, 아니면 본문 폭."""
    tc = xml.rfind("<hp:tc", 0, at)
    end = xml.rfind("</hp:tc>", 0, at)
    if tc != -1 and end < tc:
        m = re.search(r'<hp:cellSz width="(\d+)"', xml[tc:xml.find("</hp:tc>", at) + 8])
        if m:
            return max(int(m.group(1)) - 1200, 3000)
    first = re.search(r"<hp:pagePr\b.*?</hp:pagePr>", xml, re.S)
    return hf._text_width_hu(first.group(0)) if first else 42520


def _strip_ls(p: str) -> str:
    """한 문단(표를 품은 문단 포함)의 자기 줄 배치 캐시만 지운다 — 안쪽 문단의 것은 그대로."""
    inner_end = p.rfind("</hp:p>", 0, len(p) - len("</hp:p>"))
    tail_from = max(inner_end + 7 if inner_end != -1 else 0, p.rfind("</hp:tbl>") + 9 if "</hp:tbl>" in p else 0)
    tail = p[tail_from:]
    return p[:tail_from] + wf._LINESEG.sub("", tail)


# ── 표 ──
class _Table:
    """표 하나의 격자 모델 — 칸(행·열·합침)과 열 폭·행 높이. 바꾼 뒤 to_xml 로 XML 을 다시 만든다."""

    def __init__(self, xml: str):
        self.xml = xml
        first_tr = xml.find("<hp:tr")
        self.head = xml[:first_tr]
        self.tail = xml[xml.rfind("</hp:tr>") + len("</hp:tr>"):]
        self.cells: list[dict] = []
        for m in ws._TC.finditer(xml):
            x = m.group(0)
            a = re.search(r'<hp:cellAddr colAddr="(\d+)" rowAddr="(\d+)"', x)
            sp = re.search(r'<hp:cellSpan colSpan="(\d+)" rowSpan="(\d+)"', x)
            sz = re.search(r'<hp:cellSz width="(\d+)" height="(\d+)"', x)
            if not a:
                continue
            self.cells.append({"r": int(a.group(2)), "c": int(a.group(1)), "cs": int(sp.group(1)) if sp else 1,
                               "rs": int(sp.group(2)) if sp else 1, "w": int(sz.group(1)) if sz else 0,
                               "h": int(sz.group(2)) if sz else hs.MIN_ROW_HEIGHT, "xml": x})
        if not self.cells:
            raise EditError("칸이 없는 표다.")
        self.nr = max(c["r"] + c["rs"] for c in self.cells)
        self.nc = max(c["c"] + c["cs"] for c in self.cells)
        tw = re.search(r'<hp:sz width="(\d+)"', self.head)
        self.total_w = int(tw.group(1)) if tw else sum(c["w"] for c in self.cells if c["r"] == 0)
        self.col_w = self._solve([(c["c"], c["cs"], c["w"]) for c in self.cells], self.nc, self.total_w)
        self.row_h = self._solve([(c["r"], c["rs"], c["h"]) for c in self.cells], self.nr, None, hs.MIN_ROW_HEIGHT)

    @staticmethod
    def _solve(spans, n, total, floor=600):
        """칸 폭(합친 칸 포함)에서 열마다 폭을 푼다 — 한 칸짜리를 먼저, 합친 칸은 모르는 열이 하나 남을 때."""
        val: list[int | None] = [None] * n
        for i, k, w in spans:
            if k == 1 and val[i] is None:
                val[i] = w
        for _ in range(n):
            for i, k, w in spans:
                unknown = [j for j in range(i, i + k) if val[j] is None]
                if len(unknown) == 1:
                    val[unknown[0]] = max(w - sum(val[j] or 0 for j in range(i, i + k) if j != unknown[0]), floor)
        rest = [j for j in range(n) if val[j] is None]
        if rest:
            known = sum(v for v in val if v)
            share = max(((total or 0) - known) // len(rest), floor) if total else floor
            for j in rest:
                val[j] = share
        return [int(v) for v in val]

    def covering(self, r: int, c: int) -> dict | None:
        return next((x for x in self.cells if x["r"] <= r < x["r"] + x["rs"] and x["c"] <= c < x["c"] + x["cs"]), None)

    def _check_rc(self, r: int, c: int | None = None) -> None:
        if not 0 <= r < self.nr or (c is not None and not 0 <= c < self.nc):
            raise EditError(f"표는 {self.nr}행×{self.nc}열이다 — 행·열 번호는 1부터 그 안에서.")

    def new_cell(self, like: dict, text: str = "", ids=None, ink=None) -> dict:
        """like 칸의 모양(테두리·문단·글자·세로 정렬)을 따른 빈 칸. ink 를 주면 글이 든 칸의 글자 모양을 검정·바른 꼴로(set_text 와 같게)."""
        x = like["xml"]
        tc_open = re.match(r"<hp:tc\b[^>]*>", x).group(0)
        sub_open = re.search(r"<hp:subList\b[^>]*>", x).group(0)
        p_open = re.search(r"<hp:p\b[^>]*>", x)
        pp = re.search(r'paraPrIDRef="(\d+)"', p_open.group(0)).group(1) if p_open else "0"
        cp = re.search(r'charPrIDRef="(\d+)"', x)
        cp = cp.group(1) if cp else "0"
        if ink and str(text or "").strip():
            cp = ink(cp)
        margin = re.search(r"<hp:cellMargin\b[^>]*/>", x)
        body = "".join(hf.paragraph_xml(ln, pp, cp).replace('<hp:p id="0"', f'<hp:p id="{ids.new() if ids else "0"}"', 1)
                       for ln in (hf.split_lines(text) if text else [""]))
        tc_open = re.sub(r'\bname="[^"]*"', 'name=""', tc_open, count=1)
        xml = (f"{tc_open}{sub_open}{body}</hp:subList>"
               f'<hp:cellAddr colAddr="0" rowAddr="0"/><hp:cellSpan colSpan="1" rowSpan="1"/>'
               f'<hp:cellSz width="0" height="0"/>{margin.group(0) if margin else ""}</hp:tc>')
        return {"r": 0, "c": 0, "cs": 1, "rs": 1, "w": 0, "h": 0, "xml": xml}

    # 행·열
    def insert_rows(self, r: int, count: int, below: bool, ids) -> None:
        if self.nr + count > MAX_ROWS or (self.nr + count) * self.nc > MAX_CELLS:
            raise EditError(f"표가 너무 커진다(행 {MAX_ROWS}·칸 {MAX_CELLS} 상한) — 표를 나누어 넣는다.")
        self._check_rc(r)
        # 머리줄(첫 행) 아래에 넣으면 모양은 본문 행(둘째 행)을 따른다 — 새 행이 머리줄 음영·굵게를 물려받지 않게
        src = 1 if r == 0 and below and self.nr > 1 else r
        ref_row = [(c, self.covering(r, c)) for c in range(self.nc)]
        look = {c: self.covering(src, c) for c in range(self.nc)}
        new = r + 1 if below else r
        for x in self.cells:
            if x["r"] >= new:
                x["r"] += count
            elif x["r"] < new < x["r"] + x["rs"]:
                x["rs"] += count                             # 위아래로 합친 칸이 새 행을 지나가면 그 칸을 늘린다
        for k in range(count):
            c = 0
            while c < self.nc:
                ref = dict(ref_row)[c]
                if ref is None:
                    c += 1
                    continue
                if ref["r"] <= new + k < ref["r"] + ref["rs"]:      # 위아래로 합친 칸이 이미 새 행을 덮는다
                    c = ref["c"] + ref["cs"]
                    continue
                cell = self.new_cell(look.get(c) or ref, ids=ids)
                cell.update(r=new + k, c=c, cs=max(1, min(ref["cs"] - (c - ref["c"]), self.nc - c)))
                self.cells.append(cell)
                c += cell["cs"]
        self.row_h[new:new] = [self.row_h[r]] * count
        self.nr += count

    def delete_rows(self, r: int, count: int) -> None:
        self._check_rc(r)
        count = min(count, self.nr - r)
        if count >= self.nr:
            raise EditError("표의 모든 행을 지울 수는 없다 — 표를 통째로 지우려면 op: delete_table 을 쓴다(서식 표는 지우지 않는다).")
        for _ in range(count):
            keep = []
            for x in self.cells:
                if x["r"] == r:
                    if x["rs"] > 1:
                        x["rs"] -= 1                          # 합친 칸은 남은 행으로 줄인다(글은 그대로)
                        keep.append(x)
                elif x["r"] < r < x["r"] + x["rs"]:
                    x["rs"] -= 1
                    keep.append(x)
                else:
                    if x["r"] > r:
                        x["r"] -= 1
                    keep.append(x)
            self.cells = keep
            self.row_h.pop(r)
            self.nr -= 1

    def insert_cols(self, c: int, count: int, right: bool, ids) -> None:
        if self.nc + count > MAX_COLS or self.nr * (self.nc + count) > MAX_CELLS:
            raise EditError(f"표가 너무 넓어진다(열 {MAX_COLS}·칸 {MAX_CELLS} 상한).")
        self._check_rc(0, c)
        ref_col = {r: self.covering(r, c) for r in range(self.nr)}
        new = c + 1 if right else c
        for x in self.cells:
            if x["c"] >= new:
                x["c"] += count
            elif x["c"] < new < x["c"] + x["cs"]:
                x["cs"] += count
        for k in range(count):
            r = 0
            while r < self.nr:
                ref = ref_col[r]
                if ref is None:
                    r += 1
                    continue
                if ref["c"] <= new + k < ref["c"] + ref["cs"]:
                    r = ref["r"] + ref["rs"]
                    continue
                cell = self.new_cell(ref, ids=ids)
                cell.update(r=r, c=new + k, rs=max(1, min(ref["rs"] - (r - ref["r"]), self.nr - r)))
                self.cells.append(cell)
                r += cell["rs"]
        self.col_w[new:new] = [self.col_w[c]] * count
        self.nc += count
        self._fit_width()

    def delete_cols(self, c: int, count: int) -> None:
        self._check_rc(0, c)
        count = min(count, self.nc - c)
        if count >= self.nc:
            raise EditError("표의 모든 열을 지울 수는 없다.")
        for _ in range(count):
            keep = []
            for x in self.cells:
                if x["c"] == c:
                    if x["cs"] > 1:
                        x["cs"] -= 1
                        keep.append(x)
                elif x["c"] < c < x["c"] + x["cs"]:
                    x["cs"] -= 1
                    keep.append(x)
                else:
                    if x["c"] > c:
                        x["c"] -= 1
                    keep.append(x)
            self.cells = keep
            self.col_w.pop(c)
            self.nc -= 1
        self._fit_width()

    def _fit_width(self) -> None:
        """열을 넣거나 지워도 표 전체 폭은 그대로(본문 폭을 넘지 않게) — 열 폭을 비율대로 맞춘다."""
        s = sum(self.col_w) or 1
        self.col_w = [max(int(self.total_w * w / s), 600) for w in self.col_w]

    def set_widths(self, ratios: list[float]) -> None:
        try:
            ratios = [float(x) for x in ratios] if isinstance(ratios, (list, tuple)) else []
        except (TypeError, ValueError):
            ratios = []
        if len(ratios) != self.nc or any(x <= 0 or x != x or x == float("inf") for x in ratios):
            raise EditError(f"열 폭 비율은 열 수({self.nc})만큼의 양수다.")
        s = sum(float(x) for x in ratios)
        self.col_w = [max(int(self.total_w * float(x) / s), 600) for x in ratios]

    def autofit_narrow(self, cols: set[int] | None = None, char_hu: int = 950, pad: int = 1300, size: dict | None = None) -> bool:
        """값을 넣은 열(cols) 가운데 가장 긴 낱말이 칸 안 폭에 안 들어가 낱말 가운데서 줄이 바뀌는 열만 넓힌다 — 바꿨으면 True.
        서식 표의 열 폭은 견본 글에 맞춰져 있어 실제 값(「기계공학」「(10111476)」)을 넣으면 한두 글자씩 접혀 세로로 늘어졌다(11-13 4차 3-2 교원 표).
        넓히는 몫은 다른 열의 남는 폭(그 열의 가장 긴 낱말이 들어갈 폭을 넘는 만큼)에서만 덜어 온다 — 어느 열도 제 낱말보다 좁아지지 않고, 표 전체 폭과
        값을 넣지 않은 표는 그대로다.
        size(글자 모양 id → 글자 높이 HWPUNIT)를 주면 칸마다 실제 글자 크기·칸 안 여백으로 잰다 — 9.5pt 어림으로 재던 때는 11pt 칸의 「참여교수」 가
        들어간다고 보고 그 열을 낱말 폭까지 줄여 「참여교/수」 로 접히고 표가 쪽을 넘었다(11-14 9차)."""
        need = [0] * self.nc                                 # 열마다 끊으면 안 되는 가장 긴 낱말이 들어갈 폭(머리줄 포함, 한 칸짜리 칸만)
        tok = [0.0] * self.nc
        for x in self.cells:
            if x["cs"] == 1 and "<hp:tbl" not in x["xml"]:
                t = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", x["xml"], flags=re.S))
                longest = max((min(hf._vis_len(w_), 12.0) for w_ in re.split(r"\s+", t) if w_), default=0.0)
                if not longest:
                    continue
                tok[x["c"]] = max(tok[x["c"]], longest)
                if size:
                    hs_ = [size.get(cp, 0) for cp in re.findall(r'charPrIDRef="(\d+)"', x["xml"])]
                    h = max([v for v in hs_ if v] or [1000])
                    mg = re.search(r'<hp:cellMargin\b[^>]*\bleft="(\d+)"[^>]*\bright="(\d+)"', x["xml"])
                    side = (int(mg.group(1)) + int(mg.group(2))) if mg else 1020
                    need[x["c"]] = max(need[x["c"]], int(longest * h + side + 300))
                else:
                    need[x["c"]] = max(need[x["c"]], int(longest * char_hu + pad))
        grow = {c: need[c] - w for c, w in enumerate(self.col_w)
                if (cols is None or c in cols) and tok[c] >= 3 and need[c] > w + 0.3 * char_hu}
        if not grow:
            return False
        spare = {c: w - max(need[c], 1200) for c, w in enumerate(self.col_w) if c not in grow and w > max(need[c], 1200)}
        have = sum(spare.values())
        want = sum(grow.values())
        if have <= 0:
            return False
        take = min(have, want)
        ws = list(self.col_w)
        for c, g in grow.items():
            ws[c] += int(take * g / want)
        for c, sp in spare.items():
            ws[c] -= int(take * sp / have)
        self.col_w = ws
        return True

    # 칸
    def set_text(self, r: int, c: int, text: str, ids, ink=None) -> None:
        """칸 글 바꾸기. ink(글자 모양 id → id)를 주면 넣는 값의 글자 모양을 그것으로 — 견본 글의 파랑·빨강을 물려받지 않게(char_black)."""
        self._check_rc(r, c)
        # 모델이 줄바꿈을 글자 「\n」 으로 두 번 감싸 보내면 칸에 「…지속\n· 코어기업…」 이 그대로 찍혔다(12-28 v4 1228 요청 25) — 칸 줄바꿈으로
        text = str(text).replace("\\r\\n", "\n").replace("\\n", "\n") if "\\n" in str(text) else text
        cell = self.covering(r, c)
        x, memos = _mask_memos(cell["xml"])
        if memos:
            # 칸에 단 메모(주석)는 통째로 비켜 두고 칸 글만 바꾼 뒤 그대로 돌려 놓는다 — 메모 속 누름틀을 칸 누름틀로 알고 메모 안쪽부터
            # 칸 끝까지 잘라 바꿔 XML 이 깨졌다(12-07 캡스톤 표지 「과 제 명」: 고친 파일 점검 실패로 표지 칸을 하나도 못 채움)
            cell["xml"] = x
            self.set_text(r, c, text, ids, ink)
            y = cell["xml"]
            keep = "".join(memos)
            if not all(f"\x00M{i}\x00" in y for i in range(len(memos))):
                ro = re.search(r"<hp:run\b[^>]*>", y)
                y = (y[:ro.end()] + keep + y[ro.end():]) if ro else y
                for i in range(len(memos)):
                    y = y.replace(f"\x00M{i}\x00", "")
            else:
                for i, m_ in enumerate(memos):
                    y = y.replace(f"\x00M{i}\x00", m_)
            cell["xml"] = y
            return
        fb = re.search(r'<hp:fieldBegin\b[^>]*\bid="(\d+)"', x)
        if fb:                                               # 칸에 누름틀이 있으면 그 안에 — 필드 이름은 그대로 둔다
            end = re.search(rf'<hp:ctrl><hp:fieldEnd\b[^>]*beginIDRef="{fb.group(1)}"[^>]*/></hp:ctrl>', x)
            open_end = x.find("</hp:ctrl>", fb.end()) + len("</hp:ctrl>")
            if end and open_end <= end.start():
                vx = "<hp:t>" + "<hp:lineBreak/>".join(escape(t) for t in str(text).replace("\r", "").split("\n")) + "</hp:t>"
                x = x[:open_end] + vx + x[end.start():]
                # 값을 넣은 누름틀은 채운 상태로 — dirty="0" 그대로면 편집기가 안내문을 값 앞에 띄웠다(12-29 v4 1230 요청 34)
                bo = re.compile(r"<hp:fieldBegin\b[^>]*>").match(x, fb.start())
                if bo:
                    x = x[:bo.start()] + wf.mark_filled(bo.group(0), text) + x[bo.end():]
                if ink and str(text).strip():
                    ro = x.rfind("<hp:run", 0, fb.start())
                    if ro >= 0:
                        x = x[:ro] + re.sub(r'(\bcharPrIDRef=")(\d+)', lambda q: q.group(1) + ink(q.group(2)), x[ro:fb.start()], count=1) + x[fb.start():]
                cell["xml"] = wf.strip_lineseg_in(x, lambda p: "fieldBegin" in p)
                return
        sub = re.search(r"(<hp:subList\b[^>]*>)(.*)(</hp:subList>)", x, re.S)
        p_open = re.search(r"<hp:p\b[^>]*>", sub.group(2))
        pp = re.search(r'paraPrIDRef="(\d+)"', p_open.group(0)).group(1) if p_open else "0"
        cp = re.search(r'charPrIDRef="(\d+)"', sub.group(2))
        cp = cp.group(1) if cp else "0"
        if ink and str(text).strip():
            cp = ink(cp)
        body = "".join(hf.paragraph_xml(ln, pp, cp).replace('<hp:p id="0"', f'<hp:p id="{ids.new()}"', 1)
                       for ln in (hf.split_lines(str(text)) or [""]))
        cell["xml"] = x[:sub.start(2)] + body + x[sub.end(2):]

    def rebuild(self, head_rows: int, values: list, merge_cols, ids, ink=None) -> int:
        """머리줄(head_rows 행)과 칸 모양은 두고 본문 행을 values 로 다시 짠다 — 고정된 묶음 틀(과제마다 프로그램 2칸) 양식 표에
        자료의 묶음 수가 달라 행을 끼워 맞추다 걸음이 다 떨어지고 새 표를 붙이던 것(12-11 v4 10회차 요청 41·42).
        merge_cols(0부터): 차례대로 위 열의 묶음 안에서 같은 값이 이어지면 세로로 합친다. 합친 수를 돌려준다."""
        H = max(1, min(int(head_rows), self.nr - 1))
        nc = self.nc
        # 열 수보다 긴 행은 자르지 않고 돌려보낸다 — 자료 표는 「참여학과명」 을 두 열(단과대학·학과)로 나눴는데 서식은 한 열이라
        # 10값 행을 9열에 넣으며 끝 열을 잘라 모든 값이 한 칸씩 밀렸다(12-25 v4 1225 요청 5: 학과 이름이 「학과 정원」 열에)
        long_ = [i + 1 for i, r in enumerate(values) if isinstance(r, list) and len(r) > nc
                 and any(str(v if v is not None else "").strip() for v in r[nc:])]
        if long_:
            heads_ = [(_col_head(self, H, c) or "?").split(" › ")[-1] for c in range(nc)]
            raise EditError(f"표는 {nc}열인데 값 행 {len(long_)}개({', '.join(map(str, long_[:5]))}번째)가 그보다 길다 — 다시 짜지 않았다(표는 그대로). "
                            f"서식 열: {' | '.join(heads_)}. 자료 표가 한 열을 둘로 나눴으면(예: 단과대학·학과) 서식의 한 열에 맞게 합치거나 "
                            "서식에 없는 열 값은 빼고, 행마다 서식 열 수만큼 다시 준다.")
        rows = [[str(v if v is not None else "") for v in (r if isinstance(r, list) else [r])][:nc] for r in values]
        rows, hsp = self._fit_layout(H, rows)
        rows = [r + [""] * (nc - len(r)) for r in rows]
        if not rows:
            raise EditError("rebuild 는 values(본문 행 목록)를 준다.")
        if H + len(rows) > MAX_ROWS or (H + len(rows)) * nc > MAX_CELLS:
            raise EditError(f"표가 너무 커진다(행 {MAX_ROWS}·칸 {MAX_CELLS} 상한) — 표를 나누어 넣는다.")
        # 「〃」(위와 같음) 칸 — 위 값으로 채우고 그 구간을 세로로 합친다. 글자로 남겨 42칸을 지우느라 7분 넘게 썼다(12-22 v4 요청 16)
        dittos = {(i, c) for i, r in enumerate(rows) for c in range(nc) if i and r[c].strip() in ("〃", "″")}
        for i, c in sorted(dittos):
            rows[i][c] = rows[i - 1][c]
        look = {c: self.covering(H, c) for c in range(nc)}           # 첫 본문 행의 칸 모양
        body_h = self.row_h[H] if H < len(self.row_h) else hs.MIN_ROW_HEIGHT
        # 묶음 — 열마다 [시작 행, 끝 행] 구간. 앞 열의 구간 경계를 넘지 않는다
        spans: list[tuple[int, int, int]] = []
        starts = {0}                                            # 묶음이 새로 시작하는 행 — 앞 열에서 나뉜 곳은 뒤 열도 나뉜다
        for c in merge_cols:
            if not 0 <= c < nc:
                continue
            runs, i = set(), 0
            while i < len(rows):
                j = i + 1
                # 같은 값이 이어지거나, 빈 칸인데 그 행 뒤 이름 열(하위 항목)이 차 있으면 위 칸의 묶음이 이어진다 — 모델이 묶음 이름을 첫 행에만
                # 쓰고 아래는 비워 「세로 합침 0곳」 이 되어 영역·과제 열이 빈 칸으로 흩어졌다(12-25 v4 1224b 요청 40).
                # 뒤 열에 이름 글(수치·소계·합계가 아닌 글)이 없는 행(이름을 되풀이한 소계·합계 행)은 끊는다. 과제 예산처럼 수치 열이
                # 이름 열 사이에 끼어도(과제 명칭 | 예산 | 프로그램 명칭) 뒤의 프로그램 이름으로 하위 항목을 본다(요청 41 산출내역 표)
                def child(r_, c=c):
                    return any(t and not re.fullmatch(r"[\d,.\s%()\-−~×x*/=+백천만억원명개회]*", t) and not _TOTAL_ROW.match(t)
                               for t in (r_[x].strip() for x in range(c + 1, nc)))
                while (j < len(rows) and j not in starts and rows[i][c].strip()
                       and (rows[j][c] == rows[i][c] and (child(rows[j]) or not child(rows[i]))
                            or (not rows[j][c].strip() and child(rows[j])))):
                    j += 1
                if j - i > 1:
                    spans.append((c, i, j - 1))
                runs.add(i)
                i = j
            starts |= runs
        in_span = {(i, c) for c, a, b in spans for i in range(a, b + 1)}
        for c in sorted({c for _, c in dittos}):
            i = 0
            while i < len(rows):
                j = i
                while (j + 1, c) in dittos and (j + 1, c) not in in_span:
                    j += 1
                if j > i and (i, c) not in in_span:
                    spans.append((c, i, j))
                i = j + 1
        covered = {(i, c) for c, a, b in spans for i in range(a + 1, b + 1)}
        keep = []
        for x in self.cells:
            if x["r"] < H:
                x["rs"] = min(x["rs"], H - x["r"])
                keep.append(x)
        for i, r in enumerate(rows):
            for c in range(nc):
                like = look.get(c) or next(x for x in self.cells if x["r"] >= H)
                # 견본 칸(파랑·기울임 예시 글)의 글자 모양을 값이 물려받지 않게 — 다시 짠 표 값 234곳이 「서식 규격 밖 글자」 로 남아
                # 에이전트가 문서 전체 글꼴을 바꿨다(12-30 v4 1231 요청 40)
                cell = self.new_cell(like, "" if (i, c) in covered else r[c], ids=ids, ink=ink)
                cell.update(r=H + i, c=c, cs=1, rs=1)
                keep.append(cell)
        self.cells = keep
        self.row_h = self.row_h[:H] + [body_h] * len(rows)
        self.nr = H + len(rows)
        for c, a, b in spans:
            self.merge(H + a, c, H + b, c)
        for i, c, cs in hsp:
            try:
                self.merge(H + i, c, H + i, c + cs - 1)
            except EditError:
                pass                                        # 세로 묶음과 겹치면 세로 묶음을 둔다
        # 소계·합계 행 — 첫 칸에 「… 소계」「합계」 를 쓰고 바로 뒤 칸들을 비웠으면 첫 값 칸 앞까지 가로로 합친다. 모델이 다시 짠 뒤
        # 행 번호를 한 줄씩 어긋나게 짚어 merge 가 세로 묶음에 걸려 실패하고 소계 행이 칸마다 흩어진 채 남았다(12-28 v4 1229 요청 40·41)
        hs_rows = {i for i, _c, _cs in hsp}
        for i, r in enumerate(rows):
            if i in hs_rows or not re.search(r"(?:소\s*계|합\s*계|총\s*계)\s*$|^\s*계\s*$", r[0] or ""):
                continue
            k = 1
            while k < nc and not r[k].strip():
                k += 1
            if k < 2 or k >= nc or any((i, c) in in_span for c in range(k)):
                continue
            try:
                self.merge(H + i, 0, H + i, k - 1)
            except EditError:
                pass
        return len(spans)

    def _fit_layout(self, H: int, rows: list[list[str]]) -> tuple[list[list[str]], list[tuple[int, int, int]]]:
        """값 행을 표 칸에 맞춘다 — (칸 열 수로 편 행, 가로로 합칠 [(행, 첫 열, 칸 수)]).
        서식 머리 맨 아래 칸이 여러 열을 합친 표(「지표명」 이 4열)에 모델이 머리 열 수대로 값을 주면 값이 칸 열마다 하나씩 들어가
        단위·기준값이 「지표명」 아래로 밀렸고, 서식의 「기준값 및 목표값 설정 근거 | 내용」(3칸+10칸) 행이 13칸으로 쪼개져
        긴 내용이 한 칸 폭에 세로로 접혔다(12-26 v4 1225 요청 32 핵심성과지표 표). 머리 열 수만큼 준 행은 머리 칸 폭대로 펴고,
        서식 본문에 같은 이름으로 시작하는 행이 있으면 그 행의 칸 모양대로 넣는다. 길이가 어느 쪽에도 맞지 않으면 돌려보낸다."""
        nc = self.nc
        leaf, seen = [], set()
        for c in range(nc):
            cv = self.covering(H - 1, c)
            key = (cv["r"], cv["c"]) if cv else (H - 1, c)
            if key in seen:
                continue
            seen.add(key)
            leaf.append((c, max(1, cv["c"] + cv["cs"] - c) if cv else 1,
                         _shown(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv["xml"], flags=re.S)).strip() if cv else ""))
        norm = lambda t: re.sub(r"[\s·.,:()（）\[\]]", "", t or "")
        form, names_ = {}, {}
        for r_ in sorted({x["r"] for x in self.cells if x["r"] >= H}):
            cs_ = sorted((x for x in self.cells if x["r"] == r_), key=lambda x: x["c"])
            if cs_ and cs_[0]["c"] == 0 and len(cs_) < len(leaf):
                t_ = _shown(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cs_[0]["xml"], flags=re.S)).strip()
                if len(norm(t_)) >= 2:
                    form.setdefault(norm(t_), [(x["c"], x["cs"]) for x in cs_])
                    names_.setdefault(norm(t_), t_)
        out, hsp, bad = [], [], []
        for i, r in enumerate(rows):
            ne = [v for v in r if v.strip()]
            fr = form.get(norm(r[0])) if r else None
            if (fr and len(r) == nc and len(fr) < len(leaf)
                    and all(not r[x].strip() or norm(r[x]) == norm(r[c_]) for c_, w_ in fr for x in range(c_ + 1, min(c_ + w_, nc)))):
                # 열 수대로 준 행(「합 계 | 합 계 | 합 계 | 2,000 | …」)은 열 번호대로 — 서식 합친 칸 안의 되풀이 이름만 한 칸으로.
                # 빈 칸을 뺀 값을 칸 차례로 넣으면 되풀이 이름이 뒤 칸을 차지해 값이 두 칸씩 밀렸다(12-27 v4 1226 요청 40 표183 합계 행)
                row = [""] * nc
                for c_, w_ in fr:
                    row[c_] = r[c_]
                    if w_ > 1:
                        hsp.append((i, c_, w_))
                out.append(row)
            elif fr and len(ne) <= len(fr) and len(fr) < len(leaf):
                row = [""] * nc
                for (c_, w_), v in zip(fr, ne):
                    row[c_] = v
                    if w_ > 1:
                        hsp.append((i, c_, w_))
                out.append(row)
            elif len(leaf) < nc and (len(r) == len(leaf) or len(r) == 1):
                row = [""] * nc
                for (c_, w_, _), v in zip(leaf, r):
                    row[c_] = v
                    if w_ > 1:
                        hsp.append((i, c_, w_))
                out.append(row)
            else:
                if len(leaf) < nc and len(r) != nc:
                    bad.append(i)
                out.append(r)
        if bad:
            wide = [f"「{t or '?'}」 {w}칸" for _, w, t in leaf if w > 1]
            raise EditError(
                f"표 머리 맨 아래 열은 {len(leaf)}개({' | '.join(t or '?' for _, _, t in leaf)})인데 칸은 {nc}열이다({', '.join(wide)}을 합친 열) — "
                f"값 행 {len(bad)}개({', '.join(str(b + 1) for b in bad[:5])}번째, 길이 {len(rows[bad[0]])})가 어느 쪽에도 맞지 않아 다시 짜지 않았다(표는 그대로). "
                f"행마다 머리 열 {len(leaf)}개 값으로 다시 준다(빈 열은 \"\")"
                + (". 서식의 이름·내용 행(「" + "」·「".join(list(names_.values())[:3]) + "」)은 [이름, 내용] 두 값만 주면 서식 칸 모양대로 넣는다." if form else "."))
        return out, hsp

    def group_cols(self, head_rows: int) -> list[int]:
        """본문에서 세로로 합친 칸이 있는 열(묶음 열) — 양식이 정한 묶음(「구분」 열의 기초 공통 4×1 처럼).
        그 오른쪽에 바로 붙은 열이 같은 글이 이어지는 이름 열(값 갈래가 행 수의 절반 이하인 낱말 열)이면 그 열도 묶음의 아래 단계다
        — 4-3 교과목 표의 「개설학과명」(33행에 학과 6개)이 양식에 합친 칸이 없어 줄마다 되풀이됐다(12-27 v4 요청 6)."""
        cols = sorted({x["c"] for x in self.cells if x["r"] >= head_rows and x["rs"] > 1 and x["cs"] == 1})
        if not cols:
            return cols
        txt = lambda c_: _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", c_["xml"], flags=re.S)).strip() if c_ else ""
        c = max(cols) + 1
        while c < self.nc - 1:
            vals = []
            for r in range(head_rows, self.nr):
                cv = self.covering(r, c)
                if cv is None or cv["cs"] != 1:
                    vals = []
                    break
                vals.append(txt(cv) if cv["r"] == r else None)
            seq = [v for v in vals if v is not None]
            runs = sum(1 for i, v in enumerate(seq) if i == 0 or v != seq[i - 1])
            if (len(seq) < 4 or not all(seq) or any(not re.search(r"[가-힣A-Za-z]", v) or len(v) > 30 for v in seq)
                    or runs * 2 > len(seq)):
                break
            cols.append(c)
            c += 1
        return cols

    def regroup(self, head_rows: int, cols: list[int], rows: set[int] | None = None) -> int:
        """묶음 열에서 위아래 같은 글(낱말 글)이 이어지면 세로로 합친다 — 앞 묶음 열의 경계는 넘지 않는다. rows 를 주면 그 행이 든
        구간만. 12-24 v4 회차 1224b 요청 6: 4-3 교과목 표를 rebuild 56행 + 덧붙인 104행으로 채웠는데 양식의 「구분」 4×1 합침이 사라져
        「기초·공통」 이 160줄 되풀이됐다. 합친 수를 돌려준다."""
        H = head_rows
        txt = lambda c_: _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", c_["xml"], flags=re.S)).strip() if c_ else ""
        starts = {H}
        done = 0
        for c in cols:
            if not 0 <= c < self.nc:
                continue
            vals = []
            for r in range(H, self.nr):
                cv = self.covering(r, c)
                vals.append((r, txt(cv), cv))
            runs = set()
            i = 0
            while i < len(vals):
                r, v, cv = vals[i]
                j = i + 1
                ok_v = bool(v) and len(v) >= 2 and re.search(r"[가-힣A-Za-z]", v) and not hf.DITTO.match(v)
                while (ok_v and j < len(vals) and vals[j][0] not in starts and vals[j][1] == v
                       and vals[j][2] and vals[j][2]["cs"] == 1 and (cv and cv["cs"] == 1)):
                    j += 1
                if j - i > 1:
                    first = vals[i][2]
                    span_ = (vals[i][0], vals[j - 1][0])
                    already = first and first["r"] == span_[0] and first["r"] + first["rs"] - 1 == span_[1]
                    if not already and (rows is None or any(span_[0] <= x <= span_[1] for x in rows)):
                        try:
                            self.merge(span_[0], c, span_[1], c)
                            done += 1
                        except EditError:
                            pass
                runs.add(vals[i][0])
                i = j
            starts |= runs
        return done

    def merge(self, r1: int, c1: int, r2: int, c2: int, mix_ok: bool = True) -> None:
        r1, r2 = sorted((r1, r2))
        c1, c2 = sorted((c1, c2))
        self._check_rc(r1, c1)
        self._check_rc(r2, c2)
        inside = []
        for x in self.cells:
            xr2, xc2 = x["r"] + x["rs"] - 1, x["c"] + x["cs"] - 1
            overlap = not (xr2 < r1 or x["r"] > r2 or xc2 < c1 or x["c"] > c2)
            if not overlap:
                continue
            if x["r"] < r1 or xr2 > r2 or x["c"] < c1 or xc2 > c2:
                # 걸린 칸과 푸는 순서를 짚는다 — 영역 열을 소계 행까지 세로로 합친 뒤 소계 행을 가로로 합치려다 같은 알림을
                # 받고 세 걸음을 맴돌다 소계 행을 합치지 못하고 마쳤다(12-22 v4 요청 40·41)
                hint = ""
                if x["cs"] == 1 and x["rs"] > 1 and x["r"] < r1 <= xr2:
                    again = (f", {{op: \"merge\", cells: [[{x['r'] + 1}, {x['c'] + 1}, {r1}, {x['c'] + 1}]]}} 로 {r1}행까지만 세로로 다시 합친"
                             if r1 - x["r"] >= 2 else "")
                    hint = (f" 걸린 칸: {x['r'] + 1}행 {x['c'] + 1}열(세로 {x['rs']}행 합침, {xr2 + 1}행까지). 이 범위 행을 빼려면 "
                            f"hwp_table_edit {{op: \"split\", cells: [{x['r'] + 1}, {x['c'] + 1}]}} 로 나누고{again} 뒤 이 범위를 다시 합친다"
                            "(같은 열의 다른 세로 합침도 같은 꼴이면 함께 고친다).")
                elif x["rs"] > 1 or x["cs"] > 1:
                    hint = f" 걸린 칸: {x['r'] + 1}행 {x['c'] + 1}열(합침 {x['rs']}×{x['cs']}) — 먼저 {{op: \"split\", cells: [{x['r'] + 1}, {x['c'] + 1}]}} 로 나눈다."
                raise EditError("합칠 범위가 이미 합친 칸에 걸친다 — 범위를 그 칸까지 넓히거나 먼저 나눈다." + hint)
            inside.append(x)
        anchor = next((x for x in inside if x["r"] == r1 and x["c"] == c1), None)
        if anchor is None or len(inside) < 2:
            raise EditError("합칠 칸이 둘 이상이어야 한다.")
        if c1 == c2 and r2 > r1 and not mix_ok:
            # 한 열 세로 합치기에 서로 다른 이름이 둘 넘게 들면 한 칸에 섞인다 — 영역 열을 한 행 넘게 잡아 「③ … 소계」 와 「④ …」 가
            # 한 칸에 섞이고 그걸 푸느라 20걸음 넘게 맴돌았다(12-22 v4 요청 42)
            named = []
            for x in sorted(inside, key=lambda x: x["r"]):
                t_ = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", x["xml"], flags=re.S)).strip()
                if t_ and not hf.DITTO.match(t_) and t_ not in ("↑", "-") and all(t_ != n_ for _, n_ in named):
                    named.append((x["r"], t_))
            if len(named) >= 2:
                r_b = named[1][0]
                fix = (f"[{r1 + 1}, {c1 + 1}, {r_b}, {c1 + 1}]" if r_b - r1 >= 2 else "그 행은 합치지 않고")
                raise EditError(f"합칠 범위({r1 + 1}~{r2 + 1}행 {c1 + 1}열)에 다른 이름이 둘 든다 — {named[0][0] + 1}행 「{named[0][1][:20]}」, "
                                f"{r_b + 1}행 「{named[1][1][:20]}」. 합치면 한 칸에 섞인다. 같은 묶음 행까지만 합친다(예: {fix}). "
                                "정말 한 칸으로 합칠 거면 overwrite: true.")
        if c2 > c1 and r2 > r1 and not mix_ok and not (c1 == 0 and c2 == self.nc - 1):   # 가로 전체(제목 줄 합치기)는 그대로
            # 여러 행·여러 열을 한 칸으로 — 열마다 다른 글(과제 명칭·과제 예산)이 한 칸에 섞인다(12-12 v4 11회차 요청 41: 3,2~5,3)
            cols_txt = {}
            for x in inside:
                t_ = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", x["xml"], flags=re.S)).strip()
                if t_:
                    cols_txt.setdefault(x["c"], set()).add(t_)
            if len(cols_txt) > 1 and len({frozenset(v) for v in cols_txt.values()}) > 1:
                raise EditError("여러 열을 한 칸으로 합치면 열마다 다른 글(이름·예산 같은)이 한 칸에 섞인다 — 열마다 따로 세로로 합친다"
                                "(범위를 [첫 행, 열, 끝 행, 같은 열] 로, 또는 rebuild 의 merge_cols 로 묶음 열을 앞 단계부터). 정말 한 칸으로 합칠 거면 overwrite: true.")
        # 글이 있는 다른 칸의 문단을 첫 칸 뒤에 잇는다(한글의 칸 합치기와 같다)
        extra = []
        _as = re.search(r"<hp:subList\b[^>]*>(.*)</hp:subList>", anchor["xml"], re.S)
        seen_txt = {_text(_as.group(1)).strip() if _as else ""}
        for x in sorted(inside, key=lambda x: (x["r"], x["c"])):
            if x is anchor:
                continue
            sub = re.search(r"<hp:subList\b[^>]*>(.*)</hp:subList>", x["xml"], re.S)
            t_x = _text(sub.group(1)).strip() if sub else ""
            if t_x and t_x not in seen_txt and not hf.DITTO.match(t_x) and t_x not in ("↑", "←", "-", "–"):
                # 같은 글(「합계」 셋)·위와 같음 표시는 한 번만 — 「합계합계합계」「①①〃②②」 로 이어 붙었다(12-22 v4 표166)
                extra.append(sub.group(1))
            seen_txt.add(t_x)
        if extra:
            ax = anchor["xml"]
            close = ax.rfind("</hp:subList>")
            body = ax[:close]
            if not _text(re.search(r"<hp:subList\b[^>]*>(.*)", body, re.S).group(1)):
                sub_open = re.search(r"<hp:subList\b[^>]*>", body)
                body = body[:sub_open.end()]
            anchor["xml"] = body + "".join(extra) + ax[close:]
        self.cells = [x for x in self.cells if x is anchor or x not in inside]
        anchor["rs"], anchor["cs"] = r2 - r1 + 1, c2 - c1 + 1

    def split(self, r: int, c: int, rows: int | None, cols: int | None, ids) -> None:
        self._check_rc(r, c)
        t = self.covering(r, c)
        R = _int(rows, "rows", 1, 50) if rows not in (None, "", 0) else (1 if cols else t["rs"])
        C = _int(cols, "cols", 1, 30) if cols not in (None, "", 0) else (1 if rows else t["cs"])
        if self.nr + R > MAX_ROWS + t["rs"] or self.nc + C > MAX_COLS + t["cs"] or (self.nr + R) * (self.nc + C) > MAX_CELLS:
            raise EditError("칸을 그만큼 나누면 표가 상한을 넘는다.")
        if R < 1 or C < 1 or R * C == 1 and t["rs"] * t["cs"] == 1:
            raise EditError("나눌 행·열 수(rows·cols)를 준다 — 합친 칸을 풀 때는 둘 다 비운다.")
        if C > t["cs"]:                                      # 열이 모자라면 격자에 열을 더한다(다른 행의 같은 자리 칸은 넓힌다)
            n = C - t["cs"]
            last = t["c"] + t["cs"] - 1
            width = sum(self.col_w[t["c"]:last + 1])
            for x in self.cells:
                if x is t:
                    continue
                if x["c"] <= last < x["c"] + x["cs"]:
                    x["cs"] += n
                elif x["c"] > last:
                    x["c"] += n
            t["cs"] = C
            self.col_w[t["c"]:last + 1] = [width // C] * C
            self.nc += n
        if R > t["rs"]:
            n = R - t["rs"]
            last = t["r"] + t["rs"] - 1
            height = sum(self.row_h[t["r"]:last + 1])
            for x in self.cells:
                if x is t:
                    continue
                if x["r"] <= last < x["r"] + x["rs"]:
                    x["rs"] += n
                elif x["r"] > last:
                    x["r"] += n
            t["rs"] = R
            self.row_h[t["r"]:last + 1] = [max(height // R, hs.MIN_ROW_HEIGHT)] * R
            self.nr += n
        if t["rs"] % R or t["cs"] % C:
            raise EditError(f"이 칸({t['rs']}행×{t['cs']}열 합침)은 {R}×{C} 로 고르게 나눌 수 없다.")
        pr, pc = t["rs"] // R, t["cs"] // C
        top, left = t["r"], t["c"]
        t["rs"], t["cs"] = pr, pc
        for i in range(R):
            for j in range(C):
                if i == 0 and j == 0:
                    continue
                cell = self.new_cell(t, ids=ids)
                cell.update(r=top + i * pr, c=left + j * pc, rs=pr, cs=pc)
                self.cells.append(cell)

    def cells_in(self, rng: dict | None) -> list[dict]:
        """범위 {rows: [첫, 끝], cols: [첫, 끝]}(0부터) 에 든 칸 — 없으면 표 전체."""
        if not rng:
            return list(self.cells)
        r1, r2 = rng.get("rows") or (0, self.nr - 1)
        c1, c2 = rng.get("cols") or (0, self.nc - 1)
        return [x for x in self.cells if r1 <= x["r"] <= r2 and c1 <= x["c"] <= c2]

    def drop_empty_rows(self) -> int:
        """칸이 하나도 시작하지 않는 행(위 칸의 행 합침이 행 전체를 덮은 행)을 없앤다 — 빈 <hp:tr> 을 쓰면 한컴 필터 서버가
        통째로 죽어(SIGSEGV) 문서가 열리지 않았다(11-16 14차 작업본 31MB, 「불러오는 중」 에서 멈춤). 덮던 칸의 행 합침을 하나 줄이고
        아래 칸을 한 행 올리며, 없앤 행의 높이는 바로 위 행에 더해 표 전체 높이를 지킨다."""
        n = 0
        r = 0
        while r < self.nr:
            if r > 0 and not any(x["r"] == r for x in self.cells):
                for x in self.cells:
                    if x["r"] < r < x["r"] + x["rs"]:
                        x["rs"] -= 1
                    elif x["r"] > r:
                        x["r"] -= 1
                self.row_h[r - 1] += self.row_h[r]
                del self.row_h[r]
                self.nr -= 1
                n += 1
                continue
            r += 1
        return n

    def to_xml(self) -> str:
        self.drop_empty_rows()
        self.cells.sort(key=lambda x: (x["r"], x["c"]))
        # 덮개 검사 — 모든 자리를 꼭 한 칸이 덮어야 한다(한글이 깨진 표를 열지 못한다)
        cover = [[0] * self.nc for _ in range(self.nr)]
        for x in self.cells:
            for i in range(x["r"], x["r"] + x["rs"]):
                for j in range(x["c"], x["c"] + x["cs"]):
                    if i >= self.nr or j >= self.nc:
                        raise EditError("표 격자가 어긋났다(칸이 표 밖으로 나감).")
                    cover[i][j] += 1
        if any(v != 1 for row in cover for v in row):
            raise EditError("표 격자가 어긋났다(빈 자리나 겹친 칸).")
        rows = []
        for r in range(self.nr):
            tcs = []
            for x in (x for x in self.cells if x["r"] == r):
                w = sum(self.col_w[x["c"]:x["c"] + x["cs"]])
                h = sum(self.row_h[x["r"]:x["r"] + x["rs"]])
                y = re.sub(r'<hp:cellAddr colAddr="\d+" rowAddr="\d+"/>', f'<hp:cellAddr colAddr="{x["c"]}" rowAddr="{x["r"]}"/>', x["xml"], count=1)
                y = re.sub(r'<hp:cellSpan colSpan="\d+" rowSpan="\d+"/>', f'<hp:cellSpan colSpan="{x["cs"]}" rowSpan="{x["rs"]}"/>', y, count=1)
                y = re.sub(r'<hp:cellSz width="\d+" height="\d+"/>', f'<hp:cellSz width="{w}" height="{h}"/>', y, count=1)
                tcs.append(y)
            rows.append("<hp:tr>" + "".join(tcs) + "</hp:tr>")
        head = re.sub(r'\browCnt="\d+"', f'rowCnt="{self.nr}"', self.head, count=1)
        head = re.sub(r'\bcolCnt="\d+"', f'colCnt="{self.nc}"', head, count=1)
        head = re.sub(r'(<hp:sz width=")\d+(" widthRelTo="\w+" height=")\d+', rf"\g<1>{sum(self.col_w)}\g<2>{sum(self.row_h)}", head, count=1)
        body = head + "".join(rows) + self.tail
        # 바뀐 표 안의 줄 배치 캐시는 지운다(칸 폭·글이 바뀌었다) — 표 밖 문단은 그대로
        return wf._LINESEG.sub("", body)


def list_tables(doc: _Doc) -> list[dict]:
    """표 목록 — 번호는 hwp_tables·hwp_style 과 같은 차례(안쪽 표, 문서 차례). 필드 이름도 함께."""
    out = []
    for n in doc.sec_names:
        for m in ws._TBL.finditer(doc.secs[n]):
            cells = ws._cells(m.group(0))
            if not cells:
                continue
            first = [c["text"] for c in sorted(cells, key=lambda c: (c["r"], c["c"])) if c["r"] == 0]
            out.append({"no": len(out) + 1, "sec": n, "s": m.start(), "e": m.end(),
                        "rows": max(c["r"] + c["rs"] for c in cells), "cols": max(c["c"] + c["cs"] for c in cells),
                        "head": " | ".join(first)[:80], "fields": [_unq(f.group(2)) for f in _FIELD.finditer(m.group(0))]})
    # 안에 표가 든 바깥 표(신청서처럼 서명 상자를 품은 표) — 안쪽 표만 세던 목록에 빠져 담당자가 준 값을 넣을 표를 못 찾았다(11-12).
    # 번호가 흔들리지 않게 안쪽 표들 뒤에 잇는다. 안쪽 표는 표시로 가린 XML(masked)로 다루고 쓸 때 되돌린다(_table_xml·_unmask)
    for n, s0, e0, masked, pieces in _label_tables(doc):
        if not pieces:
            continue
        cells = ws._cells(masked)
        if not cells:
            continue
        first = [c["text"] for c in sorted(cells, key=lambda c: (c["r"], c["c"])) if c["r"] == 0]
        out.append({"no": len(out) + 1, "sec": n, "s": s0, "e": e0, "outer": True, "masked": masked, "pieces": pieces,
                    "rows": max(c["r"] + c["rs"] for c in cells), "cols": max(c["c"] + c["cs"] for c in cells),
                    "head": " | ".join(first)[:80], "fields": [_unq(f.group(2)) for f in _FIELD.finditer(masked)]})
    return out


def field_cell_pos(data: bytes, name: str) -> dict | None:
    """표 칸 필드의 자리 — {no, r, c(0부터), head: 그 열 머리, heads: 첫 행, row: 그 행 칸 글}. 표 밖 칸이면 None."""
    try:
        doc = _Doc(data)
        n, pos = _find_field(doc, name)
        for t in list_tables(doc):
            if t.get("outer") or t["sec"] != n or not (t["s"] <= pos < t["e"]):
                continue
            tb = _Table(_table_xml(doc, t))
            want = _resolve_field(doc, name)
            for c in tb.cells:
                if any(_unq(f.group(2)) == want for f in _FIELD.finditer(c["xml"])):
                    heads = [_cell_text(tb, 0, j) for j in range(tb.nc)] if c["r"] > 0 and tb.nc >= 3 else []
                    return {"no": t["no"], "r": c["r"], "c": c["c"], "head": heads[c["c"]] if heads else "",
                            "heads": heads, "row": [_cell_text(tb, c["r"], j) for j in range(tb.nc)]}
    except Exception:
        return None
    return None


def field_tables(data: bytes, names) -> dict:
    """필드 이름 → 든 표 번호(표 밖이면 빠짐) — 문서를 한 번만 읽는다(끝맺음 점검이 바뀐 칸마다 다시 읽지 않게)."""
    out: dict = {}
    try:
        doc = _Doc(data)
        tabs = [t for t in list_tables(doc) if not t.get("outer")]
        for nm in names:
            try:
                n, pos = _find_field(doc, nm)
            except Exception:
                continue
            ins = [t for t in tabs if t["sec"] == n and t["s"] <= pos < t["e"]]
            if ins:
                out[nm] = min(ins, key=lambda t: t["e"] - t["s"])["no"]      # 표 안 표면 가장 안쪽
    except Exception:
        return out
    return out


def field_cell_has_text(data: bytes, name: str) -> bool:
    """필드는 비었지만 그 표 칸에 필드 밖 글(「-」 같은 값)이 있는가 — 칸은 빈 칸이 아니다. 「단위」 칸의 「-」 를 빈 칸으로 짚자
    모델이 그 칸에 기준값 23.7 을 넣었다(12-22 v4 요청 32)."""
    pos = field_cell_pos(data, name)
    if not pos or pos["c"] >= len(pos["row"]):
        return False
    t = str(pos["row"][pos["c"]] or "").strip()
    # 홀로 든 줄표(「-」)는 「해당 없음」 값일 수 있다 — 채울지는 다시 읽기의 글머리표 후보가 따로 묻는다
    return bool(t) and (t in ("-", "–", "―", "—") or not _hint_cell(t))


def field_cell_where(data: bytes, name: str) -> str:
    """표 칸 필드가 표의 어느 행·열에 있는지와 그 행의 지금 값 — 「표4 2행 「목표」 열 · 지금 행: 교육 이수 인원 | 264 | 264 | 88.0」.
    11-23 3차 녹화 11: 칸 「교육 이수 인원(명)」 이 목표 열에 있었는데 실적 값을 넣어 목표·실적이 같아졌다 — 채운 칸이 어느 열인지
    결과에 보여 모델이 열을 보고 판단하게 한다. 표 밖 칸이면 빈 글."""
    try:
        doc = _Doc(data)
        n, pos = _find_field(doc, name)
        for t in list_tables(doc):
            if t.get("outer") or t["sec"] != n or not (t["s"] <= pos < t["e"]):
                continue
            tb = _Table(_table_xml(doc, t))
            want = _resolve_field(doc, name)
            for c in tb.cells:
                if any(_unq(f.group(2)) == want for f in _FIELD.finditer(c["xml"])):
                    head = _cell_text(tb, 0, c["c"]) if c["r"] > 0 and tb.nc >= 3 else ""    # 두 칸 라벨 표는 첫 행이 머리가 아니다
                    row = [_cell_text(tb, c["r"], j) for j in range(tb.nc)]
                    return (f"표{t['no']} {c['r'] + 1}행" + (f" 「{head}」 열" if head else "")
                            + " · 지금 행: " + " | ".join(x[:20] for x in row))
    except Exception:
        return ""
    return ""


def _table_xml(doc: _Doc, t: dict) -> str:
    """표 XML — 바깥 표면 안쪽 표를 가린 것."""
    return t["masked"] if t.get("outer") else doc.secs[t["sec"]][t["s"]:t["e"]]


def _unmask(t: dict, xml: str) -> str:
    for i, pc in enumerate(t.get("pieces") or []):
        xml = xml.replace(f"\x00T{i}\x00", pc)
    return xml


def _pick_table(doc: _Doc, table) -> dict:
    tl = list_tables(doc)
    if not tl:
        raise EditError("문서에 표가 없다.")
    if isinstance(table, dict):
        if table.get("no") is not None:
            table = table["no"]
        elif table.get("field"):
            name = _resolve_field(doc, str(table["field"]))
            hit = [t for t in tl if name in t["fields"]]
            if not hit and name.startswith("절:"):
                # 절 필드로 짚으면 그 절 안의 표 — 「필드가 든 표가 없다」 만 세 번 되받던 일(11-23 22차)
                from zzaimy.app import webhwp_write as ww
                try:
                    hit = [t for t in tl if not t.get("inner") and ww.section_before(doc.raw, t["sec"], t["s"]) == name]
                except Exception:
                    hit = []
                if len(hit) > 1:
                    raise EditError(f"「{name[2:]}」 절 안에 표가 {len(hit)}개다(" + ", ".join(f"표{t['no']}: {t['head'][:30]}" for t in hit[:6]) + ") — 번호(no)로 고른다.")
            if not hit:
                raise EditError(f"필드 「{name}」 이 든 표가 없다.")
            return hit[0]
        elif table.get("head"):
            want = re.sub(r"\s+", "", str(table["head"]))
            hit = [t for t in tl if want in re.sub(r"\s+", "", t["head"])]
            if len(hit) != 1:
                raise EditError(f"머리줄에 「{table['head']}」 이 든 표가 {len(hit)}개다 — 번호(no)로 고른다.")
            return hit[0]
    m = re.search(r"\d+", str(table if table is not None else ""))
    if not m:
        raise EditError("table 은 표 번호(hwp_tables 의 번호)나 {head: 머리줄 글} · {field: 필드 이름} 이다.")
    no = int(m.group(0))
    if not 1 <= no <= len(tl):
        raise EditError(f"표 번호는 1~{len(tl)} 이다.")
    return tl[no - 1]


def _replace_table(doc: _Doc, t: dict, new_tbl: str) -> None:
    xml = doc.secs[t["sec"]]
    xml = xml[:t["s"]] + new_tbl + xml[t["e"]:]
    # 표를 품은 문단(바깥 문단)의 자기 줄 배치는 지운다 — 표 높이가 바뀌었다
    ps = [p for p in _paras(xml) if p[0] < t["s"] < p[1]]
    if ps:
        p = max(ps, key=lambda p: p[2])
        xml = xml[:p[0]] + _strip_ls(xml[p[0]:p[1]]) + xml[p[1]:]
    doc.secs[t["sec"]] = xml


def _idx(v, name: str) -> int:
    try:
        i = int(v)
    except (TypeError, ValueError):
        raise EditError(f"{name} 는 1부터 세는 번호다.")
    if i < 1:
        raise EditError(f"{name} 는 1부터 센다.")
    return i - 1


def _color(c) -> str:
    v = ws._color(str(c or ""))
    return v


# ── 연산(바이트 → 바이트, 요약) ──
@_guarded
def page_setup(data: bytes, a: dict) -> tuple[bytes, str]:
    doc = _Doc(data)
    paper = str(a.get("paper") or "").strip()
    orient = str(a.get("orientation") or "").strip()
    preset = str(a.get("margin") or "").strip()
    mm = dict(MARGIN_PRESETS.get(preset, {})) if preset else {}
    if preset and not mm:
        raise EditError(f"여백 프리셋은 {', '.join(MARGIN_PRESETS)} 가운데 하나다.")
    if a.get("margins_mm") not in (None, "") and not isinstance(a.get("margins_mm"), dict):
        raise EditError("margins_mm 는 {top, bottom, left, right, header, footer, gutter: mm} 꼴이다.")
    for k, v in (a.get("margins_mm") or {}).items():
        if k in _MARGIN_KEYS and v not in (None, ""):
            try:
                mm[k] = float(v)
            except (TypeError, ValueError):
                raise EditError(f"여백 {k} 는 mm 숫자다.")
    if any(v < 0 or v > 100 for v in mm.values()):
        raise EditError("여백은 0~100mm 다.")
    size = None
    if paper:
        key = next((k for k in PAPERS if k.lower() == paper.lower().replace(" ", "")), None)
        if not key:
            raise EditError(f"용지는 {', '.join(PAPERS)} 가운데 하나다.")
        size = PAPERS[key]
    land = None
    if orient:
        land = orient in ("가로", "landscape", "LANDSCAPE", "NARROWLY")
        if not land and orient not in ("세로", "portrait", "PORTRAIT", "WIDELY"):
            raise EditError("orientation 은 세로|가로 다.")
    gtype = _GUTTER_TYPES.get(str(a.get("gutter_type") or ""), "")
    if not (size or land is not None or mm or gtype):
        raise EditError("바꿀 것(paper·orientation·margin·margins_mm·gutter_type)을 하나 이상 준다.")
    done = 0
    old_tw = {n: _text_width(doc.secs[n]) for n in doc.sec_names}
    for n in doc.sec_names:
        def sub(m: re.Match) -> str:
            p = m.group(0)
            if size:
                p = re.sub(r'\bwidth="\d+"', f'width="{hu(size[0])}"', p, count=1)
                p = re.sub(r'\bheight="\d+"', f'height="{hu(size[1])}"', p, count=1)
            if land is not None:                        # 한글은 너비·높이를 세로 기준으로 두고 방향만 바꾼다(기안기 저장본으로 확인)
                p = re.sub(r'\blandscape="\w+"', f'landscape="{"NARROWLY" if land else "WIDELY"}"', p, count=1)
            if gtype:
                p = re.sub(r'\bgutterType="\w+"', f'gutterType="{gtype}"', p, count=1)
            for k, v in mm.items():
                p = re.sub(rf'(<hp:margin\b[^>]*\b{k}=")\d+', rf"\g<1>{hu(v)}", p, count=1)
            return p
        new, k = re.subn(r"<hp:pagePr\b.*?</hp:pagePr>", sub, doc.secs[n], flags=re.S)
        doc.secs[n] = new
        done += k
    if not done:
        raise EditError("페이지 설정(pagePr)이 없는 문서다.")
    refit = 0
    for n in doc.sec_names:                              # 본문 폭에 맞춰 둔 표는 바뀐 본문 폭을 따라간다(가로로 바꾸면 표도 넓게)
        new_tw = _text_width(doc.secs[n])
        if old_tw.get(n) and new_tw and abs(new_tw - old_tw[n]) > 200:
            doc.secs[n], k = _refit_tables(doc.secs[n], old_tw[n], new_tw)
            refit += k
    pp = re.search(r"<hp:pagePr\b.*?</hp:pagePr>", doc.secs[doc.sec_names[0]], re.S).group(0)
    w, h = (int(x) for x in re.search(r'width="(\d+)" height="(\d+)"', pp).groups())
    mg = {k: mm_of(int(v)) for k, v in re.findall(r'\b(top|bottom|left|right|header|footer|gutter)="(\d+)"', pp)}
    is_land = 'landscape="NARROWLY"' in pp
    return doc.pack(), (f"페이지 설정: {mm_of(w)}×{mm_of(h)}mm {'가로' if is_land else '세로'}, 여백 위 {mg.get('top')}·아래 {mg.get('bottom')}·"
                        f"왼쪽 {mg.get('left')}·오른쪽 {mg.get('right')}·머리말 {mg.get('header')}·꼬리말 {mg.get('footer')}·제본 {mg.get('gutter')}mm."
                        + (f" 본문 폭에 맞춘 표 {refit}개도 새 폭으로 맞췄다." if refit else ""))


@_guarded
def _text_width(sec: str) -> int:
    """구역의 본문 폭(HWPUNIT) — 방향을 따져 쪽 폭에서 왼쪽·오른쪽·제본 여백을 뺀 값. 모르면 0."""
    m = re.search(r"<hp:pagePr\b.*?</hp:pagePr>", sec, re.S)
    if not m:
        return 0
    pp = m.group(0)
    try:
        w, h = (int(x) for x in re.search(r'width="(\d+)" height="(\d+)"', pp).groups())
        mg = {k: int(v) for k, v in re.findall(r'\b(left|right|gutter)="(\d+)"', pp)}
    except (AttributeError, ValueError):
        return 0
    page_w = max(w, h) if 'landscape="NARROWLY"' in pp else min(w, h)
    return max(page_w - mg.get("left", 0) - mg.get("right", 0) - mg.get("gutter", 0), 0)


def _refit_tables(sec: str, old_w: int, new_w: int) -> tuple[str, int]:
    """본문 폭(±10%)에 맞춰 둔 맨 바깥 표만 새 폭 비율로 늘이거나 줄인다 — 열 비율은 그대로(칸 폭·표 폭을 같은 비율로)."""
    if old_w <= 0 or new_w <= 0:
        return sec, 0
    ratio = new_w / old_w
    out, i, n = [], 0, 0
    depth, start = 0, -1
    for m in re.finditer(r"<hp:tbl\b|</hp:tbl>", sec):
        if m.group(0).startswith("<hp:tbl"):
            if depth == 0:
                start = m.start()
            depth += 1
        else:
            depth -= 1
            if depth == 0 and start >= 0:
                seg = sec[start:m.end()]
                sz = re.search(r'<hp:sz width="(\d+)"', seg)
                if sz and abs(int(sz.group(1)) - old_w) <= old_w * 0.1:
                    seg = re.sub(r'(<hp:sz width=")(\d+)', lambda x: f'{x.group(1)}{int(round(int(x.group(2)) * ratio))}', seg)
                    seg = re.sub(r'(<hp:cellSz width=")(\d+)', lambda x: f'{x.group(1)}{int(round(int(x.group(2)) * ratio))}', seg)
                    out.append(sec[i:start]); out.append(seg); i = m.end(); n += 1
                start = -1
    out.append(sec[i:])
    return "".join(out), n


def current_page(data: bytes) -> dict:
    """첫 구역의 페이지 설정(mm) — 편집 화면의 「페이지 설정」 창이 처음 값으로 쓴다."""
    doc = _Doc(data)
    pp = re.search(r"<hp:pagePr\b.*?</hp:pagePr>", doc.secs[doc.sec_names[0]], re.S)
    if not pp:
        return {}
    w, h = (int(x) for x in re.search(r'width="(\d+)" height="(\d+)"', pp.group(0)).groups())
    paper = next((k for k, (pw, ph) in PAPERS.items() if abs(hu(pw) - w) < 60 and abs(hu(ph) - h) < 60), "")
    return {"paper": paper, "orientation": "가로" if 'landscape="NARROWLY"' in pp.group(0) else "세로",
            "margins_mm": {k: mm_of(int(v)) for k, v in re.findall(r'\b(top|bottom|left|right|header|footer|gutter)="(\d+)"', pp.group(0))}}


@_guarded
def table_insert(data: bytes, a: dict) -> tuple[bytes, str]:
    doc = _Doc(data)
    values = a.get("values") if isinstance(a.get("values"), list) else []
    values = [[str(c) if c is not None else "" for c in (r if isinstance(r, list) else [r])] for r in values]
    try:
        nr = int(a.get("rows") or len(values) or 0)
        nc = int(a.get("cols") or max((len(r) for r in values), default=0))
    except (TypeError, ValueError):
        raise EditError("rows·cols 는 숫자다.")
    head = a.get("head")
    if isinstance(head, list) and head:                          # 머리줄 글을 따로 주면 첫 행으로
        values = [[str(x) for x in head]] + values
        nr = max(nr, len(values))
        nc = max(nc, len(head))
    if not (1 <= nr <= 200 and 1 <= nc <= 30):
        raise EditError("표는 1~200행, 1~30열로 만든다(rows·cols 또는 values 를 준다).")
    grid = [[(values[r][c] if r < len(values) and c < len(values[r]) else "") for c in range(nc)] for r in range(nr)]
    widths = a.get("widths")
    if widths is not None:
        try:
            widths = [float(x) for x in widths] if isinstance(widths, list) and len(widths) == nc else None
        except (TypeError, ValueError):
            widths = None
        if not widths or any(x <= 0 or x != x or x == float("inf") for x in widths):
            raise EditError(f"widths 는 열 수({nc})만큼의 양수 비율이다.")
    n, pos, width = _anchor(doc, a.get("at"))
    pp, cp = doc.refs()
    bf = next(iter(re.findall(r'<hh:borderFill\b[^>]*\bid="(\d+)"', doc.hdr.xml)), "1")
    m = hs.CELL_MARGIN
    margin = f'<hp:cellMargin left="{m["left"]}" right="{m["right"]}" top="{m["top"]}" bottom="{m["bottom"]}"/>'
    pid = doc.ids.new()
    kind = str(a.get("kind") or "auto")
    if not widths:                                               # 열 폭은 표 갈래의 열 값 꼴별 비율로(하한·상한 — house_style.fit_widths)
        weights = None
        if nc >= 2 and kind != "none":
            from zzaimy.app import table_styles as tsty
            from zzaimy.export import table_kinds as tk
            k_, f_ = tk.classify(grid, 0 if head is False else None)
            weights = tk.column_weights(grid, tsty.design(kind if kind in tk.KINDS else k_), f_)
        widths = [float(w) for w in hs.fit_widths([[r[c] for r in grid] for c in range(nc)], width, weights)]
    px = hf.table_xml(grid, pp, cp, width, bf, margin, int(doc.ids.new()), widths, None)
    px = px.replace('<hp:p id="0"', f'<hp:p id="{pid}"', 1)
    px = re.sub(r'<hp:p id="0"', lambda _m: f'<hp:p id="{doc.ids.new()}"', px)
    # 학교 표 기본 모양(webhwp_style.HOUSE) — 머리줄은 첫 행이 모두 글이면 저절로. head=false 면 머리줄 모양을 빼고
    # 머리줄이 있는 자료 표는 본문 칸에 라벨 음영을 두지 않는다(오른쪽이 빈 값 칸을 라벨로 잘못 보지 않게)
    opts = ({"head_fill": "none", "head_bold": False, "head_align": ""} if head is False
            else {"label_fill": "none"} if all(grid[0]) and nr > 1 else None)
    if kind != "none":
        # 표 갈래 디자인(일정·예산·현황·요약…, app/table_styles) — 머리줄 없는 표는 머리줄 0으로 가린다
        opts = {"kind": kind, **({"head_rows": 0} if head is False else {})}
    tbl = ws._TBL.search(px)
    px = px[:tbl.start()] + ws.style_table(tbl.group(0), doc.hdr, opts) + px[tbl.end():]
    if head is not False and all(grid[0]):
        px = px.replace('repeatHeader="1"', 'repeatHeader="1"', 1)
    xml = doc.secs[n]
    doc.secs[n] = xml[:pos] + px + xml[pos:]
    no = next((t["no"] for t in list_tables(doc) if t["sec"] == n and t["s"] >= pos), "?")
    return doc.pack(), f"표{no} 을 만들었다({nr}행×{nc}열{', 머리줄 있음' if head is not False and all(grid[0]) else ''})."


# ── 절 덧붙이기 ──
_FIELD_CTRL = re.compile(r"<hp:ctrl>\s*<hp:fieldBegin\b.*?</hp:fieldBegin>\s*</hp:ctrl>|<hp:ctrl>\s*<hp:fieldEnd\b[^>]*/>\s*</hp:ctrl>", re.S)
_T_ANY = re.compile(r"<hp:t>(?:(?!</hp:t>).)*</hp:t>|<hp:t/>", re.S)
_HANGUL_NO = "가나다라마바사아자차카타파하"
GUIDE_MAX = 220                       # 작성방법 상자 글(양식 만들기와 같은 상한)
SECTION_TITLE_MAX = 34                # 절 제목(번호 빼고) — 양식 만들기(webhwp_form_create)와 같은 상한, 필드 이름 40자 안


def _prev_sibs(xml: str, me: tuple[int, int, int]) -> list[tuple[int, int, int]]:
    """me 와 같은 칸·같은 깊이에서 그 앞에 오는 문단들 — 가까운 것부터."""
    box = _container(xml, me[0])
    return [p for p in reversed(_paras(xml)) if p[2] == me[2] and p[1] <= me[0] and box[0] <= p[0] < box[1]]


def _section_parts(doc: _Doc, field: str) -> dict:
    """절 필드의 짜임 — 제목 문단 → 작성방법 상자(0개 이상) → 필드 문단. 제목 문단은 필드 이름(「절:」 뒤)과 글이 같아야 한다."""
    n, at = _find_field(doc, field)
    xml = doc.secs[n]
    me, _ = _siblings(xml, at)
    guides, head = [], None
    for p in _prev_sibs(xml, me):
        seg = xml[p[0]:p[1]]
        if _is_guide_para(seg):
            guides.insert(0, p)
            continue
        head = p
        break
    key = lambda t: re.sub(r"\s+", "", t)
    if head is None or not key(_text(xml[head[0]:head[1]])).startswith(key(_resolve_field(doc, field).split(":", 1)[-1])):
        raise EditError(f"「{field}」 의 제목 문단을 찾지 못했다(제목 → 작성방법 → 쓸 자리 꼴이 아니다).")
    return {"sec": n, "head": head, "guides": guides, "field": me, "heading": _text(xml[head[0]:head[1]])}


def _fresh_para(seg: str, text: str, ids) -> str:
    """seg 와 같은 문단·글자 모양의 새 문단 하나(글 한 줄) — 필드·줄 배치 캐시·쪽 나눔은 물려받지 않는다."""
    head = re.match(r"<hp:p\b[^>]*>", seg).group(0)
    head = re.sub(r'\bid="\d+"', f'id="{ids.new()}"', head, count=1)
    head = re.sub(r'\b(pageBreak|columnBreak)="1"', r'\1="0"', head)
    cp = "0"
    for m in re.finditer(r'<hp:run\b[^>]*\bcharPrIDRef="(\d+)"[^>]*>((?:(?!</hp:run>).)*)</hp:run>', seg, re.S):
        if _text(m.group(2)):
            cp = m.group(1)
            break
    return f'{head}<hp:run charPrIDRef="{cp}"><hp:t>{escape(text)}</hp:t></hp:run></hp:p>'


def _clone_box(seg: str, text: str, ids) -> str:
    """작성방법 상자 문단을 복제해 상자 글만 바꾼다 — 문단·표 id 는 새로, 필드·줄 배치 캐시는 뺀다."""
    seg = wf._LINESEG.sub("", _FIELD_CTRL.sub("", seg))
    seg = re.sub(r'(<hp:(?:p|tbl)\b[^>]*?\bid=")(\d+)"', lambda m: f'{m.group(1)}{ids.new()}"', seg)
    seg = re.sub(r'^(<hp:p\b[^>]*?)\bpageBreak="1"', r'\1pageBreak="0"', seg)
    done = []

    def put(m):
        if done or not _text(m.group(0)):
            return "<hp:t/>" if _text(m.group(0)) else m.group(0)
        done.append(1)
        return f"<hp:t>{escape(text)}</hp:t>"
    return _T_ANY.sub(put, seg)


def _guide_box_xml(doc, me: dict, parts: dict, text: str) -> str:
    """새 절의 작성방법 상자 — 앞 절의 상자를 본뜬다. 다 쓴 절은 상자를 떼므로(webhwp_write.drop_guides, 11-10) 앞 절에 없으면
    다른 절·문서 안의 상자, 그것도 없으면 문서 표 모양으로 한 칸 상자를 새로 만든다."""
    from zzaimy.app import webhwp_write as ww
    ids = doc.ids
    for p in [me, *parts.values()]:
        if p.get("guides"):
            g0 = p["guides"][0]
            return _clone_box(doc.secs[p["sec"]][g0[0]:g0[1]], text, ids)
    for xml in doc.secs.values():
        for a, b, depth in _paras(xml):
            if depth == 0 and ww._guide_box(xml[a:b]):
                return _clone_box(xml[a:b], text, ids)
    xml = doc.secs[me["sec"]]
    bf, margin = hf._table_template(xml, hf._solid_border_ids(doc.hdr.xml))
    if bf is None:                                          # 실선 표가 하나도 없는 문서 — 테두리 모양을 header 에 더한다
        doc.hdr.xml, bf = hf._inject_border_fill(doc.hdr.xml)
    pp, cp = doc.refs()
    box = hf.table_xml([[text]], pp, cp, hf._text_width_hu(xml), bf, margin or '<hp:cellMargin left="510" right="510" top="141" bottom="141"/>', int(ids.new()))
    return box.replace('<hp:p id="0"', f'<hp:p id="{ids.new()}"', 1)


def _next_number(heading: str, title: str) -> str:
    """앞 절 번호 다음 번호 — 「4.」 → 「5.」, 「다.」 → 「라.」, 「3)」 → 「4)」, 번호가 없으면 없음."""
    from zzaimy.app.webhwp_form_create import strip_number
    rest = strip_number(heading)
    pre = heading[:len(heading) - len(rest)].strip() if heading.endswith(rest) else ""
    if m := re.fullmatch(r"(\d+)\.", pre):
        return f"{int(m.group(1)) + 1}. {title}"
    if m := re.fullmatch(r"(\d+)\)", pre):
        return f"{int(m.group(1)) + 1}) {title}"
    if (m := re.fullmatch(r"([가-하])\.", pre)) and m.group(1) in _HANGUL_NO[:-1]:
        return f"{_HANGUL_NO[_HANGUL_NO.index(m.group(1)) + 1]}. {title}"
    return title


@_guarded
def section_insert(data: bytes, a: dict) -> tuple[bytes, str]:
    """절 하나 덧붙이기 — after(절 필드, 기본은 문서의 마지막 절) 뒤에 같은 짜임(빈 문단 → 제목 문단 → 작성방법 상자 → 빈 절 필드)으로.
    제목·안내 글은 부르는 쪽(27B)이 정하고, 번호는 앞 절 다음 번호, 필드 이름은 양식 만들기와 같은 꼴(「절:」+번호 붙은 제목, 40자).
    모양은 앞 절의 제목·상자·필드 문단을 그대로 물려받는다. 목차(본문 절 제목과 같은 줄이 첫 제목 앞에 둘 이상)가 있으면 목차 줄도 하나 덧붙인다."""
    from zzaimy.app.korean_text import josa
    from zzaimy.app.webhwp_form_create import strip_number
    doc = _Doc(data)
    title = strip_number(str(a.get("title") or ""))
    if not 2 <= len(title) <= SECTION_TITLE_MAX:
        raise EditError(f"절 제목(title)은 번호 빼고 2~{SECTION_TITLE_MAX}자다.")
    secs = [x for x in field_names(doc) if x.startswith("절:")]
    if not secs:
        raise EditError("이 문서에는 절 필드가 없다 — 절을 덧붙일 짜임을 모른다.")
    after = _resolve_field(doc, str(a.get("after") or secs[-1]))
    parts = {}
    for f in secs:
        try:
            parts[f] = _section_parts(doc, f)
        except EditError:
            if f == after:
                raise
    key = lambda t: re.sub(r"[\s·,.()「」]", "", strip_number(t))
    if any(key(p["heading"]) == key(title) for p in parts.values()):
        raise EditError(f"「{title}」 과 같은 절이 이미 있다 — 다른 절을 고른다.")
    me = parts[after]
    heading = _next_number(me["heading"], title)
    name = ("절:" + heading)[:40]
    if name in field_names(doc):
        raise EditError(f"필드 「{name}」 이 이미 있다.")
    n, xml = me["sec"], doc.secs[me["sec"]]
    fseg = xml[me["field"][0]:me["field"][1]]
    hint = (re.search(r'<hp:stringParam name="Direction">([^<]*)<', fseg) or [None, "본문 입력"])[1]
    ids = doc.ids
    pp, cp = doc.refs()                   # 빈 문단·쓸 자리는 본문 기본 모양 — 앞 절 필드 문단은 쓴 뒤 내어쓰기 모양이 들어 있을 수 있다
    body = lambda inner: (f'<hp:p id="{ids.new()}" paraPrIDRef="{pp}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
                          f'<hp:run charPrIDRef="{cp}">{inner}</hp:run></hp:p>')
    guide = re.sub(r"\s+", " ", str(a.get("guide") or "")).strip()[:GUIDE_MAX]
    block = (body("<hp:t/>")
             + _fresh_para(xml[me["head"][0]:me["head"][1]], heading, ids)
             + (_guide_box_xml(doc, me, parts, f"【작성방법】 {guide}") if guide else "")
             + body(wf.field_xml(name, _unq(hint), ids)))
    _n, _s, end = _section_span(doc, after)
    doc.secs[n] = xml[:end] + block + xml[end:]
    # 목차 — 첫 절 제목 앞에 놓인 글 문단 가운데 절 제목(쪽 번호·점선 빼고)과 같은 줄
    toc = ""
    first = min(((doc.sec_names.index(p["sec"]), p["head"][0]) for p in parts.values()))
    line_key = lambda t: re.sub(r"\s+", "", re.sub(r"[\s·…\-.]*\d{0,3}\s*$", "", t))
    heads = {re.sub(r"\s+", "", p["heading"]): p["heading"] for p in parts.values()}
    hits = []
    for si, sn in enumerate(doc.sec_names[:first[0] + 1]):
        sx = doc.secs[sn]
        for s, e, d in _paras(sx):
            if (si, s) >= first or d or re.search(r"<hp:p\b", sx[s:e][1:]):
                continue
            k = line_key(_text(sx[s:e]))
            if k in heads:
                hits.append((sn, s, e, heads[k]))
    if len(hits) >= 2:
        sn, s, e, old = next((h for h in hits if h[3] == me["heading"]), hits[-1])
        last = max((h for h in hits if h[0] == sn), key=lambda h: h[1])
        sx = doc.secs[sn]
        line = _text(sx[s:e]).replace(old, heading, 1)
        line = re.sub(r"(\S)(\s*)\d{1,3}\s*$", r"\1", line) if line != heading else line
        doc.secs[sn] = sx[:last[2]] + _fresh_para(sx[s:e], line, ids) + sx[last[2]:]
        toc = " 목차에도 한 줄 넣었다."
    return doc.pack(), f"절 「{heading}」{josa(heading, '을')} 덧붙였다(필드 {name}).{toc}"


TABLE_OPS = ("add_rows", "delete_rows", "add_cols", "delete_cols", "set_cells", "set_paragraph", "merge", "split", "widths", "head",
             "align", "shade", "valign", "delete_table", "rebuild")


def _range(a: dict, tb: _Table) -> dict | None:
    """범위 인자(cells: [첫 행, 첫 열, 끝 행, 끝 열] | row | col, 1부터) → 0부터 범위. 없으면 None(표 전체)."""
    if a.get("cells"):
        v = a["cells"]
        if isinstance(v, list) and len(v) == 1 and isinstance(v[0], list):
            v = v[0]                                       # 한 겹 더 싼 [[28, 1]] — 같은 뜻인데 거절해 두 걸음을 버렸다(12-22 v4 요청 42)
        if not isinstance(v, list) or len(v) not in (2, 4):
            raise EditError("cells 는 [행, 열] 또는 [첫 행, 첫 열, 끝 행, 끝 열](1부터)이다.")
        r1, c1 = _idx(v[0], "행"), _idx(v[1], "열")
        r2, c2 = (_idx(v[2], "행"), _idx(v[3], "열")) if len(v) == 4 else (r1, c1)
        return {"rows": sorted((r1, r2)), "cols": sorted((c1, c2))}
    if a.get("row") is not None:
        r = _idx(a["row"], "row")
        return {"rows": [r, r], "cols": [0, tb.nc - 1]}
    if a.get("col") is not None:
        c = _idx(a["col"], "col")
        return {"rows": [0, tb.nr - 1], "cols": [c, c]}
    return None



def _merge_dittos(tb: "_Table", r0: int, c0: int, values: list) -> int:
    """set_cells 로 넣은 「〃」(위와 같음) 칸을 위 칸과 세로로 합친다 — 합친 칸 수. 머리줄(1행)·가로로 합친 칸에는 하지 않는다.
    「〃」 를 글자로 남기면 원본(같은 값을 세로로 합친 칸)과 달리 지저분했다(11-12 특성화 재현, 4-3 교과목 표)."""
    n = 0
    for i, row in enumerate(values):
        for j, v in enumerate(row if isinstance(row, list) else [row]):
            if v is None or not hf.DITTO.match(str(v)):
                continue
            r, c = r0 + i, c0 + j
            if r < 2 or r >= tb.nr or c >= tb.nc:
                continue
            up, me = tb.covering(r - 1, c), tb.covering(r, c)
            if not up or not me or up is me or up["r"] < 1 or up["cs"] != 1 or me["cs"] != 1 or me["r"] != r:
                continue
            try:
                me["xml"] = re.sub(r"(<hp:t\b[^>]*>)[^<]*(</hp:t>)", r"\1\2", me["xml"])
                tb.merge(up["r"], c, r, c)
                n += 1
            except EditError:
                continue
    return n


_UNIT_ONLY = re.compile(r"^[개원명%점건회년월일시간학점과팀]{1,2}$")
_LEFT = re.compile(r"^\s*[←◀]\s*$")


_EMPTY_FIELD = re.compile(r"<hp:ctrl><hp:fieldBegin\b.*?</hp:fieldBegin></hp:ctrl>|<hp:ctrl><hp:fieldBegin\b[^>]*/></hp:ctrl>"
                          r"|<hp:ctrl><hp:fieldEnd\b[^>]*/></hp:ctrl>", re.S)


def _sample_text(t: str) -> bool:
    """칸의 견본 글(비워도 되는 글) — OOO·○○·0000·「~ 입력」 안내."""
    # 「0000」「000명」 같은 견본만 — 「28,200,000원」 안의 000 을 견본으로 보아 빈 값 「」 이 실제 금액을 지웠다(11-23)
    # 「(예시)특성화 분야 신입생 충원율」「•(예시)…」 같은 양식 예시 글도 견본 — 라벨로 보아 지표 이름을 옆 단위 칸 「%」 에 넣었다(12-25 v4 1224b 요청 33)
    return bool(re.search(r"[OＯ○◯]{2,}|(?<![\d,.])0{3,}(?![\d,.])|입력\s*$", t or "")
                or re.match(r"^\s*[•·\-*]?\s*(?:\(\s*예\s*시\s*\)|예\s*\))", t or ""))


_TERMS_SAID: dict = {}       # 작업본마다 마지막으로 알린 「첨부에 있는데 작업본에 없는 낱말」 목록(되풀이하지 않게)

def _fit_visible_cells(tb: "_Table", r0: int, c0: int, values: list) -> tuple[list, str]:
    """값 줄을 눈에 보이는 칸 차례로 맞춘다 — (격자 열에 맞춘 값 줄, 알림).
    사람은 합친 칸이 많은 표에서 칸을 「보이는 칸」 으로 센다. 값 수가 그 행의 보이는 칸 수(start 열부터, 합친 칸은 하나)와 같고
    격자 열 수와는 다르면 값 k 를 k 번째 보이는 칸에 놓는다. 위 행에서 내려 합친 칸 자리의 값은 비었거나 그 칸 글과 같을 때만 건너뛴다.
    표 밖으로 넘친 끝자리 빈 값은 뗀다. 12-07 캡스톤 표지: 「전두용 | 조교수 | 2437030 | 서원준」 을 한 줄로 넣지 못해 칸마다 따로 넣다
    걸음 한도에 걸려 본문을 못 썼다."""
    out, notes = [], 0
    for i, row in enumerate(values):
        r = r0 + i
        if not isinstance(row, list) or not (0 <= r < tb.nr):
            out.append(row)
            continue
        while len(row) > tb.nc - c0 and row and (row[-1] is None or str(row[-1]).strip() == ""):
            row = row[:-1]                                   # 표 밖 끝자리 빈 값
        cells, seen = [], set()
        for c in range(c0, tb.nc):
            cell = tb.covering(r, c)
            if cell is not None and id(cell) not in seen:
                seen.add(id(cell))
                cells.append(cell)
        if len(row) != len(cells) or len(row) == tb.nc - c0 or len(cells) == tb.nc - c0:
            out.append(row)
            continue
        grid = [None] * (tb.nc - c0)
        ok = True
        for v, cell in zip(row, cells):
            if cell["r"] < r:                                 # 위 행에서 내려 합친 칸 — 빈 값·같은 글만(덮어쓰지 않는다)
                if v is not None and str(v).strip() and str(v).strip() != _text(cell["xml"]).strip():
                    ok = False
                    break
                continue
            grid[cell["c"] - c0] = v
        if not ok:
            out.append(row)
            continue
        out.append(grid)
        notes += 1
    return out, (f"합친 칸이 있는 행 {notes}개는 값을 보이는 칸 차례로 넣었다" if notes else "")

def _cell_plan(tb: "_Table", r0: int, c0: int, values: list, dropped: list | None = None) -> dict:
    """set_cells 값 → {(칸 첫 행, 첫 열): 넣을 글}. 합친 칸은 그 칸의 첫 값만 받는다.
    빈 값(「」)은 글을 지우지 않는다 — 원본 표를 옮긴 값 줄에서 합친 칸의 나머지 자리가 빈 값으로 와 방금 넣은 값을 지웠다(10차: 대구광역시·472명이 사라짐).
    빈 값은 견본 글(OOO)만 비운다. 「〃」(위와 같음)·「←」(왼쪽과 같음)은 합치기 표시라 글로 넣지 않는다(아래 _merge_* 가 합친다)."""
    plan: dict = {}
    blanks: dict = {}
    for i, row in enumerate(values):
        for j, v in enumerate(row if isinstance(row, list) else [row]):
            if v is None:
                continue
            cell = tb.covering(r0 + i, c0 + j)
            if cell is None:
                continue
            if j == 0 and cell["r"] == r0 + i and cell["c"] < c0 and str(v).strip():
                # 값 줄 첫 자리가 왼쪽에서 합친 칸(라벨) 가운데 — 그 칸을 덮고 뒤 값이 한 칸씩 밀린다. 12-04 G 39차: 「학번」(1~2열 합침) 행에
                # start 2열로 넣어 「학번」 이 「확인 필요」, 2400000 자리가 「성명」 이 됐다. 글이 든 칸이면 아무것도 쓰지 않고 그 행의 칸을 보인다
                old_ = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cell["xml"], flags=re.S)).strip()
                if old_ and not _sample_text(old_):
                    # 고친 start 를 그대로 적는다 — 850번: 같은 인자를 되풀이하다 멈췄다(12-06 운영). 이 줄만 따로, 앞뒤 줄은 지금 열 그대로
                    row_ = row if isinstance(row, list) else [row]
                    fix_ = _covered_target(tb, r0 + i, c0, str(row_[0] if row_ else ""))
                    calls_ = []
                    if fix_:
                        if i:
                            calls_.append({"start": [r0 + 1, c0 + 1], "values": values[:i]})
                        calls_.append({"start": [fix_[0] + 1, fix_[1] + 1], "values": [row_]})
                        if i + 1 < len(values):
                            calls_.append({"start": [r0 + i + 2, c0 + 1], "values": values[i + 1:]})
                    raise EditError("아무것도 쓰지 않았다 — " + _covered_note(tb, r0 + i, c0)
                                    + (f" 이 줄은 {fix_[2]}({fix_[0] + 1}행 {fix_[1] + 1}열) 값이면 줄을 나눠 set_cells 를 "
                                       + " · ".join(json.dumps(x, ensure_ascii=False)[:300] for x in calls_) + " 로 따로 부른다." if fix_ else ""))
            key = (cell["r"], cell["c"])
            v = str(v)
            if _LEFT.match(v):
                continue
            if v.strip() and not hf.DITTO.match(v) and not _LEFT.match(v):
                # 두 칸 값을 한 칸에 이어 붙이며 합치기 표시가 글로 섞인 것(「〃 스마트e-자동차과」「ICT반도체전자계열 ←」) — 표시는 글이 아니다(11-14 12차 3-3 표)
                v2 = re.sub(r"^\s*[〃″]\s+|\s+[←◀]\s*$", "", v)
                v = v2 if v2.strip() else v
            if v.strip() == "":
                blanks.setdefault(key, cell)
                continue
            if cell["r"] < r0 and cell["c"] == c0 + j and dropped is not None and not hf.DITTO.match(v):
                # 위 행에서 세로로 합친 칸(묶음 이름 「경쟁력」 이 여러 행을 덮는 칸)의 덮인 자리에 다른 글 — 넣으면 묶음 전체의 이름이 바뀐다.
                # 같은 글이면 그대로 두고, 다르면 넣지 않고 알린다(이 행만 다른 이름이면 split 으로 풀고 넣는다 — 판단은 27B)
                old_v = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cell["xml"], flags=re.S)).strip()
                if old_v and not _sample_text(old_v):
                    if re.sub(r"\s+", "", v) != re.sub(r"\s+", "", old_v):
                        dropped.append((r0 + i, c0 + j, v, key, cell["cs"], "vcover"))
                    continue
            if (key not in plan and key != (r0 + i, c0 + j) and cell["r"] >= r0 and cell["c"] >= c0
                    and not hf.DITTO.match(v) and dropped is not None):
                # 합친 칸의 덮인 자리에 온 값인데 그 칸의 첫 자리도 이번 값 줄 안에 있다(그 자리에는 빈 값) — 그 칸 값이 아니라
                # 옆·아래 칸 값이 밀려 온 것이다. 12-07 캡스톤(대화 947): 「"", "", 2437037, 이름」 의 학번이 직위(급) 합친 칸(3~4열)의
                # 덮인 4열에 떨어져 직위 칸에 들어갔다. 넣지 않고 「넣지 않은 값」 으로 알려 맞는 칸을 짚게 한다
                dropped.append((r0 + i, c0 + j, v, key, cell["cs"], "shift"))
                continue
            if key in plan and not hf.DITTO.match(plan[key]):
                if dropped is not None and v.strip() and v.strip() != plan[key].strip():
                    dropped.append((r0 + i, c0 + j, v, key, cell["cs"]))   # 말없이 버리지 않는다 — 결과에 알린다(12-03 24차 B: 학번 값이 덮인 열로 가 사라짐)
                continue                                    # 합친 칸에 값이 둘 — 첫 값만(뒤 값이 덮지 않게)
            unit = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cell["xml"], flags=re.S)).strip()
            if _UNIT_ONLY.match(unit) and re.search(r"\d$", v.strip()):
                v = v.strip() + unit                        # 단위만 든 값 칸(「명」)에 숫자만 오면 단위를 살린다(12차: 「4,971」 만 남음)
            if cell["c"] > 0:
                left_ = tb.covering(cell["r"], cell["c"] - 1)
                if left_ is not None:
                    lk_ = (left_["r"], left_["c"])
                    lt_ = plan.get(lk_) or _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", left_["xml"], flags=re.S)).strip()
                    _id_value_check(lt_, v)
                    why_r = role_value_problem(lt_, v)
                    if why_r:
                        raise EditError("넣지 않았다 — " + why_r)
            plan[key] = v
    for key, cell in blanks.items():
        if key not in plan and _sample_text(_text(cell["xml"]).strip()):
            plan[key] = ""
    return plan


_ID_LABEL = re.compile(r"^\s*(?:학번|사번|교번|직번|학생\s*번호|주민(?:등록)?\s*번호|전화(?:\s*번호)?|연락처|휴대(?:폰|전화)(?:\s*번호)?|핸드폰|"
                       r"우편\s*번호|사업자(?:\s*등록)?\s*번호|계좌(?:\s*번호)?|팩스(?:\s*번호)?)\s*$")


def _id_value_check(label: str, value: str) -> None:
    """번호 칸(학번·사번·연락처…) 오른쪽에 번호가 아닌 글을 넣으면 막는다 — 12-04 G 47차: 「양식 예시값을 이번 자료 값으로」 안내에
    학번 칸(2400000)을 「컴퓨터정보과 16명 · 간호학과 12명(총 28명)」 으로 채웠다. 네 자리 넘는 숫자 줄이 있으면 번호로 본다."""
    if not _ID_LABEL.match(label or ""):
        return
    v = re.sub(r"확인\s*필요", "", str(value or ""))
    if len(v) > 60:                                          # 긴 글이 짧은 값 칸을 덮는 경우는 아래 「짧은 값」 관문이 더 맞게 알린다
        return
    if re.search(r"\d{4,}", v) or len(re.findall(r"[가-힣]", v)) < 2:
        return
    raise EditError(f"넣지 않았다 — 「{label.strip()}」 칸에는 번호가 들어간다(넣으려던 값 「{str(value)[:40]}」 은 번호가 아니다). "
                    "자료에 그 사람의 번호가 없으면 「확인 필요」 로 두고, 다른 내용(인원·소속 등)은 그 내용에 맞는 칸이나 본문에 쓴다.")


_ROLE_LABEL = re.compile(r"^\s*[^:：]{0,20}?(?:장|교수|담당자|책임자|위원|성\s*명|이\s*름)\s*(?:\([^)]*\))?\s*[:：]?\s*$")
_ORG_VALUE = re.compile(r"^[가-힣A-Za-z0-9·\s]{1,30}(?:학과|학부|팀|처|센터|대학|대학교|계열|사업단|본부|연구소|과)$")


def role_value_problem(label: str, value: str) -> str:
    """사람 칸(「학과(계열)장 :」「담당교수」「성명」)에 소속 이름(「컴퓨터정보과」)을 넣으려 하면 까닭 글, 아니면 빈 글.
    12-05 52차 E: 결재 칸 「학과(계열)장 :」 에 학과장 이름 대신 「컴퓨터정보과」 가 들어갔다(라벨의 「학과」 낱말에 끌림)."""
    lab = re.sub(r"#\d+$", "", re.sub(r"^(칸|입력):", "", str(label or ""))).strip()
    v = str(value or "").strip()
    if not lab or not v or "확인" in v or not _ROLE_LABEL.match(lab) or not _ORG_VALUE.match(v):
        return ""
    return (f"「{lab}」 은 사람 이름 칸인데 넣으려던 값 「{v[:30]}」 은 소속(학과·부서) 이름이다 — 자료에 그 사람 이름이 없으면 "
            "「확인 필요」 로 두고, 소속은 소속 칸이나 본문에 쓴다.")


_COUNT_U = r"명|건|개|곳|회|과목|개사|팀|기"
_MONEY_U = r"원|천원|백만원|만원|억원"


def _unit_kind(text: str, head: bool) -> str:
    """「참여 인원(명)」→count, 「집행액(천원)」→money (머리는 괄호 단위만), 값 「8,000,000원 (6.0%)」→money, 「31명」→count, 그 밖 ""."""
    t = str(text or "")
    if head:
        m = re.search(r"[(（]\s*([^)）]{1,4}?)\s*[)）]\s*$", t)
        u = m.group(1) if m else ""
        return "count" if re.fullmatch(_COUNT_U, u) else "money" if re.fullmatch(_MONEY_U, u) else ""
    if re.search(rf"\d[\d,.]*\s*(?:{_MONEY_U})(?![가-힣])", t):
        return "money"
    if re.search(rf"\d[\d,.]*\s*(?:{_COUNT_U})(?![가-힣])", t):
        return "count"
    return ""


def _check_unit_columns(tb: "_Table", r0: int, c0: int, values: list) -> None:
    """열 머리가 밝힌 단위(사람·건 수 / 금액)와 값의 단위가 어긋나면 넣지 않는다. 34차 A 한번에(11-24): 참여 인원을 모으지 않고
    월별 집행액 「8,000,000원 (6.0%)」 을 「참여 인원(명)」 열에 넣었고, 점검에서 서식 머리줄을 「집행액(원)」 으로 바꿨다."""
    if r0 == 0:
        return
    plain = lambda cv: _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv["xml"], flags=re.S)).strip()
    bad = []
    for i_row, row in enumerate(values):
        for j, v in enumerate(row if isinstance(row, list) else [row]):
            c = c0 + j
            if v is None or c >= tb.nc:
                continue
            hc = tb.covering(0, c)
            h = plain(hc) if hc is not None else ""
            near = re.sub(r"\s", "", (_col_head(tb, r0, c) or "").split("›")[-1])
            cur_c = tb.covering(r0 + i_row, c)
            cur_ = re.sub(r"\s", "", plain(cur_c)) if cur_c is not None else ""
            if re.fullmatch(r"\s*(?:[①-⑳\U000F02B1-\U000F02C4]|\d{1,2}[.)]?|[가-하][.)])\s*", str(v or "")) and \
                    len(re.findall(r"[가-힣]", re.sub(r"확인필요|입력|내용|기재", "", cur_))) >= 4:
                # 양식 이름이 든 칸을 번호만으로 덮음 — 「󰊱 정원 감축 및 학과구조 개편」 영역 칸이 「①」 이 되어 영역 이름이 사라졌다(12-27 v4 1227 요청 40)
                raise EditError(f"{r0 + i_row + 1}행 {c + 1}열에는 양식 이름 「{plain(cur_c)[:30]}」 이 있다 — 번호 「{str(v).strip()}」 만으로 덮지 않는다. "
                                "번호를 넣을 칸이면 그 오른쪽 칸을 짚고, 이 칸이 맞으면 이름과 번호를 함께 넣는다.")
            if cur_ == "단위" and \
                    re.fullmatch(r"[-−+]?\s*\d[\d,.]*\s*%?", str(v or "")):
                # 「단위」 자리표시 칸에 수(「명」 처럼 단위만 든 칸은 값과 합쳐 살리는 길이 따로 있다) — 머리줄이 표 가운데 있어 열 머리로는 못 알아봤다(12-27 v4 1227 요청 35: 요약표 「단위」→「23.7」, 값이 한 칸씩 밀림)
                raise EditError(f"{r0 + i_row + 1}행 {c + 1}열은 단위 칸(「{cur_}」)인데 「{str(v)[:20]}」 는 값이다. "
                                "값은 그 오른쪽 열(기준값·연차 값)부터 넣는다 — hwp_table_view {table, cell: [행, 열]} 로 그 행의 칸과 머리를 보고 열을 다시 짚는다.")
            if near == "단위" and re.fullmatch(r"[-−+]?\s*\d[\d,.]*\s*", str(v or "")):
                # 가운데 머리줄(표 안 작은 표)의 「단위」 열에 숫자 — 첫 행 머리만 보아 지나쳤다(12-25 v4 1225 요청 4: 「-」 단위 칸에 기준값 23.7 → 「- 23.7」)
                raise EditError(f"넣지 않았다 — {r0 + 1}행 {c + 1}열은 「단위」 열인데 「{str(v)[:20]}」 는 단위가 아니라 값이다. "
                                "값은 그 오른쪽 열(기준값·연차 값)에 넣는다 — 왼쪽 라벨 칸이 여러 열을 합친 칸이면 열 번호가 밀린다. "
                                "hwp_table_view {table, cell: [행, 열]} 로 그 행의 칸과 머리를 보고 열을 다시 짚는다.")
            if re.sub(r"\s", "", h) == "단위" and len(re.sub(r"\s", "", str(v))) > 8:
                # 「단위」 열에 지표 이름 같은 긴 글 — 합친 라벨 칸 때문에 열 번호를 하나 밀어 짚었다(12-13 v4 회차 12 요청 33 표159)
                raise EditError(f"넣지 않았다 — {r0 + 1}행 {c + 1}열은 「단위」 열인데 「{str(v)[:30]}」 는 단위가 아니다. "
                                "왼쪽 라벨 칸이 여러 열을 합친 칸이면 열 번호가 밀린다 — hwp_table_view {table, cell: [행, 열]} 로 "
                                "그 행의 칸과 머리를 보고 열을 다시 짚는다.")
            hk, vk = _unit_kind(h, True), _unit_kind(str(v), False)
            if hk and vk and hk != vk:
                bad.append((h, str(v)))
    if bad:
        h, v = bad[0]
        what = "사람·건 수" if _unit_kind(h, True) == "count" else "금액"
        raise EditError(f"넣지 않았다 — 「{h}」 열은 {what} 열인데 「{v[:30]}」 처럼 단위가 다른 값이 {len(bad)}칸이다. "
                        "서식의 열 머리는 바꾸지 않는다. 그 열 항목의 값을 모아 넣는다(예: aggregate_facts 의 sum 에 그 열 항목을 넣어 다시 묶는다). "
                        "근거에 없으면 「확인 필요」.")


def _skip_head(tb: "_Table", r0: int, values: list, overwrite: bool = False):
    """표의 머리줄(라벨만 든 행) 위에 값을 넣으려 하면 그 아래 값 행부터 넣는다 → (r0, values, 알림).
    머리줄로 보는 행: 칸마다 짧은 라벨 글이 있고 필드가 없으며, 바로 아래 행이 비었거나 값 칸 필드·견본 글만 든 행.
    값 첫 줄이 머리줄 글과 같으면(머리줄을 다시 적어 보낸 것) 그 줄은 버린다. 11-15 실사용: 출장 보고 경비 표의
    「항목 | 금액(원) | 비고」 머리줄에 첫 값 행 「교통비 | 확인 필요」 가 덮였다(시작 칸을 [1, 1] 로 둔 채 보냄). overwrite 면 그대로."""
    if overwrite or r0 + 1 >= tb.nr or not values:
        return r0, values, ""
    plain = lambda cv: _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv["xml"], flags=re.S)).strip()

    def row_cells(r):
        out, seen = [], set()
        for c in range(tb.nc):
            cv = tb.covering(r, c)
            if cv is not None and id(cv) not in seen and cv["r"] == r:
                seen.add(id(cv))
                out.append(cv)
        return out
    head = row_cells(r0)
    texts = [plain(cv) for cv in head]
    if not head or any("fieldBegin" in cv["xml"] for cv in head) or not all(t and len(t) <= 14 and not re.fullmatch(r"[\d,.\s%]+", t) for t in texts):
        return r0, values, ""
    below = row_cells(r0 + 1)
    # 아래 행이 이미 값으로 찬 행이면 밀어 넣지 않는다 — 34차 A 한번에(11-24): 머리줄 글을 바꾸려던 「집행액(원)」 이
    # 아래로 밀려 3월 값 칸을 덮었다. 필드 칸이라도 글이 든 칸은 값이다
    if not below or not all(not plain(cv) or _sample_text(plain(cv)) for cv in below):
        return r0, values, ""
    first = values[0] if isinstance(values[0], list) else [values[0]]
    norm = lambda t: re.sub(r"\s+", "", str(t or ""))
    if [norm(x) for x in first] == [norm(t) for t in texts[:len(first)]]:
        return r0 + 1, values[1:] or values, " · 값 첫 줄이 머리줄과 같아 빼고 그 아래부터 넣음"
    return r0 + 1, values, " · 머리줄(" + " | ".join(texts[:4]) + ")은 두고 그 아래 행부터 넣음"


def _realign_row(tb: "_Table", r0: int, c0: int, values: list):
    """값 한 줄이 그 행의 칸 수와 꼭 맞는데 시작 열을 한 칸 밀려 짚었으면 행 첫 칸부터 칸마다 하나씩 넣게 바꾼다 → (values, c0, 알림).
    시작 열 왼쪽 칸이 모두 값 자리(비었거나 단위 「명」 만)이고, 그대로 넣으면 표 밖으로 넘치거나 합친 칸 하나에 값 둘이 겹칠 때만.
    11-14 12차 대학 현황 「명 | 명 | 명 | 명 | 명(합침) | 명」 행을 2열부터 넣어 값이 한 칸씩 밀리고 「472」 가 사라짐."""
    if len(values) != 1 or not isinstance(values[0], list) or c0 < 1 or r0 >= tb.nr:
        return values, c0, ""
    row = values[0]
    cells, seen = [], set()
    for c in range(tb.nc):
        cv = tb.covering(r0, c)
        if cv is not None and id(cv) not in seen:
            seen.add(id(cv))
            cells.append(cv)
    if not cells or any(cv["r"] != r0 for cv in cells):
        return values, c0, ""
    slot = lambda cv: (lambda t: not t or bool(_UNIT_ONLY.match(t)) or _sample_text(t))(
        _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv["xml"], flags=re.S)).strip())
    left = [cv for cv in cells if cv["c"] < c0]
    if not left or not all(slot(cv) for cv in left):
        return values, c0, ""
    vals = [v for v in row]
    over = c0 + len(vals) > tb.nc
    hit: dict = {}
    for j, v in enumerate(vals):
        if c0 + j < tb.nc and v is not None and str(v).strip():
            hit.setdefault(id(tb.covering(r0, c0 + j)), []).append(v)
    clash = any(len(x) > 1 for x in hit.values())
    if not (over or clash):
        return values, c0, ""
    if len(vals) == tb.nc and over:
        return [vals], 0, f" · 값 {len(vals)}개가 표 열 수와 같아 {r0 + 1}행 1열부터 넣음"
    filled = [v for v in vals if v is not None and str(v).strip() != ""] if len(vals) != len(cells) else vals
    if len(filled) != len(cells):
        return values, c0, ""
    grid: list = [None] * tb.nc
    for cv, v in zip(cells, filled):
        grid[cv["c"]] = v
    return [grid], 0, f" · 값 {len(cells)}개가 {r0 + 1}행 칸 수와 같아 1열부터 칸마다 넣음(시작 열이 한 칸 밀려 있었다)"


def _cell_text(tb: "_Table", r: int, c: int) -> str:
    cv = tb.covering(r, c)
    if cv is None or cv["r"] != r or cv["c"] != c:
        return ""
    return _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv["xml"], flags=re.S)).strip()


def _col_head(tb: "_Table", r: int, c: int, cs: int = 1) -> str:
    """칸 (r, c~c+cs-1) 위쪽 행에서 같은 열을 덮는 글 칸들 — 「재학생 › 정원 내」 꼴. 숫자·단위만 든 칸(값 칸)은 머리로 치지 않는다.
    12-10 v4 요청 5: 머리 두 줄(7칸)과 값 줄(합친 칸 때문에 6칸)이 어긋난 대학 현황 표에서 어느 값 칸이 어느 머리 밑인지
    칸을 하나씩 열어 보다(25걸음) 서식 칸을 쪼개고 걸음 한도에 닿았다."""
    got: list[str] = []
    for rr in range(r - 1, -1, -1):
        for cc in range(c, c + cs):
            x = tb.covering(rr, cc)
            if x is None or x["r"] + x["rs"] > r:
                continue
            t_ = _shown(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", x["xml"], flags=re.S)).strip()
            if not t_ or re.fullmatch(r"[\d.,\s%()~\-명원개건회천만억]*", t_) or t_ in got:
                continue
            got.append(t_[:16])
            break
        if len(got) >= 2:
            break
    return " › ".join(reversed(got))


def _covered_note(tb: "_Table", r: int, c: int) -> str:
    """짚은 자리가 합친 칸에 덮여 있으면 그 행의 실제 칸 목록 — 「학번」 라벨(1~2열 합침)의 2열을 짚어 라벨을 값으로 바꿨다(12-03 21차 B)."""
    cv = tb.covering(r, c)
    if cv is None or (cv["r"] == r and cv["c"] == c):
        return ""
    cells, k = [], 0
    while k < tb.nc:
        x = tb.covering(r, k)
        if x is None:
            k += 1
            continue
        if x["r"] == r:
            t_ = _cell_shown(x["xml"], 16)
            hd_ = _col_head(tb, r, x["c"], x["cs"])
            cells.append(f"{x['c'] + 1}열 「{t_}」" + (f"(합침 {x['rs']}×{x['cs']})" if x["rs"] * x["cs"] > 1 else "")
                         + (f"[머리 {hd_}]" if hd_ else ""))
        k = x["c"] + x["cs"]
    return (f"{r + 1}행 {c + 1}열은 {cv['r'] + 1}행 {cv['c'] + 1}열 칸(합침 {cv['rs']}×{cv['cs']})에 덮인 자리다 — 그 행의 칸: " + " · ".join(cells)
            + ". 값을 넣을 칸의 열 번호로 다시 짚는다.")


def _covered_target(tb: "_Table", r: int, c: int, value: str = "") -> tuple[int, int, str] | None:
    """덮인 자리 (r, c)를 짚었을 때 뜻이 분명한 실제 칸 — (행, 열, 칸 이름) 또는 None(분명하지 않으면 지금처럼 멈춘다).
    12-06 운영 300요청: 덮인 자리를 짚어 20번 막히고 850번은 같은 인자를 되풀이하다 멈췄다. 두 꼴만 고쳐 짚는다.
    ① 라벨(짧은 글)이 합친 칸의 덮인 자리 — 표 보기(hwp_table_view)의 칸 차례로 센 c번째 칸이 바로 그 라벨 다음 칸일 때만
      (「학번」 1~2열 합침 행의 2열 → 3열 값 칸). 두 셈(실제 열·보이는 칸 차례)이 같은 칸을 가리키니 어느 뜻으로 짚었어도 맞다.
    ② 행 끝까지 덮은 넓은 칸(본문 칸) — 그 행에 그 칸 하나뿐이고 넣을 값이 글(20자 넘음)이거나 칸이 비었을 때 그 칸 첫 자리."""
    cv = tb.covering(r, c)
    if cv is None or (cv["r"] == r and cv["c"] == c):
        return None
    old = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv["xml"], flags=re.S)).strip()
    seen, k = [], 0
    while k < tb.nc:
        x = tb.covering(r, k)
        if x is None:
            return None
        seen.append(x)
        k = x["c"] + x["cs"]
    nxt_c = cv["c"] + cv["cs"]
    if nxt_c >= tb.nc:
        # ② 넓은 칸이 행 끝까지 — 그 행의 오른쪽에 다른 칸이 없다
        if cv["c"] <= c and (not old or _sample_text(old) or len(str(value).strip()) > 20):
            return (cv["r"], cv["c"], "그 자리를 덮은 합친 칸")
        return None
    if cv["r"] != r or cv["rs"] != 1 or not old or _sample_text(old) or len(old) > 20 or "확인 필요" in old:
        return None
    nx = tb.covering(r, nxt_c)
    if nx is None or nx["r"] != r or c >= len(seen) or seen[c] is not nx:
        return None
    return (r, nxt_c, f"「{old[:12]}」 라벨 다음 값 칸")


def _cells_edit(data: bytes, a: dict, cells: list) -> tuple[bytes, str]:
    """떨어진 칸 여럿을 메모리에서 차례로 넣는다 — 파일 읽기·다듬기·저장·뒷점검은 부르는 쪽(apply)이 한 번만.
    칸마다 따로 저장하던 첫 판은 46칸에 254초(12-10 v4 요청 4). 못 넣은 칸은 까닭과 함께 알리고 나머지는 넣는다.
    문서도 한 번만 열고 한 번만 묶는다 — 칸마다 풀고 묶어 42칸에 연산만 19초(12-22 v4 요청 4). 못 넣은 칸은 그 칸 앞 상태로 되돌린다."""
    doc, notes, done = _Doc(data), [], 0
    for r, c, v in cells:
        one = {k: x for k, x in a.items() if k not in ("cells", "start", "values")}
        one.update({"start": [r, c], "values": [[v]]})
        snap = (dict(doc.secs), doc.hdr.xml, doc.hpf, dict(doc.added))
        try:
            doc, msg = table_edit(doc, one)
            done += 1
            notes.append(f"{r}행 {c}열: " + msg.split(" — 지금 ")[0][:160])
        except EditError as e:
            if (dict(doc.secs), doc.hdr.xml, doc.hpf, dict(doc.added)) != snap:     # 반쯤 바뀐 채 멈췄으면 그 칸 앞으로
                doc.secs, doc.hpf, doc.added = snap[0], snap[2], snap[3]
                doc.hdr.xml = snap[1]
                doc = _Doc(doc.pack())
            notes.append(f"{r}행 {c}열: 넣지 않았다 — {str(e)[:200]}")
    out = doc.pack() if done else data
    if not done:
        raise EditError("cells 의 칸을 하나도 넣지 못했다:\n" + "\n".join(notes[:12]))
    return out, (f"떨어진 칸 {len(cells)}개 가운데 {done}개를 넣었다.\n" + "\n".join(notes)
                 + ("\n안 들어간 칸은 위 까닭대로 고쳐 다시 부른다." if done < len(cells) else ""))


def _check_column_count(tb: "_Table", r0: int, c0: int, values: list) -> None:
    """한 열만(값 줄마다 칸 하나) 넣는데 그 아래 행들의 다른 열이 이미 채워져 있고, 채워진 행 수와 값 수가 다르면 막는다.
    월별 표에서 활동·근거 열을 따로따로 넣다 값 22개를 21행에 넣어 인원·근거 문서가 한 칸씩 밀린 채 끝났다(11-21 결과보고서 3차).
    판단은 에이전트가 — 행마다 칸을 다 담아 다시 주거나 개수를 맞춘다."""
    if len(values) < 3 or any(isinstance(r, list) and len(r) != 1 for r in values):
        return
    filled = 0
    for r in range(r0, tb.nr):
        if not any(_cell_text(tb, r, c) for c in range(tb.nc) if c != c0):
            break
        filled += 1
    # 개수가 한두 개만 어긋날 때가 밀림이다(22개를 21행에). 위 몇 행만 채우는 것(4개를 11행 가운데 위 4행에)은 막지 않는다 —
    # 12-10 v4 요청 1: 지표 이름 4개를 막혀 칸마다 한 걸음씩 넣었다
    if filled >= 3 and filled != len(values) and abs(filled - len(values)) <= 2:
        raise EditError(f"{c0 + 1}열 하나에 값 {len(values)}개를 넣으려는데, 다른 열이 채워진 행은 {r0 + 1}행부터 {filled}개다 — "
                        "이대로 넣으면 행과 값이 어긋난다(한 칸씩 밀림). 행마다 칸을 다 담은 줄([[칸1, 칸2, …], …])로 다시 주거나, "
                        "값 수를 채워진 행에 맞춘다. 행을 늘리거나 줄여야 하면 add_rows·delete_rows 를 먼저 한다(일부러 다르게 넣으려면 overwrite: true).")


_BOX_OPT = re.compile(r"([□☐■☑▣✔✓])\s*([^□☐■☑▣✔✓]*)")
_BOX_ON = "■☑▣✔✓"
_PAREN_SLOT = re.compile(r"[(（]\s*(?:0{2,}\s*[가-힣]{1,6}|[가-힣]{1,8}명|[가-힣]{0,6}[○◯OＯ]{2,}[가-힣]{0,6})\s*[)）]")
_ZERO_COUNT = re.compile(r"(?<![\d,.])0\s*(?:개|명|건|회|팀|곳|과목|학점|원)(?![가-힣])")


def table_leftovers(tb: "_Table") -> list[str]:
    """표에 남은 양식 자리 — 고르지 않은 □ 체크 칸 묶음, 고른 항목(■)의 괄호 자리표시(「(교과목명)」「(00계열)」),
    자리표시 숫자 그대로인 칸(「0 개 / 0 명」). 판단·채우기는 에이전트가 한다(hwp_replace 로 「□ 항목」→「■ 항목」).
    12-07 캡스톤 결과보고서(대화 947): 「구 분」 □ 칸을 하나도 고르지 않았고 「작품수/학생수」 는 「0 개 / 0 명」 그대로 끝났다.
    □ 가 하나뿐이거나 뒤 글이 긴 칸은 글머리표(「□ 추진 배경」)라 체크 칸으로 보지 않는다."""
    plain = lambda cv: _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv["xml"], flags=re.S)).strip()
    rows: dict = {}
    for cv in tb.cells:
        rows.setdefault(cv["r"], []).append(cv)
    out = []
    for r in sorted(rows):
        opts = []                                        # (칸, 표시, 항목 글)
        for cv in sorted(rows[r], key=lambda x: x["c"]):
            for m in _BOX_OPT.finditer(plain(cv)):
                opts.append((cv, m.group(1), m.group(2).strip()))
        if len(opts) >= 2 and all(0 < len(t) <= 30 for _c, _b, t in opts):
            on = [t for _c, b, t in opts if b in _BOX_ON]
            if not on:
                out.append(f"{r + 1}행 □ 체크 칸을 하나도 고르지 않았다(" + " · ".join(f"□ {t[:16]}" for _c, _b, t in opts[:6]) + ")")
            for t in on:
                if _PAREN_SLOT.search(t):
                    out.append(f"{r + 1}행 고른 항목 「■ {t[:24]}」 의 괄호 자리표시가 그대로다")
        for cv in rows[r]:
            t = plain(cv)
            if t and _ZERO_COUNT.search(t) and not re.search(r"[1-9]", t) and len(t) <= 40:
                out.append(f"{r + 1}행 {cv['c'] + 1}열 「{t[:20]}」 은 양식 자리표시 숫자 그대로다")
    return out


def changed_tables(before: bytes, after: bytes) -> set[int]:
    """이번에 글이 바뀐 표 번호 — 시작 때 작업본의 어느 표와도 글이 같지 않은 표(표가 늘어 번호가 밀려도 글로 견준다)."""
    try:
        db_, da_ = _Doc(before), _Doc(after)
        seen = {_text(_table_xml(db_, t)) for t in list_tables(db_)}
        return {t["no"] for t in list_tables(da_) if _text(_table_xml(da_, t)) not in seen}
    except Exception:
        return set()


def form_leftovers(data: bytes, limit: int = 8, only: set[int] | None = None) -> list[str]:
    """작업본 표의 table_leftovers — 끝내기 전 되짚기 재료(「표N: …」). only: 이 번호의 표만(이번 요청에서 바뀐 표)."""
    try:
        doc = _Doc(data)
        out = []
        for t in list_tables(doc):
            if only is not None and t["no"] not in only:
                continue
            try:
                tb = _Table(_table_xml(doc, t))
            except Exception:
                continue
            out += [f"표{t['no']} " + x for x in table_leftovers(tb)]
        return list(dict.fromkeys(out))[:limit]
    except Exception:
        return []


LEFTOVER_TIP = ("고를 항목은 hwp_replace 로 「□ 항목」→「■ 항목」(괄호 안 자리표시도 자료 값으로 함께, 예: find 「□ 항목 (자리표시)」 replace 「■ 항목 (값)」), "
                "자리표시 숫자는 자료의 값으로 바꾼다. 자료에 없으면 그대로 두고 끝내는 말에 남은 칸을 적는다")


def _gap_note(tb: "_Table", r0: int, c0: int, values: list) -> str:
    """이번에 쓴 행들에서 빈 칸이 둘 이상인 열이 있는데 같은 열 다른 행(이번에 쓴 행)에는 글이 있으면 알린다 — 연번·구분 열을 빼고
    3열부터 넣어 5행부터 연번·구분이 빈 칸으로 남던 것(11-14 13차 교원 표), 원본의 가로 합침 「←」 를 빈 값으로 보내 빈 칸이 남던 것(14차 3-1 표).
    판단과 채우기는 에이전트가 한다."""
    width = max((len(r) if isinstance(r, list) else 1) for r in values) if values else 0
    rows = [r for r in range(r0, min(r0 + len(values), tb.nr))]
    if len(rows) < 3:
        return ""
    out = []
    for c in range(tb.nc):
        own = [(r, tb.covering(r, c)) for r in rows]
        own = [(r, cv) for r, cv in own if cv is not None and cv["r"] == r and cv["c"] == c]
        txt = {r: _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv["xml"], flags=re.S)).strip() for r, cv in own}
        empty = [r for r in txt if not txt[r]]
        if empty and len(empty) < len(txt) and len(empty) >= 2:
            out.append((c, empty))
    if not out:
        return ""
    head = lambda c: (lambda cv: _text(cv["xml"]).strip()[:10] if cv else "")(tb.covering(0, c))
    parts = [f"{e[0] + 1}~{e[-1] + 1}행 {c + 1}열(「{head(c)}」)" for c, e in out[:4]]
    return (" · 빈 칸이 남았다: " + ", ".join(parts) + " 이 비었다(같은 열 다른 행에는 값이 있다) — 값이 있으면 넣고, "
            "원본에서 왼쪽·위 칸과 합친 자리면 그 칸 값을 「←」·「〃」 로 다시 준다")


# 서식 표의 번호 칸(「①」「2.」「1)」「(1)」「가.」「□」) — 사업비 표처럼 번호만 박힌 칸에 「① 규정 및 …」 처럼 그 번호로 시작하는 이름을
# 넣는 것은 라벨 덮기가 아니다. 이것까지 막아 4.2 사업비 표 채우기가 통째로 거절되고 에이전트가 같은 호출을 되풀이했다(11-19 특성화 v2 81·82번)
_MARKER = re.compile(r"^(?:[\u2460-\u2473\u3251-\u325f]|\(?\d{1,2}[.)]|[가-하][.)]|\([가-하\d]{1,2}\)|[□○◦▪•■◇◆※-])$")


_FORM_LABEL = re.compile(r"^\s*(?:성\s*명|이\s*름|학\s*번|사\s*번|소\s*속|학\s*과|전\s*공|학\s*년|직\s*위|직\s*급|직\s*책|연락처|전화(?:\s*번호)?|"
                         r"휴대(?:폰|전화)|이메일|e-?mail|기\s*간|일\s*시|일\s*자|장\s*소|주\s*소|프로그램명|사업명|과제명|팀\s*명|담당자|"
                         r"부\s*서|지도\s*교수|생년월일|서\s*명)\s*[:：]?\s*$", re.I)


def _value_field(xml: str) -> bool:
    """값 칸 필드(「칸:…」 같은 이름 있는 누름틀)가 든 칸인가. 작업본을 열 때 문단마다 붙는 「문단:N」 누름틀은 라벨 칸에도 있어 값 자리의 표시가 아니다.
    12-07 캡스톤(대화 947): 그것을 값 칸 필드로 보아 라벨 검사를 건너뛰어 「산업체인사」「산업체명/직위(급)」 머리 칸이 값으로 덮였다."""
    return any(not n.startswith("문단:") for n in re.findall(r'<hp:fieldBegin\b[^>]*\bname="([^"]*)"', xml or ""))


def _filled_fills(hdr_xml: str) -> set:
    """바탕색이 든 borderFill id. 서식 머리 칸(라벨)은 흔히 바탕색이 있고 그 옆·아래 값 칸은 없다."""
    out = set()
    for m in re.finditer(r'<hh:borderFill\b[^>]*\bid="(\d+)"(.*?)</hh:borderFill>', hdr_xml or "", re.S):
        fc = re.search(r'<hc:winBrush\b[^>]*\bfaceColor="([^"]+)"', m.group(2))
        if fc and fc.group(1).lower() not in ("none", "#ffffff", "#ffffffff"):
            out.add(m.group(1))
    return out


def _bf(cell: dict | None) -> str:
    m = re.match(r'<hp:tc\b[^>]*\bborderFillIDRef="(\d+)"', (cell or {}).get("xml") or "")
    return m.group(1) if m else ""


def _label_old(cell: dict | None, v, fills: set) -> str:
    """값 v 가 덮을 칸의 글이 서식 라벨이면 그 글, 아니면 빈 글(빈 칸·견본 글·단위·같은 글·값 칸 필드·번호 칸 잇기).
    작업본 칸에는 문단마다 「문단:N」 누름틀이 붙어 옛 값과 라벨을 글만으로 가르기 어렵다 — 그런 칸은 바탕색 칸(머리 칸)만 라벨로 본다."""
    if cell is None:
        return ""
    v = str(v if v is not None else "")
    old = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cell["xml"], flags=re.S)).strip()
    if not old or old == v.strip() or _sample_text(old) or _UNIT_ONLY.match(old) or hf.DITTO.match(v) or not v.strip():
        return ""
    if _value_field(cell["xml"]):
        return ""                                           # 값 칸 필드가 든 칸은 값 자리다
    if re.fullmatch(r"[-−+]?\s*\d[\d,.]*\s*%?(?:\s*\(\s*\d[\d,.]*\s*%?\s*\))?", old):
        return ""                                           # 숫자만 든 칸은 옛 값이다 — 「104」 를 라벨로 보아 고친 값 「25」 를 넣지 못하고 되풀이했다(12-25 v4 1225 요청 4)
    if _MARKER.match(old) and re.sub(r"\s+", "", v).startswith(re.sub(r"\s+", "", old)):
        return ""                                           # 번호 칸(「①」「2.」)을 그 번호로 시작하는 항목 이름으로 채움 — 덮기가 아니라 잇기
    if "fieldBegin" in cell["xml"] and _bf(cell) not in fills:
        return ""                                           # 문단 누름틀만 든 바탕색 없는 칸 — 옛 값을 고쳐 쓰는 것일 수 있다
    return old


def _unit_column(tb: "_Table", r: int, c: int, nc: int) -> bool:
    """(r, nc) 가 머리줄 아래 단위 열의 한 칸인가 — 위나 아래 칸도 단위만 들었고, 첫 행에 c·nc 열 머리 글이 따로 있다.
    12-23 v4 재회차 요청 35: 지표 총괄표(번호|지표명|단위|…)에서 지표 이름을 고치자 이름 칸을 라벨로 보고 값을 옆 단위 칸
    「점」 에 넣어 표가 한 칸씩 밀렸다. 라벨 옆 단위 칸(「계열 수 | 개」)은 머리줄 아래 단위 열이 아니다."""
    if r < 1:
        return False
    hc, hn = tb.covering(0, c), tb.covering(0, nc)
    if hc is None or hn is None or hc is hn:
        return False
    tc = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", hc["xml"], flags=re.S)).strip()
    tn = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", hn["xml"], flags=re.S)).strip()
    if not tc or not tn or _UNIT_ONLY.match(tn):
        return False
    for rr in (r - 1, r + 1):
        if 1 <= rr < tb.nr:
            nb = tb.covering(rr, nc)
            if nb is not None and _UNIT_ONLY.match(_text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", nb["xml"], flags=re.S)).strip()):
                return True
    return False


def _head_row_down(tb: "_Table", plan: dict, fills: set) -> list:
    """한 행에 넣을 값이 모두 바탕색 서식 머리 칸을 덮고, 칸마다 바로 아래에 같은 꼴의 바탕색 없는 빈 칸이 있으면 값을 그 아래 행으로 옮긴다.
    옮긴 알림 목록을 돌려준다. 12-07 캡스톤(대화 947): 참여구성원 묶음 가운데의 머리 행 「산업체인사 | 산업체명/직위(급)」 에
    산업체 인사 값을 넣어 머리 글이 사라졌다(값 자리는 바로 아래 빈 행)."""
    rows: dict = {}
    for (r, c), v in plan.items():
        if v is not None and str(v).strip():
            rows.setdefault(r, []).append((c, v))
    out = []
    for r, items in sorted(rows.items()):
        moves = []
        for c, v in items:
            cell = tb.covering(r, c)
            old = _label_old(cell, v, fills)
            if not old or _bf(cell) not in fills:
                moves = []
                break
            br = cell["r"] + cell["rs"]
            below = tb.covering(br, cell["c"]) if br < tb.nr else None
            bt = _cell_text(tb, br, cell["c"]) if below is not None else ""
            if (below is None or below["r"] != br or below["c"] != cell["c"] or below["cs"] != cell["cs"] or _bf(below) in fills
                    or (br, cell["c"]) in plan or (bt and not _sample_text(bt))):
                moves = []
                break
            moves.append(((r, c), (br, cell["c"]), v, old))
        if r < 1 or len(moves) < 2:
            continue                                        # 표 첫 행(머리줄 고쳐 쓰기는 _skip_head·overwrite 몫)·칸 하나는 옛 값 고쳐 쓰기와 가르기 어렵다
        for src, dst, v, _o in moves:
            del plan[src]
            plan[dst] = v
        if moves:
            out.append(f"{r + 1}행 " + "·".join(f"「{o[:12]}」" for _s, _d, _v, o in moves)
                       + f" 은 서식 머리 칸이라 값을 그 아래 {moves[0][1][0] + 1}행 같은 칸에 넣음(머리 글은 그대로)")
    return out


DELETE_CONSENT = r"지워|지우|지운|삭제|빼\s*줘|빼\s*주|빼고|빼라|없애|제거|줄여"
STRUCT_CONSENT = DELETE_CONSENT + r"|나눠|나누|쪼개|분리|칸\s*(?:을|를)?\s*늘"


def orphaned_head(data: bytes, table, row, count=1) -> str:
    """행 지우기가 서식 머리 행의 값 행을 없애는가 — 바로 위 행이 바탕색 머리 칸(둘 이상)이고, 지우는 첫 행이 그 칸들 아래 같은 꼴의
    바탕색 없는 값 칸이며, 지운 뒤에는 그 머리 아래 값 행이 남지 않으면 머리 글(「a | b」)을, 아니면 빈 글.
    _head_row_down 과 같은 머리 행·값 행 모델이다(그쪽은 값을 넣을 때, 이쪽은 행을 지울 때).
    12-08 대화 947: 「산업체인사는 비워 두고 머리 칸은 양식 그대로」 인데 산업체인사 값 행(13행)을 delete_rows 로 지웠다."""
    try:
        doc = _Doc(data)
        t = _pick_table(doc, table)
        tb = _Table(_table_xml(doc, t))
        fills = _filled_fills(doc.hdr.xml)
        r0 = _idx(row, "row")
        n = max(1, int(count or 1))
    except Exception:
        return ""
    if r0 < 1 or r0 >= tb.nr or not fills:
        return ""

    def own(r: int) -> list:
        out_ = []
        for c in range(tb.nc):
            cell = tb.covering(r, c)
            if cell is not None and cell["r"] == r and cell["c"] == c:
                out_.append(cell)
        return out_

    heads = [c for c in own(r0 - 1) if c["rs"] == 1 and _bf(c) in fills]
    if len(heads) < 2:
        return ""

    def value_row(r: int) -> bool:
        for h in heads:
            v = tb.covering(r, h["c"]) if r < tb.nr else None
            if v is None or v["r"] != r or v["c"] != h["c"] or v["cs"] != h["cs"] or _bf(v) in fills:
                return False
        return True

    if not value_row(r0) or (r0 + n < tb.nr and value_row(r0 + n)):
        return ""
    return " | ".join(_cell_text(tb, h["r"], h["c"]).strip() for h in heads)[:60]


_ITEM_MARK = re.compile(r"^\s*(?:[①-⑳]|\(?\d{1,2}[.)]|[가-하][.)])\s*")


def _check_labels(tb: "_Table", plan: dict, overwrite: bool = False, fills: set | None = None) -> list:
    """서식 라벨 칸을 값으로 덮는가 — 덮으려는 값을 라벨 오른쪽 값 칸으로 옮긴다(옮긴 것 목록을 돌려준다).
    열을 한 칸 잘못 짚어 「계열 수」「본교/분교」 라벨을 값으로 덮고, 값 칸에는 단위 「개」 만 남던 것(10차 대학 현황 표).
    11차: 거절만 하자 에이전트가 곧바로 overwrite 로 덮어 같은 결과가 났다 — 값 자리가 분명한 라벨(오른쪽이 단위만 든 칸,
    또는 오른쪽 칸에 그 라벨 이름의 값 칸 필드 「칸:라벨」)은 overwrite 여도 덮지 않고 값 칸으로 옮겨 넣는다.
    오른쪽이 그냥 빈 칸인 라벨은 값 자리가 덜 분명해 overwrite 가 아니면 넣지 않고 알린다."""
    bad, moved = [], []
    fills = fills or set()
    if not overwrite and fills:
        moved += _head_row_down(tb, plan, fills)            # 머리 행을 통째로 덮으려 했으면 값을 그 아래 빈 행으로
    for (r, c), v in list(plan.items()):
        cell = tb.covering(r, c)
        old = _label_old(cell, v, fills)
        if not old:
            continue
        nc = c + cell["cs"]
        if nc >= tb.nc:
            # 행 끝 라벨 칸은 오른쪽이 없어 그냥 지나갔다 — 머리 행 「… | 결손인원 | 모수」 의 「모수」 가 값 「2,161명」 으로 덮였다
            # (12-26 v4 1226 요청 16). 바탕색 머리 칸이고 아래가 바탕색 없는 값 칸이면 막는다
            br0 = cell["r"] + cell["rs"]
            below0 = tb.covering(br0, cell["c"]) if br0 < tb.nr else None
            if (not overwrite and r >= 1 and _bf(cell) in fills and below0 is not None and _bf(below0) not in fills
                    and "fieldBegin" not in cell["xml"]):
                bad.append(f"{r + 1}행 {c + 1}열 「{old[:12]}」(바탕색 서식 머리 칸 — 값 자리는 그 아래 {br0 + 1}행)")
            continue
        right = tb.covering(r, nc)
        if right is None or right is cell:
            continue
        br_ = cell["r"] + cell["rs"]
        below_ = tb.covering(br_, cell["c"]) if br_ < tb.nr else None
        # 바탕색 머리 칸 옆·아래에 바탕색 없는 값 칸 — 라벨이 분명하다(첫 행 머리줄 고쳐 쓰기는 빼고)
        shaded = r >= 1 and _bf(cell) in fills and (_bf(right) not in fills or (below_ is not None and _bf(below_) not in fills))
        if "fieldBegin" in cell["xml"] and not shaded:
            continue
        if (right["r"], right["c"]) in plan:
            # 오른쪽 칸도 함께 쓰는 줄(값 행을 통째로 다시 쓰기)은 지나간다 — 바탕색 머리 칸만은 덮지 않는다
            if shaded and not overwrite:
                bad.append(f"{r + 1}행 {c + 1}열 「{old[:12]}」(바탕색 서식 머리 칸 — 값 자리는 그 옆이나 아래 빈 칸)")
            continue
        rt = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", right["xml"], flags=re.S)).strip()
        names = {re.sub(r"\s+", "", re.sub(r"#\d+$", "", m.group(1)))
                 for m in re.finditer(r'<hp:fieldBegin\b[^>]*\bname="칸:([^"]+)"', right["xml"])}
        owned = re.sub(r"\s+", "", old) in names
        if rt and re.sub(r"\s+", "", rt) == re.sub(r"\s+", "", v):
            del plan[(r, c)]                                # 같은 값이 이미 라벨 오른쪽 값 칸에 있다 — 거듭 보낸 값이 라벨을 덮지 않게
            moved.append(f"{r + 1}행 {c + 1}열 「{old[:12]}」 은 라벨이고 값 「{v.strip()[:16]}」 은 이미 오른쪽 칸에 있음")
            continue
        if not owned and _UNIT_ONLY.match(rt) and _unit_column(tb, r, c, nc):
            continue                                        # 머리줄 아래 단위 열 옆의 이름 칸 — 라벨이 아니라 행 값이다(그대로 고쳐 쓴다)
        mo_, mv_ = _ITEM_MARK.match(old), _ITEM_MARK.match(v)
        if not owned and mo_ and mv_ and mo_.group(0).strip() == mv_.group(0).strip():
            # 같은 번호(②)를 단 항목 이름을 다른 이름으로 — 라벨이 아니라 그 행의 항목 값을 고쳐 쓰는 것(12-26 v4 1226 요청 35:
            # 요약표 「② 마이크로디그리 …」 → 「② 특성화학과 중도탈락률」 이 오른쪽 단위 칸 「%」 으로 옮겨 들어가 단위를 덮음)
            continue
        if owned or _UNIT_ONLY.match(rt):
            w = v.strip()
            if _UNIT_ONLY.match(rt) and re.search(r"\d$", w):
                w += rt                                     # 「9」 → 「9개」(단위 칸의 단위를 살린다)
            del plan[(r, c)]
            plan[(right["r"], right["c"])] = w
            moved.append(f"{r + 1}행 {c + 1}열 「{old[:12]}」 은 라벨이라 값 「{w[:16]}」 을 오른쪽 {right['r'] + 1}행 {right['c'] + 1}열에 넣음")
            continue
        if not overwrite and (not rt or _sample_text(rt)):
            bad.append(f"{r + 1}행 {c + 1}열 「{old[:12]}」(오른쪽 {r + 1}행 {nc + 1}열이 빈 값 자리)")
        elif not overwrite and _FORM_LABEL.match(old) and c > 0:
            # 오른쪽 값 칸이 이미 채워진 행 가운데 라벨 — 12-04 G 48차: 학번(3열)·성명 값(5열)을 [3,3] 에서 [["확인 필요","확인 필요"]] 로
            # 이어 넣어 사이 「성명」 라벨이 「확인 필요」 가 됐다(오른쪽 「홍길동」 이 차 있어 걸리지 않았다)
            bad.append(f"{r + 1}행 {c + 1}열 「{old[:12]}」(라벨 — 그 값 칸은 오른쪽 {r + 1}행 {nc + 1}열 「{rt[:12]}」. "
                       f"떨어진 값 칸은 칸마다 따로 set_cells 한다)")
        elif not overwrite and shaded:
            bad.append(f"{r + 1}행 {c + 1}열 「{old[:12]}」(바탕색 서식 머리 칸 — 값 자리는 그 옆이나 아래 빈 칸)")
    if bad:
        raise EditError("넣지 않았다 — 서식 라벨 칸을 값으로 덮으려 했다: " + "; ".join(bad[:4])
                        + ". 값은 라벨 오른쪽 값 칸(머리 행이면 그 아래 행)에 넣는다(start 를 맞추거나, 합친 칸은 값 하나로). 라벨을 꼭 바꿔야 하면 overwrite: true.")
    return moved


def _merge_lefts(tb: "_Table", r0: int, c0: int, values: list) -> int:
    """「←」(왼쪽 칸과 같음 — 원본에서 가로로 합친 칸) 칸을 왼쪽 칸과 합친다 — 합친 수. 원본 표를 옮긴 값 줄에서 가로 합침이 빈 값으로만 와
    빈 칸이 남던 것(10차 3-1·4-2: ICT반도체전자계열 옆 빈 칸)."""
    n = 0
    for i, row in enumerate(values):
        for j, v in enumerate(row if isinstance(row, list) else [row]):
            if v is None or not _LEFT.match(str(v)):
                continue
            r, c = r0 + i, c0 + j
            if c < 1 or r >= tb.nr or c >= tb.nc:
                continue
            left, me = tb.covering(r, c - 1), tb.covering(r, c)
            if not left or not me or left is me or left["rs"] != 1 or me["rs"] != 1 or left["r"] != r or me["r"] != r:
                continue
            try:
                me["xml"] = re.sub(r"(<hp:t\b[^>]*>)[^<]*(</hp:t>)", r"\1\2", me["xml"])
                tb.merge(r, left["c"], r, me["c"] + me["cs"] - 1)
                n += 1
            except EditError:
                continue
    return n


def _check_label_rows(tb: "_Table", r0: int, c0: int, values: list) -> None:
    """첫 열부터 넣는 값 줄의 첫 값이 그 행의 라벨과 다르고 다른 행의 라벨과 같으면 넣지 않는다 — 맞는 행 자리를 알려 준다.
    11-23 20차: 개요 표에 [사업명, …], [주관 부서, …] 두 줄을 1행부터 넣어 「사업 기간」 라벨 칸이 「주관 부서」 로 덮이고, 겹친 행을 지우다
    사업 기간 행이 없어졌다. 판단(어느 행에 넣을지)은 27B — 코드는 라벨이 어긋난 것과 맞는 자리만 보인다."""
    if c0 != 0:
        return
    norm_ = lambda t: re.sub(r"\s+", "", t or "")
    labels = {}
    for r in range(tb.nr):
        cell = tb.covering(r, 0)
        if cell is not None and cell["r"] == r:
            labels[r] = norm_(_text(cell["xml"]))
    by_label = {}
    for r, t in labels.items():
        if t:
            by_label.setdefault(t, r)
    if len(by_label) < sum(1 for t in labels.values() if t):
        return                                              # 같은 라벨이 여럿인 목록 표(활동마다 「4월」)는 행을 다시 짜는 중일 수 있다 — 보지 않는다
    wrong = []
    for i, row in enumerate(values):
        row = row if isinstance(row, list) else [row]
        if not row or row[0] is None:
            continue
        want, here = norm_(str(row[0])), labels.get(r0 + i, "")
        if want and here and want != here and want in by_label and by_label[want] != r0 + i:
            wrong.append((str(row[0]), r0 + i, by_label[want], row))
    if wrong:
        tips = "; ".join(f"「{w}」 은 {k + 1}행 라벨이다(넣으려던 {r + 1}행은 「{labels.get(r, '')[:12]}」) — start: [{k + 1}, 1], values: "
                         f"{json.dumps([row], ensure_ascii=False)[:200]}" for w, r, k, row in wrong[:4])
        raise EditError("넣지 않았다 — 첫 열 값이 그 행의 라벨과 다르다(라벨 칸을 덮게 된다): " + tips + ". 행마다 맞는 자리로 다시 넣는다.")


def _right_align_ragged(tb: "_Table", r0: int, c0: int, values: list) -> tuple[list, int, str]:
    """값 줄 길이가 행마다 다르고 긴 줄만 표 오른쪽 끝을 넘으면, 긴 줄을 오른쪽 끝에 맞추고(왼쪽 빈 칸부터) 나머지 줄은 그대로 둔다.
    11-23 19차: 비율 열만 넣는 줄들 사이에 한 줄만 [집행액, 비율] 둘을 넣어(그 행 집행액 칸이 비어 있었다) 「표 밖으로 나간다」 로
    통째로 거절됐다. 당겨질 왼쪽 칸이 모두 비어 있을 때만 — 라벨·값이 든 칸은 덮지 않는다."""
    rows = [r if isinstance(r, list) else [r] for r in values]
    over = [(i, len(r)) for i, r in enumerate(rows) if c0 + len(r) > tb.nc]
    if not over or len({len(r) for r in rows}) < 2:
        return values, c0, ""
    k = max(c0 + n - tb.nc for _, n in over)
    if k <= 0 or c0 - k < 1:
        return values, c0, ""
    for i, n in over:
        shift = c0 + n - tb.nc
        for c in range(c0 - shift, c0):
            cell = tb.covering(r0 + i, c)
            if cell is None or re.sub(r"\s+", "", "".join(re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", cell.get("xml") or ""))):
                return values, c0, ""
    out = []
    for i, r in enumerate(rows):
        shift = max(0, c0 + len(r) - tb.nc)
        out.append([None] * (k - shift) + list(r))
    return out, c0 - k, f" · 다른 줄보다 긴 값 줄({', '.join(str(r0 + i + 1) + '행' for i, _ in over[:4])})은 오른쪽 끝 열에 맞춰 넣음"


_CAP_IN_SENTENCE = re.compile(r"^\s*[<\[〈]\s*(?:표|그림)\s*\d*(?:-\d+)?\s*[>\]〉]\s*(?:은|는|이|가|을|를|에|에서|과|와|의|로|으로|처럼|참조)(?:\s|[.,)]|$)")


def _caption_text(frag: str) -> str:
    """문단 하나가 캡션 한 줄(「<표 N> …」「[표 n-m] …」)만 든 문단이면 그 글, 아니면 "". 표·그림·글 상자·구역 설정이 든 문단,
    80자 넘는 줄, 「[표 3] 은 …」 처럼 문장 속에서 표를 가리킨 줄은 캡션으로 보지 않는다."""
    if any(x in frag for x in ("<hp:tbl", "<hp:pic", "<hp:subList", "<hp:secPr")):
        return ""
    t_ = _text(frag)
    if not t_ or len(t_) > 80 or not _CAPTION.match(t_) or _CAP_IN_SENTENCE.match(t_):
        return ""
    return t_


def _caption_cut(frag: str) -> str:
    """캡션 문단을 지운 자리에 남길 것 — 누름틀이 그 문단 안에서 열리고 닫히면 문단째 지우고(""), 절 칸처럼 이 문단에서 열리기만
    하거나 닫히기만 하는 누름틀·다른 조종 글자가 있으면 문단은 두고 글만 비운다(칸 짜임이 깨지지 않게)."""
    begins = set(re.findall(r'<hp:fieldBegin\b[^>]*\bid="(\d+)"', frag))
    ends = set(re.findall(r'<hp:fieldEnd\b[^>]*\bbeginIDRef="(\d+)"', frag))
    other_ctrl = re.sub(r"<hp:ctrl>\s*<hp:fieldBegin\b.*?</hp:fieldBegin>\s*</hp:ctrl>|<hp:ctrl>\s*<hp:fieldBegin\b[^>]*/>\s*</hp:ctrl>"
                        r"|<hp:ctrl>\s*<hp:fieldEnd\b[^>]*/>\s*</hp:ctrl>", "", frag, flags=re.S)
    if begins == ends and "<hp:ctrl" not in other_ctrl:
        return ""
    return _strip_ls(re.sub(r"(<hp:t\b[^>]*>).*?(</hp:t>)", r"\1\2", frag, flags=re.S))


def _table_captions(sx: str, t: dict):
    """지울 표의 캡션 문단 — (표 위 캡션, 표 아래 캡션), 각각 (시작, 끝, 글, 남길 것) 또는 None.
    표를 품은 문단과 같은 깊이에서 바로 붙은 문단만 본다. 위 캡션은 그 위가 표·그림 문단이 아니어야(앞 표의 아래 캡션일 수 있다),
    아래 캡션은 위 캡션이 없고 이 구역의 다른 캡션이 대개 표·그림 아래에 있을 때만(논문 판) — 그 아래가 표·그림이면 다음 표의 캡션이라 둔다.
    애매하면 지우지 않는다."""
    paras = _paras(sx)
    box = [p for p in paras if p[0] <= t["s"] and t["e"] <= p[1]]
    if not box:
        return None, None
    con = max(box, key=lambda p: p[2])
    sibs = [p for p in paras if p[2] == con[2]]
    k = sibs.index(con)

    def near(i, j):                                          # 두 문단이 사이 글 없이 붙었나(같은 부모 안)
        a_, b_ = (sibs[i], sibs[j]) if i < j else (sibs[j], sibs[i])
        return not sx[a_[1]:b_[0]].strip()

    def obj(i):
        return 0 <= i < len(sibs) and ("<hp:tbl" in sx[sibs[i][0]:sibs[i][1]] or "<hp:pic" in sx[sibs[i][0]:sibs[i][1]])

    def cap(i):
        return _caption_text(sx[sibs[i][0]:sibs[i][1]]) if 0 <= i < len(sibs) else ""

    above = below = None
    if k >= 1 and near(k - 1, k) and (c_ := cap(k - 1)) and not (k >= 2 and near(k - 2, k - 1) and obj(k - 2)):
        above = (sibs[k - 1][0], sibs[k - 1][1], c_, _caption_cut(sx[sibs[k - 1][0]:sibs[k - 1][1]]))
    if not above and k + 1 < len(sibs) and near(k, k + 1) and (c_ := cap(k + 1)) and not (k + 2 < len(sibs) and near(k + 1, k + 2) and obj(k + 2)):
        up = down = 0                                        # 이 구역의 다른 캡션이 표·그림 위에 붙었나 아래에 붙었나
        for i in range(len(sibs)):
            if i in (k - 1, k + 1) or not cap(i):
                continue
            up += bool(i + 1 < len(sibs) and near(i, i + 1) and obj(i + 1))
            down += bool(i >= 1 and near(i - 1, i) and obj(i - 1))
        if down > up:
            below = (sibs[k + 1][0], sibs[k + 1][1], c_, _caption_cut(sx[sibs[k + 1][0]:sibs[k + 1][1]]))
    return above, below


REBUILD_TIP = ("견본 행(OOO·고정된 묶음 수)이 자료와 맞지 않으면 새 표를 만들지 말고 op: rebuild {head_rows, values, merge_cols} 한 번으로 "
               "머리줄·칸 모양은 두고 본문 행을 자료대로 다시 짠다(같은 값이 이어지는 묶음 열은 세로로 합침)")


@_guarded
def table_edit(data: bytes, a: dict) -> tuple[bytes, str]:
    cl_ = a.get("cells")
    if str(a.get("op") or "").strip() == "set_cells" and isinstance(cl_, list) and cl_ and all(isinstance(x, list) and len(x) == 3 for x in cl_):
        if a.get("values"):
            # 둘을 함께 주면 한쪽이 조용히 빠졌다(12-03 32차 F: 답에는 「합계 177→180」) — 하나만 받는다
            raise EditError("set_cells 에 values 와 cells 를 함께 주지 않는다 — 아무것도 쓰지 않았다. 이어진 칸은 start+values, "
                            "떨어진 칸은 cells [[행, 열, 값], …] 하나로 다시 부른다.")
        return _cells_edit(data, a, cl_)
    keep_doc = isinstance(data, _Doc)            # 떨어진 칸 묶음(_cells_edit)은 연 문서를 그대로 넘겨받아 돌려준다 — 칸마다 풀고 묶지 않게
    doc = data if keep_doc else _Doc(data)
    op = str(a.get("op") or "").strip()
    if op not in TABLE_OPS:
        raise EditError(f"op 는 {', '.join(TABLE_OPS)} 가운데 하나다.")
    t = _pick_table(doc, a.get("table"))
    if op == "delete_table":
        # 표 통째로 지우기 — 서브가 문장 하나를 1칸 표로 넣은 것 같은 잘못 만든 표를 27B 가 지울 길이 없어 「모든 행을 지울 수 없다」 를
        # 되풀이했다(11-23, 25판에 4번). 서식 표(칸 필드가 든 표)는 지우지 않는다 — 비우려면 set_cells. 되돌리기는 hwp_undo
        # 문단마다 붙는 자동 누름틀(「문단:N」)은 서식 칸이 아니다 — 에이전트가 방금 넣은 표도 그것이 있어 서식 표로 막혀 같은 표가
        # 두 개 남고 hwp_replace 로 글을 걷다 본문 글자까지 지움(12-06 71차 G 2단계)
        form_f = [f for f in (t.get("fields") or []) if not str(f).startswith("문단:")]
        if form_f:
            raise EditError(f"표{t['no']} 은 서식 표다(필드 {len(form_f)}개) — 지우지 않는다. 칸을 비우려면 set_cells 로 빈 값·「확인 필요」 를 넣는다. " + REBUILD_TIP + ".")
        if t.get("outer"):
            raise EditError(f"표{t['no']} 안에 다른 표가 들었다 — 통째로 지우지 않는다.")
        sx = doc.secs[t["sec"]]
        # 그 표의 캡션 줄(「<표 7> 충원율 …」)도 함께 — 표만 지워 캡션 줄 4개가 본문에 남았다(12-28 v4 1229 요청 10).
        # 캡션 자리는 문서마다 다르다(사업계획서는 표 위, 논문 판은 표 아래 「[표 n-m] …」) — 캡션이 아닌 글은 지우지 않는다
        above_, below_ = _table_captions(sx, t)
        if below_:                                           # 뒤에서부터 지워야 앞 자리 값이 그대로다
            sx = sx[:below_[0]] + below_[3] + sx[below_[1]:]
        sx = sx[:t["s"]] + sx[t["e"]:]
        ps = [p for p in _paras(sx) if p[0] <= t["s"] < p[1]]
        if ps:
            p = max(ps, key=lambda p: p[2])
            sx = sx[:p[0]] + _strip_ls(sx[p[0]:p[1]]) + sx[p[1]:]
        if above_:
            sx = sx[:above_[0]] + above_[3] + sx[above_[1]:]
        doc.secs[t["sec"]] = sx
        caps_ = "".join(f" 그 표의 캡션 「{c_[2]}」 도 함께 지웠다." for c_ in (above_, below_) if c_)
        return (doc if keep_doc else doc.pack()), (f"표{t['no']} 을 통째로 지웠다(뒤 표 번호가 하나씩 당겨진다 — 다음 표 도구 전에 hwp_tables 로 "
                                                   f"번호를 다시 본다).{caps_}")
    xml = _table_xml(doc, t)
    tb = _Table(xml)
    count = _int(a.get("count"), "count", 1, 100, default=1)
    msg = ""
    if op == "add_rows":
        r = _idx(a.get("row") or tb.nr, "row")
        below = str(a.get("where") or "below") != "above"
        tb.insert_rows(r, count, below, doc.ids)
        msg = f"{r + 1}행 {'아래' if below else '위'}에 {count}행을 넣었다"
    elif op == "delete_rows":
        r = _idx(a.get("row"), "row")
        tb.delete_rows(r, count)
        msg = f"{r + 1}행부터 {count}행을 지웠다"
    elif op == "add_cols":
        c = _idx(a.get("col") or tb.nc, "col")
        right = str(a.get("where") or "right") != "left"
        tb.insert_cols(c, count, right, doc.ids)
        msg = f"{c + 1}열 {'오른쪽' if right else '왼쪽'}에 {count}열을 넣었다"
    elif op == "delete_cols":
        c = _idx(a.get("col"), "col")
        tb.delete_cols(c, count)
        msg = f"{c + 1}열부터 {count}열을 지웠다"
    elif op == "set_paragraph":
        # 칸 안 문단 하나만 바꾸기 — 긴 글 칸의 한 문단을 고치려다 칸 전체를 다시 써 다른 문단이 빠지던 것(12-03)
        cell = a.get("cell")
        if not (isinstance(cell, (list, tuple)) and len(cell) == 2):
            raise EditError("cell 은 [행, 열](1부터)이다.")
        r_, c_ = _idx(cell[0], "행"), _idx(cell[1], "열")
        tb._check_rc(r_, c_)
        note_ = _covered_note(tb, r_, c_)
        moved_ = ""
        if note_:
            fix_ = _covered_target(tb, r_, c_, str(a.get("text") or ""))
            if not fix_:
                raise EditError(note_)
            moved_ = f" (짚은 {r_ + 1}행 {c_ + 1}열은 합친 칸에 덮인 자리라 {fix_[2]} {fix_[0] + 1}행 {fix_[1] + 1}열에 넣었다 — 다음부터 cell: [{fix_[0] + 1}, {fix_[1] + 1}])"
            r_, c_ = fix_[0], fix_[1]
        cv = tb.covering(r_, c_)
        sub = re.search(r"(<hp:subList\b[^>]*>)(.*)(</hp:subList>)", cv["xml"], re.S)
        if not sub:
            raise EditError("그 칸에 문단 자리가 없다.")
        ps = _top_ps(sub.group(2))
        filled = [m for m in ps if _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", m.group(0), flags=re.S))]
        try:
            k = int(a.get("para"))
        except (TypeError, ValueError):
            raise EditError("para 는 문단 번호(1부터, hwp_table_view cell 의 [번호])다.")
        if not filled and ps and k == 1:
            filled = ps[:1]                                   # 빈 칸 — 첫 문단 자리에 쓴다(비운 뒤 다시 쓰려다 「문단 0개」 로 막혔다, 12-03)
        if not 1 <= k <= len(filled):
            raise EditError(f"그 칸의 문단은 {len(filled)}개다 — para 는 1~{len(filled)}.")
        text = str(a.get("text") or "").strip()
        if not text:
            # 빈 글은 그 문단 지우기 — 「hwp_replace 로」 돌려보내면 hwp_replace(여러 문단에 걸친 글)는 다시 set_cells 로 돌려보내
            # 829번 요청이 걸음 한도까지 맴돌았다(12-06 운영 300요청). 칸의 마지막 남은 문단이거나 그림·표·이름 있는 칸 필드가 든
            # 문단이면 문단 자리는 두고 글만 비운다
            m = filled[k - 1]
            p_ = m.group(0)
            old_k = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", p_, flags=re.S)).strip()
            if not old_k:
                raise EditError(f"{k}번째 문단은 이미 비었다 — 바뀐 것이 없다.")
            if not re.sub(r"[\x00\sT\d]", "", old_k) and re.search(r"\x00T\d+\x00", p_):
                raise EditError(f"{k}번째 문단은 칸 안에 든 표 자리다 — 글 문단이 아니다. 그 표를 지우려면 hwp_tables 로 번호를 보고 "
                                "hwp_table_edit {table: 그 번호, op: delete_table}.")
            if "<hp:subList" in p_:
                raise EditError(f"{k}번째 문단에는 메모·글 상자가 들어 있어 문단만 지우지 않는다 — 칸 글 전체를 비우려면 "
                                f"hwp_clear {{ids: [\"표{t['no']}:{r_ + 1},{c_ + 1}\"]}}.")
            named_ = [n_ for n_ in re.findall(r'<hp:fieldBegin\b[^>]*\bname="([^"]*)"', p_) if n_ and not n_.startswith("문단:")]
            # 칸 안의 겹친 표는 가려진 자리표(「\x00T0\x00」)로 들어 있다 — 그것을 못 보고 표를 품은 문단을 지워 날짜별 표(합계 112시간)가
            # 통째로 사라졌다(12-06 74차 G 3단계, 문단 글이 「 T0 」 으로 보임)
            hard_ = (bool(re.search(r"<hp:(?:pic|tbl|equation|ole|container|rect|line)\b", p_)) or bool(named_)
                     or bool(re.search(r"\x00T\d+\x00", p_)))
            body = sub.group(2)
            if hard_ or len(ps) <= 1:
                newp = _strip_ls(re.sub(r"<hp:t>(?:(?!</hp:t>).)*</hp:t>|<hp:t\s*/>", "", p_, flags=re.S))
                what_ = "의 글을 비웠다(문단 자리는 둠" + (" — 칸의 마지막 문단" if len(ps) <= 1 else " — 그림·표·칸 필드가 든 문단") + ")"
            else:
                newp, what_ = "", "을 지웠다"
            body = body[:m.start()] + newp + body[m.end():]
            cv["xml"] = cv["xml"][:sub.start(2)] + body + cv["xml"][sub.end(2):]
            _replace_table(doc, t, _unmask(t, tb.to_xml()))
            now_n = len([1 for x in (m_.group(0) for m_ in _top_ps(body)) if _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", x, flags=re.S))])
            return (doc if keep_doc else doc.pack()), (f"표{t['no']} {r_ + 1}행 {c_ + 1}열 칸의 {k}번째 문단 「{old_k[:30]}」{what_}. 이제 그 칸 문단 {now_n}개"
                                "(뒤 문단 번호가 하나씩 당겨진다). 다른 문단은 그대로." + moved_)
        m = filled[k - 1]
        p_ = m.group(0)
        po = re.match(r"<hp:p\b[^>]*>", p_).group(0)
        cp_ = (re.search(r'<hp:run\b[^>]*\bcharPrIDRef="(\d+)"', p_) or [0, "0"])[1]
        ctrls = "".join(re.findall(r"<hp:ctrl>.*?</hp:ctrl>", p_, re.S))   # 문단에 걸린 필드 여닫이는 지킨다
        begin = "".join(re.findall(r"<hp:ctrl><hp:fieldBegin\b.*?</hp:fieldBegin></hp:ctrl>", ctrls, re.S))
        end = "".join(re.findall(r"<hp:ctrl><hp:fieldEnd\b[^>]*/></hp:ctrl>", ctrls))
        lines_ = [x.strip() for x in text.split("\n") if x.strip()]      # 줄마다 문단 — 한 문단으로 뭉치면 쪽 넘김·들여쓰기가 문단 단위로 안 된다
        if len(lines_) == 1 and re.sub(r"\s+", "", lines_[0]) == re.sub(r"\s+", "", _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", p_, flags=re.S))):
            # 같은 글 — 바꾼 것이 없다(「두 문장으로 줄여 줘」 인데 이미 두 문장이라 같은 글을 넣고 「줄였다」 고 답했다, 12-03 28차 C)
            raise EditError(f"{k}번째 문단은 이미 그 글이다 — 바뀐 것이 없다. 요청한 꼴이 이미 되어 있으면 끝맺음에 그렇게(「이미 ~이다」) 알린다.")
        # 밀린 번호 — 넣을 글이 짚은 문단과 거의 안 겹치고 같은 칸의 다른 문단과 많이 겹치면 쓰지 않는다. 12-04 A 39차: 문단을 하나씩 나누는 동안
        # 번호가 밀려 9번(다른 문단, 78자)에 「느낀 점」 글을 넣었고 원래 「느낀 점」 문단이 남아 같은 글이 두 번 들어갔다
        from zzaimy.app.webhwp_flow import _bigrams
        _plain = lambda x: _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", x, flags=re.S))
        nb = _bigrams(re.sub(r"\s+", "", text))
        ov = lambda t_: len(nb & _bigrams(re.sub(r"\s+", "", t_))) / max(1, min(len(nb), len(_bigrams(re.sub(r"\s+", "", t_)))))
        old_t = _plain(p_)
        if nb and len(re.sub(r"\s+", "", old_t)) >= 20 and ov(old_t) < 0.2 and not a.get("overwrite"):
            near = [(i + 1, ov(_plain(x.group(0)))) for i, x in enumerate(filled) if i != k - 1 and len(_plain(x.group(0)).strip()) >= 20]
            best = max(near, key=lambda z: z[1], default=(0, 0))
            if best[1] >= 0.6:
                raise EditError(f"쓰지 않았다 — {k}번째 문단은 「{old_t.strip()[:30]}…」 인데 넣을 글은 {best[0]}번째 문단 「{_plain(filled[best[0] - 1].group(0)).strip()[:30]}…」 과 "
                                "거의 같다 — 앞서 문단을 나누거나 더해 번호가 밀렸는지 hwp_table_view {table, cell} 로 지금 번호를 보고 다시 짚는다"
                                "(정말 이 문단을 바꾸는 것이면 overwrite: true).")
        begin = wf.mark_filled(begin, text)               # 값을 넣은 누름틀은 채운 상태로(set_text 와 같은 까닭, 12-29 v4 1230 요청 34)
        newp = f'{po}<hp:run charPrIDRef="{cp_}">{begin}<hp:t>{escape(lines_[0])}</hp:t>{end}</hp:run></hp:p>'
        for ln in lines_[1:]:
            po_k = re.sub(r'\bid="\d+"', f'id="{doc.ids.new()}"', po, count=1)
            newp += f'{po_k}<hp:run charPrIDRef="{cp_}"><hp:t>{escape(ln)}</hp:t></hp:run></hp:p>'
        body = sub.group(2)
        body = body[:m.start()] + newp + body[m.end():]
        dropped = 0
        if len(lines_) > 1:
            # 새 글 줄과 거의 같은 다른 문단은 다시 쓴 옛 글로 보고 걷는다 — 본문 전체를 1번 문단 자리에 거듭 넣어 옛 줄이 쌓였다(12-03 시나리오 C, 2→6→10→14문단)
            from zzaimy.app.webhwp_flow import _echoed, _key
            keys = [_key(x) for x in lines_]
            start_new, end_new = m.start(), m.start() + len(newp)
            for mm in reversed(_top_ps(body)):
                if start_new <= mm.start() < end_new:
                    continue
                t_ = _key(_text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", mm.group(0), flags=re.S)))
                # 빈 누름틀(문단마다 붙는 「문단:N」)만 든 문단도 걷는다 — 컨트롤로 보고 건너뛰어 옛 「느낀 점」 이 남았다(12-04 A 39차)
                if t_ and "<hp:ctrl>" not in _EMPTY_FIELD.sub("", mm.group(0)) and _echoed(t_, keys):
                    body = body[:mm.start()] + body[mm.end():]
                    dropped += 1
        cv["xml"] = cv["xml"][:sub.start(2)] + body + cv["xml"][sub.end(2):]
        _replace_table(doc, t, _unmask(t, tb.to_xml()))
        now_n = len([1 for x in (m_.group(0) for m_ in _top_ps(body)) if _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", x, flags=re.S))])
        return (doc if keep_doc else doc.pack()), (f"표{t['no']} {r_ + 1}행 {c_ + 1}열 칸의 {k}번째 문단 자리에 문단 {len(lines_)}개를 넣었다({len(_text(p_))}자 → {len(text)}자)"
                            + (f", 새 글과 같은 옛 문단 {dropped}개를 걷었다" if dropped else "")
                            + f". 이제 그 칸 문단 {now_n}개. 다른 문단은 그대로." + moved_)
    elif op == "set_cells":
        cl_ = a.get("cells")
        if isinstance(cl_, list) and cl_ and all(isinstance(x, list) and len(x) == 3 for x in cl_):
            # 떨어진 칸을 [[행, 열, 값], …] 으로 덧붙였다 — 받지 않는 인자라 조용히 빠졌는데 답에는 「합계 177→180」 이라 했다(12-03 32차 F)
            raise EditError("set_cells 의 cells([[행, 열, 값], …])는 받지 않는다 — 아무것도 쓰지 않았다. 이어진 칸은 start+values 한 번에, "
                            "떨어진 칸(예: 6월 행과 합계 행)은 hwp_table_edit set_cells 를 칸 덩어리마다 따로 부른다.")
        values = a.get("values")
        if not isinstance(values, list) or not values:
            raise EditError("values 는 2차원 배열이다(start 칸부터 채운다).")
        start = a.get("start") or [1, 1]
        if not isinstance(start, (list, tuple)) or len(start) != 2:
            raise EditError("start 는 [행, 열](1부터)이다.")
        r0, c0 = _idx(start[0], "start 행"), _idx(start[1], "start 열")
        for row in values:
            for v in (row if isinstance(row, list) else [row]):
                if isinstance(v, (list, dict)):
                    raise EditError(f"값 줄 안에 목록 {json.dumps(v, ensure_ascii=False)[:40]} 이 들었다 — values 는 [[행1 칸1, 칸2, …], [행2 …]] 꼴로, 칸 하나에 글 하나다. "
                                    "다른 행 값이면 그 행 줄로 옮긴다.")
        shiftnote = ""
        if len(values) == 1 and 0 <= r0 < tb.nr and 0 <= c0 < tb.nc:
            # 한 행 값의 start 가 합친 칸에 덮인 자리 — 뜻이 분명할 때만(_covered_target) 그 칸으로 고쳐 짚는다(12-06 운영: 20번 막힘)
            row0_ = values[0] if isinstance(values[0], list) else [values[0]]
            fix_ = _covered_target(tb, r0, c0, str(row0_[0] if row0_ and row0_[0] is not None else ""))
            if fix_ and (fix_[1] + len(row0_) <= tb.nc) and (fix_[0] == r0 or len(row0_) == 1):
                shiftnote = (f" · 짚은 {r0 + 1}행 {c0 + 1}열은 합친 칸에 덮인 자리라 {fix_[2]} {fix_[0] + 1}행 {fix_[1] + 1}열부터 넣었다"
                             f"(다음부터 start: [{fix_[0] + 1}, {fix_[1] + 1}])")
                r0, c0 = fix_[0], fix_[1]
        r0, values, headnote = _skip_head(tb, r0, values, bool(a.get("overwrite")))   # 머리줄 위에 값을 넣으려 했으면 그 아래부터
        values, c0, realigned = _realign_row(tb, r0, c0, values)   # 행 칸 수와 꼭 맞는 값 줄을 한 칸 밀려 짚었으면 첫 칸부터
        values, fitted_ = _fit_visible_cells(tb, r0, c0, values)   # 합친 칸이 있는 행은 보이는 칸 차례로(사람이 세는 방식)
        if fitted_:
            realigned += f" · {fitted_}"
        if not a.get("overwrite"):
            _check_label_rows(tb, r0, c0, values)          # 첫 열 라벨이 다른 행 라벨이면 넣지 않고 맞는 행을 알린다(overwrite 면 그대로)
        aligned_, c0_, ragged = _right_align_ragged(tb, r0, c0, values)
        if ragged:
            # 코드가 자리를 옮겨 넣지 않는다 — 긴 줄을 오른쪽 끝에 맞춘 인자를 보여 주고 27B 가 정한다(11-23 사용자 「상황에 맞춰서 판별」)
            rows_ = [r if isinstance(r, list) else [r] for r in aligned_]
            fixed = rows_                                          # 건드리지 않을 자리는 null(빈 글 「」 은 그 칸을 지울 수 있다)
            raise EditError(f"값 줄 길이가 행마다 달라 긴 줄{ragged.split('긴 값 줄', 1)[-1].split(')')[0]}) 이 표({tb.nr}행×{tb.nc}열) 밖으로 나간다. "
                            f"긴 줄이 왼쪽 빈 칸부터 채울 값이면 start: [{r0 + 1}, {c0_ + 1}], values: {json.dumps(fixed, ensure_ascii=False)[:900]} 로 다시 부른다"
                            "(null 자리는 그 칸을 그대로 둔다). 아니면 줄마다 넣을 열을 맞춘다.")
        realigned = shiftnote + headnote + realigned
        _check_table_choice(doc, t, values)                 # 값의 라벨이 다른 서식 표와 훨씬 잘 맞으면 그 표를 알려 주고 넣지 않는다
        if not a.get("overwrite"):
            _check_column_count(tb, r0, c0, values)         # 채워진 행에 한 열만 넣는데 값 수가 행 수와 다르면 — 한 칸씩 밀린다
            _check_unit_columns(tb, r0, c0, values)         # 머리가 「(명)」 인 열에 금액처럼 단위가 어긋난 값이면 넣지 않는다
        n, grown = 0, 0
        # 행이 모자라면 표 끝에 마지막 행 꼴로 늘려 넣는다 — 값 줄 수와 늘린 행 수가 어긋나(43줄에 40행) 통째로 거절되고
        # 빈 행만 남던 일(11-12 특성화 재현 3차 12단계). 열이 모자란 것은 표 꼴이 다르다는 뜻이라 그대로 알린다
        need = r0 + len(values) - tb.nr
        if 0 < need <= 300 and r0 <= tb.nr:
            tb.insert_rows(tb.nr - 1, need, True, doc.ids)
            grown = need
        for i, row in enumerate(values):
            for j, v in enumerate(row if isinstance(row, list) else [row]):
                if v is not None and (r0 + i >= tb.nr or c0 + j >= tb.nc):
                    raise EditError(f"값이 표({tb.nr}행×{tb.nc}열) 밖으로 나간다 — "
                                    + ("열이 모자란다: 표 꼴(hwp_table_view)을 보고 값 줄을 맞추거나 add_cols 로 늘린다." if c0 + j >= tb.nc
                                       else "먼저 add_rows 로 늘린다."))
        dropped_: list = []
        plan = _cell_plan(tb, r0, c0, values, dropped_)
        moved = _check_labels(tb, plan, bool(a.get("overwrite")), _filled_fills(doc.hdr.xml))   # 서식 라벨을 덮는 값은 오른쪽 값 칸으로 옮긴다
        if not a.get("overwrite"):
            # 긴 글 칸을 크게 줄여 덮으려 하면 멈춘다 — 「느낀 점을 늘려 줘」 에 칸 전체를 다시 쓰다 1001자가 444자가 됐다(12-03 시나리오 A)
            for (r, c), v in plan.items():
                old_ = _cell_text(tb, r, c)
                if v is not None and len(old_) > 500 and len(str(v)) < 0.6 * len(old_) and not a.get("shrink"):
                    raise EditError(f"{r + 1}행 {c + 1}열 칸 글({len(old_)}자)을 {len(str(v))}자로 줄여 덮으려 한다 — 다른 문단이 빠졌는지 본다. "
                                    "한 문단만 고치려면 set_paragraph {table, cell: [행, 열], para: 문단 번호, text} 로 그 문단만 바꾼다"
                                    "(hwp_table_view cell 로 문단 번호를 본다). 담당자가 줄이라고 한 것이면 shrink: true.")
            # 짧은 값(학번·성명·날짜)이 든 칸을 긴 글로 덮으려 하면 멈춘다 — 「마지막 문단을 줄여 줘」 의 줄인 글이 학번 칸에 들어갔다(12-03 시나리오 C)
            for (r, c), v in plan.items():
                old_ = _cell_text(tb, r, c)
                if v and old_ and len(old_) <= 20 and len(str(v)) >= max(60, 5 * len(old_)):
                    lab_ = _cell_text(tb, r, 0) if c else ""
                    raise EditError(f"{r + 1}행 {c + 1}열 칸에는 짧은 값 「{old_}」" + (f"(행 「{lab_[:14]}」)" if lab_ else "")
                                    + f" 이 들어 있는데 {len(str(v))}자 글로 덮으려 한다 — 짚은 칸이 맞는지 hwp_table_view 로 본다. "
                                    "긴 글 칸의 한 문단만 고치려면 hwp_table_view {table, cell: [행, 열]} 로 그 칸 글 전체를 본 뒤 칸 전체를 고친 글로 다시 넣거나 "
                                    "hwp_replace 로 그 문단만 바꾼다. 정말 이 칸을 바꾸는 것이면 overwrite: true.")
        before = {rc: _cell_text(tb, rc[0], rc[1]) for rc in plan} if len(plan) <= 4 else {}
        guide_cut = 0
        for (r, c), v in list(plan.items()):
            cut_ = _strip_guide_lead(_cell_text(tb, r, c), v)
            if cut_ is not None:
                plan[(r, c)] = cut_
                guide_cut += 1
        for (r, c), v in plan.items():
            tb.set_text(r, c, v, doc.ids, ink=doc.hdr.char_plain)
            n += 1
        # 몇 칸만 고쳤으면 어느 행(첫 칸 이름)·열의 무엇을 무엇으로 바꿨는지 — 45차 B 기본(11-29): 운영위원회 행을 고치려다 start 를 한 행 위로
        # 짚어 평생교육 네트워크 4회를 3회로 바꾸고 「운영위원회 행을 고쳤다」 고 보고했다(결과는 「칸 1개에 값을 넣었다」 뿐)
        changed_ = []
        for (r, c), old_ in before.items():
            new_ = _cell_text(tb, r, c)
            if c == 0 or old_ == new_:
                continue
            lab_, head_ = _cell_text(tb, r, 0), (_cell_text(tb, 0, c) if r > 0 else "")
            changed_.append(f"{r + 1}행 「{lab_[:20]}」" + (f"·「{head_[:14]}」" if head_ else f" {c + 1}열")
                            + f": 「{old_[:20]}」→「{new_[:20]}」")
        merged = _merge_dittos(tb, r0, c0, values)
        merged += _merge_lefts(tb, r0, c0, values)
        msg = f"칸 {n}개에 값을 넣었다" + (f"(모자란 {grown}행을 표 끝에 늘림)" if grown else "") + (f", 「〃」·「←」 칸 {merged}개는 위·왼쪽 칸과 합침" if merged else "")
        if guide_cut:
            msg += f" · 칸 {guide_cut}개는 값 앞에 붙인 그 칸의 작성 안내 글(「…요약 기술」 같은)을 빼고 값만 넣었다 — 안내 글은 채울 때 지운다"
        try:
            # 바꾼 수의 옛 값이 문서의 다른 곳(개요 글·다른 표)에 남았으면 알린다 — 합계 177→180 을 고치고 1절 「참여 인원 177명」 이 남았다(12-03 30차 F)
            rest_txt = _text(" ".join(doc.secs.values()).replace(_table_xml(doc, t), " ")) if before else ""
            stale_ = []
            for (r, c), old_ in before.items():
                new_ = _cell_text(tb, r, c)
                if _num(old_) is not None and _num(new_) is not None and _num(old_) != _num(new_) and len(re.sub(r"\D", "", old_)) >= 2:
                    k_ = len(re.findall(rf"(?<![\d,.]){re.escape(re.sub(r'[^\d,.]', '', old_))}(?![\d,])", rest_txt))
                    if k_:
                        stale_.append(f"「{old_}」 {k_}곳")
            if stale_:
                msg += " · 옛 값이 이 표 밖에 남았다: " + ", ".join(stale_[:4]) + " — 같은 것을 가리키는 수(개요의 인원·다른 표의 합계)면 함께 고친다"
        except Exception:
            pass
        for (rr, cc, vv, kk, cs_, *why_) in dropped_[:4]:
            if why_ and why_[0] == "vcover":
                cv_ = tb.covering(kk[0], kk[1])
                msg += (f" · 넣지 않은 값 「{str(vv)[:20]}」: {rr + 1}행 {cc + 1}열은 {kk[0] + 1}행 {kk[1] + 1}열 칸 「{_cell_text(tb, kk[0], kk[1])[:16]}」"
                        f"(세로로 {cv_['rs'] if cv_ else '?'}행 합침)에 덮인 자리라 그 묶음 이름을 바꾸지 않았다 — 묶음 이름을 바꾸려면 "
                        f"start: [{kk[0] + 1}, {kk[1] + 1}], 이 행만 다른 이름이면 hwp_table_edit {{op: split, cells: [{kk[0] + 1}, {kk[1] + 1}]}} 로 "
                        "합친 칸을 행마다 나눈 뒤 넣는다")
                continue
            nxt_c = kk[1] + cs_
            nxt_t = _cell_text(tb, kk[0], nxt_c) if nxt_c < tb.nc else ""
            msg += (f" · 넣지 않은 값 「{str(vv)[:20]}」: {rr + 1}행 {cc + 1}열은 {kk[0] + 1}행 {kk[1] + 1}열 합친 칸({cs_}열 너비)에 덮인 자리라 "
                    + ("그 칸에 넣지 않았다(그 칸 첫 자리 값은 빈 값 — 옆 칸 값이 밀려 온 것으로 본다)" if why_ else "그 칸은 첫 값만 받았다")
                    + (f" — 다음 칸은 {nxt_c + 1}열(「{nxt_t[:16]}」), 그 칸에 넣으려면 start: [{kk[0] + 1}, {nxt_c + 1}]" if nxt_c < tb.nc else ""))
        if changed_:
            msg += " · 바꾼 칸: " + "; ".join(changed_) + " — 고치려던 행이 맞는지 본다"
        same_ = []
        for (r, c), old_ in before.items():
            if old_.strip() and old_ == _cell_text(tb, r, c):
                hd_ = next((h for h in (_cell_text(tb, r2, c) for r2 in range(r - 1, -1, -1)) if h.strip() and _numval(h) is None), "")
                same_.append(f"{r + 1}행 {c + 1}열" + (f"(「{hd_[:14]}」 열)" if hd_ else "") + f" 「{old_[:16]}」")
        if same_ and not changed_:
            # 칸 값이 이미 같아 바뀐 것이 없다 — 합친 머리 칸 때문에 열 번호를 하나 잘못 세어 같은 칸(2029학년도)에 같은 값을 다섯 번 넣고
            # 옆 칸(2030학년도 「명」)은 끝까지 비었다(12-24 v4 회차 요청 16). 바뀐 것이 없음을 알리고 어느 열인지 보인다
            msg += (" · 바뀐 칸 없음 — 넣은 값이 이미 그 칸에 있었다: " + "; ".join(same_[:4])
                    + " — 다른 칸을 고치려던 것이면 열 번호를 다시 센다(합친 칸 「[합침 1×N]」 은 N열을 차지한다)")
        if moved:
            msg += " · " + "; ".join(moved[:4])
        msg += realigned
        msg += _gap_note(tb, r0, c0, values)
        try:
            hr_ = max([c["rs"] for c in tb.cells if c["r"] == 0] or [1])
            gcols_ = [c for c in tb.group_cols(hr_) if c >= 0]
            if gcols_ and len(values) >= 2:
                # 묶음 열이 있는 표에 덧붙인 행 — 같은 값이 이어지면 그 묶음에 합친다(rebuild 뒤 add_rows·set_cells 로 이어 넣은 행)
                g_ = tb.regroup(hr_, gcols_, set(range(r0, r0 + len(values))))
                if g_:
                    msg += f" · 묶음 열({'·'.join(str(c + 1) for c in gcols_)}열)의 같은 값 {g_}곳을 세로로 합쳤다"
        except Exception:
            pass
        try:
            left_ = table_leftovers(_Table(tb.to_xml()))
        except Exception:
            left_ = []
        if left_:
            msg += " · 이 표에 남은 양식 자리: " + "; ".join(left_[:3]) + " — " + LEFTOVER_TIP
        touched = {c0 + j for row in values for j, _v in enumerate(row if isinstance(row, list) else [row])}
        heights_ = {m.group(1): int(m.group(2)) for m in re.finditer(r'<hh:charPr\b[^>]*\bid="(\d+)"[^>]*\bheight="(\d+)"', doc.hdr.xml)}
        if tb.autofit_narrow(touched, size=heights_):
            msg += " · 낱말 가운데서 접히던 열을 넓힘(다른 열의 남는 폭에서)"
    elif op == "rebuild":
        hr = a.get("head_rows")
        if hr in (None, ""):
            hr = max([c["rs"] for c in tb.cells if c["r"] == 0] or [1])     # 첫 행에서 세로로 합친 칸만큼이 머리줄
        mc = [int(x) - 1 for x in (a.get("merge_cols") or []) if str(x).strip().lstrip("-").isdigit()]
        auto_ = [] if mc or "merge_cols" in a else tb.group_cols(int(hr))   # 양식이 세로로 합쳐 둔 열은 따로 말하지 않아도 묶음 열
        if mc:
            # 준 열에 양식의 묶음 열을 더한다 — merge_cols [1, 3] 로 과제 열(2)을 빼먹어 양식의 묶음이 사라졌다(12-25 v4 1224b 요청 40)
            mc = sorted(set(mc) | set(tb.group_cols(int(hr))))
        n_fields = sum(1 for c in tb.cells if c["r"] >= int(hr) and 'type="CLICK_HERE"' in c["xml"])
        k = tb.rebuild(int(hr), a.get("values") if isinstance(a.get("values"), list) else [], mc or auto_, doc.ids, ink=doc.hdr.char_plain)
        try:
            more_ = [c for c in tb.group_cols(int(hr)) if c not in set(mc or auto_)]
            if more_:                                             # 채운 뒤에야 보이는 아래 단계 묶음 열(학과명 같은)
                k += tb.regroup(int(hr), sorted(set(mc or auto_) | set(more_)))
                auto_ = sorted(set(auto_) | set(more_)) if not mc else auto_
        except Exception:
            pass
        msg = (f"머리줄 {hr}행은 두고 본문을 {len(a.get('values') or [])}행으로 다시 짰다(세로 합침 {k}곳)"
               + (f" · 본문 칸의 입력 칸 {n_fields}개는 값으로 바뀌었다" if n_fields else "")
               + (f" · 양식이 세로로 합쳐 둔 {'·'.join(str(c + 1) for c in auto_)}열은 같은 값끼리 합쳤다(나중에 덧붙인 행도 같은 값이면 이어 합친다)" if auto_ else "")
               + (" — 묶음 열(영역·과제 명칭·과제 예산·프로그램…)은 merge_cols 로 주면 위 단계 안에서 세로로 합친다" if not mc and not auto_ else "")
               + " — 소계·합계처럼 가로로 합칠 행은 merge {cells: [[행, 열, 행, 열], …]} 한 번으로")
    elif op == "merge" and isinstance(a.get("cells"), list) and a["cells"] and all(isinstance(x, list) for x in a["cells"]):
        # 범위 여럿을 한 번에 — 합치기는 행·열 수를 바꾸지 않아 처음 좌표 그대로 차례로 합친다. 한 칸씩 부르면 쓰기 한도(30)에
        # 닿았다(12-11 v4 10회차 요청 41: 산출내역 표의 영역·과제 열 합치기 25번에 한도, 남은 합치기를 못 함)
        done_, same_ = [], []
        for v in a["cells"][:200]:
            rng = _range({"cells": v}, tb)
            if not rng or rng["rows"][0] == rng["rows"][1] and rng["cols"][0] == rng["cols"][1]:
                continue
            try:
                tb.merge(rng["rows"][0], rng["cols"][0], rng["rows"][1], rng["cols"][1], mix_ok=bool(a.get("overwrite")))
            except EditError as e_:
                if "둘 이상" not in str(e_):
                    raise
                # 이미 한 칸으로 합친 범위 — 그것 하나로 나머지 범위까지 버려졌다(12-27 v4 1226 요청 42: 소계 행 4곳을 한 번에 합치려다
                # 합계 행이 이미 합쳐져 있어 「바꾸지 않았다」, 한 곳씩 다시 불러 걸음 다섯을 씀)
                same_.append(f"{rng['rows'][0] + 1},{rng['cols'][0] + 1}~{rng['rows'][1] + 1},{rng['cols'][1] + 1}")
                continue
            done_.append(f"{rng['rows'][0] + 1},{rng['cols'][0] + 1}~{rng['rows'][1] + 1},{rng['cols'][1] + 1}")
        if same_ and not done_:
            raise EditError(f"바꾸지 않았다 — 준 범위가 모두 이미 한 칸이다({'; '.join(same_[:8])}).")
        if not done_:
            raise EditError("cells 는 [[첫 행, 첫 열, 끝 행, 끝 열], …](1부터)이다.")
        msg = (f"범위 {len(done_)}곳을 합쳤다({'; '.join(done_[:8])}{' …' if len(done_) > 8 else ''})"
               + (f" · 이미 한 칸이라 그대로 둔 범위 {len(same_)}곳({'; '.join(same_[:4])})" if same_ else ""))
    elif op in ("merge", "split"):
        rng = _range(a, tb)
        if not rng:
            raise EditError("cells 로 칸을 짚는다 — merge 는 [첫 행, 첫 열, 끝 행, 끝 열], split 은 [행, 열].")
        if op == "merge":
            tb.merge(rng["rows"][0], rng["cols"][0], rng["rows"][1], rng["cols"][1], mix_ok=bool(a.get("overwrite")))
            msg = f"{rng['rows'][0] + 1}행 {rng['cols'][0] + 1}열 ~ {rng['rows'][1] + 1}행 {rng['cols'][1] + 1}열을 합쳤다"
        else:
            tb.split(rng["rows"][0], rng["cols"][0], a.get("rows"), a.get("cols"), doc.ids)
            msg = f"{rng['rows'][0] + 1}행 {rng['cols'][0] + 1}열을 나눴다"
    elif op == "widths":
        tb.set_widths(a.get("widths") or [])
        msg = "열 폭을 " + ":".join(str(x) for x in a.get("widths")) + " 로 맞췄다"
    new_tbl = tb.to_xml()
    if op == "widths":
        # 폭을 바꿔 접히는 칸이 늘면 바꾸지 않는다 — 12-25 v4 1225 요청 3: 19열 서식 표(요약본)를 고르게 나눠 접힘 1칸→8칸, 서식 열 폭이 망가짐
        from zzaimy.app import webhwp_lint as _lint_w
        sx_w = doc.secs[t["sec"]]

        def _folds(x: str) -> int:
            m_ = re.search(r"좁은 열에 긴 글 (\d+)칸", " ".join(_lint_w.table_problems(x, sx_w)))
            return int(m_.group(1)) if m_ else 0
        f0, f1 = _folds(xml), _folds(new_tbl)
        if f1 > f0:
            raise EditError(f"열 폭을 이렇게 바꾸면 세로로 접히는 칸이 {f0}칸 → {f1}칸으로 는다 — 바꾸지 않았다(표는 그대로). "
                            "글이 긴 열만 조금 넓히고 짧은 값만 든 열에서 덜어 오거나, 서식이 정한 폭이면 그대로 둔다.")
    if op in ("head", "align", "shade", "valign"):
        new_tbl = _restyle(tb, new_tbl, op, a, doc)
        msg = {"head": f"머리줄을 {a.get('rows', 1)}행으로 했다", "align": "정렬을 바꿨다", "shade": "음영을 바꿨다",
               "valign": "세로 정렬을 바꿨다"}[op]
    _replace_table(doc, t, _unmask(t, new_tbl))
    after = _Table(new_tbl)
    return (doc if keep_doc else doc.pack()), f"표{t['no']}: {msg} — 지금 {after.nr}행×{after.nc}열."


def _restyle(tb: _Table, tbl: str, op: str, a: dict, doc: _Doc) -> str:
    """칸 범위의 모양 — 머리줄(음영·굵게·가운데·제목 줄 반복), 정렬, 음영, 세로 정렬."""
    tb2 = _Table(tbl)
    hdr = doc.hdr
    if op == "head":
        n = _int(a.get("rows"), "rows(머리줄 행 수)", 0, max(tb2.nr - 1, 0), default=1)
        fill = _color(a.get("fill") or hs.HOUSE["head_fill"])
        targets = [(x, x["r"] < n) for x in tb2.cells if x["r"] < max(n, 1)]
    else:
        targets = [(x, True) for x in tb2.cells_in(_range(a, tb2))]
    for x, on in targets:
        y = x["xml"]
        if op == "head":
            bf = re.search(r'borderFillIDRef="(\d+)"', y).group(1)
            y = re.sub(r'(<hp:tc\b[^>]*\bborderFillIDRef=")\d+', rf"\g<1>{hdr.fill_clone(bf, fill if on else 'none')}", y, count=1)
            y = re.sub(r'(<hp:run\b[^>]*\bcharPrIDRef=")(\d+)(")', lambda m: f"{m.group(1)}{hdr.char(m.group(2), bold=on)}{m.group(3)}", y)
            if on:
                y = re.sub(r'(<hp:p\b[^>]*\bparaPrIDRef=")(\d+)(")', lambda m: f"{m.group(1)}{hdr.para(m.group(2), 'CENTER')}{m.group(3)}", y)
        elif op == "align":
            al = ALIGNS.get(str(a.get("align") or ""), "")
            if not al:
                raise EditError("align 은 가운데|왼쪽|오른쪽|양쪽 이다.")
            y = re.sub(r'(<hp:p\b[^>]*\bparaPrIDRef=")(\d+)(")', lambda m: f"{m.group(1)}{hdr.para(m.group(2), al)}{m.group(3)}", y)
        elif op == "valign":
            va = VALIGNS.get(str(a.get("valign") or a.get("align") or ""), "")
            if not va:
                raise EditError("valign 은 위|가운데|아래 다.")
            y = re.sub(r'(<hp:subList\b[^>]*\bvertAlign=")\w+', rf"\g<1>{va}", y, count=1)
        elif op == "shade":
            bf = re.search(r'borderFillIDRef="(\d+)"', y).group(1)
            y = re.sub(r'(<hp:tc\b[^>]*\bborderFillIDRef=")\d+', rf"\g<1>{hdr.fill_clone(bf, _color(a.get('fill') or a.get('color') or '회색'))}", y, count=1)
        x["xml"] = y
    out = tb2.to_xml()
    if op == "head":
        out = re.sub(r'\brepeatHeader="\d"', f'repeatHeader="{1 if n else 0}"', out, count=1)
    return out


@_guarded
def _numval(v: str):
    # 「20,000(컨설턴트 인건비 타예산)」 — 값 뒤 괄호 덧말은 값이 아니다(12-23 v4 재회차 표138 합계가 그 행을 빼고 셈해 틀림으로 나옴)
    v = re.sub(r"^\s*([△▲-]?\d[\d,]*(?:\.\d+)?\s*(?:%|명|원|천원|백만원|개|건|회|점|곳)?)\s*[(（][^()（）]{1,40}[)）]\s*$", r"\1", str(v or ""))
    v_ = re.sub(r"[,\s]|(?:%|명|원|천원|백만원|개|건|회|점|곳)$", "", v)
    if v_ in ("-", "–", "—"):
        return 0.0
    try:
        return float(v_)
    except ValueError:
        return None


def sums_report(tb: "_Table", no) -> str:
    """표 안 합계·소계를 코드로 셈해 대조한 글 — 열마다 소계 행 값 = 바로 위 묶음 행의 합, 합계 행 값 = 소계 합(소계가 없으면 본문 행 합).
    「합계 맞는지 확인해 줘」 에 모델이 손셈으로 다른 묶음의 소계(104)까지 더해 「② 영역 6,470 ≠ 6,436 불일치」 를 지어 냈다(12-22 v4 요청 43).
    이름 없는 소계 행은 위 묶음 합과 꼭 맞는 행으로 알아본다."""
    H = 0
    while H < min(tb.nr, 4) and not any(_NUMV.match(_cell_text(tb, H, c).replace(" ", "")) for c in range(tb.nc)):
        H += 1
    if not 0 < H < tb.nr:
        return f"표{no}: 숫자 행을 찾지 못해 셈하지 않았다."
    def label(r, cut=24):
        t_ = " ".join(x for x in (_cell_text(tb, r, c) for c in range(tb.nc)) if x and _numval(x) is None)
        return t_[:cut] if cut else t_
    def head(c):
        hs = []
        for r in range(H):
            cv = tb.covering(r, c)
            t_ = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv["xml"], flags=re.S)).strip() if cv else ""
            if t_ and (not hs or hs[-1] != t_):
                hs.append(t_)
        return " › ".join(hs)[:24] or f"{c + 1}열"
    def kind(r):
        # 자르지 않은 이름으로 — 24자에서 잘린 「…기계자동차계」 가 「계$」 에 걸려 연도 첫 행을 소계로 셈했다(12-25 v4 1225 요청 16)
        lab = re.sub(r"\s", "", label(r, 0))
        # 「계」 로 끝나도 낱말 끝(「설계」「체계」)이면 소계가 아니다 — 「진로경로 설계」 행을 소계로 셈했다(12-26 v4 1225 요청 43)
        return "합계" if re.search(r"합계|총계|총액", lab) else ("소계" if re.search(r"소계|(?:^|[^가-힣])계$", lab) else "")
    out, bad_n = [], 0
    for c in range(tb.nc):
        vals = [(r, _cell_text(tb, r, c)) for r in range(H, tb.nr)]
        nums = [(r, _numval(v)) for r, v in vals if v]
        if len([1 for _, x in nums if x is not None]) < 3 or sum(1 for _, x in nums if x is None) > len(nums) / 2:
            continue
        if re.search(r"학제|연번|순번|번호|학년|연도|년도|차년|기간|순위|등급|수업\s*연한", re.sub(r"\s", "", head(c))):
            continue                                         # 더하는 값이 아닌 열 — 「학제」 2·3 을 더해 소계 틀림으로 알렸다(12-25 v4 1225 요청 16)
        if re.search(r"(?<!비)(?<!구성)(?:률|율)|평균|단가|지수|1인당", re.sub(r"\s", "", head(c))):
            continue                                         # 비율 값(취업률·달성률·1인당)은 더하지 않는다 — 합계 행 「평균 61.62%」 를 본문 합 369.71 과 대 틀림으로 알렸다(12-30 v4 1232 요청 6)
        run, subs, leaves, notes, ok = [], [], [], [], 0
        gap_sub = False
        for i_, (r, v) in enumerate(nums):
            if v is None:
                if kind(r) == "소계":
                    # 값이 「확인 필요」 인 소계 행도 묶음의 끝이다 — 건너뛰어 다음 묶음 소계(86)를 두 묶음 행 합(509)과 대
                    # 「틀림」 으로 알렸다(12-26 v4 1225 요청 43). 빠진 소계가 있으면 합계는 소계 합이 아니라 본문 행 합으로 본다
                    run = []
                    gap_sub = True
                continue
            k = kind(r)
            if k == "합계" and sum(1 for r2, v2 in nums[i_ + 1:] if v2 is not None and not kind(r2)) >= 2:
                # 뒤에 보통 행이 둘 넘게 이어지면 합계 행이 아니라 이름에 「합계」 가 든 항목이다 — 「감축 인원 합계」 아래 「감축 인정 인원」
                # 「필수 감축 인원」 이 오는 정원 감축 표를 위 행(입학정원 2,161…)과 더해 틀림 둘로 알려 걸음 열 개를 썼다(12-24 v4 회차 요청 16)
                run.append((r, v))
                leaves.append((r, v))
                continue
            tot_run = sum(x for _, x in run)
            if k == "합계":
                # 마지막 소계 뒤 소계 없는 묶음(「④ 사업관리」 3행)도 합계에 든다 — 소계 합만 견줘 2,000 ≠ 1,340 「틀림」 으로 알려
                # 모델이 맞는 표를 두고 끝맺음 글을 세 번 고쳤다(12-27 v4 1226 요청 41 표185)
                want = sum(subs) + tot_run if subs and not gap_sub else sum(x for _, x in leaves)
                mean_ = (sum(x for _, x in leaves) / len(leaves)) if len(leaves) >= 2 else None
                if mean_ is not None and abs(v - want) > 1e-6 and abs(v - round(mean_, 2)) < 0.0051:
                    ok += 1                                  # 합계 칸이 본문 행 평균이다(공시 표 「평균」) — 더한 값과 대지 않는다
                    run, subs = [], []
                    continue
                if abs(v - want) > 0.011 * max(1, abs(want)) / 100 + 1e-6:
                    notes.append(f"{r + 1}행 합계 {v:,.6g} ≠ " + (("소계 합" + (f" + 소계 없는 {len(run)}행" if run else "")) if subs and not gap_sub
                                                                 else "본문 행 합") + f" {want:,.6g}")
                else:
                    ok += 1
                run, subs = [], []
            elif k == "소계" or (len(run) >= 2 and v and abs(v - tot_run) < 1e-6):
                if abs(v - tot_run) > 1e-6:
                    notes.append(f"{r + 1}행 소계 {v:,.6g} ≠ 위 {len(run)}행({run[0][0] + 1}~{run[-1][0] + 1}행) 합 {tot_run:,.6g}")
                else:
                    ok += 1
                subs.append(v)
                run = []
            else:
                run.append((r, v))
                leaves.append((r, v))
        if notes or ok:
            bad_n += len(notes)
            out.append(f"- {c + 1}열 「{head(c)}」: " + (f"맞음 {ok}곳" if ok else "") + ("; 틀림: " + "; ".join(notes[:4]) if notes else ""))
    if not out:
        return f"표{no}: 합계·소계 행을 찾지 못했다(합계·소계 이름이 없고 위 행 합과 맞는 행도 없음)."
    return (f"[표{no} 합계 셈 — 코드가 더한 값] " + ("틀린 곳 " + str(bad_n) + "개" if bad_n else "모두 맞음") + "\n" + "\n".join(out[:20])
            + "\n(이 셈을 그대로 쓴다 — 머리로 다시 더하지 않는다. 표끼리 대조는 각 표의 합계 열·행 값을 이 결과에서 옮겨 견준다.)")


def table_view(data: bytes, a: dict) -> str:
    """표 하나의 칸 글 — 행마다 「r행: 칸 | 칸」, 합친 칸은 [합침 r×c] 로. 고칠 행·열 번호를 정하는 데 쓴다."""
    doc = _Doc(data)
    t = _pick_table(doc, a.get("table"))
    tb = _Table(_table_xml(doc, t))
    if a.get("sums"):
        return sums_report(tb, t["no"])
    cell = a.get("cell")
    if isinstance(cell, (list, tuple)) and len(cell) == 2:
        # 칸 하나의 글 전체를 문단 번호와 함께 — 표 보기는 칸마다 30자라 긴 글 칸의 「마지막 문단」 을 고칠 원문을 볼 수 없었다(12-03)
        r_, c_ = _idx(cell[0], "행"), _idx(cell[1], "열")
        tb._check_rc(r_, c_)
        note_ = _covered_note(tb, r_, c_)
        if note_:
            return note_
        cv = tb.covering(r_, c_)
        body = re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv["xml"], flags=re.S)
        paras = [x for x in (_text(p_.group(0)) for p_ in _top_ps(body)) if x]
        paras = [re.sub(r"\x00T\d+\x00", "[칸 안에 든 표 — 글 문단 아님]", x).strip() for x in paras]   # 「 T0 」 으로 보여 글로 알고 지웠다(74차 G)
        hd_ = _col_head(tb, cv["r"], cv["c"], cv["cs"])
        row_ = []
        k_ = 0
        while k_ < tb.nc:                                   # 그 행의 칸과 열 머리 — 칸을 하나씩 열어 보지 않게(12-10 v4 요청 5)
            x_ = tb.covering(cv["r"], k_)
            if x_ is None:
                k_ += 1
                continue
            if x_["r"] == cv["r"]:
                h_ = _col_head(tb, cv["r"], x_["c"], x_["cs"])
                t_ = _cell_shown(x_["xml"], 14)
                row_.append(f"{x_['c'] + 1}열 「{t_}」" + (f"[머리 {h_}]" if h_ else ""))
            k_ = x_["c"] + x_["cs"]
        return (f"표{t['no']} {r_ + 1}행 {c_ + 1}열 칸" + (f"(머리 {hd_})" if hd_ else "") + f" — 문단 {len(paras)}개\n"
                + "\n".join(f"[{k}] {p_}" for k, p_ in enumerate(paras, 1))[:6000]
                + f"\n그 행의 칸: " + " · ".join(row_)[:900]
                + "\n(한 문단만 바꾸려면 hwp_table_edit {table, op: set_paragraph, cell: [행, 열], para: 문단 번호, text: 새 문단} — 다른 문단은 그대로)")
    lines = [f"표{t['no']} — {tb.nr}행×{tb.nc}열" + (f", 필드: {', '.join(t['fields'][:8])}" if t["fields"] else "")]
    # 긴 표는 from(1부터 행 번호)부터 60행 — 늘 1행부터 보여 표 끝을 볼 수 없었다(11-12 특성화 재현 3차, 155행 표)
    try:
        want_from = int(a.get("from") or a.get("start_row") or 1)
    except (TypeError, ValueError):
        want_from = 1
    if want_from > tb.nr:
        # 표 끝을 넘어 보면 같은 쪽을 되보이지 않고 끝이라고 알린다 — 「from」 만 늘리며 37번 맴돌던 것(11-13 6차)
        raise EditError(f"표{t['no']}는 {tb.nr}행까지다 — from 을 {tb.nr} 이하로 준다. 표를 다 봤으면 다음 걸음으로 간다.")
    r_from = max(0, want_from - 1)
    if r_from:
        lines.append("1행(머리): " + " | ".join((_text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", x["xml"], flags=re.S)) or "(빈 칸)")[:30]
                                             for x in [tb.covering(0, c) for c in range(tb.nc)] if x is not None))
    shown = range(r_from, min(tb.nr, r_from + 60))
    # 가로로 합친 칸이 있는 표는 칸마다 열 번호를 붙인다 — 「지표명[합침 2×2] | 단위 | 기준값」 을 보고 단위를 2열로 세어 set_cells 값이
    # 한 칸씩 밀렸다(단위 칸에 「15.0%」, 12-26 v4 1225 요청 33 자율성과지표 표). set_cells 의 열은 이 번호다
    # 세로로 합친 칸(새 표의 묶음 이름 「경쟁력」 이 여러 행을 덮는 칸)도 같다 — 덮인 행의 「↑」 자리를 빼고 세면 값 열을 한 칸 앞으로 짚는다
    wide_ = any(x["cs"] > 1 for x in tb.cells)
    tall_ = any(x["rs"] > 1 for x in tb.cells if x["r"] >= 1)
    if wide_:
        lines.append("(가로로 합친 칸이 있어 칸 앞에 열 번호를 붙였다 — set_cells·cell 의 열은 이 번호로 준다)")
    tall_note = ("(세로로 합친 칸이 있어 칸 앞에 열 번호를 붙였다 — 「↑」 는 위 행의 합친 칸이 덮은 자리다. 그 행 값도 열 번호 그대로 짚고, "
                 "합친 칸 글은 그 칸 첫 행에서 고친다)") if tall_ and not wide_ else ""
    wide_ = wide_ or tall_
    if tb.nr > shown.stop:
        lines.append(f"(행 {r_from + 1}~{shown.stop} 만 보임 — 다음은 from: {shown.stop + 1})")
    for r in shown:
        parts = []
        c = 0
        while c < tb.nc:
            x = tb.covering(r, c)
            if x is None:
                parts.append("?")
                c += 1
                continue
            no_ = f"{c + 1}열 " if wide_ else ""
            if x["r"] != r:
                parts.append(no_ + "↑")
            else:
                tag = f"[합침 {x['rs']}×{x['cs']}]" if x["rs"] * x["cs"] > 1 else ""
                parts.append(no_ + _cell_shown(x["xml"], 30) + tag)
            c = x["c"] + x["cs"]
        lines.append(f"{r + 1}행: " + " | ".join(parts))
    if tall_note:
        lines.append(tall_note)                             # 끝에 — 첫 줄 뒤 바로 머리 행이 오는 꼴은 그대로
    return "\n".join(lines)


def _first_run_insert(xml: str, ctrl: str, drop: str) -> str:
    """구역 첫 문단(secPr 가 든 문단)에 조종 개체(쪽 번호·머리말)를 넣는다. drop 꼴의 옛 것은 지운다."""
    xml = re.sub(drop, "", xml, flags=re.S)
    m = re.search(r"</hp:secPr>(?:\s*<hp:ctrl>\s*<hp:colPr\b[^>]*/>\s*</hp:ctrl>)?", xml)
    if not m:
        raise EditError("구역 정의(secPr)를 찾지 못했다.")
    return xml[:m.end()] + ctrl + xml[m.end():]


_TOC_LINE = re.compile(r'(<hp:t>)([^<]{2,120}?)(<hp:tab\b[^>]*\bleader="[1-9]\d*"[^>]*/>)(\s*)(\d{1,4}|0)(</hp:t>)')


def _norm_toc(t: str) -> str:
    """견줄 글 — XML 기호(&lt;)를 풀고 글자·숫자·로마 숫자만 남긴다(따옴표 ’·물결 ~·괄호 모양이 쪽 글과 달라 못 찾았다, 11-16)."""
    import html
    return re.sub(r"[^0-9A-Za-z가-힣Ⅰ-Ⅻ]", "", html.unescape(t or ""))


def toc_pages(data: bytes, a: dict, pdf_text=None) -> tuple[bytes, str]:
    """목차 쪽 번호 채우기 — 목차 줄(「제목 ······ 0」: 글, 점선 탭, 숫자)마다 그 제목이 본문에 처음 나오는 쪽을 실제로 쪽을 나눠 그려 본 결과
    (기안기 필터 서버 → PDF → 쪽마다 글)에서 찾아 숫자를 바꾼다. 쪽에 찍힌 번호(「- 21 -」)가 있으면 그 번호를, 없으면 몇째 쪽인지.
    서식이 목차 쪽 번호를 「0」 으로 비워 두고 AURA 가 손대지 않아 끝까지 0 으로 남았다(11-16 14차). pdf_text 는 시험용(쪽 글 목록)."""
    doc = _Doc(data)
    hits = [(n, m) for n in doc.sec_names for m in _TOC_LINE.finditer(doc.secs[n])]
    if not hits:
        raise EditError("목차 줄(제목 ······ 쪽 번호)을 찾지 못했다.")
    if pdf_text is None:
        import shutil, subprocess
        from zzaimy.app import webhwp_convert
        pdf = webhwp_convert.convert(data, "HWPX", "PDF", "toc.pdf")
        exe = shutil.which("pdftotext")
        if not exe:
            raise EditError("쪽을 잴 도구(pdftotext)가 이 서버에 없다.")
        out = subprocess.run([exe, "-layout", "-", "-"], input=pdf, capture_output=True, timeout=180)
        pdf_text = out.stdout.decode("utf-8", "ignore").split("\f")
    pages = [_norm_toc(p) for p in pdf_text]
    titles = [_norm_toc(m.group(2)) for _n, m in hits]
    toc_pg = {i for i, p in enumerate(pages) if sum(1 for t in titles if t and t in p) >= 3}

    def printed(i: int) -> int:
        for ln in reversed([x for x in pdf_text[i].splitlines() if x.strip()][-3:]):
            m = re.fullmatch(r"\s*-?\s*(\d{1,4})\s*-?\s*", ln)
            if m:
                return int(m.group(1))
        return i + 1
    done, miss = 0, []
    for n in doc.sec_names:
        def rep(m):
            nonlocal done
            t = _norm_toc(m.group(2))
            i = next((k for k, p in enumerate(pages) if k not in toc_pg and t and t in p), None)
            if i is None:
                miss.append(m.group(2).strip())
                return m.group(0)
            done += 1
            return m.group(1) + m.group(2) + m.group(3) + m.group(4) + str(printed(i)) + m.group(6)
        doc.secs[n] = _TOC_LINE.sub(rep, doc.secs[n])
    msg = f"목차 {done}줄의 쪽 번호를 실제 쪽에 맞췄다"
    if miss:
        msg += f" · 본문에서 못 찾은 제목 {len(miss)}줄({', '.join(miss[:5])}) — 제목이 바뀌었으면 목차 글도 맞춘다"
    return doc.pack(), msg + "."


def tables_pipe_text(data: bytes, limit: int = 60) -> str:
    """작업본 표들을 「| 칸 | 칸 |」 줄로 — 수치 관문 근거의 셈(table_sums.derive)이 작업본 표를 보게 한다. 표 사이는 빈 줄.
    12-04 시나리오 F 36차: 담당자가 6월 진로 멘토링을 42→45 로 고치게 하자 인원·합계는 고쳤지만 비중(%) 4칸을 「확인 필요」 로 비웠다 —
    근거의 셈이 원자료(엑셀) 표만 보고, 고친 작업본 표(80/180)는 태그를 지운 평문이라 셈하지 못했다."""
    try:
        doc = _Doc(data)
        out = []
        for t in list_tables(doc)[:limit]:
            tb = _Table(_table_xml(doc, t))
            rows = [[_cell_text(tb, r, c).replace("|", " ").replace("\n", " ") for c in range(tb.nc)] for r in range(tb.nr)]
            if len(rows) >= 3:
                out.append("\n".join("| " + " | ".join(r) + " |" for r in rows))
        return "\n\n".join(out)
    except Exception:
        return ""


_FREE_FORM = re.compile(r"자유\s*롭게\s*(?:작성|기술|서술|써)|자유\s*(?:서술|형식|기술)")
_NUMBERED = re.compile(r"^\s*(?:\d+[.)]|[가-하][.)]|\(\d+\)|[□○●▪◦-])\s")


def body_cell_note(data: bytes, a: dict) -> str:
    """표 하나를 기준(at.table)으로 그 표 앞·뒤에 넣었는데 기준 표가 본문 글(긴 서술)이 든 칸을 품은 머리 표면 한 줄(아니면 빈 글).
    12-06 71차 G 2단계: 날짜별 표를 「표2 뒤」 로 넣어 본문 칸 밖(양식 끝)에 놓고, 지우다 꼬여 같은 표가 둘 남았다."""
    at = a.get("at") if isinstance(a.get("at"), dict) else {}
    if at.get("table") in (None, "") or not data:
        return ""
    try:
        doc = _Doc(data)
        t = _pick_table(doc, at["table"])
        tb = _Table(_table_xml(doc, t))
        for r in range(tb.nr):
            for c in range(tb.nc):
                tx = _cell_text(tb, r, c)
                if len(tx) >= 300:
                    return (f" [자리] 표{t['no']} 의 {r + 1}행 {c + 1}열은 본문 글({len(tx)}자)이 든 칸이다 — 새 표는 그 칸 밖(표 {'앞' if str(at.get('where')) == 'before' else '뒤'})에 들어갔다. "
                            "본문 안 어느 문단 뒤에 두려던 것이면 이 표를 delete_table 로 지우고 at: {after_text: 그 문단의 앞부분} 으로 다시 넣는다.")
    except Exception:
        return ""
    return ""


def free_form_note(a: dict, start_texts) -> str:
    """양식 안내가 「자유롭게 작성」 인 작업본에서 칸 하나에 개조식 번호 줄 넷 이상을 넣었으면 한 줄(아니면 빈 글).
    12-04 G 37·38차: 본문 칸이 「사진을 첨부하여 자유롭게 작성하여 주세요」 인 양식에 hwp_write 가 없어(절 필드 없음) set_cells 로 쓰면서
    「1. 활동 개요 / 가. … / 나. …」 개조식으로 채웠다 — 쓰기 도구의 서술형 지침(자유 서술 칸)이 칸 채우기 길에는 닿지 않았다."""
    if not any(_FREE_FORM.search(str(x)) for x in start_texts or []):
        return ""
    vals = a.get("values") if isinstance(a.get("values"), list) else []
    cells = [str(c) for r in vals for c in (r if isinstance(r, list) else [r]) if isinstance(c, str)]
    for c in cells:
        lines = [x for x in c.splitlines() if x.strip()]
        if len(c) >= 120 and sum(1 for x in lines if _NUMBERED.match(x)) > 3:
            return (" [문체] 이 양식은 본문을 「자유롭게 작성」 하라고 한다 — 개조식 번호 줄(1.·가.·-) 대신 「~했다」 로 끝나는 서술형 문단"
                    "(한 문단에 한 이야기, 소제목이 필요하면 짧은 제목 줄만)으로 같은 칸을 다시 쓴다. 담당자가 개조식을 바랐으면 그대로 둔다.")
    return ""


def free_form_cells(data: bytes, start_texts) -> list[str]:
    """「자유롭게 작성」 양식의 작업본에서 개조식 번호 문단이 넷 넘는 표 칸 번호(「표2:4,1」) — 다시 읽기 후보로.
    12-05 G 50차: 칸에 쓸 때 한 번 나온 [문체] 안내를 넘기고 개조식 본문으로 끝냈다(다시 읽기에는 짚는 후보가 없었다)."""
    if not any(_FREE_FORM.search(str(x)) for x in start_texts or []):
        return []
    try:
        doc = _Doc(data)
        tables = list_tables(doc)
    except EditError:
        return []
    out = []
    for t in tables:
        try:
            tb = _Table(_table_xml(doc, t))
        except Exception:
            continue
        seen = set()
        for r in range(tb.nr):
            for c in range(tb.nc):
                cell = tb.covering(r, c)
                if cell is None or (cell["r"], cell["c"]) in seen:
                    continue
                seen.add((cell["r"], cell["c"]))
                paras = [_text(p.group(0)).strip() for p in _top_ps(cell["xml"])]
                paras = [p for p in paras if p]
                if sum(len(p) for p in paras) >= 120 and sum(1 for p in paras if _NUMBERED.match(p)) > 3:
                    out.append(f"표{t['no']}:{cell['r'] + 1},{cell['c'] + 1}")
    return out


def twin_note(doc, t, evidence: str = "") -> str:
    """계획·목표 열에 집행·실적 열과 같은 수가 여러 행 — 한 값을 두 열에 넣은 꼴이면 한 줄(아니면 빈 글).
    evidence 를 주면 그 글에 계획·목표 낱말이 있을 때(자료에 계획 값이 따로 있을 수 있다) 짚지 않는다.
    12-04 시나리오 D 34차: 첫 요청이 걸음 한도로 끝나 끝맺음 검사가 돌지 않았고 「계획 금액」=「집행 금액」 4행이 남았다 — 채운 자리에서 짚는다."""
    from zzaimy.app.doc_review import twin_columns
    try:
        tb = _Table(_table_xml(doc, t))
        rows = [[re.sub(r"[원명건회%\s]", "", _cell_text(tb, r, c)) for c in range(tb.nc)] for r in range(tb.nr)]
        if not rows:
            return ""
        rows[0] = [_cell_text(tb, 0, c) for c in range(tb.nc)]
        tw = twin_columns(rows)
    except Exception:
        return ""
    if not (tw and re.search(r"계획|목표|예산|배정|편성", tw[0]) and re.search(r"집행|실적|결과|달성|사용", tw[1])):
        return ""
    kw = re.sub(r"\s*(?:금액|액|\(.*\))\s*$", "", tw[0]).strip() or tw[0]
    if evidence.strip() and re.search(re.escape(kw[:2]), evidence):
        return ""
    # 어느 열을 바꾸고 어느 열은 둘지 열 번호로 — 12-04 D 35차: 「그 열 칸」 을 두 열로 읽어 집행 금액까지 「확인 필요」 로 지우고 집행률 100% 는 남겼다
    head = rows[0]
    pc = next((j for j, h in enumerate(head) if h.strip() == tw[0]), None)
    ec = next((j for j, h in enumerate(head) if h.strip() == tw[1]), None)
    rc = [j for j, h in enumerate(head) if re.search(r"률|비율|%", h) and j not in (pc, ec)]
    if pc is None or ec is None:
        return ""
    cols = sorted([pc] + rc)
    args_ = []
    for r in range(1, len(rows)):
        if rows[r][pc].strip() and rows[r][pc].strip() == rows[r][ec].strip():
            for j in cols:
                args_.append(f"[{r + 1}, {j + 1}]")
    return (f"표{t['no']} 「{tw[0]}」({pc + 1}열) 이 「{tw[1]}」({ec + 1}열) 과 {tw[2]}행 같은 값이다 — 자료에 {kw[:2]} 값이 따로 없으면 지어 넣지 말고 "
            f"{pc + 1}열" + (" 과 그 값으로 셈한 비율 " + "·".join(f"{j + 1}열" for j in rc) if rc else "")
            + f" 칸만 「확인 필요」 로 바꾼다(hwp_table_edit set_cells, 칸 {' '.join(args_[:12])}). "
            f"{ec + 1}열(「{tw[1]}」)의 값은 자료에 있는 값이니 그대로 둔다")


_NUMV = re.compile(r"^[△▲-]?\d[\d,]*(?:\.\d+)?\s*(?:%|명|원|천원|백만원|개|건|회|점|곳|개사)?$")
_COL_KIND = (("비율", re.compile(r"(?:비율|비중|점유율)(?:\s*\(%\))?$|^%$|\(%\)$")),
             ("인원", re.compile(r"(?:인원|정원|학생\s*수|건수|횟수)(?:\s*\(명\))?$|\(명\)$")),
             ("이름", re.compile(r"(?:학과|과정|기관|사업|프로그램|업체|기업|과제)\s*명$|명칭")),
             ("학제", re.compile(r"^학제$")),
             ("학점", re.compile(r"학점$")))


def _fits(kind: str, v: str) -> bool:
    v_ = v.replace(" ", "")
    num = bool(_NUMV.match(v_))
    if kind == "비율":
        return num and float(re.sub(r"[^\d.]", "", v_.replace(",", "")) or 0) <= 100
    if kind == "인원":
        return num and not re.search(r"\d\.\d", v_)
    if kind == "학제":
        return bool(re.fullmatch(r"[1-6](?:년제?)?", v_))
    if kind == "학점":
        return bool(re.fullmatch(r"\d{1,3}(?:\.\d)?(?:\(\d{1,3}\))?(?:학점)?", v_))
    return not num and bool(re.search(r"[가-힣A-Za-z]", v_))


def shift_note(doc, t) -> str:
    """머리 뜻과 값 꼴이 어긋난 열 — 「학제」 열에 학과 이름, 「비율」 열에 138, 「인원」 열에 6.4. 둘 넘으면 값이 한 칸씩 밀려 들어간 꼴이라 한 줄로 알린다.
    12-22 v4 쪽 그림 비교: 머리는 「학과명」 2칸인데 본문을 분야·대학·학과 3칸으로 다시 짜 학제·인원·비율이 모두 한 칸씩 밀렸다(표33). 판단은 에이전트."""
    try:
        tb = _Table(_table_xml(doc, t))
    except Exception:
        return ""
    H = 0
    while H < min(tb.nr, 4) and not any(_NUMV.match(_cell_text(tb, H, c).replace(" ", "")) for c in range(tb.nc)):
        H += 1
    if not 0 < H < tb.nr:
        return ""
    bad = []
    for c in range(tb.nc):
        lab = ""
        for r in range(H - 1, -1, -1):
            cv = tb.covering(r, c)
            if cv is not None:
                lab = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv["xml"], flags=re.S)).strip()
                if lab:
                    break
        kind = next((k for k, rx in _COL_KIND if rx.search(lab)), None) if len(lab) <= 12 else None
        if not kind and H >= 2:
            # 아래 머리(「교양」「전임」)에 뜻이 없으면 위 머리(「졸업이수 학점」「교원 수」)로 — 학점·인원 열에 학과 이름·「138명」 이
            # 한 칸씩 밀려 들었는데 「학과 정원」 한 열만 걸려 알리지 않았다(12-26 v4 1226 요청 5)
            for r in range(H - 2, -1, -1):
                cv = tb.covering(r, c)
                up = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv["xml"], flags=re.S)).strip() if cv else ""
                if up and up != lab and len(up) <= 12:
                    kind = next((k for k, rx in (_COL_KIND[4], ("인원", re.compile(r"(?:교원|학생|직원|인원)\s*수$"))) if rx.search(up)), None)
                    if kind:
                        lab = f"{up} › {lab}"
                    break
        if not kind:
            continue
        vals = [v for r in range(H, tb.nr) for v in [_cell_text(tb, r, c)]
                if v and not re.search(r"합계|소계|^계$|확인 필요", v)
                and not re.fullmatch(r"[↑↓〃\-–—·.]+|\(?(?:명|%|원|천원|백만원|개|건|회|점|학과|년)\)?|\d{1,2}[.)]|[①-⑳]|[가-하][.)]", v.strip())]   # 단위 줄·자리표·번호 머리는 값이 아니다
        if len(vals) < 3:
            continue
        miss = [v for v in vals if not _fits(kind, v)]
        if len(miss) >= max(3, int(len(vals) * 0.6)):
            bad.append(f"「{lab[:12]}」({c + 1}열)에 「{miss[0][:14]}」")
    if len(bad) < 2:
        return ""
    return (f"표{t['no']} 머리와 값 꼴이 맞지 않는 열 {len(bad)}개: " + ", ".join(bad[:4])
            + " — 값이 한 칸씩 밀려 들어간 꼴이다. 머리 칸 수(합친 머리 포함)와 행마다 넣은 값의 칸 수를 맞춰 다시 넣는다"
            "(이름 단계가 머리보다 많으면 한 칸에 「대학 › 학과」 로 합치거나 머리를 늘린다).")


def table_check_text(data: bytes, no) -> str:
    """표 하나를 검사한 결과 한 줄 — 문제가 없으면 빈 글(webhwp_lint.table_problems)."""
    from zzaimy.app import webhwp_lint as _lint
    try:
        doc = _Doc(data)
        t = _pick_table(doc, no)
        probs = _lint.table_problems(_table_xml(doc, t), doc.secs[t["sec"]])
        tw_ = twin_note(doc, t)
        if tw_:
            probs.append(tw_)
        sh_ = shift_note(doc, t)
        if sh_:
            probs.append(sh_)
    except Exception:
        return ""
    return (f" [표{t['no']} 보기 검사] " + " / ".join(probs)) if probs else f" [표{t['no']} 보기 검사] 문제 없음."


@_guarded
def table_clone(data: bytes, a: dict) -> tuple[bytes, str]:
    """표 복제 — 표 N(서식의 예시 표 등)을 모양 그대로(테두리·음영·합친 칸·열 비율·글자) 바로 아래에 하나 더 둔다. 칸 안 누름틀은 떼어
    이름이 겹치지 않게 하고, 칸 글은 count 를 주면 비운다(keep_text: false). 복제한 표는 표 고치기(행·열 늘리기·줄이기, set_cells)로
    내용에 맞춘다. 예시 표를 쓸지 새 표를 만들지는 에이전트가 정한다(11-16 사용자: 양식의 예시 표가 맞으면 복제해 쓰고, 아니면 새 표)."""
    doc = _Doc(data)
    t = _pick_table(doc, a.get("table"))
    n, ps, pe = _table_para_span(doc, t["no"])
    para = doc.secs[n][ps:pe]
    para = re.sub(r"<hp:ctrl><hp:fieldBegin\b.*?</hp:fieldBegin></hp:ctrl>|<hp:ctrl><hp:fieldBegin\b[^>]*/></hp:ctrl>", "", para, flags=re.S)
    para = re.sub(r"<hp:ctrl><hp:fieldEnd\b[^>]*/></hp:ctrl>", "", para)
    if a.get("keep_text") in (False, "false", 0, "0"):
        para = re.sub(r"(<hp:t\b[^>]*>)[^<]*(</hp:t>)", r"\1\2", para)
    para = re.sub(r'(<hp:tbl\b[^>]*\bid=")\d+', lambda m: m.group(1) + str(int(doc.ids.new())), para, count=1)
    para = re.sub(r'(<hp:p\b[^>]*\bid=")\d+', lambda m: m.group(1) + "0", para)
    para = wf._LINESEG.sub("", para)
    doc.secs[n] = doc.secs[n][:pe] + para + doc.secs[n][pe:]
    new_no = t["no"] + 1
    return doc.pack(), (f"표{t['no']}를 모양 그대로 복제해 바로 아래에 표{new_no}로 두었다(뒤 표 번호는 하나씩 밀림). "
                        f"hwp_table_edit 로 표{new_no}의 행·열을 내용에 맞추고 set_cells 로 채운다.")


@_guarded
def page_number(data: bytes, a: dict) -> tuple[bytes, str]:
    doc = _Doc(data)
    pos_in = str(a.get("position") or "아래 가운데")
    pos = PAGE_NUM_POS.get(pos_in) or (pos_in if pos_in in PAGE_NUM_POS.values() else "")
    off = pos_in in ("없음", "none", "NONE")
    if not pos and not off:
        raise EditError(f"position 은 {', '.join(PAGE_NUM_POS)} 또는 없음 이다.")
    fmt_in = str(a.get("format") or "1")
    fmt = PAGE_NUM_FMT.get(fmt_in) or (fmt_in if fmt_in in PAGE_NUM_FMT.values() else "")
    if not fmt:
        raise EditError(f"format 은 {', '.join(PAGE_NUM_FMT)} 가운데 하나다.")
    side = "-" if a.get("dash") in (True, "true", "1", 1, "-") else ""
    n = doc.sec_names[0]
    ctrl = "" if off else f'<hp:ctrl><hp:pageNum pos="{pos}" formatType="{fmt}" sideChar="{side}"/></hp:ctrl>'
    xml = _first_run_insert(doc.secs[n], ctrl, r"<hp:ctrl><hp:pageNum\b[^>]*/></hp:ctrl>")
    for other in doc.sec_names[1:]:
        doc.secs[other] = re.sub(r"<hp:ctrl><hp:pageNum\b[^>]*/></hp:ctrl>", "", doc.secs[other])
    if a.get("start") not in (None, ""):
        try:
            start = int(a["start"])
        except (TypeError, ValueError):
            raise EditError("start 는 시작 쪽 번호(숫자)다.")
        xml = re.sub(r'(<hp:startNum\b[^>]*\bpage=")\d+', rf"\g<1>{max(0, start)}", xml, count=1)
    doc.secs[n] = xml
    return doc.pack(), ("쪽 번호를 뺐다." if off else f"쪽 번호: {pos_in} · 꼴 {fmt_in}{' · 줄표' if side else ''}"
                        + (f" · {a['start']}쪽부터" if a.get("start") not in (None, "") else "") + ".")


@_guarded
def header_footer(data: bytes, a: dict) -> tuple[bytes, str]:
    doc = _Doc(data)
    n = doc.sec_names[0]
    xml = doc.secs[n]
    pp, cp = doc.refs()
    out = []
    width = _width_at(xml, 0)
    al = ALIGNS.get(str(a.get("align") or ""), "")
    pp2 = doc.hdr.para_ex(pp, align=al) if al else pp
    for kind, valign, mkey in (("header", "TOP", "header"), ("footer", "BOTTOM", "footer")):
        if kind not in a or a.get(kind) is None:
            continue
        text = str(a.get(kind) or "")
        drop = rf'<hp:ctrl><hp:{kind}\b[^>]*applyPageType="BOTH"[^>]*>.*?</hp:{kind}></hp:ctrl>'
        if not text.strip():
            xml = re.sub(drop, "", xml, flags=re.S)
            out.append(f"{'머리말' if kind == 'header' else '꼬리말'}을 뺐다")
            continue
        h = re.search(rf'<hp:margin\b[^>]*\b{mkey}="(\d+)"', xml)
        paras = "".join(hf.paragraph_xml(ln, pp2, cp).replace('<hp:p id="0"', f'<hp:p id="{doc.ids.new()}"', 1)
                        for ln in hf.split_lines(text)[:5])
        ctrl = (f'<hp:ctrl><hp:{kind} id="{doc.ids.new()}" applyPageType="BOTH"><hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" '
                f'vertAlign="{valign}" linkListIDRef="0" linkListNextIDRef="0" textWidth="{width}" textHeight="{h.group(1) if h else 4252}" '
                f'hasTextRef="0" hasNumRef="0">{paras}</hp:subList></hp:{kind}></hp:ctrl>')
        xml = _first_run_insert(xml, ctrl, drop)
        out.append(f"{'머리말' if kind == 'header' else '꼬리말'} 「{text[:30]}」")
    if not out:
        raise EditError("header·footer 가운데 하나를 준다(빈 글이면 그것을 뺀다).")
    doc.secs[n] = xml
    return doc.pack(), ", ".join(out) + "."


def _target_para(doc: _Doc, a: dict) -> tuple[str, int, int]:
    """짚은 문단 — field(절이면 그 제목 문단, 칸이면 필드 문단) 또는 text(그 글이 든 문단)."""
    if a.get("field"):
        n, pos = _find_field(doc, str(a["field"]))
        xml = doc.secs[n]
        me, _ = _siblings(xml, pos)
        name = _resolve_field(doc, str(a["field"]))
        if name.startswith("절:"):                         # 절 필드는 제목 아래 문단 — 제목 문단을 짚는다(사이의 작성방법 상자는 건너뛴다)
            ps = [p for p in _paras(xml) if p[2] == me[2] and p[1] <= me[0] and not _is_guide_para(xml[p[0]:p[1]])]
            if ps:
                return n, ps[-1][0], ps[-1][1]
        return n, me[0], me[1]
    if a.get("text"):
        return _find_text(doc, str(a["text"]))
    raise EditError("field 나 text 로 문단을 짚는다.")


@_guarded
def page_break(data: bytes, a: dict) -> tuple[bytes, str]:
    doc = _Doc(data)
    n, s, e = _target_para(doc, a) if a.get("table") in (None, "") else (doc.sec_names[0], 0, 0)
    on = a.get("on", True) not in (False, "false", "0", 0)
    xml = doc.secs[n]
    p = xml[s:e]
    want = re.sub(r"\s+", "", str(a.get("text") or ""))
    if a.get("table") not in (None, ""):
        # {table: N} — 그 표를 품은 본문 문단에 건다(표째 새 쪽에서 시작: 붙임 쪽 표지 상자처럼 쪽 첫머리가 표인 경우)
        no_ = int(str(a["table"]).lstrip("표").strip())
        t_ = next((x for x in list_tables(doc) if x["no"] == no_), None)
        if not t_:
            raise EditError(f"표{no_} 가 없다 — hwp_tables 로 표 번호를 본다.")
        n = t_["sec"]
        xml = doc.secs[n]
        s, e = next(((ps, pe) for ps, pe, depth in _paras(xml) if depth == 0 and ps <= t_["s"] < pe), (None, None))
        if s is None:
            raise EditError(f"표{no_} 를 품은 본문 문단을 찾지 못했다.")
        p = xml[s:e]
        a = {k: v for k, v in a.items() if k != "text"}
    in_cell = any(ps == s and depth > 0 for ps, _pe, depth in _paras(xml))
    if on and want and (in_cell or "<hp:tbl" in p and want not in re.sub(r"\s+", "", _text(re.sub(r"<hp:tbl\b.*</hp:tbl>", "", p, flags=re.S)))):
        # 짚은 글이 표 칸 안에 있다 — 그 표를 품은 문단에 쪽 나누기를 걸면 표 전체가 다음 쪽으로 밀린다(12-08 캡스톤: 첫 장 표의
        # 「[붙임 1] 경비지급 내역서」 칸 글을 짚어 첫 장 표가 둘째 쪽으로). 표 밖에 같은 글로 시작하는 문단이 있으면 그 문단에, 없으면 알린다
        hit = None
        for n2 in doc.sec_names:
            x2 = doc.secs[n2]
            for ps, pe, depth in _paras(x2):
                if depth or "<hp:tbl" in x2[ps:pe]:
                    continue
                if want in re.sub(r"\s+", "", _text(x2[ps:pe])):
                    hit = (n2, ps, pe)
                    break
            if hit:
                break
        if not hit:
            tno_ = next((x["no"] for x in list_tables(doc) if x["sec"] == n and x["s"] <= s < x["e"]), None)
            raise EditError(f"쪽을 나누지 않았다 — 「{a.get('text')}」 은 표{tno_ or ''} 칸 안의 글이다. 그 표가 새 쪽의 첫머리(붙임 쪽 표지 상자 등)면 "
                            f"hwp_page_break {{table: {tno_ or 'N'}}} 로 표째 새 쪽으로 보내고, 아니면(앞 쪽 표 안의 글) 새 쪽에서 시작할 표 밖 첫 문단 글을 text 로 짚는다.")
        n, s, e = hit
        xml = doc.secs[n]
        p = xml[s:e]
    p2 = re.sub(r'(<hp:p\b[^>]*\bpageBreak=")\d', rf"\g<1>{1 if on else 0}", p, count=1)
    doc.secs[n] = xml[:s] + _strip_ls(p2) + xml[e:]
    return doc.pack(), f"「{_text(p)[:30]}」 앞에서 쪽을 {'나눴다' if on else '나누지 않게 했다'}."


def _live_fail_hint(st: dict) -> str:
    """기안기 명령이 표 칸 번호(「표2:4,1」)를 필드로 찾다 실패했으면 그 칸을 바꾸는 파일 도구를 알린다 — 12-06 65차 A: 칸 들여쓰기를 기안기
    동작으로만 거듭하다 「표 칸에는 들여쓰기 도구가 없다」 고 답했다."""
    if (st or {}).get("status") != "error":
        return ""
    m = re.search(r"표\s*\d+\s*:\s*\d+\s*,\s*\d+", str(st.get("result") or ""))
    if not m:
        return ""
    cid = re.sub(r"\s+", "", m.group(0))
    return (f" 「{cid}」 은 기안기 필드가 아니라 표 칸 번호다 — 그 칸 문단 모양(첫 줄 들여쓰기·정렬·왼쪽 여백)은 "
            f"hwp_text_style {{scope: {{field: \"{cid}\"}}, indent_mm: …}} 로, 칸 글은 hwp_table_edit 로 바꾼다(파일에 바로 반영).")


def _norm_scope(scope):
    """칸을 다른 이름으로 짚은 범위를 {field: 「표N:r,c」} 로 — {cell: 「표2:4,1」}, {table: 2, cell: [4, 1]}. 12-06 65차 A: {cell: 「표2:4,1」} 을
    「scope 는 …」 로 막자 기안기 동작만 거듭하다 「표 칸에는 들여쓰기 도구가 없다」 고 답했다."""
    if isinstance(scope, dict) and not scope.get("field") and not scope.get("text"):
        cell = scope.get("cell", scope.get("칸", scope.get("id")))
        tno = str(scope.get("table") or scope.get("표") or "").lstrip("표").strip()
        if isinstance(cell, (list, tuple)) and len(cell) == 2 and tno:
            return {"field": f"표{tno}:{cell[0]},{cell[1]}"}
        if isinstance(cell, str) and cell.strip():
            return {"field": cell.strip()}
        if tno.isdigit() and cell in (None, ""):
            return {"field": f"표{tno}"}                     # {table: 8} — 표 하나 전체(_scope_spans)
    return scope


def _scope_spans(doc: _Doc, a: dict) -> list[tuple[str, int, int]]:
    if a.get("_head_at"):                                  # 절 제목 문단 그 자리(목차의 같은 글이 아니라)
        n_, s_, e_ = a["_head_at"]
        return [(n_, s_, e_)]
    scope = a.get("scope") or "all"
    scope = _norm_scope(scope)
    if scope == "all":
        return [(n, 0, len(doc.secs[n])) for n in doc.sec_names]
    cid = re.fullmatch(r"\s*표\s*(\d+)\s*:\s*(\d+)\s*,\s*(\d+)\s*", str(scope.get("field") if isinstance(scope, dict) else scope or ""))
    if cid:
        # 표 칸 번호(「표2:4,1」 — hwp_map·hwp_clear 가 쓰는 칸 이름)로 짚은 범위 = 그 칸 안 문단들. 12-06 63차 G: 본문이 큰 칸인 양식에서
        # 「들여쓰기」 를 {field: 「표2:4,1」} 로 주자 「필드가 없다」 로 막혀, 기안기 대기 명령만 거듭하다 반영되지 않았다
        no, r, c = (int(x) for x in cid.groups())
        # 안에 표를 품은 바깥 표도 칸 범위는 짚을 수 있다(12-08 대화 947: 제출 문구 칸에 작은 표가 든 표8 의 「표8:10,3」 이 「표8 가 없다」)
        t = next((x for x in list_tables(doc) if x["no"] == no), None)
        if not t:
            raise EditError(f"표{no} 가 없다 — hwp_tables 로 표 번호를 본다.")
        txml = doc.secs[t["sec"]][t["s"]:t["e"]]
        for m in re.finditer(r"<hp:tc\b.*?</hp:tc>", txml, re.S):
            if re.search(rf'<hp:cellAddr colAddr="{c - 1}" rowAddr="{r - 1}"/>', m.group(0)) and "<hp:tbl" not in m.group(0):
                return [(t["sec"], t["s"] + m.start(), t["s"] + m.end())]
        raise EditError(f"표{no} 에 {r}행 {c}열 칸이 없다(합친 칸에 덮인 자리면 그 칸의 첫 행·열로) — hwp_table_view 로 칸을 본다.")
    tno = re.fullmatch(r"\s*표\s*(\d+)\s*", str(scope.get("field") if isinstance(scope, dict) else scope or ""))
    if tno and str(scope.get("field") if isinstance(scope, dict) else scope).strip() not in field_names(doc):
        # 「표8」 — hwp_tables·hwp_map 이 쓰는 표 번호로 짚은 범위 = 그 표 전체(안에 든 표 포함). 12-08 대화 947: {field: 「표8」} 이
        # 「필드가 없다」 로 막혀 scope 없이 문서 전체에서 다시 바꿨다(같은 글이 다른 표에도 있으면 함께 바뀐다)
        no = int(tno.group(1))
        t = next((x for x in list_tables(doc) if x["no"] == no), None)
        if not t:
            raise EditError(f"표{no} 가 없다 — hwp_tables 로 표 번호를 본다.")
        return [(t["sec"], t["s"], t["e"])]
    if isinstance(scope, dict) and scope.get("field") or isinstance(scope, str) and scope.startswith(("절:", "칸:")):
        name = scope["field"] if isinstance(scope, dict) else scope
        if _resolve_field(doc, name).startswith("절:"):
            return [_section_span(doc, name)]
        n, pos = _find_field(doc, name)
        me, _ = _siblings(doc.secs[n], pos)
        return [(n, me[0], me[1])]
    if isinstance(scope, dict) and scope.get("text"):
        return [_find_text(doc, scope["text"])]
    raise EditError("scope 는 all | {field: 절·칸 필드 이름, 「표2」 꼴 표 전체 또는 「표2:4,1」 꼴 표 칸} | {text: 문단 글} 이다.")


def _in_table(xml: str, pos: int) -> bool:
    return xml.rfind("<hp:tbl", 0, pos) > xml.rfind("</hp:tbl>", 0, pos)


# 글 갈래로 고르기(hwp_text_style role) — 「표 제목은 가운데」「본문만 10pt」「주석은 9pt」 같은 요청. 갈래는 글 꼴로만 가린다
TEXT_ROLES = {"제목": "heading", "heading": "heading", "본문": "body", "body": "body", "표 제목": "caption", "캡션": "caption",
              "caption": "caption", "주석": "note", "note": "note", "상자": "box", "인용": "box", "box": "box",
              "표 칸": "cell", "cell": "cell"}
_CAPTION = re.compile(r"^\s*[<\[〈]\s*(?:표|그림)\s*\d*(?:-\d+)?\s*[>\]〉]")
_NOTE = re.compile(r"^\s*(?:※|\*|주\s*\)|주\d*\)|출처\s*[:：])")
_HEAD_NO = re.compile(r"^\s*(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.|\d{1,2}(?:\.\d{1,2}){0,3}\.|[가-하]\.|\(?\d{1,2}\)|\(?[가-하]\))\s*\S")


def text_role(xml: str, ps: int, pe: int, in_cell_as_text: bool = False) -> str:
    """문단 하나의 글 갈래 — 상자(1×1 표 안)·표 칸·표 제목·주석·제목(번호 머리의 짧은 줄)·본문.
    in_cell_as_text: 본문이 큰 칸 하나인 양식에서 칸 안 문단도 글 꼴로 가린다."""
    if _in_table(xml, ps) and not in_cell_as_text:
        t0 = xml.rfind("<hp:tbl", 0, ps)
        m = re.match(r'<hp:tbl\b[^>]*\browCnt="(\d+)"[^>]*\bcolCnt="(\d+)"', xml[t0:t0 + 600])
        return "box" if m and m.group(1) == "1" and m.group(2) == "1" else "cell"
    t = re.sub(r"<[^>]+>", "", re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", xml[ps:pe], flags=re.S))
    t = t.replace("&lt;", "<").replace("&gt;", ">").strip()
    if _CAPTION.match(t):
        return "caption"
    if _NOTE.match(t):
        return "note"
    if _HEAD_NO.match(t) and len(t) <= 40:
        return "heading"
    return "body" if t else ""


@_guarded
def text_style(data: bytes, a: dict) -> tuple[bytes, str]:
    """글꼴·글자 크기·굵게(글자 모양)와 줄 간격·정렬·들여쓰기(문단 모양)를 범위에 한꺼번에."""
    doc = _Doc(data)
    face = str(a.get("font") or "").strip()[:40]
    pt = a.get("pt")
    bold = a.get("bold") if isinstance(a.get("bold"), bool) else None
    line = a.get("line_spacing")
    al = ALIGNS.get(str(a.get("align") or ""), "")
    left = a.get("left_mm")
    indent = a.get("indent_mm")
    try:
        pt = float(pt) if pt not in (None, "") else None
        line = int(float(line)) if line not in (None, "") else None
        left = hu(float(left)) if left not in (None, "") else None
        indent = hu(float(indent)) if indent not in (None, "") else None
    except (TypeError, ValueError):
        raise EditError("pt·line_spacing·left_mm·indent_mm 는 숫자다.")
    if pt is not None and not 4 <= pt <= 72:
        raise EditError("글자 크기는 4~72pt 다.")
    if line is not None and not 50 <= line <= 500:
        raise EditError("줄 간격은 50~500% 다.")
    if a.get("align") and not al:
        raise EditError("align 은 가운데|왼쪽|오른쪽|양쪽|배분 이다.")
    if not (face or pt or bold is not None or line or al or left is not None or indent is not None):
        raise EditError("바꿀 것(font·pt·bold·line_spacing·align·left_mm·indent_mm)을 하나 이상 준다.")
    role = a.get("role")
    if role not in (None, "") and str(role) not in TEXT_ROLES:
        raise EditError("role 은 제목|본문|표 제목|주석|상자|표 칸 이다.")
    role = TEXT_ROLES.get(str(role), "") if role not in (None, "") else ""
    if isinstance(a.get("scope"), dict):
        a = {**a, "scope": _norm_scope(a["scope"])}
    sc_ = a.get("scope")
    # 문단 글이나 칸 필드로 집어 준 범위는 표 칸 안이어도 그 문단이다 — 12-04 G 34차: 양식 본문이 큰 칸 하나라
    # 「들여쓰기」 가 {text: 「1. 활동 개요」} 에도 「범위 안에 바꿀 문단이 없다」 로 막혀 끝내 반영되지 않았다
    tables = a.get("tables") is True or role in ("box", "cell") or (isinstance(sc_, dict) and bool(sc_.get("text") or str(sc_.get("field") or "").startswith(("칸:", "표")))) \
        or (isinstance(sc_, str) and sc_.startswith(("칸:", "표")))
    big_only = False
    if not tables and role in ("", "body", "heading", "caption", "note"):
        # 범위에 표 밖 본문 문단이 없고 본문이 큰 칸(문단 5개 넘는 칸) 안에 있는 양식 — 그 큰 칸의 문단을 본문으로 본다
        has_body = False
        for n, s, e in _scope_spans(doc, a):
            xml = doc.secs[n]
            if any(s <= ps and pe <= e and not _in_table(xml, ps) and not re.search(r"<hp:p\b", xml[ps + 1:pe])
                   and re.sub(r"<[^>]+>", "", xml[ps:pe]).strip() and "<hp:secPr" not in xml[ps:pe] for ps, pe, _d in _paras(xml)):
                has_body = True
                break
        if not has_body:
            tables = big_only = True
    # 갈래(role)를 주지 않고 절·문서 넓이로 크기·굵기·정렬을 입히면 제목의 굵고 큰 글씨, 표 머리 굵기, 가운데 맞춘 표 칸·표 제목까지
    # 본문 꼴로 눌렸다(12-23 v4 재회차 요청 20: 「서식 밖 글자」 알림에 절 여덟 곳·문단 400여 개에 「11pt·굵게 끔·양쪽」). 넓은 범위에서는
    # 크기·굵기는 본문 갈래에만, 정렬은 표 칸·표 제목 밖에만 — 글꼴은 그대로 모두. 좁게 집은 범위(문단 글·칸 필드)는 그대로 다
    narrow = (isinstance(sc_, dict) and bool(sc_.get("text") or str(sc_.get("field") or "").startswith(("칸:", "표")))) \
        or (isinstance(sc_, str) and sc_.startswith(("칸:", "표")))
    keep_shape = not role and not narrow
    kept = 0
    changed = seen = 0
    for n, s, e in _scope_spans(doc, a):
        xml = doc.secs[n]
        out, pos = [], 0
        for ps, pe, _d in _paras(xml):
            if ps < s or pe > e or re.search(r"<hp:p\b", xml[ps + 1:pe]):
                continue                                      # 범위 밖, 표를 품은 문단(안쪽 문단이 따로 잡힌다)
            if ps < pos:
                continue
            if not tables and _in_table(xml, ps):
                continue
            if big_only and _in_table(xml, ps):
                sl0 = xml.rfind("<hp:subList", 0, ps)
                sl1 = xml.find("</hp:subList>", ps)
                if sl0 < 0 or sl1 < 0 or len(re.findall(r"<hp:p\b", xml[sl0:sl1])) <= 5:
                    continue                                  # 머리 칸(프로그램명·기간)은 그대로, 본문 큰 칸만
            if role and text_role(xml, ps, pe, in_cell_as_text=big_only) != role:
                continue
            if "<hp:secPr" in xml[ps:pe] or re.search(r"<hp:(header|footer|footNote)\b", xml[max(0, ps - 2000):ps]) and \
                    xml.rfind("<hp:subList", 0, ps) > xml.rfind("</hp:subList>", 0, ps) and not _in_table(xml, ps):
                continue                                      # 구역 첫 문단·머리말 안은 그대로
            p = xml[ps:pe]
            q = p
            seen += 1
            r_ = text_role(xml, ps, pe, in_cell_as_text=big_only) if keep_shape else ""
            if r_ == "heading" and not any("<hh:bold/>" in ws._char_body(doc.hdr, c_)
                                           for c_ in re.findall(r'<hp:run\b[^>]*\bcharPrIDRef="(\d+)"', xml[ps:pe])):
                r_ = "body"                                   # 굵지 않은 짧은 번호 줄(「1) …」 개조식)은 본문 — 굵게 쓴 제목 줄만 지킨다
            pt_, bold_, al_ = pt, bold, al
            if keep_shape and r_ not in ("body", "note", "box"):
                if pt is not None or bold is not None or (al and r_ in ("cell", "caption")):
                    kept += 1
                pt_, bold_ = None, None
                if r_ in ("cell", "caption"):
                    al_ = ""
            if face or pt_ or bold_ is not None:
                q = re.sub(r'(<hp:run\b[^>]*\bcharPrIDRef=")(\d+)(")',
                           lambda m: f"{m.group(1)}{doc.hdr.char_ex(m.group(2), pt=pt_, face=face, bold=bold_)}{m.group(3)}", q)
            if line or al_ or left is not None or indent is not None:
                q = re.sub(r'(<hp:p\b[^>]*\bparaPrIDRef=")(\d+)(")',
                           lambda m: f"{m.group(1)}{doc.hdr.para_ex(m.group(2), align=al_, line=line, left=left, indent=indent)}{m.group(3)}",
                           q, count=1)
            if q != p:
                out.append(xml[pos:ps])
                out.append(wf._LINESEG.sub("", q))
                pos = pe
                changed += 1
        out.append(xml[pos:])
        doc.secs[n] = "".join(out)
    if not changed:
        if seen:                                              # 같은 연산을 두 번 — 이미 그 모양이면 바꾸지 않고 그대로(멱등)
            return data, f"문단 {seen}개가 이미 그 모양이다(바꾼 것 없음)."
        raise EditError("범위 안에 바꿀 문단이 없다.")
    what = [x for x in (f"글꼴 {face}" if face else "", f"{pt:g}pt" if pt else "", "굵게" if bold else ("굵게 끔" if bold is False else ""),
                        f"줄 간격 {line}%" if line else "", f"정렬 {a.get('align')}" if al else "",
                        f"왼쪽 여백 {a.get('left_mm')}mm" if left is not None else "", f"첫 줄 {a.get('indent_mm')}mm" if indent is not None else "") if x]
    tip = ""
    if isinstance(a.get("scope"), dict) and a["scope"].get("text") and changed <= 2 and (indent is not None or line or left is not None):
        # 12-04 G 37차: 「문단은 들여쓰기 해서」 를 문단 글 범위로 하나씩 부르다 넷에서 멈추고 「나머지는 기안기에서 직접」 으로 넘겼다
        tip = " (본문 문단 모두에 입히려면 문단마다 부르지 않고 scope: \"all\" 한 번 — 표 칸 하나가 본문인 양식도 그 칸 문단까지 닿는다.)"
    if kept:
        tip += (f" 제목·표 칸·표 제목 문단 {kept}개는 크기·굵기·정렬을 두었다(본문 꼴로 누르지 않게) — 그것까지 바꾸려면 role(제목|표 칸|표 제목)로 따로 부른다."
                " 서식 밖 글자(파랑·기울임) 알림은 그 글을 같은 글로 다시 쓰면 본문 꼴이 된다.")
    return doc.pack(), f"문단 {changed}개에 {', '.join(what)} 을 입혔다." + tip


@_guarded
def footnote(data: bytes, a: dict) -> tuple[bytes, str]:
    doc = _Doc(data)
    text = str(a.get("text") or "").strip()
    if not text:
        raise EditError("text(각주 글)가 비었다.")
    pp, cp = doc.refs()
    if a.get("field"):
        n, pos = _find_field(doc, str(a["field"]))
        name = _resolve_field(doc, str(a["field"]))
        xml = doc.secs[n]
        fb = _FIELD.search(xml, pos)
        end = re.search(rf'<hp:ctrl><hp:fieldEnd\b[^>]*beginIDRef="{fb.group(1)}"[^>]*/></hp:ctrl>', xml[pos:])
        at = pos + end.end() if end else None
        label = name
    else:
        want = re.sub(r"\s+", " ", str(a.get("after_text") or "")).strip()
        n, s, e = _find_text(doc, want)
        xml = doc.secs[n]
        at = None
        for t in re.finditer(r"<hp:t>([^<]*)</hp:t>", xml[s:e]):     # 그 글이 끝나는 run 글 바로 뒤
            if want[-6:].strip() and want[-6:].strip() in _unq(t.group(1)):
                at = s + t.end()
        if at is None:
            close = xml.rfind("</hp:run>", s, e)
            at = close if close != -1 else None
        label = want[:30]
    if at is None:
        raise EditError("각주를 달 자리를 찾지 못했다.")
    num = len(re.findall(r"<hp:footNote\b", "".join(doc.secs.values()))) + 1
    body = (f'<hp:p id="{doc.ids.new()}" paraPrIDRef="{pp}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="{cp}">'
            f'<hp:ctrl><hp:autoNum num="{num}" numType="FOOTNOTE"><hp:autoNumFormat type="DIGIT" userChar="" prefixChar="" suffixChar=")" supscript="0"/>'
            f'</hp:autoNum></hp:ctrl><hp:t> {escape(text[:500])}</hp:t></hp:run></hp:p>')
    ctrl = (f'<hp:ctrl><hp:footNote number="{num}" suffixChar="41" instId="{doc.ids.new()}"><hp:subList id="" textDirection="HORIZONTAL" '
            f'lineWrap="BREAK" vertAlign="TOP" linkListIDRef="0" linkListNextIDRef="0" textWidth="0" textHeight="0" hasTextRef="0" '
            f'hasNumRef="0">{body}</hp:subList></hp:footNote></hp:ctrl>')
    xml = xml[:at] + ctrl + xml[at:]
    ps = [p for p in _paras(xml) if p[0] < at < p[1]]
    if ps:
        p = min(ps, key=lambda p: p[1] - p[0])
        xml = xml[:p[0]] + _strip_ls(xml[p[0]:p[1]]) + xml[p[1]:]
    doc.secs[n] = xml
    return doc.pack(), f"「{label}」 뒤에 각주 {num}) 을 달았다."


IMG_MAX_SIDE = 2000          # 넣는 그림의 긴 변 상한(px) — 인쇄 폭(약 17cm)에 300dpi 남짓
IMG_KEEP_BYTES = 600 * 1024  # 이보다 작으면 그대로
IMG_MAX_PIXELS = 40_000_000  # 이보다 큰 그림은 풀지 않고 그대로(보안: 압축 폭탄)


def _shrink_image(one: bytes) -> bytes:
    """넣을 그림이 크면 긴 변을 줄여 다시 압축한다 — 3MB 사진이 그대로 들어가 문서가 31MB 가 되고 여는 데 80초가 걸렸다(11-16 14차).
    투명이 있는 그림은 PNG 로, 아니면 JPEG(품질 88). 못 읽거나 줄여도 커지면 원래 그대로."""
    if not one or len(one) <= IMG_KEEP_BYTES:
        return one
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(one))
        w, h = im.size                                   # 머리 정보만 읽은 크기 — 풀기 전에 본다(압축 폭탄 그림으로 메모리를 다 쓰지 않게)
        if w * h > IMG_MAX_PIXELS:
            return one
        if im.format == "JPEG":
            im.draft("RGB", (IMG_MAX_SIDE, IMG_MAX_SIDE))  # JPEG 는 줄인 크기로 바로 풀기
        im.load()
        w, h = im.size
        k = min(1.0, IMG_MAX_SIDE / max(w, h))
        if k < 1.0:
            im = im.resize((max(1, int(w * k)), max(1, int(h * k))), Image.LANCZOS)
        out = io.BytesIO()
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            im.save(out, "PNG", optimize=True)
        else:
            im.convert("RGB").save(out, "JPEG", quality=88, optimize=True)
        b = out.getvalue()
        return b if len(b) < len(one) else one
    except Exception:
        return one


@_guarded
def picture(data: bytes, img, a: dict) -> tuple[bytes, str]:
    """그림 넣기 — img 는 그림 하나(bytes) 또는 여럿(list[bytes]: 같은 자리에 차례로, 「요약본 그림 두 장」)."""
    doc = _Doc(data)
    imgs = img if isinstance(img, list) else [img]
    if doc.hpf is None:
        raise EditError("매니페스트(content.hpf)가 없는 파일이라 그림을 넣을 수 없다.")
    at_ = a.get("at") if isinstance(a.get("at"), dict) else {}
    replaced = ""
    in_cell = None
    if at_.get("table") not in (None, "") and at_.get("cell"):
        # 표 칸 안에 — 원본의 「사진 | 설명」 행처럼 칸 하나에 그림을 넣는다(11-14, 4번 4-4). 칸 안 폭에 맞춘다
        cl = at_.get("cell")
        if not (isinstance(cl, (list, tuple)) and len(cl) == 2):
            raise EditError("at.cell 은 [행, 열](1부터)이다.")
        t_ = _pick_table(doc, at_["table"])
        tb_ = _Table(_table_xml(doc, t_))
        r_, c_ = _idx(cl[0], "행"), _idx(cl[1], "열")
        tb_._check_rc(r_, c_)
        cell_ = tb_.covering(r_, c_)
        mg = re.search(r'<hp:cellMargin\b[^>]*\bleft="(\d+)"[^>]*\bright="(\d+)"', cell_["xml"])
        width = sum(tb_.col_w[cell_["c"]:cell_["c"] + cell_["cs"]]) - ((int(mg.group(1)) + int(mg.group(2))) if mg else 1020) - 200
        n, pos = t_["sec"], 0
        in_cell = (t_, tb_, cell_)
    elif at_.get("table") not in (None, "") and str(at_.get("where") or "") == "replace":
        # 표 자리를 그림으로 — 그 표가 든 문단을 빼고 그 자리에 그림(서식 표를 우리 그림으로 대신, 4번 요약본처럼).
        # table 이 [4, 5] 처럼 여럿이면 한 번에 모두 빼고 첫 표 자리에 그림을 둔다 — 하나씩 바꾸면 뒤 표 번호가 밀려
        # 엉뚱한 표(다음 부분의 제목 상자)를 뺐다(11-14 11차 요약본: 제목 상자만 그림으로, 요약 표는 남고 「대학 주요 현황」 상자가 빠짐)
        tl = at_["table"] if isinstance(at_["table"], list) else [at_["table"]]
        spans = sorted({_table_para_span(doc, x) for x in tl}, key=lambda z: (z[0], z[1]))
        if len({z[0] for z in spans}) > 1:
            raise EditError("빼려는 표들이 서로 다른 구역에 있다 — 한 구역 표끼리만 함께 바꾼다.")
        for n, ps, pe in spans:
            rest = re.sub(r"<hp:tbl\b.*</hp:tbl>", "", doc.secs[n][ps:pe], flags=re.S)
            if _text(rest).strip():
                raise EditError("그 표가 든 문단에 다른 글이 있어 표만 바꿀 수 없다 — where: after 로 표 뒤에 넣고 표는 그대로 둔다.")
        n, ps, _pe = spans[0]
        width = _width_at(doc.secs[n], max(ps - 1, 0))
        for n_, ps_, pe_ in reversed(spans):
            doc.secs[n_] = doc.secs[n_][:ps_] + doc.secs[n_][pe_:]
        pos = ps
        replaced = f" 표 자리를 그림으로 바꿨다(표 {len(spans)}개를 뺐다)." if len(spans) > 1 else " 표 자리를 그림으로 바꿨다(표는 뺐다)."
    else:
        n, pos, width = _anchor(doc, a.get("at"))
    used = set(hf._MANIFEST_ID.findall(doc.hpf)) | {Path(x).stem for x in doc.zin.namelist() if x.startswith("BinData/")}
    pp, cp = doc.refs()
    al = ALIGNS.get(str(a.get("align") or "가운데"), "CENTER")
    parts, widths = [], []
    row = str(a.get("layout") or "").strip() in ("나란히", "row", "side", "side_by_side") and len(imgs) > 1
    grid = str(a.get("layout") or "").strip() in ("격자", "grid", "바둑판") and len(imgs) > 1 and not in_cell
    try:
        gcols = max(1, min(int(a.get("cols") or 2), 4))
    except (TypeError, ValueError):
        raise EditError("cols 는 1~4 숫자다.")
    caps = [str(x or "").strip() for x in a.get("captions")] if isinstance(a.get("captions"), list) else []
    if isinstance(a.get("captions"), str) and a["captions"].strip():
        caps = [a["captions"].strip()]
    if row and any(caps) and not in_cell and len(imgs) <= 4:
        # 설명을 단 나란히는 한 줄 격자(테두리 없는 표 한 행, 칸마다 그림 + 아래 설명) — 글자처럼 이은 그림 문단에는 설명 자리가 없어
        # 설명이 통째로 빠졌는데 답은 「설명을 달았다」 고 했다(12-06 시나리오 G 62차)
        row, grid, gcols = False, True, len(imgs)
    gap = hu(4)
    slot = int((width - gap * (len(imgs) - 1)) / len(imgs)) if row else width   # 나란히면 한 줄에 n장 — 장마다 쓸 폭
    if grid:                                                  # 격자 — 한 줄에 cols 장, 칸 안 여백을 뺀 폭
        slot = int(width / gcols) - 2 * hu(2) - hu(1)
    imgs = [_shrink_image(x) for x in imgs]
    for one in imgs:
        kind = hf.image_kind(one or b"")
        if not kind:
            raise EditError("그림 파일(png·jpg·gif·bmp)이 아니다.")
        ext, media = kind
        k = 1
        while f"image{k}" in used:
            k += 1
        bin_id = f"image{k}"
        used.add(bin_id)
        doc.added[f"BinData/{bin_id}.{ext}"] = one
        doc.hpf = doc.hpf.replace("</opf:manifest>", f'<opf:item id="{bin_id}" href="BinData/{bin_id}.{ext}" media-type="{media}" isEmbeded="1"/></opf:manifest>', 1)
        px = hf._image_px(one)
        org_w, org_h = (px[0] * 75, px[1] * 75) if px else (width, width // 2)
        try:
            w = hu(float(a["width_mm"])) if a.get("width_mm") not in (None, "") else min(org_w, width)
        except (TypeError, ValueError):
            raise EditError("width_mm 는 숫자다.")
        if w > width * 1.5 and width < hu(120) and not in_cell:
            # 짚은 자리가 좁은 표 칸 안이다 — 큰 그림을 칸 폭으로 줄여 넣으면 알아볼 수 없는 작은 그림이 된다(11-13 5차: 요약본 그림 두 장이 표지 「권역」 칸에)
            raise EditError(f"짚은 자리는 폭 {mm_of(width)}mm 표 칸 안이다 — 그림(요청 {mm_of(w)}mm)이 들어갈 자리가 아니다. "
                            "그림은 표 밖 본문 자리에 넣는다: at.table(표 앞·뒤·대신)·at.after_text·at.field(절 필드)로 짚는다.")
        w = max(min(w, slot), hu(10))
        h = int(w * org_h / org_w)
        cap = _picture_cap(doc, n)
        if cap and h > cap:
            # 쪽 본문 높이를 넘는 그림은 쪽 하나에 들어가게 줄인다 — 위에 제목 한 줄·상자가 함께 설 몫(15%)을 남긴다.
            # 본문 폭에 맞춘 세로 긴 그림이 남은 자리에 안 들어가 다음 쪽으로 밀리고, 제목만 든 빈 쪽이 생겼다(11-14 9차 요약본)
            w, h = max(int(w * cap / h), hu(10)), cap
        pxml = hf.picture_xml(bin_id, int(doc.ids.new()), w, h, org_w, org_h, doc.hdr.para(pp, al), cp)
        parts.append(pxml.replace('<hp:p id="0"', f'<hp:p id="{doc.ids.new()}"', 1))
        widths.append(mm_of(w))
    if grid:
        # 테두리 없는 표에 cols 장씩 — 칸마다 그림과 그 아래 설명 한 줄(captions). 행 사이에서 쪽이 나뉜다(활동 사진 2×2 같은 배치, 12-02)
        none_bf = doc.hdr.border("", "", "", "", "none")
        cpp = doc.hdr.para(pp, "CENTER")
        cw = int(width / gcols)
        trs = []
        nrow = (len(parts) + gcols - 1) // gcols
        for r in range(nrow):
            tcs = []
            for c in range(gcols):
                k = r * gcols + c
                body = parts[k] if k < len(parts) else hf.paragraph_xml("", cpp, cp)
                if k < len(parts) and k < len(caps) and caps[k]:
                    body += hf.paragraph_xml(caps[k], cpp, cp)
                body = re.sub(r'<hp:p id="0"', lambda _m: f'<hp:p id="{doc.ids.new()}"', body)
                tcs.append(f'<hp:tc name="" header="0" hasMargin="1" protect="0" editable="0" dirty="0" borderFillIDRef="{none_bf}">'
                           '<hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" vertAlign="TOP" linkListIDRef="0" linkListNextIDRef="0" '
                           f'textWidth="0" textHeight="0" hasTextRef="0" hasNumRef="0">{body}</hp:subList>'
                           f'<hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="1" rowSpan="1"/>'
                           f'<hp:cellSz width="{cw}" height="1000"/><hp:cellMargin left="{hu(2)}" right="{hu(2)}" top="{hu(1)}" bottom="{hu(2)}"/></hp:tc>')
            trs.append("<hp:tr>" + "".join(tcs) + "</hp:tr>")
        tbl = (f'<hp:tbl id="{doc.ids.new()}" zOrder="0" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" '
               f'pageBreak="CELL" repeatHeader="0" rowCnt="{nrow}" colCnt="{gcols}" cellSpacing="0" borderFillIDRef="{none_bf}" noAdjust="0">'
               f'<hp:sz width="{cw * gcols}" widthRelTo="ABSOLUTE" height="{1000 * nrow}" heightRelTo="ABSOLUTE" protect="0"/>'
               '<hp:pos treatAsChar="0" affectLSpacing="0" flowWithText="1" allowOverlap="0" holdAnchorAndSO="0" vertRelTo="PARA" horzRelTo="COLUMN" '
               'vertAlign="TOP" horzAlign="CENTER" vertOffset="0" horzOffset="0"/>'
               '<hp:outMargin left="0" right="0" top="283" bottom="283"/><hp:inMargin left="141" right="141" top="141" bottom="141"/>'
               + "".join(trs) + "</hp:tbl>")
        parts = [f'<hp:p id="{doc.ids.new()}" paraPrIDRef="{cpp}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
                 f'<hp:run charPrIDRef="{cp}">{tbl}</hp:run><hp:run charPrIDRef="{cp}"><hp:t/></hp:run></hp:p>']
    if row:
        # 한 문단에 그림을 이어 둔다(글자처럼 취급하는 그림이라 한 줄에 나란히 선다) — 원본의 사진 두 장 나란히(11-13 6차 4-4)
        pics = [re.search(r"<hp:pic\b.*?</hp:pic>", x, flags=re.S).group(0) for x in parts]
        head = re.match(r"<hp:p\b[^>]*><hp:run\b[^>]*>", parts[0]).group(0)
        parts = [head + f'<hp:t> </hp:t>'.join(pics).replace("<hp:t> </hp:t>", "</hp:run><hp:run charPrIDRef=\"" + cp + "\"><hp:t>  </hp:t></hp:run><hp:run charPrIDRef=\"" + cp + "\">")
                 + f'</hp:run><hp:run charPrIDRef="{cp}"><hp:t/></hp:run></hp:p>']
    if any(caps) and not grid:
        # 격자가 아닌 배치(한 장·세로로 쌓기·표 칸 안 나란히)도 설명을 버리지 않는다 — 그림 아래 가운데 한 줄
        cpp_ = doc.hdr.para(pp, "CENTER")
        cap_p = lambda t: re.sub(r'<hp:p id="0"', lambda _m: f'<hp:p id="{doc.ids.new()}"', hf.paragraph_xml(t, cpp_, cp))
        if row:
            parts = parts + [cap_p("　　".join(c for c in caps if c))]
        else:
            parts = [x + (cap_p(caps[k]) if k < len(caps) and caps[k] else "") for k, x in enumerate(parts)]
    if in_cell:
        t_, tb_, cell_ = in_cell
        x = cell_["xml"]
        sub = re.search(r"(<hp:subList\b[^>]*>)(.*)(</hp:subList>)", x, re.S)
        if not sub:
            raise EditError("그 칸에 문단 자리가 없다.")
        body = sub.group(2)
        empty = not _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", body, flags=re.S)).strip() and "<hp:pic" not in body and "fieldBegin" not in body
        cell_["xml"] = x[:sub.start(2)] + ("" if empty else body) + "".join(parts) + x[sub.end(2):]
        _replace_table(doc, t_, _unmask(t_, tb_.to_xml()))
        replaced = f" 표{t_['no']} {cell_['r'] + 1}행 {cell_['c'] + 1}열 칸 안에 넣었다."
    else:
        xml = doc.secs[n]
        doc.secs[n] = xml[:pos] + "".join(parts) + xml[pos:]
        if replaced:
            replaced += _next_table_note(doc, n, pos + len("".join(parts)))
    what = (f"그림 {len(widths)}장을 {'한 줄에 나란히 ' if row else f'{gcols}열 격자로 ' if grid else ''}넣었다(폭 {', '.join(str(x) for x in widths)}mm)" if len(widths) > 1
            else f"그림을 넣었다(폭 {widths[0]}mm)")
    if any(caps):
        what += f" — 그림 아래 설명 {sum(1 for c in caps[:len(widths)] if c)}개를 달았다"
    return doc.pack(), f"{what}.{replaced}"


def _pic_where(data: bytes, p_) -> str:
    """설명 글이 없는 그림의 자리 — 든 절 이름(「(설명 없음)」 일곱 줄로는 어느 그림인지 고를 수 없었다)."""
    try:
        from zzaimy.app import webhwp_write as _ww_w
        s_ = _ww_w.section_before(data, p_[0], p_[1]) or ""
        return f"「{s_[2:] if s_.startswith('절:') else s_}」 절" if s_ else "(장 밖)"
    except Exception:
        return "(설명 없음)"


def _pic_para(x: str, a0: int, a1: int):
    """표 밖 그림이 든 문단 — (문단 시작, 끝, 바로 뒤 설명 문단의 끝, 설명 글). 그 문단에 그림 말고 글이 있으면 None.
    설명 문단 = 바로 이어지는 같은 문단 모양의 짧은 글 한 줄(그림 넣기가 captions 로 단 것)."""
    ps = x.rfind("<hp:p ", 0, a0)
    pe = x.find("</hp:p>", a1)
    if ps < 0 or pe < 0:
        return None
    pe += len("</hp:p>")
    if "<hp:tbl" in x[ps:a0] or _text(x[ps:a0] + x[a1:pe]).strip():
        return None
    cap_end, cap = pe, ""
    m = re.match(r"\s*(<hp:p\b[^>]*>.*?</hp:p>)", x[pe:], re.S)
    if m:
        nxt = m.group(1)
        pp0 = re.search(r'paraPrIDRef="(\d+)"', x[ps:a0])
        pp1 = re.search(r'paraPrIDRef="(\d+)"', nxt)
        t_ = _text(nxt).strip()
        if (pp0 and pp1 and pp0.group(1) == pp1.group(1) and t_ and len(t_) <= 60
                and not re.search(r"<hp:(?:tbl|pic|fieldBegin)\b", nxt)):
            cap_end, cap = pe + m.end(), t_
    return ps, pe, cap_end, cap


def picture_remove(data: bytes, a: dict) -> tuple[bytes, str]:
    """그림 빼기 — which: 문서 안 그림 차례(1부터) 또는 그림 설명·바로 옆 글. 격자 표 칸의 그림이면 그 칸의 설명 문단도 함께 비우고,
    격자 표에 그림이 하나도 안 남으면 표째 뺀다. 「두 번째 사진은 빼 줘」 에 그림 도구가 없어 설명 글만 지우고 「사진을 뺐다」 고 답했다(12-03 시나리오 B)."""
    doc = _Doc(data)
    which = a.get("which") if a.get("which") is not None else a.get("picture")
    pics = []                                                # (구역, 시작, 끝, 둘레 글)
    for n in doc.sec_names:
        x = doc.secs[n]
        for m in re.finditer(r"<hp:pic\b.*?</hp:pic>", x, re.S):
            tc0 = x.rfind("<hp:tc ", 0, m.start())
            tc1 = x.find("</hp:tc>", m.end())
            near = _text(x[tc0:tc1]) if tc0 >= 0 and tc1 > 0 and x.rfind("</hp:tc>", 0, m.start()) < tc0 else ""
            if not near:
                pp_ = _pic_para(x, m.start(), m.end())
                near = pp_[3] if pp_ else ""                 # 표 밖 그림은 바로 아래 설명 줄로 알아본다
            pics.append((n, m.start(), m.end(), near))
    if not pics:
        raise EditError("문서에 그림이 없다.")
    pick = None
    # 「그림 7」「7번째」 도 차례로 — 그림 넣기 알림이 「그림 7(「3. …」)」 로 짚는데 숫자만 받아 세 번 못 찾고 멈췄다(12-26 v4 1226 요청 2)
    km = re.fullmatch(r"\s*(?:그림|사진|image)?\s*(\d{1,3})\s*(?:번째|번|째)?\s*(?:그림|사진)?\s*", str(which if which is not None else ""))
    if km:
        k = int(km.group(1))
        if 1 <= k <= len(pics):
            pick = pics[k - 1]
    else:
        w = re.sub(r"\s+", "", str(which or ""))
        hits = [p_ for p_ in pics if w and w in re.sub(r"\s+", "", p_[3])]
        if len(hits) == 1:
            pick = hits[0]
        elif len(hits) > 1:
            raise EditError(f"「{which}」 가 든 그림이 {len(hits)}장이다 — which 에 그림 차례(1~{len(pics)})를 준다.")
    if pick is None:
        raise EditError(f"빼려는 그림을 못 찾았다 — which 에 그림 차례(1~{len(pics)}) 또는 그림 설명 글. 그림 둘레 글: "
                        + "; ".join(f"{i}) {p_[3][:20] or _pic_where(data, p_)}" for i, p_ in enumerate(pics, 1)))
    n, a0, a1, near = pick
    keep_ = set(a.get("_keep_pics") or [])
    if km and keep_:
        import hashlib
        ref_ = re.search(r'binaryItemIDRef="([^"]+)"', doc.secs[n][a0:a1])
        z_ = zipfile.ZipFile(io.BytesIO(data))
        bin_ = next((nm for nm in z_.namelist() if ref_ and nm.startswith("BinData/") and Path(nm).stem == ref_.group(1)), None)
        if bin_ and hashlib.sha1(z_.read(bin_)).hexdigest() in keep_:
            # 작업본을 만들 때부터 있던 그림(서식·원본이 둔 표지 그림 같은) — 차례만으로는 빼지 않는다.
            # 12-27 v4 1227 요청 7: 겹친 사진을 빼다 「그림 1」 로 표지 그림을 뺐다
            raise EditError(f"그림 {km.group(1)} 은 작업본을 만들 때부터 있던 그림(서식·원본의 그림)이다 — 차례만으로는 빼지 않았다. "
                            "정말 빼야 하면 which 에 그 그림의 설명·둘레 글을 준다. 겹친 그림을 빼는 중이면 그림 차례를 다시 확인한다: "
                            + "; ".join(f"{i}) {p_[3][:20] or _pic_where(data, p_)}" for i, p_ in enumerate(pics, 1)))
    x = doc.secs[n]
    tc0 = x.rfind("<hp:tc ", 0, a0)
    in_grid = tc0 >= 0 and x.rfind("</hp:tc>", 0, a0) < tc0
    if in_grid:
        # 격자 칸 — 칸 안 문단을 빈 문단 하나로
        s0 = x.find(">", x.find("<hp:subList", tc0)) + 1
        s1 = x.find("</hp:subList>", s0)
        pp = (re.search(r'paraPrIDRef="(\d+)"', x[s0:s1]) or [0, "0"])[1]
        cp = (re.search(r'charPrIDRef="(\d+)"', x[s0:s1]) or [0, "0"])[1]
        x = x[:s0] + f'<hp:p id="{doc.ids.new()}" paraPrIDRef="{pp}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="{cp}"><hp:t/></hp:run></hp:p>' + x[s1:]
        # 표에 그림이 안 남았으면 표가 든 문단째 뺀다
        t0 = x.rfind("<hp:tbl", 0, tc0)
        t1 = x.find("</hp:tbl>", tc0) + len("</hp:tbl>")
        if "<hp:pic" not in x[t0:t1]:
            ps = x.rfind("<hp:p ", 0, t0)
            pe = x.find("</hp:p>", t1) + len("</hp:p>")
            if not _text(re.sub(r"<hp:tbl\b.*?</hp:tbl>", "", x[ps:pe], flags=re.S)).strip():
                x = x[:ps] + x[pe:]
        elif x[t0:t1].count("<hp:tbl") == 1:
            # 그림이 남은 격자 — 통째로 빈 열·행은 걷는다. 12-05 52차 B: 두 장 격자에서 한 장을 빼자 사진 한 장 옆에 빈 칸이 남았다
            try:
                tb = _Table(x[t0:t1])
                empty = lambda cv: cv is None or ("<hp:pic" not in cv["xml"] and not _text(cv["xml"]).strip())
                cols = [c for c in range(tb.nc) if all(empty(tb.covering(r, c)) and (tb.covering(r, c) or {}).get("cs", 1) == 1
                                                       for r in range(tb.nr))]
                for c in reversed(cols[: tb.nc - 1]):
                    tb.delete_cols(c, 1)
                rows = [r for r in range(tb.nr) if all(empty(tb.covering(r, c)) and (tb.covering(r, c) or {}).get("rs", 1) == 1
                                                       for c in range(tb.nc))]
                for r in reversed(rows[: tb.nr - 1]):
                    tb.delete_rows(r, 1)
                if cols or rows:
                    x = x[:t0] + tb.to_xml() + x[t1:]
            except EditError:
                pass
        what = "격자 칸의 그림과 설명을 뺐다"
    else:
        pp_ = _pic_para(x, a0, a1)
        if pp_:
            # 그림만 든 문단은 문단째, 바로 아래 설명 줄도 함께 뺀다 — 그림만 빼면 설명이 홀로 남아 같은 설명이 세 번 보였다(12-27 v4 1227 요청 7)
            x = x[:pp_[0]] + x[pp_[2]:]
            what = "그림" + ("과 그 설명 줄을" if pp_[3] else "을") + " 뺐다"
        else:
            x = x[:a0] + x[a1:]
            what = "그림을 뺐다"
    doc.secs[n] = x
    left = sum(len(re.findall(r"<hp:pic\b", doc.secs[k])) for k in doc.sec_names)
    return doc.pack(), f"{what}({near[:20] or '설명 없음'}) — 남은 그림 {left}장."


_TOTAL_ROW = re.compile(r"^\s*(?:합\s*계|총\s*계|소\s*계|계|합\s*산|누\s*계|total)\s*$", re.I)


def _num(v: str) -> float | None:
    m = re.fullmatch(r"\s*([\d,]+(?:\.\d+)?)\s*[가-힣%]{0,3}\s*", str(v or ""))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


_TOTAL_LABEL = re.compile(r"(?:^|\s)(?:합\s*계|총\s*계|소\s*계|누\s*계)\s*$|^\s*(?:계|합\s*산|total)\s*$", re.I)


def _is_total_row(cells) -> bool:
    """합계·소계 행 — 앞 세 칸 가운데 하나가 「합계」「소계」 이거나 「② 영역 소계」 처럼 그 낱말로 끝난다.
    영역 열이 앞에 있는 산출내역 표는 「소계」 가 둘째 칸에 있어 합계 행으로 보지 못했다(12-26 v4 1225 요청 41)."""
    return any(_TOTAL_LABEL.search(str(c or "")) for c in list(cells)[:3])


def _verified_totals(grid: dict, a: dict, r0: int, c0: int, vals) -> set:
    """set_cells·rebuild 를 넣은 뒤의 표에서 합계·소계 행 칸 가운데 셈이 맞는 값(글 그대로) — 셈을 코드가 확인한 값.
    맞는 셈: 바로 앞 합계 행 다음부터의 본문 행 합(소계), 위 본문 행 전체 합, 위 소계 행들의 합(총계).
    「② 영역 소계 410」 을 본문 열 전체 합(2,348)으로만 대 보아 맞는 소계를 「근거에 없는 수치」 로 막았다(12-26 v4 1225 요청 41)."""
    if not grid and str((a or {}).get("op") or "") != "rebuild":
        return set()
    full = dict(grid)
    if str((a or {}).get("op") or "").strip() == "rebuild":
        full = {k: v for k, v in full.items() if k[0] < r0 - 1}      # 다시 짜면 옛 본문 행은 없어진다
    for i, r in enumerate(vals if isinstance(vals, list) else []):
        for j, v in enumerate(r if isinstance(r, list) else [r]):
            if v is not None and str(v) != "":
                full[(r0 - 1 + i, c0 - 1 + j)] = str(v)
    if not full:
        return set()
    nr = max(r for r, _ in full) + 1
    nc = max(c for _, c in full) + 1
    total_rows = [r for r in range(nr) if _is_total_row(full.get((r, c), "") for c in range(min(3, nc)))]
    out = set()
    for k, tr in enumerate(total_rows):
        prev = total_rows[k - 1] if k else 0
        for c in range(1, nc):
            want = _num(full.get((tr, c), ""))
            if want is None:
                continue
            col = lambda rs: [x for x in (_num(full.get((r, c), "")) for r in rs) if x is not None]
            sets_ = [col(r for r in range(prev + 1, tr) if r not in total_rows),       # 소계
                     col(r for r in range(1, tr) if r not in total_rows),              # 위 본문 전체
                     col(total_rows[:k])]                                              # 위 소계들의 합
            if any(len(x) >= 2 and abs(sum(x) - want) < 1e-6 for x in sets_):
                out.add(full[(tr, c)].strip())
    return out


def _sum_in_wrong_row(grid: dict, r0: int, c0: int, vals, bad: list, table: str) -> str:
    """걸린 값이 합계 행이 아닌 행에 들어가는데 그 값이 같은 열의 합(그 칸은 지금 값대로)과 꼭 맞으면 합계 행에 따로 넣는 인자를 알려 준다.
    12-06 65차 F: 6월 45 와 합계 180 을 values [[45],[180]] 한 번에 넣어 180 이 바로 아래 7월 행에 들어가 막혔고, 같은 쓰기를 되풀이하다
    「시스템이 막아 직접 고쳐 달라」 고 넘겼다 — values 의 줄은 start 행부터 아래로 이어진 행이다."""
    full = dict(grid)
    cells = []
    for i, r in enumerate(vals if isinstance(vals, list) else []):
        for j, v in enumerate(r if isinstance(r, list) else [r]):
            if v is not None and str(v) != "":
                full[(r0 - 1 + i, c0 - 1 + j)] = str(v)
                cells.append((r0 - 1 + i, c0 - 1 + j, str(v)))
    if not full:
        return ""
    nr = max(r for r, _ in full) + 1
    totals = [r for r in range(nr) if _TOTAL_ROW.match(full.get((r, 0), "") or "")]
    if not totals:
        return ""
    out = []
    for rr, cc, v in cells:
        if rr in totals or not any(re.search(rf"(?<![\d.,]){re.escape(b)}(?![\d])", v) for b in bad):
            continue
        want = _num(v)
        if want is None:
            continue
        col = dict(full)
        col[(rr, cc)] = grid.get((rr, cc), "")
        parts = [_num(col.get((r, cc), "")) for r in range(1, nr) if r not in totals]
        parts = [x for x in parts if x is not None]
        if len(parts) >= 2 and abs(sum(parts) - want) < 1e-6:
            tr = totals[-1]
            out.append(f"「{v}」 은 이 열을 더한 합계인데 「{(full.get((rr, 0)) or str(rr + 1) + '행')[:12]}」 행({rr + 1}행)에 들어간다 — values 의 줄은 "
                       f"start 행부터 아래로 이어진 행이다. 합계는 합계 행에 따로 넣는다: hwp_table_edit {{table: {table.lstrip('표') or '?'}, op: set_cells, "
                       f"start: [{tr + 1}, {cc + 1}], values: [[\"{v}\"]]}}")
    return (" " + " ".join(dict.fromkeys(out[:2]))) if out else ""


def _column_sums(grid: dict, r0: int, c0: int, vals) -> dict:
    """set_cells 를 넣은 뒤 표에서 합계 행이 아닌 행들의 열마다 합(수 칸이 둘 이상인 열만) — {열 번호: 글로 쓴 합}."""
    full = dict(grid)
    for i, r in enumerate(vals if isinstance(vals, list) else []):
        for j, v in enumerate(r if isinstance(r, list) else [r]):
            if v is not None and str(v) != "":
                full[(r0 - 1 + i, c0 - 1 + j)] = str(v)
    if not full:
        return {}
    nr = max(r for r, _ in full) + 1
    nc = max(c for _, c in full) + 1
    totals = {r for r in range(nr) if _TOTAL_ROW.match(full.get((r, 0), "") or "")}
    out = {}
    for c in range(1, nc):
        if not any(_num(full.get((t, c), "")) is not None or (full.get((t, c), "") or "").strip() for t in totals):
            continue
        parts = [_num(full.get((r, c), "")) for r in range(1, nr) if r not in totals]
        parts = [x for x in parts if x is not None]
        if len(parts) >= 2:
            v = sum(parts)
            out[c] = f"{int(v):,}" if v == int(v) else f"{v:,.2f}"
    return out


def _group_sums(rows: list, others: list) -> set:
    """쓰는 행(첫 칸 = 이름)의 수 칸 가운데, 다른 표에서 그 이름이 든 행들의 같은 뜻 열(수 열 어느 것이든) 합과 꼭 맞는 (이름, 값).
    합계 행은 이 표 안의 합으로 본다(_verified_totals) — 여기서는 이름 있는 행만."""
    out = set()
    for r in rows:
        if not r or not str(r[0]).strip() or _TOTAL_ROW.match(r[0] or ""):
            continue
        name = re.sub(r"\s+", "", str(r[0]))
        for v in r[1:]:
            want = _num(v)
            if want is None or want == 0:
                continue
            for g in others:
                if not g:
                    continue
                nr = max(rr for rr, _ in g) + 1
                nc = max(cc for _, cc in g) + 1
                hit_rows = [rr for rr in range(1, nr) if any(re.sub(r"\s+", "", g.get((rr, cc), "")) == name for cc in range(nc))]
                if len(hit_rows) < 2:
                    continue
                for cc in range(nc):
                    vals_ = [_num(g.get((rr, cc), "")) for rr in hit_rows]
                    if all(x is not None for x in vals_) and abs(sum(vals_) - want) < 1e-6:
                        out.add((str(r[0]).strip(), str(v).strip()))
                        break
    return out


def request_row_misses(data: bytes, q: str) -> list:
    """「6월 진로 멘토링 참여 인원을 45명으로 고쳐」 꼴 요청 — 요청의 이름 낱말이 둘 이상 함께 든 표 행이 있는데 그 행에 요청 수가 없으면
    [(표 번호, 행 글)]. 다른 표(프로그램별 합계)를 고치고 「고쳤다」 고 답했다(12-03 31차 F). 맞는 행이 하나라도 그 수를 가지면 빈 목록."""
    nums = re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*(?:명|원|회|건|개|%|점|시간)?\s*(?:으로|로)\s*(?:고쳐|고치|바꿔|바꾸|수정|맞춰|변경)", q or "")
    if not nums:
        return []
    words = [w for w in re.findall(r"\d{1,2}월|[가-힣A-Za-z]{2,}", q) if not re.search(
        r"(?:으로|에서|하고|해\s*줘|고쳐|바꿔|수정|맞춰|변경|합계|인원|금액|참여|줘|주세요|^그리고|^다시)$", w)]
    words = list(dict.fromkeys(words))
    if len(words) < 2:
        return []
    try:
        doc = _Doc(data)
        tabs = list_tables(doc)[:40]
    except Exception:
        return []
    scored = []
    for t in tabs:
        tb = _Table(_table_xml(doc, t))
        for r in range(1, tb.nr):
            row = " ".join(_cell_text(tb, r, c) for c in range(tb.nc))
            flat = re.sub(r"\s+", "", row)
            k = sum(1 for w in words if re.sub(r"\s+", "", w) in flat)
            if k >= 2:
                scored.append((k, t["no"], row))
    if not scored:
        return []
    top = max(k for k, _, _ in scored)
    best = [(n, row) for k, n, row in scored if k == top]           # 요청 낱말이 가장 많이 든 행(6월·진로·멘토링)만 본다
    if any(any(re.search(rf"(?<![\d,.]){re.escape(x)}(?![\d])", row) for x in nums) for _, row in best):
        return []
    return [(n, row.strip()[:80]) for n, row in best[:4]]


def drop_blank_rows(data: bytes, max_tables: int = 12, keep_texts: set | None = None) -> tuple[bytes, int]:
    """다 빈 행 정리 — 값이 든 행이 있는 표에서 머리줄을 빼고 칸이 모두 빈 행(글·그림 없음)을 지운다. 작은 문서(표 max_tables 개 이하)만 —
    큰 양식은 아직 안 쓴 절의 견본 표가 많아 건드리지 않는다. 공통 양식 표의 예비 행이 채우고 남아 「다 빈 행」 으로 끝났다(12-03 22차 D, 표 8개). (새 바이트, 지운 행 수)."""
    doc = _Doc(data)
    tabs = list_tables(doc)
    # keep_texts(요청 시작 때 표 글들)를 주면 그때와 글이 같은 표(이번에 손대지 않은 견본 표)는 문서 크기와 상관없이 건드리지 않는다 —
    # 큰 양식(표 16개)이라 건너뛰어 이번에 채운 표의 예비 행 9개가 남았다(12-03 25차 E)
    if not tabs or (keep_texts is None and len(tabs) > max_tables):
        return data, 0
    gone = 0
    for t in reversed(tabs):                                 # 뒤 표부터 — 앞 표 자리가 밀리지 않게
        xml = _table_xml(doc, t)
        if "<hp:pic" in xml or "【작성방법】" in _text(xml):
            continue
        if keep_texts is not None and _text(xml) in keep_texts:
            continue                                         # 요청 시작 때와 같은 표 — 이번에 손대지 않았다
        try:
            tb = _Table(xml)
        except EditError:
            continue                                         # 칸을 못 읽는 표(안쪽 표를 가린 겉 표 등) 하나 때문에 정리 전체가 멈췄다(12-05 51차 E: 예비 행 6개 남음)
        if tb.nr < 3:
            continue
        def blank(r: int) -> bool:
            for c in range(tb.nc):
                cv = tb.covering(r, c)
                if cv is None:
                    continue
                if cv["rs"] > 1 or "<hp:pic" in cv["xml"] or 'name="절:' in cv["xml"]:
                    return False                             # 행 합침에 걸린 행·절 쓸 자리(제목 칸 아래 빈 행)는 건드리지 않는다
                if _cell_text(tb, cv["r"], cv["c"]) and cv["r"] == r:
                    return False
            return True
        rows = [r for r in range(1, tb.nr) if blank(r)]
        if not rows or len(rows) >= tb.nr - 1:
            continue                                         # 값이 든 행이 없는 표는 그대로(지울지 채울지는 에이전트가)
        try:
            for r in reversed(rows):
                tb.delete_rows(r, 1)
            new_xml = tb.to_xml()
        except EditError:
            continue                                         # 이 표는 행을 지우면 격자가 어긋난다 — 그대로 두고 다른 표는 계속
        gone += len(rows)
        _replace_table(doc, t, _unmask(t, new_xml))
    return (doc.pack(), gone) if gone else (data, 0)


def _next_table_note(doc: "_Doc", n: str, at: int) -> str:
    """표를 그림으로 바꾼 자리 바로 뒤(사이에 글 없이)에 표가 이어 있으면 알린다 — 같은 부분의 서식 표인지는 에이전트가 판단한다.
    요약본 제목 상자만 그림으로 바꾸고 바로 뒤 요약 표(21×19)를 「다음 부분 제목 상자」로 여겨 남긴 것(11-14 13차 3단계)."""
    xml = doc.secs[n]
    m = re.search(r"<hp:tbl\b", xml[at:])
    if not m:
        return ""
    between = re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", xml[at:at + m.start()], flags=re.S)
    if _text(between).strip():
        return ""
    s0 = at + m.start()
    for t in list_tables(doc):
        if t["sec"] == n and t["s"] == s0:
            return (f" 바로 뒤에 표{t['no']}({t['rows']}행×{t['cols']}열 「{t['head'][:30]}」)가 사이 글 없이 이어 있다 — "
                    "이 부분의 서식 표면 그 표도 빼야 한다 — hwp_undo 로 되돌린 뒤 hwp_picture at.table 에 두 표 번호를 함께([앞 표, 뒤 표]) 주어 한 번에 바꾼다.")
    return ""


def _picture_cap(doc: "_Doc", n: str) -> int:
    """그 구역 쪽의 본문 높이(HWPUNIT)의 85% — 그림이 쪽 하나에 제목과 함께 들어갈 높이. 쪽 설정을 못 읽으면 0(제한 없음)."""
    xml = doc.secs.get(n) or next(iter(doc.secs.values()), "")
    m = re.search(r'<hp:pagePr\b[^>]*?\bwidth="(\d+)"[^>]*?\bheight="(\d+)"[^>]*>(.*?)</hp:pagePr>', xml, flags=re.S)
    if not m:
        return 0
    pw, ph = int(m.group(1)), int(m.group(2))
    if 'landscape="NARROWLY"' in m.group(0):
        pw, ph = ph, pw
    mg = {k: int(v) for k, v in re.findall(r'\b(top|bottom|header|footer)="(\d+)"', m.group(3))}
    body = ph - sum(mg.get(k, 0) for k in ("top", "bottom", "header", "footer"))
    return int(body * 0.85) if body > hu(50) else 0


def _value_labels(values) -> set[str]:
    """값 줄에서 라벨로 보이는 글(숫자·기호 위주가 아닌 2~12자 짧은 글) — 띄어쓰기·가운뎃점 뗀 꼴."""
    out = set()
    for row in values if isinstance(values, list) else []:
        for v in row if isinstance(row, list) else [row]:
            t = _lab(str(v or ""))
            if 2 <= len(t) <= 12 and not re.search(r"\d{2,}|[@/.:]", t) and re.search(r"[가-힣]", t):
                out.add(t)
    return out


def _check_table_choice(doc: "_Doc", t: dict, values) -> None:
    """set_cells 를 받은 표가 맞는 표인가 — 값의 라벨(대학명·주소·성명·URL …)이 다른 서식 표와 훨씬 많이 겹치면 넣지 않고 그 표를 알린다.
    표지의 「권역 | 특성화분야」 한 줄 표에 행을 늘려 신청서를 통째로 넣던 것(11-13 5차 2단계) — 두 표 모두 「권역」 이 있어 헷갈렸다."""
    labels = _value_labels(values)
    if len(labels) < 4:
        return
    def _raw(x: dict) -> list[str]:
        try:
            xml = _table_xml(doc, x)
        except Exception:
            return []
        return [_text(c) for c in re.findall(r"<hp:tc\b.*?</hp:tc>", re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", xml, flags=re.S), flags=re.S)]

    def _cells(x: dict) -> set[str]:
        return {_lab(c) for c in _raw(x)}
    mine = len(labels & _cells(t))
    best, bno, bhead = mine, None, ""
    for x in list_tables(doc):
        if x["no"] == t["no"]:
            continue
        raw_ = _raw(x)
        if sum(1 for c in raw_ if c.strip() and not _hint_cell(c)) >= 0.6 * max(len(raw_), 1):
            # 이미 거의 찬 표는 넣을 자리가 아니다 — 같은 학과 이름이 든 3-1 표 때문에 빈 3-3 표에 넣지 못하던 것(11-13 8차)
            continue
        c = {_lab(v) for v in raw_}
        k = len(labels & c)
        if k > best:
            best, bno, bhead = k, x["no"], next((h for h in c if h), "")
    if bno is not None and best >= mine + 3 and best >= 2 * max(mine, 1):
        raise EditError(f"넣으려는 값의 라벨이 표{bno}(「{bhead[:16]}」…)과 더 맞다(겹치는 라벨 {best}개, 이 표 {mine}개) — 그 표에 넣는다. "
                        "이 표에 늘려 둔 빈 행이 있으면 delete_rows 로 지운다.")


_PART_NO = re.compile(r"^\s*(?:#+\s*)?(\d+(?:\.\d+)+)\.?\s")


def table_parts(blocks) -> list[str]:
    """글 덩이(parse_body 결과)의 표마다 그 표 위 가장 가까운 소제목 번호(「1.2. 대학의…」「### 1.2 대내 여건」 → 「1.2」), 없으면 빈 글.
    소제목 하나를 맡겨 이은 글은 앞 소제목 글·표를 그대로 싣는다 — 글 첫 줄 번호로 보면 제 자리 표를 되풀이로 빼
    2.1 목표 표가 사라졌다(12-25 v4 1224b 요청 13)."""
    out, cur = [], ""
    for kind, val in blocks:
        if isinstance(val, str):
            for ln in val.splitlines():
                m = _PART_NO.match(ln)
                if m:
                    cur = m.group(1)
        if kind == "table":
            out.append(cur)
    return out


def _part_before(sec_xml: str, pos: int) -> str:
    """표 자리 앞의 가장 가까운 소제목 번호(「1.2.」 로 시작하는 문단)."""
    for m in reversed(list(re.finditer(r"<hp:p\b.*?</hp:p>", sec_xml[max(0, pos - 60000):pos], re.S))):
        t = _text(m.group(0)).strip()
        mm = _PART_NO.match(t)
        if mm:
            return mm.group(1)
    return ""


def form_table_for(data: bytes, section: str, rows: list[list[str]], part: str | None = None) -> dict | None:
    """이 절 아래에 머리(라벨)가 새 표와 많이 겹치고 아직 거의 빈 서식 표가 있으면 그 표 — {no, head, fill}. 없으면 None.
    본문 쓰기(hwp_write)가 표를 새로 붙여 서식 표가 빈 채 남던 것(11-13 6차 3-1·3-3)을 막는 데 쓴다."""
    from zzaimy.app import webhwp_write as ww
    labels = _value_labels(rows[:2] + [[r[0]] for r in rows if r]) if rows else set()
    if len(labels) < 2:
        return None
    need = 3 if len(labels) >= 3 else 2                      # 두 칸짜리 개요 표(「사업명 | 사업 기간」)도 — 11-23 14차: 새 표가 서식 표 앞에 붙어 번호가 밀렸다
    doc = _Doc(data)
    best = None
    for x in list_tables(doc):
        if ww.section_before(data, x["sec"], x["s"]) != section:
            continue
        try:
            xml = _table_xml(doc, x)
        except Exception:
            continue
        cells = [_text(c) for c in re.findall(r"<hp:tc\b.*?</hp:tc>", re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", xml, flags=re.S), flags=re.S)]
        have = {_lab(c) for c in cells}
        k = len(labels & have)
        # 채움은 값 칸으로만 — 새 표와 같은 머리·행 이름(「2025」 처럼 서식에 미리 적힌 기준년도)은 뺀다. 4칸 머리 + 「2025」 + 빈 값 3칸
        # 서식 표가 62% 로 「채운 표」 가 되어 새 표가 붙고 빈 겹친 표가 남았다(12-23 v4 재회차 요청 6)
        vals_ = [c for c in cells if _lab(c) not in labels]
        filled = sum(1 for c in vals_ if c.strip() and not _hint_cell(c)) / max(len(vals_), 1)
        # 새 표의 값 칸이 이미 이 표에 그대로 다 들어 있으면 빈 서식 표가 아니라 같은 표를 되풀이한 것 — 12-24 v4 회차 요청 9·11: 1.2 에서
        # 채운 재정지원사업 표를 서브가 1.3 에 다시 적자, 값이 「머리·첫 행」 낱말로 빠져 「빈 서식 표」 로 보이고 맡긴 글 전체가 두 번 막혔다
        new_vals = {_lab(c) for r in rows[1:] for c in r if str(c).strip()}
        if k >= need and new_vals and len(new_vals) >= 3 and new_vals <= have:
            # 다시 쓰는 글이 그 표가 든 소제목(또는 절 전체)이면 되풀이가 아니라 그 표를 고쳐 쓰는 것 — 12-25 v4 1224b 요청 10: 1.2 를
            # 보완하자 1.2 안의 표22 와 「같은 표」 라며 두 번 막혀(8분) hwp_write 로 다시 쓰다 1.2 도식을 잃었다
            if part is not None and (not part or _part_before(doc.secs[x["sec"]], x["s"]) == part):
                continue
            if best is None or not best.get("same"):
                best = {"no": x["no"], "k": k, "fill": 1.0, "head": " | ".join(c[:8] for c in cells[:4] if c.strip()), "same": True}
            continue
        if k >= need and filled < 0.6 and (best is None or (not best.get("same") and k > best["k"])):
            best = {"no": x["no"], "k": k, "fill": round(filled, 2), "head": " | ".join(c[:8] for c in cells[:4] if c.strip())}
    return best


def same_table_elsewhere(data: bytes, section: str, rows: list[list[str]]) -> dict | None:
    """다른 절에 머리·행 이름이 새 표와 거의 같고 이미 채운 표가 있으면 그 표 — {no, section}. 없으면 None.
    11-23 재녹화 09: 「5. 성과 및 개선 사항」 에 「3. 성과지표 달성 실적」 과 같은 성과지표 표를 다시 붙였다."""
    from zzaimy.app import webhwp_write as ww
    labels = _value_labels(rows[:2] + [[r[0]] for r in rows if r]) if rows else set()
    if len(labels) < 4:
        return None
    doc = _Doc(data)
    for x in list_tables(doc):
        sec = ww.section_before(data, x["sec"], x["s"])
        if sec == section:
            continue
        try:
            xml = _table_xml(doc, x)
        except Exception:
            continue
        cells = [_text(c) for c in re.findall(r"<hp:tc\b.*?</hp:tc>", re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", xml, flags=re.S), flags=re.S)]
        have = {_lab(c) for c in cells}
        filled = sum(1 for c in cells if c.strip() and not _hint_cell(c)) / max(len(cells), 1)
        if len(labels & have) >= max(4, int(len(labels) * 0.8)) and filled >= 0.6:
            # 머리·행 이름만 같고 값이 다르면 같은 표가 아니다 — 과제마다 「구분 | 1차 | 2차 …」 꼴 표가 들어가는데 내용이 달라도
            # 막아 과제5 절을 두 번 못 썼다(12-12 v4 11회차 요청 24). 새 표 값 칸의 60% 넘게가 그 표에 그대로 있을 때만 되풀이로 본다
            vals = [_lab(c) for r in rows[1:] for c in (r[1:] if len(r) > 1 else []) if _lab(c)]
            if vals and sum(1 for v in vals if v in have) / len(vals) < 0.6:
                continue
            return {"no": x["no"], "section": sec}
    return None


def empty_form_elsewhere(data: bytes, section: str, rows: list[list[str]]) -> dict | None:
    """하위 절에 첫 머리 칸(「월」「분야」)이 새 표와 같고 아직 빈 서식 표가 있으면 그 표 — {no, section, head}. 없으면 None.
    32차 A 짧게: 「2. 추진 실적」 을 맡은 서브가 「월 | 주요 활동 | 활동 건수 | 집행 금액」 표를 새로 붙이고, 하위 절 「2.1 월별 추진 실적」 의
    작년 서식 표(월 | 주요 활동 | 참여 인원 | 근거 문서)는 빈 채 남았다(월별 0/10). 머리가 같은 표만 보던 form_table_for 가 놓친 꼴."""
    from zzaimy.app import webhwp_write as ww
    if not rows or not rows[0] or not str(rows[0][0]).strip():
        return None
    k0 = _head_key(rows[0][0])
    # 「구분」「항목」 처럼 어느 표에나 오는 첫 머리는 같은 자리라는 표시가 아니다
    if not k0 or k0 in {"구분", "항목", "내용", "번호", "순번", "no", "연번", "비고", "분류"}:
        return None
    def _num(name: str) -> str:
        m = re.match(r"(?:절:)?\s*(\d+(?:\.\d+)*)", str(name or ""))
        return m.group(1) if m else ""
    cur = _num(section)
    if not cur:
        return None
    doc = _Doc(data)
    for x in list_tables(doc):
        sec = ww.section_before(data, x["sec"], x["s"])
        # 이 절의 하위 절(2. → 2.1)에 있는 서식 표만 — 다른 갈래 절의 표는 그 절의 일이다(「1. 변경 사유」 의 작은 표는 「2. 변경 내역」 표 자리가 아니다)
        if sec == section or not _num(sec).startswith(cur + "."):
            continue
        try:
            cells = ws._cells(_table_xml(doc, x))
        except Exception:
            continue
        head = [str(c.get("text") or "") for c in sorted((c for c in cells if c["r"] == 0), key=lambda c: c["c"])]
        body = [str(c.get("text") or "") for c in cells if c["r"] > 0]
        if len(head) < 2 or _head_key(head[0]) != k0 or not body:
            continue
        filled = sum(1 for t in body if t.strip() and not _hint_cell(t)) / len(body)
        if filled < 0.3:
            return {"no": x["no"], "section": sec, "head": " | ".join(h[:10] for h in head[:5])}
    return None


_GENERIC_HEADS = {"구분", "항목", "내용", "번호", "순번", "no", "연번", "비고", "분류", "합계", "계"}


_PERIOD_HEAD = re.compile(r"\d+\s*차\s*(?:년\s*도)?|\d{2,4}\s*(?:년|학년도)|['’‘]\d{2}|\d\s*단계|상반기|하반기|\d\s*분기|\d{1,2}\s*월|연차|연도|년도")


def columns_form_elsewhere(data: bytes, section: str, rows: list[list[str]]) -> dict | None:
    """다른 절에 열 머리가 새 표와 겹치는(구분·비고 같은 흔한 머리 빼고 두 개 넘게, 새 표 열의 절반 넘게) 빈 서식 표가 있으면 그 표.
    12-07 캡스톤 결과보고서: 「1. 개요」 를 맡은 서브가 참여 구성원 표(구분 | 직위 | 학번 | 성명)를 새로 붙이고, 「5) 참여학생 인적사항」
    의 서식 표(순번 | 소속 | 학번 | 성명 | 전공 …)는 빈 채 남았다 — 첫 열이 달라 empty_form_elsewhere(첫 머리·하위 절만)가 놓친 꼴.
    머리는 두 줄 머리(소속 → 학과/계열·학년)까지 본다. {no, section, head, common}."""
    from zzaimy.app import webhwp_write as ww
    if not rows or not rows[0]:
        return None
    # 연차·연도·단계 같은 시기 열은 어느 계획 표에나 있다 — 겹쳐도 같은 표라는 근거가 아니다(12-12 v4 회차 12 요청 24:
    # 과제5 의 5개년 표를 「1차년도~4차년도」 가 겹친다고 다른 과제(비특성화 학과 지원)의 빈 서식 표로 안내)
    mine = {h for h in (_head_key(h) for h in rows[0] if str(h).strip()) if not _PERIOD_HEAD.search(h)} - _GENERIC_HEADS - {""}
    if len(mine) < 2:
        return None
    doc = _Doc(data)
    for x in list_tables(doc):
        sec = ww.section_before(data, x["sec"], x["s"])
        if sec == section:
            continue
        try:
            cells = ws._cells(_table_xml(doc, x))
        except Exception:
            continue
        heads = {h for h in (_head_key(c.get("text") or "") for c in cells if c["r"] <= 1) if not _PERIOD_HEAD.search(h)} - _GENERIC_HEADS - {""}
        common = mine & heads
        body = [str(c.get("text") or "") for c in cells if c["r"] > 1]
        if len(common) < 2 or len(common) * 2 < len(mine) or not body:
            continue
        filled = sum(1 for t in body if t.strip() and not _hint_cell(t) and not re.fullmatch(r"\d{1,2}", t.strip())) / len(body)
        if filled < 0.3:
            head = [str(c.get("text") or "") for c in sorted((c for c in cells if c["r"] == 0), key=lambda c: c["c"])]
            return {"no": x["no"], "section": sec, "head": " | ".join(h[:10] for h in head[:6]), "common": sorted(common)}
    return None

def _head_key(s: str) -> str:
    """열 머리 비교 꼴 — 끝 괄호 단위(「참여 인원(명)」)와 띄어쓰기를 뗀다."""
    return _lab(re.sub(r"\s*[(（][^()（）]*[)）]\s*$", "", str(s or "")))


def fit_form_table(data: bytes, no, rows: list[list[str]]) -> dict | None:
    """새로 쓴 마크다운 표(rows)를 같은 머리의 서식 표 표no 칸 자리에 맞춘 set_cells 인자 {start, values} — 맞출 수 없으면 None.
    열은 머리 이름으로(같은 열 수면 차례로), 행은 서식 표 첫 열에 이미 든 행 이름(분야·지표·사업명)으로, 이름이 없는 행은 빈 행부터 차례로.
    11-23 14차: 서브가 표를 본문 표로 써서 「같은 머리의 서식 표가 비어 있다」 관문에 막히고, 계산해 둔 값이 버려져 표가 「확인 필요」 로 남았다."""
    rows = [[str(c or "").strip() for c in r] for r in rows if isinstance(r, list) and any(str(c or "").strip() for c in r)]
    if len(rows) < 2:
        return None
    doc = _Doc(data)
    t = next((x for x in list_tables(doc) if str(x.get("no")) == str(no).lstrip("표")), None)
    if not t:
        return None
    cells = ws._cells(_table_xml(doc, t))
    if not cells or any(c["cs"] > 1 or c["rs"] > 1 for c in cells if c["r"] > 0):
        return None                                          # 몸통에 합친 칸이 있으면 자리를 코드로 맞추지 않는다(27B 가 set_cells 로)
    grid = {(c["r"], c["c"]): c["text"].strip() for c in cells}
    ncol, nrow = max(c for _, c in grid) + 1, max(r for r, _ in grid) + 1
    head = [_head_key(grid.get((0, j), "")) for j in range(ncol)]
    lab_col0 = {_lab(grid.get((r, 0), "")) for r in range(nrow)} - {""}
    if ncol == 2 and len(rows) == 2 and sum(_lab(h) in lab_col0 for h in rows[0]) >= 2:
        rows = [["", ""]] + [[h, v] for h, v in zip(rows[0], rows[1])]   # 가로로 쓴 개요(머리=라벨)를 세로 라벨 서식 표에
    src = [_head_key(x) for x in rows[0]]
    cmap: dict[int, int] = {}
    for i, h in enumerate(src):
        j = next((j for j, g in enumerate(head) if h and g and (h == g or (min(len(h), len(g)) >= 2 and (h in g or g in h)))
                  and j not in cmap.values()), None)
        if j is not None:
            cmap[i] = j
    by_head = 0 in cmap and len(cmap) * 2 >= len(src)
    if by_head:
        body, top = rows[1:], 1
    elif len(rows[0]) == ncol:
        cmap = {i: i for i in range(ncol)}
        lab0 = {_lab(grid.get((r, 0), "")) for r in range(nrow)}
        body = rows if _lab(rows[0][0]) in lab0 else rows[1:]
        top = 0 if any(_lab(r[0]) in lab0 for r in body) and _lab(grid.get((0, 0), "")) in {_lab(r[0]) for r in body} else 1
    else:
        return None
    names = {}
    for r in range(top, nrow):
        k = _lab(grid.get((r, 0), ""))
        if k and not _hint_cell(grid.get((r, 0), "")):
            names.setdefault(k, r)
    target: dict[int, list[str]] = {}
    used: set[int] = set()
    free = [r for r in range(top, nrow) if not any(grid.get((r, j), "").strip() and not _hint_cell(grid.get((r, j), "")) for j in range(ncol))]
    extra = nrow
    for row in body:
        k = _lab(row[0]) if row else ""
        r = names.get(k) if k else None
        if r is None or r in used:
            if free:
                r = free.pop(0)
            else:
                r, extra = extra, extra + 1
        used.add(r)
        cur = target.setdefault(r, [grid.get((r, j), "") for j in range(ncol)])
        for i, v in enumerate(row):
            if i in cmap and v:
                cur[cmap[i]] = v
    if not target:
        return None
    r0, r1 = min(target), max(target)
    vals = [target.get(r) or [grid.get((r, j), "") for j in range(ncol)] for r in range(r0, r1 + 1)]
    return {"start": [r0 + 1, 1], "values": vals}


def form_map(data: bytes, a: dict | None = None) -> str:
    """양식 지도 — 문서의 자리를 차례대로: 절 제목마다 그 아래 표(번호·행×열·첫 글·채움 정도)와 그림 수.
    에이전트가 값·그림·글을 넣을 자리를 용도에 맞게 고르게 한다(11-13 5차: 「권역」 이 든 표가 둘이라 표지 한 줄 표에 신청서를 넣고,
    요약본 그림을 표 칸에 넣었다). under 를 주면 그 제목 아래만."""
    from zzaimy.app import webhwp_write as ww
    doc = _Doc(data)
    rows: dict[str, list[str]] = {}
    order: list[str] = []
    for x in list_tables(doc):
        try:
            xml = _table_xml(doc, x)
            tb = _Table(xml)
        except Exception:
            continue
        cells = [_text(c) for c in re.findall(r"<hp:tc\b.*?</hp:tc>", re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", xml, flags=re.S), flags=re.S)]
        slot_ = sum(1 for c in cells if c.strip() and (_UNIT_ONLY.match(c.strip()) or _sample_text(c.strip())))
        filled = sum(1 for c in cells if c.strip()) - slot_       # 「명」·「원」 처럼 단위만 든 칸은 빈칸 — 37/37 로 보여 「이미 채워짐」 으로 넘어갔다(v4 1230 요청 5: 대학 현황 값 칸이 전부 단위뿐)
        sec = ww.section_before(data, x["sec"], x["s"]) or "(장 밖·표지)"
        if sec not in rows:
            rows[sec] = []
            order.append(sec)
        head = " | ".join(c[:10] for c in cells[:5] if c.strip())[:70]
        rows[sec].append((f"  표{x['no']} {tb.nr}행×{tb.nc}열{' (안에 표가 든 바깥 표)' if x.get('outer') else ''} 채움 {filled}/{len(cells)}{f'(단위·예시 글자만 든 빈칸 {slot_}개)' if slot_ else ''} — 「{head}」",
                          re.sub(r"\s+", "", "".join(cells))[:2000]))
    from zzaimy.app import webhwp_blocks as wb
    try:
        paths = wb.field_paths(data)
    except Exception:
        paths = {}

    def _label(sec: str) -> str:
        nm = sec[2:] if sec.startswith("절:") else sec
        ch = (paths.get(sec) or [""])[0] if sec in paths else ""
        return (ch.split(".")[0] + " › " if ch and ch[0] in "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ" else "") + nm
    _nk = lambda t: re.sub(r"(?<=\d)년", "", re.sub(r"[’‘`´]", "'", re.sub(r"\s+", "", t)))   # 따옴표 꼴·연도 뒤 「년」 은 같게
    under = _nk(str((a or {}).get("under") or ""))
    # 짚은 이름이 절 이름에 맞으면 표 안 글로 찾지 않는다 — 표가 없는 Ⅳ장 절을 짚었는데 「Ⅳ」 가 든 다른 장 표(4-4 표16)를
    # 그 자리 표로 보였다(12-27 v4 1226 요청 38)
    _hit = lambda sec: under in _nk(_label(sec)) or (sec in paths and under in _nk((paths.get(sec) or [""])[0]))   # 절 이름이나 장 이름
    named_ = [k for k in paths if k.startswith("절:") and under and _hit(k)]
    out = []
    for sec in order:
        lines_ = rows[sec]
        if under and not _hit(sec):
            if named_:
                continue
            # 절 이름에 없으면 표 안 글 전체에서 찾는다 — 표지·요약본처럼 절 필드가 없는 자리(11-13 6·8차: 「요약본」 아래 표가 없다)
            hit_ = [k for k, ln in enumerate(lines_) if under in _nk(ln[1])]
            # 찾은 표와 바로 다음 표 — 제목 상자(「… 사업계획 요약본」) 다음이 그 자리의 본 표인 서식이 많다
            lines_ = [lines_[k] for k in sorted({j for k in hit_ for j in (k, k + 1) if j < len(lines_)})]
            if not lines_:
                continue
        out.append(f"[{_label(sec)}]")
        out.extend(ln[0] for ln in lines_[:12])
        if len(rows[sec]) > 12:
            out.append(f"  … 표 {len(rows[sec]) - 12}개 더")
    if not out and named_:
        return (f"「{(a or {}).get('under')}」 아래 절(" + ", ".join(f"「{_label(k)}」" for k in named_[:4])
                + ")에는 표가 없다 — 양식에 표가 없는 자리다. 표가 필요하면 그 절에 새로 넣는다(hwp_write 마크다운 표나 hwp_table_insert).")
    if not out and under and order:
        # 짚은 절 이름이 어느 절에도 맞지 않았다 — 「표가 없다」 로 답하면 있는 표를 다시 넣는다(12-23 v4 재회차 요청 25)
        return (f"「{(a or {}).get('under')}」 에 맞는 절·표를 찾지 못했다(문서에는 표가 {sum(len(v) for v in rows.values())}개 있다) — "
                "hwp_fields 로 절 이름을 그대로 확인해 다시 짚는다. 표가 없다고 보고 새 표를 넣지 않는다.")
    return "\n".join(out[:220]) or "표가 없다."


def _num_pat(want: str) -> "re.Pattern":
    """바꿀 글 찾기 꼴 — 숫자로 시작·끝나는 글은 더 긴 수의 한 토막에 맞지 않게(앞·뒤가 숫자면 건너뜀).
    「3년」→「2023~2025년」 이 「2023년」 끝의 「3년」 까지 바꿔 「2022023~2025년」 이 됐다(12-22 v4 요청 9)."""
    # 자릿수 쉼표·소수점 뒤(「13,553원」 의 「553원」, 「1.3년」 의 「3년」)도 같은 수의 토막이다
    return re.compile(("(?<![0-9])(?<![0-9][,.])" if want[:1].isdigit() else "") + re.escape(want)
                      + ("(?![0-9])(?![,.][0-9])" if want[-1:].isdigit() else ""))


def _replace_across_runs(p: str, want: str, rep: str) -> tuple[str, int]:
    """한 문단 안에서 글자 모양 경계로 쪼개진 글(「1.1. OOO」 + 「(과제명)」 처럼 글 조각 둘에 걸친 것)을 바꾼다 — (새 문단, 바꾼 수).
    바꾼 글은 맞은 자리가 시작하는 조각에 넣고(그 조각의 글자 모양), 뒤 조각들에서는 맞은 글만 뺀다.
    조각 하나에 든 글만 바꾸던 때는 서식 제목의 자리 표시가 쪼개져 있어 이름을 바꾸지 못했다(11-12 특성화 재현 2차)."""
    runs = list(re.finditer(r"(<hp:t>)([^<]*)(</hp:t>)", p))
    if len(runs) < 2:
        return p, 0
    bodies = [m.group(2) for m in runs]
    joined = "".join(bodies)
    hits = [m.start() for m in _num_pat(want).finditer(joined)] if want else []
    if not hits:
        return p, 0
    if len(joined) > 20000 or len(hits) > 200:          # 아주 긴 문단·너무 많은 자리는 조각째 바꾸지 않는다(한 번에 도는 양 상한)
        return p, 0
    owner = [r for r, b in enumerate(bodies) for _ in b]
    starts = set(hits)
    cut = bytearray(len(joined))
    for h in hits:
        cut[h:h + len(want)] = b"\x01" * len(want)
    new: list[list[str]] = [[] for _ in bodies]
    for pos, ch in enumerate(joined):
        if pos in starts:
            new[owner[pos]].append(rep)
        if not cut[pos]:
            new[owner[pos]].append(ch)
    out, last = [], 0
    for m, b in zip(runs, new):
        out.append(p[last:m.start()] + m.group(1) + "".join(b) + m.group(3))
        last = m.end()
    return "".join(out) + p[last:], len(hits)


# 글 조각(<hp:t>) — 안에 탭·줄바꿈 같은 빈 표시(<hp:tab/>)가 낀 조각(「가)⇥본문」)도 글 조각으로 본다(11-20: 그런 문단의 글을 못 바꿨다)
_RUN_T = re.compile(r"(<hp:t>)((?:[^<]|<hp:[A-Za-z]+\b[^>]*/>)*)(</hp:t>)")


def _replace_flat(p: str, want: str, rep: str) -> tuple[str, int]:
    """안에 문단이 없는 문단(또는 안쪽 문단을 가린 바깥 문단) 하나에서 바꾸기 — (새 문단, 바꾼 수). 바뀌면 줄 배치 정보를 지운다."""
    k = [0]
    pat = _num_pat(want)

    def sub(m: re.Match) -> str:
        body = m.group(2)
        if want not in body:
            return m.group(0)
        bits = re.split(r"(<[^>]+/>)", body)                 # 빈 표시 사이의 글에서만 바꾼다(표시는 그대로)
        for i in range(0, len(bits), 2):
            bits[i], c = pat.subn(lambda _m: rep, bits[i])
            k[0] += c
        return m.group(1) + "".join(bits) + m.group(3)
    q = _RUN_T.sub(sub, p)
    if not k[0]:
        q, k[0] = _replace_across_runs(p, want, rep)
    return (wf._LINESEG.sub("", q), k[0]) if k[0] else (p, 0)


def _replace_in_para(p: str, want: str, rep: str) -> tuple[str, int]:
    """문단 하나에서 바꾸기 — 각주·표·글상자처럼 안에 문단이 든 문단도. 안쪽 문단은 저마다 바꾸고, 바깥 문단은 안쪽을 가린 채
    제 글 조각만 바꾼다. 예전엔 안에 문단이 든 문단을 통째로 건너뛰어 출처 각주가 달린 문장을 지우지 못했다(11-18 운영 714)."""
    inner, end_ = [], 0
    for s_, e_, _d in _paras(p):
        if s_ > 0 and s_ >= end_:
            inner.append((s_, e_))
            end_ = e_
    if not inner:
        return _replace_flat(p, want, rep)
    parts, kept, pos, total = [], [], 0, 0
    for i, (s_, e_) in enumerate(inner):
        q_, c_ = _replace_in_para(p[s_:e_], want, rep)
        total += c_
        kept.append(q_)
        parts += [p[pos:s_], f"<zz:keep{i}/>"]
        pos = e_
    parts.append(p[pos:])
    outer, c_ = _replace_flat("".join(parts), want, rep)
    total += c_
    outer = re.sub(r"<zz:keep(\d+)/>", lambda m: kept[int(m.group(1))], outer)
    return outer, total


def _replace_items(data: bytes, a: dict) -> tuple[bytes, str]:
    """여러 곳을 한 번에 — items 의 항목마다 차례로 바꾸고 곳마다 결과를 알린다. 하나라도 바뀌면 바뀐 문서를 돌려준다.
    담당자가 「」로 짚은 여러 곳을 읽어 확인하느라 걸음을 다 쓰던 일(11-18 운영 713: 6곳 지우기)."""
    items = [x for x in a["items"] if isinstance(x, (str, dict))][:40]
    if not items:
        raise EditError("items 는 [{find, replace}] 또는 찾을 글 목록이다.")
    lines, done = [], 0
    for x in items:
        it = {"find": x} if isinstance(x, str) else dict(x)
        sub_a = {k: v for k, v in a.items() if k != "items"}
        sub_a["find"] = str(it.get("find") or "")
        sub_a["replace"] = it.get("replace") if it.get("replace") is not None else (a.get("replace") or "")
        if it.get("scope"):
            sub_a["scope"] = it["scope"]
        try:
            data, msg = replace_text(data, sub_a)
            done += 1
            lines.append("- 바꿈: " + msg)
        except EditError as e:
            lines.append("- 못 바꿈: " + str(e))
    if not done:
        raise EditError("하나도 바꾸지 못했다.\n" + "\n".join(lines))
    return data, f"{len(items)}곳 가운데 {done}곳을 바꿨다.\n" + "\n".join(lines)


_PAREN_END = re.compile(r"\(([^()]{1,30})\)\s*$")


def _skeleton(t: str) -> str:
    return re.sub(r"\d+(?:\.\d+)?", "#", re.sub(r"\s+", "", t))


def _same_tail(doc, a: dict, find: str, rep: str) -> str:
    """rep 끝 괄호와 같은 꼴(수만 다른) 괄호가 문서의 find 바로 뒤마다 있으면 그 꼬리(앞 빈칸 포함)를 돌려준다. 자리마다 다르면 빈 글."""
    m = _PAREN_END.search(rep or "")
    if not m or _PAREN_END.search(find or ""):
        return ""
    want = _skeleton(m.group(1))
    tails = set()
    for n, s, e in _scope_spans(doc, a):
        text = _text(doc.secs[n][s:e])
        for k in [i.start() for i in re.finditer(re.escape(find), text)]:
            t = re.match(r"(\s*\(([^()]{1,30})\))", text[k + len(find):])
            if not t or _skeleton(t.group(2)) != want:
                return ""
            tails.add(t.group(1))
    return tails.pop() if len(tails) == 1 else ""


def _seam_overlap(doc, a: dict, find: str, rep: str) -> int:
    """찾은 글 끝을 이어 쓴 바꿀 글이 찾은 자리 바로 뒤 글과 겹치는 글자 수 — find 「…압도」·rep 「…압도적」·뒤 「적임」 이면 1
    (그대로 바꾸면 「압도적적임」, 12-30 v4 1232 요청 8). rep 가 find 끝 두 글자를 그대로 둔 채 뒤 글 앞머리를 덧붙였을 때만, 찾은
    자리마다 같은 수일 때만(다르면 0)."""
    if len(find) < 2 or len(rep) < 3:
        return 0
    ks = set()
    for n, s, e in _scope_spans(doc, a):
        text = _text(doc.secs[n][s:e])
        for i in re.finditer(re.escape(find), text):
            after = text[i.end():i.end() + 4]
            k = 0
            for j in range(3, 0, -1):
                piece = after[:j]
                if (len(piece) == j and re.fullmatch(r"[가-힣A-Za-z0-9]+", piece) and rep.endswith(piece)
                        and rep[:-j].endswith(find[-2:]) and not find.endswith(piece)):
                    k = j
                    break
            ks.add(k)
    return ks.pop() if len(ks) == 1 else 0


@_guarded
def replace_text(data: bytes, a: dict) -> tuple[bytes, str]:
    """문서 전체(또는 범위)에서 낱말 바꾸기 — 글 조각(<hp:t>) 안의 글만 바꾼다. 필드 이름·안내 글(parameters)은 건드리지 않는다.
    한 문단 안에서 글자 모양 경계로 쪼개진 글도 바꾼다(_replace_across_runs). 찾은 곳 수를 돌려준다.
    items([{find, replace, scope}] 또는 찾을 글 목록)를 주면 여러 곳을 한 번에 바꾼다(_replace_items)."""
    if isinstance(a.get("items"), list):
        return _replace_items(data, a)
    doc = _Doc(data)
    find = str(a.get("find") or "")
    if not find.strip():
        raise EditError("find(찾을 글)가 비었다.")
    if len(find) > 200:
        raise EditError("찾을 글은 200자까지다.")
    rep = str(a.get("replace") if a.get("replace") is not None else "")[:2000]
    if rep == find:
        # 찾을 글과 바꿀 글이 같은데 「4곳을 바꿨다」 고 답하고 끝냈다(12-23 v4 재회차 요청 10) — 바뀐 것이 없다고 알린다
        raise EditError("바꾸지 않았다 — 찾을 글과 바꿀 글이 같다. 고치려던 글을 hwp_read 로 다시 보고 다른 글로 바꾼다.")
    def _open(t):
        return sum(t.count(o) - t.count(c) for o, c in ("()", "（）", "[]", "「」", "『』", "《》", "〈〉"))
    if abs(_open(rep)) > abs(_open(find)):                  # 짝을 맞추는 고침(「(상회」→「(상회)」)은 통과
        # 바꿀 글에 짝 없는 괄호 — 「72.7%」 → 「72.7%(전국평균 72.4% 대비 상회」 를 4곳에 넣어 닫는 괄호 없는 문장이 남았다(12-23 v4 재회차 요청 10)
        raise EditError(f"바꾸지 않았다 — 바꿀 글 「{rep[:40]}」 의 괄호 짝이 찾을 글과 다르다(여는·닫는 괄호 수). 괄호를 닫거나, 괄호 안 글까지 찾을 글에 넣어 바꾼다.")
    if len(find.strip()) == 1 and not str(a.get("all") or "") and len(re.findall(re.escape(find.strip()), "".join(m.group(2) for n in doc.sec_names for m in _RUN_T.finditer(doc.secs[n])))) > 1:
        # 한 글자 찾기는 다른 낱말 속 같은 글자까지 바꾼다 — 71차 G 2단계: 표 칸 「토」 를 비운다며 본문 「9월 13일(토)」 의 「토」 까지 지움
        ids_ = _whole_cell_ids(doc, find)
        raise EditError(f"바꾸지 않았다 — 한 글자 「{find.strip()}」 는 문서 여러 곳(다른 낱말 속 포함)에 있다. 앞뒤 글을 붙여 찾거나, "
                        + (f"그 글뿐인 표 칸을 비우려면 hwp_clear {json.dumps({'ids': ids_[:12]}, ensure_ascii=False)} 로 그 칸만 비운다."
                           if ids_ and not rep.strip() else "표 칸이면 hwp_table_edit set_cells 로 그 칸만 고친다."))
    if len([x for x in rep.split("\n") if x.strip()]) >= 3:
        # 여러 문단 글을 찾아 바꾸기로 넣으면 줄바꿈이 빠져 한 문단으로 뭉친다 — 12-04 A 41차: 본문 810자가 문단 하나로 들어가
        # 쪽 넘김용으로 나뉘지도 않았다. 문단 단위로 쓰는 도구로 돌려보낸다
        raise EditError("쓰지 않았다 — 여러 문단 글(줄 " + str(len([x for x in rep.split(chr(10)) if x.strip()])) + "개)은 찾아 바꾸기로 넣지 않는다"
                        "(줄바꿈이 빠져 한 문단으로 뭉친다). 표 칸이면 hwp_table_edit set_cells {table, start: [행, 열], values: [[글]], overwrite: true} "
                        "또는 set_paragraph, 절이면 hwp_write 로 쓴다(안내 문구는 그 칸을 통째로 새 글로 바꾸면 함께 사라진다).")
    key_ = re.sub(r"\s+", "", find)
    if key_ and rep.strip().startswith(find.strip()) and re.sub(r"\s+", "", rep) != key_ and len(key_) <= 12:
        # 머리 칸 글 뒤에 값을 덧붙임 — 「학번」→「학번 2400123」 으로 머리 칸을 고치고 옆 값 칸 2400000 은 그대로 둔 채
        # 「바꿨다」 고 답했다(12-03 31차 B). 머리 칸이고 옆(오른쪽·아래) 칸에 값이 있으면 그 값 칸을 고치게 돌려보낸다
        try:
            for t_ in list_tables(doc)[:60]:
                tb_ = _Table(_table_xml(doc, t_))
                for r_ in range(tb_.nr):
                    for c_ in range(tb_.nc):
                        if re.sub(r"\s+", "", _cell_text(tb_, r_, c_)) != key_:
                            continue
                        for rr_, cc_ in ((r_, c_ + 1), (r_ + 1, c_)):
                            if rr_ < tb_.nr and cc_ < tb_.nc:
                                v_ = _cell_text(tb_, rr_, cc_).strip()
                                if v_ and len(v_) <= 60 and re.sub(r"\s+", "", v_) != key_:
                                    raise EditError(f"「{find.strip()}」 은 표{t_['no']} {r_ + 1}행 {c_ + 1}열의 머리 칸이다 — 값은 옆 칸 "
                                                    f"({rr_ + 1}행 {cc_ + 1}열 「{v_[:30]}」)에 있다. 머리 칸에 값을 덧붙이지 말고 "
                                                    f"hwp_table_edit {{table: {t_['no']}, op: set_cells, start: [{rr_ + 1}, {cc_ + 1}], values: [[새 값]]}} 로 값 칸을 바꾼다.")
        except EditError:
            raise
        except Exception:
            pass
    seam_ = _seam_overlap(doc, a, find, rep)
    if seam_:
        rep = rep[:-seam_]                                   # 뒤 글과 겹친 끝 글자는 빼고 바꾼다 — 겹친 채면 「압도적적임」
        a = {**a, "_seam_note": f" (바꿀 글 끝 「{rep[-2:] if len(rep) >= 2 else rep}…」 뒤 {seam_}글자가 문서의 뒤 글과 겹쳐 빼고 바꿨다)"}
    tail_ = _same_tail(doc, a, find, rep)
    if tail_ and not a.get("_tail"):
        # 바꿀 글이 괄호로 끝나는데 찾은 자리 바로 뒤에 같은 꼴 괄호가 이미 있다 — 그 괄호까지 바꾼다. 12-08 대화 947: 「기간」 →
        # 「새 기간 (4개월)」 을 두 번 하자 운영기간 칸이 「(3개월) (4개월) (3개월)」 로 쌓였다
        try:
            return replace_text(data, {**a, "find": find + tail_, "_tail": True})
        except EditError:
            pass                                            # 괄호가 다음 문단 등에 있어 함께 못 찾으면 원래대로 바꾼다
    want = escape(find)
    total = 0
    broke_: list[str] = []
    glued_ = _glued_spots([_text(doc.secs[n][s:e]) for n, s, e in _scope_spans(doc, a)], find, rep)
    for n, s, e in _scope_spans(doc, a):
        xml = doc.secs[n]
        out, pos, covered = [], 0, 0
        for ps, pe, _d in _paras(xml):
            if ps < s or pe > e or ps < covered:             # 바깥 문단이 범위 안이면 안쪽 문단은 그 문단과 함께 다뤘다
                continue
            covered = pe
            q, c = _replace_in_para(xml[ps:pe], want, escape(rep))
            if c and not rep.strip():
                broke_ += _broken_by_delete(xml[ps:pe], q)
            if c:
                out.append(xml[pos:ps])
                out.append(q)
                pos = pe
                total += c
        out.append(xml[pos:])
        doc.secs[n] = "".join(out)
    sc_ = _norm_scope(a.get("scope") or "all")
    sc_name = (sc_.get("field") if isinstance(sc_, dict) else sc_ if isinstance(sc_, str) and sc_.startswith("절:") else "") or ""
    if not total and sc_name and not a.get("_head"):
        # 절 범위로 짚었는데 찾을 글이 그 절의 제목 줄에만 있다 — 「2.2.1. 자율성과지표-1 : OOO」 의 OOO 를 절 범위로 바꾸려다 0곳이라
        # 기안기 대기 명령(파일에 반영 안 됨)만 네 번 넣었다(12-24 v4 회차 1224b 요청 1). 그 절의 제목 문단에서 찾는다
        try:
            if _resolve_field(doc, str(sc_name)).startswith("절:"):
                hs_ = _heading_span(doc, str(sc_name))
                if hs_ and find.strip() and find.strip() in _text(doc.secs[hs_[0]][hs_[1]:hs_[2]]):
                    return replace_text(data, {**a, "_head": True, "_head_at": hs_})
        except EditError:
            pass
    if not total and not a.get("_variant"):
        # 앞뒤 공백·전각 공백(\u3000)·줄 안 빈칸 차이로 놓치지 않게 — 찾는 글의 공백 꼴을 바꿔 한 번 더 찾는다(바꾸는 범위는 문서에 있는 글 그대로)
        for v in dict.fromkeys([find.strip(), find.replace("\u3000", " "), find.replace(" ", "\u3000"),
                                find.strip().replace("\u3000", " "), find.strip().replace(" ", "\u3000")]):
            if v and v.strip() and v != find:
                try:
                    return replace_text(data, {**a, "find": v, "_variant": True})
                except EditError:
                    pass
    if not total:
        key = re.sub(r"\s+", " ", find).strip()
        split = any(key in _text(doc.secs[n][s:e]) for n, s, e in _scope_spans(doc, a))
        # 표 칸 안의 글이면 그 칸을 짚어 준다 — 칸 글이 여러 조각·줄로 나뉘어 찾아 바꾸기가 못 찾자 「기안기에서 직접 바꿔 달라」 고 넘겼다(12-03 20차 E: 팀명 칸)
        nk = re.sub(r"\s+", "", find)
        spans_ = _scope_spans(doc, a)
        # 범위를 준 바꾸기면 그 범위 안의 표 칸만 가리킨다 — 범위 밖(앞 요약표) 칸을 짚어 주자 그 칸 고치기가 요청 범위 밖으로 막혀
        # 걸음만 썼다(12-26 v4 1225 요청 31)
        in_scope_ = lambda t_: any(t_["sec"] == n and s <= t_["s"] < e for n, s, e in spans_)
        for t_ in [t for t in list_tables(doc) if in_scope_(t)] if len(nk) >= 4 else []:
            tb_ = _Table(_table_xml(doc, t_))
            hit_ = None
            for r_ in range(tb_.nr):
                for c_ in range(tb_.nc):
                    cv_ = tb_.covering(r_, c_)
                    if cv_ and cv_["r"] == r_ and cv_["c"] == c_ and nk in re.sub(r"\s+", "", _shown(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv_["xml"], flags=re.S))):
                        hit_ = (r_, c_)
                        break
                if hit_:
                    break
            if hit_:
                cur_ = _shown(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", tb_.covering(*hit_)["xml"], flags=re.S))
                sub_h = re.search(r"<hp:subList\b[^>]*>(.*)</hp:subList>", tb_.covering(*hit_)["xml"], re.S)
                paras_h = [x for x in (_text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", p_.group(0), flags=re.S)).strip()
                                       for p_ in _top_ps(sub_h.group(1) if sub_h else "")) if x]
                if len(paras_h) >= 2 and not any(nk in re.sub(r"\s+", "", x) for x in paras_h) and nk != re.sub(r"\s+", "", "".join(paras_h)):
                    # 찾는 글이 칸의 문단 경계를 넘는다 — 칸 통째 바꾸기(set_cells)는 문단마다 누름틀이 든 칸에서 첫 문단만 바꿔 「바뀐 것이 없다」 로
                    # 끝나 829번이 맴돌았다(12-06 운영). 문단 하나씩 고치는 호출 하나를 가리킨다
                    raise EditError(f"「{find[:30]}」 은 표{t_['no']} {hit_[0] + 1}행 {hit_[1] + 1}열 칸의 문단 경계를 넘는다 — 칸 문단: "
                                    + " / ".join(f"[{k_}] {x[:40]}" for k_, x in enumerate(paras_h[:8], 1))
                                    + f". 문단마다 hwp_table_edit {{table: {t_['no']}, op: set_paragraph, cell: [{hit_[0] + 1}, {hit_[1] + 1}], "
                                    "para: 문단 번호, text: 새 문단 글} 로 고친다(문단을 지우려면 text: \"\"). 칸 글 전체를 바꾸는 것이면 "
                                    f"hwp_table_edit {{table: {t_['no']}, op: set_cells, start: [{hit_[0] + 1}, {hit_[1] + 1}], values: [[칸에 둘 글 전체]]}}.")
                raise EditError(f"「{find[:30]}」 은 표{t_['no']} {hit_[0] + 1}행 {hit_[1] + 1}열 칸 글에 있다(칸 글: 「{cur_[:60]}」) — 찾아 바꾸기 대신 "
                                f"hwp_table_edit {{table: {t_['no']}, op: set_cells, start: [{hit_[0] + 1}, {hit_[1] + 1}], values: [[칸에 둘 글 전체]]}} 로 칸을 통째로 바꾼다.")
        inside_ = (find.strip()[:1].isdigit() or find.strip()[-1:].isdigit()) and find.strip() in "".join(
            m.group(2) for n in doc.sec_names for m in _RUN_T.finditer(doc.secs[n]))
        if inside_:
            raise EditError(f"「{find[:30]}」 은 더 긴 수(「2023년」 의 「3년」 같은)의 토막으로만 있다 — 그 수 전체를 바꾸지 않으려 그대로 뒀다. "
                            "바꿀 자리를 앞뒤 낱말까지 넣어 다시 찾는다.")
        raise EditError(f"「{find[:30]}」 을 찾지 못했다(0곳)." + (
            " 문서에는 있지만 글자 모양 경계로 쪼개져 있다 — 더 짧은 조각(연도·낱말 하나)으로 나눠 바꾸거나, 기안기가 열려 있으면 "
            "hwp_action AllReplace 로 바꾼다." if split else ""))
    if broke_:
        # 지우기(빈 글로 바꾸기)가 다른 문장 속 같은 글까지 지워 빈 괄호·조사만 남는 곳이 생겼다 — 바꾸지 않는다(일반 규칙).
        # 71차 G: scope 없이 지운 「토」·행사 이름이 본문에서도 빠져 「(토)에는 를 열어」·「13.() ~ 29.()」 가 남았다
        ids_ = _whole_cell_ids(_Doc(data), find)
        raise EditError(f"바꾸지 않았다 — 「{find[:30]}」 지우기는 {total}곳에 걸려 문장이 깨지는 곳이 생긴다: "
                        + " / ".join(f"「…{x}…」" for x in dict.fromkeys(broke_[:4]))
                        + (f". 그 글뿐인 표 칸을 비우려는 것이면 hwp_clear {json.dumps({'ids': ids_[:12]}, ensure_ascii=False)} 로 그 칸만 비운다."
                           if ids_ else ". 지울 곳만 짚는다 — 앞뒤 글을 붙여 찾거나 scope {field: 절 이름 또는 「표N:행,열」} 로 범위를 좁힌다.")
                        + (" 「확인 필요」 는 값이 빠진 자리라 지우면 문장에 구멍이 남는다 — 근거에서 값을 찾아 자리마다 그 값으로 바꾸거나"
                           "(앞뒤 낱말을 붙여 find), 값을 모르면 그 문장을 값 없이 고쳐 쓴다(hwp_write)." if "확인" in find else ""))
    f_, r_ = find.strip(), rep.strip()
    if total > 1 and f_ and r_ != f_ and (r_.startswith(f_) or r_.endswith(f_)) and not str(a.get("all") or ""):
        # 덧붙이기 바꾸기가 여러 곳에 — 「재정사업」→「재정사업(23개 230억 원 확보, …)」 를 7곳에 넣어 같은 덧말이 소제목·문장마다
        # 되풀이되고 「재정사업(23개 230억 원…) 23개·총 230억 원」 처럼 바로 뒤 글과 겹쳤다(12-27 v4 1227 요청 10). 한 곳만 짚게 돌려보낸다
        raise EditError(f"바꾸지 않았다 — 「{f_[:30]}」 뒤(앞)에 글을 덧붙이는 바꾸기가 {total}곳에 걸린다. 같은 덧말이 소제목·문장마다 되풀이되고 "
                        "앞뒤 글과 겹친다. 덧붙일 한 곳을 앞뒤 낱말까지 넣어 찾거나, 그 문장을 hwp_revise·hwp_write 로 고쳐 쓴다"
                        "(정말 모든 곳에 넣을 것이면 all: true).")
    only_ = ""
    if a.get("_head"):
        sc2 = _norm_scope(a.get("scope") or "all")
        try:
            only_ = _resolve_field(doc, str(sc2.get("field") if isinstance(sc2, dict) else sc2))
        except EditError:
            only_ = ""
    renamed = _rename_heading_fields(doc, find, rep, only_)
    return doc.pack(), f"「{find[:30]}」 → 「{rep[:30]}」 {total}곳을 바꿨다." + (
        f" 절 이름도 함께 바꿨다: " + ", ".join(f"「{x}」" for x in renamed[:4]) if renamed else "") + (
        " 바꾼 글이 앞뒤 한글 낱말에 붙은 자리: " + " / ".join(f"「…{x}…」" for x in glued_[:3])
        + " — 띄어쓰기가 맞는지 보고, 틀리면 앞 낱말을 붙여 찾아 다시 바꾼다(예: 「앞말바꾼말」 → 「앞말 바꾼말」)." if glued_ else "") + str(a.get("_seam_note") or "")


_HANGUL = re.compile(r"[가-힣]")


def _glued_spots(texts: list[str], find: str, rep: str) -> list[str]:
    """바꾸기 결과가 앞뒤 한글에 띄어쓰기 없이 붙는 자리 — 찾는 글 쪽 끝이 한글이 아니었는데(한자·영문 낱말) 바꾼 글 쪽 끝이 한글이고
    그 옆이 한글이면, 글자 체계 경계로 갈라 보이던 두 낱말이 한 낱말로 붙는다(12-07 v4 요청 8: 「58년의办学」 → 「58년의학내」).
    바꾼 뒤 모습(앞뒤 12자)을 돌려준다 — 고칠지는 에이전트가 본다."""
    f, r = find.strip(), rep.strip()
    if not f or not r or find != f:
        return []
    out: list[str] = []
    for t in texts:
        for m in re.finditer(re.escape(f), t or ""):
            before, after = t[m.start() - 1:m.start()], t[m.end():m.end() + 1]
            left = bool(before) and _HANGUL.match(before) and not _HANGUL.match(f[0]) and _HANGUL.match(r[0])
            right = bool(after) and _HANGUL.match(after) and not _HANGUL.match(f[-1]) and _HANGUL.match(r[-1])
            if left or right:
                spot = (t[max(0, m.start() - 12):m.start()] + r + t[m.end():m.end() + 12]).replace("\n", " ").strip()
                if spot not in out:
                    out.append(spot)
    return out[:5]


def _rename_heading_fields(doc: "_Doc", find: str, rep: str, only: str = "") -> list[str]:
    """절 제목 글을 바꾸면 그 제목에서 딴 절 필드 이름(「절:2.2.1. 자율성과지표-1 : OOO」)도 같이 바꾼다 — 12-07 v4 7회차 요청 1:
    본문 제목은 바뀌었는데 필드 목록·다시 읽기가 옛 이름(OOO)을 보여 에이전트가 「못 바꿨다」 고 여겨 기안기 명령으로 네 번 되풀이했다.
    양식 자리표시(OOO·○○·00·XX)를 채운 바꾸기만 — 낱말 바꾸기(「변경」→「조정」)로는 필드 이름을 흔들지 않는다(이름은 걸음 사이 참조).
    새 이름이 이미 있는 필드 이름과 겹치면 바꾸지 않는다."""
    if not find.strip() or not rep.strip() or not re.search(r"[OＯ○◯ㅇXx×]{2,}|(?<![\d,.])0{2,}(?![\d,.])", find):
        return []
    a_, b_ = escape(find, {'"': "&quot;"}), escape(rep, {'"': "&quot;"})
    names = {m.group(1) for n in doc.sec_names for m in re.finditer(r'<hp:fieldBegin\b[^>]*\bname="([^"]*)"', doc.secs[n])}
    out = []
    for old in sorted(names):
        if not old.startswith("절:") or a_ not in old:
            continue
        if only and old != only:                           # 절 하나의 제목만 바꿨으면 그 절 이름만(같은 OOO 를 가진 형제 절은 그대로)
            continue
        new = old.replace(a_, b_)
        if new in names or new == old:
            continue
        for n in doc.sec_names:
            doc.secs[n] = doc.secs[n].replace(f'name="{old}"', f'name="{new}"')
        out.append(new[2:])
    return out


_EMPTY_PAREN = re.compile(r"[(（\[]\s*[)）\]]")
_LONE_JOSA = re.compile(r"(?:^|(?<=[\s(（]))(?:을|를|은|는|의|에는|에서|에게|으로|와|과)(?=[\s.,·)）]|$)")


def _broken_by_delete(old_p: str, new_p: str) -> list[str]:
    """지우기 전후 문단 글을 견줘 새로 생긴 빈 괄호(「()」)·홀로 남은 조사(「에는 를 열어」)가 있으면 그 자리 글 조각들."""
    flat = lambda x: _text(re.sub(r"</hp:p>|</hp:tc>", " ", x))
    o, n = flat(old_p), flat(new_p)
    out = []
    for rx in (_EMPTY_PAREN, _LONE_JOSA, _GAP_HOLE):
        if len(rx.findall(n)) > len(rx.findall(o)):
            for m in rx.finditer(n):
                out.append(n[max(0, m.start() - 14):m.end() + 10].strip())
    return out[:4]


# 지운 자리에 남은 구멍 — 낱말 사이 빈칸 둘(「정원  이상의」), 쉼표·마침표 앞 빈칸(「스마트융합기계 , 반도체」), 단위만 남은 자리
# (「합계  원에서」). 12-25 v4 1224b 요청 9: 「[확인 필요]」 7곳을 빈 글로 지워 문장마다 값 자리가 비었다
_GAP_HOLE = re.compile(r"(?<=[가-힣A-Za-z0-9])[ \t]{2,}(?=[가-힣A-Za-z0-9])|(?<=[가-힣A-Za-z0-9]) +[,.](?=\s|$)|"
                       r"(?<=[가-힣])\s+(?:원|명|%|개|배|건|회)(?=[에으이을를은는과와,.\s)]|$)")


def _whole_cell_ids(doc: "_Doc", find: str) -> list[str]:
    """찾는 글이 칸 글 전체인 표 칸 — hwp_clear 의 「표N:행,열」 번호(1부터)."""
    key = re.sub(r"\s+", "", find or "")
    out: list[str] = []
    if not key:
        return out
    try:
        for t_ in list_tables(doc)[:80]:
            tb_ = _Table(_table_xml(doc, t_))
            for r_ in range(tb_.nr):
                for c_ in range(tb_.nc):
                    if re.sub(r"\s+", "", _cell_text(tb_, r_, c_)) == key:
                        out.append(f"표{t_['no']}:{r_ + 1},{c_ + 1}")
    except Exception:
        return out
    return out


def count_text(data: bytes, find: str) -> int:
    doc = _Doc(data)
    want = escape(find)
    return sum(m.group(1).count(want) for n in doc.sec_names for m in re.finditer(r"<hp:t>([^<]*)</hp:t>", doc.secs[n])) if find else 0


def find_spots(data: bytes, find: str, limit: int = 12) -> list[str]:
    """찾는 글이 든 자리 — 「절 이름 · 표N」 과 앞뒤 글. 세기(count_text)만 돌려주자 「OOO 5곳」 의 자리를 몰라 자료 찾기를
    다섯 번 되풀이하고 끝냈다(12-23 v4 재회차 요청 44). 자리를 알면 hwp_table_edit·hwp_replace 로 바로 간다."""
    if not find:
        return []
    import html as _html
    from zzaimy.app import webhwp_write as ww
    doc = _Doc(data)
    want = escape(find)
    tables = [t for t in list_tables(doc) if not t.get("outer")]
    out: list[str] = []
    for n in doc.sec_names:
        for m in re.finditer(r"<hp:t>([^<]*)</hp:t>", doc.secs[n]):
            t_ = m.group(1)
            i = t_.find(want)
            while i >= 0 and len(out) < limit:
                at = m.start(1) + i
                tb = min((t for t in tables if t["sec"] == n and t["s"] <= at < t["e"]), key=lambda t: t["e"] - t["s"], default=None)
                sec_ = re.sub(r"^절:", "", ww.section_before(data, n, at) or "(장 밖·표지)")[:40]
                near = _html.unescape(t_[max(0, i - 25):i + len(want) + 25]).strip()
                out.append(f"「{sec_}」" + (f" 표{tb['no']}" if tb else "") + f" — …{near}…")
                i = t_.find(want, i + len(want))
            if len(out) >= limit:
                return out
    return out


# ── 저장(판 남기기 · 점검 · 되돌리기) ──
UNDO_KEEP = 10


def _snapshot(db, base: Path, fid: int) -> str:
    """고치기 전 파일을 판(.판/)으로 남긴다 — webhwp._versions 이름 꼴 그대로(문서함 「앞 판」 에 같이 나온다)."""
    f = webhwp.get(db, fid)
    p = Path(f["path"])
    vdir = p.parent / ".판"
    vdir.mkdir(exist_ok=True)
    olds = webhwp._versions(vdir, p)
    if olds and olds[-1].read_bytes() == p.read_bytes():
        return str(olds[-1])
    dest = vdir / f"{p.stem} {datetime.now():%Y%m%d-%H%M%S}{p.suffix}"
    k = 1
    while dest.exists():
        k += 1
        dest = vdir / f"{p.stem} {datetime.now():%Y%m%d-%H%M%S}-{k}{p.suffix}"
    shutil.copy2(p, dest)
    webhwp.retire_versions(db, base, p, fid)           # 남기기 규칙 밖의 오래된 판은 휴지통으로(remember 처럼 저장 없이 판만 남기는 길도)
    return str(dest)


def check_bytes(data: bytes) -> list[str]:
    """고친 결과의 자가 점검 — hwpx_fill.check(ZIP·웰폼드·참조 id·itemCnt·표 rowCnt·덮개 합)에 더해
    누름틀 쌍(여는 것마다 닫는 것 하나, id 겹침 없음)과 표 격자(칸 주소·합침으로 모든 자리를 꼭 한 칸이 덮는지)."""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "x.hwpx"
        p.write_bytes(data)
        probs = hf.check(p)
    if probs:
        return probs
    return structure_problems(data)


def structure_problems(data: bytes) -> list[str]:
    """누름틀 쌍과 표 격자(칸 주소 기준) 점검 — 문제 목록(비면 통과)."""
    import xml.etree.ElementTree as ET
    hp = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"
    probs: list[str] = []
    z = zipfile.ZipFile(io.BytesIO(data))
    for n in z.namelist():
        if not _SEC.search(n):
            continue
        x = z.read(n).decode("utf-8")
        begins = re.findall(r'<hp:fieldBegin\b[^>]*\bid="(\d+)"', x)
        ends = re.findall(r'<hp:fieldEnd\b[^>]*\bbeginIDRef="(\d+)"', x)
        if len(set(begins)) != len(begins):
            probs.append(f"{n}: 누름틀 id 가 겹친다")
        if sorted(begins) != sorted(ends):
            probs.append(f"{n}: 누름틀 여닫이가 맞지 않는다(여는 것 {len(begins)}, 닫는 것 {len(ends)})")
        empty_tr = len(re.findall(r"<hp:tr>\s*</hp:tr>|<hp:tr\s*/>", x))
        if empty_tr:                                     # 칸 없는 행 — 한컴 필터 서버가 죽어 문서가 안 열린다(11-16)
            probs.append(f"{n}: 칸이 하나도 없는 표 행이 {empty_tr}개 있다(행 합침이 행 전체를 덮음)")
        try:
            root = ET.fromstring(x.encode("utf-8"))
        except ET.ParseError as e:
            probs.append(f"{n}: 웰폼드 아님 {e}")
            continue
        for tbl in root.iter(hp + "tbl"):
            rc, cc = int(tbl.get("rowCnt") or 0), int(tbl.get("colCnt") or 0)
            cover = [[0] * cc for _ in range(rc)]
            bad = False
            for tr in (e for e in tbl if e.tag == hp + "tr"):
                for tc in (e for e in tr if e.tag == hp + "tc"):
                    a, sp = tc.find(hp + "cellAddr"), tc.find(hp + "cellSpan")
                    if a is None:
                        bad = True
                        continue
                    r0, c0 = int(a.get("rowAddr") or 0), int(a.get("colAddr") or 0)
                    rs = int(sp.get("rowSpan") or 1) if sp is not None else 1
                    cs = int(sp.get("colSpan") or 1) if sp is not None else 1
                    if rs < 1 or cs < 1 or r0 + rs > rc or c0 + cs > cc:
                        bad = True
                        continue
                    for i in range(r0, r0 + rs):
                        for j in range(c0, c0 + cs):
                            cover[i][j] += 1
            if bad or any(v != 1 for row in cover for v in row):
                probs.append(f"{n}: 표 {tbl.get('id')} 격자가 어긋났다(빈 자리·겹친 칸·표 밖 칸)")
    return probs


_CAP_NAME = re.compile(r"(?<![A-Za-z])[A-Z][A-Z0-9]{1,7}(?![A-Za-z])|[가-힣]{2,}(?:대학교|대학|학교|재단|공사|연구원|진흥원|센터|사업단)")


def caption_name_note(captions, doc_data: bytes) -> str:
    """설명에 든 고유 이름(영문 머리글자·기관 이름)이 작업본 어디에도 없으면 알린다 — 그림 글은 판독 결과라 오자가 섞인다.
    12-25 v4 1225 요청 2: 판독 글 「VNC」(YNC)·「연암공업대학교」(영남이공대학교) 를 설명에 그대로 옮겼다."""
    caps = captions if isinstance(captions, list) else ([captions] if captions else [])
    if not caps or not doc_data:
        return ""
    try:
        doc = _Doc(doc_data)
        body = re.sub(r"\s+", "", " ".join(_text(doc.secs[n]) for n in doc.sec_names))
    except Exception:
        return ""
    acr = set(re.findall(r"(?<![A-Za-z])[A-Z][A-Z0-9]{1,7}(?![A-Za-z])", body))
    miss = []
    for cap in caps:
        for m in _CAP_NAME.finditer(str(cap or "")):
            w = m.group(0)
            if w in body or w in miss:
                continue
            if re.fullmatch(r"[A-Z0-9]+", w):            # 영문 머리글자는 본문 머리글자와 한 글자만 다를 때만(판독 오자 꼴 — 처음 나온 낱말은 그대로 둔다)
                if len(w) < 3 or not any(len(x) == len(w) and sum(a != b for a, b in zip(x, w)) == 1 for x in acr):
                    continue
            miss.append(w)
    if not miss:
        return ""
    return (" [설명 속 이름 " + "·".join(f"「{w}」" for w in miss[:5]) + " 이(가) 작업본 어디에도 없다 — 그림 글은 판독 결과라 오자가 있을 수 있다."
            " 문서·자료에 쓰인 이름과 맞는지 보고 다르면 hwp_replace 로 설명을 고친다]")


def dup_picture_groups(data: bytes, before: bytes | None = None) -> list[list[str]]:
    """같은 그림 파일(내용 지문)이 두 자리 넘게 든 묶음 — 묶음마다 「그림 k(「절」)」 목록. before 를 주면 그 뒤 새로 생긴 자리가 든 묶음만.
    그림 빼기가 막히자 되돌리고 다시 넣어 다섯 장이 모두 두 번씩 든 채 끝냈다(12-26 v4 1226 요청 2)."""
    import hashlib
    from pathlib import Path
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        doc = _Doc(data)
    except Exception:
        return []
    hid = {Path(n).stem: hashlib.sha1(z.read(n)).hexdigest() for n in z.namelist() if n.startswith("BinData/")}
    old_n: dict[str, int] = {}
    if before:
        try:
            zb = zipfile.ZipFile(io.BytesIO(before))
            hb = {Path(n).stem: hashlib.sha1(zb.read(n)).hexdigest() for n in zb.namelist() if n.startswith("BinData/")}
            for x in _Doc(before).secs.values():
                for r in re.findall(r'<hp:pic\b[^>]*>.*?binaryItemIDRef="([^"]+)"', x, re.S):
                    old_n[hb.get(r, r)] = old_n.get(hb.get(r, r), 0) + 1
        except Exception:
            old_n = {}
    from zzaimy.app import webhwp_write as _ww_p
    k, by = 0, {}
    for sn in doc.sec_names:
        x = doc.secs[sn]
        for m in re.finditer(r"<hp:pic\b.*?</hp:pic>", x, re.S):
            k += 1
            ref = re.search(r'binaryItemIDRef="([^"]+)"', m.group(0))
            if not ref:
                continue
            sec_ = _ww_p.section_before(data, sn, m.start()) or "(장 밖)"
            by.setdefault(hid.get(ref.group(1), ref.group(1)), []).append(f"그림 {k}(「{sec_[2:] if sec_.startswith('절:') else sec_}」)")
    return [v for h_, v in by.items() if len(v) > 1 and (before is None or len(v) > old_n.get(h_, 0))]


def pic_hashes(data: bytes) -> list[str]:
    """문서에 든 그림 파일(BinData)의 내용 지문 — 작업본을 만들 때 적어 두고(start_pics) 그 그림을 차례만으로 빼지 않게 한다."""
    import hashlib
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        return sorted({hashlib.sha1(z.read(n)).hexdigest() for n in z.namelist() if n.startswith("BinData/")})
    except Exception:
        return []


def same_section_dups(before: bytes, after: bytes) -> list[str]:
    """방금 넣은 그림 가운데 같은 그림(같은 파일 내용)이 이미 같은 절에 있던 것 — 「그림 6(「4-4 …」)」 꼴. 없으면 [].
    12-27 v4 1227 요청 7: 요청 2 가 4-4 절에 넣어 둔 선포식 사진을 다시 넣고, 겹친 것을 빼다 차례를 잘못 짚어 표지 그림까지 뺐다."""
    import hashlib
    try:
        zb, za = zipfile.ZipFile(io.BytesIO(before)), zipfile.ZipFile(io.BytesIO(after))
        doc = _Doc(after)
    except Exception:
        return []
    h = lambda z, n: hashlib.sha1(z.read(n)).hexdigest()
    old_ = {n for n in zb.namelist() if n.startswith("BinData/")}
    old_h: dict[str, str] = {}
    for n in old_:
        old_h.setdefault(h(zb, n), Path(n).stem)
    pairs = {Path(n).stem: old_h[h(za, n)] for n in za.namelist()
             if n.startswith("BinData/") and n not in old_ and h(za, n) in old_h}
    if not pairs:
        return []
    from zzaimy.app import webhwp_write as _ww_p
    k, at = 0, []                                            # (차례, 항목 이름, 절)
    for sn in doc.sec_names:
        x = doc.secs[sn]
        for m in re.finditer(r"<hp:pic\b.*?</hp:pic>", x, re.S):
            k += 1
            ref = re.search(r'binaryItemIDRef="([^"]+)"', m.group(0))
            if ref:
                at.append((k, ref.group(1), _ww_p.section_before(after, sn, m.start()) or "(장 밖)"))
    out = []
    for new_id, old_id in pairs.items():
        new_secs = {sec for _k, rid, sec in at if rid == new_id}
        for k_, rid, sec in at:
            if rid == old_id and sec in new_secs:
                out.append(f"그림 {k_}(「{sec[2:] if sec.startswith('절:') else sec}」)")
    return out


def dup_picture_note(before: bytes, after: bytes) -> str:
    """방금 넣은 그림과 바이트가 같은 그림이 문서에 이미 있으면 그 자리(절·그림 차례)를 알린다 — 12-25 v4 1225 요청 7: 요청 2 에서 넣은
    선포식 사진 두 장·배치도를 4-4 절에 다시 넣어 같은 그림이 두 번씩 남았다. 어느 자리를 남길지는 에이전트가 정한다."""
    import hashlib
    try:
        zb, za = zipfile.ZipFile(io.BytesIO(before)), zipfile.ZipFile(io.BytesIO(after))
    except Exception:
        return ""
    old_ = {n for n in zb.namelist() if n.startswith("BinData/")}
    h = lambda z, n: hashlib.sha1(z.read(n)).hexdigest()
    old_h: dict[str, str] = {}
    for n in old_:
        old_h.setdefault(h(zb, n), n)
    dup_ids = []                                              # 앞서 있던 같은 그림의 항목 이름(image4 꼴)
    for n in za.namelist():
        if n.startswith("BinData/") and n not in old_ and h(za, n) in old_h:
            dup_ids.append(Path(old_h[h(za, n)]).stem)
    if not dup_ids:
        return ""
    try:
        doc = _Doc(after)
    except Exception:
        return ""
    from zzaimy.app import webhwp_write as _ww_p
    k, where = 0, []
    for sn in doc.sec_names:
        x = doc.secs[sn]
        for m in re.finditer(r"<hp:pic\b.*?</hp:pic>", x, re.S):
            k += 1
            ref = re.search(r'binaryItemIDRef="([^"]+)"', m.group(0))
            if ref and ref.group(1) in dup_ids:
                sec_ = _ww_p.section_before(after, sn, m.start()) or "(장 밖)"
                where.append(f"그림 {k}(「{sec_[2:] if sec_.startswith('절:') else sec_}」)")
    if not where:
        return ""
    return (" [같은 그림이 문서에 이미 있다: " + ", ".join(where[:4]) + " — 한 그림은 한 자리에만 둔다. 이번 자리가 맞으면 앞 그림을 "
            "hwp_picture_remove {which: 그림 차례} 로 빼고, 앞 자리가 맞으면 방금 넣은 그림을 뺀다]")


def caption_note(images, captions) -> str:
    """사진 설명이 사진 파일 이름과 낱말 하나 겹치지 않으면 알린다 — 12-05 55차 G: 파일 「멘토링」「최종발표」 에 설명 「스마트폰 교실」
    「생신 잔치」 를 달았다(사진 내용과 다른 설명일 수 있다). 맞는지는 27B 가 판단한다."""
    ims = images if isinstance(images, list) else [images]
    caps = captions if isinstance(captions, list) else ([captions] if captions else [])
    bad = []
    for im, cap in zip(ims, caps):
        if re.fullmatch(r"\s*[a-z]+\s*:\s*\d+\s*", str(im or ""), re.I):
            continue                                     # 「file:15010」 같은 번호 짚기는 파일 이름이 아니다(62차 G: 「file:」 사진으로 알림)
        stem = re.sub(r"\.[A-Za-z0-9]+$", "", Path(str(im or "")).name)
        stem = re.sub(r"[_\-\d]+|시험|사진|이미지|image|img|photo", " ", stem, flags=re.I).strip()
        cap = str(cap or "")
        if len(re.sub(r"\s+", "", stem)) < 2 or not cap.strip():
            continue
        bg = lambda t: {t[i:i + 2] for i in range(len(t) - 1)}
        if not (bg(re.sub(r"\s+", "", stem)) & bg(re.sub(r"\s+", "", cap))):
            bad.append(f"「{stem}」 사진 → 설명 「{cap[:20]}」")
    if not bad:
        return ""
    return (" [사진 설명이 파일 이름과 다르다: " + ", ".join(bad[:4]) + " — 사진에 실제로 담긴 장면을 모르면 파일 이름에 맞는 설명으로 고치거나"
            " 담당자에게 어떤 장면인지 묻는다]")


def renumber_table_fields(data: bytes) -> tuple[bytes, int]:
    """표 칸 필드 이름의 번호(「표21:연번」)를 지금 표 번호로 — (새 바이트, 바꾼 필드 수). 작성방법 상자를 떼거나 표를 넣고 빼면 표 번호가
    밀리는데 필드 이름은 만들 때 번호로 남아, 에이전트가 「표12:성과지표」 를 보고 hwp_table_edit table 12(다른 절의 운영 사진 표)에
    성과 값을 넣었다(12-05 53차 D). 이름의 번호를 쓰는 코드는 없고(표\\d+: 꼴만 본다) 옛 이름은 resolve 가 열 이름으로 찾는다."""
    try:
        doc = _Doc(data)
        tabs = list_tables(doc)
    except EditError:
        return data, 0
    edits: dict[str, list] = {}
    for t in tabs:
        if t.get("outer"):
            continue
        seg = doc.secs[t["sec"]][t["s"]:t["e"]]
        if seg.count("<hp:tbl") != 1:
            continue
        if not any((m := re.match(r"표(\d+):", f)) and int(m.group(1)) != t["no"] for f in t.get("fields") or []):
            continue
        new = re.sub(r'(<hp:fieldBegin\b[^>]*\bname=")표\d+:', lambda m: f"{m.group(1)}표{t['no']}:", seg)
        if new != seg:
            edits.setdefault(t["sec"], []).append((t["s"], t["e"], new))
    if not edits:
        return data, 0
    n = 0
    for sec, es in edits.items():
        x = doc.secs[sec]
        for a, b, new in sorted(es, reverse=True):
            n += new.count('name="표')
            x = x[:a] + new + x[b:]
        doc.secs[sec] = x
    return doc.pack(), n


def apply(db, base: Path, fid: int, fn, *, user: str = "AURA", sid: int | None = None) -> str:
    """연산 하나를 파일에 — 고치기 전 판을 남기고, 점검을 통과할 때만 저장한다. 실패면 까닭 글(파일 그대로)."""
    f = webhwp.get(db, fid)
    if not f or not Path(f["path"]).exists():
        return "작업본 파일이 없다."
    if webhwp.read_only(db, fid):
        return "공통 양식은 고칠 수 없다 — 원본(공통 양식·지난 사업 문서)은 복사해 쓴다."
    from zzaimy.app import webhwp_coedit as ce
    # 아직 파일에 안 들어간 칸 글(칸 길로 쓴 절)부터 써 넣는다 — 그대로 고치면 뒤늦은 써 넣기가 그 칸을 옛 글로 다시 덮어 방금 넣은
    # 도식(그림)·표 고침이 사라졌다(12-26 v4 1226 요청 31: 18:34 절 글 → 18:35 조직도 → 써 넣기가 칸을 덮어 그림 없음)
    try:
        ce.commit_now(db, base, fid)
    except Exception:
        logging.getLogger("zzaimy.app.webhwp").exception("고치기 전 칸 글 써 넣기 실패(문서 %s)", fid)
    # 읽고 고쳐 저장하는 사이 다른 저장(칸 글 써 넣기·칸 밖 글 살리기·문서 틀 저장)이 끼면 이 저장이 그 판을 옛 판으로 덮는다 —
    # 다른 파일 저장 길과 같은 파일 잠금 안에서 읽기부터 저장까지(11-13 동시 편집 유실 조사에서 찾은 빈틈)
    from contextlib import ExitStack
    from zzaimy.app.step_timing import stage as _stage
    with ExitStack() as held:
        with _stage("편집 · 잠금 기다림"):              # 걸음 기록에 단계별 시간 — 칸 하나 고치기가 어디서 오래 걸리는지(12-10)
            held.enter_context(ce.file_lock(fid))
        return _apply_locked(db, base, fid, f, fn, user, sid, _stage)


def _apply_locked(db, base, fid, f, fn, user, sid, _stage) -> str:
    """apply 의 잠금 안쪽 — 읽기부터 저장까지."""
    data = Path(f["path"]).read_bytes()
    try:
        with _stage("편집 · 연산"):
            new, summary = fn(data)
    except EditError as e:
        return "바꾸지 않았다 — " + str(e)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as e:     # 도구 밖 연산(쓰기·서식)도 파일은 그대로
        return f"바꾸지 않았다 — 인자를 읽지 못했다({type(e).__name__}: {str(e)[:80]})"
    if new == data:
        return "바뀐 것이 없다."
    try:
        # 행을 늘리거나 긴 글을 채운 표가 쪽 아래로 넘치지 않게 — 다음 쪽으로 이어지는 표로(webhwp_write.split_tables, 11-15)
        from zzaimy.app import webhwp_write as _ww
        with _stage("편집 · 표 다듬기"):
            new, _flowed = _ww.split_tables(new)
            new, _renum = renumber_table_fields(new)          # 표 수가 바뀌었으면 표 칸 필드 이름 번호도 지금 번호로
        try:                                      # 이 대화 자료의 고유 낱말이 아직 작업본에 없으면 쓰는 때 바로 알린다(다시 읽기 후보만으로는 넘어갔다, 12-03 C·E)
            sid_t = sid
            if sid_t is not None and len(_text(" ".join(_Doc(new).secs.values()))) > 300:
                from zzaimy.app.attach_terms import attachment_terms_missing as _atm
                with _stage("편집 · 첨부 낱말"):
                    miss_t = _atm(db, sid_t, new)
                # 같은 목록을 걸음마다 되풀이하지 않는다 — 표 칸을 고칠 때마다 「작업 내역」「문서 쓰자」(첨부 논문 속 화면 글) 같은 낱말이
                # 붙어 판단을 흐렸다(12-07 캡스톤 21걸음 중 12번). 목록이 바뀌었을 때(새로 들어갔거나 빠졌을 때)만 다시 알린다
                key_t = (int(fid), tuple(miss_t[:8]))
                if miss_t and _TERMS_SAID.get(int(fid)) == key_t:
                    miss_t = []
                elif miss_t:
                    _TERMS_SAID[int(fid)] = key_t
                if miss_t:
                    summary = (summary or "") + (" [이 대화 자료에 있는데 아직 작업본에 없는 낱말: " + ", ".join(f"「{x}」" for x in miss_t[:8])
                                                 + " — 요청이 그 자료로 쓰라는 것이면 본문에 넣는다]")
        except Exception:
            pass
        try:                                      # 쪽 넘김용으로 나눈 긴 글 칸이 있으면 — 들여쓰기·간격이 저절로 든다고 알린다
            from zzaimy.app import webhwp_flow as _fl
            _z = zipfile.ZipFile(io.BytesIO(new))
            _h = _z.read("Contents/header.xml").decode("utf-8")
            if any(_fl.unflow_xml(_z.read(n_).decode("utf-8"), _h)[1] for n_ in _z.namelist() if _SEC.search(n_)):
                summary = (summary or "") + (" [긴 글 칸: 쪽 경계에서 이어지게 나눠 두었고 산문 문단은 첫 줄 들여쓰기·문단 간격이 저절로 들어간다 — "
                                             "공백으로 들여 쓰거나 글자 모양으로 따로 맞추지 않는다. 도구에는 한 칸으로 보인다]")
        except Exception:
            pass
        try:                                      # 항목 단계 글자(절 제목 > 1) > 가) > (1)) — AURA 양식만(app/level_ladder)
            from zzaimy.app import level_ladder as _ll
            new = _ll.apply(new)
        except Exception:
            pass
    except Exception:
        pass
    with _stage("편집 · 파일 점검"):
        probs = check_bytes(new)
    if probs:
        return "바꾸지 않았다 — 고친 파일이 점검을 통과하지 못했다: " + "; ".join(probs[:3])
    with _stage("편집 · 저장"):
        push_undo(db, base, fid)
        webhwp.save(db, base, fid, new, user=user)
    return summary


def remember(db, base: Path, fid: int) -> None:
    """열린 기안기에 명령을 넘기기 전 — 지금 파일을 판으로 남기고 되돌리기 목록에 올린다(hwp_undo 가 이 판으로 돌아간다)."""
    if not webhwp.get(db, fid):
        return
    push_undo(db, base, fid)


# 되돌리기 판과 함께 남기는 절 기록 — 절마다 AURA 가 쓴 문단 번호(written)·쓴 본문(body)·요지·모양. 파일만 앞 판으로 돌리고 이 기록을
# 그대로 두면 다음 고쳐 쓰기가 절의 표·문단을 제 것으로 못 알아봐(「표 0 → 6」) 표가 한 벌 더 생기고, 모델이 제자리 표를 중복으로 보고 지웠다
# (12-29 v4 1230 요청 10: 1.2 의 표 넷이 1.1 쪽으로 밀리고 「다음과 같음」 만 남음)
_UNDO_META = ("written", "body", "gist", "shape")


def push_undo(db, base: Path, fid: int) -> str:
    """고치기 직전 — 지금 파일을 판으로 남기고 되돌리기 목록에 올린다. 그때의 절 기록도 그 판에 묶어 둔다(hwp_undo 가 함께 되돌린다)."""
    snap = _snapshot(db, base, fid)
    m = webhwp.meta(db, fid)
    undo_ = [x for x in (m.get("aura_undo") or []) if Path(x).exists() and x != snap]
    m["aura_undo"] = (undo_ + [snap])[-UNDO_KEEP:]
    keep = m.get("aura_undo_meta") if isinstance(m.get("aura_undo_meta"), dict) else {}
    keep[snap] = {k: m.get(k) for k in _UNDO_META}
    m["aura_undo_meta"] = {k: v for k, v in keep.items() if k in m["aura_undo"]}
    db.set_setting(f"webhwp_meta:{int(fid)}", json.dumps(m, ensure_ascii=False))
    return snap


def undo(db, base: Path, fid: int, *, user: str = "AURA") -> str:
    """AURA 가 마지막으로 고치기 전 판으로 되돌린다(지금 것도 판으로 남는다)."""
    m = webhwp.meta(db, fid)
    stack = [x for x in (m.get("aura_undo") or []) if Path(x).exists()]
    if not stack:
        return "되돌릴 AURA 의 고침이 없다(문서함의 「앞 판」 에서 고른다)."
    prev = Path(stack.pop())
    _snapshot(db, base, fid)
    webhwp.save(db, base, fid, prev.read_bytes(), user=user)
    m = webhwp.meta(db, fid)
    m["aura_undo"] = stack
    keep = m.get("aura_undo_meta") if isinstance(m.get("aura_undo_meta"), dict) else {}
    rec = keep.get(str(prev))
    if isinstance(rec, dict):                       # 그 판을 남길 때의 절 기록으로 — 파일과 기록이 같은 때를 가리키게
        for k in _UNDO_META:
            if rec.get(k) is None:
                m.pop(k, None)
            else:
                m[k] = rec[k]
    else:                                           # 기록 없이 남긴 옛 판 — 지금 기록은 되돌린 파일과 맞지 않는다. 쓴 문단 번호는 파일에
        # 없는 것만 빼서(남은 번호는 그대로 맞다), 본문 기록은 지워 고쳐 쓰기가 작업본 글을 읽게 한다
        try:
            z_ = zipfile.ZipFile(io.BytesIO(prev.read_bytes()))
            have = {i_ for n_ in z_.namelist() if _SEC.search(n_) for i_ in re.findall(r'<hp:p id="(\d+)"', z_.read(n_).decode("utf-8"))}
            if isinstance(m.get("written"), dict):
                m["written"] = {f_: [x for x in (v or []) if str(x) in have] for f_, v in m["written"].items()}
        except Exception:
            m.pop("written", None)
        m.pop("body", None)
    m["aura_undo_meta"] = {k: v for k, v in keep.items() if k in stack}
    db.set_setting(f"webhwp_meta:{int(fid)}", json.dumps(m, ensure_ascii=False))
    return f"AURA 가 고치기 전({prev.stem.rsplit(' ', 1)[-1]})으로 되돌렸다."


# ── 열린 기안기에 명령(B) ──
# 허용 목록 — 기안기(13.82)에서 동작을 하나씩 돌려 결과 XML 로 확인한 것만(10-22). 단계는 편집 화면이 그대로 실행한다:
#   ["run", 이름] = ctrl.Run, ["exec", 이름, {항목: 값}] = CreateAction → CreateSet → GetDefault → SetItem → Execute,
#   ["text", 글] = InsertText, ["field", 이름, 고르기] = MoveToField.
# 파일 열기·저장·다른 이름·인쇄·끼워 넣기 파일·하이퍼링크·대화 상자(PopupDialog)는 없다. 되돌리기(Undo)는 API 로 듣지 않아 뺐다 —
# 되돌릴 때는 명령 전에 남긴 판을 쓴다(hwp_undo).
LIVE_ACTIONS: dict[str, dict] = {
    "page_setup": {"desc": "용지·방향·여백(mm)", "params": ["paper", "orientation", "margin", "margins_mm"]},
    "page_number": {"desc": "쪽 번호 위치·꼴", "params": ["position", "format", "dash"]},
    "header": {"desc": "머리말 글", "params": ["text"]},
    "footer": {"desc": "꼬리말 글", "params": ["text"]},
    "footnote": {"desc": "커서 자리(field 끝)에 각주", "params": ["field", "text"]},
    "insert_text": {"desc": "커서 자리(field)에 글 넣기", "params": ["field", "text"]},
    "page_break": {"desc": "커서 자리(field)에서 쪽 나누기", "params": ["field"]},
    "bold": {"desc": "필드 글 굵게(다시 하면 끔)", "params": ["field"]},
    "italic": {"desc": "필드 글 기울임", "params": ["field"]},
    "underline": {"desc": "필드 글 밑줄", "params": ["field"]},
    "text_color": {"desc": "필드 글 색(빨강·파랑·검정)", "params": ["field", "color"]},
    "char_shape": {"desc": "필드 글 글꼴·크기(pt)", "params": ["field", "font", "pt"]},
    "paragraph": {"desc": "필드 문단 정렬·줄 간격·왼쪽 여백(mm)", "params": ["field", "align", "line_spacing", "left_mm"]},
    "indent": {"desc": "필드 문단 들여쓰기 한 단계", "params": ["field"]},
    "table_create": {"desc": "필드 자리 뒤에 행×열 표", "params": ["field", "rows", "cols"]},
    "table_row": {"desc": "필드가 든 칸 위·아래에 행 넣기 / 그 행 지우기", "params": ["field", "where"]},
    "table_col": {"desc": "필드가 든 칸 왼쪽·오른쪽에 열 넣기 / 그 열 지우기", "params": ["field", "where"]},
    "table_append_row": {"desc": "필드가 든 표 끝에 행 더하기", "params": ["field"]},
    "table_merge": {"desc": "필드가 든 칸부터 오른쪽 right 칸·아래 down 칸까지 합치기", "params": ["field", "right", "down"]},
    "table_split": {"desc": "필드가 든 칸을 rows×cols 로 나누기", "params": ["field", "rows", "cols"]},
    "table_distribute": {"desc": "필드가 든 표의 칸 폭·높이 고르게", "params": ["field", "what"]},
    "cell_fill": {"desc": "필드가 든 칸 음영 색", "params": ["field", "color"]},
}
_PRIMS = {"run": {"CharShapeBold", "CharShapeItalic", "CharShapeUnderline", "CharShapeTextColorRed", "CharShapeTextColorBlue",
                  "CharShapeTextColorBlack", "ParagraphShapeIncreaseLeftMargin", "BreakPage", "TableInsertUpperRow", "TableInsertLowerRow",
                  "TableInsertLeftColumn", "TableInsertRightColumn", "TableDeleteRow", "TableDeleteColumn", "TableAppendRow",
                  "TableCellBlock", "TableCellBlockExtend", "TableRightCell", "TableLowerCell", "TableMergeCell",
                  "TableDistributeCellWidth", "TableDistributeCellHeight", "MoveLineEnd", "MoveLineBegin", "MoveSelLineBegin",
                  "MoveSelLineEnd", "InsertFootnote", "CloseEx", "Cancel"},
          "exec": {"PageSetup", "PageNumPos", "HeaderFooter", "InsertText", "CharShape", "ParagraphShape", "TableCreate",
                   "TableSplitCell", "CellBorderFill"}}
_PN_DRAW = {"TOP_LEFT": 1, "TOP_CENTER": 2, "TOP_RIGHT": 3, "BOTTOM_LEFT": 4, "BOTTOM_CENTER": 5, "BOTTOM_RIGHT": 6,
            "OUTSIDE_TOP": 7, "OUTSIDE_BOTTOM": 8, "INSIDE_TOP": 9, "INSIDE_BOTTOM": 10}
_PN_FMT = {"DIGIT": 0, "CIRCLED_DIGIT": 1, "ROMAN_CAPITAL": 2, "ROMAN_SMALL": 3, "LATIN_CAPITAL": 4, "LATIN_SMALL": 5}
_ALIGN_TYPE = {"JUSTIFY": 0, "LEFT": 1, "RIGHT": 2, "CENTER": 3, "DISTRIBUTE": 4}


def _bgr(color: str) -> int:
    """#RRGGBB → 기안기 색 값(0xBBGGRR)."""
    c = _color(color)
    if not re.fullmatch(r"#[0-9A-F]{6}", c):
        c = "#E5E5E5"
    r, g, b = int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)
    return (b << 16) | (g << 8) | r


def live_steps(action: str, p: dict) -> list[list]:
    """허용 동작 + 인자 → 편집 화면이 실행할 단계. 모르는 동작·인자는 EditError."""
    if action not in LIVE_ACTIONS:
        raise EditError(f"기안기에서 쓸 수 있는 동작이 아니다 — {', '.join(LIVE_ACTIONS)}.")
    p = {k: v for k, v in (p or {}).items() if k in LIVE_ACTIONS[action]["params"]}
    field = str(p.get("field") or "")
    at = [["field", field, False]] if field else []
    sel = [["field", field, True]] if field else []
    num = lambda k, d, lo, hi: max(lo, min(hi, int(float(p.get(k) if p.get(k) not in (None, "") else d))))
    try:
        if action == "page_setup":
            items = {}
            if p.get("paper"):
                key = next((k for k in PAPERS if k.lower() == str(p["paper"]).lower()), None)
                if not key:
                    raise EditError(f"용지는 {', '.join(PAPERS)} 가운데 하나다.")
                items["PageDef.PaperWidth"], items["PageDef.PaperHeight"] = hu(PAPERS[key][0]), hu(PAPERS[key][1])
            if p.get("orientation"):
                items["PageDef.Landscape"] = 1 if str(p["orientation"]) in ("가로", "landscape") else 0
            mm = dict(MARGIN_PRESETS.get(str(p.get("margin") or ""), {}))
            mm.update({k: float(v) for k, v in (p.get("margins_mm") or {}).items() if k in _MARGIN_KEYS and v not in (None, "")})
            names = {"top": "TopMargin", "bottom": "BottomMargin", "left": "LeftMargin", "right": "RightMargin",
                     "header": "HeaderLen", "footer": "FooterLen", "gutter": "GutterLen"}
            for k, v in mm.items():
                if not 0 <= v <= 100:
                    raise EditError("여백은 0~100mm 다.")
                items[f"PageDef.{names[k]}"] = hu(v)
            if not items:
                raise EditError("바꿀 것(paper·orientation·margin·margins_mm)을 준다.")
            return [["exec", "PageSetup", items]]
        if action == "page_number":
            pos = PAGE_NUM_POS.get(str(p.get("position") or "아래 가운데"))
            fmt = PAGE_NUM_FMT.get(str(p.get("format") or "1"))
            if not pos or fmt not in _PN_FMT:
                raise EditError("position·format 이 허용 값이 아니다.")
            items = {"DrawPos": _PN_DRAW[pos], "NumberFormat": _PN_FMT[fmt]}
            if p.get("dash"):
                items["SideChar"] = 0x2D
            return [["exec", "PageNumPos", items]]
        if action in ("header", "footer"):
            text = str(p.get("text") or "").strip()[:200]
            if not text:
                raise EditError("text 가 비었다.")
            return [["exec", "HeaderFooter", {"HeaderFooterCtrlType": 0 if action == "header" else 1, "Type": 0}],
                    ["text", text], ["run", "CloseEx"]]
        if action == "footnote":
            text = str(p.get("text") or "").strip()[:500]
            if not text or not field:
                raise EditError("field 와 text 를 준다.")
            return [["field", field, False], ["run", "MoveLineEnd"], ["run", "InsertFootnote"], ["text", text], ["run", "CloseEx"]]
        if action == "insert_text":
            text = str(p.get("text") or "")[:2000]
            if not text or not field:
                raise EditError("field 와 text 를 준다.")
            return at + [["text", text]]
        if action == "page_break":
            return at + [["run", "BreakPage"]]
        if action in ("bold", "italic", "underline"):
            return sel + [["run", {"bold": "CharShapeBold", "italic": "CharShapeItalic", "underline": "CharShapeUnderline"}[action]], ["run", "Cancel"]]
        if action == "text_color":
            name = {"빨강": "Red", "파랑": "Blue", "검정": "Black"}.get(str(p.get("color") or ""), "")
            if not name:
                raise EditError("color 는 빨강|파랑|검정 이다.")
            return sel + [["run", f"CharShapeTextColor{name}"], ["run", "Cancel"]]
        if action == "char_shape":
            items = {}
            if p.get("pt") not in (None, ""):
                items["Height"] = int(round(max(4.0, min(72.0, float(p["pt"]))) * 100))
            if p.get("font"):
                items["FaceNameHangul"], items["FontTypeHangul"] = str(p["font"])[:40], 1
            if not items:
                raise EditError("font·pt 가운데 하나를 준다.")
            return sel + [["exec", "CharShape", items], ["run", "Cancel"]]
        if action == "paragraph":
            items = {}
            if p.get("align"):
                al = ALIGNS.get(str(p["align"]))
                if al not in _ALIGN_TYPE:
                    raise EditError("align 은 가운데|왼쪽|오른쪽|양쪽|배분 이다.")
                items["AlignType"] = _ALIGN_TYPE[al]
            if p.get("line_spacing") not in (None, ""):
                items["LineSpacing"] = num("line_spacing", 160, 50, 500)
            if p.get("left_mm") not in (None, ""):
                items["LeftMargin"] = hu(max(0.0, min(100.0, float(p["left_mm"]))))
            if not items:
                raise EditError("align·line_spacing·left_mm 가운데 하나를 준다.")
            return at + [["exec", "ParagraphShape", items]]
        if action == "indent":
            return at + [["run", "ParagraphShapeIncreaseLeftMargin"]]
        if not field:
            raise EditError("표 동작은 field(그 표 칸의 필드)를 준다.")
        if action == "table_create":
            return at + [["run", "MoveLineEnd"], ["exec", "TableCreate", {"Rows": num("rows", 2, 1, 100), "Cols": num("cols", 2, 1, 30)}]]
        if action == "table_row":
            w = str(p.get("where") or "아래")
            run = {"위": "TableInsertUpperRow", "아래": "TableInsertLowerRow", "지우기": "TableDeleteRow"}.get(w)
            if not run:
                raise EditError("where 는 위|아래|지우기 다.")
            return at + [["run", run]]
        if action == "table_col":
            w = str(p.get("where") or "오른쪽")
            run = {"왼쪽": "TableInsertLeftColumn", "오른쪽": "TableInsertRightColumn", "지우기": "TableDeleteColumn"}.get(w)
            if not run:
                raise EditError("where 는 왼쪽|오른쪽|지우기 다.")
            return at + [["run", run]]
        if action == "table_append_row":
            return at + [["run", "TableAppendRow"]]
        if action == "table_merge":
            right, down = num("right", 0, 0, 30), num("down", 0, 0, 100)
            if not right and not down:
                raise EditError("right·down 가운데 하나는 1 이상.")
            return at + [["run", "TableCellBlock"], ["run", "TableCellBlockExtend"]] + [["run", "TableRightCell"]] * right \
                + [["run", "TableLowerCell"]] * down + [["run", "TableMergeCell"], ["run", "Cancel"]]
        if action == "table_split":
            return at + [["exec", "TableSplitCell", {"Rows": num("rows", 1, 1, 20), "Cols": num("cols", 2, 1, 20)}]]
        if action == "table_distribute":
            w = str(p.get("what") or "폭")
            return at + [["run", "TableDistributeCellHeight" if w == "높이" else "TableDistributeCellWidth"]]
        if action == "cell_fill":
            return at + [["exec", "CellBorderFill", {"FillAttr.Type": 1, "FillAttr.WinBrushFaceColor": _bgr(str(p.get("color") or "회색")),
                                                     "FillAttr.WinBrushHatchColor": 0, "FillAttr.WinBrushFaceStyle": -1}]]
    except (TypeError, ValueError):
        raise EditError("숫자 인자가 숫자가 아니다.")
    raise EditError("알 수 없는 동작.")


def steps_allowed(steps: list, runner: int = 1) -> bool:
    """단계가 모두 허용 원소인가 — 편집 화면에 넘기기 전 마지막 관문(명령 줄에 직접 쓴 것도 여기서 막는다).
    runner 1 = 편집 화면(hwp_edit.html)에 든 예전 실행기(run·exec·text·field 와 _PRIMS 만), 2 = static/webhwp-agent-runner.js(webhwp_native 허용 목록)."""
    if runner >= 2:
        return _nat.steps_ok(steps)
    for st in steps or []:
        if not isinstance(st, list) or not st:
            return False
        k = st[0]
        if k in ("run", "exec") and (len(st) < 2 or st[1] not in _PRIMS[k]):
            return False
        if k == "exec" and (len(st) < 3 or not isinstance(st[2], dict)):
            return False
        if k not in ("run", "exec", "text", "field"):
            return False
    return True


CMD_TTL = 600            # 명령은 10분 안에 열린 기안기가 가져가지 않으면 버린다
SEEN_TTL = 8             # 편집 화면이 이 초 안에 명령 줄을 물었으면 「열려 있음」
MAX_IMAGE = 8 * 1024 * 1024   # 기안기 명령으로 넣는 그림 하나(기안기 도움말: 큰 그림은 브라우저에서 늦거나 실패)
MAX_DATA = 20000         # 편집 화면이 돌려주는 읽기 결과(글자 수)
ASSET_DIR = ".aura_cmd"  # 명령에 붙은 그림을 잠시 두는 곳(데이터 폴더 아래) — 실행기가 /hwp/{id}/cmd/{cid}/asset 으로 받아 간다


_Q_LOCKS: dict[int, "threading.RLock"] = {}
_Q_GUARD = __import__("threading").Lock()


def _qlock(fid: int):
    """명령 줄(webhwp_cmd:<id>) 읽고 고쳐 쓰기를 한 번에 하나씩 — 에이전트가 넣는 동안 편집 화면이 같은 줄을 읽고 다시 쓰면
    방금 넣은 명령이 덮여 사라졌다(병렬 시험에서 드러남). 운영 앱은 한 프로세스라 프로세스 안 잠금으로 막는다."""
    import threading
    with _Q_GUARD:
        return _Q_LOCKS.setdefault(int(fid), threading.RLock())


def _queued(fn):
    import functools

    @functools.wraps(fn)
    def run(db, fid, *a, **k):
        with _qlock(fid):
            return fn(db, fid, *a, **k)
    return run


def _cmds(db, fid: int) -> dict:
    try:
        v = json.loads(db.get_setting(f"webhwp_cmd:{int(fid)}", "{}") or "{}")
    except ValueError:
        v = {}
    v.setdefault("seq", 0)
    v.setdefault("items", [])
    return v


def _put_cmds(db, fid: int, v: dict) -> None:
    now = time.time()
    v["items"] = [c for c in v["items"] if now - float(c.get("at") or 0) < CMD_TTL * 3][-50:]
    db.set_setting(f"webhwp_cmd:{int(fid)}", json.dumps(v, ensure_ascii=False))


def _asset_path(base: Path, fid: int, cid: int) -> Path:
    return Path(base) / ASSET_DIR / f"{int(fid)}-{int(cid)}.bin"


def _sweep_assets(base: Path) -> None:
    d = Path(base) / ASSET_DIR
    if not d.is_dir():
        return
    now = time.time()
    for p in d.glob("*.bin"):
        try:
            if now - p.stat().st_mtime > CMD_TTL * 3:
                p.unlink()
        except OSError:
            pass


def _resolve_step_fields(db, fid: int, steps: list) -> list:
    """편집 화면 단계의 필드 이름을 작업본의 실제 이름으로 — 「2. 코드 설명」 처럼 접두사(절:)를 빼고 쓴 이름은 파일 도구는 받는데
    편집 화면은 「필드를 찾지 못했습니다」 로 실패해 같은 글을 네 번 다시 보냈다(11-28). 하나로 맞지 않으면 그대로 둔다(화면이 알린다)."""
    if not any(isinstance(st, (list, tuple)) and st and st[0] == "field" for st in steps or []):
        return steps
    try:
        from zzaimy.app import webhwp
        f = webhwp.get(db, fid)
        doc = _Doc(Path(f["path"]).read_bytes()) if f else None
    except Exception:
        return steps
    if doc is None:
        return steps
    out = []
    for st in steps:
        if isinstance(st, (list, tuple)) and st and st[0] == "field" and len(st) > 1:
            try:
                st = [st[0], _resolve_field(doc, str(st[1])), *st[2:]]
            except EditError:
                pass
        out.append(st)
    return out


@_queued
def push(db, fid: int, action: str, params: dict, by: str = "AURA", *, steps: list | None = None, label: str = "",
         runner: int = 1, owner: str = "", asset: bytes | None = None, base: Path | None = None) -> dict:
    """명령 줄에 넣는다 — {id, action, params, steps, by, at, status:new}. 허용 목록 밖이면 EditError.
    steps 를 주면(기안기 기본 동작 — webhwp_native) 그대로, 없으면 LIVE_ACTIONS 로 만든다. owner 는 그 사람의 편집 화면이 열려 있으면
    그 화면이 먼저 가져가게(여럿이 같이 열었을 때 남의 화면에서 AURA 명령이 돌지 않게). asset 은 그림 바이트(실행기가 받아 간다)."""
    if steps is None:
        steps = live_steps(action, params)
        label = label or LIVE_ACTIONS[action]["desc"]
    if not steps_allowed(steps, runner):
        raise EditError("허용 목록 밖의 단계가 있다.")
    steps = _resolve_step_fields(db, fid, steps)
    v = _cmds(db, fid)
    v["seq"] += 1
    c = {"id": v["seq"], "action": action, "label": label or action, "params": params or {}, "steps": steps,
         "by": by, "at": time.time(), "status": "new", "runner": int(runner)}
    if owner:
        c["for"] = owner
    if asset is not None:
        if base is None or len(asset) > MAX_IMAGE:
            raise EditError("그림이 너무 크다(8MB 까지).")
        _sweep_assets(base)
        p = _asset_path(base, fid, c["id"])
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(asset)
        c["asset"] = True
    v["items"].append(c)
    _put_cmds(db, fid, v)
    return c


def _seen_runners(db, fid: int) -> dict:
    try:
        v = json.loads(db.get_setting(f"webhwp_cmd_r2:{int(fid)}", "{}") or "{}")
    except ValueError:
        v = {}
    now = time.time()
    return {u: float(t) for u, t in v.items() if now - float(t or 0) < SEEN_TTL}


@_queued
def take(db, fid: int, user: str, runner: int = 1) -> list[dict]:
    """편집 화면이 가져갈 새 명령 — 가져간 것은 running 으로(두 창이 같은 명령을 두 번 하지 않게). 묻는 시각도 남긴다.
    새 실행기(runner 2)가 하나라도 살아 있으면 예전 실행기에는 주지 않는다(한 명령을 한 실행기만). 명령에 owner(for)가 있고
    그 사람의 새 실행기가 살아 있으면 그 사람 화면만 가져간다."""
    db.set_setting(f"webhwp_cmd_seen:{int(fid)}", json.dumps({"at": time.time(), "user": user}))
    alive = _seen_runners(db, fid)
    if runner >= 2:
        alive[user] = time.time()
        db.set_setting(f"webhwp_cmd_r2:{int(fid)}", json.dumps(alive))
    elif alive:
        return []
    v = _cmds(db, fid)
    now = time.time()
    out = []
    for c in v["items"]:
        if c["status"] == "new" and now - float(c["at"]) > CMD_TTL:
            c["status"], c["result"] = "error", "기한(10분)이 지나 버렸다"
            continue
        need = int(c.get("runner") or 1)               # 명령을 만든 갈래의 관문으로 다시 본다(예전 명령은 예전 관문)
        if c["status"] != "new" or need > runner or not steps_allowed(c.get("steps"), need):
            continue
        if c.get("for") and c["for"] != user and c["for"] in alive:
            continue
        c["status"], c["taken_by"], c["taken"] = "running", user, now
        item = {k: c[k] for k in ("id", "action", "label", "steps", "by") if k in c}
        if c.get("asset"):
            item["asset"] = True
        if _nat.read_only(c.get("steps")):
            item["readonly"] = True                # 읽기만 — 편집 화면은 구조 잠금·저장 없이
        out.append(item)
    if out or v["items"]:
        _put_cmds(db, fid, v)
    return out


@_queued
def report(db, fid: int, cid: int, ok: bool, message: str, data=None) -> bool:
    v = _cmds(db, fid)
    for c in v["items"]:
        if int(c["id"]) == int(cid) and c["status"] == "running":
            c["status"], c["result"], c["done"] = ("done" if ok else "error"), str(message or "")[:300], time.time()
            if data is not None:
                try:
                    raw = json.dumps(data, ensure_ascii=False)
                except (TypeError, ValueError):
                    raw = "null"
                c["data"] = json.loads(raw) if len(raw) <= MAX_DATA else {"_cut": raw[:MAX_DATA]}
            _put_cmds(db, fid, v)
            return True
    return False


@_queued
def drop(db, fid: int, cid: int, message: str) -> None:
    """가져가지 않은 명령을 버린다(읽기 명령인데 기안기가 닫혀 있을 때 등)."""
    v = _cmds(db, fid)
    for c in v["items"]:
        if int(c["id"]) == int(cid) and c["status"] in ("new", "running"):
            c["status"], c["result"] = "error", str(message)[:300]
            _put_cmds(db, fid, v)
            return


def asset(db, base: Path, fid: int, cid: int) -> Path | None:
    """실행 중인 명령의 그림 — 그 명령이 그림을 달고 있고 아직 끝나지 않았을 때만."""
    c = status(db, fid, cid)
    if not c or not c.get("asset") or c.get("status") not in ("new", "running"):
        return None
    p = _asset_path(base, fid, cid)
    return p if p.is_file() else None


def status(db, fid: int, cid: int) -> dict:
    return next((c for c in _cmds(db, fid)["items"] if int(c["id"]) == int(cid)), {})


def editor_open(db, fid: int, runner: int = 1) -> bool:
    if runner >= 2:
        return bool(_seen_runners(db, fid))
    try:
        s = json.loads(db.get_setting(f"webhwp_cmd_seen:{int(fid)}", "{}") or "{}")
    except ValueError:
        return False
    return time.time() - float(s.get("at") or 0) < SEEN_TTL


def lease_block(db, fid: int, field: str, owner: str) -> str:
    """공동 편집 임대(webhwp_coedit)를 지킨다 — 그 칸(필드가 없으면 문서 구조 잠금)을 다른 사람이 쥐고 있으면 그 사람, 아니면 ''.
    AURA 와 이 대화의 담당자가 쥔 것은 막지 않는다. 공동 편집 모듈이 없으면 막지 않는다."""
    try:
        from zzaimy.app import webhwp_coedit as ce
    except ImportError:
        return ""
    try:
        who = ce.holder(db, fid, field if field else ce.STRUCT)
    except Exception:                               # 표가 아직 없는 등 — 임대를 읽지 못하면 막지 않는다(파일 쪽 관문이 따로 있다)
        return ""
    return "" if who in ("", getattr(ce, "AGENT", "AURA"), owner) else who


_STYLE = re.compile(r'<hh:style\b([^>]*)/?>')


def styles(data: bytes) -> list[dict]:
    """작업본 header 의 스타일 목록(header 차례 그대로) — 기안기의 스타일 단축(StyleShortcut1~10)이 이 차례를 따른다."""
    doc = _Doc(data)
    out = []
    for m in _STYLE.finditer(doc.hdr.xml):
        at = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
        out.append({"id": at.get("id", ""), "name": at.get("name", ""), "eng": at.get("engName", ""),
                    "type": "글자" if at.get("type") == "CHAR" else "문단"})
    return out


def styles_text(data: bytes) -> str:
    st = styles(data)
    if not st:
        return "스타일 목록이 없다."
    return "\n".join(f"{i}. {s['name']}({s['type']})" + (f" — hwp_action StyleShortcut{i}" if i <= 10 else "")
                      for i, s in enumerate(st, 1))


def _ps_native(a: dict):
    """hwp_page_setup 인자 → PageSetup 기안기 동작(편집 화면이 열려 있을 때)."""
    p: dict = {}
    if a.get("paper"):
        p["paper"] = a["paper"]
    if a.get("orientation"):
        p["Landscape"] = str(a["orientation"]) in ("가로", "landscape")
    names = {"top": "TopMargin", "bottom": "BottomMargin", "left": "LeftMargin", "right": "RightMargin",
             "header": "HeaderLen", "footer": "FooterLen", "gutter": "GutterLen"}
    mm = dict(MARGIN_PRESETS.get(str(a.get("margin") or ""), {}))
    if a.get("margin") and not mm:
        raise EditError("margin 은 보통|좁게|넓게 다.")
    mm.update({k: v for k, v in (a.get("margins_mm") or {}).items() if k in names and v not in (None, "")})
    for k, v in mm.items():
        p[names[k]] = v
    if a.get("gutter_type"):
        g = {"왼쪽": "왼쪽", "맞쪽": "맞쪽", "위쪽": "위쪽", "LEFT_ONLY": "왼쪽", "LEFT_RIGHT": "맞쪽", "TOP_BOTTOM": "위쪽"}.get(str(a["gutter_type"]))
        if not g:
            raise EditError("gutter_type 은 왼쪽|맞쪽|위쪽 이다.")
        p["GutterType"] = g
    if not p:
        raise EditError("바꿀 것이 없다.")
    return "PageSetup", p, None


def _pn_native(a: dict):
    """hwp_page_number 인자 → PageNumPos(시작 번호를 주면 파일 도구로 — NewNumber 는 쪽 자리가 필요해 따로)."""
    if a.get("start") not in (None, ""):
        raise EditError("시작 번호는 파일 도구로.")
    pos = str(a.get("position") or "아래 가운데")
    fmt = str(a.get("format") or "1")
    p = {"DrawPos": pos, "NumberFormat": fmt}
    if a.get("dash"):
        p["SideChar"] = True
    return "PageNumPos", p, None


def _hf_native(a: dict):
    """hwp_header_footer 인자 → HeaderFooter(머리말·꼬리말 가운데 하나, 글이 있을 때만 — 빼기·정렬은 파일 도구로)."""
    keys = [k for k in ("header", "footer") if a.get(k) not in (None, "")]
    if len(keys) != 1 or a.get("align"):
        raise EditError("하나만, 정렬 없이.")
    k = keys[0]
    return "HeaderFooter", {"HeaderFooterCtrlType": "머리말" if k == "header" else "꼬리말", "Type": "양쪽", "text": str(a[k])}, None


# 기안기가 열려 있으면 파일 대신 기안기 동작으로 하는 파일 도구 — 기안기 창이 하는 일과 똑같이(편집 용지·쪽 번호·머리말)
_NATIVE_FIRST = {"hwp_page_setup": _ps_native, "hwp_page_number": _pn_native, "hwp_header_footer": _hf_native}


# ── 에이전트 도구 ──
# 이름·설명·인자 꼴을 한 곳에 — main.py 는 이 목록을 그대로 doc_agent.Tool 로 잇는다(tests/test_agent_docs 가 문서 표와 맞춰 본다)
_AT = ("at: {field: 절 필드 이름, where: start(절 맨 앞)|end(절 끝)} 또는 {after_text: 이 글이 든 문단 뒤} 또는 {table: 표 번호, where: before|after|replace(그림 넣기만 — "
       "그 표를 빼고 그 자리에. 이 부분의 서식 표가 여럿이면 table: [4, 5] 로 한 번에 모두 빼고 첫 표 자리에)} 또는 {table: 표 번호, cell: [행, 열]}(그림 넣기만 — 그 칸 안에, 「사진 | 설명」 표처럼) 또는 비우면 문서 끝")
# ── 라벨 칸 옆에 값 넣기(11-12) ──
# 신청서·현황표의 값 칸(「대 학 명 | (빈 칸)」「성 명 | 」「URL | http://www.」)에는 누름틀이 없는 서식이 많다 — hwp_fill 이 이름으로 필드를 못 찾아
# 담당자가 준 학교명·책임자 이름·연락처를 비워 둔 채 「채웠다」 고 했다(특성화 서식 시범, 11-12). 이름의 끝 낱말을 라벨 칸 글과 맞추고
# 앞 낱말(「예비사업/총괄책임자 성명」 의 예비사업·총괄책임자)은 같은 행 왼쪽 칸(합친 칸 포함)에서 찾아 행을 가린 뒤, 라벨 바로 오른쪽 칸에 넣는다.
# 오른쪽 칸이 비었거나 서식 예시 글자(「(우편번호)」「http://www.」「○○○」「000」)일 때만 — 다른 라벨·이미 쓴 값은 덮지 않는다.
_LAB_SP = re.compile(r"[\s‧·∙・:：]")
_HINT_CELL = re.compile(r"^(?:\(?\s*우편번호\s*\)?|https?://(?:www\.?)?|\(\s*\)|-|[○◯OＯ0\s.,()~∼-]{2,}|\(?\s*인\s*\)?)$", re.I)


def _cell_shown(xml: str, n: int) -> str:
    """상태에 보일 칸 글 — 빈 칸은 「(빈 칸)」, 서식 예시 글자만 든 칸(「http://www.」「(우편번호)」「○○○」「예) …」)도 빈 칸이라고 밝힌다.
    예시 글자를 값으로 보이면 에이전트가 이미 채운 칸으로 알고 넘어간다(12-27 특성화 v4 요청 3: 신청서 URL 칸이 「http://www.」 로 남음)."""
    t = _shown(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", xml, flags=re.S))
    if not t:
        return "(빈 칸)"
    s_ = t.strip()
    if s_ != "-" and (_HINT_CELL.match(s_) or re.search(r"[○◯]{2,}", s_) or re.match(r"^\s*예\s*\)", s_)):
        return f"(빈 칸 · 서식 예시 「{s_[:n]}」)"
    return t[:n]


def _hint_cell(t: str) -> bool:
    """서식 예시 글자만 든 칸 — 덮어써도 되는 자리(「OO대학교」「예) 수도권」「(우편번호)」「http://www.」「000명」)."""
    t = (t or "").strip()
    return bool(_HINT_CELL.match(t) or re.search(r"[○◯OＯ]{2,}|0{3,}", t) or re.match(r"^\s*예\s*\)", t))


def _lab(s: str) -> str:
    return _LAB_SP.sub("", str(s or "")).lower()


def _label_tables(doc: _Doc):
    """모든 표(안에 표가 든 바깥 표 포함) — (구역, 시작, 끝, 안쪽 표를 표시로 가린 XML, 가린 조각들). 차례대로."""
    out = []
    for n in doc.sec_names:
        x = doc.secs[n]
        spans = wf._all_tables(x)
        for s0, e0 in spans:
            inner = [(s1, e1) for s1, e1 in spans if s0 < s1 and e1 <= e0]
            inner = [(s1, e1) for s1, e1 in inner if not any(s2 < s1 and e1 <= e2 for s2, e2 in inner)]     # 바로 안쪽 것만
            seg, pieces, pos, parts = x[s0:e0], [], 0, []
            for s1, e1 in inner:
                parts.append(seg[pos:s1 - s0])
                parts.append(f"\x00T{len(pieces)}\x00")
                pieces.append(seg[s1 - s0:e1 - s0])
                pos = e1 - s0
            parts.append(seg[pos:])
            out.append((n, s0, e0, "".join(parts), pieces))
    return out


def fill_labels(data: bytes, values: dict) -> tuple[bytes, dict, dict]:
    """{이름: 값} → (새 바이트, {이름: 넣은 자리 설명}, {이름: 못 넣은 까닭}). 표 칸 라벨로 자리를 찾는다(값 하나씩 — 넣을 때마다 다시 본다)."""
    doc = _Doc(data)
    done, why = {}, {}
    used: list[int] = []                                     # 이번 요청에서 값을 넣은 표 — 같은 라벨이 여럿이면 그 표를 먼저
    for name, val in values.items():
        mk = re.search(r"#(\d+)\s*$", str(name))              # 「성 명#2」 = 둘째 「성 명」(필드 이름 꼴)
        nth = int(mk.group(1)) if mk else None
        base_name = str(name)[:mk.start()] if mk else str(name)
        toks = [_lab(x) for x in re.split(r"[/>|]|\s{1,}", base_name) if _lab(x)]
        if not toks:
            continue
        last, ctx_need, whole = toks[-1], toks[:-1], _lab(base_name)
        best = []
        for k, (n, s0, e0, masked, pieces) in enumerate(_label_tables(doc)):
            try:
                tb = _Table(masked)
            except Exception:
                continue
            for cell in tb.cells:
                txt = _lab(_text(cell["xml"]))
                if not txt or len(txt) > 40:
                    continue
                if not (txt in (whole, last) or (txt.endswith(last) and len(txt) - len(last) <= 20)):
                    continue
                left = "".join(_lab(_text((tb.covering(cell["r"], c) or {}).get("xml", ""))) for c in range(cell["c"]))
                up = "".join(_lab(_text((tb.covering(r, cell["c"]) or {}).get("xml", ""))) for r in range(cell["r"]))
                if not all(t in txt + left or t in up for t in ctx_need):
                    continue
                best.append((0 if txt in (whole, last) else len(txt) - len(last), k, cell["r"], cell["c"], cell["cs"]))
        if not best:
            why[name] = "표에서 이 라벨 칸을 찾지 못함"
            continue
        best.sort(key=lambda x: x[0])
        top = [b for b in best if b[0] == best[0][0]]
        if nth is not None and nth > len(top):
            # 「인건비#2」 인데 그 라벨이 한 곳뿐 — 첫째 칸에 넣으면 앞서 넣은 값을 덮는다(30차 A 짧게: 비율을 「인건비#2」 로 넣어
            # 집행액 칸이 21.3 으로 바뀜). 차례가 없으면 넣지 않는다
            why[name] = (f"「{base_name.strip()}」 라벨 칸은 {len(top)}곳뿐이라 {nth}번째가 없다 — 같은 행의 다른 열이면 "
                         "hwp_table_edit set_cells 로 그 열에 넣는다")
            continue
        if len(top) > 1 and used:
            near = [b for b in top if b[1] in used]
            top = near or top
        if len(top) > 1:
            top.sort(key=lambda b: (b[1], b[2], b[3]))       # 문서 차례
            if nth is None and top[0][1] in used:
                nth = 1                                       # 같은 표에서 이름표 없이 처음 부르면 첫째
            if nth is None or nth > len(top):
                why[name] = f"같은 라벨 칸이 {len(top)}곳 — 앞 낱말(「총괄책임자 성명」)이나 차례(「성 명#2」)로 가려 준다"
                continue
            top = [top[nth - 1]]
        _, k, r, c, cs = top[0]
        n, s0, e0, masked, pieces = _label_tables(doc)[k]
        tb = _Table(masked)
        rc = c + cs
        tgt = tb.covering(r, rc) if rc < tb.nc else None
        if not tgt:
            why[name] = "라벨 칸 오른쪽에 칸이 없음"
            continue
        cur = _text(tgt["xml"]).strip()
        if cur and not _hint_cell(cur) and _lab(cur) != _lab(val):
            why[name] = f"오른쪽 칸에 이미 글이 있음(「{cur[:20]}」)"
            continue
        tb.set_text(tgt["r"], tgt["c"], str(val), doc.ids, ink=doc.hdr.char_plain)
        out = tb.to_xml()
        for i, pc in enumerate(pieces):
            out = out.replace(f"\x00T{i}\x00", pc)
        x = doc.secs[n]
        doc.secs[n] = x[:s0] + out + x[e0:]
        done[name] = f"표 {r + 1}행 {tgt['c'] + 1}열"
        if k not in used:
            used.append(k)
    return (doc.pack() if done else data), done, why



def echo_labels(data: bytes, values: dict) -> tuple[bytes, dict]:
    """칸 필드에 넣은 짧은 값을 문서의 다른 표에서 라벨이 똑같은 빈 칸(또는 견본 글 칸)에도 넣는다 — (새 바이트, {이름: [자리]}).
    표지·신청서·현황표처럼 같은 값(권역·특성화분야·주소)을 여러 표가 따로 묻는 서식에서 필드 쪽 한 곳만 차고 신청서 칸은 비던 것(11-12 특성화 재현 3차).
    라벨이 정확히 같고(띄어쓰기·가운뎃점 무시) 오른쪽 칸이 비었거나 견본 글뿐이며 그 칸에 필드가 없을 때만 넣는다."""
    doc = _Doc(data)
    done: dict = {}
    for name, val in values.items():
        base = re.sub(r"#\d+\s*$", "", re.sub(r"^(칸|입력):", "", str(name)))
        v = str(val or "").strip()
        key = _lab(base)
        if not key or not v or len(v) > 80 or "\n" in v:
            continue
        for k in range(len(_label_tables(doc))):
            n, s0, e0, masked, pieces = _label_tables(doc)[k]
            try:
                tb = _Table(masked)
            except Exception:
                continue
            hit = []
            for cell in tb.cells:
                if _lab(_text(cell["xml"])) != key:
                    continue
                rc = cell["c"] + cell["cs"]
                tgt = tb.covering(cell["r"], rc) if rc < tb.nc else None
                if not tgt or "fieldBegin" in tgt["xml"] or "\x00T" in tgt["xml"]:
                    continue
                cur = _text(tgt["xml"]).strip()
                if cur and not _hint_cell(cur):
                    continue
                hit.append((tgt["r"], tgt["c"]))
            if not hit:
                continue
            for r, c in hit:
                tb.set_text(r, c, v, doc.ids, ink=doc.hdr.char_plain)
            out = tb.to_xml()
            for i, pc in enumerate(pieces):
                out = out.replace(f"\x00T{i}\x00", pc)
            x = doc.secs[n]
            doc.secs[n] = x[:s0] + out + x[e0:]
            done.setdefault(name, []).extend(f"표 {r + 1}행 {c + 1}열" for r, c in hit)
    return (doc.pack() if done else data), done

def repeat_block(data: bytes, a: dict) -> tuple[bytes, str]:
    """서식 견본 블록(과제·프로그램·지표) 늘리기 — webhwp_blocks."""
    from zzaimy.app import webhwp_blocks as wb
    from zzaimy.app import webhwp_write as ww
    head = str(a.get("field") or "").strip()
    names = [x for x in (a.get("names") or []) if (isinstance(x, dict) and str(x.get("name") or "").strip()) or (not isinstance(x, dict) and str(x).strip())]
    if not head or not names:
        raise EditError("field(늘릴 블록의 맨 위 절 필드 이름)와 names(블록마다 이름 또는 {name, children}, 원래 블록 것부터)를 준다.")
    if len(names) > 20 or sum(len(x.get("children") or []) for x in names if isinstance(x, dict)) > 60:
        raise EditError("한 번에 블록 20개·아래 블록 60개까지 늘린다.")
    # 견본 블록이 번호(1.1.·1))를 스스로 붙인다 — 이름 앞의 번호(「1. 」「① 」「(1) 」「가. 」)는 떼어 「1.1. 1. 정원감축」「1) ① 규정」 처럼
    # 겹치지 않게 한다(12-06 특성화 v3 1번 요청)
    _lead = re.compile(r"^\s*(?:\d{1,2}[.)]\s*(?!\d)|[①-⑳]\s*|\(\d{1,2}\)\s*|[가-하][.)]\s+)")
    def _clean(v):
        return _lead.sub("", str(v)).strip() or str(v).strip()
    names = [({**x, "name": _clean(x.get("name")), "children": [(_clean(c) if not isinstance(c, dict) else {**c, "name": _clean(c.get("name"))})
                                                               for c in (x.get("children") or [])]} if isinstance(x, dict) else _clean(x)) for x in names]
    doc = _Doc(data)
    taken = {f["name"] for f in ww.fields(data)}
    for n, x in doc.secs.items():
        if f'name="{head}"' in x or (not head.startswith("절:") and head in x):
            try:
                doc.secs[n], tops = wb.repeat_tree(x, head, names, doc.ids, taken)
            except wb.BlockError as e:
                raise EditError(str(e))
            return doc.pack(), ("블록을 이렇게 맞췄다(들여 쓴 줄은 아래 블록):\n" + "\n".join(tops)
                                + "\n절 필드 이름은 「절:」+제목 글이다(같은 제목이 또 있으면 #n). 이어서 다른 장의 견본도 같은 꼴로 늘린다.")
    raise EditError(f"「{head}」 필드를 찾지 못했다 — hwp_fields 의 절 이름을 그대로 준다.")


def _units(doc: _Doc) -> list[dict]:
    """작업본의 글 덩어리 차례 — 표 칸(「표N:행,열」)과 표 밖 맨 바깥 문단(「글k」). 남은 글 보기와 지우기가 같은 번호를 쓴다."""
    from zzaimy.app import form_blank as fb
    from zzaimy.app.webhwp_write import _top_paras
    out: list[dict] = []
    for t in list_tables(doc):
        if t.get("outer"):
            continue
        for c in sorted(ws._cells(_table_xml(doc, t)), key=lambda c: (c["r"], c["c"])):
            if "<hp:tbl" in c["xml"][5:]:
                continue
            txt = re.sub(r"\s+", " ", c["text"] or "").strip()
            if txt:
                out.append({"id": f"표{t['no']}:{c['r'] + 1},{c['c'] + 1}", "text": txt, "sec": t["sec"],
                            "s": t["s"] + c["s"], "e": t["s"] + c["e"], "cell": True})
    k = 0
    for n in doc.sec_names:
        xml = doc.secs[n]
        for a_, b_ in list(_top_paras(xml, len(xml))):
            p = xml[a_:b_]
            if "<hp:pic" in p:
                continue
            # 첫 문단(구역 설정 secPr 이 든)도 본다 — 표지 제목(「2025 … 결과보고서」)이 거기 있다. 비우기는 글자(<hp:t>)만 건드린다
            holes = (fb._outer_spans(p, "<hp:tbl", "</hp:tbl>") + fb._outer_spans(p, "<hp:ctrl", "</hp:ctrl>")
                     + fb._outer_spans(p, "<hp:secPr", "</hp:secPr>"))
            txt = re.sub(r"\s+", " ", _text("".join(p[x:y] for x, y in fb._gaps(holes, len(p))))).strip()
            if txt:
                k += 1
                out.append({"id": f"글{k}", "text": txt, "sec": n, "s": a_, "e": b_, "cell": False, "holes": holes})
    return out


def _ukey(t: str) -> str:
    return re.sub(r"\s+", "", t or "")[:80]


def unit_texts(data: bytes) -> list[str]:
    """작업본 글 덩이(표 칸·문단)의 글 열쇠 — 작업본을 만들 때 적어 두면, 뒤에 무엇이 원래 문서에서 왔고 무엇을 새로 썼는지 가린다."""
    try:
        return sorted({_ukey(u["text"]) for u in _units(_Doc(data)) if _ukey(u["text"])})
    except EditError:
        return []


def new_text_count(data: bytes, start: list[str] | None) -> int:
    """만들 때 글(start)에 없던 글 덩이 수 — 이 작업본에 새로 쓴 글(올해 값 등)."""
    if not start:
        return 0
    st = set(start)
    try:
        return sum(1 for u in _units(_Doc(data)) if _ukey(u["text"]) and _ukey(u["text"]) not in st)
    except EditError:
        return 0


def new_text_chars(data: bytes, start: list[str] | None) -> int:
    """만들 때 글(start)에 없던 글 덩이의 글자 수(빈칸 뺌) — 요청 분량을 채웠는지 견준다. start 가 없으면 문서 전체 글자 수."""
    st = set(start or [])
    try:
        return sum(len(re.sub(r"\s+", "", u["text"])) for u in _units(_Doc(data)) if _ukey(u["text"]) and _ukey(u["text"]) not in st)
    except EditError:
        return -1


_NUM_CELL = re.compile(r"[\d,]*\d[\d,]*(?:\.\d+)?\s*(?:명|건|개|곳|회|과목|개사|%|원|천원|만원)?")


def number_cells(data: bytes) -> dict[str, str]:
    """표 칸 가운데 수 하나만 든 칸의 자리와 글 — {「표4:4,3」: 「21」}. 작업본을 만들 때 적어 두고 끝 다시 읽기에서 견준다."""
    try:
        us = _units(_Doc(data))
    except EditError:
        return {}
    # 열쇠는 「행 이름|열 머리」 — 표를 더하거나 지우면 표 번호가 밀려(11-23 4차 녹화: 표4→표5) 번호로는 같은 칸을 못 찾는다
    txt = {u["id"]: (u.get("text") or "").strip() for u in us if u.get("cell")}
    out: dict[str, str] = {}
    for k, t in txt.items():
        m = re.fullmatch(r"(표\d+):(\d+),(\d+)", k)
        if not m or not _NUM_CELL.fullmatch(t) or len(re.sub(r"\D", "", t)) < 2:
            continue
        row = txt.get(f"{m.group(1)}:{m.group(2)},1", "")
        head = txt.get(f"{m.group(1)}:1,{m.group(3)}", "")
        if row and head and row != t:
            out[f"{_ukey(row)}|{_ukey(head)}"] = t + "\x00" + k
    return out


def numbers_from_start(data: bytes, start) -> list[str]:
    """표 칸 가운데 글이 작업본을 만들 때(지난 문서)와 그대로 같은 수 칸 — 「표4:4,3 「21」」. 지난해 값이 남았을 수 있는 자리.
    11-23 4차 녹화 09b·11: 성과지표 표의 취업 연계 실적 칸에 작년 값 21 이 남았는데 끝 점검이 「작년 값 없음」 이라 했다.
    같은 값이 올해도 맞을 수 있어 막지 않고 보이기만 한다(한 자리 수는 번호·차례일 수 있어 뺀다)."""
    if isinstance(start, dict):                               # 자리로 견준다(같은 자리에 같은 글) — 다른 자리에 우연히 같은 수는 잡지 않는다
        now = number_cells(data)
        return [f"{v.split(chr(0))[1]} 「{v.split(chr(0))[0]}」" for k, v in now.items()
                if k in start and start[k].split("\x00")[0] == v.split("\x00")[0]]
    st = set(start or [])
    if not st:
        return []
    try:
        us = _units(_Doc(data))
    except EditError:
        return []
    out = []
    for u in us:
        t = (u.get("text") or "").strip()
        if not u.get("cell") or _ukey(t) not in st:
            continue
        if re.fullmatch(r"[\d,]*\d[\d,]*(?:\.\d+)?\s*(?:명|건|개|곳|회|과목|개사|%|원|천원|만원)?", t) and len(re.sub(r"\D", "", t)) >= 2:
            out.append(f"{u['id']} 「{t}」")
    return out


_BULLETS_ONLY = re.compile(r"[❏❑□■○●◦▪▫◇◆·∙\-\s]+")
_HEAD_WORD = re.compile(r"^\s*(?:역\s*할|비\s*고|구\s*분|내\s*용|합\s*계|소\s*계)\s*$")


def kept_form_values(data: bytes, start: list[str] | None) -> list[str]:
    """라벨 바로 오른쪽 값 칸 가운데 작업본을 만들 때와 글자가 그대로인 칸 — 「표2:1,2 「AID 전환 바이브톤 경진대회」(「프로그램명」)」.
    본문을 새로 쓴 뒤에만(새 글 300자 이상) 돌려준다. 양식 예시값인지 이번 자료의 값인지는 27B 가 판단한다.
    12-04 G 40차: 봉사활동 보고서 본문을 다 쓰고도 머리 표의 프로그램명·기간이 양식 예시(「AID 전환 바이브톤 경진대회」·11. 26.)로 남았다."""
    st = set(start or [])
    if not st:
        return []
    try:
        us = _units(_Doc(data))
    except EditError:
        return []
    if sum(len(u["text"]) for u in us if _ukey(u["text"]) not in st) < 300:
        return []
    by = {u["id"]: u for u in us if u["cell"]}
    out = []
    # 문서 맨 앞 글(제목)도 양식 그대로면 알린다 — 12-04 G 46차: 머리 표 값은 고쳤으나 표1 첫 칸 제목 「2026학년도 AID 전환 바이브톤
    # 경진대회 프로그램 보고서」 가 남았다(1열이라 라벨 옆 값 칸 조건에서 빠짐)
    first = next((u for u in us if u["text"].strip()), None)
    if first and _ukey(first["text"]) in st and 6 <= len(first["text"]) <= 80:
        out.append(f"{first['id']} 「{first['text'][:40]}」(문서 제목)")
    for u in us:
        m = re.fullmatch(r"표(\d+):(\d+),(\d+)", u["id"])
        if (not m or int(m.group(3)) == 1 or _ukey(u["text"]) not in st or len(u["text"]) > 60 or u is first
                or _FORM_LABEL.match(u["text"])):                # 라벨 낱말은 값이 아니다(12-05 G 50차: 학번 값을 비운 뒤 「성명」 을 학번 값으로 짚음)
            continue
        left = None
        for c in range(int(m.group(3)) - 1, 0, -1):            # 합친 칸이면 왼쪽으로 더 가서 라벨을 찾는다
            left = by.get(f"표{m.group(1)}:{m.group(2)},{c}")
            if left:
                break
        lt = (left or {}).get("text", "")
        if not lt or len(lt) > 14 or re.search(r"\d", lt) or _ukey(lt) not in st:
            continue
        if not re.search(r"[가-힣A-Za-z]", lt):
            # 왼쪽 칸도 번호·기호뿐(총괄표 「관련 지표 | 핵심 ① | 자율 ①」)이면 라벨이 아니다 — 지표 번호 「①」 을 글머리표만 남은 빈 칸으로
            # 알렸다(12-23 v4 재회차 요청 30)
            continue
        # 목록표 머리줄(「결과물명 | 형태 | 활용처」)의 칸 이름은 값이 아니다 — 12-05 58차 F: 「형태」 를 「결과물명」 의 양식 예시값으로 짚어 두 번 돌려보냄.
        # 그 줄의 칸이 셋 넘게 모두 짧은 수 없는 글이고, 라벨 칸 바로 아래가 다른 라벨(「성명 | 홍길동」 아래 「학과 | …」 꼴 머리 표)이 아니면 머리줄로 본다
        row_ = [by[k_].get("text", "") for k_ in by if re.fullmatch(rf"표{m.group(1)}:{m.group(2)},\d+", k_)]
        lc_ = re.search(r",(\d+)$", (left or {}).get("id", "") or "")
        below_l = (by.get(f"표{m.group(1)}:{int(m.group(2)) + 1},{lc_.group(1)}") or {}).get("text", "").strip() if lc_ else ""
        # 머리 칸의 괄호 속 날짜·단위(「기준값 (’26.4.)」「연차별 달성 목표값」)는 머리 글이다 — 숫자가 있다고 자료 행으로 보아 「단위」 를
        # 「지표명」 의 양식 값으로 알렸다(12-23 v4 재회차 요청 30, 성과지표 표 여러 개)
        _hd = lambda x: re.sub(r"(?<!\d)\d{1,4}\s{0,3}(?:차년도|차|년도|년)", "", re.sub(r"[(（][^()（）]{0,40}[)）]", "", x)).strip()   # 「1차년도」「2026년」 도 머리 글
        if (len(row_) >= 3 and all(x.strip() and len(x) <= 60 and len(_hd(x) or x.strip()) <= 12 and not re.search(r"\d", _hd(x)) for x in row_)
                and not (below_l and _FORM_LABEL.match(below_l))):
            continue
        if _BULLETS_ONLY.fullmatch(u["text"]):
            out.append(f"{u['id']} 글머리표만 남은 빈 칸(「{lt}」)")
            continue
        # 값 꼴만 — 라벨 옆이라도 머리줄(「소 속 | 직위(직급) | 성 명」)·설문 보기(①②③)·단위 글(「명」「(인)」)까지 올려 51차 E 에서
        # 68곳이 나와 정작 비어 남은 「목 적」 칸이 묻혔다. 라벨이 양식 라벨(성명·기간·과제명…)이거나 「~명·~기간」 꼴일 때만
        if not (_FORM_LABEL.match(lt) or re.search(r"(?:명|기\s*간|일\s*시|일\s*자|장\s*소)\s*[:：]?$", lt)):
            continue
        if (_FORM_LABEL.match(re.sub(r"\([^)]*\)", "", u["text"])) or _HEAD_WORD.match(u["text"])
                or not (re.search(r"\d", u["text"]) or len(re.findall(r"[가-힣]", u["text"])) >= 2)):
            continue
        out.append(f"{u['id']} 「{u['text'][:30]}」(「{lt}」)")
    # 라벨 옆 값 칸이 비었으면 그것도 — 12-05 G 50차: 머리 값(프로그램명·기간·학번·성명)을 다 비우고 「기록에 없는 값」 이라 했으나
    # 기간은 자료에 있었다. 비워 둘지(확인 필요)·자료 값으로 채울지는 27B 가 판단한다
    try:
        doc_ = _Doc(data)
        for t in list_tables(doc_):
            tb = _Table(_table_xml(doc_, t))
            for r in range(tb.nr):
                c = 0
                while c < tb.nc:
                    cell = tb.covering(r, c)
                    if cell is None:
                        c += 1
                        continue
                    nc_ = cell["c"] + cell["cs"]
                    lab = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cell["xml"], flags=re.S)).strip()
                    if _FORM_LABEL.match(lab) and nc_ < tb.nc:
                        right = tb.covering(r, nc_)
                        if right is not None and right is not cell:
                            rt = _text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", right["xml"], flags=re.S)).strip()
                            if not rt:
                                out.append(f"표{t['no']}:{right['r'] + 1},{right['c'] + 1} 빈 칸(「{lab}」)")
                    c = max(nc_, c + 1)
    except Exception:
        pass
    return out


def leftovers_text(data: bytes, limit: int = 140, start: list[str] | None = None) -> str:
    """작업본에 남은 글 목록(번호·글) — 지난 문서로 시작한 작업본에서 무엇을 남기고 무엇을 지울지 에이전트가 판단하게 보인다.
    start(작업본을 만들 때의 글 열쇠)를 주면 그 뒤 새로 쓴 글에 표시를 단다 — 11-23 시연: 다 채운 올해 결과보고서를 「짜임만 남긴
    작업본」 요청이 작년 글로 알고 39곳 비웠다(무엇이 원래 문서 글인지 목록이 보여 주지 않았다)."""
    try:
        us = _units(_Doc(data))
    except EditError:
        return ""
    st = set(start or [])
    lines = [f"  {u['id']} 「{u['text'][:60]}」" + ("  ← 이 작업본에 새로 쓴 글(원래 문서에 없음)" if st and _ukey(u["text"]) not in st else "")
             for u in us[:limit]]
    return "\n".join(lines) + (f"\n  … 외 {len(us) - limit}개" if len(us) > limit else "")


def clear_items(data: bytes, a: dict) -> tuple[bytes, str]:
    """고른 번호(표 칸·문단)의 글을 비운다 — 칸·문단 자리와 모양, 필드는 둔다. 무엇을 비울지는 에이전트가 정한다."""
    from zzaimy.app import form_blank as fb
    ids = a.get("ids") if isinstance(a.get("ids"), list) else re.split(r"[,\s]+", str(a.get("ids") or ""))
    ids = [str(x).strip().replace(" ", "") for x in ids if str(x).strip()]
    if not ids:
        raise ArgError("ids 에 비울 번호(예: 「표2:3,2」「글5」)를 준다 — 번호는 hwp_start 결과나 hwp_clear {list: true} 의 남은 글 목록에 있다.")
    doc = _Doc(data)
    us = {u["id"]: u for u in _units(doc)}
    miss = [i for i in ids if i not in us]
    hit = [us[i] for i in ids if i in us]
    if not hit:
        raise EditError("그런 번호가 없다: " + ", ".join(miss[:8]) + " — hwp_clear {list: true} 로 지금 번호를 본다(표를 고치면 번호가 바뀐다).")

    def blank_seg(seg: str) -> str:
        first = [True]

        def keep_first(m):
            if first[0]:
                first[0] = False
                return "<hp:t></hp:t>"
            return ""
        return fb._T.sub(keep_first, re.sub(r"<hp:lineBreak\s*/>", "", seg))

    # 칸 먼저(뒤에서부터), 그다음 번호를 다시 읽어 문단 — 표가 든 문단은 칸을 고치면 끝 자리가 밀린다
    cells_ = [u for u in hit if u["cell"]]
    for u in sorted(cells_, key=lambda u: (u["sec"], -u["s"])):
        xml = doc.secs[u["sec"]]
        doc.secs[u["sec"]] = xml[:u["s"]] + fb._blank_cell(xml[u["s"]:u["e"]]) + xml[u["e"]:]
    want_p = {u["id"] for u in hit if not u["cell"]}
    paras_ = [u for u in _units(doc) if not u["cell"] and u["id"] in want_p] if want_p else []
    for u in sorted(paras_, key=lambda u: (u["sec"], -u["s"])):
        xml = doc.secs[u["sec"]]
        piece = xml[u["s"]:u["e"]]
        holes = u["holes"]
        parts, at = [], 0
        for x, y in fb._gaps(holes, len(piece)):
            parts.append(piece[at:x])
            parts.append(blank_seg(piece[x:y]))
            at = y
        parts.append(piece[at:])
        new = "".join(parts)
        if not holes:
            new = fb._LINESEG.sub("", new)
        doc.secs[u["sec"]] = xml[:u["s"]] + new + xml[u["e"]:]
    msg = f"글 {len(hit)}곳을 비웠다(칸·문단 자리는 둠)" + (f" · 없는 번호 {len(miss)}개: {', '.join(miss[:6])}" if miss else "") + "."
    # 행 이름 칸(표 첫 열, 머리줄 아래)의 글 이름까지 비웠으면 알린다 — 27차 B 짧게: 세목·과제·지표 이름 칸을 비운 뒤 값만 채워
    # 세목별 표가 이름 없는 행으로 끝났다. 올해도 같은 행이면 다시 넣어야 한다(무엇을 남길지는 에이전트가 정한다)
    names_ = [u for u in cells_ if re.fullmatch(r"표\d+:([2-9]|\d{2,}),1", u["id"]) and (u.get("text") or "").strip()
              and not re.search(r"\d", u["text"])]
    if names_:
        msg += (f" 그 가운데 행 이름 칸 {len(names_)}곳(" + ", ".join(f"{u['id']} 「{u['text'].strip()[:12]}」" for u in names_[:5])
                + ")도 비웠다 — 올해도 같은 행(세목·과제·지표 이름)이면 값을 채울 때 첫 칸에 이름을 다시 넣는다(set_cells start: [행, 1]).")
    out = doc.pack()
    # 비운 뒤 다음 걸음을 알린다 — 11-23 14차: 같은 ids 로 hwp_clear 를 여섯 번 되풀이하고 채우기로 넘어가지 못했다
    try:
        n_left = len([x for x in leftovers_text(out, limit=10 ** 6).split("\n") if x.strip()])
    except Exception:
        n_left = -1
    if n_left >= 0:
        msg += (f" 남은 글 {n_left}곳은 그대로 둔 것이다(더 비울 것이 있으면 그 번호만 한 번 더)." if n_left else " 남은 글이 없다.")
    msg += " 비우기는 끝났다 — 이제 담당자 요청대로 근거를 모아(collect_facts·aggregate_facts) 칸·절을 채운다."
    return out, msg


def remember_diagrams(db, fid: int) -> None:
    """작업본 속 도식의 원문을 옆 장부(작업본 meta diagram_specs, 픽셀 지문 → 글)에도 — 기안기가 그림을 다시 압축해 그림 안 글을 잃어도 고쳐 그리게."""
    from zzaimy.app import diagram as dg
    try:
        f = webhwp.get(db, fid)
        m = webhwp.meta(db, fid) or {}
        led = dict(m.get("diagram_specs") or {})
        for d in dg.find(Path(f["path"]).read_bytes(), led):
            led[dg.pixel_key(d["png"])] = d["spec"]
        m["diagram_specs"] = dict(list(led.items())[-60:])
        db.set_setting(f"webhwp_meta:{int(fid)}", json.dumps(m, ensure_ascii=False))
    except Exception:
        pass


@_guarded
def diagram_op(data: bytes, a: dict, ledger: dict | None = None) -> tuple[bytes, str]:
    """개념도 그리기(app/diagram) — which 가 있으면 그 도식을 새 글로 같은 자리에 다시 그리고, 없으면 at 자리에 새로 넣는다."""
    from zzaimy.app import diagram as dg
    spec = str(a.get("spec") or "").strip()
    many = dg.split_specs(spec)
    if len(many) > 1 and a.get("which") in (None, ""):
        # 한 부름에 도식 글 둘 넘게 — 차례로 하나씩 넣는다(둘째만 그려지고 첫째가 사라졌다, 12-26 v4 1226 요청 19)
        msgs = []
        for sp_ in many[:4]:
            data, m_ = diagram_op(data, {**a, "spec": sp_}, ledger)
            msgs.append(m_.split(". 고칠 때")[0])
        return data, " / ".join(msgs) + ". 고칠 때는 hwp_diagram {which: 번호, spec: 고친 글}."
    kinds_ = [dg._KW.get(m_.group(1).lower()) for ln in spec.split("\n") if (m_ := dg._KW_RE.match(ln.strip()))]
    if (re.search(r"^\s*(?:→|->|⇒)", spec, re.M) and not any(k not in (None, "title", "color", "size", "footer", "template", "flow", "tree")
                                                           for k in kinds_) and dg.chain_spec(spec)):
        # 「단계:」「위계:」 같은 갈래 줄이 있으면 그 갈래대로 — 단계 셋을 한 줄 흐름으로 바꿔 「AS-IS: …」 가 상자 글째 들어갔다(12-26 v4 1226 요청 19)
        spec = dg.chain_spec(spec)                         # 갈래 낱말 없는 화살표 흐름 — 첫 상자가 제목 띠가 되지 않게 흐름으로 읽는다
    if (not dg.parse(spec) and any(len([b for b in dg._arrow_split(ln) if b.strip()]) >= 3 for ln in spec.split("\n"))
            and dg.chain_spec(spec)):
        spec = dg.chain_spec(spec)                         # 갈래 줄 없이 「이름: a → b → c」 줄만 — 흐름으로(12-26 v4 1226 요청 24 첫 부름이 막혔다)
    if not dg.parse(spec):
        raise EditError("도식 글에 갈래 줄(제목·열·순환·단계·위계·흐름)이 없다. " + dg.GUIDE)
    if a.get("which") not in (None, ""):
        try:
            return dg.replace(data, a.get("which"), spec, ledger)
        except ValueError as e:
            raise EditError(str(e))
    before = {d["bin"] for d in dg.find(data, ledger)}
    new, _msg = picture(data, dg.render(spec), {"at": a.get("at"), "align": "가운데"})
    got_ = next((d for d in dg.find(new, ledger) if d["bin"] not in before), None)
    no = got_["no"] if got_ else ""
    where_ = ""
    try:                                                   # 도식이 든 절 필드의 위 제목 사슬 — 앞 글의 「N.N.」 꼴만 보면 표 속 다른 절 언급
        from zzaimy.app import webhwp_blocks as _wb_p        # (「1.1. 정원 감축…(과제」)을 소제목으로 알렸다(12-30 v4 1231 요청 30)
        from zzaimy.app.doc_review import _sections as _secs_p
        if got_:
            for nm_, x_ in _secs_p(new):
                if f'binaryItemIDRef="{got_["bin"]}"' in x_ and nm_.startswith("절:"):
                    chain_ = [str(t) for t in (_wb_p.field_paths(new).get(nm_) or [])][-2:]
                    # 절 필드 안 소제목(「1.1.」 문단 — 한 필드가 1.1~1.3 을 담는 꼴)은 그 필드 글 안 그림 앞에 있을 때만 덧붙인다
                    pre_ = x_[:x_.find(f'binaryItemIDRef="{got_["bin"]}"')]
                    for _k in range(6):                     # 표 속 글(다른 절 언급 「1.1. 정원 감축…(과제」)은 소제목이 아니다 — 안쪽 표부터 걷는다
                        pre2_ = re.sub(r"<hp:tbl\b(?:(?!<hp:tbl\b).)*?</hp:tbl>", " ", pre_, flags=re.S)
                        if pre2_ == pre_:
                            break
                        pre_ = pre2_
                    # 소제목은 문단 첫머리 — 글 가운데의 참조(「…(Ⅱ장 1.1. 정원 감축 … 참조)」)는 아니다
                    heads_ = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", re.sub(r"<hp:ctrl>.*?</hp:ctrl>", "", p_, flags=re.S))).strip()
                              for p_ in re.split(r"</hp:p>", pre_)]
                    sub_ = str(got_.get("under") or "")
                    tail_ = [sub_] if sub_ and re.match(r"\d", sub_) and any(h_.startswith(sub_[:12]) for h_ in heads_) else []
                    got_["under"] = " › ".join([*chain_, re.sub(r"#\d+$", "", nm_[2:]), *tail_])
                    break
    except Exception:
        pass
    if got_ and got_.get("under"):
        # 넣은 자리(바로 앞 소제목·앞 글)를 알린다 — 절 끝(at: {field})에 넣어 1.2 의 「집행 관리 체계」 도식이 1.3 글 뒤에 놓였다
        # (12-29 v4 1230 요청 39). 맞는 자리인지는 모델이 본다
        where_ = (f" 넣은 자리: 「{got_['under'][-90:]}」 아래, 앞 글 「…{got_['near'][-24:]}」 뒤 — 도식이 다른 소제목의 것이면 "
                  f"hwp_picture_remove 로 빼고 at: {{after_text: 그 소제목의 마지막 문단 글}} 로 다시 넣는다.")
    return new, f"도식{no}을 넣었다({dg.describe(dg.parse(spec))}).{where_} 고칠 때는 hwp_diagram {{which: {no}, spec: 고친 글}}."


TOOLS: list[dict] = [
    {"name": "hwp_repeat_block", "writes": True, "label": "항목 늘리기", "doing": "과제·항목 칸 늘리는 중",
     "desc": "견본 하나뿐인 과제·프로그램 블록(「2.1. OOO(과제명)」)을 정한 수만큼 늘리고 이름 넣기(번호·필드 이름은 새로). 본문 쓰기 전에, 장마다 한 번. "
             "제목의 OOO 만 이름으로 바꿀 때(「2.2.1. 자율성과지표-1 : OOO」)도 names 에 이름 하나. "
             "args {field: 장의 첫 과제 견본 절 필드 이름, names: [{name: 과제 이름, children: [그 과제의 프로그램 이름…]}, …] (원래 견본 것부터)}",
     "args": {"field": "str", "names": "list"}},
    {"name": "hwp_page_setup", "writes": True, "label": "페이지 설정", "doing": "쪽 여백·방향 맞추는 중",
     "desc": "작업본 페이지 설정(파일을 바로 고침). args {paper: A4|A3|A5|B4|B5|Letter|Legal, orientation: 세로|가로, "
             "margin: 보통|좁게|넓게, margins_mm: {top, bottom, left, right, header, footer, gutter}(주면 프리셋 위에 덮음), gutter_type: 왼쪽|맞쪽|위쪽}",
     "args": {"paper": "str", "orientation": "str", "margin": "str", "margins_mm": "dict", "gutter_type": "str"}},
    {"name": "hwp_table_insert", "writes": True, "label": "표 만들기", "doing": "표 만드는 중",
     "desc": "새 표 넣기(표 갈래 — 일정표·예산표·현황표·요약표·역할표·비교표·목록 — 를 칸 글로 가려 학교 실문서 모양으로). args {" + _AT + ", rows, cols, values: [[행1 칸들], …], head: true|false|[머리줄 글], "
             "widths: [열 폭 비율], kind?: summary|schedule|budget|stats|roles|compare|list|general|none(갈래를 정해 주거나 none 이면 기본 모양), new_table?: true} — values 가 있으면 rows·cols 는 생략 가능, 첫 행이 모두 글이면 머리줄. "
             "같은 절에 머리가 같은 빈 서식 표가 있으면 새 표 대신 그 표 칸에 넣는다(서식과 다른 표가 꼭 필요할 때만 new_table: true)",
     "args": {"at": "dict", "rows": "int", "cols": "int", "values": "list", "head": "any", "widths": "list", "kind": "str", "new_table": "bool"}},
    {"name": "hwp_clear", "writes": True, "label": "글 비우기", "doing": "지난 글 비우는 중",
     "desc": "작업본의 표 칸·문단 글을 번호로 골라 비운다(자리·모양은 둠). 지난 문서(작년 완성본 등)로 시작한 작업본에서 담당자 요청에 비추어 "
             "남길 것(목차·절 제목·소제목·표 머리·항목 이름 같은 짜임)과 비울 것(지난 수치·값·이름·날짜·서술)을 판단해 한 번에 비운다. "
             "args {ids: [「표2:3,2」, 「글5」, …]} · {list: true} 면 지금 남은 글 목록(번호)만 보인다",
     "args": {"ids": "list", "list": "bool"}},
    {"name": "hwp_map", "writes": False, "label": "문서 구조 보기", "doing": "문서 구조 살피는 중",
     "desc": "문서 구조 — 절 제목마다 그 아래 서식 표(번호·행×열·첫 글·채움 정도)를 문서 차례로. 값·그림·글을 넣기 전에 용도에 맞는 자리(신청서 표, 요약본 자리, 현황 표)를 "
             "고를 때 본다 — 같은 라벨(「권역」)이 든 표가 여럿이면 넣을 값과 라벨이 가장 많이 겹치는 표가 자리다. args {under?: 절 제목}",
     "args": {"under": "str"}},
    {"name": "hwp_table_view", "writes": False, "label": "표 보기", "doing": "표 내용 보는 중",
     "desc": "표 하나의 칸 글과 합친 칸을 행마다 보기 — 고칠 행·열 번호를 정할 때. 한 번에 60행, 긴 표의 뒤쪽은 from(행 번호)부터. "
             "args {table: hwp_tables 번호 | {head: 머리줄 글} | {field: 필드 이름}, from?: 행 번호, cell?: [행, 열] — 그 칸 글 전체를 문단 번호와 함께(긴 글 칸의 문단을 고치기 전에), "
             "sums?: true — 열마다 소계·합계 행을 코드로 셈해 맞는지(합계 확인·표끼리 대조 요청은 손셈 말고 이것으로)}",
     "args": {"table": "any", "from": "int", "cell": "list", "sums": "bool"}},
    {"name": "hwp_table_edit", "writes": True, "label": "표 고치기", "doing": "표 고치는 중",
     "desc": "표 고치기(행·열 번호는 1부터). args {table, op, …}: add_rows {row, where: above|below, count} · delete_rows {row, count} · "
             "add_cols {col, where: left|right, count} · delete_cols {col, count} · set_paragraph {cell: [행, 열], para, text}(칸 안 문단 하나만) · set_cells {start: [행, 열], values: [[…]]} 또는 떨어진 칸 여럿을 한 번에 {cells: [[행, 열, 값], …]}(값 줄이 표 끝을 넘으면 행을 늘려 넣음. 「〃」 은 위 칸과, 「←」 은 왼쪽 칸과 합침. 빈 값 「」 은 그 칸을 그대로 둔다. 서식 라벨 칸에 온 값은 라벨 오른쪽 값 칸으로 옮겨 넣음) · "
             "merge {cells: [첫 행, 첫 열, 끝 행, 끝 열]}(여러 곳은 cells: [[…], […]] 로 한 번에) · "
             "rebuild {head_rows, values: [[본문 행], …], merge_cols: [묶음 열, 앞 단계부터]}(머리줄·칸 모양은 두고 본문 행을 자료대로 다시 짬 — "
             "묶음 수가 정해진 양식 표(과제마다 프로그램 2칸)에 자료의 묶음 수가 다를 때, 같은 값이 이어지는 묶음 열은 세로로 합침) · split {cells: [행, 열], rows, cols}(둘 다 비우면 합친 칸 풀기) · "
             "widths {widths: [비율…]} · head {rows: 머리줄 행 수, fill} · align {align: 가운데|왼쪽|오른쪽|양쪽, cells|row|col} · "
             "valign {valign: 위|가운데|아래, cells|row|col} · shade {fill: 색(#RRGGBB·회색·연파랑·노랑·없음), cells|row|col} · "
             "delete_table {}(잘못 만든 표를 통째로 지움, 바로 붙은 그 표의 캡션 한 줄도 함께 — 칸 필드가 든 서식 표는 지우지 않음)",
     "args": {"table": "any", "op": "str"}},
    {"name": "hwp_table_clone", "writes": True, "label": "표 복제", "doing": "표 하나 더 만드는 중",
     "desc": "표 복제 — 서식의 예시 표처럼 모양(테두리·음영·합친 칸·열 비율)을 그대로 살릴 표를 바로 아래에 하나 더 둔다. 그다음 hwp_table_edit 로 "
             "행·열을 내용에 맞추고 채운다. 예시 표와 구성이 다르면 쓰지 말고 hwp_write 의 새 표로. args {table, keep_text: false(칸 글 비우기)}",
     "args": {"table": "any", "keep_text": "bool"}},
    {"name": "hwp_toc_pages", "writes": True, "label": "목차 쪽 번호", "doing": "목차 쪽 번호 맞추는 중",
     "desc": "목차 줄(제목 ······ 쪽 번호)의 숫자를 실제로 쪽을 나눠 본 결과에 맞춘다 — 서식 목차가 0·빈 번호이거나 본문을 다 쓴 뒤. args {}",
     "args": {}},
    {"name": "hwp_page_number", "writes": True, "label": "쪽 번호", "doing": "쪽 번호 넣는 중",
     "desc": "쪽 번호 넣기·빼기. args {position: 아래 가운데|아래 오른쪽|위 오른쪽|바깥 아래|…|없음, format: 1|①|I|i|A|a|가, dash: true(- 1 -), start: 시작 번호}",
     "args": {"position": "str", "format": "str", "dash": "bool", "start": "int"}},
    {"name": "hwp_header_footer", "writes": True, "label": "머리말·꼬리말", "doing": "머리말·꼬리말 넣는 중",
     "desc": "머리말·꼬리말 글(빈 글이면 뺌). args {header: 글, footer: 글, align: 가운데|왼쪽|오른쪽}",
     "args": {"header": "str", "footer": "str", "align": "str"}},
    {"name": "hwp_page_break", "writes": True, "label": "쪽 나누기", "doing": "쪽 나누는 중",
     "desc": "그 문단 앞에서 새 쪽으로(절 필드면 그 절 제목 앞). args {field | text: 표 밖 문단 글 | table: 표 번호(쪽 첫머리가 표일 때 표째), on: true|false}",
     "args": {"field": "str", "text": "str", "table": "int", "on": "bool"}},
    {"name": "hwp_text_style", "writes": True, "label": "글자·문단 모양", "doing": "글자·문단 모양 다듬는 중",
     "desc": "글꼴·글자 크기·굵게·줄 간격·정렬·들여쓰기를 범위에 한꺼번에. args {scope: all | {field: 절·칸 필드·표2:4,1 꼴 칸} | {text: 문단 글}, "
             "role?: 제목|본문|표 제목|주석|상자|표 칸(범위 안에서 그 갈래 글만 — 「표 제목은 가운데」「주석은 9pt」), "
             "font: 글꼴 이름, pt, bold: true|false, line_spacing: %, align: 가운데|왼쪽|오른쪽|양쪽, left_mm, indent_mm(내어쓰기는 음수), "
             "tables: true(표 칸 글도)}",
     "args": {"scope": "any", "role": "str", "font": "str", "pt": "float", "bold": "bool", "line_spacing": "int", "align": "str",
              "left_mm": "float", "indent_mm": "float", "tables": "bool"}},
    {"name": "hwp_footnote", "writes": True, "label": "각주", "doing": "각주 다는 중",
     "desc": "각주 달기 — 근거·출처를 밝힐 때. args {field: 필드(그 값 끝에) | after_text: 이 글 뒤에, text: 각주 글}",
     "args": {"field": "str", "after_text": "str", "text": "str"}},
    {"name": "hwp_picture", "writes": True, "label": "그림 넣기", "doing": "그림 넣는 중",
     "desc": "그림 넣기. args {image: doc:<문서 id>(이 대화·프로젝트 문서의 그림 파일) | file:<파일 id>(이 대화에 올린 그림) | 그림 파일 이름(「image_011.png」) — 여럿이면 목록(같은 자리에 차례로), layout: 나란히(여럿을 한 줄에) | 격자(활동 사진처럼 cols 장씩 줄 맞춰, 테두리 없는 표), cols(격자 한 줄 장수, 기본 2), captions(그림마다 아래 설명 한 줄 — 담당자가 준 설명이나 그림 내용대로, 모르면 빼기), width_mm(본문 폭 이하 — 사진은 원래 쓰임에 맞게 작게도), "
             "align: 가운데|왼쪽|오른쪽, " + _AT + "}",
     "args": {"image": "str", "width_mm": "float", "align": "str", "at": "dict", "layout": "str", "cols": "int", "captions": "list"}},
    {"name": "hwp_diagram", "writes": True, "label": "도식 그리기", "doing": "도식 그리는 중",
     "desc": "개념도(추진전략 띠·역할 열·PDCA 순환·단계 로드맵·조직도)와 막대·선 차트를 도식 글로 그려 넣거나 고쳐 그리기 — 담당자가 내용·느낌만 말해도 갈래를 골라 짠다. "
             "args {spec: 도식 글(빼면 목록·지금 글·문법 안내), which: 고칠 도식 차례·제목(빼면 새로 넣기, 「오른쪽 칸 빼 줘」는 지금 글을 읽어 고친 글 전체로), at: 넣을 자리(hwp_picture 와 같은 꼴)}",
     "args": {"spec": "str", "which": "any", "at": "dict"}},
    {"name": "hwp_picture_remove", "writes": True, "label": "그림 빼기", "doing": "그림 빼는 중",
     "desc": "그림 빼기(글로 지우지 않는다). args {which: 그림 차례(1부터) 또는 설명 글}",
     "args": {"which": "any"}},
    {"name": "hwp_replace", "writes": True, "label": "글 바꾸기", "doing": "문구 바꾸는 중",
     "desc": "문서에서 글을 찾아 바꾸거나 지우기(replace: \"\" 이면 지움, 몇 곳 바뀌었는지 돌려줌, 바꾸기 전 판을 남김). replace 를 빼면 찾은 곳 수만 센다. "
             "여러 곳이면 items 로 한 번에 — 곳마다 바꿈·못 찾음을 알려 주므로, 담당자가 바꿀 글을 「」로 짚었으면 먼저 읽어 확인하지 않고 바로 부른다"
             "(못 찾은 곳만 그 절을 읽어 다시). args {find, replace, scope: all | {field: 절·칸 필드 | 「표N」(그 표 전체) | 「표N:행,열」(그 칸)} | {text: 문단 글}} "
             "또는 {items: [{find, replace(빼면 지움), scope}, …]}",
     "args": {"find": "str", "replace": "str", "scope": "any", "items": "list"}},
    {"name": "hwp_undo", "writes": True, "label": "되돌리기", "doing": "앞 판으로 되돌리는 중",
     "desc": "AURA 가 마지막으로 고치기 전 판으로 작업본을 되돌리기(담당자가 되돌려 달라고 할 때). args {}", "args": {}},
    {"name": "hwp_live", "writes": True, "label": "기안기 명령", "doing": "기안기 화면에서 고치는 중",
     "desc": "열려 있는 기안기 화면에서 바로 하기(화면에 고친 것이 남아 있어 파일 고치기보다 나을 때). args {action, params}. action: "
             + "; ".join(f"{k}({v['desc']}: {', '.join(v['params'])})" for k, v in LIVE_ACTIONS.items())
             + ". field 는 hwp_fields 의 이름. 기안기가 닫혀 있으면 명령을 두었다가 열면 이어서 한다 — 바로 해야 하면 위 파일 도구를 쓴다",
     "args": {"action": "str", "params": "dict"}},
    {"name": "hwp_action", "writes": True, "label": "기안기 기능", "doing": "기안기 기능 쓰는 중",
     "desc": "열린 기안기의 기본 기능을 그대로 부르기(한컴 동작 이름·매개변수 항목 그대로, 단위만 mm·pt·#RRGGBB/색 이름). "
             "args {action, params: {항목: 값}, at}. at(자리 — 사람의 커서 자리에는 쓰지 않는다): {field: 필드, select: true(필드 글 블록)} | "
             "{find: 찾을 글, nth: n번째}(그 글을 블록으로) | {cell: 표 칸 필드, right: n, down: n}(칸 블록) | {move: 문서 처음|문서 끝}. "
             "글자 모양은 블록(field+select 또는 find), 표 동작은 표 칸 자리, 쪽 동작(PageSetup·PageNumPos·HeaderFooter)·AllReplace 는 at 없이 된다. "
             "그림은 InsertPicture {image: doc:<문서 id>|file:<파일 id>, width_mm}. 기안기가 닫혀 있으면 명령을 두었다가 열면 한다. action: "
             + _nat.describe(),
     "args": {"action": "str", "params": "dict", "at": "dict"}},
    {"name": "hwp_inspect", "writes": False, "label": "서식 확인", "doing": "커서 자리 서식 확인하는 중",
     "desc": "열린 기안기에서 지금 자리의 정보 읽기 — 커서 위치·필드·블록 글·글자 모양(글꼴·크기·굵게·색)·문단 모양(정렬·줄 간격·여백)·"
             "개요 번호·쪽 수·표 안인지·필드 목록·문서 글. args {at(없으면 담당자의 지금 커서 — 옮기지 않음), what: [pos, field, selection, char, "
             "para, heading, pages, table, fields, text]}",
     "args": {"at": "dict", "what": "list"}},
    {"name": "hwp_styles", "writes": False, "label": "스타일 목록", "doing": "스타일 목록 보는 중",
     "desc": "작업본의 스타일 목록(차례·이름·문단/글자) — hwp_action StyleShortcut1~10 이 목록의 1~10번째를 적용한다. args {}",
     "args": {}},
]
LABELS = {t["name"]: t["label"] for t in TOOLS}
DOING = {t["name"]: t.get("doing") or f"{t['label']} 중" for t in TOOLS}   # 작업 내역 진행 표시(「…하는 중」) — 담당자가 아는 말로(12-07)


SCATTER_MAX = 200                   # cells 한 번에 넣는 칸 수 상한 — 근거 색인을 한 번만 만들어 칸 대조가 싸졌다. 60 이면 12×10 표 하나를 세 걸음에 나눠 넣었다(12-22 v4 요청 40)


class EditTools:
    """HwpTools(이 대화의 작업본) 위에서 도는 편집 도구 실행부."""

    LIVE_WAIT = 12.0

    def __init__(self, hw):
        self.hw = hw
        self._stale: list[str] | None = None        # 표 수가 바뀌기 전 표 머리줄(옛 번호 차례) — 앞서 본 번호가 밀렸는지 가린다(11-13 8차)
        self._fresh: set[int] = set()               # 바뀐 뒤 다시 본 번호

    def _unit_column_fix(self, head: list[str], rows: list[list[str]], bad: list[str]) -> str:
        """머리줄이 「(천원)」「(만원)」「(백만원)」 인 열에 근거의 원 단위 금액을 그대로 넣어 막힌 칸 — 고칠 값을 보인다.
        41차 B 짧게(11-28): 집행액(천원) 열 합계 행에 집계 합계 51,600,000 을 다섯 번 넣다 막혀 합계 행이 빈 채로 끝났다(맞는 값 51,600)."""
        from decimal import Decimal
        from zzaimy.verify.numbers import scaled_values, _fmt
        get_ev = getattr(self.hw, "_gate_evidence", None)
        if not get_ev or not head:
            return ""
        try:
            money = set().union(*(scaled_values(e) for e in (get_ev() or []) if e))
        except Exception:
            return ""
        out = []
        for r in rows:
            for j, c in enumerate(r):
                m = re.search(r"[(（]\s*(천원|만원|백만원)\s*[)）]", head[j] if j < len(head) else "")
                if not m:
                    continue
                k = {"천원": 1000, "만원": 10000, "백만원": 1000000}[m.group(1)]
                for b in bad:
                    if not re.search(rf"(?<![\d.,]){re.escape(b)}(?![\d])", c):
                        continue
                    try:
                        d = Decimal(b.replace(",", ""))
                    except Exception:
                        continue
                    if d >= k and d % k == 0 and _fmt(d) in money:
                        out.append(f"「{(r[0] or '')[:16]}」 행 「{head[j][:16]}」 의 {b} 는 근거의 원 단위 금액 그대로다 — 이 열은 {m.group(1)} 단위라 「{int(d // k):,}」 로 넣는다")
        return (" [단위 셈 확인: " + "; ".join(dict.fromkeys(out[:4])) + "]") if out else ""

    def _table_grids(self, fid: int, key: str):
        """표 하나의 (머리, 칸 값, 다른 표 30개 칸 값) — 같은 파일(경로·크기·고친 시각)이면 한 번만 연다.
        떨어진 칸 여럿을 칸마다 대 볼 때 작업본(수 MB)을 칸마다 다시 열었다(12-22 v4 요청 40)."""
        path = Path(webhwp.get(self.hw.db, fid)["path"])
        st = path.stat()
        sig = (str(path), st.st_size, st.st_mtime_ns, key)
        hit = getattr(self, "_grids_cache", None)
        if hit and hit[0] == sig:
            return hit[1]
        doc_ = _Doc(path.read_bytes())
        tabs = list_tables(doc_)
        t = next((x for x in tabs if str(x.get("no")) == key), None)
        head = (t or {}).get("head", "").split(" | ") if t else []
        grid: dict = {}
        others_: list = []
        if t:
            grid = {(c["r"], c["c"]): str(c.get("text") or "") for c in ws._cells(_table_xml(doc_, t))}
            # 다른 표들 — 같은 이름 행을 묶어 더한 값(월별 표 → 프로그램별 합계 표)을 셈으로 확인하는 데(12-03 30차 F)
            others_ = [{(c["r"], c["c"]): str(c.get("text") or "") for c in ws._cells(_table_xml(doc_, x))} for x in [x for x in tabs if x is not t][:30]]
        self._grids_cache = (sig, (head, grid, others_))
        return head, grid, others_

    def _numbers_check(self, fid: int, name: str, a: dict) -> str | None:
        """표 만들기·표 고치기(set_cells)로 넣는 값을 본문과 같은 수치 관문에 대 본다 — 열 머리 단위(「금액(천원)」)도 함께 보도록
        머리줄을 붙인 마크다운 표로 만들어 넘긴다. 관문이 없는 호출부(hw.numbers_gate 없음)는 그대로 둔다."""
        gate = getattr(self.hw, "numbers_gate", None)
        if gate is not None and name == "hwp_replace":
            # 바꿀 글에 새로 든 수만 본다(찾을 글에 이미 있던 수·연도 바꾸기는 그대로) — 11-22 5차: 관문에 막힌 손셈 총액
            # 「108,600,000원·36.2%」 를 「확인 필요」 자리에 hwp_replace 로 넣어 그대로 남았다
            its = a.get("items") if isinstance(a.get("items"), list) else [a]
            pairs = [(str(x.get("find") or ""), str(x.get("replace") or "")) for x in its if isinstance(x, dict)]
            reps = [r for _, r in pairs if re.search(r"\d", r)]
            if not reps:
                return None
            why = gate("\n".join(reps))
            if not why:
                return None
            got = gate_bad(why)
            if not got:
                return why
            olds = " ".join(f for f, _ in pairs)
            left = [b for b in got[0] if not re.search(rf"(?<![\d.,]){re.escape(b)}(?![\d])", olds)]
            return ("근거에 없는 수치: " + ", ".join(left) + got[1]) if left else None
        if gate is None or name not in ("hwp_table_insert", "hwp_table_edit"):
            return None
        if name == "hwp_table_edit" and str(a.get("op") or "").strip() == "set_paragraph":
            return gate(str(a.get("text") or "")) if re.search(r"\d", str(a.get("text") or "")) else None   # 칸 안 문단도 본문과 같은 수치 관문
        if name == "hwp_table_edit" and isinstance(a.get("cells"), list) and not getattr(self, "_cells_gated", False):
            # cells 가 칸별 관문(_scattered_cells)을 거치지 않고 왔다(op 글자 꼴이 달라 그 길을 비켜 감 등) — 값을 모두 여기서 대 본다
            txt_ = "\n".join(str(x[2]) for x in a["cells"] if isinstance(x, list) and len(x) == 3)
            return gate(txt_) if re.search(r"\d", txt_) else None
        vals = a.get("values") if isinstance(a.get("values"), list) else []
        rows = [[str(x if x is not None else "") for x in (r if isinstance(r, list) else [r])] for r in vals]
        if not rows:
            return None
        if name == "hwp_table_edit":
            op_ = str(a.get("op") or "").strip()
            if op_ not in ("set_cells", "rebuild"):
                return None
            start = a.get("start") if isinstance(a.get("start"), list) else [1, 1]
            if op_ == "rebuild":                               # 본문 다시 짜기 — 머리줄 아래 첫 행부터 넣는 값과 같다
                try:
                    start = [int(a.get("head_rows") or 1) + 1, 1]
                except (TypeError, ValueError):
                    start = [2, 1]
            try:
                r0, c0 = int(start[0]), int(start[1])
            except (TypeError, ValueError, IndexError):
                r0, c0 = 1, 1
            head: list[str] = []
            grid: dict[tuple[int, int], str] = {}
            try:
                key = str(a.get("table") or "").lstrip("표")
                head, grid, others_ = self._table_grids(fid, key)
            except Exception:
                head, grid = [], {}
            new_vals = [c for r in rows for c in r]
            # 넣은 뒤의 행 모습으로 본다 — 지금 칸 값(목표·실적)에 새 값을 겹친다. 11-22 11차: 달성률 열만 넣자(start [2, 4])
            # 같은 행의 목표·실적이 관문에 보이지 않아 실적÷목표 비율이 「근거에 없는 수치」 로 막혔다
            if grid:
                ncol = max(c for _, c in grid) + 1
                full = []
                for i, r in enumerate(rows):
                    rr = r0 - 1 + i
                    cur = [grid.get((rr, j), "") for j in range(max(ncol, c0 - 1 + len(r)))]
                    for j, v in enumerate(r):
                        cur[c0 - 1 + j] = v
                    full.append(cur)
                if r0 <= 1:
                    head, rows = full[0], full[1:]
                else:
                    head = [grid.get((0, j), "") for j in range(len(full[0]))] or head
                    rows = full
            elif r0 <= 1:
                head, rows = [""] * (c0 - 1) + rows[0], rows[1:]
            else:
                rows = [[""] * (c0 - 1) + r for r in rows]
        else:
            head, rows = rows[0], rows[1:]
            new_vals = [c for r in rows for c in r]
        if not rows:
            return None
        verified = _verified_totals(grid if name == "hwp_table_edit" else {}, a, r0 if name == "hwp_table_edit" else 1,
                                    c0 if name == "hwp_table_edit" else 1, vals)
        grouped = _group_sums(rows, locals().get("others_") or []) if name == "hwp_table_edit" else set()
        if verified:
            # 같은 표 같은 열의 값을 더한 것과 꼭 맞는 합계 칸은 셈이 맞는 값이다 — 담당자가 고친 값(42→45)으로 다시 더한 합계 180 을
            # 「근거에 없는 수치」 로 막아 「직접 바꿔 달라」 고 넘겼다(12-03 29차 F). 그 칸만 관문에서 뺀다(다른 칸은 그대로 본다)
            rows = [[("" if (c.strip() and c.strip() in verified and r and _is_total_row(r)) else c) for c in r] for r in rows]
        if grouped:
            # 다른 표에서 같은 이름 행을 묶어 더한 값과 꼭 맞는 칸 — 셈을 코드가 확인했다(행 이름, 값)
            rows = [[("" if (r and (r[0].strip(), c.strip()) in grouped) else c) for c in r] for r in rows]
        if name == "hwp_table_edit" and grid and rows and r0 > 1:
            # 표의 합계 행을 셈 맥락으로 함께 — 칸 하나(「현장직무역량 | 2,028 | 20.28」 의 비중)만 보면 분모(합계 10,000)가 없어
            # 몫(%)이 「근거에 없는 수치」 로 막혔다(12-29 v4 1230 요청 38). 붙인 행의 값은 이번 쓰기 몫이 아니라 탓하지 않는다(mine)
            w_ = len(rows[0])
            done_ = set(range(r0 - 1, r0 - 1 + len(rows)))
            for rr_ in sorted({k[0] for k in grid}):
                if rr_ == 0 or rr_ in done_:
                    continue
                row_ = [grid.get((rr_, j), "") for j in range(w_)]
                lab_ = next((x.strip() for x in row_[:2] if x.strip()), "")
                if re.fullmatch(r"(?:총\s*)?(?:합\s*계|총\s*계)", lab_):
                    rows = rows + [row_]
        md = "\n".join("| " + " | ".join(c.replace("|", "/") for c in r) + " |" for r in [head, ["---"] * len(head)] + rows)
        why = gate(md)
        if why:
            # 걸린 수가 든 칸을 짚는다 — 어느 행인지 모르면 맞는 칸(4월 42명)을 지우거나 같은 값을 되풀이한다(11-22 5차: 5월 행에 옮겨 적은 42명)
            got = gate_bad(why)
            m = got is not None
            bad = got[0] if got else []
            # 이번에 넣는 칸에 든 수만 탓한다(이미 있던 칸 값은 이 쓰기의 몫이 아니다)
            mine = [b for b in bad if any(re.search(rf"(?<![\d.,]){re.escape(b)}(?![\d])", v) for v in new_vals)]
            if m and not mine:
                return None
            if m and len(mine) < len(bad):
                why = "근거에 없는 수치: " + ", ".join(mine) + got[1]
                bad = mine
            hits = []
            for r in rows:
                for c in r:
                    if any(re.search(rf"(?<![\d.,]){re.escape(b)}", c) for b in bad):
                        hits.append(f"「{(r[0] or next((x for x in r if x), ''))[:20]}」 행의 「{c[:30]}」")
            if hits:
                why += " 걸린 칸: " + ", ".join(dict.fromkeys(hits[:6])) + " — 이 칸만 근거의 값으로 바꾸거나 「확인 필요」 로 두고 나머지는 그대로 다시 넣는다."
                bad_cols = sorted({j for r in rows for j, c in enumerate(r) if any(re.search(rf"(?<![\d.,]){re.escape(b)}", c) for b in bad)})
                why += self._ledger_table([r[0] for r in rows if r], [head[j] for j in bad_cols if j < len(head)], head[0] if head else "")
                why += self._unit_column_fix(head, rows, bad)
            if name == "hwp_table_edit" and grid:
                why += _sum_in_wrong_row(grid, r0, c0, vals, bad, str(a.get("table") or ""))
            if name == "hwp_table_edit" and grid and any(_TOTAL_ROW.match(r[0] or "") for r in rows if r):
                # 합계 행이 걸렸으면 같은 열을 지금 값대로 더한 값을 알려 준다 — 손셈 169(42+58+45, 실제 145)를 되풀이하다
                # 「합계를 확정해 달라」 고 넘겼다(12-03 31차 F). 셈은 코드가 하고, 그 값으로 넣으면 관문이 셈을 확인해 통과시킨다
                sums_ = _column_sums(grid, r0, c0, vals)
                if sums_:
                    why += " 이 표 같은 열을 지금 값대로 더하면: " + ", ".join(f"{(head[j] if j < len(head) else str(j + 1) + '열')[:14]} {v}" for j, v in sums_.items()) + \
                           " — 합계 칸은 이 값으로 넣는다(같은 열 합과 꼭 맞는 합계는 셈이 확인돼 통과한다)."
            if name == "hwp_table_edit" and head and any(head):
                # 넣은 뒤 행을 열 머리와 함께 보인다 — 11-22 12차: 목표·달성률 두 값을 [2, 2] 부터 넣어 달성률이 실적 열에 들어가는 줄
                # 모르고 같은 쓰기를 되풀이해 걸음 한도에 닿았다(실적 9·31 은 집계에 나와 있었다)
                bad_rows = [r for r in rows if any(re.search(rf"(?<![\d.,]){re.escape(b)}", c) for b in bad for c in r)][:2]
                if bad_rows:
                    why += " 넣은 뒤 행: " + " / ".join(
                        "「" + " | ".join(f"{(head[j] if j < len(head) else '')[:10]}={c[:16]}" for j, c in enumerate(r)) + "」" for r in bad_rows
                    ) + " — 값이 맞는 열에 들어가는지 본다(빈 열을 건너뛰려면 그 열의 지금 값을 함께 넣는다)."
        if not why:
            self._placed = (rows, new_vals, head)           # 넣은 뒤 「다른 묶음 값」 경고를 붙이려고(막지 않는다 — 판단은 27B)
        return why

    def _misplaced(self, rows: list[list[str]], new_vals: list[str], head: list[str] | None = None) -> str | None:
        """이번에 넣는 수가 다른 묶음의 집계 값이면(분야 합계를 월 행에) 막는다 — fact_ledger.misplaced. 어느 값을 쓸지는 27B."""
        try:
            sid = getattr(self.hw, "sid", None)
            if sid is None:
                return None
            from zzaimy.app import fact_ledger as _fl
            nv = set(new_vals)
            said = str(getattr(self.hw, "request", "") or "")
            try:
                said += " " + " ".join(str(c.get("content") or "") for c in self.hw.db.list_chats(int(sid)) if c.get("role") == "user")
            except Exception:
                pass
            hits = _fl.misplaced(self.hw.db, int(sid), [[r[0]] + [c if c in nv else "" for c in r[1:]] for r in rows if r], said)
            part_ = ""
            try:
                hd_ = [str(c) for c in (head or [])]
                ph_ = _fl.partial_rows(self.hw.db, int(sid), [[r[0]] + [c if c in nv else "" for c in r[1:]] for r in rows if r], hd_) if hd_ else []
                if ph_:
                    part_ = " [달 합 확인] " + "; ".join(ph_[:-1][:5]) + " — " + ph_[-1] + "."
            except Exception:
                part_ = ""
            if not hits:
                return part_ or None
            return part_ + (" [확인] 넣은 값 가운데 다른 묶음의 집계 값과 같은 수가 있다: " + "; ".join(dict.fromkeys(hits[:5]))
                    + " — 우연히 같은 수일 수도 있다. 이 행(첫 칸 이름)의 값이 맞는지 근거와 대 보고, 틀렸으면 맞는 묶음으로 aggregate_facts 를 불러 고친다.")
        except Exception:
            return None

    def _ledger_hint(self, fid: int, a: dict) -> str:
        """「확인 필요」 를 넣은 열의 머리가 실적 장부에 수 값으로 모인 항목이면 집계로 채울 수 있다고 알린다.
        11-22 12차: 참여 인원을 모아 두고도 금액만 집계한 뒤 월별·분야별 참여 인원 칸을 모두 「확인 필요」 로 채웠다."""
        try:
            if str(a.get("op") or "").strip() != "set_cells":
                return ""
            vals = a.get("values") if isinstance(a.get("values"), list) else []
            r0, c0 = [int(x) for x in (a.get("start") or [1, 1])[:2]]
            cols = {c0 + j for r in vals for j, v in enumerate(r if isinstance(r, list) else [r]) if "확인 필요" in str(v or "")}
            if not cols:
                return ""
            sid = getattr(self.hw, "sid", None)
            if sid is None:
                return ""
            from zzaimy.app import fact_ledger as _fl
            recs = _fl.records(self.hw.db, int(sid))
            if not recs:
                return ""
            items = [k for k in (_fl.load(self.hw.db, int(sid)).get("items") or [])
                     if sum(1 for r in recs if _fl.number(r.get(k)) is not None) >= 2]
            doc_ = _Doc(Path(webhwp.get(self.hw.db, fid)["path"]).read_bytes())
            t = next((x for x in list_tables(doc_) if str(x.get("no")) == str(a.get("table") or "").lstrip("표")), None)
            if not t:
                return ""
            head = {c["c"] + 1: re.sub(r"\s*\(.*?\)\s*$", "", c["text"]).strip() for c in ws._cells(_table_xml(doc_, t)) if c["r"] == 0}
            labels = [c["text"] for c in ws._cells(_table_xml(doc_, t)) if c["c"] == 0 and c["r"] > 0]
            agg = self._ledger_table(labels, [h for c, h in head.items() if c in cols], head.get(1, ""))
            hit = [it for it in items if any(h and (h == it or h.startswith(it) or it.startswith(h)) for c, h in head.items() if c in cols)]
            if "묶어 보았다" in agg or "수 항목이 장부에 없다" in agg:
                return agg                                   # 행 이름대로 묶은 값(근거로 남음) 또는 더 모을 값 항목
            if not hit:
                return ""
            return (f" 「확인 필요」 를 넣은 열의 {', '.join('「' + h + '」' for h in hit[:3])} 은(는) 실적 장부에 수 값으로 모여 있다 — "
                    f"aggregate_facts {{group_by: [이 표의 행 기준], sum: [{hit[0]}]}} 결과로 채울 수 있다.")
        except Exception:
            return ""

    def _cross_total(self, fid: int, a: dict) -> str:
        """set_cells 로 쓴 표의 수 열 합이 머리가 같은 다른 표 합과 다르면 쓴 자리에서 알린다(doc_review.table_total_issues). 고칠지는 27B."""
        try:
            if str(a.get("op") or "").strip() != "set_cells" or not str(a.get("table") or "").lstrip("표").isdigit():
                return ""
            from zzaimy.app import doc_review as _dr
            from zzaimy.app import fact_ledger as _fl
            sid = getattr(self.hw, "sid", None)
            recs = _fl.records(self.hw.db, int(sid)) if sid is not None else None
            meta_ = webhwp.meta(self.hw.db, fid) or {}
            got = _dr.table_total_issues(Path(webhwp.get(self.hw.db, fid)["path"]).read_bytes(), int(str(a["table"]).lstrip("표")),
                                         recs, meta_.get("past_cells") or meta_.get("start_cells"))
            return (" [표끼리 합] " + got[0]) if got else ""
        except Exception:
            return ""

    def _ledger_table(self, labels: list[str], heads: list[str], label_head: str = "") -> str:
        """행 이름·열 머리로 실적 장부를 묶어 본 결과(fact_ledger.for_table) — 관문에 막힌 손셈·「확인 필요」 칸 자리에서 보인다."""
        try:
            sid = getattr(self.hw, "sid", None)
            if sid is None or not heads:
                return ""
            from zzaimy.app import fact_ledger as _fl
            return _fl.for_table(self.hw.db, int(sid), labels, heads, label_head)
        except Exception:
            return ""

    def _heads(self, fid: int) -> list[str]:
        try:
            return [t["head"] for t in list_tables(_Doc(Path(webhwp.get(self.hw.db, fid)["path"]).read_bytes()))]
        except Exception:
            return []

    def _stale_check(self, fid: int, a: dict) -> str:
        """앞에서 표를 넣거나 빼 번호가 밀렸는데 옛 번호로 부르면 막고 지금 번호를 알려 준다.
        8차: 요약본 표4 를 그림으로 바꾼 뒤 옛 표5(요약본 서식)를 부른다는 것이 지금 표5(다른 표)를 빼 버림."""
        if not self._stale:
            return ""
        at_ = a.get("at") if isinstance(a.get("at"), dict) else {}
        ref = a.get("table") if a.get("table") not in (None, "") else at_.get("table")
        if ref in (None, "") or isinstance(ref, dict):
            return ""
        import re as _re
        cur = None
        for k in [int(x) for x in _re.findall(r"\d+", str(ref))[:8]]:   # table: [4, 5] 처럼 여럿이면 하나하나
            if k in self._fresh or not 1 <= k <= len(self._stale):
                continue
            cur = cur if cur is not None else self._heads(fid)
            old = self._stale[k - 1]
            if k <= len(cur) and cur[k - 1] == old:
                continue
            if k <= len(cur) and not any(h == old for h in cur):
                continue                                     # 옛 머리가 어디에도 없다 — 밀린 것이 아니라 그 표의 머리 글을 고쳤다(12-05 54차 G: 표2 첫 행을
                                                             # 「확인 필요」 로 고친 뒤 같은 표2 를 부르자 「번호가 밀렸다」 로 여섯 번 막힘)
            return self._stale_msg(k, old, cur)
        return ""

    def _stale_msg(self, k: int, old: str, cur: list) -> str:
        js = [i + 1 for i, h in enumerate(cur) if h == old]
        j = min(js, key=lambda i: abs(i - k)) if js else None
        now = f"지금 표{k}는 「{cur[k - 1][:30]}」" if k <= len(cur) else f"지금 표는 {len(cur)}개뿐"
        where = f"지금 표{j}다" if j else "지금은 없다"
        return (f"넣지 않았다 — 앞에서 표를 넣거나 빼 표 번호가 밀렸다. 앞서 본 표{k}(「{old[:30]}」)는 {where}({now}). "
                "맞는 번호로 다시 부르거나 hwp_map 으로 다시 본다.")

    def _fid(self) -> int | None:
        return self.hw.fid()

    def run(self, name: str, a: dict) -> str:
        a = a if isinstance(a, dict) else {}
        if isinstance(a.get("op"), str) and a["op"] != a["op"].strip():
            # op 글자 꼴을 한 곳에서 맞춘다 — table_edit 는 앞뒤 빈칸을 떼고 읽는데 여기 점검(서식 표 지우기·서식 행 지우기·수치 관문)은
            # 그대로 비교해, 「 delete_table」 처럼 보내면 점검만 비켜 갔다(12-10 보안 검토)
            a = {**a, "op": a["op"].strip()}
        if (name == "hwp_table_edit" and str(a.get("op") or "").strip() == "set_cells" and isinstance(a.get("cells"), list) and a["cells"]
                and not getattr(self, "_cells_gated", False)):
            return self._scattered_cells(a)                 # 관문은 칸마다 거기서 — 표시는 인자가 아니라 이 객체에(모델이 꾸밀 수 없게)
        fid = self._fid()
        if not fid:
            return "이 대화에 한글 작업본이 없다 — hwp_forms → hwp_start."
        db, base = self.hw.db, self.hw.base
        ops = {"hwp_repeat_block": repeat_block, "hwp_page_setup": page_setup, "hwp_table_insert": table_insert, "hwp_table_edit": table_edit,
               "hwp_page_number": page_number, "hwp_header_footer": header_footer, "hwp_page_break": page_break,
               "hwp_text_style": text_style, "hwp_footnote": footnote, "hwp_toc_pages": toc_pages,
               "hwp_table_clone": table_clone, "hwp_clear": clear_items, "hwp_picture_remove": picture_remove}
        if name == "hwp_diagram":
            from zzaimy.app import diagram as _dg
            ledger_ = (webhwp.meta(db, fid) or {}).get("diagram_specs") or {}
            if not str(a.get("spec") or "").strip():          # 읽기 — 목록, 또는 그 도식의 지금 글(고칠 글의 바탕)
                try:
                    data_ = Path(webhwp.get(db, fid)["path"]).read_bytes()
                    ds_ = _dg.find(data_, ledger_)
                    if a.get("which") not in (None, "") and ds_:
                        d_ = _dg.pick(ds_, a.get("which"))
                        return (f"도식{d_['no']} 지금 글(고친 글 전체를 spec 으로 주어 which: {d_['no']} 로 다시 부른다):\n" + d_["spec"]
                                + "\n\n" + _dg.GUIDE)
                    return _dg.listing(data_, ledger_) + "\n" + _dg.GUIDE
                except (ValueError, OSError) as e:
                    return str(e)
            from zzaimy.app import webhwp_agent as _wa_
            han_ = _wa_.foreign_han(str(a.get("spec") or ""), None)
            if han_:
                # 도식 글은 본문 관문을 거치지 않아 「개편完成的 운영 정착」 이 그림 상자에 그대로 찍혔다(12-27 v4 1227 요청 14)
                return "그리지 않았다 — " + _wa_.han_note(han_).replace("본문에", "도식 글에").replace("그 줄만 고쳐 다시 쓴다", "그 칸 글만 고쳐 다시 그린다")
            ops["hwp_diagram"] = lambda d, a_: diagram_op(d, a_, ledger_)
        # 지금 번호를 다시 본 뒤(hwp_map·hwp_tables·hwp_clear 목록)의 번호는 지금 번호다 — 69차 F: 표를 지운 뒤 hwp_tables 로 다시 본
        # 표3(빈 표)을 지우려 하자 옛 차례로 「번호가 밀렸다」 고 막아 빈 표가 끝까지 남음
        if name == "hwp_map" or getattr(self.hw, "tables_seen", False) or (name == "hwp_clear" and a.get("list")):
            self._stale, self._fresh = None, set()
            try:
                self.hw.tables_seen = False
            except Exception:
                pass
        if name == "hwp_table_edit" and str(a.get("op") or "") == "delete_table":
            # 자동 누름틀(문단:N)만 든 표도 양식에 처음부터 있던 표(머리 글이 작업본을 만들 때 글에 있음)면 서식 표다 — 지우지 않는다
            try:
                st_ = {str(x) for x in ((webhwp.meta(db, fid) or {}).get("start_texts") or []) if str(x)}
                d_ = _Doc(Path(webhwp.get(db, fid)["path"]).read_bytes())
                t_ = _pick_table(d_, a.get("table"))
                tb_ = _Table(_table_xml(d_, t_))
                first_ = [_cell_text(tb_, 0, c).strip() for c in range(tb_.nc)]
                keys_ = [_ukey(x) for x in first_ if _ukey(x)]
                # 첫 칸과 머리 칸 절반 넘게가 양식 글(값 칸은 채워 바뀌었을 수 있다) — 새 표가 우연히 「날짜」 하나 같은 것은 아니다
                def _same_head(data_):
                    try:
                        dd = _Doc(data_)
                        n_ = 0
                        for x_ in list_tables(dd):
                            tx_ = _Table(_table_xml(dd, x_))
                            if [_ukey(_cell_text(tx_, 0, c)) for c in range(tx_.nc)] == [_ukey(x) for x in first_]:
                                n_ += 1
                        return n_
                    except Exception:
                        return 0
                sb_ = getattr(self.hw, "start_bytes", None)
                grew_ = bool(sb_ and sb_[0] == fid and sb_[1] and _same_head(d_.pack() if hasattr(d_, "pack") else Path(webhwp.get(db, fid)["path"]).read_bytes()) > _same_head(sb_[1]))
                # 이번 요청에서 같은 머리 표가 늘었으면 그 겹친 표는 지울 수 있다 — 새로 만든 표를 서식 표로 보고 막아 빈 표가 남았다(12-23 v4 재회차 요청 6)
                if st_ and keys_ and keys_[0] in st_ and 2 * sum(k_ in st_ for k_ in keys_) >= len(keys_) and not grew_:
                    return (f"바꾸지 않았다 — 표{t_['no']} 은 양식에 처음부터 있던 서식 표다(머리 「{' | '.join(first_)[:40]}」) — 지우지 않는다. "
                            "칸을 비우려면 set_cells 로 빈 값·「확인 필요」 를 넣는다. " + REBUILD_TIP + ".")
                    # 12-11 v4 11회차 요청 1: 견본 총괄표(「1. OOO」) 지우기가 거절되자 new_table 로 새 표를 붙이고 견본 표가 남았다
            except Exception:
                pass
        if name == "hwp_table_edit" and str(a.get("op") or "") == "delete_rows":
            # 서식 머리 행 아래 하나뿐인 값 행은 담당자가 지우라고 할 때만 지운다 — 비워 두라는 행을 지워 양식 꼴이 바뀌었다(12-08 대화 947)
            try:
                from zzaimy.app import doc_agent as _da
                head_ = orphaned_head(Path(webhwp.get(db, fid)["path"]).read_bytes(), a.get("table"), a.get("row"), a.get("count"))
                if head_ and not _da.consented(DELETE_CONSENT, str(getattr(self.hw, "request", "") or "")):
                    return (f"바꾸지 않았다 — {a.get('row')}행은 서식 머리 행(「{head_}」) 아래 하나뿐인 값 행이다. 담당자가 지우라고 하지 않은 양식 행은 "
                            "지우지 않는다 — 해당 없는 값이면 set_cells 로 그 행 칸을 빈 값으로 두고, 머리 칸이 값으로 덮였으면 양식 글로 되돌린다.")
            except Exception:
                pass
        if name == "hwp_table_edit" and str(a.get("op") or "") in ("split", "delete_cols"):
            # 양식 표의 칸 짜임(합친 칸·열)은 양식이 정한 자리다 — 담당자가 나누거나 지우라고 할 때만 바꾼다. 12-25 v4 1224b 요청 16:
            # 정원 감축 총괄표의 「2028~2030 누계」 합친 칸(값 하나)을 해마다 나누고 열을 지워 머리(미충원·결손·모수 열)까지 잃었다
            try:
                from zzaimy.app import doc_agent as _da
                st_ = {str(x) for x in ((webhwp.meta(db, fid) or {}).get("start_texts") or []) if str(x)}
                d_ = _Doc(Path(webhwp.get(db, fid)["path"]).read_bytes())
                tb_ = _Table(_table_xml(d_, _pick_table(d_, a.get("table"))))
                keys_ = [_ukey(_cell_text(tb_, 0, c).strip()) for c in range(tb_.nc)]
                keys_ = [k_ for k_ in dict.fromkeys(keys_) if k_]
                form_ = bool(st_ and keys_ and keys_[0] in st_ and 2 * sum(k_ in st_ for k_ in keys_) >= len(keys_))
                if form_ and not _da.consented(STRUCT_CONSENT, str(getattr(self.hw, "request", "") or "")):
                    return ("바꾸지 않았다 — 양식에 처음부터 있던 서식 표의 칸 짜임(합친 칸·열)은 양식이 정한 값 자리다. 여러 열에 걸친 합친 칸은 "
                            "그 열들을 묶은 값 하나(누계·합계·공통 값)를 넣는 자리이니 나누지 말고 값 하나를 set_cells 로 넣는다. "
                            "자료에 열마다 값이 따로 있어도 양식 자리대로 넣고, 짜임을 바꿔야 하면 담당자에게 묻는다.")
            except Exception:
                pass
        if name == "hwp_table_view" and self._stale is not None:
            import re as _re
            m_ = _re.search(r"\d+", str(a.get("table") if not isinstance(a.get("table"), dict) else ""))
            if m_:
                self._fresh.add(int(m_.group(0)))
        if name == "hwp_table_view":
            try:
                return table_view(Path(webhwp.get(db, fid)["path"]).read_bytes(), a)
            except EditError as e:
                return str(e)
        if name == "hwp_clear" and (a.get("list") or not a.get("ids")):
            st_ = (webhwp.meta(db, fid) or {}).get("start_texts")
            lt = leftovers_text(Path(webhwp.get(db, fid)["path"]).read_bytes(), start=st_)
            return (("남은 글(번호 「글」·「표N:행,열」):\n" + lt
                     + ("\n「새로 쓴 글」 표시는 이 작업본을 만든 뒤 사람·AURA 가 쓴 글이다 — 원래 문서의 지난 내용이 아니니 담당자 요청이 그 글을 비우라는 것인지 먼저 본다."
                        if "새로 쓴 글" in lt else "")) if lt else "남은 글이 없다.")
        if name == "hwp_map":
            try:
                return form_map(Path(webhwp.get(db, fid)["path"]).read_bytes(), a)
            except EditError as e:
                return str(e)
        if name == "hwp_replace" and a.get("replace") is None and not isinstance(a.get("items"), list):
            try:
                k = count_text(Path(webhwp.get(db, fid)["path"]).read_bytes(), str(a.get("find") or ""))
            except EditError as e:
                return str(e)
            try:
                spots_ = find_spots(Path(webhwp.get(db, fid)["path"]).read_bytes(), str(a.get("find") or "")) if k else []
            except Exception:
                spots_ = []
            return (f"「{str(a.get('find') or '')[:30]}」 {k}곳(글 조각 안에서 센 수)."
                    + ("\n자리(작업본):\n" + "\n".join(f"- {x}" for x in spots_) + ("\n- …" if k > len(spots_) else "") if spots_ else ""))
        if name == "hwp_replace" and (why_g := guide_box_body(a)):
            return why_g
        ops["hwp_replace"] = replace_text
        if name == "hwp_undo":
            out = undo(db, base, fid)
            self.hw.writes += 1
            return out
        if name == "hwp_live":
            return self.live(fid, a)
        if name == "hwp_action":
            return self.action(fid, a)
        if name == "hwp_inspect":
            return self.inspect(fid, a)
        if name == "hwp_styles":
            try:
                from zzaimy.app import webhwp_profile as _wp
                f_ = webhwp.get(db, fid)
                prof_ = _wp.summary(_wp.ensure(db, fid, f_["path"]))
                return styles_text(Path(f_["path"]).read_bytes()) + ("\n" + prof_ if prof_ else "")
            except (EditError, OSError) as e:
                return str(e)
        if name in _NATIVE_FIRST and editor_open(db, fid, 2):     # 기안기가 열려 있으면 파일 대신 기안기 동작으로(화면이 다시 불러오지 않게)
            try:
                return self.native(fid, *_NATIVE_FIRST[name](a))
            except (EditError, _nat.NativeError):
                pass                                                # 기안기 동작으로 못 옮기는 인자면 파일 도구로
        if name == "hwp_picture":
            try:
                refs_ = a.get("image") if isinstance(a.get("image"), list) else [a.get("image")]
                imgs_ = [self._image(str(r or "")) for r in refs_[:12]]
                img = imgs_ if len(imgs_) > 1 else imgs_[0]
            except EditError as e:
                return "넣지 않았다 — " + str(e)
            fn = lambda d: picture(d, img, a)
        elif name in ops:
            fn = lambda d: ops[name](d, a)
        else:
            return "모르는 도구."
        if name == "hwp_table_insert" and not a.get("new_table"):
            # 같은 절에 머리가 같은 빈 서식 표가 있으면 새 표를 붙이지 않고 그 표 칸에 넣는다(값 관문은 set_cells 그대로)
            # 11-23 14차: 서식 표가 빈 채 개요 표가 하나 더 붙고, 뒤 표 번호가 밀려 다음 set_cells 가 엉뚱한 표에 들어갔다
            sec0 = self._target_section(fid, name, a)
            vals0 = a.get("values") if isinstance(a.get("values"), list) else []
            rows0 = [[str(c if c is not None else "") for c in (r if isinstance(r, list) else [r])] for r in vals0]
            if isinstance(a.get("head"), list) and a.get("head"):
                rows0 = [[str(x) for x in a["head"]]] + rows0
            if sec0 and len(rows0) >= 2:
                try:
                    raw0 = Path(webhwp.get(db, fid)["path"]).read_bytes()
                    hit0 = form_table_for(raw0, sec0, rows0)
                    fit0 = fit_form_table(raw0, hit0["no"], rows0) if hit0 else None
                except Exception:
                    hit0 = fit0 = None
                if hit0 and fit0:
                    # 코드가 대신 넣지 않는다 — 어느 쪽이 맞는지는 27B 가 상황을 보고 정한다(11-23 사용자 「상황에 맞춰서 판별해가면서」)
                    call0 = json.dumps({"table": hit0["no"], "op": "set_cells", **fit0}, ensure_ascii=False)
                    return (f"아직 만들지 않았다 — 이 절에 머리가 같은 빈 서식 표 표{hit0['no']}가 있다. 서식 표를 채우는 것이 맞으면 "
                            f"hwp_table_edit {call0[:1500]} 를 부른다(행·열은 서식 표의 머리·행 이름에 맞춘 자리). "
                            "서식과 다른 새 표가 맞으면 같은 인자에 new_table: true 를 더해 다시 부른다.")
                if hit0:
                    # 머리가 겹치는 서식 표는 있는데 칸 자리를 못 맞춘 때(두 줄 머리 「명칭|예산」·미리 적힌 영역·과제 행)도 알린다 — 알림 없이
                    # 새 표가 붙어 양식의 산출내역 표가 빈 채 남았다(12-11 v4 10회차 요청 41·42: 표129·표133 옆에 새 표, 「서식 표라 지울 수 없음」)
                    return (f"아직 만들지 않았다 — 이 절에 머리가 비슷한 서식 표 표{hit0['no']}(「{hit0['head'][:40]}」, 채운 칸 {int(hit0['fill'] * 100)}%)가 있다. "
                            f"새 표를 만들면 서식 표가 빈 채 남고 서식 표는 지울 수 없다. hwp_table_view {{\"table\": {hit0['no']}}} 로 머리·행 이름을 보고 "
                            "hwp_table_edit(set_cells, 행이 모자라면 add_rows — 묶음 수가 자료와 다른 묶음 표면 op: rebuild 한 번에 본문을 자료대로)로 그 표를 채운다. 서식과 다른 새 표가 꼭 맞으면 같은 인자에 new_table: true 를 더해 다시 부른다.")
        if name == "hwp_table_insert" and a.get("new_table"):
            # new_table 이어도 같은 절의 견본 표(「1. OOO」 같은 견본 행이 든 서식 표)와 머리가 같으면 한 번은 알린다 — 견본 표는 지울 수 없어
            # 새 표 옆에 견본 표가 그대로 남았다(12-11 v4 회차 11 요청 1: 총괄표 견본 표17 뒤에 28행 새 표, 끝까지 「1. OOO」 남음)
            try:
                sec1 = self._target_section(fid, name, a)
                vals1 = a.get("values") if isinstance(a.get("values"), list) else []
                rows1 = [[str(c if c is not None else "") for c in (r if isinstance(r, list) else [r])] for r in vals1]
                if isinstance(a.get("head"), list) and a.get("head"):
                    rows1 = [[str(x) for x in a["head"]]] + rows1
                hit1 = None
                if sec1 and len(rows1) >= 2:
                    raw1 = Path(webhwp.get(db, fid)["path"]).read_bytes()
                    hit1 = form_table_for(raw1, sec1, rows1)
                    if hit1:
                        d1 = _Doc(raw1)
                        t1 = next((x for x in list_tables(d1) if x["no"] == hit1["no"]), None)
                        if not (t1 and re.search(r"O{3,}|○{3,}", _text(_table_xml(d1, t1)))):
                            hit1 = None
                warned1 = getattr(self, "_sample_warned", None)
                if warned1 is None:
                    warned1 = self._sample_warned = set()
                if hit1 and (fid, hit1["no"]) not in warned1:
                    warned1.add((fid, hit1["no"]))
                    return (f"아직 만들지 않았다 — 이 절의 표{hit1['no']}(「{hit1['head'][:40]}」)는 견본 행(OOO)이 든 서식 표다. 새 표를 붙이면 견본 표가 "
                            "그대로 남고 서식 표는 지울 수 없다. " + REBUILD_TIP + f" — hwp_table_edit {{\"table\": {hit1['no']}, \"op\": \"rebuild\", ...}}. "
                            "그래도 서식과 다른 새 표가 맞으면 같은 호출을 한 번 더 부른다.")
            except Exception:
                pass
        from zzaimy.app.step_timing import stage as _stage0
        with _stage0("편집 · 앞 점검"):
            stale_ = self._stale_check(fid, a)
        if stale_:
            return stale_
        why_ = self._numbers_check(fid, name, a)
        if why_:
            return "넣지 않았다 — " + why_
        from zzaimy.app.step_timing import stage as _stage
        with _stage("편집 · 앞 점검"):
            heads0 = self._heads(fid)
        try:
            self._data0 = Path(webhwp.get(db, fid)["path"]).read_bytes() if name in ("hwp_table_insert", "hwp_picture") else None
        except Exception:
            self._data0 = None
        if name == "hwp_picture_remove":
            keep_ = (webhwp.meta(db, fid) or {}).get("start_pics") or []
            if keep_:
                a = dict(a, _keep_pics=keep_)
        self.hw._mark(fid, LABELS.get(name, name))
        with _stage("편집 · 앞 점검"):
            sec_ = self._target_section(fid, name, a)          # 이 도구가 채우는 절 — 다 쓴 절의 빨간 안내 글을 끝낼 때 지우려고(quiet_hints)
        with _stage("편집 · 앞 점검"):
            wrong_ = self._wrong_section(fid, sec_) if name in ("hwp_table_insert", "hwp_table_edit") else ""
        if wrong_:
            return "넣지 않았다 — " + wrong_
        if sec_ and name in ("hwp_table_insert", "hwp_table_edit"):
            fn0 = fn

            def fn(d, _f=fn0, _s=sec_):                    # 표를 채운 절에 남은 양식의 빈 표도 함께 지운다(webhwp_write.drop_spare_form_tables)
                new_, summ_ = _f(d)
                try:
                    from zzaimy.app import webhwp_write as _w
                    new_ = _w.drop_spare_form_tables(new_, _s)
                except Exception:
                    pass
                return new_, summ_
        if name == "hwp_picture":
            fp0 = fn

            def fn(d, _f=fp0):                             # 같은 절에 이미 있는 그림은 다시 넣지 않는다(same_section_dups)
                new_, summ_ = _f(d)
                dups_ = same_section_dups(d, new_)
                if dups_:
                    raise EditError("이 그림은 이미 같은 절에 들어 있다: " + ", ".join(dups_[:4]) + " — 다시 넣지 않았다. 그 자리가 맞으면 "
                                    "그대로 두고 다음 걸음으로 간다. 자리·크기·설명을 바꾸려면 먼저 그 그림을 hwp_picture_remove 로 뺀 뒤 넣는다.")
                return new_, summ_
        fresh_clear = []
        if name == "hwp_clear" and a.get("ids"):
            try:                                            # 비우는 번호 가운데 이 작업본을 만든 뒤 새로 쓴 글 — 결과에 알린다(판단은 27B)
                st_ = set((webhwp.meta(db, fid) or {}).get("start_texts") or [])
                if st_:
                    want_ = {str(x).strip().replace(" ", "") for x in (a["ids"] if isinstance(a["ids"], list) else re.split(r"[,\s]+", str(a["ids"])))}
                    fresh_clear = [u["id"] for u in _units(_Doc(Path(webhwp.get(db, fid)["path"]).read_bytes()))
                                   if u["id"] in want_ and _ukey(u["text"]) and _ukey(u["text"]) not in st_]
            except Exception:
                fresh_clear = []
        out = apply(db, base, fid, fn, sid=getattr(self.hw, "sid", None))
        if name == "hwp_diagram" and not out.startswith(("바꾸지 않았다", "바뀐 것이 없다", "넣지 않았다")):
            remember_diagrams(db, fid)
        if fresh_clear and not out.startswith(("바꾸지 않았다", "바뀐 것이 없다", "넣지 않았다")):
            out += (f" [확인] 비운 곳 가운데 {len(fresh_clear)}곳({', '.join(fresh_clear[:6])})은 원래 문서에 없던, 이 작업본에 새로 쓴 글이었다 — "
                    "담당자가 비우라고 한 글이 아니면 hwp_undo 로 되돌린다.")
        if name == "hwp_table_edit" and not out.startswith(("바꾸지 않았다", "바뀐 것이 없다", "넣지 않았다")):
            out += free_form_note(a, (webhwp.meta(db, fid) or {}).get("start_texts") or [])
        if name in ("hwp_table_edit", "hwp_table_clone", "hwp_table_insert") and not out.startswith(("바꾸지 않았다", "바뀐 것이 없다", "넣지 않았다")):
            # 표를 쓰거나 고친 자리에서 바로 그 표가 보기 좋은지 검사해 붙인다 — 에이전트가 이어서 고친다(11-16 사용자)
            try:
                nos_ = [int(x) for x in re.findall(r"표(\d+)", out)] or ([int(a["table"])] if str(a.get("table") or "").isdigit() else [])
                if nos_:
                    with _stage("편집 · 표 보기 검사"):
                        no_ = nos_[-1] if name != "hwp_table_edit" else nos_[0]
                        chk_ = table_check_text(Path(webhwp.get(db, fid)["path"]).read_bytes(), no_)
                    out += chk_
                    seen_ = getattr(self, "_checks_seen", {})
                    if (str(a.get("op") or "") == "widths" and "문제 없음" not in chk_
                            and seen_.get(no_) == re.sub(r"\d", "", chk_)):
                        # 폭을 바꿔도 같은 지적 — 12-10 v4 요청 4: 19열 표 폭을 7번 바꿨다. 판단은 에이전트가, 사실만 알린다
                        out += (" [같은 지적] 열 폭을 바꾼 뒤에도 이 표의 보기 검사 결과가 같다 — 열 수가 많아 폭으로는 더 풀리지 않는다. "
                                "칸 글을 줄이거나(약어·줄임) 그대로 두고 넘어간다.")
                    seen_[no_] = re.sub(r"\d", "", chk_)
                    self._checks_seen = seen_
            except Exception:
                pass
        if name == "hwp_table_edit" and not out.startswith(("바꾸지 않았다", "바뀐 것이 없다", "넣지 않았다")):
            if self._stale is not None and str(a.get("table") or "").isdigit():
                self._fresh.add(int(a["table"]))              # 지금 번호로 고친 표 — 다음 부름도 지금 번호다
            with _stage("편집 · 뒤 점검"):
                out += self._ledger_hint(fid, a)
                out += self._cross_total(fid, a)
                out += self._one_cell_streak(a)
        if name == "hwp_table_insert" and not out.startswith(("바꾸지 않았다", "바뀐 것이 없다", "넣지 않았다")):
            out += body_cell_note(getattr(self, "_data0", None) or b"", a)
        if name == "hwp_picture" and not out.startswith(("바꾸지 않았다", "바뀐 것이 없다", "넣지 않았다")):
            out += caption_note(a.get("image"), a.get("captions"))
            out += caption_name_note(a.get("captions"), getattr(self, "_data0", None) or b"")
            try:
                out += dup_picture_note(getattr(self, "_data0", None) or b"", Path(webhwp.get(db, fid)["path"]).read_bytes())
            except Exception:
                pass
        placed_, self._placed = getattr(self, "_placed", None), None
        if placed_ and name in ("hwp_table_edit", "hwp_table_insert") and not out.startswith(("바꾸지 않았다", "바뀐 것이 없다", "넣지 않았다")):
            with _stage("편집 · 뒤 점검"):
                out += self._misplaced(*placed_) or ""
        with _stage("편집 · 뒤 점검"):
            heads1 = self._heads(fid)
        if heads0 and heads1 and len(heads0) != len(heads1):
            self._stale = heads0                           # 옛 번호 차례를 둔다 — 다음 부름이 옛 번호면 _stale_check 가 잡는다
            self._fresh = {int(x) for x in re.findall(r"표(\d+)", out)}   # 이 결과가 알려 준 번호(새로 만든 표)는 지금 번호다
            out += f" 표 수가 {len(heads0)}개에서 {len(heads1)}개로 바뀌어 뒤쪽 표 번호가 밀렸다 — 앞서 본 번호를 그대로 쓰지 않는다."
        if sec_ and name in ("hwp_table_edit", "hwp_table_insert") and not out.startswith(("바꾸지 않았다", "바뀐 것이 없다", "넣지 않았다")):
            # 표가 어느 절에 있는지 알린다 — 3절 지표를 4절 표에 넣고도 모르던 것(11-17). 맞는 절인지는 에이전트가 판단한다
            # 요청이 짚은 절(과 그 아래 절) 안이면 되돌리라는 말은 빼고 자리만 — 2.1 요청에서 2.1.1 표를 채울 때마다 「요청한 절이 아니면 되돌리고」
            # 가 붙었다(12-24 v4 회차 요청 32)
            try:
                from zzaimy.app import webhwp_agent as _wa_s
                ok_ = _wa_s.asked_sections(self.hw._doc_bytes() or b"", str(getattr(self.hw, "request", "") or ""))
            except Exception:
                ok_ = None
            if ok_ is not None and (sec_ in ok_ or re.sub(r"#\d+$", "", sec_) in ok_):
                out += f" 이 표는 요청한 「{sec_.split(':', 1)[-1]}」 절 안에 있다."
            else:
                out += f" 이 표는 「{sec_.split(':', 1)[-1]}」 절 안에 있다 — 요청한 절이 아니면 되돌리고 그 절의 표에 넣는다."
        if sec_ and not out.startswith(("바꾸지 않았다", "바뀐 것이 없다", "넣지 않았다")):
            note = getattr(self.hw, "note_filled", None)
            if note:
                note(fid, sec_)
        if name == "hwp_replace" and out.startswith("바꾸지 않았다") and "찾지 못했다" in out:
            try:                                                    # 이 글이 든 다른 작업본(허용 목록 안)을 알린다 — 없는 글로 되풀이하지 않게(11-09 대화 165)
                miss_ = str(a.get("find") or "") or next((str(x.get("find") if isinstance(x, dict) else x) for x in a.get("items") or []
                                                         if (x.get("find") if isinstance(x, dict) else x)), "")
                elsewhere = self.hw.docs_with_text(miss_) if miss_ else []
            except Exception:
                elsewhere = []
            if elsewhere:
                out += (" 이 글은 다른 작업본 " + ", ".join(f"「{d['name']}」(#{d['id']})" for d in elsewhere)
                        + " 에 있다 — 요청이 그 문서를 짚은 것이면 hwp_switch {doc} 로 바꾼 뒤 다시 한다.")
            else:
                out += " 이 대화·프로젝트의 다른 작업본에도 없다 — 다른 낱말로 되풀이하지 말고 finish 로 찾지 못했다고 알린다."
        if not out.startswith(("바꾸지 않았다", "바뀐 것이 없다", "작업본 파일", "공통 양식")):
            self.hw.writes += 1
            if name == "hwp_replace":
                self._sync_fields(fid)
        return out

    def _scattered_cells(self, a: dict) -> str:
        """떨어진 칸 여럿({cells: [[행, 열, 값], …]})을 한 걸음에. 수치 관문은 칸마다 먼저 보고(걸린 칸은 빼고 알림),
        통과한 칸은 table_edit(_cells_edit)이 메모리에서 함께 넣어 저장·다듬기·뒷점검은 한 번만 한다.
        12-10 v4: 한 행씩 건너뛴 칸(3·5·7…행) 20여 개를 칸마다 한 걸음씩(걸음 고르기 13초씩) 넣었다."""
        cells = a["cells"]
        if not all(isinstance(x, list) and len(x) == 3 for x in cells):
            return "바꾸지 않았다 — cells 는 [[행, 열, 값], …] 꼴이다(행·열은 1부터)."
        over = []
        if len(cells) > SCATTER_MAX:
            # 넘친 몫만 돌려보낸다 — 통째로 물리면 모델이 이미 만든 수백 칸을 처음부터 다시 써야 했다(12-30 v4 1232 요청 6: 교과목 표 두 번 물림)
            cells, over = cells[:SCATTER_MAX], cells[SCATTER_MAX:]
        over_note = (f"\n한 번에 {SCATTER_MAX}칸까지라 앞 {SCATTER_MAX}칸만 넣었다 — 뒤 {len(over)}칸({over[0][0]}행 {over[0][1]}열부터)은 "
                     "넣지 않았다. 그 칸들만 cells 로 다시 부른다(앞 칸은 다시 보내지 않는다).") if over else ""
        fid = self._fid()
        keep, held = [], []
        hold = getattr(self.hw, "evidence_hold", None)
        with (hold() if hold else contextlib.nullcontext()):    # 근거는 한 번만 만든다(칸마다 만들면 다른 요청까지 붙잡았다, 12-10)
            for r, c, v in cells:
                one = {k: x for k, x in a.items() if k not in ("cells", "start", "values")}
                one.update({"start": [r, c], "values": [[v]]})
                why = self._numbers_check(fid, "hwp_table_edit", one) if fid and re.search(r"\d", str(v)) else None
                if why:
                    held.append(f"{r}행 {c}열: 넣지 않았다 — {why[:200]}")
                else:
                    keep.append([r, c, v])
        if not keep:
            return "넣지 않았다 — 모든 칸이 수치 관문에 걸렸다:\n" + "\n".join(held[:12]) + over_note
        rest = {k: x for k, x in a.items() if k != "cells"}
        rest["cells"] = keep
        self._cells_gated = True
        try:
            out = self.run("hwp_table_edit", rest)
        finally:
            self._cells_gated = False
        return out + (("\n수치 관문에 걸려 뺀 칸:\n" + "\n".join(held)) if held else "") + over_note

    def _one_cell_streak(self, a: dict) -> str:
        """같은 표에 칸 하나만 넣는 set_cells 가 잇달아 셋째가 되면 한 번에 여러 행·칸을 넣는 꼴을 한 번 알린다.
        12-06 운영 819·889·875: 결과보고서 표 칸을 하나씩 채우다 걸음 한도에 닿았다(set_cells 는 여러 행을 한 번에 받는다)."""
        vals = a.get("values") if isinstance(a.get("values"), list) else []
        one = str(a.get("op") or "") == "set_cells" and len(vals) == 1 and (not isinstance(vals[0], list) or len(vals[0]) == 1)
        key = str(a.get("table") or "").lstrip("표")
        last = getattr(self, "_streak", ("", 0))
        n = last[1] + 1 if one and last[0] == key else (1 if one else 0)
        self._streak = (key, n)
        told = getattr(self, "_streak_told", set())
        if n < 3 or key in told:
            return ""
        told.add(key)
        self._streak_told = told
        return (f" · [한 번에 넣기] 표{key}에 칸 하나씩 넣는 부름이 {n}번 이어졌다 — 남은 칸은 한 번에 넣는다: "
                f"hwp_table_edit {{table: {key}, op: set_cells, start: [첫 행, 첫 열], values: [[행1 칸1, 행1 칸2], [행2 칸1, 행2 칸2], …]}}"
                "(그대로 둘 칸은 null). 떨어진 칸들은 {op: set_cells, cells: [[행, 열, 값], …]} 로 한 번에.")

    def _sync_fields(self, fid: int) -> None:
        """파일에서 글을 바꾼 뒤 공동 편집 칸 글 표를 파일에 맞춘다 — 표에 옛 글이 남아 있으면 다음 문서 저장의 덮어 쓰기(overlay)가
        바꾼 글을 옛 글로 되돌린다. 표에 있는 칸만 같은 칸 길(webhwp_coedit.put)로 — 열린 화면에도 그 칸이 바로 바뀐다."""
        from zzaimy.app import webhwp_coedit as ce
        from zzaimy.app import webhwp_write as ww
        db = self.hw.db
        try:
            vals = ww.field_values(Path(webhwp.get(db, fid)["path"]).read_bytes())
            st = ce.state(db, fid)
        except Exception:
            return
        diff = {k: vals[k] for k, v in st.items() if k in vals and ce.norm(vals[k]) != ce.norm(v.get("text", ""))}
        if diff:
            ce.put(db, fid, ce.AGENT, diff, client="aura-agent")

    _SEC_ASK = re.compile(r"(?:^|[\s「(])(\d{1,2})\.\s*[가-힣]|(\d{1,2})\s*절")

    def _wrong_section(self, fid: int, sec: str | None) -> str:
        """요청이 짚은 절(「3. 목표…」·「3절」)과 표 도구가 손대는 표의 절이 다르면 까닭 글 — 3절 지표를 4절 서식 표에 채우고
        3절 서식 표는 빈 채 남긴 것(11-17 포스터 예시). 요청이 절을 짚지 않았거나(문서 전체 점검) 그 절을 함께 짚었으면 빈 글."""
        if not sec:
            return ""
        want = {int(x or y) for x, y in self._SEC_ASK.findall(_nfc_text(getattr(self.hw, "request", "") or ""))}
        m = re.match(r"절:(\d{1,2})\.", sec)
        if not want or not m or int(m.group(1)) in want:
            return ""
        from zzaimy.app import webhwp_write as ww
        try:
            data = Path(webhwp.get(self.hw.db, fid)["path"]).read_bytes()
            mine = [t["no"] for t in list_tables(_Doc(data))
                    if (ww.section_before(data, t["sec"], t["s"]) or "").split(".")[0] in {f"절:{n}" for n in want}]
        except Exception:
            mine = []
        tail = (f" 그 절의 표는 {', '.join(f'표{n}' for n in mine)} 이다." if mine else " 그 절에는 표가 없으니 그 절 필드에 새 표를 넣는다.")
        return (f"요청은 {'·'.join(f'{n}.' for n in sorted(want))} 절인데 이 표는 「{sec.split(':', 1)[-1]}」 절에 있다." + tail)

    def show(self, name: str, a: dict) -> str:
        """진행 표시 — 어느 절의 표·그림에 무엇을 하는지(12-14 사용자 「어느 부분 하는지, 어떻게 되는지」). 모르면 기본 글."""
        base = DOING.get(name, "")
        try:
            if name in ("hwp_table_edit", "hwp_table_view", "hwp_table_insert", "hwp_picture"):
                fid = self.hw.fid() if hasattr(self.hw, "fid") else None
                sec = self._target_section(fid, "hwp_table_edit" if name == "hwp_table_view" else name, a) if fid else None
                where = f"「{_short_title(sec)}」 " if sec else ""
                if name == "hwp_table_edit":
                    return f"{where}표 · {_TABLE_OP_DOING.get(str(a.get('op') or ''), '고치는 중')}"
                if name == "hwp_table_view":
                    return f"{where}표 내용 보는 중"
                if name == "hwp_table_insert":
                    return f"{where}표 만드는 중"
                return f"{where}그림 넣는 중"
            if name in ("hwp_map",) and a.get("under"):
                return f"「{_short_title(a.get('under'))}」 구조 살피는 중"
        except Exception:
            pass
        return base

    def _target_section(self, fid: int, name: str, a: dict) -> str | None:
        """표 고치기·표 넣기·그림 넣기가 손대는 자리를 품은 절 필드 이름(모르면 None)."""
        from zzaimy.app import webhwp_write as ww
        try:
            data = Path(webhwp.get(self.hw.db, fid)["path"]).read_bytes()
            if name == "hwp_table_edit":
                t = _pick_table(_Doc(data), a.get("table"))
                return ww.section_before(data, t["sec"], t["s"])
            if name in ("hwp_table_insert", "hwp_picture"):
                at = a.get("at") if isinstance(a.get("at"), dict) else {}
                if at.get("field"):
                    fld = str(at["field"])
                    fld = (self.hw.resolve(fld) if hasattr(self.hw, "resolve") else None) or (fld if fld.startswith(("절:", "칸:")) else "절:" + fld)
                    return ww.section_of_field(data, fld)
                txt = at.get("after_text") or at.get("text") or at.get("before_text")
                if txt:
                    return ww.section_of_text(data, str(txt))
        except Exception:
            return None
        return None

    def _image(self, ref: str) -> bytes:
        db = self.hw.db
        m = re.fullmatch(r"(doc|file):(\d+)", ref.strip())
        if not m and ref.strip():
            # 파일 이름으로 짚은 그림(「image_011」「조직도.png」) — 프로젝트 문서·이 대화에 올린 파일에서 이름이 하나로 맞는 것(11-12 특성화 재현:
            # 담당자는 그림을 이름으로 부른다. 번호를 모르면 그림 자리를 글로 남겼다)
            # 반입은 파일 이름을 제목 꼴로 바꿔 둔다(「image_003.png」 → 「image 003」) — 확장자·빈칸·밑줄·붙임표를 떼고 견준다(11-13 4차 4단계: 이름으로 못 찾음)
            def _key(n: str) -> str:
                return re.sub(r"[\s_\-.·]+", "", re.sub(r"\.(png|jpe?g|gif|bmp|tiff?)$", "", Path(str(n or "")).name.strip(), flags=re.I)).lower()
            want = _key(ref)
            from zzaimy.app import storage as _st

            def _names(x: dict) -> set[str]:
                # 반입은 문서 이름을 본문 제목으로 바꾼다(그림이면 그림 속 글 「사업목표」) — 올릴 때 이름(identity.original_filename)도 본다(11-13 4차)
                try:
                    ident = json.loads(x.get("identity") or "{}") if isinstance(x.get("identity"), str) else (x.get("identity") or {})
                except ValueError:
                    ident = {}
                fn = str(x.get("filename") or "")
                return {_key(fn), _key(_st.title_of(fn)), _key(str(ident.get("original_filename") or ""))} - {""}
            pool = self.hw.project_docs() or []
            docs = [x for x in pool if want and want in _names(x)]
            if not docs and getattr(self.hw, "project", None) and (self.hw.project or {}).get("id"):
                # 같은 그림을 다른 프로젝트에 이미 들인 적이 있으면 이 프로젝트의 올림은 「같은 내용」 으로 그쪽 문서에 이어지고(실패 표시),
                # 목록에는 그쪽 문서(이름이 그림 속 글로 바뀐 것)만 보인다 — 이 프로젝트에 올린 줄(올릴 때 이름 그대로)에서 찾아 그 파일을 쓴다(11-13 5차)
                seen_ids = {int(y["id"]) for y in pool}
                # 열람 범위: 이 대화가 볼 수 있는 목록(pool)에 그 줄이나 그 줄이 이어진 문서가 있을 때만 — 아니면 읽지 않는다(fail closed)
                own = [x for x in db.list_documents(project_id=int(self.hw.project["id"]))
                       if want in _names(x) and int(x.get("project_id") or 0) == int(self.hw.project["id"])
                       and (int(x["id"]) in seen_ids or int(x.get("version_of") or 0) in seen_ids)]
                if len(own) == 1:
                    from zzaimy.app.webhwp_routes import _original_bytes

                    class _St0:
                        pass
                    _St0.db = db
                    try:
                        return _original_bytes(_St0, own[0])
                    except Exception:
                        pass
            docs = [next((y for y in pool if int(y["id"]) == int(x.get("version_of") or 0)), x)   # 같은 그림을 두 번 올린 것은 먼저 들인 것으로
                    if x.get("status") == "failed" and x.get("version_of") else x for x in docs]
            docs = list({int(x["id"]): x for x in docs}.values())
            if len(docs) == 1:
                m = re.fullmatch(r"(doc):(\d+)", f"doc:{docs[0]['id']}")
            else:
                rows = [r for r in db.list_files(session_id=self.hw.sid, limit=500)
                        if want and _key(str(r.get("name") or r.get("path") or "")) == want]
                if len(rows) == 1:
                    m = re.fullmatch(r"(file):(\d+)", f"file:{rows[0]['id']}")
                elif len(docs) + len(rows) > 1:
                    raise EditError(f"「{ref}」 이름의 그림이 여럿이다 — doc:<문서 id> 로 짚는다.")
        if not m:
            raise EditError("image 는 doc:<문서 id>, file:<파일 id>, 또는 프로젝트에 올린 그림 파일 이름이다.")
        if m.group(1) == "file":
            row = next((r for r in db.list_files(session_id=self.hw.sid, limit=500) if int(r["id"]) == int(m.group(2))), None)
            if not row or not Path(row["path"]).exists():
                raise EditError("이 대화에 올린 파일이 아니다.")
            return Path(row["path"]).read_bytes()
        d = next((x for x in self.hw.project_docs() or [] if int(x["id"]) == int(m.group(2))), None)
        if not d:
            raise EditError("이 대화에서 볼 수 있는 문서가 아니다.")
        from zzaimy.app.webhwp_routes import _original_bytes

        class _St:
            pass
        _St.db = db
        return _original_bytes(_St, d)

    def _stream(self, fid: int, field: str, text: str) -> bool:
        """칸 하나를 통째로 채우는 글이면 기안기 명령 대신 칸 공동 편집 길로 흘려 쓴다(webhwp_agent._stream_plain) — 명령은
        시킨 사람의 편집기에서 돌아 파일을 통째로 저장하고, 다른 화면은 새 판을 다시 불러와 글이 한순간에 떴다(10-26 시연)."""
        fn = getattr(self.hw, "_stream_plain", None)
        if not fn or not text.strip():
            return False
        try:
            if fn(fid, field, text):
                self.hw.writes += 1
                return True
        except Exception:
            return False
        return False

    def _body_write(self, fid: int, field: str, text: str) -> str:
        """빈 절에 화면으로 글 넣기 → 절 쓰기(hwp_write)와 같은 길. 화면 넣기는 글을 그대로 흘려 넣어 표·도식·정리·관문을 모두 건너뛰었다
        (12-14 시연: 간트 차트 도식 글 「- 멘토링 | ██ | ██」 가 평문으로, 3절 본문만 다른 문단 모양으로). 절이 아니거나 비어 있지 않으면 빈 글."""
        if not field or not text.strip():
            return ""
        try:
            fixed = _resolve_step_fields(self.hw.db, fid, [["field", field]])[0][1]
        except Exception:
            fixed = field
        if not str(fixed).startswith("절:") or not hasattr(self.hw, "write"):
            return ""
        try:
            from zzaimy.app import webhwp_coedit as ce_
            cur = (ce_.state(self.hw.db, fid, [str(fixed)]).get(str(fixed)) or {}).get("text", "")
        except Exception:
            return ""
        if str(cur or "").strip():
            # 이미 글이 있는 절에 여러 문단을 화면으로 넣기 = 절 잇기. 관문(겹친 문장·한자·표 되풀이)에 막힌 글을 InsertText 로 돌려
            # 기안기 줄에 걸어 두었다(12-25 v4 1224b 요청 14) — 같은 쓰기 길(append)로 보낸다. 한 줄 짧은 넣기만 화면으로
            if "\n" not in text.strip() and len(text) < 300:
                return ""
            return str(self.hw.write({"field": fixed, "text": text, "append": True}) or "")
        return str(self.hw.write({"field": fixed, "text": text}) or "")

    def live(self, fid: int, a: dict) -> str:
        db = self.hw.db
        p_ = a.get("params") if isinstance(a.get("params"), dict) else {}
        # 화면에 바로 넣는 글도 파일 도구와 같은 수치 관문을 거친다 — 11-23 24차: 관문에 막힌 「총 사업비 12,000천원」(근거는 1억 2천만 원)을
        # hwp_live insert_text 로 넣어 그대로 남았다(관문을 돌아가는 길이었다)
        gate = getattr(self.hw, "numbers_gate", None)
        txt_ = " ".join(str(v) for k, v in p_.items() if k in ("text", "replace", "value", "values") and v is not None)
        if gate is not None and re.search(r"\d", txt_):
            why = gate(txt_)
            if why:
                return f"넣지 않았다 — {why}"
        if p_.get("field"):                                 # 접두사 없이 쓴 이름(「2. 코드 설명」)도 실제 필드 이름으로(11-28)
            fixed = _resolve_step_fields(db, fid, [["field", str(p_["field"])]])[0][1]
            if fixed != p_["field"]:
                p_ = dict(p_, field=fixed)
                a = dict(a, params=p_)
        if a.get("action") == "insert_text" and (via_ := self._body_write(fid, str(p_.get("field") or ""), str(p_.get("text") or ""))):
            return via_
        if a.get("action") == "insert_text" and p_.get("field") and p_.get("text"):
            from zzaimy.app import webhwp_coedit as ce_
            cur = (ce_.state(db, fid, [str(p_["field"])]).get(str(p_["field"])) or {}).get("text", "")
            if not str(cur or "").strip() and self._stream(fid, str(p_["field"]), str(p_["text"])):   # 빈 칸에 넣기 = 칸 채우기
                return f"「{p_['field']}」 칸에 글을 넣었다(열린 화면에 흘려 씀)."
        try:
            c = push(db, fid, str(a.get("action") or ""), a.get("params") if isinstance(a.get("params"), dict) else {})
        except EditError as e:
            return "보내지 않았다 — " + str(e)
        self.hw._mark(fid, f"기안기 · {c['label']}")
        if not editor_open(db, fid):
            return (f"기안기를 열면 이어서 합니다 — 「{c['label']}」 명령을 줄에 두었다(10분 안에 열면 실행). "
                    "지금 바로 파일에 반영해야 하면 hwp_page_setup·hwp_table_edit 같은 파일 도구를 쓴다.")
        end = time.time() + self.LIVE_WAIT
        while time.time() < end:
            st = status(db, fid, c["id"])
            if st.get("status") in ("done", "error"):
                self.hw.writes += 1
                return (f"기안기에서 「{c['label']}」 을 했다" if st["status"] == "done" else f"바꾸지 않았다 — 기안기에서 「{c['label']}」 이 안 됐다") + \
                    (f" — {st.get('result')}" if st.get("result") else "") + "." + _live_fail_hint(st)
            time.sleep(0.5)
        return f"기안기에 「{c['label']}」 명령을 보냈다 — 아직 결과가 오지 않았다(화면이 바쁘면 곧 실행된다)."

    # ── 기안기 기본 기능(webhwp_native) ──
    def _wait(self, fid: int, c: dict) -> dict:
        db = self.hw.db
        end = time.time() + self.LIVE_WAIT
        while time.time() < end:
            st = status(db, fid, c["id"])
            if st.get("status") in ("done", "error"):
                return st
            time.sleep(0.4)
        return {}

    def _send(self, fid: int, action: str, label: str, steps: list, field: str, params: dict, *, writes: bool = True,
              asset: bytes | None = None) -> tuple[dict | None, str]:
        db = self.hw.db
        who = lease_block(db, fid, field, self.hw.owner) if writes else ""
        if who:
            where = f"「{field}」 칸" if field else "문서 구조(칸 밖 본문·쪽 설정)"
            return None, f"하지 않았다 — {who} 님이 {where}을 편집 중이다. 그 사람이 마치면 다시 하거나 담당자에게 묻는다."
        try:
            c = push(db, fid, action, params, steps=steps, label=label, runner=2, owner=self.hw.owner, asset=asset, base=self.hw.base)
        except EditError as e:
            return None, "보내지 않았다 — " + str(e)
        if writes:
            self.hw._mark(fid, field or f"기안기 · {label}")   # 칸이 있으면 칸 이름 — 머리줄이 「「기안기 · 글 넣기」 을 쓰는 중」 이었다(10-26)
        if not editor_open(db, fid, 2):
            return c, (f"기안기를 열면 이어서 합니다 — 「{label}」 명령을 줄에 두었다(10분 안에 열면 실행). "
                       "바로 파일에 반영해야 하면 hwp_page_setup·hwp_table_edit 같은 파일 도구를 쓴다.")
        return c, ""

    def native(self, fid: int, action: str, params: dict, at=None, picture=None, asset=None) -> str:
        steps, field = _nat.steps_for(action, params, at, picture)
        label = _nat.NATIVE[action]["label"]
        if action == "InsertText" and field and isinstance(params, dict) and (via_ := self._body_write(fid, field, str(params.get("Text") or ""))):
            return via_
        if action == "InsertText" and field and isinstance(at, dict) and at.get("select") and isinstance(params, dict) \
                and self._stream(fid, field, str(params.get("Text") or "")):
            return f"「{field}」 칸에 글을 넣었다(열린 화면에 흘려 씀)."
        c, msg = self._send(fid, action, label, steps, field, {"params": params, "at": at}, asset=asset)
        if c is None or msg:
            return msg
        st = self._wait(fid, c)
        if not st:
            return f"기안기에 「{label}」 명령을 보냈다 — 아직 결과가 오지 않았다(화면이 바쁘면 곧 실행된다)."
        self.hw.writes += 1
        return (f"기안기에서 「{label}」 을 했다" if st["status"] == "done" else f"바꾸지 않았다 — 기안기에서 「{label}」 이 안 됐다") + \
            (f" — {st.get('result')}" if st.get("result") else "") + "." + _live_fail_hint(st)

    def action(self, fid: int, a: dict) -> str:
        name = str(a.get("action") or "")
        params = a.get("params") if isinstance(a.get("params"), dict) else ({} if a.get("params") in (None, "") else a.get("params"))
        at = a.get("at")
        if name == "InsertText" and not (isinstance(at, dict) and (at.get("field") or at.get("select"))):
            # 자리를 짚지 않은 글 넣기는 열린 화면의 커서 자리에 들어간다 — 어디인지 몰라 느낀 점 문단 대신 엉뚱한 곳에 들어갔다(12-03 시나리오 A)
            return ("넣지 않았다 — 자리(at.field)를 짚지 않은 글 넣기는 화면 커서 자리에 들어가 어디에 들어갈지 모른다. "
                    "표 칸의 문단은 hwp_table_edit set_paragraph(hwp_table_view cell 로 문단 번호를 본다), 절 본문은 hwp_write·hwp_revise 로 쓴다.")
        gate = getattr(self.hw, "numbers_gate", None)
        if gate is not None and isinstance(params, dict):          # 글 넣기·바꾸기(InsertText·AllReplace)의 글도 수치 관문으로(hwp_live 와 같이)
            txt_ = " ".join(str(v) for k, v in params.items() if str(k).lower() in ("text", "replacestring", "replace") and v is not None)
            if re.search(r"\d", txt_):
                why = gate(txt_)
                if why:
                    return f"넣지 않았다 — {why}"
        try:
            if name == "InsertPicture":
                if not isinstance(params, dict):
                    raise _nat.NativeError("params 는 {image, width_mm} 꼴이다.")
                img = self._image(str(params.get("image") or ""))
                if len(img) > MAX_IMAGE:
                    raise EditError("그림이 너무 크다(8MB 까지).")
                if not hf.image_kind(img):
                    raise EditError("그림 파일(png·jpg·gif·bmp)이 아니다.")
                w = _nat.convert("width_mm", ("int", 5, 400), int(round(_nat._num(params.get("width_mm") or 80, "width_mm"))))
                px = hf._image_px(img)
                h = params.get("height_mm")
                h = _nat._num(h, "height_mm") if h not in (None, "") else (w * px[1] / px[0] if px and px[0] else w * 0.75)
                if not 1 <= h <= 1000:
                    raise _nat.NativeError("height_mm 는 1~1000mm 다.")
                return self.native(fid, name, {}, at, (w, h), asset=img)
            return self.native(fid, name, params, at)
        except (EditError, _nat.NativeError) as e:
            return "보내지 않았다 — " + str(e)

    def inspect(self, fid: int, a: dict) -> str:
        try:
            steps, field = _nat.read_steps(a.get("at"), a.get("what") if isinstance(a.get("what"), list) else None)
        except _nat.NativeError as e:
            return "읽지 않았다 — " + str(e)
        c, msg = self._send(fid, "read", "기안기 보기", steps, field, {"at": a.get("at")}, writes=False)
        if c is None:
            return msg
        if msg:                                         # 닫혀 있으면 읽기 명령은 두지 않는다
            drop(self.hw.db, fid, c["id"], "기안기가 닫혀 있어 읽지 않음")
            return "기안기가 열려 있지 않아 읽지 못했다 — 파일 기준 정보는 hwp_fields·hwp_tables·hwp_styles 로 본다."
        st = self._wait(fid, c)
        if not st:
            return "기안기에 읽기를 보냈다 — 아직 답이 없다."
        if st["status"] != "done":
            return "읽지 못했다 — " + str(st.get("result") or "")
        return "기안기에서 읽은 것: " + json.dumps(st.get("data") or {}, ensure_ascii=False)[:4000]


def doc_tools(hw, Tool) -> list:
    """main.py 의 문서 에이전트 도구 목록에 붙일 Tool 들 — Tool 은 doc_agent.Tool."""
    et = EditTools(hw)
    try:
        hw.edit_tools = et                       # hwp_write 가 표 칸 번호(「표2:4,1」)를 받으면 같은 실행부로 넘긴다(옛 번호 차례 상태를 함께 쓰게)
    except Exception:
        pass
    return [Tool(t["name"], t["desc"], (lambda n: lambda a: et.run(n, a))(t["name"]), writes=t["writes"],
                 show=(lambda n: lambda a: et.show(n, a))(t["name"])) for t in TOOLS]


def guide_box_body(a: dict) -> str | None:
    """작성방법 안내 상자 글을 본문으로 바꿔 넣는 hwp_replace — 본문이 점선 안내 상자 안에 들어간다(12-14 사용자: 1절 본문이 상자 안).
    안내를 고치는 것(바꿀 글도 【…】 안내)이나 짧은 손질은 그대로."""
    its = a.get("items") if isinstance(a.get("items"), list) else [a]
    for x in its:
        if not isinstance(x, dict):
            continue
        f_, r_ = str(x.get("find") or ""), str(x.get("replace") or "")
        if re.match(r"\s*【\s*(?:작성\s*방법|작성\s*요령|작성\s*안내)", f_) and len(r_.strip()) > 40 and not re.match(r"\s*【", r_):
            return ("바꾸지 않았다 — 「【작성방법】…」 은 점선 안내 상자 안의 글이라 여기에 본문을 넣으면 본문이 상자 안에 들어간다. "
                    "본문은 그 절에 hwp_write {field: \"절:…\", text} 로 쓴다(안내 상자는 마칠 때 정리된다).")
    return None


_TABLE_OP_DOING = {"set_cells": "칸 채우는 중", "set_paragraph": "칸 글 고치는 중", "add_rows": "행 늘리는 중", "delete_rows": "행 지우는 중",
                   "add_cols": "열 늘리는 중", "delete_cols": "열 지우는 중", "merge": "칸 합치는 중", "split": "칸 나누는 중",
                   "widths": "열 너비 맞추는 중", "rebuild": "다시 짜는 중", "delete_table": "지우는 중", "head": "머리줄 고치는 중"}


def _short_title(t: str, n: int = 22) -> str:
    t = re.sub(r"#\d+$", "", str(t or "").split(":", 1)[-1]).strip()
    return t if len(t) <= n else t[:n - 1] + "…"


def table_texts(data: bytes) -> set:
    """문서의 표마다 글 — 요청 시작 때 것과 견줘 이번에 손댄 표를 가린다(drop_blank_rows keep_texts)."""
    try:
        doc = _Doc(data)
        return {_text(_table_xml(doc, t)) for t in list_tables(doc)}
    except Exception:
        return set()
