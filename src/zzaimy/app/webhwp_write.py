"""기안기 작업본에 쓰기(서버 쪽) — 에이전트 도구가 브라우저 없이 한글 파일(hwpx)의 누름틀 필드에 값을 넣고 절 본문(문단·표)을 쓴다.

- fields(data): 필드 목록과 지금 값 — [{"name", "kind"(절·칸·입력·표·기타), "text"}]
- set_fields(data, {이름: 값}): 칸·표 필드 값 바꾸기(줄바꿈은 진짜 문단 나눔 — 필드가 여러 문단에 걸친다)
- split_tables(data): 글을 써 넣는 표의 쪽 나눔을 「나눔」 으로 — 칸이 쪽보다 길어지면 넘친 글이 잘려 안 보였다(11-11)
- normalize_breaks(data): 필드 안 줄 나눔(lineBreak)을 문단 나눔으로 — 기안기 GetFieldText 가 줄 나눔을 돌려주지 않아
  공동 편집 한 번에 줄이 모두 붙고, 한 문단이 된 긴 절은 양식 모드에서 한 글자마다 문단 길이만큼 다시 배치된다(ADR-0070)
- write_section(data, 이름, items, written): 절 본문을 쓴다. items = [("text", 글) | ("table", 행렬) | ("diagram", 글)].
  글 줄은 모두 절 필드 안에 문단으로 넣는다(양식 모드에서 사람이 고치고 공동 편집하는 자리). 표·도식은 필드 밖 문단으로 두고,
  표 뒤에 오는 글은 표 바로 뒤의 이어 쓰기 필드(「이어:절이름 (2)」, cont_name)에 넣는다 — 칸 글 동기화가 필드 글을 통째로
  읽고 쓰므로 표를 필드 안에 두면 지워진다(ADR-0070 덧붙임 10-26).
  앞서 같은 절에 쓴 것(필드 안 문단, 이어 쓰기 필드, written[이름] 의 표 문단)은 지우고 새로 넣는다 — 「다시 써 줘」 가 덧붙이지 않게.
  문단·표 모양은 서식 보존 채우기(hwpx_fill)와 같은 함수로 만든다(서식의 기본 문단·글자 모양, 실선 테두리).
돌려주는 것은 새 hwpx 바이트(와 절 쓰기는 이번에 넣은 문단 id 목록). 파일 저장·판 남기기는 webhwp.save 가 한다.
"""
from __future__ import annotations

import io
import re
import zipfile
from copy import copy as _zcopy   # 읽는 zip 의 ZipInfo 를 writestr 에 그대로 주면 위치 값이 새 zip 것으로 바뀌어 읽던 zip 을 다시 못 읽는다(11-27)
from xml.sax.saxutils import escape

from zzaimy.app import webhwp_fields as wf
from zzaimy.ingest import hwpx_fill as hf

_SEC = re.compile(r"Contents/section\d+\.xml$")
_BEGIN = re.compile(r'<hp:ctrl><hp:fieldBegin\b[^>]*\bid="(\d+)"[^>]*type="CLICK_HERE"[^>]*\bname="([^"]*)"[^>]*>.*?</hp:fieldBegin></hp:ctrl>', re.S)


# 같은 바이트를 여러 번 여는 일 — hwp_map 이 표마다(150여 번) 문서 전체를 풀고 긴 글 칸을 다시 합쳐 한 번에 13~33초(12-10).
# 푼 구역 글은 바이트 지문으로 몇 개만 기억한다(부르는 쪽이 dict 를 고쳐도 되게 얕은 사본을 준다)
_OPENED: dict[str, dict[str, str]] = {}
_OPENED_MAX = 6


def _open(data: bytes) -> tuple[zipfile.ZipFile, dict[str, str]]:
    import hashlib
    zin = zipfile.ZipFile(io.BytesIO(data))
    wf.check_zip(zin)
    key = hashlib.sha1(data).hexdigest()
    got = _OPENED.get(key)
    if got is not None:
        return zin, dict(got)
    secs = {n: zin.read(n).decode("utf-8") for n in zin.namelist() if _SEC.search(n)}
    try:                                   # 쪽 넘김용으로 나눈 긴 글 칸은 한 칸으로 읽고 쓴다 — 필드 쓰기가 첫 문단만 바꾸지 않게(webhwp_flow)
        from zzaimy.app import webhwp_flow as _fl
        hdr = zin.read("Contents/header.xml").decode("utf-8")
        secs = {n: _fl.unflow_xml(x, hdr)[0] if "<hp:tbl" in x else x for n, x in secs.items()}
    except Exception:
        pass
    _OPENED[key] = dict(secs)
    while len(_OPENED) > _OPENED_MAX:
        _OPENED.pop(next(iter(_OPENED)))
    return zin, secs


