"""원본 한글(.hwp) 의 쪽 첫머리를 기안기가 바꾼 hwpx 에 되살린다(12-09 캡스톤 결과보고서).

기안기 변환 서버(webhwp_convert.to_hwpx)는 hwp 의 쪽 나누기(문단 머리의 나누기 종류)는 대체로 옮기지만, 원본이 쪽을 넘긴 다른 길은
잃는다. 양식은 빈 줄을 채워 「[붙임 2] 지출증빙서류」 를 다음 쪽으로 밀거나, 표지 표가 쪽을 다 채워 「1. 개요」 가 다음 쪽에서
시작하게 만든다. 이런 쪽 첫머리는 원본 파일의 줄 배치(문단마다 저장된 줄의 세로 자리, PARA_LINE_SEG)에만 남는다. 작업본에
글을 채우면 앞 쪽 길이가 바뀌어 제목은 윗 쪽에, 표는 아래 쪽에 놓이거나 표지 쪽 아래에 「1. 개요」 가 섞였다.

여기서는 원본 hwp 를 직접 읽어 맨 바깥(1단계) 문단 가운데 쪽 첫머리를 찾고, 차례·글로 짝지은 hwpx 문단에 pageBreak="1" 을 건다.
- 명시 나누기: 문단 머리 나누기 종류의 쪽(0x04)·구역(0x01). 다단 구역이면 단(0x08)·다단(0x02) 나누기는 columnBreak 로.
- 줄 배치 쪽 첫머리: 한 단 구역에서 첫 줄 세로 자리가 0 으로 돌아간 문단 가운데 바로 앞 문단이 빈 줄(채움)이거나 표·개체 문단인 것.
  앞 문단이 글이면 글이 흘러 넘긴 자리라 걸지 않는다(채운 뒤에는 쪽 자리가 달라진다).
- 짝: 글(공백 뺀)과 표 유무로 차례 맞추기(difflib). 같은 길이로 바뀐 덩어리는 차례로 짝. 원본 문단이 작업본에서 빠졌으면
  뒤 문단 몇 개 안에서 짝을 찾는다. 짝이 없으면 건너뛴다.
- 이미 쪽 첫머리인 자리(그 문단이나 앞뒤 빈 줄 덩이에 pageBreak 가 있음, 구역 첫 문단)는 다시 걸지 않는다 — 빈 쪽이 생기지 않게.
- 쪽 나누기를 건 문단 바로 앞의 채움 빈 줄(쓸 자리 필드·조판 부호가 없는 것)은 뺀다. 원본 쪽 모양은 같고, 앞 쪽 글이 늘어도
  빈 줄만 다음 쪽으로 넘쳐 빈 쪽이 생기지 않는다.
"""
from __future__ import annotations

import difflib
import io
import re
import struct
import zipfile
import zlib
from dataclasses import dataclass, field

TAG_PARA_HEADER = 66
TAG_PARA_TEXT = 67
TAG_PARA_LINE_SEG = 69
TAG_CTRL_HEADER = 71

BRK_SECTION = 0x01
BRK_COLUMNS = 0x02      # 다단 나누기
BRK_PAGE = 0x04
BRK_COLUMN = 0x08       # 단 나누기

_EXT_CTRL = {1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23}   # 글자 8개(16바이트)를 차지하는 조판 부호
_OBJ_CTRLS = {"tbl ", "gso ", "eqed", "$pic", "$rec", "$ell", "$lin", "$con", "$col"}
FORWARD_MAX = 3         # 원본 문단이 작업본에서 빠졌을 때 뒤로 몇 문단까지 짝을 찾나


@dataclass
class HwpPara:
    """원본 hwp 맨 바깥 문단 하나."""
    text: str = ""
    brk: int = 0                     # 문단 머리 나누기 종류(0x01 구역·0x02 다단·0x04 쪽·0x08 단)
    vpos: list[int] = field(default_factory=list)     # 줄마다 세로 자리(첫 줄부터)
    objs: list[str] = field(default_factory=list)     # 문단에 든 조판 부호(tbl·secd·cold …)
    cols: int = 1                    # 이 문단이 단 정의(cold)를 품었으면 그 단 수, 아니면 1

    @property
    def has_obj(self) -> bool:
        return any(o in _OBJ_CTRLS for o in self.objs)

    @property
    def blank(self) -> bool:
        return not self.text.strip() and not self.has_obj


