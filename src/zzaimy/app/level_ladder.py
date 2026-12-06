"""항목 단계 글자 맞추기 — 절 제목 > 1) > 가) > (1) 처럼 위 단계부터 아래 단계로 글자가 같거나 작아지게, 같은 단계는 문서 어디서나 같게.

절을 쓰는 길(칸 쓰기·절 쓰기·표 도구)마다 견본 문단의 글자를 물려받아, 소항목 「1) 정책 방향」(11pt)이 그 아래 본문 「가) …」(13pt)보다
작고 같은 「나)」가 11pt·13pt 로 섞였다(11-17 포스터 예시). 저장 때 문서 전체를 한 번 훑어 단계별 글자 크기를 정한다.

- AURA 가 만든 양식(「양식 틀」 스타일이 있는 문서)에만 — 학교 원본 서식은 서식 작성자의 뜻이라 손대지 않는다.
- 바탕 크기 B 는 긴 본문 문단에서 가장 흔한 크기. 1단계 항목(첫 부호) B+1pt 굵게, 2단계 B, 3단계 아래 B-1pt(10pt 아래로는 내리지 않음).
  부호 없는 문단(표 아래 설명 등)은 본문 — 바탕 크기 B, 굵게 하지 않음(3단계 아래에서는 그 크기). 절 제목(「1. 사업 개요」)은 1단계보다 1pt 이상 크게.
- 깊이는 부호 단계에 고정한다(문서 전체에서 부호마다 가장 흔한 깊이 — 같은 부호는 어느 절에서나 같은 모양).
  40자 넘는 1단계 줄은 제목 모양이 아니라 본문 크기. 절 필드 이름과 같은 글(「가. 주요 기능 구현」)도 절 제목으로 본다(12-06).
- 글꼴·색·기울임은 그대로 두고 크기·굵기만 바꾼 글자 모양을 header 에 한 번씩 등록한다. 표·그림 문단, 양식 틀 글은 건드리지 않는다.
"""
from __future__ import annotations

import re
from collections import Counter

from zzaimy.app import webhwp_fields as wf
from zzaimy.app import webhwp_write as ww

LONG = 40                      # 바탕 크기를 셀 때 쓰는 「긴 문단」 글자 수
STEP = 100                     # 한 단계 차이(HWPUNIT, 1pt)
FLOOR = 1000                   # 10pt 아래로는 내리지 않는다
_TITLE = re.compile(r"^\s*(\d{1,2}|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ])\.\s*\S")
_T = re.compile(r"<hp:t\b[^>]*>((?:[^<]|<hp:(?:tab|lineBreak|fwSpace|nbSpace|hyphen)\b[^>]*/>)*)</hp:t>")   # 「가)⇥본문」 처럼 탭이 낀 글도
_CPREF = re.compile(r'(<hp:run\b[^>]*\bcharPrIDRef=")(\d+)(")')


class _Chars:
    def __init__(self, header: str):
        self.header = header
        self.cache: dict[tuple[str, int, bool], str] = {}

    def body(self, cid: str) -> str | None:
        m = re.search(rf'<hh:charPr\b[^>]*\bid="{cid}"[^>]*>.*?</hh:charPr>', self.header, re.S)
        return m.group(0) if m else None

    def height(self, cid: str) -> int:
        m = re.search(rf'<hh:charPr\b[^>]*\bid="{cid}"[^>]*\bheight="(\d+)"', self.header)
        return int(m.group(1)) if m else 0

    def bold(self, cid: str) -> bool:
        b = self.body(cid) or ""
        return "<hh:bold" in b

    def variant(self, cid: str, height: int, bold: bool) -> str:
        if self.height(cid) == height and self.bold(cid) == bold:
            return cid
        key = (cid, height, bold)
        if key in self.cache:
            return self.cache[key]
        b = self.body(cid)
        if not b:
            return cid
        ids = [int(x) for x in re.findall(r'<hh:charPr\b[^>]*\bid="(\d+)"', self.header)]
        new_id = str(max(ids) + 1)
        nb = re.sub(r'(<hh:charPr\b[^>]*\bid=")\d+(")', rf"\g<1>{new_id}\2", b, count=1)
        nb = re.sub(r'(<hh:charPr\b[^>]*\bheight=")\d+(")', rf"\g<1>{height}\2", nb, count=1)
        if bold and "<hh:bold" not in nb:
            nb = nb.replace("</hh:charPr>", "<hh:bold/></hh:charPr>")
        if not bold:
            nb = re.sub(r"<hh:bold\s*/>", "", nb)
        close = self.header.find("</hh:charProperties>")
        self.header = self.header[:close] + nb + self.header[close:]
        cnt = re.search(r'(<hh:charProperties\b[^>]*\bitemCnt=")(\d+)(")', self.header)
        if cnt:
            self.header = self.header[:cnt.start(2)] + str(int(cnt.group(2)) + 1) + self.header[cnt.end(2):]
        self.cache[key] = new_id
        return new_id


