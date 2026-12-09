"""표 칸 하나에 든 긴 글을 쪽 경계에서 이어지게 — 문단마다 행으로 나누고 행 사이 가로줄을 감춘다(12-02).

웹 한글 기안기는 한 쪽에 다 들어가는 행을 쪽 경계에서 쪼개지 않고 통째로 다음 쪽으로 옮긴다(쪽 나눔 「나눔」·칸 최소 높이·
세로 정렬·누름틀을 바꿔도 같았다 — 시험 계정 재현, 12-02). 「보고서」 칸 하나에 본문을 다 넣은 양식(학생 프로그램 보고서)에서
1쪽 칸이 비고 본문이 2쪽에만 들어갔다. 행은 쪽 경계에서 나뉘므로, 표 전체 폭 칸 하나뿐인 행에 여러 문단의 긴 글이 들면
문단마다 행을 만들고 이어지는 행끼리 맞닿은 가로줄을 없애 한 칸처럼 보이게 한다.

다시 고쳐 쓸 때 겹치지 않게: 이어진 행(위 행의 아래줄·이 행의 윗줄이 없는 전체 폭 한 칸 행)은 머리 행에 딸린 것으로 본다.
머리 행에 긴 글이 다시 들어오면(에이전트가 본문을 통째로 다시 씀) 이어진 행 글이 모두 머리 글 안에 있을 때만 그 행들을 걷어 내고
새로 나누고, 머리에 없는 글이 있으면 머리 글 뒤에 이어 붙여 잃지 않는다.
"""
from __future__ import annotations

import re

from zzaimy.app import webhwp_fields as wf

PROSE_INDENT_PT = 10    # 첫 줄 들여쓰기(pt) — 10pt 글자 한 자
PROSE_AFTER_PT = 4      # 문단 뒤 간격(pt)
_LIST_HEAD = re.compile(r"^\s*(?:[□■○●◦▪▫◇◆※·•\-–*]|\(?\d{1,2}[.)]|[가-하][.)]|[①-⑳])")
FLOW_CHARS = 700        # 이만큼 넘는 글(여러 문단)이 든 전체 폭 칸 — 쪽의 반쯤. 짧은 칸은 그대로 둔다
_TR = re.compile(r"<hp:tr\b[^>]*>.*?</hp:tr>", re.S)
_TC = re.compile(r"<hp:tc\b.*?</hp:tc>", re.S)
_P = re.compile(r"<hp:p\b[^>]*>.*?</hp:p>", re.S)
_T = re.compile(r"<hp:t\b[^>]*>(.*?)</hp:t>", re.S)
_EMPTY_FIELD = re.compile(r"<hp:ctrl><hp:fieldBegin\b.*?</hp:fieldBegin></hp:ctrl>|<hp:ctrl><hp:fieldBegin\b[^>]*/></hp:ctrl>"
                          r"|<hp:ctrl><hp:fieldEnd\b[^>]*/></hp:ctrl>", re.S)


def _text(s: str) -> str:
    """칸·문단의 글 — <hp:t> 안의 줄 나눔·탭 같은 태그는 빼고(줄 나눔이 든 글을 0자로 셌다)."""
    return re.sub(r"<[^>]+>", " ", "".join(_T.findall(s)))