def records(raw: bytes):
    """레코드 줄(압축 푼 BodyText/SectionN·DocInfo) → (tag, level, data) 차례."""
    i, n = 0, len(raw)
    while i + 4 <= n:
        h = struct.unpack_from("<I", raw, i)[0]
        i += 4
        tag, lv, sz = h & 0x3FF, (h >> 10) & 0x3FF, h >> 20
        if sz == 0xFFF:
            if i + 4 > n:
                return
            sz = struct.unpack_from("<I", raw, i)[0]
            i += 4
        yield tag, lv, raw[i:i + sz]
        i += sz


def para_text(b: bytes) -> str:
    """PARA_TEXT → 글(조판 부호 빼고, 탭은 \\t)."""
    out, j = [], 0
    while j + 2 <= len(b):
        c = struct.unpack_from("<H", b, j)[0]
        if c in _EXT_CTRL:
            j += 16
            if c == 9:
                out.append("\t")
            continue
        j += 2
        if c >= 32:
            out.append(chr(c))
    return "".join(out)


def section_paras(raw: bytes) -> list[HwpPara]:
    """구역 레코드 줄 → 맨 바깥(1단계) 문단 목록. 표 칸·글상자·메모 안 문단(2단계 이상)은 뺀다."""
    out: list[HwpPara] = []
    cur: HwpPara | None = None
    for tag, lv, d in records(raw):
        if tag == TAG_PARA_HEADER and lv == 0:
            cur = HwpPara(brk=d[11] if len(d) > 11 else 0)
            out.append(cur)
        elif cur is None:
            continue
        elif lv == 1 and tag == TAG_PARA_TEXT:
            cur.text = para_text(d)
        elif lv == 1 and tag == TAG_PARA_LINE_SEG:
            cur.vpos = [struct.unpack_from("<i", d, o + 4)[0] for o in range(0, len(d) - 35, 36)]
        elif lv == 1 and tag == TAG_CTRL_HEADER and len(d) >= 4:
            cid = d[:4][::-1].decode("latin-1")
            cur.objs.append(cid)
            if cid == "cold" and len(d) >= 6:
                cur.cols = max(1, (struct.unpack_from("<H", d, 4)[0] >> 2) & 0xFF)
    return out


def hwp_sections(data: bytes) -> list[list[HwpPara]]:
    """hwp 바이트 → 구역마다 맨 바깥 문단 목록. 배포용(ViewText)·암호 문서처럼 본문을 못 읽으면 빈 목록."""
    import olefile
    if not olefile.isOleFile(io.BytesIO(data)):
        return []
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        if not ole.exists("FileHeader"):
            return []
        fh = ole.openstream("FileHeader").read()
        flags = struct.unpack_from("<I", fh, 36)[0] if len(fh) >= 40 else 0
        if flags & 0x06:                                    # 암호·배포용 — BodyText 가 아니거나 풀 수 없다
            return []
        names = sorted((e for e in ole.listdir() if len(e) == 2 and e[0] == "BodyText" and re.fullmatch(r"Section\d+", e[1])),
                       key=lambda e: int(e[1][7:]))
        out = []
        for e in names:
            raw = ole.openstream("/".join(e)).read()
            if flags & 1:
                # 압축 폭탄 막기(보안 검토) — 구역 하나 64MB 까지만 풀고, 넘으면 쪽 첫머리 되살리기를 건너뛴다
                try:
                    d_ = zlib.decompressobj(-15)
                    raw = d_.decompress(raw, 64 * 1024 * 1024)
                    if d_.unconsumed_tail:
                        return []
                except zlib.error:
                    return []
            out.append(section_paras(raw))
        return out