def _paras(xml: str):
    """절 필드 뒤의 겉 문단(표·그림·양식 틀 글 빼고) — (시작, 끝, 글, 문단 XML)."""
    first = next((m.start() for m in ww._BEGIN.finditer(xml) if ww._unq(m.group(2)).startswith("절:")), None)
    if first is None:
        return
    spans = list(ww._top_paras(xml, len(xml)))
    before = [x for x in spans if x[1] <= first]
    if before:                                                   # 첫 절 제목 문단은 첫 절 필드 바로 앞에 있다
        first = before[-1][0]
    for a, b in spans:
        if a < first:
            continue
        p = xml[a:b]
        if "<hp:tbl" in p or "<hp:pic" in p or "<hp:rect" in p or "<hp:container" in p:
            continue
        t = re.sub(r"<[^>]+>", " ", "".join(_T.findall(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", p, flags=re.S)))).strip()
        if t:
            yield a, b, t, p


def _body_spans(xml: str) -> list[tuple[int, int]]:
    """절 본문 범위 — 절 필드·이어 쓰기 필드의 여는 자리부터 닫는 자리까지."""
    out = []
    for m in ww._BEGIN.finditer(xml):
        name = ww._unq(m.group(2))
        if not (name.startswith("절:") or ww.is_cont(name)):
            continue
        e = xml.find(f'beginIDRef="{m.group(1)}"', m.end())
        if e > 0:
            out.append((m.start(), e))
    return out


def apply(data: bytes) -> bytes:
    """단계별 글자 크기를 맞춘 바이트. 바꿀 것이 없거나 AURA 양식이 아니면 같은 바이트."""
    zin, secs = ww._open(data)
    header = zin.read("Contents/header.xml").decode("utf-8")
    sid = wf.form_style_id(header)
    if sid is None:
        return data
    ch = _Chars(header)
    # 절 제목 — 「1. 사업 개요」 꼴이거나, 바로 뒤 절 필드의 이름과 같은 글(「가. 주요 기능 구현」 처럼 번호 꼴이 항목과 같은 제목도).
    # 제목을 항목으로 세면 그 절의 「1)」 이 한 단계 내려가 같은 「1)」 이 절마다 14pt·13pt 로 갈렸다(12-06 E 검토)
    names = {re.sub(r"\s+", "", ww._unq(m.group(2))[2:]) for m in ww._BEGIN.finditer("".join(secs.values()))
             if ww._unq(m.group(2)).startswith("절:")}
    names.discard("")
    rows = []                  # (구역, 시작, 끝, 문단, 글, 부호 단계 | None, 제목인가)
    for n in ww._sec_order(secs):
        bodies = _body_spans(secs[n])
        for a, b, t, p in _paras(secs[n]):
            if re.search(rf'<hp:p\b[^>]*\bstyleIDRef="{sid}"', p[:400]):
                continue                                         # 양식 틀 글(안내·견본)
            no_field = re.search(r'<hp:fieldBegin\b[^>]*\bname="절:', p) is None
            # 절 본문(절·이어 쓰기 필드) 밖의 짧은 번호 줄도 양식 제목이다 — 하위 절을 품은 제목(「나. 세부 추진 내용」)은 제 필드가 없다
            outside = not any(a < e_ and b > s_ for s_, e_ in bodies)
            title = no_field and ((_TITLE.match(t) and len(t) <= 30 and ww.marker_level(t) == 0)
                                  or (len(t) <= 40 and re.sub(r"\s+", "", t) in names)
                                  or (outside and len(t) <= 40 and (ww.marker_level(t) is not None or _TITLE.match(t))))
            lv = ww.marker_level(t)
            if lv is not None and not ww._small_number(t):
                lv = None
            if lv == 0 and len(t) <= 30:
                lv = None                                        # 짧은 「1.」 줄은 항목이 아니다(제목이 아니면 본문)
            rows.append((n, a, b, p, t, lv, bool(title)))
    # 깊이는 부호 단계에 고정 — 문서 전체(절 제목에서 끊은 덩이)에서 부호마다 가장 흔한 깊이(webhwp_write.fixed_depths).
    # 처음 나온 차례로 깊이를 정하니 같은 「가)」 가 절마다 2단계·3단계로 갈렸다(12-06 검토). 「1.」 긴 줄은 늘 1단계
    runs: list[list[int]] = [[]]
    for (_n, _a, _b, _p, _t, lv, title) in rows:
        if title:
            runs.append([])
        elif lv:
            runs[-1].append(lv)
    dmap = ww.fixed_depths([r for r in runs if r])
    plan = []                  # (구역, 시작, 끝, 문단, 단계) — 단계 -1 은 절 제목, 0 은 항목 앞 본문
    sizes = Counter()
    depth = 0
    for n, a, b, p, t, lv, title in rows:
        if title:
            plan.append((n, a, b, p, -1))
            depth = 0
            continue
        marked = lv is not None
        if marked:
            depth = 1 if lv == 0 else dmap.get(lv, 1)
        # 부호 없는 문단(표 아래 설명 등)은 본문 — 굵게 하지 않고 바탕 크기(3단계 아래면 그 크기). 앞 항목 「1) …」 의
        # 굵은 큰 글씨를 물려받아 설명 문단이 통째로 굵게 보였다(11-18 포스터 예시 4절)
        d_ = depth if marked or depth >= 3 else 0
        if d_ == 1 and len(t) > LONG:
            d_ = 2             # 1단계 부호라도 긴 문장 줄은 제목 모양(한 단계 크게·굵게)이 아니라 본문 크기(12-06: 40자 넘는 「1) …」 가 14pt 굵게)
        plan.append((n, a, b, p, d_))
        if len(t) >= LONG:
            c = _CPREF.search(p)
            if c:
                # 바탕 크기는 단계 차이를 빼고 센다 — 긴 문단이 모두 1단계 항목인 문서에서 그 크기를 B 로 잡아 저장할 때마다 1pt 씩
                # 커졌다(11-28 구구단 문서: 11pt → 20pt). 긴 1단계 줄은 이제 본문 크기지만 예전 판(B+1pt 굵게)이 남은 문서도 같은 값으로 센다
                h_ = ch.height(c.group(2))
                up = STEP if (d_ == 1 or (marked and depth == 1 and ch.bold(c.group(2)))) else 0
                sizes[h_ - up + (STEP if d_ >= 3 and h_ > FLOOR else 0)] += 1
    if not sizes:
        return data
    base = sizes.most_common(1)[0][0]
    if base <= 0:
        return data

    def target(depth: int) -> tuple[int, bool]:
        if depth == -1:
            return base + 2 * STEP, True
        if depth == 1:
            return base + STEP, True
        if depth <= 2:
            return base, False
        return max(FLOOR, base - STEP), False

    new = {}
    for n in ww._sec_order(secs):
        xml = secs[n]
        edits = [(a, b, p, d) for (m, a, b, p, d) in plan if m == n]
        for a, b, p, d in reversed(edits):
            h, bold = target(d)
            if d == -1:
                c = _CPREF.search(p)
                if c and ch.height(c.group(2)) >= h:
                    continue                                     # 이미 충분히 큰 절 제목은 둔다
            q = _CPREF.sub(lambda m: m.group(1) + ch.variant(m.group(2), h, bold or (d == -1 and ch.bold(m.group(2)))) + m.group(3), p)
            if q != p:
                xml = xml[:a] + q + xml[b:]
        if xml != secs[n]:
            new[n] = xml
    if not new:
        return data
    new["Contents/header.xml"] = ch.header
    return ww._pack(zin, new)