def _key(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _bigrams(s: str) -> set[str]:
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _echoed(t: str, heads: list[str]) -> bool:
    """이어진 행의 글이 머리 칸 글 어느 문단과 거의 같은가 — 띄어쓰기·낱말 몇 개를 고쳐 다시 쓴 같은 문단이면 겹친 것으로 본다."""
    if any(t in h for h in heads):
        return True
    a = _bigrams(t)
    return bool(a) and any(len(a & (b := _bigrams(h))) / max(1, len(a | b)) >= 0.5 for h in heads if h)


class _Borders:
    """header.xml 의 테두리 모양 — 원본 모양에서 윗줄·아랫줄만 없앤 모양을 만들어 id 를 돌려준다(같은 것은 한 번만)."""

    def __init__(self, header: str):
        from zzaimy.app import webhwp_style as ws
        self.hdr = ws._Header(header)                     # 문단 모양(들여쓰기·간격)도 같은 header 에 더한다
        self.made: dict[tuple[str, bool, bool], str] = {}

    @property
    def header(self) -> str:
        return self.hdr.xml

    @header.setter
    def header(self, v: str) -> None:
        self.hdr.xml = v

    def prose(self, pp: str) -> str:
        """본문 산문 문단 모양 — 첫 줄 들여쓰기(한 글자쯤)·문단 뒤 간격. 12-02 사용자: 본문 문단 들여쓰기를 기본으로, 서식을 보기 좋게."""
        return self.hdr.para_style(pp, indent=PROSE_INDENT_PT, after=PROSE_AFTER_PT)

    def _get(self, bid: str) -> str | None:
        m = re.search(rf'<hh:borderFill\b[^>]*\bid="{re.escape(bid)}".*?</hh:borderFill>', self.header, re.S)
        return m.group(0) if m else None

    def none_side(self, bid: str) -> tuple[bool, bool]:
        """(윗줄 없음, 아랫줄 없음)."""
        b = self._get(bid) or ""
        top = re.search(r'<hh:topBorder\b[^>]*type="(\w+)"', b)
        bot = re.search(r'<hh:bottomBorder\b[^>]*type="(\w+)"', b)
        return (bool(top) and top.group(1) == "NONE", bool(bot) and bot.group(1) == "NONE")

    def without(self, bid: str, top: bool, bottom: bool) -> str:
        if not (top or bottom) and self.none_side(bid) == (False, False):
            return bid
        k = (bid, top, bottom)
        if k in self.made:
            return self.made[k]
        b = self._get(bid)
        if not b:
            return bid
        ids = [int(x) for x in re.findall(r'<hh:borderFill\b[^>]*\bid="(\d+)"', self.header)]
        nid = str(max(ids) + 1)
        nb = re.sub(r'(<hh:borderFill\b[^>]*\bid=")\d+', rf"\g<1>{nid}", b, count=1)
        side = re.search(r'<hh:leftBorder\b([^>]*)/>', nb)
        for name, off in (("top", top), ("bottom", bottom)):
            if off:
                nb = re.sub(rf'<hh:{name}Border\b[^>]*/>', f'<hh:{name}Border type="NONE" width="0.1 mm" color="#000000"/>', nb, count=1)
            elif side and re.search(rf'<hh:{name}Border\b[^>]*type="NONE"', nb):
                # 남겨야 할 줄이 없는 모양(앞서 나눈 행 모양을 바탕으로 다시 나눈 경우) — 상자 옆줄과 같은 선으로 다시 긋는다(12-02: 본문 상자 아랫줄이 사라짐)
                nb = re.sub(rf'<hh:{name}Border\b[^>]*/>', f'<hh:{name}Border{side.group(1)}/>', nb, count=1)
        key = re.sub(r'\bid="\d+"', "", nb, count=1)
        for mm in re.finditer(r'<hh:borderFill\b[^>]*\bid="(\d+)".*?</hh:borderFill>', self.header, re.S):
            if re.sub(r'\bid="\d+"', "", mm.group(0), count=1) == key:       # 같은 모양이 이미 있으면 그것 — 저장마다 header 가 늘지 않게
                self.made[k] = mm.group(1)
                return mm.group(1)
        self.header = self.header.replace("</hh:borderFills>", nb + "</hh:borderFills>", 1)
        self.header = re.sub(r'(<hh:borderFills\b[^>]*\bitemCnt=")(\d+)', lambda m: m.group(1) + str(int(m.group(2)) + 1), self.header, count=1)
        self.made[k] = nid
        return nid


def _row_cell(tr: str, cols: int) -> str | None:
    """전체 폭 칸 하나뿐인 행이면 그 칸 — 안쪽 표·그림이 든 칸은 빼고."""
    tcs = _TC.findall(tr)
    if len(tcs) != 1:
        return None
    tc = tcs[0]
    sp = re.search(r'<hp:cellSpan\b[^>]*colSpan="(\d+)"[^>]*rowSpan="(\d+)"', tc)
    if not sp or int(sp.group(1)) != cols or sp.group(2) != "1":
        return None
    if "<hp:tbl" in tc or "<hp:pic" in tc or "<hp:container" in tc:
        return None
    # 절·칸·입력 필드가 든 칸은 그 필드가 글 전체를 담아야 한다(절 쓰기·칸 동기화가 필드 글을 통째로 읽고 쓴다) — 문단 필드만 든 칸만 나눈다
    if any(not wf.is_para(n) for n in re.findall(r'<hp:fieldBegin\b[^>]*\bname="([^"]*)"', tc)):
        return None
    return tc


def _bid(tc: str) -> str:
    m = re.search(r'<hp:tc\b[^>]*\bborderFillIDRef="(\d+)"', tc)
    return m.group(1) if m else ""


def _with_bid(tc: str, bid: str) -> str:
    return re.sub(r'(<hp:tc\b[^>]*\bborderFillIDRef=")\d+', rf"\g<1>{bid}", tc, count=1)


def _explode(p: str) -> list[str]:
    """줄 나눔(<hp:lineBreak/>)으로 이은 한 문단을 줄마다 문단으로 — 칸 쓰기(set_cells)가 줄바꿈을 줄 나눔으로 넣어 본문 전체가 한 문단이었다.
    누름틀(여닫이)은 첫 줄 문단에 둔다. 빈 줄(줄 나눔 두 번)은 문단 사이 여백이 대신한다."""
    if "<hp:lineBreak" not in p:
        return [p]
    po = re.match(r"<hp:p\b[^>]*>", p).group(0)
    cp = (re.search(r'<hp:run\b[^>]*\bcharPrIDRef="(\d+)"', p) or [0, "0"])[1]
    ctrls = "".join(re.findall(r"<hp:ctrl>.*?</hp:ctrl>", p, re.S))
    body = re.sub(r"<hp:ctrl>.*?</hp:ctrl>", "", p, flags=re.S)
    inner = "".join(re.findall(r"<hp:t\b[^>]*>(.*?)</hp:t>", body, re.S))
    segs = [x for x in re.split(r"<hp:lineBreak\s*/>", inner) if re.sub(r"<[^>]+>", "", x).strip()]
    if len(segs) < 2:
        return [p]
    begin = "".join(re.findall(r"<hp:ctrl><hp:fieldBegin\b.*?</hp:fieldBegin></hp:ctrl>", ctrls, re.S))
    end = "".join(re.findall(r"<hp:ctrl><hp:fieldEnd\b[^>]*/></hp:ctrl>", ctrls))
    out = []
    for k, seg in enumerate(segs):
        pre, post = (begin, end) if k == 0 else ("", "")
        out.append(f'{po}<hp:run charPrIDRef="{cp}">{pre}<hp:t>{seg}</hp:t>{post}</hp:run></hp:p>')
    return out


def _unwrap_field(paras: list[str]) -> list[str]:
    """칸 글을 감싼 누름틀(첫 문단에서 열려 끝 문단에서 닫힘)을 첫 문단 안에서 닫게 — 행으로 나누면 필드가 행을 건너 깨진다."""
    if len(paras) < 2:
        return paras
    first, last = paras[0], paras[-1]
    ends = re.findall(r'<hp:ctrl><hp:fieldEnd\b[^>]*/></hp:ctrl>', last)
    opens = re.findall(r'<hp:fieldBegin\b[^>]*\bid="(\d+)"', first)
    out = list(paras)
    for fe in ends:
        bid = re.search(r'beginIDRef="(\d+)"', fe)
        if bid and bid.group(1) in opens and fe not in first:
            out[-1] = out[-1].replace(fe, "", 1)
            out[0] = re.sub(r"(</hp:run>)(?!.*</hp:run>)", fe + r"\1", out[0], count=1, flags=re.S)
    return out


def _flow_table(tbl: str, borders: _Borders) -> tuple[str, int]:
    m = re.match(r"<hp:tbl\b[^>]*>", tbl)
    if not m:
        return tbl, 0
    head = m.group(0)
    if 'pageBreak="NONE"' in head:
        return tbl, 0
    cols = int((re.search(r'colCnt="(\d+)"', head) or [0, 0])[1])
    inner = tbl[m.end():]
    if re.search(r"<hp:tbl\b", inner):                    # 안쪽 표가 있는 표는 행 셈이 어긋나기 쉬워 건드리지 않는다
        return tbl, 0
    rows = _TR.findall(inner)
    if not rows or cols < 1:
        return tbl, 0
    # 위 행에서 내려와 나눌 행을 덮는 행 합침이 있으면 건드리지 않는다
    spans = [(int(a), int(b)) for a, b in re.findall(r'<hp:cellAddr\b[^>]*rowAddr="(\d+)"/>.*?<hp:cellSpan\b[^>]*rowSpan="(\d+)"', inner, re.S)]
    out_rows: list[str] = []
    changed = 0
    i = 0
    while i < len(rows):
        tr = rows[i]
        tc = _row_cell(tr, cols)
        if tc is None:
            out_rows.append(tr)
            i += 1
            continue
        # 이 행에 딸린 이어진 행
        j = i + 1
        cont: list[str] = []
        while j < len(rows):
            c2 = _row_cell(rows[j], cols)
            prev = _row_cell(rows[j - 1], cols)
            if c2 is None or prev is None or not (borders.none_side(_bid(prev))[1] and borders.none_side(_bid(c2))[0]):
                break
            cont.append(c2)
            j += 1
        body_txt = _text(tc)
        paras = _P.findall(re.search(r"<hp:subList\b[^>]*>(.*)</hp:subList>", tc, re.S).group(1)) if "<hp:subList" in tc else []
        if len(body_txt) > FLOW_CHARS:
            paras = [q for p0 in paras for q in _explode(p0)]
        long_ = len(body_txt) > FLOW_CHARS and len([p for p in paras if _text(p).strip()]) >= 2
        if not long_:
            out_rows.append(tr)
            out_rows += rows[i + 1:j]
            i = j
            continue
        r0 = int(re.search(r'rowAddr="(\d+)"', tc).group(1))
        if any(a < r0 <= a + b - 1 for a, b in spans if b > 1):
            out_rows.append(tr)
            i += 1
            continue
        heads = [_key(_text(p)) for p in paras]
        extra = [p for c in cont for p in _P.findall(c) if _key(_text(p)) and not _echoed(_key(_text(p)), heads)]
        paras = _unwrap_field(paras) + extra                # 머리에 없는 이어진 행 글은 잃지 않게 뒤에 붙인다
        # 빈 문단은 행으로 만들지 않는다 — 글 없이 빈 누름틀(여닫이 한 쌍)만 든 문단도 빈 문단이다(12-04 G 39차: 「문단:14」 빈 누름틀 문단이
        # 다 빈 행 둘로 남음). 그림·글상자 같은 다른 컨트롤이 든 문단은 남긴다
        paras = [p for k, p in enumerate(paras) if k == 0 or _text(p).strip() or "<hp:ctrl" in _EMPTY_FIELD.sub("", p)]
        base = _bid(tc)
        s0 = tc.find("<hp:subList")
        s1 = tc.find(">", s0) + 1
        e0 = tc.rfind("</hp:subList>")
        new = []
        last = len(paras) - 1
        for k, p in enumerate(paras):
            t_ = _text(p).strip()
            if t_ and not _LIST_HEAD.match(t_):           # 목록(□·○·-·1.)이 아닌 산문 문단만 들여 쓴다
                pp_ = re.search(r'<hp:p\b[^>]*\bparaPrIDRef="(\d+)"', p)
                if pp_:
                    p = p.replace(pp_.group(0), pp_.group(0)[:-len(pp_.group(1)) - 1] + borders.prose(pp_.group(1)) + '"', 1)
            p = re.sub(r"<hp:linesegarray\b.*?</hp:linesegarray>|<hp:linesegarray\b[^>]*/>", "", p, flags=re.S)   # 옛 칸의 줄 배치 — 남기면 행 경계에서 줄이 겹쳐 그려졌다
            cell = tc[:s1] + p + tc[e0:]
            # 칸 안 여백 — 좌우 3mm, 맨 위·맨 아래 2mm, 문단 사이 1.5mm(여백 0 이면 기안기가 앞 문단 끝 줄과 다음 행 첫 줄을 겹쳐 그렸다)
            mg = f'<hp:cellMargin left="850" right="850" top="{567 if k == 0 else 141}" bottom="{567 if k == last else 425}"/>'
            cell = re.sub(r"<hp:cellMargin\b[^>]*/>", mg, cell, count=1) if "<hp:cellMargin" in cell else cell.replace("</hp:tc>", mg + "</hp:tc>", 1)
            cell = (re.sub(r'(<hp:tc\b[^>]*\bhasMargin=")\d', r"\g<1>1", cell, count=1) if re.match(r'<hp:tc\b[^>]*\bhasMargin=', cell)
                    else cell.replace("<hp:tc ", '<hp:tc hasMargin="1" ', 1))
            cell = re.sub(r'(<hp:cellSz\b[^>]*height=")\d+', r"\g<1>1000", cell, count=1)
            cell = _with_bid(cell, borders.without(base, k > 0, k < len(paras) - 1))
            new.append(cell)
        tr_open = re.match(r"<hp:tr\b[^>]*>", tr).group(0)
        out_rows += [tr_open + c + "</hp:tr>" for c in new]
        changed += 1
        i = j
    if not changed:
        return tbl, 0
    # 행 번호를 다시 매긴다(위에서부터, 행마다 그 행 칸의 rowAddr 를 행 차례로)
    fixed = []
    for n, tr in enumerate(out_rows):
        fixed.append(re.sub(r'(<hp:cellAddr\b[^>]*rowAddr=")\d+', rf"\g<1>{n}", tr))
    start = inner.find(rows[0])
    end = inner.rfind(rows[-1]) + len(rows[-1])
    head2 = re.sub(r'\browCnt="\d+"', f'rowCnt="{len(fixed)}"', head, count=1)
    return head2 + inner[:start] + "".join(fixed) + inner[end:], changed


def flow_xml(xml: str, header: str) -> tuple[str, str, int]:
    """구역 xml 의 겉 표들에서 긴 글 칸을 행으로 나눈다 — (새 xml, 새 header, 나눈 칸 수)."""
    borders = _Borders(header)
    spans = wf._all_tables(xml)
    outer = [(a, b) for a, b in spans if not any(x < a and b <= y for x, y in spans)]
    n = 0
    for a, b in sorted(outer, reverse=True):
        seg = xml[a:b]
        if re.search(r"<hp:tbl\b", seg[5:]):              # 안쪽 표가 든 겉 표는 건드리지 않는다
            continue
        new, k = _flow_table(seg, borders)
        if k:
            xml = xml[:a] + new + xml[b:]
            n += k
    return xml, borders.header, n


def _border_without_id(hdr: str, bid: str) -> str:
    m = re.search(rf'<hh:borderFill\b[^>]*\bid="{re.escape(bid)}".*?</hh:borderFill>', hdr, re.S)
    return re.sub(r'\bid="\d+"', "", m.group(0), count=1) if m else ""


def _unflow_table(tbl: str, header: str) -> tuple[str, int]:
    m = re.match(r"<hp:tbl\b[^>]*>", tbl)
    if not m:
        return tbl, 0
    head = m.group(0)
    cols = int((re.search(r'colCnt="(\d+)"', head) or [0, 0])[1])
    inner = tbl[m.end():]
    if re.search(r"<hp:tbl\b", inner):
        return tbl, 0
    rows = _TR.findall(inner)
    if not rows:
        return tbl, 0
    b = _Borders.__new__(_Borders)                       # header 를 읽기만 — 모양을 더하지 않는다
    from zzaimy.app import webhwp_style as ws
    b.hdr, b.made = ws._Header(header), {}
    out, i, n = [], 0, 0
    while i < len(rows):
        tc = _row_cell(rows[i], cols)
        if tc is None or not b.none_side(_bid(tc))[1] or b.none_side(_bid(tc))[0]:
            out.append(rows[i])
            i += 1
            continue
        j, cont = i + 1, []
        while j < len(rows):
            c2 = _row_cell(rows[j], cols)
            if c2 is None or not b.none_side(_bid(c2))[0]:
                break
            cont.append(c2)
            j += 1
            if not b.none_side(_bid(c2))[1]:
                break                                     # 아랫줄이 있는 행이 이 칸의 끝
        if not cont:
            out.append(rows[i])
            i += 1
            continue
        paras = "".join(re.search(r"<hp:subList\b[^>]*>(.*)</hp:subList>", c, re.S).group(1) for c in cont)
        e0 = tc.rfind("</hp:subList>")
        merged = tc[:e0] + paras + tc[e0:]
        # 나눌 때 첫 문단 안에서 닫은 문단 필드를 다시 칸 글 끝에서 닫는다 — 아니면 칸 쓰기가 첫 문단만 바꿔 옛 문단이 남았다
        sub = re.search(r"(<hp:subList\b[^>]*>)(.*)(</hp:subList>)", merged, re.S)
        ps = _P.findall(sub.group(2))
        if len(ps) > 1:
            fe = re.search(r"<hp:ctrl><hp:fieldEnd\b[^>]*beginIDRef=\"(\d+)\"[^>]*/></hp:ctrl>", ps[0])
            if fe and re.search(rf'<hp:fieldBegin\b[^>]*\bid="{fe.group(1)}"', ps[0]):
                first = ps[0].replace(fe.group(0), "", 1)
                # 끝 문단이 빈 다른 문단 필드(양식의 「문단:13」 같은 꼬리)면 그 앞 문단에서 닫는다
                k = len(ps) - 1
                lastp = re.sub(r"(</hp:run>)(?!.*</hp:run>)", fe.group(0) + r"\1", ps[k], count=1, flags=re.S)
                body2 = sub.group(2).replace(ps[0], first, 1)
                body2 = body2[::-1].replace(ps[k][::-1], lastp[::-1], 1)[::-1]
                merged = merged[:sub.start(2)] + body2 + merged[sub.end(2):]
        # 테두리를 원래 한 칸 모양으로 — 머리 칸 모양에 마지막 행의 아랫줄을 단 모양이 header 에 있으면 그것
        last_bot = re.search(r"<hh:bottomBorder\b[^>]*/>", re.search(rf'<hh:borderFill\b[^>]*\bid="{_bid(cont[-1])}".*?</hh:borderFill>', header, re.S).group(0))
        want = re.sub(r"<hh:bottomBorder\b[^>]*/>", last_bot.group(0) if last_bot else "", _border_without_id(header, _bid(tc)), count=1)
        for mm in re.finditer(r'<hh:borderFill\b[^>]*\bid="(\d+)".*?</hh:borderFill>', header, re.S):
            if re.sub(r'\bid="\d+"', "", mm.group(0), count=1) == want:
                merged = _with_bid(merged, mm.group(1))
                break
        tr_open = re.match(r"<hp:tr\b[^>]*>", rows[i]).group(0)
        out.append(tr_open + merged + "</hp:tr>")
        n += 1
        i = j
    if not n:
        return tbl, 0
    fixed = [re.sub(r'(<hp:cellAddr\b[^>]*rowAddr=")\d+', rf"\g<1>{k}", tr) for k, tr in enumerate(out)]
    start = inner.find(rows[0])
    end = inner.rfind(rows[-1]) + len(rows[-1])
    head2 = re.sub(r'\browCnt="\d+"', f'rowCnt="{len(fixed)}"', head, count=1)
    return head2 + inner[:start] + "".join(fixed) + inner[end:], n


def unflow_xml(xml: str, header: str) -> tuple[str, int]:
    """flow_xml 로 나눈 행을 다시 한 칸으로 — 편집 도구가 문서를 열 때. 에이전트는 칸 하나로 보고 고치고(표 보기·칸 쓰기·행 지우기),
    저장할 때 다시 나눈다. 나뉜 행이 보이면 에이전트가 「남은 행」 으로 여겨 지워 본문이 첫 문단만 남았다(12-02 실사용 시험)."""
    spans = wf._all_tables(xml)
    outer = [(a, b) for a, b in spans if not any(x < a and b <= y for x, y in spans)]
    n = 0
    for a, b in sorted(outer, reverse=True):
        new, k = _unflow_table(xml[a:b], header)
        if k:
            xml = xml[:a] + new + xml[b:]
            n += k
    return xml, n


KEEP_EMPTY_MAX = 2          # 제목과 표 사이 빈 문단이 이보다 많으면 「다음 문단과 함께」 사슬을 잇지 않는다
_HEADING = re.compile(r"^\s*(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.|\d{1,2}(?:\.\d{1,2})*\.?|[가-하]\.|\(\d{1,2}\)|[□■])\s*\S")


def keep_headings(xml: str, header: str) -> tuple[str, str, int]:
    """번호 제목 문단(「3. 참여 현황」, 40자 이하) 바로 뒤에 표가 오면 제목에 「다음 문단과 함께」 를 켠다 — 제목만 쪽 끝에 남고 표가
    다음 쪽으로 넘어갔다(12-03 시나리오 D). 본문 맨 위 단계 문단만(표 칸 안 문단은 건드리지 않는다). (새 xml, 새 header, 켠 수)."""
    from zzaimy.app import webhwp_style as ws
    hdr = ws._Header(header)
    tops = list(re.finditer(r"<hp:p\b[^>]*>.*?</hp:p>", xml, re.S))
    # 문단 앞에서 열린 칸 수 — 문단마다 앞쪽 글 전체를 다시 세던 것(문단 수×글 길이)이 저장마다 십수 초였다(12-10 v4 42요청).
    # 고침은 뒤에서부터라 앞쪽 글은 처음 xml 과 같다
    import bisect
    opens = [m.start() for m in re.finditer(r"<hp:tc\b", xml)]
    closes = [m.start() for m in re.finditer(r"</hp:tc>", xml)]
    n = 0
    out = xml
    for i in range(len(tops) - 1, -1, -1):
        p = tops[i].group(0)
        if "<hp:tbl" in p or "<hp:pic" in p:
            continue
        at = tops[i].start()
        if bisect.bisect_left(opens, at) != bisect.bisect_left(closes, at):
            continue                                        # 표 칸 안
        txt = re.sub(r"<[^>]+>", "", re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", p, flags=re.S)).strip()
        if not txt or len(txt) > 40 or not _HEADING.match(txt):
            continue
        def _plain(q: str) -> str:
            return re.sub(r"<[^>]+>", "", re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", q, flags=re.S)).strip()
        between, tbl_at = [], None
        for j in range(i + 1, len(tops)):
            q = tops[j].group(0)
            if "<hp:tbl" in q:
                tbl_at = j
                break
            if _plain(q):
                break
            between.append(j)                               # 제목과 표 사이의 빈 문단(빈 절 필드 자리) — 이것도 다음과 함께여야 사슬이 이어진다
        if tbl_at is None or len(between) > KEEP_EMPTY_MAX:
            continue                                        # 빈 문단이 여럿이면 묶지 않는다 — 제목·빈 줄 덩이가 통째로 넘어가 쪽 끝이 비었다(12-06)
        for j in [*reversed(between), i]:                   # 뒤에서부터 바꿔 앞 자리가 밀리지 않게
            q = tops[j].group(0)
            m = re.match(r'<hp:p\b[^>]*\bparaPrIDRef="(\d+)"', q)
            if not m:
                continue
            pp = hdr.para_style(m.group(1), keep_next=True)
            if pp == m.group(1):
                continue
            newq = q.replace(m.group(0), m.group(0)[:-len(m.group(1)) - 1] + pp + '"', 1)
            out = out[:tops[j].start()] + newq + out[tops[j].end():]
            n += 1
    return out, hdr.xml, n


# ── 긴 글 칸은 위에서부터 ──
# 양식 본문 칸은 높이를 고정하고 세로 가운데(vertAlign="CENTER")인 것이 많다. 칸 안에 표가 든 칸은 행으로 나누지 않으니(위 _flow_table)
# 글이 칸 높이보다 짧으면 가운데로 몰려 칸 위쪽 4~5줄이 비었다(12-06 G 양식 검토). 여러 문단·표가 든 긴 글 칸만 위 맞춤으로 바꾼다 —
# 이름·값 같은 짧은 칸, 그림 한 장과 설명 한 줄 칸은 양식 맞춤 그대로.
LONG_CELL_CHARS = 150      # 문단 셋 이상이면서 이만큼 넘는 글
LONG_CELL_ANY = 500        # 문단 수와 상관없이 이만큼 넘는 글
_LEAF_P = re.compile(r"<hp:p\b[^>]*>.*?</hp:p>", re.S)


def _cell_spans(xml: str) -> list[tuple[int, int]]:
    """모든 칸 범위(안쪽 표의 칸 포함) — 여는 태그와 짝이 맞는 닫는 태그까지."""
    out, stack = [], []
    for m in re.finditer(r"<hp:tc\b|</hp:tc>", xml):
        if m.group(0) == "</hp:tc>":
            if stack:
                out.append((stack.pop(), m.end()))
        else:
            stack.append(m.start())
    return sorted(out)


def _strip_tables(s: str) -> str:
    """안쪽 표를 뺀 글 — 칸 자신의 문단만 세게."""
    spans = wf._all_tables(s)
    top = [(a, b) for a, b in spans if not any(x < a and b <= y for x, y in spans if (x, y) != (a, b))]
    for a, b in sorted(top, reverse=True):
        s = s[:a] + "<hp:t>☐</hp:t>" + s[b:]          # 표 자리 표시(글자 하나) — 표가 든 문단도 빈 문단으로 세지 않게
    return s


def long_cell(tc: str) -> bool:
    """칸 하나(<hp:tc>…</hp:tc>)가 긴 글 칸인가 — 여러 문단의 긴 글, 또는 표·그림과 글 문단이 함께 든 칸."""
    own = _strip_tables(tc)
    nested = own != tc or "<hp:pic" in own
    paras = [t for t in (_text(p).strip() for p in _LEAF_P.findall(own)) if t]
    chars = sum(len(_key(t)) for t in paras)
    if chars > LONG_CELL_ANY:
        return True
    if len(paras) >= 3 and chars >= LONG_CELL_CHARS:
        return True
    return nested and len(paras) >= 3 and chars >= 100


def top_long_cells(xml: str) -> tuple[str, int]:
    """긴 글 칸의 세로 맞춤을 위로 — (새 xml, 바꾼 칸 수). 이미 위 맞춤이면 그대로."""
    hits = []
    for a, b in _cell_spans(xml):
        tc = xml[a:b]
        m = re.search(r'<hp:subList\b[^>]*\bvertAlign="(CENTER|BOTTOM)"', tc)
        if not m:
            continue
        inner = re.search(r"<hp:tbl\b", tc)
        if inner and inner.start() < m.start():
            continue                                        # 이 칸 자신의 subList 가 아니라 안쪽 표 칸의 것
        if long_cell(tc):
            hits.append((a + m.start(1), a + m.end(1)))
    for s, e in sorted(hits, reverse=True):
        xml = xml[:s] + "TOP" + xml[e:]
    return xml, len(hits)


# ── 그림 문단 위 간격 ── 사진(그림·사진 표)이 든 문단이 바로 위 표와 맞닿아 표 아래선에 붙었다(12-06 검토: 위 간격 0).
# 바로 앞 맨 바깥 문단이 표이고 그 사이 글이 없을 때, 위 간격이 0 인 그림 문단에만 위 간격을 준다.
PIC_BEFORE_PT = 8


def _top_level_paras(xml: str) -> list[tuple[int, int]]:
    out, depth, start = [], 0, None
    for m in re.finditer(r"<hp:p\b|</hp:p>", xml):
        if m.group(0) == "</hp:p>":
            depth -= 1
            if depth == 0 and start is not None:
                out.append((start, m.end()))
                start = None
        else:
            if depth == 0:
                start = m.start()
            depth += 1
    return out


def space_pictures(xml: str, header: str) -> tuple[str, str, int]:
    """(새 xml, 새 header, 바꾼 문단 수)."""
    from zzaimy.app import webhwp_style as ws
    hdr = ws._Header(header)
    tops = _top_level_paras(xml)
    hits = []
    for k in range(1, len(tops)):
        a, b = tops[k]
        p = xml[a:b]
        if "<hp:pic" not in p or _text(_strip_tables(p) if "<hp:tbl" in p else p).replace("\u2610", "").strip():
            continue                                        # 글이 든 문단(글 사이 그림)은 둔다
        prev = xml[tops[k - 1][0]:tops[k - 1][1]]
        if "<hp:tbl" not in prev or "<hp:pic" in prev:
            continue
        m = re.match(r'<hp:p\b[^>]*\bparaPrIDRef="(\d+)"', p)
        if not m:
            continue
        blk = re.search(rf'<hh:paraPr\b[^>]*\bid="{m.group(1)}"[^>]*>.*?</hh:paraPr>', hdr.xml, re.S)
        if not blk or any(v != "0" for v in re.findall(r'<hc:prev value="(-?\d+)"', blk.group(0))):
            continue
        new_pp = hdr.para_style(m.group(1), before=PIC_BEFORE_PT)
        if new_pp != m.group(1):
            hits.append((a + m.start(1), a + m.end(1), new_pp))
    for s_, e_, v in sorted(hits, reverse=True):
        xml = xml[:s_] + v + xml[e_:]
    return xml, hdr.xml, len(hits)