def page_starts(paras: list[HwpPara]) -> list[tuple[int, str]]:
    """구역 하나의 쪽·단 첫머리 → [(문단 차례, 갈래)]. 갈래: 쪽(명시 쪽·구역 나누기)·배치(줄 배치로 쪽이 넘어간 자리)·단."""
    multi = any(p.cols > 1 for p in paras)
    out: list[tuple[int, str]] = []
    for i, p in enumerate(paras):
        if i == 0:
            continue                                        # 구역 첫 문단은 늘 새 쪽
        if p.brk & (BRK_PAGE | BRK_SECTION):
            out.append((i, "쪽"))
        elif multi and p.brk & (BRK_COLUMN | BRK_COLUMNS):
            out.append((i, "단"))                           # 한 단 구역의 단 나누기는 뜻이 없다
        elif not multi and p.vpos and p.vpos[0] == 0:
            prev = paras[i - 1]
            if prev.vpos and max(prev.vpos) > 0 and (prev.blank or prev.has_obj):
                out.append((i, "배치"))
    return out


# ── hwpx 쪽 ──
_P_OPEN = re.compile(r"<hp:p\b[^>]*?(/?)>|</hp:p>")
_OUTER_TOK = re.compile(r"<hp:(tbl|subList|pic|rect|ellipse|container|drawText|equation|ole|parameters)\b[^>]*?(/?)>"
                        r"|</hp:(tbl|subList|pic|rect|ellipse|container|drawText|equation|ole|parameters)>"
                        r"|<hp:t\b[^>]*>([^<]*)</hp:t>")
_ENT = {"&lt;": "<", "&gt;": ">", "&amp;": "&", "&quot;": '"', "&apos;": "'"}


def top_paras(xml: str) -> list[tuple[int, int]]:
    """구역 바로 아래 문단 자리(표·글상자·메모 안 문단 제외)."""
    out, depth, start = [], 0, 0
    for m in _P_OPEN.finditer(xml):
        if m.group(0).startswith("</"):
            depth -= 1
            if depth == 0:
                out.append((start, m.end()))
        elif m.group(1) != "/":
            if depth == 0:
                start = m.start()
            depth += 1
    return out


def _outer(p: str) -> tuple[str, bool]:
    """문단의 바깥 글(표 칸·글상자·필드 설정 안 글은 빼고)과 표·개체 유무."""
    depth, parts, obj = 0, [], False
    for m in _OUTER_TOK.finditer(p):
        if m.group(4) is not None:
            if depth == 0:
                parts.append(m.group(4))
        elif m.group(1):
            if m.group(1) in ("tbl", "pic", "rect", "ellipse", "container", "equation", "ole"):
                obj = True
            if m.group(2) != "/":
                depth += 1
        else:
            depth -= 1
    t = re.sub(r"&(?:lt|gt|amp|quot|apos);", lambda m: _ENT[m.group(0)], "".join(parts))
    return t, obj


def _key(text: str, obj: bool) -> str:
    return re.sub(r"\s+", "", text) + ("\x00개체" if obj else "")


def _pairs(a: list[str], b: list[str]) -> dict[int, int]:
    """원본 문단 열쇠 a 와 hwpx 문단 열쇠 b 를 차례대로 짝 — 같은 글이거나, 같은 길이로 바뀐 덩어리 안에서 차례가 맞는 것."""
    out: dict[int, int] = {}
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal" or (op == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                out[i1 + k] = j1 + k
    return out


def _is_blank_x(p: str) -> bool:
    t, obj = _outer(p)
    return not t.strip() and not obj and "<hp:secPr" not in p


def _has_break(p: str, attr: str = "pageBreak") -> bool:
    head = re.match(r"<hp:p\b[^>]*>", p)
    return bool(head) and f'{attr}="1"' in head.group(0)


def _set_break(p: str, attr: str = "pageBreak") -> str:
    head = re.match(r"<hp:p\b[^>]*>", p).group(0)
    if re.search(rf'\b{attr}="', head):
        new = re.sub(rf'\b{attr}="[^"]*"', f'{attr}="1"', head, count=1)
    else:
        new = head[:-1] + f' {attr}="1">'
    return new + p[len(head):]