def _pack(zin: zipfile.ZipFile, new: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for info in zin.infolist():
            body = new[info.filename].encode("utf-8") if info.filename in new else zin.read(info.filename)
            zout.writestr(_zcopy(info), body, compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _unq(name: str) -> str:
    return name.replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


# 이어 쓰기 필드 — 절 본문이 표로 끊긴 뒤의 글을 담는다. 이름은 「이어:」 + 절 필드 이름 + 「 (n)」(n 은 2부터).
# 「절:」 로 시작하지 않으므로 절 목록·빈 절 세기에는 나오지 않고, section_of 로 어느 절의 것인지 안다
CONT = "이어:"
_CONT_RE = re.compile(r"^이어:(.+) \((\d+)\)$", re.S)


def cont_name(section: str, k: int) -> str:
    return f"{CONT}{section} ({k})"


def is_cont(name: str) -> bool:
    return bool(_CONT_RE.match(name or ""))


def section_of(name: str) -> str:
    """필드 이름 → 그 필드가 속한 절 이름(이어 쓰기 필드면 원래 절, 아니면 그대로)."""
    m = _CONT_RE.match(name or "")
    return m.group(1) if m else name


def _kind(name: str) -> str:
    if is_cont(name):
        return "이어"
    if name.startswith("입력:"):                            # 사람 칸(날짜·서명·결재) — 에이전트는 물어 받은 값만
        return "입력"
    return "절" if name.startswith("절:") else "칸" if name.startswith("칸:") else "표" if re.match(r"표\d+:", name) else "기타"


_END = re.compile(r'<hp:ctrl><hp:fieldEnd\b[^>]*beginIDRef="(\d+)"[^>]*/></hp:ctrl>')
_ENDS: tuple = (None, {})


def _span(xml: str, bid: str, start: int) -> tuple[int, int] | None:
    """필드 여는 ctrl 끝 ~ 닫는 ctrl 시작(그 사이가 필드 값). 닫는 ctrl 자리는 xml 하나에 한 번만 훑어 둔다 —
    필드마다 xml[start:] 를 잘라 찾던 것이 942칸·5MB 절에서 써 넣기 한 번에 0.5초였다."""
    global _ENDS
    c = _ENDS
    if c[0] is not xml:
        ends: dict[str, list[int]] = {}
        for m in _END.finditer(xml):
            ends.setdefault(m.group(1), []).append(m.start())
        c = _ENDS = (xml, ends)
    for e in c[1].get(bid, ()):
        if e >= start:
            return (start, e)
    return None


def fields(data: bytes) -> list[dict]:
    """필드 목록. 이어 쓰기 필드는 따로 내지 않고 그 글을 원래 절의 글 뒤에 잇는다(에이전트가 빈 절로 보지 않게)."""
    _, secs = _open(data)
    out: list[dict] = []
    at: dict[str, dict] = {}
    for n in sorted(secs):
        xml = secs[n]
        for m in _BEGIN.finditer(xml):
            sp = _span(xml, m.group(1), m.end())
            text = re.sub(r"<[^>]+>", "", _PARAMS.sub("", xml[sp[0]:sp[1]])).strip() if sp else ""
            if text and _is_own_hint(m.group(0), text):
                text = ""                                  # 칸 안 작성 안내를 감싼 필드 — 안내 글 그대로면 아직 안 쓴 칸이다
            name = _unq(m.group(2))
            if name.startswith("문단:"):                       # 문서 전체 공동 편집용 칸(webhwp_fields.wrap_rest) — 쓸 자리가 아니다
                continue
            own = at.get(section_of(name)) if is_cont(name) else None
            if own is not None:
                own["text"] = "\n".join(x for x in (own["text"], text) if x)
                continue
            x = {"name": name, "kind": _kind(name), "text": text}
            at.setdefault(name, x)
            out.append(x)
    return out


def _is_own_hint(begin: str, text: str) -> bool:
    """필드 글이 그 필드의 안내문(Direction) 그대로인가 — 양식 칸의 「~을 요약 기술」 을 감싼 필드(webhwp_fields._instruction_cell)."""
    d = re.search(r'<hp:stringParam name="Direction">([^<]*)</hp:stringParam>', begin)
    hint = re.sub(r"\s+", " ", _unq(d.group(1))).strip() if d else ""
    t = re.sub(r"\s+", " ", _unq(text)).strip()
    # 짧은 안내(「본문 입력」「합계 입력」)도 글이 안내와 똑같으면 빈 칸이다 — 10자 이상만 보던 때는 기안기가 저장한 빈 절이
    # 「본문 입력」 을 글로 가져 에이전트가 쓴 절로 봤다(11-12 특성화 재현: 빈 절 수가 줄고 다음 절 안내가 틀림)
    return len(hint) >= 2 and (t == hint or (len(hint) >= 60 and t.startswith(hint)))


def field_values(data: bytes) -> dict[str, str]:
    """필드마다 지금 값 — 공동 편집이 칸 글과 견줄 꼴(줄 나눔·문단 나눔은 \n, 글자 참조는 풀고, 앞뒤 공백도 그대로). 같은 이름은 앞의 것."""
    _, secs = _open(data)
    out: dict[str, str] = {}
    for n in sorted(secs):
        xml = secs[n]
        for m in _BEGIN.finditer(xml):
            name = _unq(m.group(2))
            if name in out:
                continue
            sp = _span(xml, m.group(1), m.end())
            frag = xml[sp[0]:sp[1]] if sp else ""
            frag = _PARAMS.sub("", frag)                   # 칸 안에 든 칸(칸째 붙여넣기)의 설정값은 글이 아니다 — 「9Clickhere:set:…」 가 글로 읽혔다(10-26)
            frag = re.sub(r"<hp:lineBreak\s*/>|</hp:p>\s*<hp:p\b[^>]*>", "\n", frag)
            frag = re.sub(r"<hp:tab\b[^>]*/>", "\t", frag)
            out[name] = _unq(re.sub(r"<[^>]+>", "", frag))
    return out


_OBJ = re.compile(r"<hp:(tbl|pic|equation|container|ole|rect|ellipse|line|arc|polygon|curve|connectLine|textart|video)\b")


def rich_fields(data: bytes) -> set[str]:
    """글 말고 개체(표·그림·수식·도형)가 든 필드 이름 — 공동 편집에서 문단 단위로 나눠 고치지 않고 칸째 임대한다(ADR-0070 문단 단위 덧붙임).
    기안기 GetFieldText 는 표·그림을 글로 돌려주지 않아 문단 번호가 화면과 어긋난다."""
    _, secs = _open(data)
    out: set[str] = set()
    for n in sorted(secs):
        xml = secs[n]
        for m in _BEGIN.finditer(xml):
            sp = _span(xml, m.group(1), m.end())
            if sp and _OBJ.search(xml, sp[0], sp[1]):
                out.add(_unq(m.group(2)))
    return out


_TOK = re.compile(r"<hp:p\b[^>]*>|</hp:p>|<hp:run\b[^>]*>|</hp:run>|<hp:t(?=[\s>])[^>]*>")
_PARAMS = re.compile(r"<hp:parameters\b.*?</hp:parameters>", re.S)
_LB = re.compile(r"<hp:lineBreak\s*/>")


def _opens_at(xml: str, positions: list[int]) -> list[tuple[str, str, str]]:
    """자리마다 그 자리를 품은 가장 안쪽 문단·글자 묶음(run)·글(t)의 여는 태그 — 한 번 훑어서(자리는 차례대로)."""
    out, ps, runs, t = [], [], [], ""
    toks = _TOK.finditer(xml)
    nxt = next(toks, None)
    for at in positions:
        while nxt is not None and nxt.start() < at:
            g = nxt.group(0)
            if g.startswith("<hp:p"):
                ps.append(g)
            elif g == "</hp:p>":
                ps and ps.pop()
            elif g.startswith("<hp:run"):
                runs.append(g); t = ""
            elif g == "</hp:run>":
                runs and runs.pop(); t = ""
            else:
                t = g
            nxt = next(toks, None)
        out.append((ps[-1] if ps else "", runs[-1] if runs else "", t or "<hp:t>"))
    return out


def _cont(p_open: str, run_open: str, t_open: str, ids: "wf._Ids", made: set) -> str:
    """문단을 여기서 나눈다 — 닫고, 같은 모양의 새 문단(새 id, 쪽·단 나눔 없음)을 연다."""
    pid = ids.new()
    made.add(pid)
    p2 = re.sub(r'\bid="\d+"', f'id="{pid}"', p_open, count=1)
    p2 = re.sub(r'\b(pageBreak|columnBreak)="1"', r'\1="0"', p2)
    return "</hp:t></hp:run></hp:p>" + p2 + (run_open or '<hp:run charPrIDRef="0">') + t_open


def _value_xml(text: str, split=None) -> str:
    """필드 값 — 여러 줄이면 split(j)(j 번째 줄의 새 문단을 여는 조각)으로 잇는다. split 이 없으면(문단 자리를 모름) 줄 나눔."""
    lines = wf.clean_text(text, None).split("\n")
    out = escape(lines[0])
    for j, x in enumerate(lines[1:], 1):
        out += (split(j) if split else "<hp:lineBreak/>") + escape(x)
    return "<hp:t>" + out + "</hp:t>"


_P_OPEN = re.compile(r"<hp:p\b[^>]*>")


def _line_sources(frag: str, text: str) -> list[int]:
    """새 값의 줄마다 모양을 물려받을 옛 문단 번호(0 = 필드가 든 문단) — 옛 필드 값(frag)의 줄 글과 견줘 같은 줄은 제 모양,
    새로 끼운 줄은 바로 앞 줄의 모양. 사람이 AURA 가 쓴 절에서 한 줄을 고쳐도 다른 줄의 단계 들여쓰기가 지워지지 않게."""
    import difflib
    olds = [_unq(re.sub(r"<[^>]+>", "", x)) for x in _P_OPEN.split(frag)]
    new = wf.clean_text(text, None).split("\n")
    src = [0] * len(new)
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, olds, new, autojunk=False).get_opcodes():
        for j in range(j1, j2):
            if tag in ("equal", "replace") and i2 > i1:
                src[j] = min(i1 + (j - j1), i2 - 1)
            else:
                src[j] = src[j - 1] if j else 0
    return src


def _strip_made(xml: str, made: set) -> str:
    """나누거나 새로 만든 문단의 줄 배치 캐시만 지운다(편집기가 그 문단만 다시 배치)."""
    if not made:
        return xml
    return wf.strip_lineseg_in(xml, lambda p: (re.match(r'<hp:p\b[^>]*\bid="(\d+)"', p) or [None, None])[1] in made)


def _normalize_xml(xml: str, ids: "wf._Ids") -> tuple[str, int]:
    """한 절 xml 의 필드 안 줄 나눔을 문단 나눔으로. 표·그림이 든 필드는 그대로 둔다. (새 xml, 바꾼 수)."""
    hits = []
    if "<hp:lineBreak" not in xml:
        return xml, 0
    for m in _BEGIN.finditer(xml):
        sp = _span(xml, m.group(1), m.end())
        if not sp:
            continue
        frag = xml[sp[0]:sp[1]]
        if "<hp:lineBreak" not in frag or "<hp:tbl" in frag or "<hp:pic" in frag:
            continue
        hits += [sp[0] + b.start() for b in _LB.finditer(frag)]
    if not hits:
        return xml, 0
    hits.sort()
    opens = _opens_at(xml, hits)
    made: set = set()
    out, pos = [], 0
    for at, (p, r, t) in zip(hits, opens):
        if not p:
            continue
        made.add((re.match(r'<hp:p\b[^>]*\bid="(\d+)"', p) or [None, None])[1])
        m = _LB.match(xml, at)
        out.append(xml[pos:at]); out.append(_cont(p, r, t, ids, made)); pos = m.end()
    out.append(xml[pos:])
    return _strip_made("".join(out), made), len(hits)


def normalize_breaks(data: bytes) -> tuple[bytes, int]:
    """필드 안 줄 나눔(lineBreak) → 문단 나눔. 바꿀 것이 없으면 같은 바이트. (새 바이트, 바꾼 수)."""
    zin, secs = _open(data)
    ids = wf._Ids(list(secs.values()))
    new, n = {}, 0
    for name, xml in secs.items():
        x2, k = _normalize_xml(xml, ids)
        if k:
            new[name], n = x2, n + k
    return (_pack(zin, new) if new else data), n


_TBL_OPEN = re.compile(r"<hp:tbl\b[^>]*>")
_FIELD_NAME = re.compile(r'<hp:fieldBegin\b[^>]*type="CLICK_HERE"[^>]*\bname="([^"]*)"')
LONG_CELL = 500          # 이만큼 넘는 글이 든 칸이 있는 표도 — 사람이 칸에 길게 쓴 문서


def _long_cell(tbl: str) -> bool:
    for c in re.findall(r"<hp:tc\b.*?</hp:tc>", tbl, re.S):
        if len("".join(re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", c))) > LONG_CELL:
            return True
    return False


FLOW_ROWS = 10            # 이 행 수를 넘는 본문 표는 쪽 경계에서 행 사이로 나뉘게(hwpx_fill.SHORT_TABLE_ROWS 와 같은 값)


def _body_height(xml: str) -> int:
    """그 구역 쪽의 본문 높이(HWPUNIT) — 쪽 높이에서 위·아래·머리·꼬리 여백을 뺀 값. 모르면 0."""
    m = re.search(r'<hp:pagePr\b[^>]*?\bwidth="(\d+)"[^>]*?\bheight="(\d+)"[^>]*>(.*?)</hp:pagePr>', xml, flags=re.S)
    if not m:
        return 0
    pw, ph = int(m.group(1)), int(m.group(2))
    if 'landscape="NARROWLY"' in m.group(0):
        pw, ph = ph, pw
    mg = {k: int(v) for k, v in re.findall(r'\b(top|bottom|header|footer)="(\d+)"', m.group(3))}
    return ph - sum(mg.get(k, 0) for k in ("top", "bottom", "header", "footer"))


def _table_height(seg: str) -> int:
    """표 높이 어림 — 행마다 그 행 칸 높이(cellSz)의 가장 큰 값을 더한다(겉 표 자신의 행만)."""
    rows: dict[int, int] = {}
    for tc in re.finditer(r"<hp:tc\b.*?</hp:tc>", _strip_inner_tables(seg), flags=re.S):
        r = re.search(r'<hp:cellAddr\b[^>]*rowAddr="(\d+)"', tc.group(0))
        h = re.search(r'<hp:cellSz\b[^>]*height="(\d+)"', tc.group(0))
        sp = re.search(r'<hp:cellSpan\b[^>]*rowSpan="(\d+)"', tc.group(0))
        if r and h and (not sp or sp.group(1) == "1"):
            rows[int(r.group(1))] = max(rows.get(int(r.group(1)), 0), int(h.group(1)))
    return sum(rows.values())


def _strip_inner_tables(seg: str) -> str:
    """겉 표 XML 에서 안쪽 표를 뺀 것 — 안쪽 표의 칸이 겉 표의 행 높이 셈에 섞이지 않게."""
    inner = [(x + 1, y + 1) for x, y in wf._all_tables(seg[1:])]
    top = [(x, y) for x, y in inner if not any(p < x and y <= q for p, q in inner)]
    for x, y in sorted(top, reverse=True):
        seg = seg[:x] + seg[y:]
    return seg


def _alone_in_para(xml: str, a: int, b: int) -> bool:
    """표가 문단에 혼자인가 — 그 문단에 표 말고 글이 있으면 위치 방식을 바꾸지 않는다(글 사이 표)."""
    ps = xml.rfind("<hp:p ", 0, a)
    pe = xml.find("</hp:p>", b)
    if ps < 0 or pe < 0:
        return False
    rest = xml[ps:a] + xml[b:pe]
    return not re.sub(r"<[^>]+>", "", _PARAMS.sub("", rest)).strip()


def _split_tables_xml(xml: str, aligns: dict[str, str] | None = None) -> tuple[str, int]:
    """본문 표가 쪽 경계에서 다음 쪽으로 이어지게 — 바꾼 표 수.
    (1) 글을 써 넣는 표(절·칸·입력·표 필드가 든 표, 긴 글 칸이 든 표)는 「나눔」(TABLE) — 칸이 쪽보다 길면 칸 안에서도 나뉜다.
        「셀 단위로 나눔」·「나누지 않음」 이면 쪽보다 긴 칸 아래가 잘려 보이지 않았다(11-11 사용자 보고).
    (2) 행이 많거나(FLOW_ROWS 넘음) 높이가 쪽 본문의 절반을 넘는 표는 「나누지 않음」 이면 「셀 단위로 나눔」(CELL)으로.
    (3) 위 표가 「글자처럼 취급」(treatAsChar=1)이면 본문과 같이 흐르는 표로 바꾼다 — 한글·웹 기안기는 글자처럼 취급한 표를 쪽에서 나누지
        못해 행을 늘린 서식 표가 쪽 아래로 넘쳤다(11-15 특성화 재현: 교원 38행·교과목 161행 표). 표가 문단에 혼자일 때만(글 사이 표는 그대로).
    안쪽 표(칸 안의 표)는 겉 표를 따라가므로 건드리지 않는다."""
    body = _body_height(xml)
    hits = []
    spans = wf._all_tables(xml)
    for a, b in spans:
        inner = any(x < a and b <= y for x, y in spans)     # 안쪽 표 — 쪽 나눔(글 쓰는 칸)만, 위치 방식·높이 규칙은 겉 표만
        m = _TBL_OPEN.match(xml, a)
        if not m:
            continue
        tag = m.group(0)
        seg = xml[a:b]
        pb = re.search(r'\bpageBreak="(\w+)"', tag)
        cur = pb.group(1) if pb else "NONE"
        rc = re.search(r'\browCnt="(\d+)"', tag)
        rows = int(rc.group(1)) if rc else 0
        writes = any(not wf.is_para(n) for n in _FIELD_NAME.findall(seg))
        tall = not inner and (rows > FLOW_ROWS or bool(body and _table_height(seg) > body // 2))
        want = "TABLE" if (writes or _long_cell(seg)) else ("CELL" if tall and cur == "NONE" else cur)
        if want == "TABLE" and cur == "TABLE":
            want = cur
        pos0 = re.search(r"<hp:pos\b[^>]*/>", xml[m.end():m.end() + 2000])
        if not inner and want == "NONE" and pos0 and 'treatAsChar="0"' in pos0.group(0) and _alone_in_para(xml, a, b):
            # 글자처럼 두지 않은 표가 쪽 나눔 「나누지 않음」이면 쪽 끝에서 통째로 다음 쪽으로 밀리고 뒤 글이 먼저 흐른다 —
            # 예산 표가 다음 절 글 사이로 내려갔다(11-17 포스터 예시). 쪽 경계에서 나뉘게 한다(다른 저장 길이 쪽 나눔만 되돌린 표)
            want = "CELL"
        new_tag = tag
        if want != cur:
            new_tag = re.sub(r'\bpageBreak="\w+"', f'pageBreak="{want}"', tag, count=1) if pb else tag[:-1].rstrip("/") + f' pageBreak="{want}"' + (" />" if tag.endswith("/>") else ">")
        pos = re.search(r"<hp:pos\b[^>]*/>", xml[m.end():m.end() + 2000])
        new_pos = None
        if not inner and want != "NONE" and (tall or _long_cell(seg)) and pos and 'treatAsChar="1"' in pos.group(0) and _alone_in_para(xml, a, b):
            # 넘칠 수 있는 표만(행이 많거나 쪽 절반보다 높거나 긴 글 칸) — 표지의 작은 칸 표는 글자처럼 그대로 둔다
            p0 = pos.group(0)
            p1 = p0.replace('treatAsChar="1"', 'treatAsChar="0"')
            ps = xml.rfind("<hp:p ", 0, a)
            pr = re.match(r'<hp:p\b[^>]*\bparaPrIDRef="(\d+)"', xml[ps:ps + 300]) if ps >= 0 else None
            halign = {"CENTER": "CENTER", "RIGHT": "RIGHT"}.get((aligns or {}).get(pr.group(1) if pr else "", ""), "LEFT")
            for k, v in (("flowWithText", "1"), ("vertRelTo", "PARA"), ("vertOffset", "0"), ("horzOffset", "0"),
                         ("horzRelTo", "COLUMN"), ("horzAlign", halign)):
                p1 = re.sub(rf'\b{k}="[^"]*"', f'{k}="{v}"', p1)   # 글자처럼 둘 때 문단 정렬로 서던 가로 자리를 그대로
            new_pos = (m.end() + pos.start(), m.end() + pos.end(), p1)
        if new_tag != tag or new_pos:
            hits.append((a, m.end(), new_tag, new_pos))
    for a, e, new_tag, new_pos in sorted(hits, key=lambda h: h[0], reverse=True):
        if new_pos:
            xml = xml[:new_pos[0]] + new_pos[2] + xml[new_pos[1]:]
        xml = xml[:a] + new_tag + xml[e:]
    return xml, len(hits)


# 구역 다듬기(아래 split_tables 의 구역마다 사슬)는 (구역 글, 머리 글)만 보고 정해진다 — 바꿀 것이 없던 구역의 지문을 적어 두고 다음 저장에서
# 건너뛴다. 칸 하나 고칠 때마다 문서 전체 11개 구역을 다시 다듬어 저장 한 번이 60초 가까이 걸렸다(12-10 v4 42요청, 칸 쓰기 25번).
# 지문만 둔다(글은 두지 않음) — 바꾼 구역·처음 보는 구역은 언제나 새로 다듬는다
_NOOP_SECS: dict[str, None] = {}
_NOOP_MAX = 512


def _noop_key(xml: str, hdr_now: str | None, hdr0: str | None) -> str:
    import hashlib
    h = hashlib.sha1()
    for part in (xml, hdr_now or "", hdr0 or ""):
        h.update(part.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def _remember_noop(key: str) -> None:
    _NOOP_SECS[key] = None
    while len(_NOOP_SECS) > _NOOP_MAX:
        _NOOP_SECS.pop(next(iter(_NOOP_SECS)))


def split_tables(data: bytes) -> tuple[bytes, int]:
    """글을 써 넣는 표가 쪽 경계에서 칸 안 글까지 나뉘게 한다. 바꿀 것이 없으면 같은 바이트. (새 바이트, 바꾼 표 수)."""
    zin, secs = _open(data)
    hdr = None
    try:
        hdr = zin.read("Contents/header.xml").decode("utf-8")
        aligns = {m.group(1): m.group(2) for m in re.finditer(
            r'<hh:paraPr\b[^>]*\bid="(\d+)".*?<hh:align\b[^>]*\bhorizontal="(\w+)"', hdr, flags=re.S)}
    except KeyError:
        aligns = {}
    new, n = {}, 0
    from zzaimy.app import webhwp_flow
    hdr_new = hdr
    for name, xml in secs.items():
        key = _noop_key(xml, hdr_new, hdr)
        if key in _NOOP_SECS:
            continue                                        # 지난 저장에서 바꿀 것이 없던 구역 그대로 — 다시 다듬지 않는다
        x2, k = _split_tables_xml(xml, aligns)
        if hdr_new is not None:
            # 긴 글 칸을 문단마다 행으로 — 기안기는 한 쪽에 들어가는 행을 쪼개지 않아 1쪽 칸이 비고 2쪽에만 글이 들어갔다(12-02)
            x3, hdr2, k2 = webhwp_flow.flow_xml(x2, hdr_new)
            if k2:
                x2, hdr_new, k = x3, hdr2, k + k2
            x4, hdr3, k3 = webhwp_flow.keep_headings(x2, hdr_new)     # 표 앞 번호 제목은 표와 같은 쪽에
            if k3:
                x2, hdr_new, k = x4, hdr3, k + k3
        x5, k5 = webhwp_flow.top_long_cells(x2)             # 여러 문단·표가 든 긴 글 칸은 위 맞춤(가운데면 칸 위가 비었다, 12-06)
        if k5:
            x2, k = x5, k + k5
        if hdr_new is not None:
            x7, hdr7, k7 = webhwp_flow.space_pictures(x2, hdr_new)   # 표 바로 아래 사진 문단은 위 간격(표 아래선에 붙었다, 12-06)
            if k7:
                x2, hdr_new, k = x7, hdr7, k + k7
            # 채운 표 다듬기 — 수·금액 열 정렬 하나로, 합계 행 음영, 꺾인 좁은 열에 빈 열 폭 넘기기(webhwp_style.tidy_tables, 12-06)
            from zzaimy.app import webhwp_style as _ws
            h_ = _ws._Header(hdr_new)
            x6, k6 = _ws.tidy_tables(x2, h_)
            if k6:
                x2, hdr_new, k = x6, h_.xml, k + k6
        if k:
            new[name], n = x2, n + k
        else:
            _remember_noop(key)
    if hdr_new is not None:
        # 본문 표 캡션 번호·정렬 맞추기 — 문서 전체를 한 번에(번호는 문서 차례)
        cur = {k: new.get(k, v) for k, v in secs.items()}
        got, hdr4, k4 = tidy_captions(cur, hdr_new)
        if k4:
            for k_, v_ in got.items():
                new[k_] = v_
            hdr_new, n = hdr4, n + k4
        # 표 제목·소제목은 「다음 문단과 함께」 — 쪽 끝에 제목만 남고 표·본문이 다음 쪽으로 넘어가던 것(12-07 캡스톤). 쪽을 억지로 나누지 않고
        # 사람이 한글에서 하듯 문단 속성만 — 나누는 자리는 편집기가 정한다
        cur = {k: new.get(k, v) for k, v in secs.items()}
        got, hdr5, k5 = keep_with_next(cur, hdr_new)
        if k5:
            for k_, v_ in got.items():
                new[k_] = v_
            hdr_new, n = hdr5, n + k5
        # 쓴 절 뒤 빈 줄은 하나만 — 양식의 쓸 자리 빈 줄(제목 아래 2줄)이 절 필드와 따로 남아 절 사이가 두 줄씩 벌어졌다(12-07 캡스톤)
        cur = {k: new.get(k, v) for k, v in secs.items()}
        for k_, v_ in cur.items():
            x6, k6 = trim_blank_after_sections(v_)
            if k6:
                new[k_], n = x6, n + k6
    if hdr_new is not None and new and hdr_new != hdr:
        new["Contents/header.xml"] = hdr_new
    return (_pack(zin, new) if new else data), n


def _sec_paras(x: str) -> list[tuple[int, int]]:
    """구역 바로 아래 문단 자리(표·글상자 안 문단 제외)."""
    out, depth, st = [], 0, 0
    for t in re.finditer(r"<hp:p\b[^>]*>|</hp:p>", x):
        if t.group(0) == "</hp:p>":
            depth -= 1
            if depth == 0:
                out.append((st, t.end()))
        else:
            if depth == 0:
                st = t.start()
            depth += 1
    return out


def _blank_para(p: str) -> bool:
    """글·표·그림·구역 설정이 없고, 든 필드가 빈 「문단:N」 뿐인 빈 줄."""
    if re.search(r"<hp:(?:tbl|pic|secPr|colPr|rect|container|equation|footNote|endNote)\b", p):
        return False
    if _unq("".join(re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", _PARAMS.sub("", p)))).strip():
        return False
    return all(nm.startswith("문단:") for nm in _FIELD_NAME.findall(p))


def trim_blank_after_sections(x: str) -> tuple[str, int]:
    """글을 쓴 「절:」 필드가 끝난 문단 뒤 빈 줄이 둘 이상이고 그 뒤에 글이 이어지면 하나만 남긴다. (새 구역 xml, 지운 줄 수)."""
    paras = _sec_paras(x)
    ends = []
    for m in re.finditer(r'<hp:fieldBegin\b[^>]*\bid="(\d+)"[^>]*\bname="절:[^"]*"', x):
        e = re.search(rf'<hp:fieldEnd\b[^>]*beginIDRef="{m.group(1)}"', x[m.end():])
        if not e:
            continue
        body = _PARAMS.sub("", x[m.start():m.end() + e.start()])
        if not _unq("".join(re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", body))).strip():
            continue                                         # 아직 안 쓴 절은 양식 빈 줄 그대로
        ends.append(m.end() + e.start())
    cut = []
    for pos in ends:
        i = next((k for k, (a, b) in enumerate(paras) if a <= pos < b), None)
        if i is None:
            continue
        j = i + 1
        while j < len(paras) and _blank_para(x[paras[j][0]:paras[j][1]]) and 'pageBreak="1"' not in x[paras[j][0]:paras[j][0] + 300]:
            j += 1
        if j - (i + 1) > 1 and j < len(paras):
            cut.extend(paras[i + 2:j])
    for a, b in sorted(set(cut), reverse=True):
        x = x[:a] + x[b:]
    return x, len(set(cut))


# ── 표·그림 캡션 정리 ── 「<표 1>」·「<표>」 가 섞이고 같은 번호가 두 번 나오고 정렬도 갈렸다(12-06 서식 검토 — 양식 표 캡션과
# 에이전트가 넣은 캡션이 따로 놀았다). 저장 때 문서 전체 캡션을 차례대로 다시 맞춘다. 괄호 꼴은 문서에서 가장 많이 쓴 것(양식 꼴),
# 번호는 번호 붙은 캡션이 번호 없는 것보다 적지 않으면 1부터 차례로, 적으면 양식처럼 번호 없이. 「<표 3-1>」 같은 장 번호 꼴이
# 하나라도 있으면 번호는 건드리지 않는다(장마다 매긴 번호). 정렬은 캡션 정렬 가운데 가장 많은 것으로.
_CAP_OPEN = {"&lt;": "&gt;", "〈": "〉", "《": "》", "[": "]", "［": "］", "(": ")"}
_CAP_RE = re.compile(r"(&lt;|〈|《|\[|［|\()(\s*)(표|그림)(\s*)(\d{1,3})?(\s*)(&gt;|〉|》|\]|］|\))")
_CAP_CHAPTER = re.compile(r"(?:&lt;|〈|《|\[|［|\()\s*(?:표|그림)\s*\d+\s*[-.]\s*\d+")
_LEAF_P = re.compile(r"<hp:p\b[^>]*>(?:(?!<hp:p\b).)*?</hp:p>", re.S)
CAPTION_MAX = 80


def _captions(secs: dict[str, str]) -> list[dict]:
    out = []
    for n in _sec_order(secs):
        for m in _LEAF_P.finditer(secs[n]):
            p = m.group(0)
            if "<hp:tbl" in p or "<hp:pic" in p:
                continue
            raw = "".join(re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", _PARAMS.sub("", p)))
            plain = _unq(raw).strip()
            if not plain or len(plain) > CAPTION_MAX:
                continue
            c = _CAP_RE.match(raw.lstrip())
            if not c or _CAP_OPEN[c.group(1)] != c.group(7):
                continue
            t = re.search(r"(<hp:t\b[^>]*>)([^<]*)</hp:t>", p)
            if not t or not _CAP_RE.match(t.group(2).lstrip()):
                continue                                    # 캡션 머리가 글 묶음 여럿에 걸치면 건드리지 않는다
            out.append({"sec": n, "s": m.start(), "e": m.end(), "xml": p, "kind": c.group(3), "open": c.group(1),
                        "no": c.group(5), "chapter": bool(_CAP_CHAPTER.match(raw.lstrip())),
                        "pp": (re.match(r'<hp:p\b[^>]*\bparaPrIDRef="(\d+)"', p) or [None, None])[1]})
    return out


def tidy_captions(secs: dict[str, str], header: str) -> tuple[dict[str, str], str, int]:
    """문서 안 표·그림 캡션의 번호·괄호 꼴·정렬을 맞춘다 — (바뀐 구역 {이름: xml}, 새 header, 바꾼 캡션 수)."""
    caps = _captions(secs)
    if len(caps) < 2:
        return {}, header, 0
    from collections import Counter

    from zzaimy.app import webhwp_style as ws
    hdr = ws._Header(header)
    aligns = {m.group(1): m.group(2) for m in re.finditer(
        r'<hh:paraPr\b[^>]*\bid="(\d+)".*?<hh:align\b[^>]*\bhorizontal="(\w+)"', header, flags=re.S)}
    edits: dict[str, list[tuple[int, int, str]]] = {}
    for kind in ("표", "그림"):
        group = [c for c in caps if c["kind"] == kind]
        if len(group) < 2:
            continue
        renumber = not any(c["chapter"] for c in group)
        numbered = sum(1 for c in group if c["no"])
        use_no = numbered >= len(group) - numbered
        shape = Counter(c["open"] for c in group).most_common()
        top_open = shape[0][0] if len(shape) == 1 or shape[0][1] > shape[1][1] else next(c["open"] for c in group if c["no"] or not use_no)
        al = Counter(aligns.get(c["pp"] or "", "") for c in group).most_common()
        want_al = al[0][0] if len(al) == 1 or al[0][1] > al[1][1] else aligns.get(group[0]["pp"] or "", "")
        for i, c in enumerate(group, 1):
            p = c["xml"]
            if renumber:
                head = f"{top_open}{kind} {i}{_CAP_OPEN[top_open]}" if use_no else f"{top_open}{kind}{_CAP_OPEN[top_open]}"
                t = re.search(r"(<hp:t\b[^>]*>)(\s*)([^<]*)</hp:t>", p)
                m_ = _CAP_RE.match(t.group(3))
                body = t.group(3)[m_.end():]
                body = body if body[:1].isspace() or not body else " " + body
                p = p[:t.start(3)] + head + body + p[t.end(3):]
            if want_al and c["pp"] and aligns.get(c["pp"]) != want_al:
                np_ = hdr.para_style(c["pp"], align=want_al)
                p = re.sub(r'(<hp:p\b[^>]*\bparaPrIDRef=")\d+', rf"\g<1>{np_}", p, count=1)
            if p != c["xml"]:
                edits.setdefault(c["sec"], []).append((c["s"], c["e"], p))
    out: dict[str, str] = {}
    n = 0
    for sec, es in edits.items():
        x = secs[sec]
        for s_, e_, p in sorted(es, reverse=True):
            x = x[:s_] + p + x[e_:]
            n += 1
        out[sec] = x
    return out, hdr.xml, n


_HEAD_LINE = re.compile(r"^(?:[IVXⅠ-Ⅹ]+\.|\d+(?:\.\d+)*\.?|[가-하]\.|\d+\)|[가-하]\)|\(\d+\)|[□■○●▪◦❏])\s*\S")


def keep_with_next(secs: dict[str, str], header: str) -> tuple[dict[str, str], str, int]:
    """표·그림 제목(바로 뒤가 표·그림)과 짧은 소제목(부호로 시작, 40자 이하, 문장 끝 없음, 바로 뒤에 글·표), 부호 없는 짧은 제목
    (40자 이하, 문장 끝 없음, 바로 다음 문단이 표·그림)에 「다음 문단과 함께」.
    (바뀐 구역, 새 header, 바꾼 문단 수)."""
    from zzaimy.app import webhwp_style as ws
    hdr = ws._Header(header)
    keep = {m.group(1) for m in re.finditer(r'<hh:paraPr\b[^>]*\bid="(\d+)".*?</hh:paraPr>', header, re.S)
            if re.search(r'keepWithNext="1"', m.group(0))}
    out: dict[str, str] = {}
    n = 0
    for name in _sec_order(secs):
        x = secs[name]
        edits = []
        spans, depth, st = [], 0, 0                          # 표 안 칸 문단은 빼다 — 칸 글(학번·날짜·□ 갈래)은 쪽 넘김과 상관없다
        for t in re.finditer(r"<hp:tbl\b|</hp:tbl>", x):
            if t.group(0) == "</hp:tbl>":
                depth -= 1
                if depth == 0:
                    spans.append((st, t.end()))
            else:
                if depth == 0:
                    st = t.start()
                depth += 1
        for m in _LEAF_P.finditer(x):
            p = m.group(0)
            if "<hp:tbl" in p or "<hp:pic" in p or any(a_ <= m.start() < b_ for a_, b_ in spans):
                continue
            plain = _unq("".join(re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", _PARAMS.sub("", p)))).strip()
            if not plain or len(plain) > CAPTION_MAX:
                continue
            nxt = x[m.end():m.end() + 2500]
            t_at = re.search(r"<hp:t\b[^>]*>[^<\s][^<]*</hp:t>", nxt)
            o_at = re.search(r"<hp:tbl\b|<hp:pic\b", nxt)
            obj_next = bool(o_at) and (not t_at or o_at.start() < t_at.start())
            is_cap = bool(_CAP_RE.match(_unq(plain))) or bool(re.match(r"^[<〈\[]\s*(?:표|그림)", plain))
            is_head = (len(plain) <= 40 and bool(_HEAD_LINE.match(plain)) and not re.search(r"[다함음임됨][.。]?\s*$", plain)
                       and bool(t_at or o_at))
            # 부호 없는 짧은 제목(「지출증빙서류」)도 바로 다음 문단이 표·그림이면 — 제목만 윗 쪽에 남고 표는 아래 쪽에 놓였다(12-09 캡스톤)
            close_at = nxt.find("</hp:p>")
            is_title = (len(plain) <= 40 and bool(o_at) and (close_at < 0 or o_at.start() < close_at)
                        and not re.search(r"[다함음임됨요][.。]?\s*$|[.。:：]\s*$", plain))
            if not ((is_cap and obj_next) or is_head or is_title):
                continue
            pp = (re.match(r'<hp:p\b[^>]*\bparaPrIDRef="(\d+)"', p) or [None, None])[1]
            if not pp or pp in keep:
                continue
            np_ = hdr.para_style(pp, keep_next=True)
            if np_ == pp:
                continue
            edits.append((m.start(), m.end(), re.sub(r'(<hp:p\b[^>]*\bparaPrIDRef=")\d+', rf"\g<1>{np_}", p, count=1)))
        if edits:
            for a_, b_, p_ in sorted(edits, reverse=True):
                x = x[:a_] + p_ + x[b_:]
            out[name] = x
            n += len(edits)
    return out, hdr.xml, n

_FRAG_TOK = re.compile(r"<[^>]+>|[^<]+")
_PLAIN_FRAG_TAGS = re.compile(r"<(/?)(hp:t|hp:run|hp:p|hp:linesegarray|hp:lineseg)\b[^>]*?(/?)>")
_ENT = re.compile(r"&(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);|.", re.S)


def _frag_text(frag: str) -> str:
    """field_values 와 같은 셈으로 필드 조각의 글."""
    frag = _PARAMS.sub("", frag)
    f = re.sub(r"<hp:lineBreak\s*/>|</hp:p>\s*<hp:p\b[^>]*>", "\n", frag)
    f = re.sub(r"<hp:tab\b[^>]*/>", "\t", f)
    return _unq(re.sub(r"<[^>]+>", "", f))


def _patch_span(frag: str, new: str, p_open: str, r_open: str, ids, made: set) -> str | None:
    """필드 값을 통째로 다시 쓰지 않고 바뀐 글자 범위만 그 자리에서 바꾼다 — 글자 묶음(run)마다 든 서식(색·크기·글꼴·굵게)을 지킨다(10-26).
    통째로 다시 쓰면 줄마다 첫 글자 모양으로 돌아가 사람이 칸 안에서 바꾼 서식이 파일에서 지워졌다.
    글·문단만 든 조각(표·개체·줄 나눔·탭 없음)에서만 한다. 못 하면 None(부르는 쪽이 예전처럼 통째로)."""
    if not frag:
        return None
    for m in re.finditer(r"<[^>]+>", frag):
        if not _PLAIN_FRAG_TAGS.fullmatch(m.group(0)):
            return None
    frag = re.sub(r"<hp:t(\b[^>]*?)/>", r"<hp:t\1></hp:t>", frag)          # 빈 글 태그도 열고 닫는 꼴로 — 자를 자리가 생기게
    old = _frag_text(frag)
    new = wf.clean_text(new, None)
    if old == new:
        return frag
    # 글자마다 (글자, 조각 안 시작 자리, 끝 자리), 문단 나눔은 그 문단 마지막 글 태그 닫는 자리로
    atoms: list[tuple[str, int, int]] = []
    in_t, last_t_end, pending_break = False, None, False
    for m in _FRAG_TOK.finditer(frag):
        tok = m.group(0)
        if tok.startswith("<"):
            if tok.startswith("<hp:t") and not tok.startswith("<hp:tab"):
                in_t = True
            elif tok == "</hp:t>":
                in_t = False
                last_t_end = m.start()
            elif tok.startswith("<hp:p"):
                if pending_break:
                    if last_t_end is None:
                        return None
                    atoms.append(("\n", last_t_end, last_t_end))
                    pending_break = False
            elif tok == "</hp:p>":
                pending_break = True
            continue
        if not in_t:
            if tok.strip():
                return None
            continue
        for e in _ENT.finditer(tok):
            atoms.append((_unq(e.group(0)), m.start() + e.start(), m.start() + e.end()))
    if "".join(a[0] for a in atoms) != old or last_t_end is None:
        return None
    import difflib

    def anchor(i: int) -> int:
        """글을 넣을 자리 — 바로 앞 글자 뒤(편집기처럼 앞 글자의 모양을 잇는다). 앞 글자가 없으면(칸·문단 처음) 그 자리 글자 앞."""
        if i > 0 and atoms[i - 1][0] != "\n":
            return atoms[i - 1][2]
        return atoms[i][1] if i < len(atoms) else last_t_end

    def next_t_open_end(at: int) -> int | None:
        m = re.compile(r"<hp:t(?=[\s>])[^>]*>").search(out, at)
        return m.end() if m else None
    out = frag
    ops = [o for o in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes() if o[0] != "equal"]
    for _tag, i1, i2, j1, j2 in reversed(ops):          # 뒤에서부터 — 앞 자리 값이 그대로 맞다
        for k in range(i2 - 1, i1 - 1, -1):             # 지우기는 글자 하나씩 — 글자 묶음(run) 경계·서식은 남는다
            ch, st, en = atoms[k]
            if ch == "\n":                              # 문단 나눔 지우기 = 두 문단 잇기(뒤 문단의 첫 글은 앞 문단 끝 묶음으로)
                nx = next_t_open_end(st)
                if nx is None:
                    return None
                out = out[:st] + out[nx:]
            else:
                out = out[:st] + out[en:]
        if j2 > j1:
            at = anchor(i1)
            head = out[:at]
            po = ([x.group(0) for x in _P_OPEN.finditer(head)] or [p_open])[-1]
            ro = ([x.group(0) for x in re.finditer(r"<hp:run\b[^>]*>", head)] or [r_open])[-1]
            lines = new[j1:j2].split("\n")
            ins = escape(lines[0])
            for x in lines[1:]:
                ins += _cont(po, ro, "<hp:t>", ids, made) + escape(x)
            out = head + ins + out[at:]
    out = re.sub(r"<hp:linesegarray>.*?</hp:linesegarray>", "", out, flags=re.S)
    return out if _frag_text(out) == new else None


def set_fields(data: bytes, values: dict[str, str]) -> tuple[bytes, list[str]]:
    """칸·표 필드 값 바꾸기 — 돌려주는 것은 (새 바이트, 넣은 필드 이름). 없는 이름은 건너뛴다."""
    zin, secs = _open(data)
    if not isinstance(values, dict):
        raise ValueError("values 는 {필드 이름: 값} 이다")
    want = {str(k): ("" if v is None else wf.clean_text(v, None)) for k, v in values.items() if k}
    done: list[str] = []
    new = {}
    ids = wf._Ids(list(secs.values()))
    for n, xml in secs.items():
        hits = []
        for m in _BEGIN.finditer(xml):
            name = _unq(m.group(2))
            if name not in want or name in done:
                continue
            sp = _span(xml, m.group(1), m.end())
            if not sp:
                continue
            hits.append((m, sp, name))
            done.append(name)
        if not hits:
            continue
        # 여러 줄 값은 필드가 든 문단과 같은 모양의 문단으로 나눈다(줄 나눔이 아니라) — 기안기 PutFieldText(\r\n)와 같은 꼴
        opens = _opens_at(xml, [m.start() for m, _, _ in hits])
        made: set = set()
        pos, buf = 0, []
        for (m, sp, name), (p, r, t) in zip(hits, opens):
            # 값을 넣은 누름틀은 채운 상태(dirty="1")로 — 표 칸 쓰기와 같은 까닭(12-29 v4 1230 요청 34, webhwp_fields.mark_filled)
            buf.append(xml[pos:m.start()] + wf.mark_filled(m.group(0), want[name]) + xml[m.end():sp[0]])
            pid = (re.match(r'<hp:p\b[^>]*\bid="(\d+)"', p) or [None, None])[1] if p else None
            if pid:
                made.add(pid)
            split = None
            if p:
                frag = xml[sp[0]:sp[1]]
                opens = [(q.group(0), (re.compile(r"<hp:run\b[^>]*>").search(frag, q.end()) or [""])[0])
                         for q in _P_OPEN.finditer(frag)] if "<hp:tbl" not in frag else []
                src = _line_sources(frag, want[name]) if opens else []

                def split(j, p=p, r=r, opens=opens, src=src):
                    i = src[j] if j < len(src) else 0
                    po, ro = opens[i - 1] if 0 < i <= len(opens) else (p, r)
                    return _cont(po, ro or r, "<hp:t>", ids, made)
            patched = _patch_span(xml[sp[0]:sp[1]], want[name], p, r, ids, made) if p else None
            buf.append(patched if patched is not None else _value_xml(want[name], split))
            pos = sp[1]
        buf.append(xml[pos:])
        x2 = "".join(buf)
        # 값이 바뀐 필드의 문단(나눈 문단 포함)만 줄 배치 캐시를 지운다. 닫는 필드가 있던 문단(앞 판에서 여러 문단이던 필드)도
        ends = {m.group(1) for m, _, _ in hits}
        x2 = wf.strip_lineseg_in(x2, lambda q: (re.match(r'<hp:p\b[^>]*\bid="(\d+)"', q) or [None, None])[1] in made
                                 or any(e in q for e in (f'beginIDRef="{b}"' for b in ends)))
        new[n] = _normalize_xml(x2, ids)[0] if "<hp:lineBreak" in x2 else x2     # 같은 절의 다른 필드에 남은 줄 나눔도 함께 문단으로
    inked = {k for k in done if str(want.get(k) or "").strip()}
    if new and inked:
        new = _ink_fields(zin, new, inked)
    return (_pack(zin, new) if new else data), done


def _ink_fields(zin: zipfile.ZipFile, new: dict[str, str], names: set[str]) -> dict[str, str]:
    """값을 넣은 필드 안 글은 검정으로 — 서식 견본 글(파랑·빨강) 모양을 물려받아 완성본 값이 색 글씨로 남던 것(11-12).
    필드 밖 글·서식이 일부러 색을 준 제목은 건드리지 않는다. header 가 바뀌면 함께 담는다."""
    from zzaimy.app import webhwp_style as ws
    try:
        hdr0 = zin.read("Contents/header.xml").decode("utf-8")
    except KeyError:
        return new
    H = ws._Header(hdr0)
    out = dict(new)
    for n, xml in new.items():
        if n == "Contents/header.xml":
            continue
        buf, pos = [], 0
        for m in _BEGIN.finditer(xml):
            if _unq(m.group(2)) not in names or m.start() < pos:
                continue
            sp = _span(xml, m.group(1), m.end())
            if not sp:
                continue
            frag = re.sub(r'(<hp:run\b[^>]*\bcharPrIDRef=")(\d+)', lambda q: q.group(1) + H.char_plain(q.group(2)), xml[sp[0]:sp[1]])
            # 필드를 연 글 조각(fieldBegin 이 든 run)도 — 값 첫 글자가 그 run 에 이어진다
            run_open = xml.rfind("<hp:run", 0, m.start())
            if run_open >= pos:
                head = re.sub(r'(<hp:run\b[^>]*\bcharPrIDRef=")(\d+)', lambda q: q.group(1) + H.char_plain(q.group(2)), xml[run_open:sp[0]], count=1)
                buf.append(xml[pos:run_open] + head)
            else:
                buf.append(xml[pos:sp[0]])
            buf.append(frag)
            pos = sp[1]
        if buf:
            buf.append(xml[pos:])
            out[n] = "".join(buf)
    if H.xml != hdr0:
        out["Contents/header.xml"] = H.xml
    return out


def _outer_para_bounds(xml: str, at: int) -> tuple[int, int] | None:
    """at 을 품은 바깥 문단(안에 각주·글상자 문단을 품어도) 범위 — 겹친 <hp:p> 를 세어 닫는 짝을 찾는다."""
    a = xml.rfind("<hp:p ", 0, at + 1)
    while a >= 0:
        depth = 0
        for m in re.finditer(r"<hp:p\b|</hp:p>", xml[a:]):
            depth += 1 if m.group(0) != "</hp:p>" else -1
            if depth == 0:
                end = a + m.end()
                if a <= at < end:
                    return a, end
                break
        a = xml.rfind("<hp:p ", 0, a)
    return None


def _split_before_object(xml: str, at: int, ids) -> str:
    """at 을 품은 바깥 문단이 표·그림을 품으면 그 표·그림이 든 run 앞에서 문단을 둘로 나눈다(뒤 문단은 같은 모양, 새 id). 못 나누면 그대로."""
    a = xml.rfind("<hp:p ", 0, at + 1)
    if a < 0:
        return xml
    depth, end = 0, -1
    for m in re.finditer(r"<hp:p\b|</hp:p>", xml[a:]):
        depth += 1 if m.group(0) != "</hp:p>" else -1
        if depth == 0:
            end = a + m.end()
            break
    if end < 0 or not (a <= at < end):
        return xml
    blk = xml[a:end]
    obj = re.compile(r"<hp:(?:tbl|pic)\b").search(blk, at - a)
    if not obj:
        return xml
    run = blk.rfind("<hp:run", 0, obj.start())
    run_open = re.match(r"<hp:run\b[^>]*>", blk[run:]).group(0) if run >= 0 else "<hp:run>"
    open_ = re.match(r"<hp:p\b[^>]*>", blk).group(0)
    open2 = re.sub(r'\bid="\d+"', f'id="{ids.new()}"', open_, count=1)
    # 표·그림 바로 앞에서 run·문단을 닫고, 같은 모양의 새 문단·run 을 열어 표·그림부터 잇는다(표·그림은 run 안에 있다)
    return xml[:a] + blk[:obj.start()] + "</hp:run></hp:p>" + open2 + run_open + blk[obj.start():] + xml[end:]


def _para_bounds(xml: str, at: int) -> tuple[int, int] | None:
    """at 을 품은 가장 안쪽 문단 <hp:p …>…</hp:p> 의 범위."""
    for m in wf._LEAF_P.finditer(xml):
        if m.start() <= at < m.end():
            return m.start(), m.end()
    return None


def _cell_width(xml: str, at: int) -> int | None:
    """at 이 표 칸 안이면 그 칸의 폭(HWPUNIT) — 칸 안 절에 넣는 표는 칸 폭에 맞춘다."""
    tc = xml.rfind("<hp:tc", 0, at)
    end = xml.rfind("</hp:tc>", 0, at)
    if tc == -1 or end > tc:
        return None
    # 칸 끝은 겹친 표를 세어 찾고, 칸 폭은 그 칸 바로 밑(겹친 표 밖) 것을 읽는다 — 12-06 66차 E: 절 본문에 표가 든 칸에서 안쪽 표 첫 칸 폭(48mm)을
    # 읽어 본문 절을 「짧은 값 칸」 으로 막았다
    depth, close = 0, -1
    for t in re.finditer(r"<hp:tc\b|</hp:tc>", xml[tc:]):
        depth += 1 if t.group(0) != "</hp:tc>" else -1
        if depth == 0:
            close = tc + t.end()
            break
    cell = xml[tc:close if close > 0 else xml.find("</hp:tc>", at) + 8]
    pieces, k, last = [], 0, 0
    for t in re.finditer(r"<hp:tbl\b|</hp:tbl>", cell):          # 겹친 표를 빼낸 바깥 칸 글
        if t.group(0) != "</hp:tbl>":
            if k == 0:
                pieces.append(cell[last:t.start()])
            k += 1
        else:
            k -= 1
            if k == 0:
                last = t.end()
    if k <= 0:
        pieces.append(cell[last:])
    m = re.search(r'<hp:cellSz width="(\d+)"', "".join(pieces))
    return int(m.group(1)) - 600 if m else None


# 공문서 항목 단계 — 1. → 가. → 1) → 가) → (1) → (가) → ① . 한 단계 내려갈 때마다 한 글자씩 들여 쓴다(행정업무운영 편람의 항목 구분)
_LEVELS = (r"\d+\.", r"[가-하]\.", r"\d+\)", r"[가-하]\)", r"\(\d+\)", r"\([가-하]\)", r"[①-⑳]")
_LEVEL_RE = [re.compile(r"^\s*" + p + r"\s") for p in _LEVELS]


_HANGUL_SEQ = "가나다라마바사아자차카타파하"
_MARK_TOKEN = re.compile(r"^(\s*)(\(?)(\d{1,2}|[가-하]|[①-⑳])([.)])(\s)")


def _marker_value(tok: str) -> int | None:
    if tok.isdigit():
        return int(tok)
    if tok in _HANGUL_SEQ:
        return _HANGUL_SEQ.index(tok) + 1
    if "①" <= tok <= "⑳":
        return ord(tok) - ord("①") + 1
    return None


def _marker_text(level: int, n: int) -> str:
    """단계 번호(_LEVELS 의 차례)와 순번 → 부호 글(「1.」「가)」「(1)」「①」)."""
    letter = _HANGUL_SEQ[(n - 1) % len(_HANGUL_SEQ)]
    return [f"{n}.", f"{letter}.", f"{n})", f"{letter})", f"({n})", f"({letter})", chr(ord("①") + min(n, 20) - 1)][level]


def marker_pattern(text: str) -> list[int]:
    """본문 글에 나온 항목 부호 단계를 깊이 차례로(처음 나온 차례) — 표·도식 줄은 빼고. [2, 3, 4] 는 1) → 가) → (1)."""
    out: list[int] = []
    for ln in _plain_lines(text):
        lv = marker_level(ln)
        if lv is not None and lv not in out and _small_number(ln):
            out.append(lv)
    return out


def _plain_lines(text: str):
    fence = False
    for ln in (text or "").split("\n"):
        s = ln.strip()
        if s.startswith("```"):
            fence = not fence
            continue
        if fence or (s.startswith("|") and s.endswith("|")):
            continue
        yield ln


def _small_number(ln: str) -> bool:
    """「2026. 3. ~」 같은 날짜 줄은 항목 부호가 아니다 — 숫자 부호는 두 자리까지만."""
    m = _MARK_TOKEN.match(ln)
    return not m or not m.group(3).isdigit() or len(m.group(3)) <= 2


def unify_markers(text: str, pattern: list[int] | None) -> tuple[str, list[int]]:
    """한 문서 안 항목 부호를 하나로 — 이 본문의 부호 단계(처음 나온 차례)를 문서가 쓰는 단계(pattern)로 깊이별로 바꾼다
    (어떤 절은 1) 가) (1), 어떤 절은 1. 가. (1) 로 섞이던 것, 11-10 대화 190). 순번은 그대로(가 → 1, 2 → 나 처럼 갈래가 바뀌어도 차례 유지).
    pattern 이 없으면 이 본문의 꼴을 돌려준다(첫 절이 문서의 꼴을 정한다). 표·도식 줄은 손대지 않는다."""
    mine = marker_pattern(text)
    if not pattern or not mine or mine == pattern[:len(mine)]:
        return text, (pattern or mine)
    # 본문 단계가 꼴보다 깊으면 꼴 뒤 단계로 이어 붙인다 — 꼴을 잘라 쓴 절(below_heading)에서 「1.」→「1)」 로 바꾼 줄과
    # 원래 「1)」 줄이 같은 단계로 겹치지 않게
    ext = list(pattern) + [lv for lv in range(pattern[-1] + 1, len(_LEVELS)) if lv not in pattern]
    remap = {lv: ext[i] for i, lv in enumerate(mine) if i < len(ext)}
    out, fence = [], False
    for ln in (text or "").split("\n"):
        s = ln.strip()
        if s.startswith("```"):
            fence = not fence
        if fence or s.startswith("```") or (s.startswith("|") and s.endswith("|")):
            out.append(ln)
            continue
        lv = marker_level(ln)
        m = _MARK_TOKEN.match(ln)
        if lv is not None and lv in remap and remap[lv] != lv and m and _small_number(ln):
            n = _marker_value(m.group(3))
            if n:
                ln = m.group(1) + _marker_text(remap[lv], n) + m.group(5) + ln[m.end():]
        out.append(ln)
    return "\n".join(out), pattern


def below_heading(pattern: list[int] | None, heading: str) -> list[int]:
    """문서 번호 꼴(pattern) 가운데 절 제목의 부호 단계보다 아래 단계만 — 「1. 대내·외 여건 분석」 절 본문이 다시 「1.」「2.」 로 시작해
    위 절 번호와 헷갈리던 것(12-07 v4 7회차 요청 8). 제목에 부호가 없으면 꼴 그대로, 꼴에 아래 단계가 없으면 기본 차례(1. 가. 1) 가) (1) (가) ①)에서 제목 아래 단계."""
    pat = list(pattern or [])
    head = re.sub(r"^[^:]{1,3}:", "", str(heading or "")).strip()
    lv = marker_level(head)
    if lv is None and re.match(r"\d{1,2}\.\d{1,2}(?:\.\d{1,2})*\.?\s", head + " "):
        # 「1.1.1 추진배경」「2.3 성과관리」 처럼 점 번호 제목은 「1.」 단계 위다 — 본문이 다시 「1. 추진배경」「2. 목표」 로 써서
        # 문서 번호와 부딪히고 절이 갈려 읽혔다(12-10 v4: 같은 소제목 53번, 「1. 추진배경」 만 14번)
        lv = 0
    if lv is None or not pat:
        return pat
    # 제목 부호가 꼴에 없거나 꼴의 마지막 단계여도 본문은 제목보다 아래 단계로 — 「(1) 5개년 추진계획」 절 본문의 「1)」「가)」 가
    # 문서 꼴 첫 단계 「1.」「가.」 로 올라가 번호 차례가 거꾸로 되고 같은 소제목이 절마다 되풀이되던 것(12-12 v4 회차 11: 「1. 프로그램 개요」 19번)
    below = pat[pat.index(lv) + 1:] if lv in pat else [x for x in pat if x > lv]
    return below or list(range(lv + 1, len(_LEVELS)))


def marker_level(line: str) -> int | None:
    for i, rx in enumerate(_LEVEL_RE):
        if rx.match(line + " "):
            return i
    return None


# 항목 단계보다 위인 제목 줄 — 「Ⅱ. 」「2.1 추진배경」「1.1.1」「# 제목」. 그 아래 항목 번호는 새로 1 부터 센다
_ORDER_RESET = re.compile(r"^\s*(?:#+\s|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.?\s|[IVX]+\.\s|\d{1,2}(?:\.\d{1,2})+\.?\s|\d{1,2}-\d{1,2}\.?\s)")


def marker_order_slips(text: str) -> list[dict]:
    """본문 항목 부호의 차례가 꼬인 줄 — 단계별로 번호를 따라가 본다(12-28 특성화 회차 1229 요청 8: 「1) 가) (1)(2) 나) (1)(2)」 뒤
    「2)」 여야 할 줄을 「(2)」 로 써 같은 단계 번호가 거듭되고, 「다)」 뒤 「(1)」 이어야 할 줄을 「가)」 로 다시 시작했다).
    · 같은 단계 앞 항목(형제) 번호보다 같거나 작다(거듭·거꾸로·1 로 다시) — 그 사이에 더 위 단계 항목이 없을 때만
    · 위 단계 항목 바로 아래로 새로 내려간 단계가 1 이 아닌 수로 시작한다(글 맨 처음 항목은 앞 절에서 이어질 수 있어 보지 않는다)
    단계의 깊이는 이 글에 처음 나온 차례 — 쓰기가 문서 꼴로 바꿀 때(unify_markers) 쓰는 기준과 같아, 모델이 「1) → 가.」 처럼 공문서
    차례와 다르게 써도 문서에 들어갈 모양대로 본다. 표 줄·도식 블록·날짜 줄은 건너뛰고,
    부호 없는 소제목·문단 줄은 차례를 끊지 않는다. 「2.1」「Ⅱ.」 같은 위 제목 줄은 모든 단계를 새로 센다.
    돌려주는 것: {"line": 줄 글, "kind": "거듭"|"거꾸로"|"다시 1"|"첫 번호", "prev": 앞 형제 부호, "want": 기대 부호, "up": [위 단계 이어 부호]}"""
    lines = list(_order_lines(text))
    rank: dict[int, int] = {}                   # 단계 → 깊이(이 글에 처음 나온 차례)
    for x in lines:
        lv = marker_level(x)
        if lv is not None and lv not in rank and _small_number(x) and _line_number(x):
            rank[lv] = len(rank)
    stack: list[tuple[int, int]] = []           # (단계, 지금 번호) — 바깥부터
    out: list[dict] = []
    head = False                                # 앞 항목 뒤에 부호 없는 소제목 줄이 있었나
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if _ORDER_RESET.match(s):
            stack = []
            continue
        lv = marker_level(ln)
        n = _line_number(ln) if lv is not None and _small_number(ln) else None
        if not n:
            head = head or (lv is None and _plain_head(s))
            continue
        while stack and rank[stack[-1][0]] > rank[lv]:
            stack.pop()
        after_head, head = head, False
        loose = lv == len(_LEVELS) - 1          # ①②③ 은 단계를 나누는 데만 쓰고 차례는 보지 않는다 — 글머리표처럼 아무 단계에나 쓰인다
        if stack and stack[-1][0] == lv:
            prev = stack[-1][1]
            # 맨 바깥 단계가 부호 없는 소제목(「[프로그램 2] …」) 아래에서 1 로 다시 시작하는 것은 맞다 — 그 소제목이 위 단계 노릇을 한다.
            # 위 단계 항목 아래(가) 나) 다) 뒤 가))에서는 소제목이 있어도 차례를 끊지 않는다
            if n <= prev and not loose and not (n == 1 and after_head and len(stack) == 1):
                kind = "거듭" if n == prev else ("다시 1" if n == 1 else "거꾸로")
                up = [_marker_text(a, b + 1) for a, b in stack[:-1]]
                out.append({"line": s[:50], "kind": kind, "prev": _marker_text(lv, prev), "want": _marker_text(lv, prev + 1),
                            "up": up, "down": _marker_text(_next_level(rank, lv), 1) if kind == "다시 1" else ""})
            stack[-1] = (lv, n)
        else:
            if stack and n != 1 and not loose:
                out.append({"line": s[:50], "kind": "첫 번호", "prev": _marker_text(stack[-1][0], stack[-1][1]),
                            "want": _marker_text(lv, 1), "up": [], "down": ""})
            stack.append((lv, n))
    return out


def _head_body(ln: str) -> str:
    """항목 줄에서 부호를 뗀 글 — 「1) 대학 현황」 은 「대학 현황」."""
    m = _MARK_TOKEN.match(ln)
    if m:
        return ln[m.end():].strip()
    s = ln.strip()
    return s[1:].strip() if s and "①" <= s[0] <= "⑳" else s


def _short_head(body: str) -> bool:
    """항목 글이 짧은 소제목꼴인가 — 40자 이하, 문장 끝(함·임·음·됨·다·요·.)이 없고, 「목적: 산업 수요 반영」 처럼 쌍점 뒤에 값을 바로 단 줄이 아니다."""
    b = body.strip()
    return (0 < len(b) <= 40 and not re.search(r"(?:함|임|음|됨|다|요)[.。]?$|[.。]$", b)
            and not re.search(r"[:：]\s*\S", b))


def empty_heads(text: str) -> list[str]:
    """같은 단계 형제 항목들은 본문(아래 글·아래 단계 항목)이 있는데 혼자만 본문 없이 끝난 소제목 줄 — 돌려주는 것은 그 줄 글(앞뒤 빈칸 뗌).
    12-28 특성화 회차 1229 요청 17: 「1) 기본계획의 정원 감축 필수 조건 …」 아래 문장이 빠져 다음 줄이 바로 「2) 대학 현황 …」 이었다
    (2)·3) 아래에는 본문이 있다). 단계 판단은 차례 검사(marker_order_slips)와 같다 — 깊이는 이 글에 처음 나온 차례, 「2.1」「Ⅱ.」 같은 위 제목 줄은
    형제 묶음을 새로 연다. 본문 없음은 바로 다음 항목이 같은 단계 다음 번호거나 위 단계(또는 글 끝)이고 그 사이에 글이 한 줄도 없는 것 —
    표 줄·도식 블록·표 제목·바로 뒤 위 제목 줄도 그 아래 글로 친다. 형제가 둘 이상이고 그 가운데 절반 넘게 본문이 있을 때만 본다(짧은 항목만 늘어놓은 목록은 정상).
    코드는 고치지 않는다 — 본문을 쓸지 소제목을 뺄지는 모델이 정한다."""
    ents: list[tuple] = []                      # ("item", 단계, 줄, 번호) | ("reset",) | ("text",)
    fence = False
    for ln in (text or "").split("\n"):
        s = ln.strip()
        if s.startswith("```"):
            fence = not fence
            ents.append(("text",))
            continue
        if not s:
            continue
        if fence or (s.startswith("|") and s.endswith("|")):
            ents.append(("text",))
            continue
        if _ORDER_RESET.match(s):
            ents.append(("reset",))
            continue
        lv = marker_level(ln)
        if lv is not None and _small_number(ln) and _line_number(ln):
            ents.append(("item", lv, s, _line_number(ln)))
        else:
            ents.append(("text",))
    rank: dict[int, int] = {}
    for e in ents:
        if e[0] == "item" and e[1] not in rank:
            rank[e[1]] = len(rank)
    groups: dict[tuple, list[tuple[str, bool]]] = {}   # (위 항목 자리, 단계, 묶음 차례) → [(줄, 본문 있음)]
    stack: list[tuple[int, int]] = []           # (단계, 항목 자리)
    epoch = 0
    for i, e in enumerate(ents):
        if e[0] == "reset":
            stack, epoch = [], epoch + 1
            continue
        if e[0] != "item":
            continue
        lv = e[1]
        while stack and rank[stack[-1][0]] >= rank[lv]:
            stack.pop()
        nxt = ents[i + 1] if i + 1 < len(ents) else None
        # 바로 뒤 위 제목 줄(「3-1.」「2.1」)은 이 항목의 아래 제목일 수도 있어 본문으로 친다 — 정답 글 「3. 특성화분야 현황」 → 「3-1. …」
        # 같은 단계라도 다음 번호(n+1)가 아니면(「① 1단계 목표」 → 「① 정량 목표」 처럼 같은 부호를 아래 단계에 다시 쓴 것) 아래 항목으로 본다
        body = nxt is not None and (nxt[0] in ("text", "reset")
                                    or (nxt[0] == "item" and (rank[nxt[1]] > rank[lv] or (nxt[1] == lv and nxt[3] != e[3] + 1))))
        groups.setdefault((stack[-1][1] if stack else -1, lv, epoch), []).append((e[2], body))
        stack.append((lv, i))
    out = []
    for sibs in groups.values():
        if len(sibs) < 2 or sum(b for _, b in sibs) * 2 <= len(sibs):
            continue
        out += [s for s, b in sibs if not b and _short_head(_head_body(s))]
    return out


def _line_number(ln: str) -> int | None:
    """항목 줄의 순번 — 「3)」 은 3, 「다.」 는 3, 「③」 은 3. 한 줄에 ①②… 를 둘 넘게 늘어놓은 줄(「③ 지수 ④ 취업률」)은 항목 줄이 아니다."""
    m = _MARK_TOKEN.match(ln)
    if m:
        return _marker_value(m.group(3))
    s = ln.lstrip()
    if len(re.findall(r"[①-⑳]", s)) > 1:
        return None
    return ord(s[0]) - ord("①") + 1 if s and "①" <= s[0] <= "⑳" else None


def _plain_head(s: str) -> bool:
    """부호 없는 짧은 소제목 줄 — 문장 끝(함·임·음·다·.)이 없고 짧다. 붙임표·점 목록 줄은 아니다."""
    return (len(s) <= 60 and not re.match(r"[-•·▪*>※○◦]", s)
            and not re.search(r"(?:함|임|음|됨|다|요)[.。]?$|[.。:：]$", s))


def _order_lines(text: str):
    """차례를 볼 줄 — 표·도식 줄은 빼되, 표 머리줄 첫 칸이 항목 부호로 시작하면(「| 3) [프로그램 3] … | [증빙] … |」 처럼 항목 제목을
    표 칸에 앉힌 것) 그 칸 글을 항목 줄로 본다. 표 안 다른 줄의 번호는 표 차례라 보지 않는다."""
    fence, prev_bar = False, False
    for ln in (text or "").split("\n"):
        s = ln.strip()
        if s.startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        bar = s.startswith("|") and s.endswith("|")
        if bar:
            if not prev_bar:
                cell = s.strip("|").split("|")[0].strip()
                if marker_level(cell) is not None:
                    yield cell
            prev_bar = True
            continue
        prev_bar = False
        yield ln


def _next_level(rank: dict[int, int], lv: int) -> int:
    """이 글에서 lv 바로 아래 단계 — 글에 쓴 다음 깊이의 단계, 없으면 공문서 차례에서 아직 안 쓴 다음 단계."""
    order = sorted(rank, key=rank.get)
    i = order.index(lv)
    if i + 1 < len(order):
        return order[i + 1]
    return next((x for x in range(lv + 1, len(_LEVELS)) if x not in rank), min(lv + 1, len(_LEVELS) - 1))


class _LevelStyles:
    """항목 단계별 문단 모양 — 바탕 문단 모양을 복제해 왼쪽 여백(단계 × 한 글자)과 내어쓰기(부호 + 빈칸 폭)를 준 paraPr 를 header 에
    한 번씩 등록한다. 둘째 줄은 내용 시작 자리에 맞는다. 부호 없는 줄은 바로 앞 항목의 내용 자리에서 시작한다."""

    def __init__(self, header: str, base_pp: str, char_hu: int):
        self.header, self.base, self.ch = header, base_pp, max(char_hu, 800)
        self.cache: dict[tuple[int, int], str] = {}
        self.added: list[str] = []

    LINE_MIN = 160                     # 공문서 본문 줄 간격(%) — 바탕 모양이 이보다 좁으면 넓힌다
    TOP_GAP_PT = 4                     # 첫째 단계 항목 위 문단 간격(pt) — 「가.」「나.」 덩이가 붙어 보이지 않게

    def pp(self, left: int, hang: int, gap: int = 0) -> str:
        key = (left, hang, gap)
        if key in self.cache:
            return self.cache[key]
        m = re.search(rf'<hh:paraPr\b[^>]*\bid="{self.base}"[^>]*>.*?</hh:paraPr>', self.header, re.S)
        if not m:
            return self.base
        ids = [int(x) for x in re.findall(r'<hh:paraPr\b[^>]*\bid="(\d+)"', self.header)]
        new_id = str(max(ids) + 1)
        body = re.sub(r'(<hh:paraPr\b[^>]*\bid=")\d+(")', rf"\g<1>{new_id}\2", m.group(0), count=1)
        body = re.sub(r'<hh:align horizontal="[A-Z]+"', '<hh:align horizontal="JUSTIFY"', body, count=1)

        def margins(block: str, div: int) -> str:
            block = re.sub(r'<hc:intent value="-?\d+"', f'<hc:intent value="{-(hang // div)}"', block, count=1)
            if gap:
                block = re.sub(r'<hc:prev value="-?\d+"', f'<hc:prev value="{gap * 200 // div}"', block, count=1)
            ls = re.search(r'<hh:lineSpacing type="PERCENT" value="(\d+)"', block)
            if ls and int(ls.group(1)) < self.LINE_MIN:
                block = block[:ls.start(1)] + str(self.LINE_MIN) + block[ls.end(1):]
            return re.sub(r'<hc:left value="-?\d+"', f'<hc:left value="{(left + hang) // div}"', block, count=1)
        case = re.search(r"<hp:case\b.*?</hp:case>", body, re.S)
        if case:
            body = body[:case.start()] + margins(case.group(0), 2) + body[case.end():]
        dflt = re.search(r"<hp:default>.*?</hp:default>", body, re.S)
        if dflt:
            body = body[:dflt.start()] + margins(dflt.group(0), 1) + body[dflt.end():]
        if not case and not dflt:
            body = margins(body, 1)
        close = self.header.find("</hh:paraProperties>")
        self.header = self.header[:close] + body + self.header[close:]
        cnt = re.search(r'(<hh:paraProperties\b[^>]*\bitemCnt=")(\d+)(")', self.header)
        if cnt:
            self.header = self.header[:cnt.start(2)] + str(int(cnt.group(2)) + 1) + self.header[cnt.end(2):]
        self.cache[key] = new_id
        return new_id

    def for_lines(self, lines: list[str], base_level: int, rel_min: int | None = None) -> list[tuple[str, str]]:
        """줄마다 (문단 모양 id, 글). 깊이는 부호 단계에 고정한다 — depth_map(절 전체 줄로 fixed_depths)이 있으면 그것, 없으면 처음 나온 차례.
        「1)」 아래 「가.」 처럼 편람 차례와 다르게 써도 아래 항목은 늘 위 항목보다 들여 쓰고, 같은 부호는 글 덩이(표·도식으로 끊긴)를 건너 같은 깊이."""
        out, cont_left = [], 0
        stack = getattr(self, "_stack", None)
        if stack is None:
            stack = self._stack = []
        for ln in lines:
            lv = marker_level(ln)
            if lv is None:
                out.append((self.pp(cont_left, 0) if cont_left else self.base, ln.strip()))
                continue
            dm = getattr(self, "depth_map", None)
            depth = dm[lv] if dm and lv in dm else _push_depth(stack, lv)   # 절 전체에서 정한 부호 단계 깊이(fixed_depths)
            mk = re.match(r"^\s*(\S+)", ln).group(1)
            hang = int(self.ch * (len(mk) * 0.55 + 0.5))                 # 부호 폭(대략 반각 글자) + 빈칸
            left = depth * self.ch
            cont_left = left + hang
            gap = self.TOP_GAP_PT if depth == 1 and out else 0
            out.append((self.pp(left, hang, gap), mk + " " + ln.strip()[len(mk):].strip()))
        return out


def _push_depth(stack: list[int], lv: int) -> int:
    """부호 단계 lv 의 깊이(1부터) — 이미 나온 부호면 그 깊이로 돌아가고, 처음 나온 부호면 지금 항목 아래로 한 단계 내려간다."""
    if lv in stack:
        del stack[stack.index(lv) + 1:]
    else:
        stack.append(lv)
    return len(stack)


def fixed_depths(runs: list[list[int]]) -> dict[int, int]:
    """부호 단계 → 깊이(1부터)를 글 전체에서 하나로. runs 는 부호 단계 줄의 차례(절 제목에서 끊은 덩이마다).
    덩이마다 처음 나온 차례로 잰 깊이(_push_depth) 가운데 가장 흔한 값(같으면 얕은 쪽)이 그 부호의 깊이다. 처음 나온 차례만 따르니 같은 「가)」 가 어느 덩이에서는 1단계, 다른 덩이에서는 2단계가 돼 글자·들여쓰기가
    갈렸다(12-06 검토). 「1)」 아래 「가.」 처럼 편람과 다르게 쓴 차례는 글쓴이 차례대로 둔다. 건너뛴 단계는 제 단계 깊이."""
    from collections import Counter
    seen: dict[int, Counter] = {}
    for run in runs:
        stack: list[int] = []
        for lv in run:
            seen.setdefault(lv, Counter())[_push_depth(stack, lv)] += 1
    return {lv: min(c, key=lambda d: (-c[d], d)) for lv, c in seen.items()}


def marker_depths(lines: list[str]) -> list[int]:
    """줄마다 항목 깊이(부호 없는 줄은 바로 앞 항목의 깊이, 맨 앞이면 0) — 깊이는 부호 단계에 고정(fixed_depths)."""
    dm = fixed_depths([[lv for lv in (marker_level(x) for x in lines) if lv is not None]])
    out, cur = [], 0
    for ln in lines:
        lv = marker_level(ln)
        if lv is not None:
            cur = dm.get(lv, cur + 1)
        out.append(cur)
    return out


def _top_paras(xml: str, end: int):
    """xml[:end] 안 맨 바깥 문단(<hp:p>…</hp:p>)의 (시작, 끝) — 표 칸 안 문단은 건너뛴다."""
    depth, start = 0, None
    for t in re.finditer(r"<hp:p\b|</hp:p>", xml[:end]):
        if t.group(0) != "</hp:p>":
            if depth == 0:
                start = t.start()
            depth += 1
        else:
            depth -= 1
            if depth == 0 and start is not None:
                yield start, t.end()
            if depth < 0:
                return


def _cell_texts(row: str) -> list[str]:
    return [wf._text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", c, flags=re.S))
            for c in re.findall(r"<hp:tc\b.*?</hp:tc>", row, re.S)]


def _head_cells(frag: str) -> list[str]:
    """표의 머리줄 글(첫 두 줄 — 두 줄 머리 「졸업이수 학점 / 교양·전공·합계」 도) — 빈 칸은 뺀다."""
    rows = re.findall(r"<hp:tr\b.*?</hp:tr>", frag, re.S)[:2]
    return [t for r in rows for t in _cell_texts(r) if t]


def _hkey(t: str) -> str:
    return re.sub(r"[\s\W_]+|\d+\)$", "", str(t))


def same_head(form_head: list[str], body_head: list[str]) -> bool:
    """본문 표 머리줄이 서식 표 머리줄과 같은 표인가 — 본문 머리 칸의 6할 이상이 서식 머리 칸과 같거나 서로 품는다."""
    fk = [k for k in (_hkey(x) for x in form_head) if k]
    bk = [k for k in (_hkey(x) for x in body_head) if k]
    if len(bk) < 2 or not fk:
        return False
    hit = sum(1 for b in bk if any(b == f or (len(b) >= 2 and len(f) >= 2 and (b in f or f in b)) for f in fk))
    return hit >= 0.6 * len(bk)


def section_form_heads(data: bytes, name: str) -> list[list[str]]:
    """절(다음 절 필드 앞까지)에 든 서식 표들의 머리줄 — 본문 쓰기 지시서에 「이 표를 채운다(새로 만들지 않는다)」 로 건넨다."""
    _, secs = _open(data)
    for xml in secs.values():
        hit = _find(xml, name)
        if not hit:
            continue
        pb = _para_bounds(xml, hit.start())
        tail = xml[pb[1] if pb else hit.end():]            # 필드가 든 문단 다음부터(맨 바깥 문단 단위로 센다)
        nxt = next((m.start() for m in _BEGIN.finditer(tail) if _unq(m.group(2)).startswith("절:")), len(tail))
        out = []
        for a, b in _top_paras(tail, nxt):
            if b > nxt:
                break
            frag = tail[a:b]
            if "<hp:tbl" in frag and any(_kind(_unq(m.group(2))) == "입력" for m in _BEGIN.finditer(frag)):
                break                                       # 사람 칸(기안자·결재란 등, 입력:)을 품은 표 — 절 본문 영역이 끝났다. 끝 절이면 다음 절 필드가 없어
                                                            # 결문의 결재 표까지 「이 절의 서식 표」 로 넘겨 본문에 결재 표를 다시 쓰던 일(11-10 대화 192)
            if "<hp:tbl" not in frag or len(re.findall(r"<hp:tr\b", frag)) < 2:
                continue
            h = _head_cells(frag)
            if len(h) >= 2:
                out.append(h[:16])
        return out
    return []


def _has_values(rows: list[str], labels: list[list[str]] | None = None) -> bool:
    """표 행들(<hp:tr> XML)의 값 칸(첫 열 행 이름 밖)에 견본 글(○○·000·예) …)·머리 낱말(labels — 두 줄 머리의 아래 줄)이 아닌 글이 있는가."""
    from zzaimy.app.webhwp_edit_ops import _hint_cell
    keys = {_hkey(x) for h in (labels or []) for x in h}
    for r in rows:
        for t in _cell_texts(r)[1:]:
            t = t.strip()
            if t and not _hint_cell(t) and _hkey(t) not in keys and not re.fullmatch(r"[\s\-–—·.,:/()%명원개건회년월일]*", t):
                return True
    return False


def _drop_empty_form_tables(tail: str, form_sid: str | None = None, cols: set[int] | None = None,
                            keep_sid: str | None = None, heads: list[list[str]] | None = None, where: bool = False):
    """본문이 표를 들고 왔을 때, 같은 절(다음 절 필드 앞까지)에 남은 양식의 빈 표를 지운다 — 본문 표 밑에 같은 꼴 빈 표가 겹쳐 남지 않게.
    「빈 틀」은 사용자 글이 있는가로 가른다: 코드로 짠 양식의 표는 양식 글에 「양식 틀」 표시가 있어(webhwp_fields.mark_form_text)
    라벨·2단 머리줄·합계 행 이름이 있어도 사용자 글이 없으면 지운다. 표시가 없는 표(학교 서식)는 머리줄 말고 글자가 한 칸이라도 들면 둔다.
    cols — 본문이 넣은 표들의 열 수. 빈 틀 가운데 열 수가 같은 것이 있으면 그것만 지운다(한 절에 표가 둘인 양식 — 지표 표와 SWOT 격자 —
    에서 본문이 지표 표만 쓰면 SWOT 틀은 남게). 같은 것이 없으면 본문 표가 양식 표를 다른 꼴로 바꾼 것이라 빈 틀을 모두 지운다.
    머리줄 없는 라벨·값 격자와 「양식 틀 고정」(keep_sid — 결재란·서명란) 표는 지우지 않는다.
    where=True 면 (새 tail, 지운 첫 표가 있던 자리 또는 None) — 본문 표가 그 빈 틀 자리에 들어가게(write_section)."""
    nxt = next((m.start() for m in _BEGIN.finditer(tail) if _unq(m.group(2)).startswith("절:")), len(tail))
    nxt = min(nxt, len(tail))
    cut = []
    for a, b in _top_paras(tail, nxt):
        if b > nxt:
            break
        frag = tail[a:b]
        if "<hp:tbl" not in frag:
            continue
        rows = re.findall(r"<hp:tr\b.*?</hp:tr>", frag, re.S)
        if len(rows) < 2 or len(re.findall(r"<hp:tbl\b", frag)) > 1:      # 한 줄 상자·표 안의 표는 두고
            continue
        if keep_sid is not None and re.search(rf'<hp:p\b[^>]*\bstyleIDRef="{keep_sid}"', frag):
            continue
        judged = wf.user_text_in_table(frag, form_sid)
        # 본문이 이 서식 표와 같은 머리줄의 표를 들고 왔다 — 서식 표의 칸(견본 라벨·빈 칸)을 본문 표가 채운 것이니 서식 표를 둔 채 같은 표가
        # 두 번 남지 않게 본문 표로 바꾼다(11-10 대화 190: 새 <표> 아래 견본 표 「OO학과 00명」이 그대로). 사용자가 쓴 표(judged)는 두고
        # 자리 채우기는 머리가 정말 같은 표만 — 열 수가 같고 머리 글자가 같다. 학교 서식(판정 못 함, judged None)은 값 칸(머리 두 줄
        # 아래, 행 이름 열 밖)이 비었거나 견본 글뿐일 때만. 「구분 | …」 처럼 흔한 머리 하나 겹친 것으로 이미 채운 서식 표를 지우지 않는다
        # (12-28 v4 1229 요청 16 점검: 채운 정원 감축 총괄표가 이 판정 하나로 지워질 수 있던 길)
        m_cols = re.search(r'<hp:tbl\b[^>]*\bcolCnt="(\d+)"', frag)
        n_cols = int(m_cols.group(1)) if m_cols else max((len(_cell_texts(r)) for r in rows), default=-1)
        matched = bool(heads) and not judged and any(len(h) == n_cols and same_head(_head_cells(frag), h) for h in heads)
        if matched and judged is None and _has_values(rows[1:], heads):
            matched = False
        if matched:
            cut.append((a, b, n_cols))
            continue
        if judged:
            continue
        first = [wf._text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", c, flags=re.S))
                 for c in re.findall(r"<hp:tc\b.*?</hp:tc>", rows[0], re.S)]
        if judged is False and not (len(first) >= 2 and all(first)):
            continue                                       # 머리줄 없는 라벨·값 격자(개요·항목 표)는 본문 표로 바뀌는 자리가 아니다 — 칸을 채운다
        if judged is None:
            body_txt = "".join(re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", "".join(rows[1:])))
            if re.sub(r"\s+", "", body_txt):
                continue
        if re.sub(r"\s+", "", "".join(re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", frag[:frag.find("<hp:tbl")]))):
            continue                                       # 표 앞에 글이 같이 든 문단은 두고
        m = re.search(r'<hp:tbl\b[^>]*\bcolCnt="(\d+)"', frag)
        cut.append((a, b, int(m.group(1)) if m else 0))
    if cols and any(n in cols for _a, _b, n in cut):
        keep_matched = [x for x in cut if heads and any(same_head(_head_cells(tail[x[0]:x[1]]), h) for h in heads)]
        cut = [x for x in cut if x[2] in cols or x in keep_matched]
    for a, b, _n in reversed(cut):
        tail = tail[:a] + tail[b:]
    if where:
        return tail, (min(a for a, _b, _n in cut) if cut else None)
    return tail


_SECTION_STOP = re.compile(r"^\s*[\[［<〈(（]?\s*(?:붙임|별첨|첨부)(?:\s|\d|[\]］>〉)）.:]|$)")   # 붙임 서식 머리 줄


def _after_kept_tables(tail: str) -> int:
    """절 쓰기가 새 표·도식(과 그 뒤 글)을 넣을 자리 — 이 절(다음 절 필드 앞까지)에 남는 표가 있으면 그 마지막 표 바로 뒤, 없으면 0(절 제목 바로 뒤).
    12-28 v4 1229 요청 16: 새 표가 절 제목 바로 아래, 이미 채운 서식 표(정원 감축 총괄표) 앞에 들어가 서식 표 번호가 표31→표32 로 밀렸다.
    모델은 「표31 — 구분 | 내용」 을 보고 서식 표가 덮였다고 여겨 제 새 표를 총괄표 꼴로 다시 짜다 짜임을 망쳤다. 남는 표 뒤에 두면
    그 절의 서식 표(칸 필드·합친 칸·채운 값)는 자리도 번호도 그대로다. 사람 칸(입력:) 표·장 제목·붙임 줄을 만나면 거기서 멈춘다
    (끝 절 뒤의 결재 표·붙임 서식까지 넘어가지 않게)."""
    nxt = next((m.start() for m in _BEGIN.finditer(tail) if _unq(m.group(2)).startswith("절:")), len(tail))
    at = 0
    for a, b in _top_paras(tail, nxt):
        if b > nxt:
            break
        frag = tail[a:b]
        if "<hp:tbl" in frag:
            if any(_kind(_unq(m.group(2))) == "입력" for m in _BEGIN.finditer(frag)):
                break
            at = b
            continue
        t_ = re.sub(r"<[^>]+>", "", _PARAMS.sub("", frag)).strip()
        if t_ and (_CHAPTER_LINE.match(t_) or _SECTION_STOP.match(t_)):
            break
    return at


def _object_slot(tail: str, items: list, header: str) -> tuple[str, int]:
    """절 필드 문단 뒤 꼬리 → (빈 서식 틀을 뗀 꼬리, 새 표·도식을 넣을 자리). 본문이 표를 들고 왔으면 같은 절의 빈 서식 틀을 떼고
    (_drop_empty_form_tables) 그 첫 틀 자리에, 아니면 남는 표 뒤(_after_kept_tables)."""
    cut_at = None
    if any(k == "table" for k, _ in items):
        ncols = {max((len(r) for r in v if isinstance(r, (list, tuple))), default=0)
                 for k, v in items if k == "table" and isinstance(v, list) and v}
        heads = [[str(c) for c in v[0]] for k, v in items if k == "table" and isinstance(v, list) and v]
        tail, cut_at = _drop_empty_form_tables(tail, wf.form_style_id(header), ncols,
                                               keep_sid=wf.form_style_id(header, wf.FORM_KEEP_STYLE), heads=heads, where=True)
    return tail, (cut_at if cut_at is not None else _after_kept_tables(tail))


def drop_spare_form_tables(data: bytes, section: str) -> bytes:
    """표 도구(표 만들기·표 고치기)로 한 절을 채운 뒤, 그 절에 남은 양식의 빈 표를 지운다 — 절 쓰기(본문에 표를 들고 온 쓰기)만
    빈 틀을 지우고 표 도구로 넣은 표는 지우지 않아, 양식의 빈 예시 표가 채운 표 옆에 그대로 남았다(11-17 포스터 예시 3절·5절).
    그 절에 사용자 글이 든 표가 하나라도 있을 때만 — 아직 안 쓴 절의 양식 표는 둔다. 지우는 기준은 _drop_empty_form_tables 와 같다."""
    zin, secs = _open(data)
    header = zin.read("Contents/header.xml").decode("utf-8")
    sid, keep = wf.form_style_id(header), wf.form_style_id(header, wf.FORM_KEEP_STYLE)
    new = {}
    for n in _sec_order(secs):
        xml = secs[n]
        m = _find(xml, section)
        if not m:
            continue
        pb = _para_bounds(xml, m.start())
        if not pb:
            continue
        tail = xml[pb[1]:]
        nxt = next((x.start() for x in _BEGIN.finditer(tail) if _unq(x.group(2)).startswith("절:")), len(tail))
        filled = False
        for tb in re.findall(r"<hp:tbl\b.*?</hp:tbl>", tail[:nxt], re.S):
            j = wf.user_text_in_table(tb, sid)
            if j is None:
                rows = re.findall(r"<hp:tr\b.*?</hp:tr>", tb, re.S)
                j = bool(re.sub(r"\s+", "", "".join(re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", "".join(rows[1:])))))
            if j:
                filled = True
                break
        if not filled:
            return data
        tail2 = _drop_empty_form_tables(tail, sid, None, keep_sid=keep)
        if tail2 != tail:
            new[n] = xml[:pb[1]] + tail2
        break
    return _pack(zin, new) if new else data


_PX = re.compile(r"(<hp:p\b[^>]*>)(<hp:run\b[^>]*>)<hp:t>(.*)</hp:t></hp:run></hp:p>$", re.S)


def _find(xml: str, name: str):
    return next((m for m in _BEGIN.finditer(xml) if _unq(m.group(2)) == name), None)


def _drop_conts(xml: str, name: str) -> str:
    """이 절의 이어 쓰기 필드를 문단째 뗀다 — 여는 필드가 든 문단부터 닫는 필드가 든 문단까지(사람이 그 안에 문단을 더했어도)."""
    while True:
        m = next((m for m in _BEGIN.finditer(xml) if is_cont(_unq(m.group(2))) and section_of(_unq(m.group(2))) == name), None)
        if not m:
            return xml
        pb = _para_bounds(xml, m.start())
        if not pb:
            return xml
        sp = _span(xml, m.group(1), m.end())
        end = xml.find("</hp:p>", sp[1]) + 7 if sp else pb[1]
        xml = xml[:pb[0]] + xml[max(end, pb[1]):]


def _drop_paras(xml: str, pids) -> str:
    """문단 id 로 문단(표 문단은 표째)을 뗀다."""
    for pid in pids:
        m = re.search(rf'<hp:p id="{pid}"[^>]*>', xml)
        if not m:
            continue
        depth = 0
        for t in re.finditer(r"<hp:p\b|</hp:p>", xml[m.start():]):
            depth += 1 if t.group(0) != "</hp:p>" else -1
            if depth == 0:
                xml = xml[:m.start()] + xml[m.start() + t.end():]
                break
    return xml


def _sample_char(header: str, cp: str) -> bool:
    """글자 모양이 서식 견본·안내 글 꼴인가 — 검정이 아닌 글자 색이거나 기울임."""
    m = re.search(rf'<hh:charPr\b[^>]*\bid="{cp}"[^>]*>(?:(?!</hh:charPr>).)*</hh:charPr>', header, re.S)
    if not m:
        return False
    col = re.search(r'\btextColor="#([0-9A-Fa-f]{6})"', m.group(0))
    return bool((col and col.group(1).upper() != "000000") or "<hh:italic" in m.group(0))


def _body_char(sections, header: str) -> str | None:
    """양식 본문 글자 모양 id — 표·상자 밖 최상위 문단 가운데 긴 문장(굵지 않은 것)에 가장 많이 쓴 글자 모양. 없으면 None."""
    from collections import Counter
    bold = {m.group(1) for m in re.finditer(r"<hh:charPr\b[^>]*\bid=\"(\d+)\"[^>]*>(?:(?!</hh:charPr>).)*<hh:bold\b", header, re.S)}
    # 검정이 아닌 글자(파란 작성방법·빨간 안내)는 본문 본보기가 아니다
    bold |= {m.group(1) for m in re.finditer(r'<hh:charPr\b[^>]*\bid="(\d+)"[^>]*\btextColor="#(?!000000)[0-9A-Fa-f]{6}"', header)}
    seen: Counter = Counter()
    for s_ in sections:
        for (a, b), t in zip(s_.paras, s_.texts):
            block = s_.xml[a:b]
            if len(t or "") <= hf._ParaStyles.SHORT or "<hp:tbl" in block or "<hp:pic" in block or wf._is_heading(t):
                continue
            m = re.search(r'<hp:run\b[^>]*\bcharPrIDRef="(\d+)"', block)
            if m and m.group(1) not in bold:
                seen[m.group(1)] += 1
    return seen.most_common(1)[0][0] if seen else None


# 자리표시 칸 — 말줄임(… ... ⋯ ⋮)·줄표·「중략」「이하 생략」. 작년 양식 표의 「… | … | …」 행을 본문 표가 그대로 옮겨 남겼다(11-10 <표 5>)
_FILLER = re.compile(r"^(?:\.{2,}|…+|⋯+|⋮+|[-–—·ㆍ]+|중략|\(?이하(?:생략|동일|중략)\)?|등)$")
_ELLIPSIS = re.compile(r"^(?:\.{2,}|…+|⋯+|⋮+|중략|\(?이하(?:생략|동일|중략)\)?)$")


def drop_filler_rows(rows: list[list[str]]) -> list[list[str]]:
    """머리줄 아래에서 모든 칸이 말줄임·줄표·빈칸뿐인 행(번호 칸 하나는 있어도)을 뺀다 — 말줄임이 한 칸이라도 있어야 자리표시 행으로 본다
    (그냥 빈 행·「-」 만 든 값 행은 둔다)."""
    out = []
    for i, r in enumerate(rows):
        cells = [re.sub(r"\s+", "", str(c)) for c in r]
        rest = cells[1:] if cells and re.fullmatch(r"\d{1,3}\.?", cells[0] or "") else cells
        if (i and any(_ELLIPSIS.match(c) for c in cells if c)
                and all((not c) or _FILLER.match(c) for c in rest)):
            continue
        out.append(r)
    return out


def write_section(data: bytes, name: str, items: list[tuple[str, object]], written: dict[str, list[str]] | None = None
                  ) -> tuple[bytes, list[str]]:
    """절 본문 쓰기 — (새 바이트, 넣은 문단 id). 글 줄은 절 필드 안 문단으로, 표·도식은 필드 밖, 표 뒤 글은 이어 쓰기 필드로.
    앞서 쓴 것(필드 안 글·이어 쓰기 필드·written 의 문단)은 지운다."""
    zin, secs = _open(data)
    items = [(k, wf.clean_args(v)) for k, v in (items or []) if k in ("text", "table", "diagram")]
    header = zin.read("Contents/header.xml").decode("utf-8")
    pp, cp = hf._default_refs(header)
    solid = hf._solid_border_ids(header)
    # 서식 보존 채우기와 같은 서식 고르기 — 양식 본문 문단의 부호별 모양(1)·가) 단계 들여쓰기·글자), 두 줄 넘는 부호 문단의
    # 내어쓰기(새 paraPr 등록), 표는 양식 표의 머리 행·라벨 열·본문 칸 모양(테두리·음영·정렬·글자)
    sec_objs = [hf._Section(n, secs[n], solid) for n in sorted(secs)]
    roles = hf._role_styles(sec_objs, header)
    para_styles = hf._ParaStyles(sec_objs, header)
    hangs = hf._HangRegistry(header)
    body_cp = _body_char(sec_objs, header)
    old_ids = set((written or {}).get(name, []))
    house_text: dict = {"skip": set()}
    house_pids: set[str] = set()
    ids = wf._Ids([header, *secs.values()])
    new: dict[str, str] = {}
    put: list[str] = []
    diagrams: list[str] = []
    diagram_pids: set[str] = set()
    # 글 덩이(이웃한 글은 하나로)와 표·도식 — 첫 글 덩이는 절 필드, 표·도식 뒤 글 덩이는 이어 쓰기 필드가 된다
    segs: list[tuple[str, object]] = []
    for kind, val in items:
        if kind == "text":
            lines = hf.split_lines(str(val)) if str(val).strip() else []
            if segs and segs[-1][0] == "text":
                segs[-1][1].extend(lines)
            elif lines:
                segs.append(("text", list(lines)))
        elif (kind == "diagram" and str(val).strip()) or (kind == "table" and isinstance(val, list) and val):
            segs.append((kind, val))
    for n, xml in secs.items():
        hit = _find(xml, name)
        if not hit:
            continue
        if "<hp:drawText" in xml and wf._inside(hit.start(), wf.shape_spans(xml)):
            # 예전 작업본 — 절 필드가 장 제목 상자(글상자) 안에 박혀 있다. 상자 밖(상자를 품은 문단 뒤)으로 옮긴 뒤 쓴다(12-11)
            xml = wf.lift_shape_fields(xml, ids, only={name})[0]
            hit = _find(xml, name)
        # 앞서 쓴 것을 지운다 — 절 필드 안(여러 문단)을 비우고, 이 절의 이어 쓰기 필드와 앞서 넣은 문단(표·도식, 예전 꼴의 필드 밖 글)을 뗀다.
        # 필드 안부터 비운다(필드 안 문단 id 도 written 에 있어, 먼저 떼면 닫는 필드가 든 문단이 사라진다)
        sp = _span(xml, hit.group(1), hit.end())
        if sp:
            xml = xml[:sp[0]] + "<hp:t></hp:t>" + xml[sp[1]:]
        xml = _drop_conts(xml, name)
        if old_ids:
            xml = _drop_paras(xml, old_ids)
        hit = _find(xml, name)
        pb = _para_bounds(xml, hit.start()) if hit else None
        if not pb and hit:
            # 칸 끝 표시와 표·그림이 한 문단에 있던 절 — 칸 안을 비우면 칸 첫 문단과 표가 든 문단이 합쳐져 칸이 든 문단을 못 찾았다
            # (12-12 v4 11회차 요청 14: 「2. 특성화 계획 …」 에 「그런 절 필드가 없다」 열 번). 표·그림 앞에서 문단을 나눠 표는 제 문단에 둔다
            xml = _split_before_object(xml, hit.start(), ids)
            hit = _find(xml, name)
            pb = _para_bounds(xml, hit.start()) if hit else None
            if not pb and hit:
                # 각주처럼 문단 안에 문단을 품은 꼴(칸 끝 뒤에 단 각주) — 바깥 문단 전체를 칸 문단으로(각주는 칸 글 끝에 그대로)
                pb = _outer_para_bounds(xml, hit.start())
        if not pb:
            continue
        head_text = re.sub(r"<[^>]+>", "", name)[2:] if name.startswith("절:") else ""
        head_level = marker_level(head_text) if marker_level(head_text) is not None else 0
        # 새 문단의 글자는 그 자리(필드가 든 문단)의 글자 모양을 잇는다 — 양식 칸이 11pt 면 덧붙는 줄도 11pt
        here = re.search(r'<hp:run\b[^>]*\bcharPrIDRef="(\d+)"', xml[pb[0]:pb[1]])
        cp = here.group(1) if here else cp
        # 다만 그 자리가 제목 문단의 큰 글자를 물려받았으면(제목 바로 뒤에 박은 필드) 양식 본문 글자로 — 새 본문만 커 보이던 것(11-09)
        if body_cp and hangs.char_height(cp) > hangs.char_height(body_cp) + 100:
            cp = body_cp
        # 그 자리가 서식 견본·작성방법 글(파랑·빨강·기울임)이면 본문 글자로 — 절 본문 전체가 파란 기울임으로 들어갔다(11-12 특성화 재현)
        if body_cp and _sample_char(header, cp):
            cp = body_cp
        bf, margin = hf._table_template(xml, solid)
        if bf is None:
            header, bf = hf._inject_border_fill(header)
            margin = margin or '<hp:cellMargin left="510" right="510" top="141" bottom="141"/>'
        levels = _LevelStyles(header, pp, hangs.char_height(cp))      # 테두리 모양을 넣은 뒤의 header 에서(끝에 levels.header 로 바꿔 담는다)
        levels.depth_map = fixed_depths([[lv for lv in (marker_level(x) for k_, v_ in segs if k_ == "text" for x in v_) if lv is not None]])
        width = _cell_width(xml, hit.start()) or hf._text_width_hu(xml)
        form_marks = bool(para_styles.pick("1) 예") or para_styles.pick("가) 예"))
        # 양식이 본문 모양을 정했는가 — 부호 문단 견본 가운데 검정 글씨(본문 견본)가 있을 때만. 파랑·빨강 작성방법 안내만 있으면
        # 본문 모양은 정하지 않은 것이라 기관 프로필로(house_profile, 11-15 특성화: 작성방법 「1) …」 만 있는 Ⅰ~Ⅳ장)
        # 다만 그 견본은 이 절의 구역(이 절 필드 뒤 ~ 다음 절 필드) 안의 것만 본다 — 표지·현황 쪽의 검정 「▪」 견본 때문에 Ⅰ장 본문의
        # 「▪」 줄이 모두 양식 안내 글꼴로 남던 것(11-15 14차 18단계)
        nxt_ = re.compile(r'<hp:fieldBegin\b[^>]*\bname="절:').search(xml, pb[1])
        reg_ = xml[pb[1]:nxt_.start() if nxt_ else len(xml)]
        skip_ = set()
        for a_, b_ in _top_paras(reg_, len(reg_)):
            blk_ = reg_[a_:b_]
            t_ = re.sub(r"<[^>]+>", "", _PARAMS.sub("", blk_)).strip()
            cp_m = re.search(r'<hp:run\b[^>]*\bcharPrIDRef="(\d+)"', blk_)
            if "<hp:tbl" not in blk_ and t_ and hf.marker_of(t_) and cp_m and not _sample_char(header, cp_m.group(1)):
                skip_.add(hf.marker_of(t_))
        house_text["skip"] = skip_
        fp_ = re.match(r'<hp:p\b[^>]*\bid="(\d+)"', xml[pb[0]:])
        if fp_:
            house_pids.add(fp_.group(1))                  # 첫 줄이 든 필드 문단도
        all_lines = [ln for k, v in segs if k == "text" for ln in v]
        rel = min((lv for lv in (marker_level(x) for x in all_lines) if lv is not None), default=head_level + 1)

        def paras(lines: list[str]) -> list[str]:
            """줄마다 문단 XML(id="0") — 양식에 단계별 본문 예시가 있으면 그 모양(서식 작성자의 뜻), 없으면 공문서 단계 규칙."""
            if form_marks:
                out = []
                for line in lines:
                    lp, lc = para_styles.pick(line) or (pp, cp)
                    # 글자 크기는 이 절 자리의 본문 글자 하나로 — 견본(앞서 AURA 가 쓴 절도 견본으로 잡힌다)의 글자를 그대로 쓰니
                    # 같은 「1)」·「가)」 줄이 17.6pt·13pt 로 섞였다(11-16 시연·연수 계획서). 들여쓰기(문단 모양)는 견본대로
                    if hangs.char_height(lc) != hangs.char_height(cp):
                        lc = cp
                    if hf.marker_of(line) and len(line) > hf._ParaStyles.SHORT:
                        lp, tab_hu = hangs.hanging(lp, lc, line[:hf._MARK.match(line).end()].strip())
                        out.append(hf.marker_paragraph_xml(line, lp, lc, tab_hu))
                    else:
                        out.append(hf.paragraph_xml(line, lp, lc))
                return out
            return [hf.paragraph_xml(line, lp, cp) for lp, line in levels.for_lines(lines, head_level, rel)]

        def joined(pxs: list[str]) -> str:
            """필드 안에서 줄마다 문단을 나누는 조각 — 문단 모양·글자 모양은 줄마다 제 것."""
            s_ = ""
            for px in pxs:
                pid = ids.new()
                put.append(pid)
                m_ = _PX.match(px.replace('<hp:p id="0"', f'<hp:p id="{pid}"', 1))
                s_ += "</hp:t></hp:run></hp:p>" + m_.group(1) + m_.group(2) + "<hp:t>" + m_.group(3)
            return s_

        # 새 표·도식(과 그 뒤 글)이 들어갈 자리 — 이 절에 남는 표(채운 서식 표·칸 필드가 든 표·표 도구로 넣은 표)가 있으면 그 뒤에.
        # 본문 표가 같은 머리의 빈 서식 틀을 대신하면 그 틀이 있던 자리에(_object_slot). 여기서는 옮길지만 본다 — 자리는 필드 글을 넣은 뒤 다시 잰다
        at = _object_slot(xml[pb[1]:], items, header)[1] if any(k != "text" for k, _ in segs) else 0
        if at and len(segs) > 1 and segs[0][0] == "text" and segs[1][0] != "text":
            # 첫 글 덩이 끝의 표 제목 줄(「<표 N> …」)은 절 필드에 두지 않고 제 표와 함께 옮긴다 — 서식 표 위에 남는 제목이 되지 않게
            from zzaimy.app import webhwp_dress as _wd
            lines0 = list(segs[0][1])
            k0 = len(lines0)
            while k0 > 0 and _wd._CAP.match(lines0[k0 - 1]):
                k0 -= 1
            if k0 < len(lines0):
                segs = ([("text", lines0[:k0])] if k0 else []) + [("text", lines0[k0:])] + segs[1:]
        # 첫 글 덩이는 절 필드 안에 — 첫 줄은 필드가 든 문단에(빈 필드의 안내 글이 본문 위에 남지 않게), 나머지 줄은 필드 안 새 문단
        first = segs[0][1] if segs and segs[0][0] == "text" else []
        rest_segs = segs[1:] if first else segs
        value = "<hp:t></hp:t>"
        if first:
            p_open0 = re.match(r"<hp:p\b[^>]*>", xml[pb[0]:])
            host_pp = re.search(r'paraPrIDRef="(\d+)"', p_open0.group(0)) if p_open0 else None
            host_blk = re.search(rf'<hh:paraPr\b[^>]*\bid="{host_pp.group(1)}"[^>]*>.*?</hh:paraPr>', levels.header, re.S) if host_pp else None
            host_hang = bool(host_blk and re.search(r'<hc:intent value="-[1-9]', host_blk.group(0)))
            if form_marks and not (host_hang and marker_level(first[0]) is None):
                tail_px = paras(first[1:])
            else:
                # 양식 필드 문단이 내어쓰기 모양(작성방법 「※」 줄용)인데 첫 줄이 부호 없는 줄글이면 둘째 줄부터 19mm 안쪽으로 밀렸다 —
                # 줄글은 본문 줄과 같은 모양으로(12-25 v4 1225 요청 17 「(1) 5개년 추진계획」 첫 문단, 쪽 그림 비교)
                all_px = paras(first)
                tail_px = all_px[1:]
                # 필드 안의 첫 줄도 뒤 줄과 같은 단계 모양으로(첫 줄만 왼쪽에 붙어 보이지 않게)
                lp0 = re.search(r'paraPrIDRef="(\d+)"', all_px[0]).group(1)
                p_open = re.match(r"<hp:p\b[^>]*>", xml[pb[0]:])
                new_open = re.sub(r'paraPrIDRef="\d+"', f'paraPrIDRef="{lp0}"', p_open.group(0), count=1)
                xml = xml[:pb[0]] + new_open + xml[pb[0] + len(p_open.group(0)):]
            value = "<hp:t>" + escape(wf.clean_text(first[0], None)) + joined(tail_px) + "</hp:t>"
        hit = _find(xml, name)
        sp = _span(xml, hit.group(1), hit.end())
        if sp:
            xml = xml[:sp[0]] + value + xml[sp[1]:]
            hit = _find(xml, name)
            sp = _span(xml, hit.group(1), hit.end())
        pb = (pb[0], xml.find("</hp:p>", sp[1]) + 7 if sp else _para_bounds(xml, hit.start())[1])   # 필드가 끝나는 문단까지
        chunks = []
        k_ = 1
        for kind, val in rest_segs:
            if kind == "text":
                # 표 뒤 글 — 표 바로 뒤의 이어 쓰기 필드 안에(양식 모드에서 고칠 수 있게)
                k_ += 1
                pxs = paras(val)
                a_, b_ = wf.field_parts(cont_name(name, k_), "본문 이어 쓰기", ids)
                pid = ids.new()
                put.append(pid)
                m_ = _PX.match(pxs[0].replace('<hp:p id="0"', f'<hp:p id="{pid}"', 1))
                chunks.append(m_.group(1) + m_.group(2) + a_ + "<hp:t>" + m_.group(3) + joined(pxs[1:]) + "</hp:t>" + b_ + "</hp:run></hp:p>")
            elif kind == "diagram":
                # 도식은 표시 문단으로 넣고 다 쓴 뒤 그 자리를 도식 표로 바꾼다(webhwp_style.diagram_table — header 모양 등록이 한 곳에서)
                pid = ids.new()
                diagrams.append(str(val))
                diagram_pids.add(pid)
                chunks.append(hf.paragraph_xml(f"⟦도식{len(diagrams) - 1}⟧", pp, cp).replace('<hp:p id="0"', f'<hp:p id="{pid}"', 1))
                put.append(pid)
            else:
                rows = drop_filler_rows([[str(c) for c in r] for r in val])
                pid = ids.new()
                # 열 폭 — 표 갈래(일정·예산·현황·목록…)의 열 값 꼴별 폭 비율(실문서에서 캔 값, app/table_styles). 머리 낱말·짧은 값 하한은 table_xml 이 지킨다
                col_w, head_n = None, None
                try:
                    from zzaimy.app import table_styles as _tsty
                    from zzaimy.export import table_kinds as _tk
                    _kind, _f = _tk.classify(rows)
                    col_w = _tk.column_weights(rows, _tsty.design(_kind), _f) if _f["cols"] >= 2 else None
                    head_n = _f["head_rows"] if _f["cols"] >= 2 else None
                except Exception:
                    col_w = None
                chunks.append(hf.table_xml(rows, pp, cp, width, bf, margin, int(ids.new()), col_w, roles, char_hu=hangs.char_height(cp),
                                           head_rows=head_n)
                              .replace('<hp:p id="0"', f'<hp:p id="{pid}"', 1))
                put.append(pid)
        # 줄 배치 캐시는 글이 바뀐 필드 문단에서만 지운다(새 문단·표는 처음부터 없다). 문서 전체에서 지우면 상자 밖으로 글이 넘친다
        field_p = hf.strip_linesegs(xml[pb[0]:pb[1]])[0]
        tail_, at = _object_slot(xml[pb[1]:], items, header)
        if not chunks:
            at = 0
        new[n] = xml[:pb[0]] + field_p + tail_[:at] + "".join(chunks) + tail_[at:]
        if levels.cache:
            header = levels.header
        break
    if hangs.changed:                                     # 내어쓰기 문단 모양을 header 에 등록(채우기와 같은 방식)
        for body in re.findall(r'<hh:paraPr\b[^>]*\bid="(?:%s)"[^>]*>.*?</hh:paraPr>' % "|".join(hangs.cache.values()), hangs.header, re.S):
            close = header.find("</hh:paraProperties>")
            header = header[:close] + body + header[close:]
        cnt = re.search(r'(<hh:paraProperties\b[^>]*\bitemCnt=")(\d+)(")', header)
        if cnt:
            header = header[:cnt.start(2)] + str(int(cnt.group(2)) + len(hangs.cache)) + header[cnt.end(2):]
    if not new:
        raise KeyError(f"절 필드 「{name}」 을 찾지 못했습니다")
    out = _pack(zin, new)
    if header != zin.read("Contents/header.xml").decode("utf-8"):    # 테두리 모양을 새로 넣었으면 header 도 바꿔 담는다
        zin2 = zipfile.ZipFile(io.BytesIO(out))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zout:
            for info in zin2.infolist():
                body = header.encode("utf-8") if info.filename == "Contents/header.xml" else zin2.read(info.filename)
                zout.writestr(_zcopy(info), body, compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
        out = buf.getvalue()
    if diagrams:
        from zzaimy.app import webhwp_style
        out = webhwp_style.place_diagrams(out, diagrams, width)
    if put and set(put) - diagram_pids:
        # 새 표 — 양식에 음영 있는 표가 없으면 학교 표 모양(webhwp_style.HOUSE 위에 표 갈래 값) 통째로, 있으면 양식 선·음영은 두고
        # 머리줄 굵게·짧은 값 가운데·칸 여백만(양식을 따른 표도 글이 선에 붙지 않게)
        from zzaimy.app import webhwp_style
        # 표 갈래 디자인(kind auto) — 일정표·예산표·현황표·요약표마다 실문서에서 캔 머리줄·정렬·합계 행·글자 크기(app/table_styles)
        out = webhwp_style.apply(out, only_paras=set(put) - diagram_pids,
                                 opts={"kind": "auto"} if "head" not in roles else {"keep_borders": True, "kind": "auto"})
    try:
        # 기관 서식 프로필 — 양식이 정하지 않은 본문 글자와 새 표 칸 글자를 그 기관이 쓰는 모양으로(11-15)
        from zzaimy.app import house_profile
        out = house_profile.apply_to(out, (set(put) - diagram_pids) | house_pids, skip_marks=house_text["skip"])
    except Exception:
        pass
    return out, put


def _guide_box(frag: str) -> str | None:
    """맨 바깥 문단이 작성방법 안내 상자(한 줄 표, 안내 표시 글, 표 밖 글 없음)면 그 글, 아니면 None."""
    if "<hp:tbl" not in frag or len(re.findall(r"<hp:tbl\b", frag)) > 1 or len(re.findall(r"<hp:tr\b", frag)) != 1:
        return None
    # 필드가 든 상자는 쓸 자리다 — 다만 구조 저장이 안내 글 문단을 「문단:n」 으로 감싼 것은 안내 그대로다(11-10 대화 191)
    bare = re.sub(r'<hp:ctrl>\s*<hp:fieldBegin\b[^>]*name="문단:\d+".*?</hp:fieldBegin>\s*</hp:ctrl>', "", frag, flags=re.S)
    if _BEGIN.search(bare):
        return None
    outside = re.sub(r"<hp:tbl\b.*</hp:tbl>", "", frag, flags=re.S)
    if wf._text(outside).strip():
        return None
    txt = wf._text(frag).strip()
    return txt if wf._GUIDE.search(txt) else None


def _table_mostly_filled(frag: str, share: float = 0.8) -> bool:
    """표 조각의 칸 가운데 글이 든 칸이 share 넘게 — 칸 필드로 채운 표가 다 찼는지(안내 상자를 뗄지)."""
    if "<hp:tbl" not in frag:
        return False
    cells = re.findall(r"<hp:tc\b.*?</hp:tc>", frag, re.S)
    if len(cells) < 2:
        return False
    full = sum(1 for c in cells if wf._text(_PARAMS.sub("", c)).strip())
    return full >= share * len(cells)


def drop_guides(data: bytes, names) -> tuple[bytes, dict[str, str]]:
    """다 쓴 절의 작성방법 안내 상자를 뗀다 — (새 바이트, {절 필드: 뗀 안내 글}). 절 필드 문단 바로 앞(빈 문단은 건너뛰고, 제목·글이
    나오면 멈춤)의 안내 상자만. 필드가 표 칸 안에 있으면(배치 표) 건드리지 않는다. 아직 안 쓴 절의 안내는 남는다(사람·에이전트가 본다).
    뗀 글은 부른 쪽이 작업본 기록(meta guides)에 둔다 — 고쳐 쓰기·맡기기가 계속 읽는다(webhwp_agent.Session.section_ctx)."""
    names = [n for n in dict.fromkeys(names or []) if n]
    if not names:
        return data, {}
    zin, secs = _open(data)
    new: dict[str, str] = {}
    got: dict[str, str] = {}   # 이번 요청에 쓴 절이 하나라도 있을 때 — 채운 칸 표의 상자도 함께 본다
    for n, xml in secs.items():
        changed = False
        for name in names:
            if name in got:
                continue
            hit = _find(xml, name)
            if not hit:
                continue
            pb = _para_bounds(xml, hit.start())
            if not pb:
                continue
            head = xml[:pb[0]]
            if len(re.findall(r"<hp:p\b", head)) != head.count("</hp:p>"):
                continue                                    # 표 칸 안의 필드
            cut, texts = [], []
            for a, b in reversed(list(_top_paras(xml, pb[0]))):
                frag = xml[a:b]
                g = _guide_box(frag)
                if g:
                    cut.append((a, b))
                    texts.append(g)
                    continue
                if "<hp:tbl" in frag or "<hp:pic" in frag or wf._text(frag).strip() or _BEGIN.search(frag):
                    break
            if not cut:
                continue
            for a, b in cut:                                # 뒤에서부터(reversed 로 모았다)
                xml = xml[:a] + xml[b:]
            got[name] = "\n".join(reversed(texts))
            changed = True
        # 절 필드에 붙지 않은 안내 — (1) 바로 뒤가 칸·표 필드 묶음(표)이면 그 묶음의 필드가 다 찼을 때, (2) 바로 뒤가 제목인 위 단계 안내
        # (「2. 주요 프로그램」 처럼 제 필드 없이 아래 절들을 묶는 제목)면 그 상자부터 다음 위 단계 안내까지의 필드(아래 절 전부)가 다 찼을 때 뗀다
        filled = set(names)

        def _fields_in(frag: str) -> list[str]:
            return [_unq(m.group(2)) for m in _BEGIN.finditer(frag) if not is_cont(_unq(m.group(2)))]
        while True:
            paras = list(_top_paras(xml, len(xml)))
            boxes = []                                      # (시작, 끝, 안내 글, 「묶음」 이면 그 필드 목록 / 위 단계면 None)
            for i, (a, b) in enumerate(paras):
                g = _guide_box(xml[a:b])
                if not g:
                    continue
                nxt = next((xml[c:d] for c, d in paras[i + 1:] if wf._text(xml[c:d]).strip() or "<hp:tbl" in xml[c:d] or _BEGIN.search(xml[c:d])), "")
                if _guide_box(nxt):
                    continue
                inside = _fields_in(nxt)
                if not inside and "<hp:tbl" in nxt and _table_mostly_filled(nxt):
                    boxes.append((a, b, g, ["__filled__"]))   # 필드 없는 표가 다 찼다(설계한 양식의 「구분|내용」 표, 12-03 19차 D)
                elif inside and not inside[0].startswith("절:"):
                    boxes.append((a, b, g, inside))         # 칸·표 묶음 안내
                elif not inside:
                    boxes.append((a, b, g, None))           # 위 단계 안내
            drop = None
            tops = [x for x in boxes if x[3] is None]
            for a, b, g, inside in boxes:
                if inside == ["__filled__"]:
                    drop = (a, b, g, "표")
                    break
                if inside is None:
                    later = [t[0] for t in tops if t[0] > a]
                    inside = _fields_in(xml[b:later[0] if later else len(xml)])
                    if not any(x.startswith("절:") for x in inside):
                        continue
                nxt_ = next((xml[c:d] for c, d in paras if c >= b and ("<hp:tbl" in xml[c:d] or wf._text(xml[c:d]).strip())), "")
                if inside and (all(x in filled for x in inside) or (not inside[0].startswith("절:") and _table_mostly_filled(nxt_))):
                    # 칸 필드 묶음은 절 이름 목록에 없다 — 바로 뒤 표 칸이 실제로 거의 다 찼으면 뗀다(12-03 시나리오 D: 절 필드 없는 「1. 프로그램 개요」 의 상자가 남음)
                    drop = (a, b, g, inside[0])
                    break
            if not drop:
                break
            a, b, g, first = drop
            xml = xml[:a] + xml[b:]
            got["위:" + first] = (got.get("위:" + first, "") + "\n" + g).strip()
            changed = True
        if changed:
            new[n] = xml
    if not new:
        return data, got
    out = _pack(zin, new)
    try:                                                     # 상자를 떼면 뒤 표 번호가 당겨진다 — 표 칸 필드 이름 번호도 지금 번호로(12-05 53차 D)
        from zzaimy.app.webhwp_edit_ops import renumber_table_fields
        out, _ = renumber_table_fields(out)
    except Exception:
        pass
    return out, got


_DUP_MARK = re.compile(r"(?m)^(\s*)((?:\d{1,2}|[가-하])[.)]|\((?:\d{1,2}|[가-하])\)|[①-⑳])\s+\2(?=\s)")


def drop_double_markers(text: str) -> str:
    """줄 머리에 같은 항목 부호가 두 번(「가. 가. 목적」) 오면 하나로 — 지시서의 「가. 목적(…)」 요지를 서브가 부호째 옮겨 쓰던 일(11-10 대화 192)."""
    return _DUP_MARK.sub(r"\1\2", text or "")


def drop_field_tables(text: str, labels) -> str:
    """본문의 마크다운 표 가운데 머리줄이 문서에 이미 있는 칸 이름(기안자·검토자·결재권자 같은 사람·라벨 칸)으로 된 표를 뺀다 —
    결문의 결재 표를 본문에 흉내 내어 다시 쓰던 일(11-10 대화 192). 머리 칸의 6할 이상이 칸 이름이고 둘 이상 맞을 때만."""
    keys = {re.sub(r"[\s\W_]+", "", str(x)) for x in labels or [] if str(x).strip()}
    if not keys:
        return text
    lines, out, i = (text or "").split("\n"), [], 0
    while i < len(lines):
        s = lines[i].strip()
        if s.startswith("|") and s.endswith("|"):
            j = i
            while j < len(lines) and lines[j].strip().startswith("|") and lines[j].strip().endswith("|"):
                j += 1
            head = [c.strip() for c in s.strip("|").split("|")]
            hit = sum(1 for c in head if re.sub(r"[\s\W_]+", "", c) in keys)
            if hit >= 2 and hit >= 0.6 * len([c for c in head if c]):
                if out and re.match(r"^\s*<표[^>]*>", out[-1]):
                    out.pop()                                # 그 표 제목 줄도
                i = j
                continue
            out.extend(lines[i:j])
            i = j
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def drop_heading_echo(text: str, field: str) -> str:
    """본문 첫 줄이 절 제목을 그대로 되풀이하면 뺀다 — 제목은 양식의 절 머리에 이미 있다(「2. 성과지표 총괄표」 가 두 번 보이던 것).
    공백·기호·마크다운 # 를 뺀 글이 같을 때만 — 제목을 바꿔 쓴 줄(○○○○ → 과제 이름)은 그대로 둔다."""
    def key(s: str) -> str:
        return re.sub(r"[\s\W_]+", "", s)

    def bare(s: str) -> str:                               # 번호(1.1.·1.·가.·1)·(1)·①)와 마크다운 # 를 뗀 제목 — 「1.1. 정원 감축 계획」 아래 「1. 정원 감축 계획」(11-10 대화 190)
        s = re.sub(r"^\s*#+\s*", "", s)
        return key(re.sub(r"^\s*(?:(?:\d+\.)+\d*|[가-하]\.|\(?\d+\)|\(?[가-하]\)|[①-⑳]|[IVXⅠ-Ⅹ]+\.)\s*", "", s))
    raw_name = field.split(":", 1)[-1]
    name = key(raw_name)
    lines = text.split("\n")
    first = next((i for i, ln in enumerate(lines) if ln.strip()), None)
    if first is None or not name or (key(lines[first]) != name and not (len(bare(raw_name)) >= 2 and bare(lines[first]) == bare(raw_name))):
        return text
    rest = lines[first + 1:]
    while rest and not rest[0].strip():
        rest.pop(0)
    return "\n".join(rest) if any(x.strip() for x in rest) else text


_EMPH = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")


def drop_emphasis(text: str) -> str:
    """마크다운 굵게(**글**·__글__) 표시를 떼고 글만 남긴다 — 한글 문서에는 표시가 글자 그대로 들어갔다(10-30 「**합계** **500**」).
    문서 서식은 굵게를 쓰지 않는다(house_style). 홑 별표(각주·목록 머리)는 그대로."""
    return _EMPH.sub(lambda m: m.group(2), text or "")


def parse_body(text: str) -> list[tuple[str, object]]:
    """에이전트가 쓴 절 본문(글 + 마크다운 표 | a | b | + ```도식 블록) → items. 표 구분 줄(|---|)은 버린다."""
    items: list[tuple[str, object]] = []
    lines = _mend_fences(drop_emphasis(wf.clean_text(text, breaks=False)).split("\n"))   # 「<br>」 은 칸·줄로 나눈 뒤 바꾼다(표 줄이 끊기지 않게)
    buf: list[str] = []
    table: list[list[str]] = []
    fence: list[str] | None = None
    plain_fence = False                                     # 이름표 없는 ``` 덩이 — 화살표가 있으면 도식, 없으면 표시 줄만 뗀 글

    def flush_text():
        if buf and any(x.strip() for x in buf):
            items.append(("text", "\n".join(x for x in buf if x.strip())))
        buf.clear()

    _sep = re.compile(r"\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?")
    for li, ln in enumerate(lines):
        s = ln.strip()
        if fence is not None:                               # ```도식 … ``` 블록
            if s.startswith("```"):
                if plain_fence and not any(a in "\n".join(fence) for a in ("↓", "→", "->", "⇒", "▶")):
                    buf.extend(fence)                       # 그림이 아닌 덩이 — 글로(표시 줄 「```」 은 버린다)
                else:
                    # 이름표 없는 덩이는 열 때 앞 글을 비우지 않았다(글이 될 수도 있어서) — 도식으로 정해지면 앞 글부터 내보낸다.
                    # 안 그러면 「아래 도식과 같음」 문장이 도식 뒤로 밀렸다(12-07 v4 7회차 요청 8: 도식 둘 → 「4) …아래 일정과 같이」 「5) …아래 도식과 같음」)
                    flush_text()
                    items.append(("diagram", "\n".join(fence)))
                fence = None
            else:
                fence.append(ln)
            continue
        if re.match(r"^```\s*(도식|diagram|flow)", s) or re.fullmatch(r"```\s*\w*", s):
            # 이름표 없는 「```」 도 덩이로 — 글자 그대로 문서에 들어갔다(10-30 「``` [사업 신청] ↓ [선정 평가]」)
            plain_fence = not re.match(r"^```\s*(도식|diagram|flow)", s)
            if not plain_fence:
                flush_text()
            if table:
                items.append(("table", table))
                table = []
            fence = []
            continue
        nxt = lines[li + 1].strip() if li + 1 < len(lines) else ""
        # 끝 「|」 가 빠진 표 줄(「| 성과지표 | 목표 | 실적 | 달성률(%)」)도 표 안이거나 바로 아래가 구분 줄이면 표 줄로 — 머리줄이 글 문단으로 빠져
        # 표가 머리 없이 들어가고 달성률 열 머리를 잃던 것(11-22 한 번에 시험)
        if s.startswith("|") and s.count("|") >= 2 and (s.endswith("|") or table or _sep.fullmatch(nxt)):
            flush_text()
            if _sep.fullmatch(s):
                continue
            # 칸 안 「<br>」 → 칸 안 줄바꿈. 「｜」 는 지금 글(section_body)이 칸 안 「|」 를 표 구분자와 가르려 바꾼 글자 — 되돌린다(12-12 v4 11회차 요청 37)
            table.append([wf.HTML_BREAK.sub("\n", c).strip().replace("｜", "|") for c in s.strip("|").split("|")])
            continue
        if table:
            items.append(("table", table))
            table = []
        buf.append(wf.HTML_BREAK.sub("\n", ln))
    if table:
        items.append(("table", table))
    if fence:
        if plain_fence and not any(a in "\n".join(fence) for a in ("↓", "→", "->", "⇒", "▶")):
            buf.extend(fence)
        else:
            flush_text()
            items.append(("diagram", "\n".join(fence)))
    flush_text()
    return items



_BARE_KIND = re.compile(r"^\s*([가-힣A-Za-z]{1,8})\s*[:：]\s*(\S.*)?$")
_FENCE_KIND = re.compile(r"^\s*```\s*([가-힣A-Za-z]{1,8})\s*[:：]\s*(.*)$")
_FENCE_STYLE = {"제목", "색", "색깔", "색상", "글씨", "글자", "글자크기", "크기", "주석", "머리", "꼬리", "바닥", "아래", "칸", "숫자"}
_FENCE_HEAD = re.compile(r"^\s*(?:[가-하][.)]\s|\(?\d{1,2}[.)]\s|\(\d{1,2}\)\s|[①-⑳]\s|\d{1,2}\.\d+\.?\s|<표|&lt;표)")


def _mend_fences(lines: list[str]) -> list[str]:
    """도식 울타리 고쳐 읽기 — 「```위계: 조직도」 처럼 여는 줄에 갈래를 붙여 쓰면 「```도식」 + 「위계: 조직도」 로, 닫는 「```」 없이
    본문 소제목(「라. 운영 규정」「2) …」「<표 3>」)이 이어지면 그 앞에서 닫는다. 12-29 v4 1230 요청 31: 「```위계:」 로 연 조직도가
    울타리로 읽히지 않아 「```위계:」·항목 줄이 본문 글로 들어갔다. 닫는 줄이 없으면 뒤 글 전체가 도식으로 빨려 들 수도 있었다."""
    try:
        from zzaimy.app import diagram as _dg
        kinds = {k for k in _dg._KW if k not in _FENCE_STYLE}
    except Exception:
        kinds = set()
    out: list[str] = []
    open_: str | bool = False
    skip_to = -1
    for i_, ln in enumerate(lines):
        if i_ < skip_to:
            continue
        s = ln.strip()
        if not open_ and kinds:
            bare_ = _BARE_KIND.match(ln)
            if bare_ and bare_.group(1) in kinds:
                # 울타리 없이 쓴 도식 — 「위계: 제목」 줄 다음 「- 」 항목(들여쓰기 포함)이 이어지고 도식 글로 읽히면 울타리를 씌운다
                # (12-30 v4 1231 요청 31: 「위계: … 추진체계」 와 조직 항목 10줄이 그림이 되지 않고 본문 글로 들어갔다)
                j_ = i_ + 1
                while j_ < len(lines) and (not lines[j_].strip() or lines[j_].lstrip().startswith("- ")
                                           or ((b2_ := _BARE_KIND.match(lines[j_])) is not None and b2_.group(1) in kinds)):
                    j_ += 1
                blk_ = [x for x in lines[i_:j_]]
                while blk_ and not blk_[-1].strip():
                    blk_.pop()
                items_ = sum(1 for x in blk_ if x.lstrip().startswith("- "))
                try:
                    ok_ = items_ >= 2 and bool(_dg.parse("\n".join(blk_)))
                except Exception:
                    ok_ = False
                if ok_:
                    out += ["```도식", *blk_, "```"]
                    skip_to = i_ + len(blk_)
                    continue
        if not open_:
            m = _FENCE_KIND.match(ln)
            if m and m.group(1) in kinds:
                out += ["```도식", f"{m.group(1)}: {m.group(2).strip()}".rstrip()]
                open_ = "diagram"
                continue
            if s.startswith("```"):
                open_ = "diagram" if re.match(r"^```\s*(도식|diagram|flow)", s) else ("plain" if re.fullmatch(r"```\s*\w*", s) else False)
            out.append(ln)
            continue
        if s.startswith("```"):
            open_ = False
            out.append(ln)
            continue
        if open_ == "diagram" and _FENCE_HEAD.match(ln):            # 이름표 없는 덩이(글일 수도 있다)는 건드리지 않는다
            out.append("```")                               # 닫는 줄을 빠뜨린 도식 — 본문 소제목 앞에서 닫는다
            open_ = False
        out.append(ln)
    return out


NEXT_HEAD = "[다음 칸 제목 — 여기부터는 다음 칸의 자리다. 이 칸의 주제가 아니다]"


def _mark_next_head(tail: str, next_name: str) -> str:
    """쓸 자리 뒤 양식 글에서 다음 필드의 제목 줄을 찾아 「다음 칸 제목」 으로 표시하고, 그 뒤(다음 칸의 안내)는 뺀다.
    12-28 v4 1229 요청 24: 「(2) 1단계 세부 추진계획#10」 의 앞뒤 글이 「… [이 자리에 쓴다] 2) 특성화 전담교원 교수법·신기술 역량 강화」 라
    서브가 다음 프로그램 제목을 제 칸의 주제로 읽고(계획에 「이 절은 프로그램 2 … 《양식 지시》」) 프로그램 1 칸에 프로그램 2 글을 썼다.
    다음 필드 이름(머리·#번호·띄어쓰기·따옴표 갈래를 뺀 것)과 같은 줄이 없으면 그대로 둔다."""
    key = lambda t: re.sub(r"[\s’‘`´']+", "", re.sub(r"#\d+$", "", re.sub(r"^(?:절|칸|입력|이어):", "", str(t or "").strip())))
    want = key(next_name)
    if not tail or not want:
        return tail
    lines = tail.split("\n")
    at = next((i for i, ln in enumerate(lines) if key(ln) == want), None)
    if at is None:
        return tail
    return "\n".join(lines[:at] + [NEXT_HEAD, lines[at]])


def section_contexts(data: bytes, before: int = 900, after: int = 300) -> dict[str, str]:
    """필드마다 앞뒤의 양식 글 — 제목·작성방법 상자·예시처럼 그 자리를 쓸 때 볼 안내(앞 필드 끝 ~ 이 필드, 이 필드 끝 ~ 다음 필드).
    서브 에이전트(절 맡기기)가 그 절의 양식 글·작성방법만 보고 쓰게 하고, 상태 글이 절마다 작성방법이 요구한 요소를 보이는 데 쓴다."""
    def txt(frag: str) -> str:
        frag = re.sub(r"</hp:p>|<hp:lineBreak/>", "\n", frag)
        t = re.sub(r"<[^>]+>", "", frag)
        t = t.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&").replace("&quot;", '"')
        return "\n".join(ln.strip() for ln in t.splitlines() if ln.strip())
    _, secs = _open(data)
    out: dict[str, str] = {}
    for n in sorted(secs):
        xml = secs[n]
        allb = list(_BEGIN.finditer(xml))
        begins = [m for m in allb if not is_cont(_unq(m.group(2)))]       # 이어 쓰기 필드는 제 절의 글이라 자리 경계가 아니다
        prev_end = 0
        for k, m in enumerate(begins):
            sp = _span(xml, m.group(1), m.end())
            nxt = begins[k + 1].start() if k + 1 < len(begins) else len(xml)
            if k:
                prev_end = max([prev_end] + [s_[1] for c in allb if begins[k - 1].start() < c.start() < m.start()
                                             and (s_ := _span(xml, c.group(1), c.end()))])
            head = txt(xml[prev_end:m.start()])[-before:]
            tail = txt(xml[(sp[1] if sp else m.end()):nxt])[:after]
            if k + 1 < len(begins):
                tail = _mark_next_head(tail, _unq(begins[k + 1].group(2)))
            out.setdefault(_unq(m.group(2)), (head + ("\n[이 자리에 쓴다]\n" if head or tail else "") + tail).strip())
            prev_end = sp[1] if sp else m.end()
    return out


def _pipe_rows(tbl: str) -> str:
    """표 xml → 마크다운 표 줄(| 칸 | 칸 |). 절을 다시 쓸 때 앞서 넣은 표가 칸 글 한 줄로 넘어가, 다시 써 넣으면 표가 평문 한 줄이 됐다
    (12-11 v4 10회차 요청 37: 2.3.2·2.3.3 을 쓰자 같은 절 필드의 2.3.1 표 둘이 문단으로 바뀜). 칸 안 줄은 「 / 」 로 잇는다."""
    rows = []
    for tr in re.findall(r"<hp:tr\b.*?</hp:tr>", tbl, flags=re.S):
        cells = []
        for tc in re.findall(r"<hp:tc\b.*?</hp:tc>", tr, flags=re.S):
            lines = [" ".join(re.sub(r"<[^>]+>", " ", x).split()) for x in re.split(r"</hp:p>", tc)]
            cells.append(" / ".join(x for x in lines if x).replace("|", "｜"))
        if cells:
            rows.append("| " + " | ".join(cells) + " |")
    if not rows:
        return " ".join(re.sub(r"<[^>]+>", " ", tbl).split())
    return "\n".join(rows[:1] + ["|" + "---|" * rows[0].count(" | ") + "---|"] + rows[1:])


def section_body(data: bytes, name: str, pids=()) -> str:
    """절의 지금 글(문서 차례대로) — 절 필드 안 글, 그 뒤에 넣은 표(pids, 마크다운 표 줄로)·이어 쓰기 필드 글. 절 필드가 없으면 빈 글.
    AURA 가 쓴 것(필드 안·이어 쓰기 필드·pids 문단)만 읽는다 — 그 사이에 든 서식 표·양식 글은 절 글이 아니다. 새 표가 서식 표 뒤에
    들어가면서(write_section) 처음부터 끝까지 한 덩이로 읽으면 서식 표가 마크다운 표로 읽혀, 덧붙이기(지금 글 + 새 글을 다시 쓰기)가
    서식 표를 새 표로 하나 더 만들었다(12-28 v4 1229 요청 16)."""
    _, secs = _open(data)
    for n in sorted(secs):
        xml = secs[n]
        hit = _find(xml, name)
        if not hit:
            continue
        pb = _para_bounds(xml, hit.start())
        a = pb[0] if pb else hit.start()
        sp = _span(xml, hit.group(1), hit.end())
        spans = [(a, xml.find("</hp:p>", sp[1]) + 7 if sp else (pb[1] if pb else hit.end()))]
        for m in _BEGIN.finditer(xml):
            if is_cont(_unq(m.group(2))) and section_of(_unq(m.group(2))) == name and m.start() > a:
                s_ = _span(xml, m.group(1), m.end())
                cb = _para_bounds(xml, m.start())
                if s_:
                    spans.append((cb[0] if cb else m.start(), xml.find("</hp:p>", s_[1]) + 7))
        for pid in pids:
            m = re.search(rf'<hp:p id="{re.escape(str(pid))}"[^>]*>', xml)
            if not m or m.start() < a:
                continue
            depth = 0
            for t in re.finditer(r"<hp:p\b|</hp:p>", xml[m.start():]):
                depth += 1 if t.group(0) != "</hp:p>" else -1
                if depth == 0:
                    spans.append((m.start(), m.start() + t.end()))
                    break
        parts, end_ = [], -1
        for s0, e0 in sorted(spans):                       # 겹치는 덩이(필드 안 문단 id 도 pids 에 있다)는 한 번만
            if e0 <= end_:
                continue
            parts.append(xml[max(s0, end_):e0])
            end_ = e0
        frag = re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", "\n".join(parts), flags=re.S)
        frag = re.sub(r"<hp:tbl\b.*?</hp:tbl>", lambda t: "\n" + _pipe_rows(t.group(0)) + "\n", frag, flags=re.S)
        frag = re.sub(r"</hp:p>|<hp:lineBreak\s*/>", "\n", frag)
        return "\n".join(ln.strip() for ln in _unq(re.sub(r"<[^>]+>", "", frag)).split("\n") if ln.strip())
    return ""


def section_context(data: bytes, name: str, before: int = 900, after: int = 300) -> str:
    """한 필드의 앞뒤 양식 글(section_contexts 참고). 필드가 없으면 빈 글."""
    return section_contexts(data, before, after).get(name, "")


_CMD = re.compile(r'(<hp:stringParam name="Command"[^>]*>)Clickhere:set:\d+:Direction:wstring:\d+:(.*?) HelpState:wstring:(\d+):(.*?)(</hp:stringParam>)', re.S)


def quiet_hints(data: bytes, only: set[str] | None = None) -> tuple[bytes, list[str]]:
    """밑에 이미 내용(표 글·그림·글 문단)이 들어간 빈 절 필드의 안내 글(「본문 입력」)을 지운다 — (새 바이트, 지운 필드 이름).
    표·그림으로 채운 절도 절 필드 자체는 비어 있어 기안기가 빨간 「본문 입력」 을 띄워, 다 쓴 문서가 「영역 지정만 된」 꼴로 보였다(11-13 4차, 사용자 지적).
    필드는 그대로 둔다(공동 편집 칸·나중에 쓸 자리) — 안내 글만 비운다.
    only: 실제로 채운 절(쓰기 기록·표·그림·칸 값을 넣은 절)만 — 서식의 견본 표·작성방법 상자도 글이라, 아직 안 쓴 절의 안내까지 지우면 안 된다."""
    zin, secs = _open(data)
    changed: dict[str, str] = {}
    done: list[str] = []
    for n, xml in secs.items():
        begins = [m for m in _BEGIN.finditer(xml) if _unq(m.group(2)).startswith("절:") and not is_cont(_unq(m.group(2)))]
        if not begins:
            continue
        out, last = [], 0
        for i, m in enumerate(begins):
            sp = _span(xml, m.group(1), m.end())
            own = re.sub(r"<[^>]+>", "", _PARAMS.sub("", xml[sp[0]:sp[1]])).strip() if sp else ""
            hint = re.search(r'<hp:stringParam name="Direction">([^<]*)</hp:stringParam>', m.group(0))
            if not hint or not hint.group(1).strip() or (own and own != _unq(hint.group(1)).strip()):
                continue
            if only is not None and _unq(m.group(2)) not in only:
                continue
            end = begins[i + 1].start() if i + 1 < len(begins) else len(xml)
            region = xml[(sp[1] if sp else m.end()):end]
            region_txt = re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", region, flags=re.S)
            has = ("<hp:pic" in region or
                   any(t.strip() for t in re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", region_txt)))
            if not has:
                continue
            seg = m.group(0)
            seg2 = seg.replace(hint.group(0), '<hp:stringParam name="Direction"></hp:stringParam>')

            def _cmd(mm):
                rest = f"Direction:wstring:0: HelpState:wstring:{mm.group(3)}:{mm.group(4)}"
                return f"{mm.group(1)}Clickhere:set:{len(rest)}:{rest}{mm.group(5)}"
            seg2 = _CMD.sub(_cmd, seg2)
            out.append(xml[last:m.start()] + seg2)
            last = m.end()
            done.append(_unq(m.group(2)))
        if out:
            out.append(xml[last:])
            changed[n] = "".join(out)
    if not changed:
        return data, []
    return _pack(zin, changed), done


def _sec_order(secs: dict[str, str]) -> list[str]:
    return sorted(secs, key=lambda n: int(m.group(1)) if (m := re.search(r"(\d+)\.xml$", n)) else 0)


_ROMAN = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ"
_ROMAN_ASCII = {"I": "Ⅰ", "II": "Ⅱ", "III": "Ⅲ", "IV": "Ⅳ", "V": "Ⅴ", "VI": "Ⅵ", "VII": "Ⅶ", "VIII": "Ⅷ", "IX": "Ⅸ", "X": "Ⅹ"}
_CHAPTER_LINE = re.compile(r"^\s*([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]|(?:VIII|VII|VI|IV|IX|III|II|I|V|X))\s*[.．]\s*\S")
_SEC_NUM = re.compile(r"^(\d+(?:[.\-]\d+)*)\.?\s")          # 「1.」「2.1.」「4-1.」 — 「1)」「(1)」 은 장·절 번호가 아니다
_REF_CHAPTER = re.compile(r"([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ])\s*(?:장|[.．]?\s*(?=\d))")
_REF_NUM = re.compile(r"(?<![\d.\-’'])(\d{1,2}(?:[.\-]\d{1,2})*)(?:\s*[~∼～]\s*(\d{1,2}(?:[.\-]\d{1,2})*))?(?![\d%])(?=(\s*(?:번|절|장))?)")


def field_chapters(data: bytes) -> dict[str, str]:
    """절 필드마다 그 필드가 든 장(로마 숫자 「Ⅱ」, 장 앞 표지·현황 쪽은 빈 글). 장 제목은 글상자(장 제목 사각형) 안이어도 읽고,
    목차 줄(쪽 번호가 붙은 줄)은 장으로 보지 않는다. 같은 번호 「2.2」 가 장마다 있는 서식에서 어느 장의 것인지 가르는 데 쓴다(12-11)."""
    _, secs = _open(data)
    out: dict[str, str] = {}
    cur = ""
    for n in _sec_order(secs):
        xml = secs[n]
        marks = []
        for m in wf._LEAF_P.finditer(xml):
            t = wf._text(_PARAMS.sub("", m.group(0)))
            c = _CHAPTER_LINE.match(t)
            if c and len(t) <= 60 and not wf._TOC.search(t) and "fieldBegin" not in m.group(0):
                marks.append((m.start(), _ROMAN_ASCII.get(c.group(1), c.group(1))))
        for m in _BEGIN.finditer(xml):
            while marks and marks[0][0] < m.start():
                cur = marks.pop(0)[1]
            name = _unq(m.group(2))
            if name.startswith("절:") and not is_cont(name):
                out.setdefault(name, cur)
        if marks:
            cur = marks[-1][1]
    return out


def _sec_number(name: str) -> str:
    t = re.sub(r"#\d+$", "", name[2:] if name.startswith("절:") else name)
    m = _SEC_NUM.match(t)
    return m.group(1).replace("-", ".") if m else ""


def _expand(a: str, b: str | None) -> list[str]:
    """「1~3」「4-1~4-3」 범위를 낱낱으로(끝자리만 늘어나는 범위). 범위가 아니면 그 번호 하나."""
    a = a.replace("-", ".")
    if not b:
        return [a]
    b = b.replace("-", ".")
    pa, pb = a.split("."), b.split(".")
    if len(pa) != len(pb) or pa[:-1] != pb[:-1] or not (pa[-1].isdigit() and pb[-1].isdigit()) or not 0 <= int(pb[-1]) - int(pa[-1]) <= 20:
        return [a, b]
    return [".".join(pa[:-1] + [str(k)]) for k in range(int(pa[-1]), int(pb[-1]) + 1)]


def ref_targets(data: bytes, text: str, chapter: str | None = None) -> list[dict]:
    """요청 글의 번호(「2.2」「Ⅰ장 1.3」「4-1~4-3」「1번」)가 가리킬 수 있는 절 필드 — [{name, chapter, how, num}].
    how 는 「같은 번호」(그 번호의 절 필드) 또는 「아래 항목」(그 번호의 필드가 없어 위 번호 절 안에 쓸 항목, 「Ⅰ 2.2」 → Ⅰ장 「2.」).
    장(chapter, 요청에 「Ⅱ장」 이 있으면 그것)을 알면 그 장에서만, 모르면 장마다 하나씩 — 여러 장에서 나오면 어느 장인지 정해야 하는 번호다
    (12-11 특성화 v4: 「2.1 비전」「2.2 중장기 발전계획」 이 Ⅰ장 「2.」 의 항목인데 Ⅱ장 「2.1.1」「2.2.1」 에 쓰였다)."""
    cm = _REF_CHAPTER.search(text or "")
    if cm:
        chapter = cm.group(1)
    nums: list[str] = []
    for m in _REF_NUM.finditer(text or ""):
        if not (re.search(r"[.\-]", m.group(1)) or m.group(3)):
            continue                                       # 번호 꼴(「1.2」「4-1」) 이나 「3번」 만 — 「2명」「5개」 같은 수는 아니다
        for x in _expand(m.group(1), m.group(2)):
            if x not in nums:
                nums.append(x)
    if not nums:
        return []
    chap = field_chapters(data)
    by_ch: dict[str, list[tuple[str, str]]] = {}
    for name, ch in chap.items():
        num = _sec_number(name)
        if num:
            by_ch.setdefault(ch, []).append((name, num))
    out: list[dict] = []
    for num in nums:
        for ch, items in by_ch.items():
            if chapter is not None and ch != chapter:
                continue
            exact = [nm for nm, x in items if x == num]
            if exact:
                out += [{"name": nm, "chapter": ch, "how": "같은 번호", "num": num} for nm in exact]
                continue
            parts = num.split(".")
            for k in range(len(parts) - 1, 0, -1):
                par = [nm for nm, x in items if x == ".".join(parts[:k])]
                if par:
                    out += [{"name": nm, "chapter": ch, "how": "아래 항목", "num": num} for nm in par]
                    break
    seen, uniq = set(), []
    for x in out:
        if x["name"] not in seen:
            seen.add(x["name"])
            uniq.append(x)
    return uniq


def section_before(data: bytes, sec: str, offset: int) -> str | None:
    """문서의 한 자리(구역, 글자 위치) 바로 앞의 절 필드 이름 — 그 자리를 품은 절. 표·그림·칸 값을 넣은 곳이 어느 절인지 적는 데 쓴다."""
    _, secs = _open(data)
    last = None
    for n in _sec_order(secs):
        for m in _BEGIN.finditer(secs[n]):
            if n == sec and m.start() >= offset:
                return last
            name = _unq(m.group(2))
            if name.startswith("절:") and not is_cont(name):
                last = name
        if n == sec:
            return last
    return last


def section_of_field(data: bytes, name: str) -> str | None:
    """필드가 든 절(절 필드면 그 자신)."""
    if name.startswith("절:"):
        return name
    _, secs = _open(data)
    for n in _sec_order(secs):
        for m in _BEGIN.finditer(secs[n]):
            if _unq(m.group(2)) == name:
                return section_before(data, n, m.start())
    return None


def section_of_text(data: bytes, text: str) -> str | None:
    """이 글이 처음 나오는 문단이 든 절."""
    key = re.sub(r"\s+", "", text or "")[:40]
    if not key:
        return None
    _, secs = _open(data)
    for n in _sec_order(secs):
        xml = secs[n]
        for pm in re.finditer(r"<hp:p\b.*?</hp:p>", xml, flags=re.S):
            if key in re.sub(r"\s+", "", "".join(re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", pm.group(0)))):
                return section_before(data, n, pm.start())
    return None


def drop_empty_box(data: bytes, name: str) -> tuple[bytes, bool]:
    """절 필드 바로 뒤(빈 문단은 건너뜀)의 빈 작성 상자(칸 하나짜리 빈 표)를 뗀다 — (새 바이트, 뗐나).
    서식이 「4-4. 기타 …」 제목 아래 빈 상자만 두고 그 안에 쓰게 한 자리(11-13 8차). 본문을 절 필드에 쓰면 상자가 빈 채 아래에 남아,
    처음 쓰기 전에 뗀다. 글·그림·안쪽 표·필드가 든 상자, 칸이 둘 넘는 표는 건드리지 않는다. 필드가 표 칸 안이면 그대로 둔다."""
    zin, secs = _open(data)
    for n, xml in secs.items():
        hit = _find(xml, name)
        if not hit:
            continue
        pb = _para_bounds(xml, hit.start())
        if not pb:
            return data, False
        head = xml[:pb[0]]
        if len(re.findall(r"<hp:p\b", head)) != head.count("</hp:p>"):
            return data, False                              # 표 칸 안의 필드
        tail = xml[pb[1]:]
        for a, b in _top_paras(tail, len(tail)):
            frag = tail[a:b]
            if "<hp:tbl" not in frag:
                if wf._text(frag).strip() or "<hp:pic" in frag or _BEGIN.search(frag):
                    return data, False
                continue                                    # 빈 문단
            tbl = frag[frag.find("<hp:tbl"):]
            if (frag.count("<hp:tbl") == 1 and len(re.findall(r"<hp:tc\b", tbl)) == 1 and not wf._text(frag).strip()
                    and "<hp:pic" not in frag and not _BEGIN.search(frag)):
                secs[n] = xml[:pb[1] + a] + xml[pb[1] + b:]
                return _pack(zin, secs), True
            return data, False
        return data, False
    return data, False


def filled_parents(data: bytes, filled) -> set[str]:
    """아래 절이 채워진 위 절(제 글 없이 소제목만 묶는 절) — 「4. 특성화 분야 교육 여건」 처럼 4-1~4-4 가 다 쓰였으면 4. 의 빨간 안내 글도
    뗄 자리다(11-14 9차: 위 절 안내 「본문 입력」 이 남음). 자기 글이 있는 위 절은 이미 채운 절이라 여기서 따지지 않는다."""
    from zzaimy.app import webhwp_blocks as wb
    filled = {n for n in (filled or []) if n}
    if not filled:
        return set()
    try:
        paths = wb.field_paths(data)
    except Exception:
        return set()
    up = {re.sub(r"\s+", "", h) for n in filled for h in (paths.get(n) or [])}
    out = set()
    for name in paths:
        if not name.startswith("절:") or name in filled:
            continue
        head = re.sub(r"\s+", "", re.sub(r"#\d+$", "", name.split(":", 1)[-1]))
        if head and head in up:
            out.add(name)
    return out


def _red_chars(zin) -> set[str]:
    """빨간 글자 모양 id — 서식이 작성자에게 남긴 안내(「연구재단 문의」)를 빨강으로 적는다."""
    try:
        hdr = zin.read("Contents/header.xml").decode("utf-8", "replace")
    except KeyError:
        return set()
    out = set()
    for m in re.finditer(r'<hh:charPr\b[^>]*\bid="(\d+)"[^>]*\btextColor="#([0-9A-Fa-f]{6})"', hdr):
        r, g, b = (int(m.group(2)[i:i + 2], 16) for i in (0, 2, 4))
        if r >= 0xC0 and g <= 0x60 and b <= 0x60:
            out.add(m.group(1))
    return out


def tidy_filled(data: bytes, only) -> tuple[bytes, list[str]]:
    """다 쓴 절 안의 서식 안내 찌꺼기를 뗀다 — (새 바이트, 뗀 것 설명). 11-14 9차: 4-2 표 아래 빨간 「연구재단 문의」, 합계 행의 빈 칸 안내 「합계 입력」.
    (1) 절 필드부터 다음 절 필드까지(표 밖) 글이 모두 빨간 글자인 문단 — 서식이 작성자에게 남긴 안내다. 필드·표·그림이 든 문단은 두지 않는다.
    (2) 그 구간의 표가 6할 넘게 찼으면 아직 빈 칸·표 필드의 안내 글(「합계 입력」)을 비운다(필드는 남김).
    아직 안 쓴 절은 건드리지 않는다(사람·에이전트가 안내를 본다)."""
    only = {n for n in (only or []) if n}
    if not only:
        return data, []
    zin, secs = _open(data)
    red = _red_chars(zin)
    changed: dict[str, str] = {}
    done: list[str] = []
    for n, xml in secs.items():
        begins = [m for m in _BEGIN.finditer(xml) if _unq(m.group(2)).startswith("절:") and not is_cont(_unq(m.group(2)))]
        cuts: list[tuple[int, int, str]] = []                # (시작, 끝, 바꿀 글) — 뒤에서부터 적용
        for i, m in enumerate(begins):
            if _unq(m.group(2)) not in only:
                continue
            pb = _para_bounds(xml, m.start())
            if not pb:
                continue
            head = xml[:pb[0]]
            if len(re.findall(r"<hp:p\b", head)) != head.count("</hp:p>"):
                continue                                    # 표 칸 안의 절 필드(배치 표)는 구간을 따지지 않는다
            end = begins[i + 1].start() if i + 1 < len(begins) else len(xml)
            region = xml[pb[1]:end]
            for a, b in _top_paras(region, len(region)):
                frag = region[a:b]
                if "<hp:tbl" in frag:
                    tbl_cells = [re.sub(r"<[^>]+>", "", _PARAMS.sub("", c)).strip() for c in re.findall(r"<hp:tc\b.*?</hp:tc>", frag, flags=re.S)]
                    if tbl_cells and sum(1 for c in tbl_cells if c) >= 0.6 * len(tbl_cells):
                        new = frag
                        for fm in list(_BEGIN.finditer(frag))[::-1]:
                            nm = _unq(fm.group(2))
                            if not nm.startswith(("칸:", "표")):
                                continue
                            sp = _span(frag, fm.group(1), fm.end())
                            own = re.sub(r"<[^>]+>", "", _PARAMS.sub("", frag[sp[0]:sp[1]])).strip() if sp else ""
                            hint = re.search(r'<hp:stringParam name="Direction">([^<]*)</hp:stringParam>', fm.group(0))
                            if not hint or not hint.group(1).strip() or (own and own != _unq(hint.group(1)).strip()):
                                continue
                            seg2 = fm.group(0).replace(hint.group(0), '<hp:stringParam name="Direction"></hp:stringParam>')
                            seg2 = _CMD.sub(lambda mm: f"{mm.group(1)}Clickhere:set:{len('Direction:wstring:0: HelpState:wstring:' + mm.group(3) + ':' + mm.group(4))}:"
                                                       f"Direction:wstring:0: HelpState:wstring:{mm.group(3)}:{mm.group(4)}{mm.group(5)}", seg2)
                            new = new[:fm.start()] + seg2 + new[fm.end():]
                            done.append(f"{nm} 안내")
                        if new != frag:
                            cuts.append((pb[1] + a, pb[1] + b, new))
                    continue
                if "<hp:pic" in frag or _BEGIN.search(frag) or not red:
                    continue
                runs = re.findall(r'<hp:run\b[^>]*\bcharPrIDRef="(\d+)"[^>]*>(.*?)</hp:run>', frag, flags=re.S)
                texts = [(c, "".join(re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", body))) for c, body in runs]
                said = [(c, t) for c, t in texts if t.strip()]
                if said and all(c in red for c, _ in said) and len("".join(t for _, t in said)) <= 80:
                    cuts.append((pb[1] + a, pb[1] + b, ""))
                    done.append("빨간 안내: " + "".join(t for _, t in said).strip()[:30])
        if cuts:
            for a, b, rep in sorted(cuts, reverse=True):
                xml = xml[:a] + rep + xml[b:]
            changed[n] = xml
    if not changed:
        return data, []
    return _pack(zin, changed), done