def restore_section(xml: str, paras: list[HwpPara], report: dict | None = None, sec: int = 0) -> tuple[str, int]:
    """구역 xml 하나에 원본 구역 문단의 쪽·단 첫머리를 건다. (새 xml, 건 수)."""
    starts = page_starts(paras)
    if not starts:
        return xml, 0
    spans = top_paras(xml)
    xs = [xml[a:b] for a, b in spans]
    pair = _pairs([_key(p.text, p.has_obj) for p in paras], [_key(*_outer(x)) for x in xs])
    edits: dict[int, str] = {}
    cut: set[int] = set()
    for i, kind in starts:
        j = next((pair[k] for k in range(i, min(i + FORWARD_MAX + 1, len(paras))) if k in pair), None)
        item = {"구역": sec, "원본": i, "갈래": kind, "글": paras[i].text.strip()[:40]}
        if report is not None:
            report.setdefault("items", []).append(item)
        if j is None:
            item["결과"] = "짝 없음"
            continue
        item["작업본"] = j
        attr = "columnBreak" if kind == "단" else "pageBreak"
        # 같은 쪽 첫머리 덩이: 앞쪽 빈 줄들 + j + 뒤쪽 빈 줄들 + 첫 글 문단
        lo = j
        while lo > 0 and _is_blank_x(xs[lo - 1]):
            lo -= 1
        hi = j
        while hi < len(xs) - 1 and _is_blank_x(xs[hi]):
            hi += 1
        if lo == 0 or any(_has_break(edits.get(k, xs[k]), attr) or _has_break(edits.get(k, xs[k])) for k in range(lo, hi + 1)):
            item["결과"] = "이미 쪽 첫머리"
            continue
        edits[j] = _set_break(xs[j], attr)
        item["결과"] = "걸었음"
        if attr == "pageBreak":
            # 쪽을 밀던 채움 빈 줄은 뺀다 — 앞 쪽 글이 늘면 빈 줄만 다음 쪽으로 넘쳐 빈 쪽이 생긴다. 쓸 자리(필드)가 든 빈 줄은 둔다
            k = j - 1
            while k > 0 and _is_blank_x(xs[k]) and "<hp:ctrl" not in xs[k] and k not in edits and not _has_break(xs[k]):
                cut.add(k)
                k -= 1
    if report is not None and cut:
        report["trimmed"] = report.get("trimmed", 0) + len(cut)
    for j in sorted(set(edits) | cut, reverse=True):
        a, b = spans[j]
        xml = xml[:a] + ("" if j in cut else edits[j]) + xml[b:]
    return xml, len(edits)


def restore_from_paras(hwpx: bytes, sections: list[list[HwpPara]], report: dict | None = None) -> tuple[bytes, int]:
    """원본 구역 문단 목록으로 hwpx 의 쪽·단 첫머리를 맞춘다. 바꿀 것이 없으면 같은 바이트. (새 바이트, 건 수)."""
    if not sections:
        return hwpx, 0
    zin = zipfile.ZipFile(io.BytesIO(hwpx))
    names = sorted((n for n in zin.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)),
                   key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
    new: dict[str, bytes] = {}
    total = 0
    for si, name in enumerate(names[:len(sections)]):
        xml = zin.read(name).decode("utf-8")
        x2, n = restore_section(xml, sections[si], report, si)
        if n:
            new[name], total = x2.encode("utf-8"), total + n
    if report is not None:
        items = report.get("items", [])
        report.update(targets=len(items), matched=sum(1 for it in items if "작업본" in it), set=total)
    if not new:
        return hwpx, 0
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for info in zin.infolist():
            body = new.get(info.filename) or zin.read(info.filename)
            zout.writestr(info, body, compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
    return buf.getvalue(), total


def restore_breaks(hwp: bytes, hwpx: bytes, report: dict | None = None) -> tuple[bytes, int]:
    """원본 hwp 바이트와 hwpx(막 바꾼 것이든 이미 쓰던 작업본이든) → 원본 쪽 첫머리를 되살린 hwpx. (새 바이트, 건 수).
    원본을 못 읽으면 그대로 돌려준다."""
    try:
        sections = hwp_sections(hwp)
    except Exception:
        return hwpx, 0
    return restore_from_paras(hwpx, sections, report)
