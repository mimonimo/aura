"""마치기 전 문서 다시 보기 — 27B 가 「완료」를 말하기 전에 작업본을 다시 읽게 하는 자료.

사람이 문서를 다 쓰고 처음부터 훑어보며 고치듯, 에이전트가 finish 를 부르면 코드가 작업본을 읽어
절마다 무엇이 들었는지(문단 수·표 머리줄)와 눈에 띄는 문제 후보를 글로 돌려준다. 고칠지·어떻게 고칠지는
27B 가 판단한다(코드는 보여 주기만 — 사례 규칙으로 고치지 않는다). 11-17 포스터 예시: 다른 절에 들어간 표,
빈 예시 표, 「확인 필요」, 한자 섞임, 같은 글이 되풀이된 열, 머리줄 없는 표, 1) 없이 시작한 2) 를 「완료」 뒤에야 찾았다.
"""
from __future__ import annotations

import json
import re

from zzaimy.app import webhwp_write as ww

_PH = re.compile(r"확인\s*필요|○○|\(\s*\)|XX|본문\s*입력|(?<![A-Za-z])O{3,}(?![A-Za-z])|△△")     # 「1. OOO」 양식 자리표시(12-22)
_HAN = re.compile(r"[一-鿿]+|[぀-ヿ]+")                  # 한자·일본 가나(「추진 기반として」, 12-27 v4 1227 격차 분석)
class _Match:
    def __init__(self, text: str, start: int, end: int):
        self._t, self._s, self._e = text, start, end

    def group(self, _i: int = 0) -> str:
        return self._t

    def start(self) -> int:
        return self._s

    def end(self) -> int:
        return self._e


class _Tables:
    """표 꺼내기 — 짝을 맞춰 표 안 표도 따로 꺼낸다(표 시작 순서 = 작업본 표 번호). 12-05 E 49차: 정규식 <hp:tbl.*?</hp:tbl> 이
    바깥 표를 안쪽 표 끝에서 잘라, LINC 캡스톤 양식처럼 표 안에 든 기본 정보 표(목적·운영기간·담당교수)가 다시 읽기에서 통째로 빠졌다.
    바깥 표 글에서는 안쪽 표를 뺀다(두 번 세지 않게). finditer 의 start/end 는 맨 바깥 표 자리(안쪽 표는 빈 자리)."""
    _OPEN = re.compile(r"<hp:tbl\b")
    _CLOSE = "</hp:tbl>"

    def _spans(self, xml: str) -> list[list]:
        """[시작, 끝, 깊이, 자식 번호들] — 시작 순서. 한 번 훑어 부모-자식을 함께 적는다(표마다 전체를 다시 훑지 않게)."""
        out: list[list] = []
        stack: list[int] = []
        i = 0
        while True:
            mo = self._OPEN.search(xml, i)
            mc = xml.find(self._CLOSE, i)
            if mc < 0 and not mo:
                break
            if mo and (mc < 0 or mo.start() < mc):
                if stack:
                    out[stack[-1]][3].append(len(out))
                stack.append(len(out))
                out.append([mo.start(), -1, len(stack) - 1, []])
                i = mo.end()
            else:
                if stack:
                    out[stack.pop()][1] = mc + len(self._CLOSE)
                i = mc + len(self._CLOSE)
        # 절 필드가 표 칸 안에 있으면 절 경계가 표 가운데를 지나 닫는 꼬리 없는 표가 남는다 — 절 끝까지를 그 표로 읽는다
        # (12-05 E 49차: 「붙임」 칸의 절 필드로 머리의 기본 정보 표가 다시 읽기에서 빠졌다)
        for o in out:
            if o[1] < 0:
                o[1] = len(xml)
        return out

    def _own(self, xml: str, spans: list, k: int) -> str:
        a, b = spans[k][0], spans[k][1]
        parts, pos = [], a
        for c in spans[k][3]:
            a2, b2 = spans[c][0], spans[c][1]
            parts.append(xml[pos:a2])
            pos = b2
        parts.append(xml[pos:b])
        return "".join(parts)

    def findall(self, xml: str) -> list[str]:
        sp = self._spans(xml)
        return [self._own(xml, sp, k) for k in range(len(sp))]

    def finditer(self, xml: str):
        sp = self._spans(xml)
        last_end = 0
        for k, (a, b, d, _ch) in enumerate(sp):
            if d == 0:
                last_end = b
                yield _Match(self._own(xml, sp, k), a, b)
            else:
                yield _Match(self._own(xml, sp, k), last_end, last_end)

    def sub(self, repl: str, xml: str) -> str:
        sp = [(a, b) for a, b, d, _ch in self._spans(xml) if d == 0]
        out, pos = [], 0
        for a, b in sp:
            out.append(xml[pos:a] + repl)
            pos = b
        out.append(xml[pos:])
        return "".join(out)


_TBL = _Tables()
_TR = re.compile(r"<hp:tr\b.*?</hp:tr>", re.S)
_TC = re.compile(r"<hp:tc\b.*?</hp:tc>", re.S)
_T = re.compile(r"<hp:t\b[^>]*>((?:[^<]|<hp:(?:tab|lineBreak|fwSpace|nbSpace|hyphen)\b[^>]*/>)*)</hp:t>")   # 「가)⇥본문」 처럼 탭·줄바꿈이 낀 글도(11-18 — 8절 항목을 빈 문단으로 읽었다)
_INL = re.compile(r"<[^>]+>")
_PARA = re.compile(r"<hp:p\b.*?</hp:p>", re.S)
_ITEM = re.compile(r"^\s*(\d{1,2})\)\s")
MAX_ISSUES = 12


_FORM_HINT = re.compile(r"(?:^|\s)(?:ex\)|e\.g\.|예\)|예시\)|예:\s)|기재\s*후|(?:을|를)\s*기재(?:하시오|하세요|하여\s*주세요|바람)|작성\s*바랍니다|입력\s*하세요", re.I)


def _txt(xml: str) -> str:
    # 문단마다 이어 붙이고 문단 사이는 띄운다 — 붙이면 칸 글이 「…정리한다.1. 대회 개요」 로 읽혀 띄어쓰기가 틀렸다고 여겼다(12-02 실사용 시험).
    # 한 문단 안의 글 조각(글자 모양 경계)은 띄우지 않는다
    xml = re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", xml, flags=re.S)
    xml = re.sub(r"<hp:lineBreak\s*/>", "\u2028", xml)
    parts = re.split(r"</hp:p>", xml)
    return re.sub(r"\s+", " ", " ".join(_INL.sub(" ", "".join(_T.findall(p_))) for p_ in parts).replace("\u2028", " ")).strip()


_ADDR = re.compile(r'<hp:cellAddr\b[^>]*\bcolAddr="(\d+)"[^>]*\browAddr="(\d+)"')
_SPAN = re.compile(r'<hp:cellSpan\b[^>]*\browSpan="(\d+)"')


def _rows(tbl: str) -> list[list[str]]:
    """표의 행별 칸 글. 세로로 합친 칸이 덮은 아래 행 자리에는 그 칸 글을 다시 넣는다(수 칸이면 빈칸) — 차례대로만 읽으면 덮인 행의
    칸이 왼쪽으로 밀려 「['20', '이론 강의']」 처럼 열이 어긋났다(12-27 새 표 묶음 세로 합치기와 함께). 가로 합침은 예전처럼 한 칸."""
    out: list[list[str]] = []
    cover: dict[int, tuple[int, str]] = {}                     # 열 → (덮는 마지막 행 번호, 글)
    for ri, r in enumerate(_TR.findall(tbl)):
        cells, row_no = [], ri
        for k, c in enumerate(_TC.findall(r)):
            a, sp = _ADDR.search(c), _SPAN.search(c)
            if a:
                col, row_no = int(a.group(1)), int(a.group(2))
            else:
                col = 10_000 + k                                    # 자리 표시가 없으면 차례대로
            t = _txt(c)
            cells.append((col, t))
            if a and sp and int(sp.group(1)) > 1 and len(cover) < 50:
                cover[col] = (ri + min(int(sp.group(1)), 500) - 1, t)     # 실제 행 차례로 — 파일의 행 주소는 믿지 않는다(커밋 보안 검토)
        have = {col for col, _ in cells}
        for col, (last, t) in list(cover.items()):
            if col not in have and ri <= last:
                # 덮인 자리에는 짧은 묶음 이름만 되풀이 — 긴 글·수는 빈칸(긴 글을 행마다 불려 읽지 않게, 커밋 보안 검토)
                cells.append((col, "" if (re.fullmatch(r"[\d,.\s%()+\-]*", t) or len(t) > 60) else t))
            if ri >= last:
                cover.pop(col, None)
        out.append([t for _, t in sorted(cells, key=lambda x: x[0])])
    return out


def _sections(data: bytes) -> list[tuple[str, str]]:
    """(절 이름, 그 절 XML) — 절 필드부터 다음 절 필드 앞까지. 첫 절 앞(표지·요약 표)은 「머리」."""
    _, secs = ww._open(data)
    out: list[tuple[str, str]] = []
    for n in ww._sec_order(secs):
        xml = secs[n]
        # 절 필드가 든 문단의 시작부터 — 필드 자리에서 자르면 첫 문단(「1) …」·첫 글)이 잘려 읽히지 않는다
        marks = [((ww._para_bounds(xml, m.start()) or (m.start(),))[0], ww._unq(m.group(2)))
                 for m in ww._BEGIN.finditer(xml) if ww._unq(m.group(2)).startswith("절:")]
        if not marks:
            out.append(("머리", xml))
            continue
        out.append(("머리", xml[:marks[0][0]]))
        for i, (at, name) in enumerate(marks):
            out.append((name, xml[at:marks[i + 1][0] if i + 1 < len(marks) else len(xml)]))
    return out


def tool_numbers(data: bytes) -> list[int]:
    """_sections 차례로 센 표마다 표 도구(hwp_tables·hwp_table_view) 번호 — 도구는 구역 파일 차례로 안쪽 표를 세고 바깥 표(칸 안에 표를
    품은 표)를 맨 뒤에 잇는다. 다시 읽기가 따로 세어 목차 표·바깥 표만큼 번호가 밀렸고, 「절별 모습」 의 표32 와 도구의 표32 가 다른
    표라 모델이 어느 절 표인지 헷갈렸다(12-23 v4 재회차 요청 15). 같은 글 표는 차례대로, 못 맞춘 표는 남은 번호를 차례대로."""
    rv = [m.group(0) for _n, xml in _sections(data) for m in _TBL.finditer(xml)]
    try:
        from zzaimy.app import webhwp_edit_ops as eo
        d = eo._Doc(data)
        tl = eo.list_tables(d)
    except Exception:
        return list(range(1, len(rv) + 1))
    pool: dict[str, list[int]] = {}
    for t in tl:
        if not t.get("outer"):
            pool.setdefault(d.secs[t["sec"]][t["s"]:t["e"]], []).append(t["no"])
    out: list[int | None] = [pool[x].pop(0) if pool.get(x) else None for x in rv]
    left = [t["no"] for t in tl if t["no"] not in set(o for o in out if o)]
    nxt = max([t["no"] for t in tl] + [0])
    res = []
    for o in out:
        if o is None:
            if left:
                o = left.pop(0)
            else:
                nxt += 1
                o = nxt
        res.append(o)
    return res


FULL_MAX = 16000                     # 다시 읽기에 싣는 문서 글 상한(자) — 넘으면 절마다 앞부분만


def full_text(data: bytes, only: set[int] | None = None, cap: int | None = FULL_MAX) -> str:
    """작업본을 사람이 읽는 차례대로 — 절 제목, 문단, 표(마크다운). only: 이 번호의 절만 글까지(나머지는 제목만)."""
    parts = []
    nos, k = tool_numbers(data), 0
    for name, xml in _sections(data):
        parts.append(f"## {name.split(':', 1)[-1]}" if name != "머리" else "## (표지·요약)")
        m0 = re.match(r"절:(\d{1,2})\.", name)
        if only and not (m0 and int(m0.group(1)) in only):
            k += len(_TBL.findall(xml))
            continue
        pos = 0
        for m in _TBL.finditer(xml):
            parts += [t for t in (_txt(p) for p in _PARA.findall(xml[pos:m.start()])) if t]
            tno, k = nos[k], k + 1
            rows = _rows(m.group(0))
            if rows:
                parts.append(f"[표{tno}]")
                parts += ["| " + " | ".join(r) + " |" for r in rows]
            pos = m.end()
        parts += [t for t in (_txt(p) for p in _PARA.findall(xml[pos:])) if t]
    out = "\n".join(parts)
    return out if cap is None or len(out) <= cap else out[:cap] + "\n…(뒤는 줄임)"


_SEC_ASK = re.compile(r"(?:^|[\s「(])(\d{1,2})\.\s*[가-힣]|(\d{1,2})\s*절")


_PERIOD_HEAD = re.compile(r"차년도|년도|^\d{1,2}\s*차$|\d\s*년|분기|\dQ|Q\d|단계|학년|학기|\d\s*월|[\'’‘]\s?\d{2}\b|^\d{4}(?:\.|\s|$)|기준값|목표")


def _value_cell_head(c: str) -> bool:
    """첫 줄 칸이 값인가 — 숫자가 들었어도 연도·차년도·분기·단계 같은 기간 이름(「1차년도('26)」「2027 1Q」)은 머리 이름이다
    (12-30 v4 1231 요청 28·29: 「구분 | 1차년도('26) | 2차년도('27) …」 머리줄을 「머리줄 없음」 으로 짚었다)."""
    return bool(re.search(r"\d", c)) and not _PERIOD_HEAD.search(c)


def _in_scope(label: str, only) -> bool:
    """절이 좁힌 범위 안인가 — only 는 절 번호(int, 요청의 「3. …」) 또는 절 이름(str, 이번 요청에서 바뀐 절). 비었으면 모두."""
    if not only:
        return True
    if any(isinstance(x, str) for x in only):
        return label in only
    m = re.match(r"(\d{1,2})\.", label)
    return bool(m and int(m.group(1)) in only)


def changed_sections(before: bytes, now: bytes) -> set[str]:
    """이번 요청에서 글이 바뀐 절 이름(라벨) — 요청 시작 때 작업본(before)과 지금(now)의 절별 글(태그 뗀 것)을 견준다.
    요청 글에 「3. …」 꼴 번호가 없어(「3.1 …」「과제6 …」) 문서 전체를 다시 읽을 때 다른 장의 옛 문제가 후보 앞을 차지하던 것(12-30 v4 1231 요청 28)."""
    def texts(d):
        out: dict[str, list[str]] = {}
        for name, xml in _sections(d):
            out.setdefault(name.split(":", 1)[-1], []).append(re.sub(r"<[^>]+>", "", xml) + f"\x00그림{xml.count('<hp:pic')}")   # 도식만 넣은 요청도 바뀐 절로
        return out
    try:
        a_, b_ = texts(before), texts(now)
    except Exception:
        return set()
    return {k for k, v in b_.items() if a_.get(k) != v}


def asked_sections(request: str) -> set[int]:
    """요청이 짚은 절 번호(「3. 목표…」·「3절」). 없으면 빈 집합 — 문서 전체를 다시 읽는다."""
    return {int(x or y) for x, y in _SEC_ASK.findall(request or "")}


def gap_cols(rows: list[list[str]]) -> list[int]:
    """빈·「확인 필요」 칸이 남은 수 열(첫 열 빼고) — 글 열(주요 활동·대표 성과)은 장부 합계로 채울 열이 아니라 뺀다."""
    data_rows = rows[1:]
    if not data_rows or not rows[0] or len(rows[0]) < 2 or not all(c.strip() for c in rows[0]):
        return []                                            # 머리줄에 빈 칸이 있으면 라벨 표(사업명 | 값) — 묶어 채울 표가 아니다

    def _wordy(j):
        xs = [r[j] for r in data_rows if len(r) > j and r[j] and "확인 필요" not in r[j]]
        return bool(xs) and sum(1 for x in xs if re.search(r"\d", x)) * 2 < len(xs)
    return [j for j in range(1, len(rows[0])) if not _wordy(j)
            and any(len(r) > j and (not r[j] or "확인 필요" in r[j]) for r in data_rows)]


def _nk(s: str) -> str:
    return re.sub(r"[\s《》「」()（）·,]", "", s or "")


def unknown_names(rows: list[list[str]], known: set[str]) -> list[str]:
    """이름 열(칸 절반 넘게가 모은 기록 이름·문서 제목과 맞는 글 열)에서 홀로 모르는 이름 — 지어낸 행 후보.
    11-23 18차 단계별: 빈 달을 채우려 「교과목 개발 중간 점검」「AI 실무 역량 진단」 같은 없는 활동을 넣고 근거 문서는 「확인 필요」."""
    ks = {_nk(k) for k in known if len(_nk(k)) >= 4}
    if not ks or len(rows) < 3:
        return []

    def hit(c: str) -> bool:
        n = _nk(c)
        return any(k in n or n in k for k in ks) if len(n) >= 4 else True
    out = []
    for j in range(len(rows[0])):
        cells = [r[j] for r in rows[1:] if len(r) > j and r[j] and "확인 필요" not in r[j] and not re.fullmatch(r"[\d,.\s%명건개곳원-]+", r[j])]
        if len(cells) < 3:
            continue
        good = [c for c in cells if hit(c)]
        if len(good) * 2 > len(cells):
            out += [c for c in cells if not hit(c)]
    return list(dict.fromkeys(out))


def gap_tables(data: bytes) -> list[tuple[int, list[str], list[str], str]]:
    """작업본에서 빈 수 칸이 남은 표 — (표 번호, 행 이름들, 빈 열 머리들, 첫 열 머리)."""
    out, nos, k = [], tool_numbers(data), 0
    for _, xml in _sections(data):
        for tb in _TBL.findall(xml):
            tno, k = nos[k], k + 1
            rows = _rows(tb)
            gap = gap_cols(rows) if rows else []
            if gap:
                out.append((tno, [r[0] for r in rows[1:] if r], [rows[0][j] for j in gap], rows[0][0]))
    return out


def mixed_unit_cells(rows: list[list[str]]) -> tuple[str, list[str]] | None:
    """열 머리가 셈 단위를 밝힌 열(「참여 인원(명)」)에 「학생 33」 처럼 글이 섞인 칸 — (머리, 칸들). 24차 A 짧게에서 15칸."""
    if len(rows) < 2:
        return None
    for j, h in enumerate(rows[0]):
        if j == 0 or not re.search(r"[(（]\s*(명|건|개|곳|회|원|천원|%)\s*[)）]", h):
            continue
        mixed = [r[j] for r in rows[1:] if j < len(r) and re.fullmatch(r"\s*[가-힣]{1,8}(?:\s[가-힣]{1,6})?\s+[\d,]+(?:\.\d+)?\s*[가-힣%]{0,2}\s*", r[j])]
        if mixed:
            return h, mixed
    return None


def nameless_rows(rows: list[list[str]]) -> list[str]:
    """첫 칸(행 이름)이 비었는데 다른 칸에 값이 든 행 — 27차 B 짧게: 작년 작업본을 비울 때 행 이름 칸(「강사료」「운영비」)까지 비우고
    값만 채워 세목별 표가 「|  | 11,400 | 22.1 |」 로 끝났다. 표 머리가 둘 이상 열이고 다른 행에는 이름이 있을 때만."""
    if len(rows) < 3 or len(rows[0]) < 2:
        return []
    body = rows[1:]
    named = [r for r in body if r and r[0].strip()]
    bad = [" | ".join(c.strip() for c in r[1:] if c.strip())[:30] for r in body
           if r and not r[0].strip() and any(c.strip() and c.strip() != "확인 필요" for c in r[1:])]
    return bad if bad and (named or len(bad) >= 2) else []


def twin_columns(rows: list[list[str]]) -> tuple[str, str, int] | None:
    """두 수 열에 같은 수가 나란히 든 행이 여럿 — 한 값을 두 열에 넣은 꼴. 28차 A 짧게: 실적을 hwp_fill 로 넣자 「목표」 열에 들어가고,
    set_cells 로 실적 열을 채운 뒤에도 목표 칸에 실적이 남아 「264 | 264 | 확인 필요」 로 끝났다. 목표=실적인 행이 하나뿐이면 짚지 않는다."""
    if len(rows) < 3 or len(rows[0]) < 3:
        return None
    head = rows[0]
    best = None
    for i in range(1, len(head) - 1):
        for j in range(i + 1, len(head)):
            n = sum(1 for r in rows[1:] if len(r) > j and re.fullmatch(r"[\d,.]+", r[i].strip() or "x") and r[i].strip() == r[j].strip())
            if n >= 2 and (not best or n > best[2]):
                best = (head[i].strip(), head[j].strip(), n)
    return best


def scattered_counts(rows: list[list[str]], texts: list[tuple[str, str]], where: list | None = None) -> list[str]:
    """행 이름(지표 이름) 바로 뒤에 셈 단위 수가 적힌 근거 문서가 둘 이상인데, 행에 든 수가 그 가운데 문서 하나의 수와 같고 합과는 다르면 짚는다.
    29차 A 짧게: 성과지표를 모아 묶지 않고 서브가 문서 하나의 수(취업 연계 17명·협약 6건)를 실적으로 씀(정답 31·9 는 문서 여러 개의 합).
    texts: (문서 제목, 글). 합인지 한 문서 값인지는 27B 가 판단한다.
    where: 주면 짚은 칸마다 (행 번호, 열 번호, 문서 합) 을 1부터 센 표 자리로 붙인다 — 바로 부를 set_cells 인자를 만들 때 쓴다."""
    out = []
    head = rows[0] if rows else []
    # 목표·계획·비율 열은 문서의 실적 합과 견주지 않는다(목표 300 은 실적 합이 아니다)
    skip_cols = {j for j, h in enumerate(head) if re.search(r"목표|계획|기준|비율|률|%", str(h))}
    for ri, r in enumerate(rows[1:], 2):
        if not r or not r[0].strip():
            continue
        core = re.sub(r"\s*[(（][^)）]*[)）]\s*$", "", r[0]).strip()
        if len(core) < 2:
            continue
        pat = re.compile(re.escape(core) + r"[^\d\n]{0,12}?(\d[\d,]*)\s*(명|건|곳|회|개|개사|과목|점)")
        per = []
        for t, x in texts:
            x = x or ""
            for m in pat.finditer(x):
                ln = x[x.rfind("\n", 0, m.start()) + 1: (x.find("\n", m.end()) + 1 or len(x) + 1) - 1]
                if re.search(r"목표|계획\s*치", ln):         # 작성 안내의 「목표치: 기관 연계 8곳」 은 실적이 아니다
                    continue
                per.append((t, int(m.group(1).replace(",", "")), m.group(2)))
                break
        if len(per) < 2:
            continue
        # 더할 수 없는 값 — 점수(「점」)·지수·비율 이름의 행, 또는 여러 문서가 같은 한 수를 되풀이해 적은 것(지표 기준값 40점을
        # 과제 문서 셋이 함께 인용, 12-30 v4 1231 요청 33·34·36 에서 「모두 더하면 120」 으로 짚음)
        if any(u == "점" for _, _, u in per) or re.search(r"지수|률|율|도$", core) or len({v for _, v, _ in per}) == 1:
            continue
        # 문서마다 단위가 다르면(150명·6개) 더할 수 없는 값이다 — 「합계」 같은 흔한 이름이 여러 표의 다른 합을 잡은 것
        if len({u for _, _, u in per}) > 1:
            continue
        total = sum(v for _, v, _ in per)
        tot_row_ = bool(_TOTAL_ROW.match(r[0] or ""))
        for j, c in enumerate(r[1:], 1):
            c = c.strip()
            if j in skip_cols or not re.fullmatch(r"[\d,]+\s*[가-힣]{0,2}", c):
                continue
            # 열 머리가 단위를 밝혔는데(「대학 공급('27년, 명)」) 문서 수의 단위가 다르면(1회·2회) 같은 값이 아니다(12-30 v4 1232 요청 10)
            hu_ = re.search(r"[(,（]\s*(명|건|곳|회|개사|개|과목|점)\s*[)）]", str(head[j]) if j < len(head) else "")
            if hu_ and hu_.group(1) not in {u for _, _, u in per}:
                continue
            v = int(re.sub(r"\D", "", c) or 0)
            if tot_row_:
                # 합계 행은 같은 열 위 칸들의 합과 같으면 표 안에서 맞는 값이다(12-30 v4 1232 요청 5: 정원 합 576·재학생 합 1,616)
                body_ = [re.sub(r"[,\s]", "", (x[j] if j < len(x) else "")) for x in rows[1:ri - 1] if x and not _TOTAL_ROW.match(x[0] or "")]
                nums_ = [int(m_.group(1)) for m_ in (re.fullmatch(r"(\d+)[가-힣]{0,2}", b_) for b_ in body_) if m_]
                if len(nums_) >= 2 and sum(nums_) == v:
                    continue
            # 한 문서의 수만 옮겼거나(29차 A 짧게: 취업 연계 17), 어느 문서와도 합과도 맞지 않는 수(31차 A 한번에: 참여 인원을 더한 52)
            if v != total:
                ex = ", ".join(f"《{t[:16]}》 {pv}{u}" for t, pv, u in per[:4])
                one = " — 그 가운데 문서 하나의 수다" if any(v == pv for _, pv, _ in per) else " — 어느 문서의 수와도, 합과도 다르다"
                out.append(f"「{r[0][:16]}」 행의 {c}{one}. 이 이름 뒤에 수가 적힌 문서가 {len(per)}개다({ex}{' …' if len(per) > 4 else ''}, 모두 더하면 {total})")
                if where is not None:
                    where.append((ri, j + 1, total))
                break
    return out


_TOTAL_ROW = re.compile(r"^\s*(?:합\s*계|총\s*계|소\s*계|계|total)\s*$", re.I)
_RATIO_HEAD = re.compile(r"%|률|율|비율|구성비|달성도|평균|단가|번호|순위|연도|기간|일자|날짜")
_CELL_NUM = re.compile(r"^\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*[가-힣a-zA-Z]{0,3}\s*$")


def column_totals(rows: list[list[str]]) -> dict[str, tuple[str, int]]:
    """수만 든 열의 합(합계 행·비율 열 뺌) — {머리 열쇠: (머리 글, 합)}. 행이 둘 이상인 열만."""
    if len(rows) < 3:
        return {}
    body = [r for r in rows[1:] if r and not _TOTAL_ROW.match(r[0] or "")]
    out: dict[str, tuple[str, int]] = {}
    for j, h in enumerate(rows[0]):
        if j == 0 or not h.strip() or _RATIO_HEAD.search(h):
            continue
        cells = [r[j] if j < len(r) else "" for r in body]
        ms = [_CELL_NUM.match(c) for c in cells]
        if len(cells) < 2 or not all(ms):
            continue
        key = re.sub(r"\s+|합계|총", "", h)
        out.setdefault(key, (h.strip(), sum(int(m.group(1).replace(",", "")) for m in ms)))
    return out


def _num(v) -> int | None:
    """장부와 같은 수 읽기(「운영위원 5명」「1억 2천만 원」) — 정수만."""
    from zzaimy.app.fact_ledger import number
    d = number(str(v or "")) if v not in (None, "") else None
    return int(d) if d is not None and d == int(d) else None


def diff_groups(recs: list[dict] | None, head: str, diff: int) -> list[str]:
    """차이와 합이 꼭 같은 기록 묶음 — 어느 갈래 기록이 한쪽 표에만 들었는지 보이는 재료(판단은 27B).
    head 와 이름이 같은 기록 항목의 수를, 다른 글 항목(과제·분야 등)의 값마다 더해 diff 와 같은 묶음을 찾는다."""
    if not recs or diff <= 0:
        return []
    hk = re.sub(r"\s+|\(.*?\)|합계|총", "", head)
    cols = {k for r in recs for k in r if isinstance(k, str) and not k.startswith("_") and re.sub(r"\s+|\(.*?\)", "", k) == hk}
    if not cols:
        return []
    col = sorted(cols)[0]
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in recs:
        if _num(r.get(col)) is None:
            continue
        for k, v in r.items():
            if (k in (col, "quote") or str(k).startswith("_") or not isinstance(v, str)
                    or re.fullmatch(r"\s*[\d,.]+\s*[가-힣a-zA-Z%]{0,4}\s*", v) or re.match(r"\s*\d{4}\s*[.년\-/]\s*\d", v)):
                continue                                     # 수만 든 값·날짜는 갈래가 아니다(「2026 가상 사업」 같은 이름은 갈래)
            groups.setdefault((k, v.strip() or "(빈 칸)"), []).append(r)
    out = []
    for (k, v), rs in groups.items():
        if len(rs) < len(recs) and sum(_num(r.get(col)) or 0 for r in rs) == diff:
            docs = list(dict.fromkeys(str(r.get("_doc") or "") for r in rs if r.get("_doc")))
            out.append(f"「{k}」 가 「{v[:30]}」 인 기록 {len(rs)}건(" + ", ".join(f"《{d[:24]}》" for d in docs[:3]) + (" 등" if len(docs) > 3 else "") + f")의 합이 꼭 {diff:,}")
        if len(out) >= 2:
            break
    return out


def scope_call(recs: list[dict], head: str, diff: int, rows_a: list[list[str]], rows_b: list[list[str]], big: int = 0) -> str:
    """한 표의 행 이름(과제별 표의 과제들)에 든 기록만 세면 두 표의 합 차이가 사라지는지 — 사라지면 그 범위로 다시 묶을 인자를 보인다.
    42차 B(11-28): 운영위원회 기록이 과제 「2026 가상 … 사업」 2건과 빈 칸 1건으로 갈려 한 묶음 합이 차이(15)와 같지 않아 못 짚었고,
    모델은 손셈(73·85·142)을 넣다 막혔다. 행 이름 밖 기록 합이 차이와 꼭 같을 때만."""
    hk = re.sub(r"\s+|\(.*?\)|합계|총", "", head)
    col = next((k for r in recs for k in r if isinstance(k, str) and not k.startswith("_") and re.sub(r"\s+|\(.*?\)", "", k) == hk), None)
    if not col and big:
        # 기록 항목 이름이 표 머리와 다르다(「참석 인원」 ↔ 「참석자(명)」) — 기록 전체 합이 큰 쪽 표 합과 같은 수 항목을 쓴다
        keys = {k for r in recs for k in r if isinstance(k, str) and not k.startswith("_") and k != "quote"}
        col = next((k for k in sorted(keys) if sum(_num(r.get(k)) or 0 for r in recs) == big), None)
    if not col or diff <= 0:
        return ""
    for rows, other in ((rows_a, rows_b), (rows_b, rows_a)):
        labels = [str(r[0]).strip() for r in rows[1:] if r and str(r[0]).strip() and not _TOTAL_ROW.search(str(r[0]))]
        if len(labels) < 2:
            continue
        for k in {k for r in recs for k in r if isinstance(k, str) and not k.startswith("_") and k not in (col, "quote")}:
            vals = {str(r.get(k) or "").strip() for r in recs}
            if not all(lb in vals for lb in labels):
                continue
            out_ = [r for r in recs if _num(r.get(col)) is not None and str(r.get(k) or "").strip() not in labels]
            if out_ and sum(_num(r.get(col)) or 0 for r in out_) == diff:
                docs = list(dict.fromkeys(str(r.get("_doc") or "")[:24] for r in out_))
                g = next((c for c in (other[0] if other else []) if c), "")
                arg = json.dumps({"sum": [col], "filt": {k: labels}}, ensure_ascii=False)
                return (f"「{k}」 가 「{'·'.join(labels)[:60]}」 밖인 기록 {len(out_)}건(" + ", ".join(f"《{d}》" for d in docs[:3])
                        + f")의 합이 꼭 {diff:,} — 같은 범위로 세려면 aggregate_facts 에 group_by 는 「{g}」 표 기준으로 두고 {arg}")
    return ""


_HEAD_LINE = re.compile(r"^\s*(?:\d{1,2}(?:\.\d{1,2})*\.?|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.)\s*\S")


def _is_head(t: str) -> bool:
    return bool(_HEAD_LINE.match(t)) and len(t) <= 40 and not re.search(r"[다음함됨]\.?\s*$", t)


def _hk(t: str) -> str:
    return re.sub(r"[\s.·]", "", re.sub(r"^\s*(?:\d{1,2}(?:\.\d{1,2})*\.?|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.)", "", t))


def past_lines(data: bytes) -> list[list[str]]:
    """지난 문서(옛 값을 비우기 전)의 표 밖 줄 가운데 수가 든 문장 — [[바로 위 제목 줄, 줄]]. 작업본을 만들 때 적어 두고 끝 다시 읽기에서
    올해 문서에 같은 줄이 있는지 견준다(missing_past_lines). 지난 문서에는 절 필드가 없을 수 있어 제목 줄로 자리를 적는다."""
    out: list[list[str]] = []
    try:
        head = ""
        for _name, xml in _sections(data):
            for t in (_txt(p) for p in _PARA.findall(_TBL.sub("", xml))):
                if not t:
                    continue
                if _is_head(t):
                    head = t
                    continue
                if re.search(r"\d", t) and 10 <= len(t) <= 160:
                    out.append([head, t])
    except Exception:
        return []
    return out[:60]


_JOSA = re.compile(r"(?:으로|에서|이다|이며|으며|에는|은|는|이|가|을|를|로|의|에|과|와|도)$")


def _num_labels(t: str) -> list[str]:
    """줄에서 수 바로 앞 이름(「집행률은 84.1%」 → 집행률, 「총 집행액은 210,200,000원」 → 집행액). 줄 첫머리 수(연도)는 뺀다."""
    out = []
    for m in re.finditer(r"([가-힣]{2,})\s*(?=\d)", t):
        w = _JOSA.sub("", m.group(1))
        if len(w) >= 2 and w not in out:
            out.append(w)
    return out


_WHOLE_BODY = re.compile(r"(?:대학\s*)?(?:전체|총)\s*(\d{1,4})\s*개\s*(학과|계열|학부|전공|과정)")
_WHOLE_CELL = re.compile(r"^\s*(학과|계열|학부|전공|과정)\s*수\s*$")


_NUM_TITLE = re.compile(r"\s*(\d{1,2}\.|[①-⑳])\s{0,3}(\S[^\n]{0,119})")


def cut_titles(sec_paras: dict, all_tables: list, src: str = "") -> list[str]:
    """표 칸의 번호 이름이 문서의 같은 번호 이름보다 짧게 잘림 — 「2. 산업체」 가 「2. 산업체 공동운영형 … 개발·운영」 의 앞머리만
    남은 것(12-27 v4 1227 요청 41·42 세부 산출내역 표). 칸 글이 문서 다른 곳 이름의 낱말 경계 앞머리이고 그보다 6자 넘게 짧을 때만."""
    full: dict[str, set] = {}
    for paras in sec_paras.values():
        for p in paras:
            m = _NUM_TITLE.fullmatch(p[:124])
            if m:
                full.setdefault(m.group(1), set()).add(m.group(2).strip())
    for _l, _n, rows in all_tables:
        for r in rows:
            for c in r:
                m = _NUM_TITLE.fullmatch(c[:124])
                if m:
                    full.setdefault(m.group(1), set()).add(m.group(2).strip())
    out, seen = [], set()
    for label, tno, rows in all_tables:
        for ri, r in enumerate(rows, 1):
            for ci, c in enumerate(r, 1):
                m = _NUM_TITLE.fullmatch(c[:124])
                if not m or len(m.group(2)) > 20:
                    continue
                short = m.group(2).strip()
                # 긴 쪽이 이름 뒤에 수치·화살표를 붙인 설명 글(「① 특성화분야 집중도 23.7% → 27.8% 달성」)이면 이름이 잘린 것이 아니다,
                # 자료 표에 짧은 이름이 칸 그대로 있어도 아니다(12-30 v4 1231 요청 35: 「지표 자료에서도 같은 이름」)
                longer = sorted((t for t in full.get(m.group(1), ()) if t.startswith(short + " ") and len(t) > len(short) + 6
                                 and not re.search(r"\d|→|->", t[len(short):])), key=len)
                if longer and src and re.search(r"\|\s*" + re.escape(m.group(1)) + r"\s*" + re.escape(short) + r"\s*\|", src):
                    longer = []
                if longer and (tno, short) not in seen:
                    seen.add((tno, short))
                    out.append(f"「{label}」 표{tno} {ri}행 {ci}열의 「{m.group(1)} {short}」 는 문서의 「{m.group(1)} {longer[-1][:60]}」 이름이 잘린 것으로 보인다 — "
                               f"이름을 줄이지 않고 그대로 쓴다: hwp_table_edit {{table: {tno}, op: set_cells, start: [{ri}, {ci}], values: [[\"{m.group(1)} {longer[-1][:80]}\"]]}}.")
    return out[:3]


_GLOSS = re.compile(r"(?<![A-Za-z])([A-Z][A-Z0-9&]{2,9})[ \t]?\(([가-힣][가-힣 \t·–—‐\-,→/]{2,29})\)")
_GLOSS_NORM = re.compile(r"[\s·–—‐\-,→/]+")   # 풀이 대조 때 띄어쓰기·잇는 줄표 차이는 보지 않는다(「계획–실행–개선」 ↔ 「계획-실행-개선」)


def unbacked_glosses(sec_paras: dict, all_tables: list, texts) -> list[str]:
    """자료에 있는 약어(대문자 셋 이상)에 자료에 없는 한글 풀이를 붙임 — 「NCSI(전문대학 교육역량 지수)」: 자료는 「NCSI 13년 연속 1위」 뿐이고
    풀이는 모델이 지어냈다(실제는 국가고객만족도, 12-28 v4 1228 요청 10). 「LXP(앵커 예산 기반 지원체계)」 도 같은 꼴(1227).
    줄표로 이은 단계 풀이도 본다 — 자료는 「3단계 CQI」 뿐인데 「CQI(계획–실행–개선)」 로 단계 이름을 지어 붙였다(1228 요청 36).
    두 글자 약어(P2·JD)는 자료의 짧은 이름 붙임이 많아 보지 않는다."""
    if not texts:
        return []
    ev = " ".join(t for _n, t in texts)
    evs = _GLOSS_NORM.sub("", ev)
    body = "\n".join(p for ps in sec_paras.values() for p in ps) + "\n" + "\n".join(c for _l, _n, rows in all_tables for r in rows for c in r)
    out, seen = [], set()
    for m in _GLOSS.finditer(body[:300000]):
        ab, gl = m.group(1), m.group(2).strip()
        if (ab, gl) in seen or ab not in ev or _GLOSS_NORM.sub("", gl) in evs:
            continue
        seen.add((ab, gl))
        out.append(f"「{ab}({gl})」 의 풀이가 자료에 없다 — 자료에 쓰인 대로 「{ab}」 만 쓰거나 자료의 풀이로 바꾼다: "
                   f"hwp_replace {{items: [{{find: \"{ab}({gl})\", replace: \"{ab}\"}}]}}.")
    return out[:2]


def whole_count_conflicts(sec_paras: dict, all_tables: list, only=None) -> list[str]:
    """대학 전체의 학과·계열 수가 문서 안에서 다르게 적힌 곳 — 현황표 「학과 수 | 27개」 와 본문 「전체 32개 학과」(12-27 v4 1227 요청 9:
    개편 뒤 학과 수를 지금 입학정원과 한 문장에 적음). 시점이 다른 값일 수 있어 판단은 27B 가 — 어느 시점 값인지 밝히거나 하나로 맞춘다."""
    seen: dict[str, list[tuple[int, str, bool]]] = {}
    for label, tno, rows in all_tables:
        for r in rows:
            for i_, c in enumerate(r[:-1]):
                m = _WHOLE_CELL.match(c or "")
                v = re.match(r"^\s*(\d{1,4})\s*개?\s*$", r[i_ + 1] or "")
                if m and v:
                    seen.setdefault(m.group(1), []).append((int(v.group(1)), f"「{label}」 표{tno}", False))
    for label, paras in sec_paras.items():
        mine = _in_scope(label, only)
        for p in paras:
            for m in _WHOLE_BODY.finditer(p):
                seen.setdefault(m.group(2), []).append((int(m.group(1)), f"「{label}」 본문 「{p[max(0, m.start() - 10):m.end() + 12]}」", mine))
    out = []
    for noun, xs in seen.items():
        vals = {v for v, _w, _m in xs}
        if len(vals) >= 2 and any(m_ for _v, _w, m_ in xs):
            where = "; ".join(dict.fromkeys(f"{v}개({w})" for v, w, _m in xs))
            out.append(f"대학 전체 {noun} 수가 문서 안에서 다르다: {where[:300]} — 같은 시점(지금·개편 뒤)의 값인지 자료로 확인해 하나로 맞추거나, "
                       "다른 시점이면 문장에 시점을 밝힌다(지금 입학정원과 개편 뒤 학과 수를 한 문장에 섞지 않는다).")
    return out


def missing_past_lines(sec_paras: dict[str, list[str]], past, doc_text: str = "") -> list[str]:
    """지난 문서의 수 든 줄(「총 집행액은 210,200,000원으로 집행률은 84.1%이다」)에서 수 앞 이름(집행액·집행률)이 올해 문서 어디에도
    수와 함께 나오지 않으면 그 줄을 보인다 — 45차 A 짧게(11-29): 예산 절을 두 번 맡겨 막힌 뒤 표만 남기고 마쳐 총 집행액·집행률이 빠졌다.
    낱말이 같은지는 보지 않는다(올해 글은 달리 써도 된다) — 그 값이 문서에서 사라졌는지만. 쓸지는 모델이 정한다."""
    now = re.sub(r"\s", "", doc_text or " ".join(p for ps in sec_paras.values() for p in ps))
    # 올해 문서를 제목 → 그 아래 표 밖 글로 나눈다(절 필드 이름도 제목). 그 제목 아래 글이 남아 있으면 달리 쓴 것으로 보고 알리지 않는다 —
    # 「총 집행액 51,600 43.0%」 처럼 표에 적거나 「…원을 집행하여 집행률 44.2%」 처럼 다른 절에 쓴 판이 많다
    blocks: dict[str, list[str]] = {}
    for label, paras in sec_paras.items():
        cur = _hk(label) if _is_head(label) else ""
        if cur:
            blocks.setdefault(cur, [])
        for t in paras:
            if _is_head(t):
                cur = _hk(t)
                blocks.setdefault(cur, [])
            elif cur:
                blocks[cur].append(t)
    out = []
    for item in past or []:
        try:
            head, line = str(item[0]), str(item[1])
        except (TypeError, IndexError):
            continue
        hk = _hk(head) if head else ""
        # 46·47차 B 한번에: 그 절에 구성비 설명 글이 있어 「제목 아래 글이 비었을 때만」 조건에 걸려 집행률 줄 빠짐을 못 짚었다 —
        # 제목이 올해 문서에 있으면 글 유무와 상관없이, 이름 뒤 40자 안에 수가 없을 때만 알린다(지난 판 40개로 대 봄: 걸린 판은 모두 그 값이 없었다)
        if not hk or hk not in blocks:
            continue
        labs = _num_labels(line)
        gone = [w for w in labs if not re.search(re.escape(w) + r".{0,40}?\d", now)]
        if labs and gone:
            out.append(f"「{head or '머리'}」 아래 지난 문서에 있던 줄의 {'·'.join('「' + w + '」' for w in gone[:3])} 값이 올해 문서에 없다: "
                       f"「{re.sub(r'[0-9][0-9,.]*', '○', line)[:80]}」 — 올해도 필요한 값이면 올해 값(aggregate_facts 결과·담당자 값)으로 "
                       "그 절 끝에 쓴다(hwp_write append: true). 필요 없는 줄이면 그대로 둔다.")
    return out[:3]


def start_totals(start) -> dict[str, list[int]]:
    """작업본을 만든 지난 문서(작년 보고서)의 수 칸(webhwp_edit_ops.number_cells — 「행|머리」 → 「값\\x00표N:r,c」)으로 본 열 합 — {머리 열쇠: [표마다 합]}.
    두 자리 이상 수 칸만 적혀 있어 합이 모자랄 수 있다 — 표끼리 합이 「같았다」 는 근거로만 쓴다."""
    if not isinstance(start, dict):
        return {}
    by: dict[tuple[str, str], int] = {}
    for k, v in start.items():
        row, _, head = str(k).partition("|")
        val, _, pos = str(v).partition("\x00")
        m = _CELL_NUM.match(val)
        if not m or not pos or _TOTAL_ROW.match(row) or _RATIO_HEAD.search(head):
            continue
        hk = re.sub(r"\s+|합계|총", "", head)
        t = pos.split(":", 1)[0]
        by[(hk, t)] = by.get((hk, t), 0) + int(m.group(1).replace(",", ""))
    out: dict[str, list[int]] = {}
    for (hk, _), tot in by.items():
        out.setdefault(hk, []).append(tot)
    return out


def twin_header_tables(tables: list[tuple[str, int, list[list[str]]]]) -> list[str]:
    """같은 절에 머리 앞 세 칸·열 수가 같은 표가 둘 — 양식에 있던 표를 채우지 않고 같은 표를 새로 만든 것일 수 있다(12-22 특성화 v4:
    사업추진 계획 총괄표를 새로 만들어 채우고 양식 표는 「1. OOO」 째로 남김 → 같은 표 둘·자리표시 잔재). 자리표시·빈 칸이 많은 쪽을 짚는다."""
    def key(rows):
        h = [re.sub(r"\s+", "", c) for c in rows[0] if c.strip()]
        return (tuple(h[:3]), max(len(r) for r in rows)) if len(h) >= 3 else None

    def rest(rows):
        cells = [c for r in rows[1:] for c in r[1:]]
        return sum(1 for c in cells if not c.strip() or _PH.search(c)), len(cells)
    out, seen = [], {}
    for label, no, rows in tables:
        if len(rows) < 3:
            continue
        k = key(rows)
        if not k:
            continue
        other = seen.get((label, k))
        if other is None:
            seen[(label, k)] = (no, rows)
            continue
        no0, rows0 = other
        (e0, n0), (e1, n1) = rest(rows0), rest(rows)
        left, kept = (no0, no) if e0 / max(n0, 1) >= e1 / max(n1, 1) else (no, no0)
        out.append(f"「{label}」 표{no0} 과 표{no} 은 머리({' | '.join(k[0])})·열 수가 같다 — 양식 표를 두고 같은 표를 새로 만들었는지 본다. "
                   f"빈 칸·자리표시가 많은 표{left} 이 양식에 있던 표면 표{kept} 의 값을 그 표에 옮기고 표{kept} 을 지우거나, 쓸모없는 표{left} 을 지운다 "
                   "(서로 다른 내용을 담은 두 표면 그대로 둔다).")
    return out[:2]


_PERIOD_ONLY = re.compile(r"^(?:['’‘]?\d{2}(?:\.\d{1,2}\.?)?|\d{4}년?(?:도)?|\d차년도|\d차|(?:기준값|목표값|기준|목표|실적)(?:[(（].*[)）])?"
                          r")(?:[(（][^()（）]*[)）])?$")


def total_mismatches(tables: list[tuple[str, int, list[list[str]]]], recs: list[dict] | None = None, start=None) -> list[str]:
    """머리 이름이 같은 수 열의 합이 표마다 다르면 후보 — 같은 대상을 다른 묶음(과제별·분기별 등)으로 나눈 표면 합이 같아야 한다.
    40차 B: 과제별 참석자 합 300, 분기별 합 315(운영위원회 기록 3건이 분기 묶음에만 섞였다)를 세 번 다 못 봤다. 판단은 27B."""
    seen: dict[str, tuple[str, int, str, int]] = {}
    rows_of = {tno: rows for _, tno, rows in tables}
    past = start_totals(start)
    out = []
    for label, tno, rows in tables:
        for key, (head, tot) in column_totals(rows).items():
            if _PERIOD_ONLY.match(re.sub(r"\s+", "", str(head).split("›")[-1])):
                # 「'26」「1차년도」「기준값('26.2.)」 처럼 때만 적힌 열 — 계획서는 지표·과제마다 연차 열이 있어 서로 다른 대상의 표가
                # 「합이 다르다」 후보 9쌍으로 나와 매 요청 끝맺음이 그 설명에 쓰였다(12-26 v4 1225 요청 35~40). 「1차년도 › 예산액」 처럼
                # 잴 것 이름이 붙은 열은 그대로 견준다
                continue
            if key in seen and seen[key][3] != tot:
                l0, t0, h0, v0 = seen[key]
                why_ = diff_groups(recs, head, abs(tot - v0))
                call = scope_call(recs, head, abs(tot - v0), rows_of.get(t0) or [], rows, max(tot, v0)) if recs else ""
                out.append(f"표{t0}(「{l0}」)의 「{h0}」 합 {v0:,} 과 표{tno}(「{label}」)의 「{head}」 합 {tot:,} 이 다르다"
                           + (f"(차이 {abs(tot - v0):,} — 모은 기록 가운데 " + "; ".join(why_) + ": 이 기록이 한쪽 표에만 들었을 수 있다)" if why_ else "")
                           + (f" [{call}]" if call else "")
                           # 지난 문서(작년 보고서)에서 같은 머리의 두 표 합이 같았으면 같은 대상을 나눈 표라는 근거(11-28 43차 B 짧게:
                           # 차이 15 를 「다른 대상이라 둘 다 맞다」 로 두고 분기 표에 운영위원회 포함 문장만 덧붙임 — 작년 표는 201=201)
                           + next((f" (작업본을 만든 지난 문서에서는 이 머리의 두 표 합이 {d_:,} 로 같았다 — 같은 대상을 나눈 표다)"
                                   for d_ in sorted(set(past.get(key) or [])) if (past.get(key) or []).count(d_) >= 2), "")
                           + " — "
                           "같은 대상을 다른 묶음으로 나눈 표라면 합이 같아야 한다. 한쪽 묶음에 다른 갈래의 기록이 섞였거나 빠졌는지 "
                           "aggregate_facts 를 같은 거르기(filt)로 다시 묶어 대 보고, 섞인 것이 맞으면 그 표를 고친다(본문 합계도 함께). 다른 대상을 센 표면 그대로 둔다.")
            seen.setdefault(key, (label, tno, head, tot))
    return out


def table_total_issues(data: bytes, tno: int, recs: list[dict] | None = None, start=None) -> list[str]:
    """방금 쓴 표 tno 의 수 열 합이 머리 이름이 같은 다른 표 합과 다르면 그 후보(total_mismatches)만 — 쓴 자리에서 바로 보인다.
    11-29 46차 B 기본·짧게: 끝 다시 읽기의 「과제별 300 · 분기별 315」 후보를 받고도 다른 일로 넘어갔다 — 분기 표를 쓰는 걸음에는 몰랐다."""
    tables, nos, k = [], tool_numbers(data), 0
    for name, xml in _sections(data):
        for tb in _TBL.findall(xml):
            n, k = nos[k], k + 1
            rows = _rows(tb)
            if rows:
                tables.append((name.split(":", 1)[-1], n, rows))
    if not any(t_ == tno for _l, t_, _r in tables):
        return []
    # 쓴 표를 뒤로 — 후보 글이 「표A … 표{tno} …」 꼴로 나와 쓴 표가 늘 둘째 자리에 온다
    tables = [t for t in tables if t[1] != tno] + [t for t in tables if t[1] == tno]
    return [x for x in total_mismatches(tables, recs, start) if f"표{tno}(" in x]


_SRC_LABEL = re.compile(r"(?<![가-힣])([가-힣]{1,6})\s*[:：]\s*")


_RATE_HEAD = re.compile(r"률|율|비율|%")
_BASE_HEAD = re.compile(r"계획|목표|신청|예산|배정|당초")


def orphan_rates(tables: list, limit: int = 3) -> list[str]:
    """비율 칸이 셈 바탕 칸(계획·목표·예산)이 「확인 필요」 인데도 수로 남은 행 — 12-05 53차 D: 계획 금액은 「확인 필요」 로 고치고
    그 값으로 셈한 집행률 100 은 그대로 두었다(표 보기 검사가 두 칸을 알렸는데 한 칸만 고침)."""
    out = []
    for label, tno, rows in tables:
        if len(rows) < 2:
            continue
        head = rows[0]
        rate_c = [i for i, h in enumerate(head) if _RATE_HEAD.search(h or "")]
        base_c = [i for i, h in enumerate(head) if _BASE_HEAD.search(h or "") and not _RATE_HEAD.search(h or "")]
        if not rate_c or not base_c:
            continue
        hit, col = [], None
        for r, row in enumerate(rows[1:], 2):
            if any(i < len(row) and "확인" in (row[i] or "") for i in base_c):
                for i in rate_c:
                    if i < len(row) and re.search(r"\d", row[i] or "") and "확인" not in row[i]:
                        hit.append(str(r))
                        col = i
                        break
        if hit:
            out.append(f"표{tno} {'·'.join(hit[:6])}행 「{head[col]}」 — 셈 바탕인 「{head[base_c[0]]}」 이 「확인 필요」 인데 비율만 수로 남았다"
                       "(바탕 값을 모르면 비율도 「확인 필요」 로)")
        if len(out) >= limit:
            break
    # 합계 행만 수 — 항목 칸이 모두 「확인 필요」 인 열의 합계가 수로 남았다(12-05 53차 F: 계획 금액 항목은 다 「확인 필요」, 합계만 3,770 = 집행 합계 베낌)
    for label, tno, rows in tables:
        if len(out) >= limit or len(rows) < 3:
            continue
        tot = [r for r, row in enumerate(rows) if r and row and re.fullmatch(r"\s*(?:합\s*계|총\s*계|계|소\s*계)\s*", row[0] or "")]
        if not tot:
            continue
        t = tot[-1]
        items = [row for r, row in enumerate(rows[1:], 1) if r != t]
        for c in range(1, len(rows[0])):
            vals = [row[c] if c < len(row) else "" for row in items]
            tv = rows[t][c] if c < len(rows[t]) else ""
            if vals and all("확인" in (v or "") for v in vals) and re.search(r"\d", tv or ""):
                out.append(f"표{tno} 합계 행 「{rows[0][c]}」 {tv} — 그 열의 항목 칸이 모두 「확인 필요」 인데 합계만 수로 남았다(항목을 모르면 합계도 「확인 필요」 로)")
                break
    return out[:limit]


def label_value_mismatches(tables: list, texts: list[tuple[str, str]] | None, limit: int = 4) -> list[str]:
    """자료에 「라벨: 값」 으로 적힌 값이 작업본 표에서 뜻이 다른 라벨 옆에 들어간 칸 — 12-05 E 49차: 발표 자료의 「팀: 코드온」 이
    캡스톤 양식 「목 적」 칸에 들어갔다. 두 라벨이 낱말 조각(두 글자)도 겹치지 않을 때만 후보로 — 지도교수·담당교수 같은 비슷한 말은 넘긴다.
    판단은 27B 가 한다."""
    if not texts:
        return []
    src: dict[str, set[str]] = {}
    for _t, x in texts:
        x = str(x or "")
        ms = list(_SRC_LABEL.finditer(x))
        for i, m in enumerate(ms):
            end = ms[i + 1].start() if i + 1 < len(ms) else min(len(x), m.end() + 60)
            v = re.split(r"[(\n·|,（]", x[m.end():end], maxsplit=1)[0].strip()
            if 2 <= len(v) <= 24 and not re.fullmatch(r"[\d\s.~\-]+", v):
                src.setdefault(re.sub(r"\s+", "", v), set()).add(m.group(1))
    if not src:
        return []

    def near(a: str, b: str) -> bool:
        a, b = re.sub(r"\s+", "", a), re.sub(r"\s+", "", b)
        if not a or not b or a in b or b in a:
            return True
        return bool({a[i:i + 2] for i in range(len(a) - 1)} & {b[i:i + 2] for i in range(len(b) - 1)})

    out: list[str] = []
    for label, tno, rows in tables:
        for r in rows:
            for j in range(len(r) - 1):
                lab, val = (r[j] or "").strip(), (r[j + 1] or "").strip()
                if not lab or not val or len(lab) > 10 or re.search(r"\d", lab) or lab == val:
                    continue
                key = re.sub(r"\s+", "", val)
                labs = src.get(key)
                if not labs or any(near(lab, L) for L in labs):
                    continue
                # 값 칸 위 머리줄(위 세 행)이 자료 라벨과 같은 뜻이면 제 열에 든 값이다 — 왼쪽 칸은 라벨이 아니라 다른 열의 값
                # (12-30 v4 1232 요청 5: 「계열명 | 참여학과명」 표의 「공학계열 | ICT반도체전자계열」 을 라벨 어긋남으로 봤다)
                heads_ = [(h[j + 1] or "").strip() for h in rows[:3] if h is not r and j + 1 < len(h)]
                if any(h_ and not re.search(r"\d", h_) and near(h_, L) for h_ in heads_ for L in labs):
                    continue
                out.append(f"「{label}」 표{tno} 「{lab}」 칸에 「{val[:20]}」 이 들어 있다 — 자료에서는 「{'·'.join(sorted(labs))}」 의 값이다. "
                           f"라벨 뜻에 맞는 값으로 바꾸거나(자료에 없으면 「확인 필요」), 그 값은 맞는 칸에 넣는다.")
                if len(out) >= limit:
                    return out
    return out



def _src_tables(texts) -> dict[tuple, tuple[str, int, list[str]]]:
    """자료 글의 표 묶음(「표N」 줄 뒤 「a | b | …」 줄들) → 머리줄 칸 묶음별 (문서 제목, 본문 행 수, 머리 칸).
    같은 문서에서 머리줄이 같은 표(쪽이 넘어가 둘로 나뉜 표)는 행 수를 더한다."""
    out: dict[tuple, tuple[str, int, list[str]]] = {}
    for title, x in texts or []:
        for blk in re.split(r"\n\s*\n|\n(?=표\d+\n)", str(x or "")):
            lines = [ln for ln in blk.split("\n") if " | " in ln]
            if len(lines) < 3:
                continue
            head = [_nk(re.sub(r"<br\s*/?>", "", c)) for c in lines[0].split(" | ")]
            head = [h for h in head if h]
            if len(set(head)) < 4 or any(re.search(r"\d", h) for h in head):
                continue
            body = [ln for ln in lines[1:] if not re.fullmatch(r"[\s|]*", ln)
                    and [_nk(re.sub(r"<br\s*/?>", "", c)) for c in ln.split(" | ")][:len(head)] != head]
            key = (str(title), tuple(head))
            prev = out.get(key)
            out[key] = (str(title), (prev[1] if prev else 0) + len(body), head)
    return out


def unused_source_tables(body: str, texts, request: str, least_rows: int = 4) -> list[str]:
    """요청이 짚은 절 번호(「1.3」)의 자료에 든 표인데 그 글이 작업본에 거의 안 쓰인 것 — v4 1231 요청 11: 《자료 Ⅰ 1.3》 의
    학과 평가표(평가영역·평가항목·주요 평가내용·배점 9행)를 옮기지 않고 「경쟁력·성장성·지속가능성 3개 영역」 세 줄로 줄이고
    「전 학과가 기준 이상」 을 지어 썼다. 칸 글(숫자 아닌 네 글자 넘는 글)의 30% 미만이 작업본에 있으면 후보. 판단은 27B 가 한다."""
    nums = set(re.findall(r"(?<![\d.])(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)(?![\d])", request or ""))
    if not nums or not texts:
        return []
    doc = re.sub(r"\s+", "", body or "")
    out: list[str] = []
    for title, x in texts:
        tn = set(re.findall(r"(?<![\d.])(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)(?=\.?\s|\.?$|\.?[^\d])", str(title or "")))
        if not (tn & nums):
            continue
        # 번호만으로는 장이 갈리지 않는다(Ⅰ 1.1·Ⅱ 1.1·Ⅲ 1.1) — 장 기호가 요청에 있으면 같아야 하고, 제목 글(번호 뺀)이 요청 글과 겹쳐야 한다
        rq_ch = set(re.findall(r"[ⅠⅡⅢⅣⅤ]", request or ""))
        if rq_ch and not (rq_ch & set(re.findall(r"[ⅠⅡⅢⅣⅤ]", str(title or "")))):
            continue
        core = re.sub(r"[^가-힣]", "", re.sub(r"^\s*(?:자료|메모)[_\s]*|[ⅠⅡⅢⅣⅤ]|\d+(?:\.\d+)*\.?|\[[^\]]*\]", "", str(title or "")))
        rq = re.sub(r"[^가-힣]", "", request or "")
        tg = {core[i:i + 2] for i in range(len(core) - 1)}
        if not tg or sum(1 for g in tg if g in rq) < max(3, 0.25 * len(tg)):
            continue
        for blk in re.split(r"\n(?=표\d+\n)", str(x or "")):
            m = re.match(r"표(\d+)\n", blk)
            lines = [ln for ln in blk.split("\n") if " | " in ln]
            if not m or len(lines) < least_rows + 1:
                continue
            cells = {re.sub(r"\s+|<br\s*/?>|/", "", c) for ln in lines[1:] for c in ln.split(" | ")}
            cells = {c for c in cells if len(c) >= 5 and not re.fullmatch(r"[\d,.%()~\-]+", c)}
            if len(cells) < 4:
                continue
            used = sum(1 for c in cells if c in doc)
            if used < 0.3 * len(cells):
                head = " | ".join(c.strip() for c in lines[0].split(" | ")[:4])
                out.append(f"자료 「{str(title)[:40]}」 의 표{m.group(1)}(「{head}」, {len(lines) - 1}행)이 작업본에 거의 쓰이지 않았다"
                           f"(칸 글 {len(cells)}개 가운데 {used}개) — 이번 요청 범위(요청이 「…까지만」 으로 줄였으면 그 안)의 표면 read_found 로 그 표를 읽고 hwp_write 마크다운 표나 "
                           "hwp_table_edit 로 옮긴다. 자료 표를 요약한 문장은 표의 항목·수치와 맞춘다.")
    return out[:2]


_UNIT_SLOT = re.compile(r"^[개원명%점건회년월일시간학점과팀]{1,2}$")


_SAMPLE_ITEM = re.compile(r"^\s*[가-힣A-Za-z]{1,6}\s?\d{1,2}\s*\(\s*([A-Z])\s*\d{1,2}\s*\)\s*$")   # 「학과1(B1)」 양식 견본 항목 이름
_ELLIPSIS_CELL = re.compile(r"^\s*(?:⋮|…|\.{3}|ㆍㆍㆍ|·{3})\s*$")
_CODED_ITEM = re.compile(r"\(\s*([A-Z])\s*(\d{1,2})\s*\)")


def _src_repeats(src: str, v: str) -> bool:
    """자료 글에 같은 수가 표 칸으로 나란히(「15.0 | 15.0」) 든 적이 있는가."""
    v = (v or "").strip()
    if not src or not re.fullmatch(r"[\d,]+(?:\.\d+)?\s*[가-힣%]{0,2}", v):
        return False
    return re.search(r"(?<![\d.,])" + re.escape(v) + r"\s*\|\s*" + re.escape(v) + r"(?![\d.,])", src) is not None


def sample_item_rows(tables: list, texts) -> list[str]:
    """양식 견본 항목 행(「학과1(B1)」「학과2(B2)」「⋮」)이 값 없이 남은 표 — 자료에 같은 글자 꼬리표 항목((B1)~(B7))이 더 많으면
    그 수를 알린다. 12-30 v4 1231 요청 32: 성과지표 세부 표에 학과별 탈락·재적 행 7개씩이 자료에 있는데 견본 행 둘과 「⋮」 이
    빈 채 남고 소계만 채워졌다. 판단·고침은 27B."""
    src = "\n".join(str(t or "") for _ti, t in (texts or [])) if texts else ""
    out: list[str] = []
    for label, tno, rows in tables:
        groups: dict[str, list[tuple[int, str]]] = {}
        dots = 0
        for i, r in enumerate(rows):
            for j, c in enumerate(r):
                m = _SAMPLE_ITEM.match(c or "")
                if m and not any(re.search(r"\d", x or "") for x in r[j + 1:] if not _UNIT_SLOT.match((x or "").strip())):
                    groups.setdefault(m.group(1), []).append((i, c.strip()))
                    break
                if _ELLIPSIS_CELL.match(c or ""):
                    dots += 1
                    break
        for letter, hits in groups.items():
            have = {int(n) for lt, n in _CODED_ITEM.findall(src) if lt == letter}
            more = f" 자료에는 ({letter}1)~({letter}{max(have)}) {len(have)}개 항목이 있다 —" if len(have) > len(hits) else ""
            names = "·".join(f"「{h}」" for _i, h in hits[:3]) + (" 와 「⋮」" if dots else "")
            out.append(f"「{label}」 표{tno} 에 양식 견본 항목 행 {names} 이 값 없이 남았다.{more} 견본 이름을 자료의 실제 항목 이름으로 바꾸고 "
                       f"모자라는 행은 hwp_table_edit {{table: {tno}, op: add_rows, row: 견본 행, count: 더할 수}} 로 늘려 자료 값을 넣는다"
                       "(소계·합계 행은 그대로, 「⋮」 행은 실제 항목으로 바꾸거나 지운다).")
    return out


def unit_slot_tables(tables: list, least: int = 3) -> list[str]:
    """값 없이 단위 글자(「명」「원」「개」)만 남은 칸이 여럿인 표 — 양식이 값 자리에 단위만 적어 둔 칸이라 비어 있는 것이다
    (v4 1230 요청 5: 대학 현황 표 12칸이 「명」·「원」 뿐인데 「이미 채워짐」 으로 넘어갔다)."""
    out: list[str] = []
    for label, tno, rows in tables:
        # 단위 열 칸(「특성화학과 비율 | % | 16.7 | 18.2」 — 오른쪽에 값이 있다)은 빈칸이 아니다(12-30 v4 1231 요청 32 성과지표 표)
        hits = [(i, j, c.strip()) for i, r in enumerate(rows) for j, c in enumerate(r) if _UNIT_SLOT.match((c or "").strip())
                and not any(re.search(r"\d", x or "") for x in r[j + 1:])]
        if len(hits) >= least:
            at = ", ".join(f"{i + 1}행 {j + 1}열 「{u}」" for i, j, u in hits[:4])
            out.append(f"「{label}」 표{tno} 에 값 없이 단위만 든 칸이 {len(hits)}곳 남았다({at}{' 외' if len(hits) > 4 else ''}) — "
                       f"빈칸이다: 자료 값을 단위와 함께 넣는다(hwp_table_edit {{table: {tno}, op: set_cells}}), 자료에 없으면 「확인 필요」.")
    return out


def short_source_tables(tables: list, texts, only_tnos: set | None = None) -> list[str]:
    """자료 표와 머리줄이 같은 작업본 표인데 행이 자료보다 크게 모자란 곳 — v4 1230 요청 5: 교원 현황 자료는 37행인데
    작업본 표는 양식 예시 3행만 채워져 「이미 채워져 있었음」 으로 넘어갔다. 판단·고침은 27B 가 한다."""
    src = _src_tables(texts)
    if not src:
        return []
    out: list[str] = []
    for label, tno, rows in tables:
        if only_tnos is not None and tno not in only_tnos:
            continue
        top = {_nk(c) for r in rows[:2] for c in r if c and c.strip()}
        if len(top) < 4:
            continue
        best = None
        for (_t, _h), (title, n, head) in src.items():
            hit = sum(1 for h in set(head) if h in top)
            if hit >= 4 and hit >= 0.7 * len(set(head)) and (best is None or hit > best[0]):
                best = (hit, title, n)
        if not best or best[2] < 5:
            continue
        hr = 2 if len(rows) > 1 and sum(1 for c in rows[1] if _nk(c) in top and c.strip()) >= 2 else 1
        body = [r for r in rows[hr:] if any((c or "").strip() for c in r)]
        if len(body) < 0.6 * best[2]:
            out.append(f"「{label}」 표{tno} 은 자료 「{best[1][:30]}」 의 표와 머리줄이 같은데 자료는 {best[2]}행, 작업본 표는 {len(body)}행이다 — "
                       f"행이 빠졌다: 자료 표를 끝까지 읽고(read_found 이어 읽기) hwp_table_edit {{table: {tno}, op: rebuild, values: […]}} 로 자료 행을 모두 넣는다.")
    return out


_HEAD_NAME = re.compile(r"^(?P<pre>.*?\S)\s*[:：]\s*(?P<name>[^:：]{3,40})$")
_DEFINES = re.compile(r"(?:^|[)\]]\s*)([가-힣A-Za-z0-9·()\s]{3,30}?)(?:이)?란\s")


def stale_heading_names(sec_paras: dict, tables: list, only=None) -> list[str]:
    """절 제목 「…-2 : 이름」 의 이름이 그 절 본문·표에 한 번도 없다 — 양식의 예시 제목이 남고 본문은 다른 것을 다룬다(12-26 회차 1226
    요청 34: 「자율성과지표-2 : 특성화학과 중도탈락률」 아래 마이크로디그리 교육운영 지수를 씀, 사람이 쓴 문서는 제목을 실제 지표 이름으로 바꿈)."""
    out = []
    tbl_txt: dict[str, list[str]] = {}
    for label, _n, rows in tables:
        tbl_txt.setdefault(label, []).extend(c for r in rows for c in r)
    for label, paras in sec_paras.items():
        m = _HEAD_NAME.match(label.strip())
        if not m:
            continue
        if not _in_scope(label, only):
            continue
        body = " ".join([*paras, *tbl_txt.get(label, [])])
        flat = re.sub(r"\s+", "", body)
        name = m.group("name").strip()
        if len(re.sub(r"\s+", "", name)) < 4 or len(flat) < 300 or re.sub(r"\s+", "", name) in flat:
            continue
        sub = next((x for x in (_DEFINES.search(p) for p in paras) if x), None)
        topic = re.split(r"(?:\d{1,2}|[가-하])\)\s*", sub.group(1))[-1].strip() if sub else ""
        old = label.strip()[len(m.group("pre")) - len(m.group("pre").lstrip()):]
        out.append(f"절 제목 「{label}」 의 「{name}」 이(가) 그 절 본문·표에 한 번도 없다"
                   + (f"(본문은 「{topic}」 을 다룬다)" if topic else "")
                   + " — 양식의 예시 제목이 남았는지 본다. 자료 제목에 이 절의 실제 이름이 있으면 제목을 그 이름으로 바꾼다: "
                   + f"hwp_replace {{find: 「{old}」, replace: 앞부분은 두고 이름만 바꾼 제목}} (절 이름도 함께 바뀐다).")
    return out

def skipped_sub_items(paras: list[str]) -> list[tuple[str, str]]:
    """「3) 전담조직 운영도」 아래 첫 하위 항목이 「나)」 처럼 「가)」 를 건너뛴 곳 — (윗 항목 글, 첫 하위 글자)(12-27 v4 1227 요청 31)."""
    out, parent, first = [], None, True
    for p in paras:
        if _ITEM.match(p):
            parent, first = p.strip(), True
            continue
        m = re.match(r"\s*([가-하])\)\s", p)
        if m and parent is not None:
            if first and m.group(1) != "가":
                out.append((parent, m.group(1)))
            first = False
    return out


def item_number_gaps(paras: list[str]) -> list[tuple[str, int, int]]:
    """같은 묶음(「가.」「나.」 같은 윗 제목 사이)에서 「1)」 다음이 「3)」 처럼 번호를 건너뛴 곳 — (앞 항목 글, 앞 번호, 다음 번호).
    12-29 v4 1230 요청 37: 2.3.2 「가.」 아래가 1) 다음 3) 이었다(둘째 항목이 빠짐). 다른 묶음·표·그림 사이에서는 새로 센다."""
    out, prev, prev_t = [], 0, ""
    for p in paras:
        t = p.strip()
        if re.match(r"^(?:[가-하]\.|\d{1,2}\.\d|\d{1,2}\.\s|[ⅠⅡⅢⅣⅤ]|<표|&lt;표)", t):
            prev = 0
            continue
        m = re.match(r"^(\d{1,2})\)\s", t)
        if not m:
            continue
        k = int(m.group(1))
        if prev and k > prev + 1:
            out.append((prev_t, prev, k))
        prev, prev_t = k, t
    return out


_HANGUL_ORDER = "가나다라마바사아자차카타파하"


def sub_item_gaps(paras: list[str]) -> list[tuple[str, str, str]]:
    """「가)」 다음이 「라)」 처럼 하위 항목 글자를 건너뛴 곳 — (앞 항목 글, 앞 글자, 다음 글자). 12-29 v4 1231 요청 13:
    2.2 의 「2)」 아래가 가) 다음 라) 였다(나)·다) 가 빠짐). 윗 항목(「1)」「(1)」·「가.」·절 번호)·표가 나오면 새로 센다."""
    out, prev, prev_t = [], -1, ""
    for p in paras:
        t = p.strip()
        if re.match(r"^(?:\d{1,2}\)\s|\(\d{1,2}\)\s|[가-하]\.|\d{1,2}\.\d|\d{1,2}\.\s|[ⅠⅡⅢⅣⅤ]|<표|&lt;표)", t):
            prev = -1
            continue
        m = re.match(r"^([가-하])\)\s", t)
        if not m or m.group(1) not in _HANGUL_ORDER:
            continue
        k = _HANGUL_ORDER.index(m.group(1))
        if prev >= 0 and k > prev + 1:
            out.append((prev_t, _HANGUL_ORDER[prev], m.group(1)))
        prev, prev_t = k, t
    return out


def mixed_first_marker(paras: list[str]) -> list[str]:
    """첫 항목만 「(1)」 이고 다음 항목은 「2)」「3)」 인 곳 — 같은 층의 번호 꼴이 섞였다(12-29 v4 1231 요청 10·14: 「(1) 단계별 추진 방향」
    다음 「2) 축별 단계별 이행 전략」). 「(1)」 뒤 「(2)」 가 나오기 전에 「1)」 없이 「2)」 가 오면 그 「(1)」 글."""
    out = []
    for i, p in enumerate(paras):
        t = p.strip()
        if not re.match(r"^\(1\)\s", t):
            continue
        for q in paras[i + 1:]:
            u = q.strip()
            if re.match(r"^(?:\(\d{1,2}\)|1\))\s|^(?:[가-하]\.|\d{1,2}\.\d|\d{1,2}\.\s|[ⅠⅡⅢⅣⅤ])", u):
                break
            if re.match(r"^2\)\s", u):
                out.append(t)
                break
    return out


_REMARK_SRC = re.compile(r"(원자료|원 자료|자료에서|자료에는|자료에|원문에|양식에서|칸은|칸이|칸에)")
_REMARK_ACT = re.compile(r"(비어 ?있|없음|없어|누락|미표기|표기되지|확인하여 보완|보완이 필요|확인 필요|인지 확인|확인이 필요|확인 후 보완)")
_REMARK_SELF = re.compile(r"의도적.{0,12}인지\s*확인|미표기임|근거 미확인|근거를 확인하지 못")


def work_remarks(texts: list[str]) -> list[str]:
    """작성자가 자기에게(또는 검토자에게) 남긴 작업 메모가 본문·상자에 들어간 문장 — 「…칸은 원자료에서 비어 있음. 해당 내용을 확인하여
    보완이 필요함」「● 미표기임 — 의도적 미실시인지 확인 필요」(12-29 v4 1231 요청 16·19 서브가 한 칸 상자로 넣음). 사업 내용이 아니라
    자료·칸·양식 자체를 두고 하는 말이다. 「[확인 필요]」 표시 하나만 든 문장은 담당자 확인 자리라 두고, 자료·칸을 말하며 비었다·확인·보완을
    적은 문장만."""
    out = []
    for t in texts:
        for s in re.split(r"(?<=[.다임음함])\s+|\n", t or ""):
            s = s.strip()
            if not (8 < len(s) < 300) or re.fullmatch(r".*\[확인 필요\]\s*\.?", s):
                continue
            if (_REMARK_SRC.search(s) and _REMARK_ACT.search(s)) or _REMARK_SELF.search(s):
                if s not in out:
                    out.append(s)
    return out


def item_number_repeats(paras: list[str]) -> list[tuple[str, int, int]]:
    """같은 묶음에서 번호가 뒤로 돌아갔고, 돌아간 항목이 앞의 같은 번호 항목과 낱말이 겹치는 곳(「2) 계열별 강점의 구체화」 …
    「5) 종합」 다음 「2) 계열별 교육역량 및 강점 분석」) — (앞 항목 글, 앞 번호, 다음 번호). 12-29 v4 1231 요청 10: 「강점을 살려」
    보강 요청에 새 1)~5) 묶음을 절 앞에 덧붙이고 기존 2)·3) 을 그대로 두어 같은 번호·같은 내용이 둘이 됐다.
    낱말이 겹치지 않으면 층이 다른 항목(하위 「2) 파급효과」 뒤 윗 층 「2) 교수법 강화」)이라 넘긴다. 다른 묶음·표·그림 사이에서는 새로 센다."""
    def grams(t: str) -> set:                                       # 항목 이름(「:」 앞)의 글자 두 개 묶음
        k_ = re.sub(r"[^가-힣A-Za-z0-9]", "", re.split(r"[:：]", re.sub(r"^\d{1,2}\)\s*", "", t), maxsplit=1)[0])
        return {k_[i:i + 2] for i in range(len(k_) - 1)}

    def near(a: str, b: str) -> bool:
        x, y = grams(a), grams(b)
        return bool(x and y) and len(x & y) / len(x | y) >= 0.15
    out, prev, prev_t, seen = [], 0, "", {}
    for p in paras:
        t = p.strip()
        if re.match(r"^(?:[가-하]\.|\d{1,2}\.\d|\d{1,2}\.\s|[ⅠⅡⅢⅣⅤ]|<표|&lt;표|\(\d{1,2}\)\s)", t):
            prev, seen = 0, {}
            continue
        m = re.match(r"^(\d{1,2})\)\s", t)
        if not m:
            continue
        k = int(m.group(1))
        if prev and 1 < k <= prev and any(near(t, x) for x in seen.get(k, [])):
            out.append((prev_t, prev, k))
        seen.setdefault(k, []).append(t)
        prev, prev_t = k, t
    return out


def cumulative_mismatches(paras: list[str]) -> list[str]:
    """「누적 627명(1차 150명 → 2차 150명 → … 5차 250명)」 처럼 누적 값 바로 뒤 연차 값의 합도 마지막 값도 누적 값과 다른 문장
    (12-27 v4 1227 요청 34: 합 930 인데 누적 627 이라 적음). 누적 값과 연차 값이 같은 단위일 때만."""
    out = []
    for p in paras:
        for m in re.finditer(r"누적\s*(?:[가-힣A-Za-z()]{1,20}(?:\s+[가-힣A-Za-z()]{1,20}){0,2}\s*)?(\d[\d,]{0,14})\s*(명|개|건|개사|회|팀)\s*\(([^()]{0,200})\)",
                             p[:4000]):           # 낱말 사이는 띄어쓰기로만 갈라 되짚기 폭발이 없게(커밋 보안 검토)
            total, unit, inner = int(m.group(1).replace(",", "")), m.group(2), m.group(3)
            if not re.search(r"→|->|, ", inner):
                continue
            vals = [int(x.replace(",", "")) for x in re.findall(r"(\d[\d,]{0,14})\s*" + unit + r"(?![가-힣])", inner)]
            if len(vals) >= 3 and sum(vals) != total and vals[-1] != total:
                out.append(f"「{m.group(0)[:70]}」 — 연차 값 합 {sum(vals):,}{unit}·마지막 값 {vals[-1]:,}{unit} 어느 쪽도 누적 {total:,}{unit} 과 맞지 않는다")
    return out


_DOUBLED = re.compile(r"[가-힣](?:히히|됨됨|을을|를를|에서에서|으로으로|하여하여)(?![가-힣])")


def doubled_endings(paras: list[str]) -> list[str]:
    """끝말이 겹친 낱말 — 「밀접히히」「추진함함」(12-27 v4 1227 격차 분석)."""
    return [m.group(0) for p in paras for m in _DOUBLED.finditer(p)][:5]


def raw_spec_lines(paras: list[str]) -> list[str]:
    """그림이 되지 않고 본문에 남은 도식 꼴 줄(「틀: 단계」「매핑: …」)."""
    try:
        from zzaimy.app import diagram as _dg
        kinds = {k for k in _dg._KW if k not in ww._FENCE_STYLE}
    except Exception:
        kinds = set()
    out = []
    for i, p in enumerate(paras):
        if re.match(r"\s*(?:틀|매핑)\s*:\s*\S|\s*```", p):      # 「```위계:」 같은 울타리 줄이 본문에 남음(12-29 v4 1230 Ⅲ 1.1)
            out.append(p)
            continue
        # 「위계: 제목」 줄 다음 「- 」 항목 둘 이상 — 울타리 없이 쓴 도식 글(12-30 v4 1231 요청 31)
        m = ww._BARE_KIND.match(p)
        if m and m.group(1) in kinds and sum(1 for q in paras[i + 1:i + 4] if q.lstrip().startswith("- ")) >= 2:
            out.append(p)
    return out


# 양식의 작성요령 글 — 「…등을 작성」「…구체적으로 기술」「…계산하여 기재」 처럼 「을·를·으로·하여·경우」 뒤에 쓰라는 말(작성·기재·기술…)로
# 끝나는 마디, 「【작성방법】」 머리, 「작성하시오·기재 바람」 같은 시킴 꼴. 마디 끝은 글 끝이나 다음 항목 표시(•·-·※·3)·①) 앞이다.
# 「도면 작성 및 실습」「…를 근거로 작성함」 처럼 뒤에 말이 이어지거나 「~함」 으로 끝난 글은 본문이다(12-27 v4 1227 t20~t40 격차 분석).
# 되짚기 폭발이 없게 띄어쓰기 반복은 {0,3} 으로 묶고, 글은 4,000자까지만 본다(아래 함수).
_GUIDE_VERB = r"(?:작성|기재|기술|서술|명시|기입|입력|산출)"
_GUIDE_END = r"(?=[ \t]{0,3}(?:$|[•\-※*·▪◦○□■◆▶]|\d{1,2}\)[ \t]|\(\d{1,2}\)[ \t]|[①-⑳]))"
_FORM_GUIDE = re.compile(
    r"【[ \t]{0,3}작성[ \t]{0,3}(?:방법|요령)[ \t]{0,3}】|(?<![가-힣])(?:작성|기재)[ \t]{0,3}(?:요령|방법)[ \t]{0,3}[:：]"
    r"|(?:을|를|하여|도록|게|경우|적으로|[’'”\"])[ \t]{0,3}" + _GUIDE_VERB + r"(?:[ \t]{0,3}가능)?[ \t]{0,3}\.?" + _GUIDE_END
    # 「…으로 산출」 은 산출식 설명 본문의 흔한 끝말 — 작성요령으로 잘못 짚었다(「두 지표의 가중평균(각 50%)으로 산출」, 12-29 v4 1230 t37)
    + r"|으로[ \t]{0,3}(?:작성|기재|기술|서술|명시|기입|입력)(?:[ \t]{0,3}가능)?[ \t]{0,3}\.?" + _GUIDE_END
    + r"|(?:을|를)[ \t]{0,3}" + _GUIDE_VERB + r"하고[ \t]{0,3},"
    + r"|" + _GUIDE_VERB + r"[ \t]{0,3}(?:하시오|하십시오|바랍니다|바람|할[ \t]{0,3}것|요망)", re.M)


def form_guide_hit(text: str) -> str:
    """양식 작성요령 글이 남았으면 그 둘레 글(짧게), 아니면 빈 글."""
    t = (text or "")[:4000]
    m = _FORM_GUIDE.search(t)
    if not m:
        return ""
    a = max(0, m.start() - 40)
    return ("…" if a else "") + t[a:m.end()].strip()


def form_guide_lines(paras: list[str]) -> list[str]:
    """본문 문단 가운데 양식 작성요령 글이 남은 것(둘레 글)."""
    return [h for h in (form_guide_hit(p) for p in paras) if h]


def guide_prefix(text: str) -> str:
    """칸에 작성요령 글과 내용이 함께 있으면 그 작성요령 줄 전체(찾아 지울 글), 작성요령뿐이면 빈 글.
    12-29 v4 1230 요청 34: 「•…추진내용 등을 작성」 뒤에 내용을 이어 넣은 칸 — 「칸을 통째로 바꾼다」 는 안내로는 내용까지 다시 써야 해
    모델이 「작성요령」 낱말로 찾다 못 찾고 남겼다. 작성요령 줄만 지우면 된다."""
    t = (text or "")[:4000]
    m = _FORM_GUIDE.search(t)
    if not m:
        return ""
    a = t.rfind("\n", 0, m.start()) + 1
    line = t[a:m.end()].strip()
    rest = (t[:a] + t[m.end():]).strip()
    return line if len(re.sub(r"\s", "", rest)) >= 10 and len(line) >= 8 else ""


def form_guide_cells(rows: list[list[str]]) -> list[tuple[int, int, str, bool]]:
    """표 칸 가운데 양식 작성요령 글이 남은 것 — (행, 열(1부터), 둘레 글, 그 행이 한 칸뿐인지: 표 아래 작성요령 줄)."""
    out = []
    for ri, r in enumerate(rows):
        for ci, c in enumerate(r):
            h = form_guide_hit(c)
            if h:
                out.append((ri + 1, ci + 1, h, sum(1 for x in r if x.strip()) <= 1))
    return out


# 큰 돈 단위 — 「천원·백만원·억 원」 만 본다(1인당 「원」, 장학금 「만원」 은 한 문서에 섞여도 흔하다).
# 수는 자리 쉼표 꼴 또는 15자리까지, 앞이 수·점·쉼표면 시작하지 않아 한 수에서 한 번만 맞춰 본다(되짚기 폭발 없음).
_MONEY = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3}){1,5}|\d{1,15})(?:\.(\d{1,6}))?[ \t]{0,2}(백만[ \t]{0,2}원|천[ \t]{0,2}원|억(?:[ \t]{0,2}원)?(?![ \t]{0,2}[명개건회배톤]))")
_UNIT_LABEL = re.compile(r"단위[ \t]{0,3}[:：][ \t]{0,3}(백만[ \t]{0,2}원|천[ \t]{0,2}원|억[ \t]{0,2}원)")
_MONEY_SCALE = {"천원": 1_000, "백만원": 1_000_000, "억원": 100_000_000}


_MONEY_STOP = ("백만", "천원", "억", "만원", "예산", "합계", "소계", "총액", "금액", "사업비", "총사업비", "규모", "개년", "차년도", "단계", "전체", "중", "기준")


def _money_words(t: str) -> set:
    """금액 바로 앞 말(두 글자 넘는 한글 낱말) — 같은 수의 두 금액이 같은 것을 가리키는지 볼 때 쓴다. 예산·합계 같은 돈 일반어는 뺀다."""
    return {w for w in re.findall(r"[가-힣]{2,12}", t) if not w.startswith(_MONEY_STOP)}


def _money_unit(u: str) -> str:
    u = re.sub(r"\s", "", u)
    return "억원" if u.startswith("억") else u


def money_unit_mix(sec_paras: dict[str, list[str]], tables: list, only=None) -> list[str]:
    """한 문서에 큰 돈 단위(천원·백만원·억 원)가 섞인 것 — 표 「(단위: 백만원)」 과 다른 단위로 적은 글, 같은 수에 다른 단위가 붙은 곳
    (「합계 52억」 과 「52백만원」: 같은 돈이면 한쪽이 100배 틀렸다). 판단은 27B — 고칠 곳을 보인다(12-27 v4 1227 t20~t40 격차 분석).
    only: 이번에 쓴 절 번호 — 섞인 단위는 그 절 글에서만 센다(표 단위 표시는 문서 전체에서)."""
    def _in(label: str) -> bool:
        return _in_scope(label, only)
    texts = [(lb, p) for lb, ps in sec_paras.items() for p in ps]
    texts += [(lb, c) for lb, _n, rows in tables for r in rows for c in r]
    declared: dict[str, int] = {}
    uses: dict[str, list[tuple[str, str]]] = {}
    by_num: dict[str, dict[str, list[tuple[str, str, set]]]] = {}
    for lb, t in texts:
        t = t[:4000]
        for m in _UNIT_LABEL.finditer(t):
            u = _money_unit(m.group(1))
            declared[u] = declared.get(u, 0) + 1
        for m in _MONEY.finditer(t):
            if re.search(r"(?:원|억)[ \t]{0,2}[(（][ \t]{0,2}$", t[max(0, m.start() - 6):m.start()]):
                continue                                  # 「10,000백만원(100억 원)」 처럼 괄호로 단위를 바꿔 보인 것은 섞임이 아니다
            u = _money_unit(m.group(3))
            num = m.group(1) + ("." + m.group(2) if m.group(2) else "")
            got_ = by_num.setdefault(num, {}).setdefault(u, [])
            if len(got_) < 12:
                got_.append((lb, m.group(0).strip(), _money_words(t[max(0, m.start() - 40):m.start()])))
            if _in(lb):
                uses.setdefault(u, []).append((lb, m.group(0).strip()))
    out = []
    main = max(declared, key=declared.get) if declared else (max(uses, key=lambda k: len(uses[k])) if uses else "")
    other = {u: v for u, v in uses.items() if u != main and len(v) >= 2}
    if main and other and (declared or len(uses[main]) >= 2):
        def _show(u):
            labels = list(dict.fromkeys(lb for lb, _ in other[u]))
            return f"{u.replace('원', ' 원') if u == '억원' else u} {len(other[u])}곳(「{other[u][0][1]}」 등, " + ", ".join(f"「{x[:20]}」" for x in labels[:3]) + (" 외" if len(labels) > 3 else "") + ")"
        conv = "; ".join(f"{u}→{main}: " + (f"÷{_MONEY_SCALE[main] // _MONEY_SCALE[u]:,}" if _MONEY_SCALE[u] < _MONEY_SCALE[main] else f"×{_MONEY_SCALE[u] // _MONEY_SCALE[main]:,}")
                         for u in other)
        out.append(f"금액 단위가 섞였다 — {'표 단위 표시는 「' + main + '」' if declared else '주로 「' + main + '」'}인데 " + ", ".join(_show(u) for u in other)
                   + f". 한 문서의 금액은 「{main}」 하나로 맞춘다({conv}): 본문 글만 hwp_replace {{items: [{{find: 「본래 글」, replace: 「{main} 으로 바꾼 글」}}]}}. "
                   "바꾸기 전에 그 금액을 자료에서 찾아 원래 단위를 확인한다 — 자료와 같은 수에 단위만 틀렸으면 단위만 고치고 수는 두며, 표 칸의 수와 단위 표시는 "
                   "이 점검으로 바꾸지 않는다. 다른 사업의 전체 규모처럼 단위가 달라야 뜻이 사는 곳만 그대로 둔다.")
    pairs, df = [], None
    for num, us in by_num.items():
        if len(us) < 2:
            continue
        if df is None:                               # 낱말이 든 글 수 — 「특성화」 처럼 문서 어디에나 있는 말 하나만 겹치면 같은 것으로 보지 않는다
            df = {}
            for _lb, t in texts:
                for w_ in set(re.findall(r"[가-힣]{2,12}", t[:4000])):
                    df[w_] = df.get(w_, 0) + 1
        rare = max(5, len(texts) // 100)
        ks = sorted(us)
        hit = next(((x, y, w) for i, u1 in enumerate(ks) for u2 in ks[i + 1:] for x in us[u1] for y in us[u2]
                    if (_in(x[0]) or _in(y[0])) and (w := x[2] & y[2]) and (len(w) >= 2 or any(df.get(v, 0) <= rare for v in w))), None)
        if hit:                                      # 앞말이 겹칠 때만 — 「교원 연수 10,000천원」 과 「총사업비 10,000백만원」 처럼 우연히 같은 수는 넘긴다
            x, y, w = hit
            w = sorted(w, key=lambda v: df.get(v, 0))
            pairs.append(f"「{x[1]}」({x[0][:16]}) / 「{y[1]}」({y[0][:16]}), 앞말 「{w[0]}」")
    if pairs:
        out.append("같은 수에 다른 돈 단위가 붙었다: " + "; ".join(pairs[:3]) + (f" 외 {len(pairs) - 3}곳" if len(pairs) > 3 else "")
                   + " — 같은 돈이면 한쪽은 단위가 틀렸다. 수는 그대로 두고 자료에서 그 금액의 단위를 찾아 틀린 쪽의 단위 글자만 hwp_replace 로 고친다"
                   "(「52억원」 → 「52백만원」). 수에 100·1,000 을 곱하거나 나눠 바꾸지 않고, 표 칸의 수와 단위 표시는 바꾸지 않는다(우연히 같은 수면 그대로). "
                   "(12-28 v4 1228 요청 17: 이 안내를 보고 표의 17 을 1,700 으로, 머리를 억원으로 바꿨다 — 자료 값은 17·52백만원)")
    return out


def review(data: bytes, request: str = "", ledger=None, known: set[str] | None = None, texts: list[tuple[str, str]] | None = None,
           recs: list[dict] | None = None, start=None, past=None, touched: set[str] | None = None) -> str:
    """다시 읽기 자료 — 요청한 절(짚지 않았으면 전체)의 글 + 절별 모습 + 코드가 본 문제 후보. 27B 가 읽고 판단한다.
    절 하나를 쓰는 요청에서 문서 전체를 읽히면 걸음이 길어진다 — 그 절만 글까지, 나머지는 절별 모습(표 머리줄)으로.
    known: 모은 기록의 이름 값·근거 문서 제목(띄어쓰기 뺀 글) — 대부분 칸이 그 이름인 열에서 홀로 모르는 이름(지어낸 활동)을 짚는다.
    ledger(행 이름들, 열 머리들, 첫 열 머리) → 글: 빈·「확인 필요」 칸이 남은 표를 실적 장부로 묶어 본 결과(fact_ledger.for_table) — 후보에 붙인다."""
    only = asked_sections(request)
    src_join_ = "\n".join(str(t or "") for _ti, t in (texts or []))[:2000000]
    scope_ = set(touched or ()) if not only and touched else None   # 번호로 짚지 않은 요청 — 이번 요청에서 바뀐 절만 후보로
    # 절 이름을 그대로 짚은 다시 읽기(hwp_review {section: 「1. 대내·외 여건 분석 …」}) — 번호만으로 고르면 다른 장의 같은 번호 절(Ⅱ장 「1. 정원
    # 감축」)과 다른 절 후보가 앞을 채워 짚은 절 글이 도구 결과 한도(6,000자) 뒤로 밀렸다. 에이전트가 제 글을 못 보고 자료만 여섯 번 찾았다
    # (12-30 v4 1232 요청 10). 이름이 맞는 절이 있으면 그 절로 후보·글을 좁힌다
    req_key_ = re.sub(r"\s+", "", request or "")
    named_ = {nm.split(":", 1)[-1] for nm, _x in _sections(data)
              if len(re.sub(r"\s+", "", nm.split(":", 1)[-1])) >= 6 and re.sub(r"\s+", "", nm.split(":", 1)[-1]) in req_key_}
    if named_:
        scope_ = set(named_)
    outline, issues, spec_issues, form_issues, num_issues = [], [], [], [], []
    nos, k = tool_numbers(data), 0
    all_tables: list[tuple[str, int, list[list[str]]]] = []
    sec_paras: dict[str, list[str]] = {}
    for name, xml in _sections(data):
        label = name.split(":", 1)[-1]
        tables = _TBL.findall(xml)
        body = _TBL.sub("", xml)
        paras = [t for t in (_txt(p) for p in _PARA.findall(body)) if t]
        sec_paras[label] = paras
        heads, guide_t_, tab_cells_ = [], [], {}
        for tb in tables:
            tno, k = nos[k], k + 1
            rows = _rows(tb)
            if not rows:
                continue
            all_tables.append((label, tno, rows))
            heads.append(f"표{tno}[{' | '.join(c for c in rows[0] if c)[:60] or '머리줄 비었음'}]")
            data_rows = rows[1:]
            filled = [c for r in data_rows for c in r if c]
            if data_rows and not filled:
                issues.append(f"「{label}」 표{tno} 은 머리줄만 있고 칸이 모두 비었다 — 쓰지 않은 양식 표면 지우고, 쓸 표면 채운다.")
            elif data_rows:
                empty = sum(1 for r in data_rows for c in r[1:] if not c)
                if empty and empty >= max(2, len(data_rows)):
                    issues.append(f"「{label}」 표{tno} 에 빈 칸이 {empty}개 있다.")
            if len(rows) >= 2 and rows[0] and sum(1 for c in rows[0] if _value_cell_head(c)) >= max(2, len(rows[0]) - 1):
                issues.append(f"「{label}」 표{tno} 은 첫 줄이 값으로 시작한다(머리줄 없음): 「{' | '.join(rows[0])[:50]}」.")
            ncol = max(len(r) for r in rows)
            if ncol >= 3 and len(data_rows) >= 2:
                for a in range(ncol):
                    for b in range(a + 1, ncol):
                        if all(len(r) > b and r[a] and r[a] == r[b] for r in data_rows):
                            issues.append(f"「{label}」 표{tno} 의 「{rows[0][a] if a < len(rows[0]) else a + 1}」 열과 "
                                          f"「{rows[0][b] if b < len(rows[0]) else b + 1}」 열이 모든 줄에서 같은 글이다.")
                            break
                    else:
                        continue
                    break
            # 첫 열 이름이 여러 행에 되풀이 — 담당자가 이름마다 한 행(월별 합계 등)을 바랐는지는 27B 가 요청을 보고 판단한다(11-23 16차:
            # 앞 요청에서 활동 행으로 채운 표를 「월마다 한 행으로 합계」 요청에서 요약 글만 붙이고 그대로 두었다)
            firsts = [r[0].strip() for r in data_rows if r and r[0].strip()]
            dup = {k: firsts.count(k) for k in dict.fromkeys(firsts) if firsts.count(k) >= 2}
            if len(dup) >= 2:
                issues.append(f"「{label}」 표{tno} 첫 열에 같은 이름이 여러 행이다(" + ", ".join(f"{k} {n}행" for k, n in list(dup.items())[:5])
                              + ") — 담당자 요청이 이름마다 한 행(합계)이면 aggregate_facts 묶음대로 한 행씩 합쳐 고치고, 활동마다 한 행이 맞으면 그대로 둔다.")
            # 빈·「확인 필요」 칸이 남은 열 — 장부로 묶어 채울 수 있는지 보인다(11-23 17차: 성과지표 실적 칸을 빈 채로 두고
            # finish, 다음 요청에서는 「문서에 없다」 며 물었다 — 결과 보고마다 지표 실적이 적혀 있었다)
            if ledger and data_rows and len(rows[0]) >= 2:
                gap = gap_cols(rows)
                if gap:
                    try:
                        more = ledger([r[0] for r in data_rows if r], [rows[0][j] for j in gap], rows[0][0])
                    except Exception:
                        more = ""
                    if more:
                        issues.append(f"「{label}」 표{tno} 의 {', '.join('「' + rows[0][j] + '」' for j in gap[:3])} 열에 빈·「확인 필요」 칸이 있다 —" + more)
            # 한 행의 서로 다른 수 열에 같은 수(목표 10 · 실적 10) — 한쪽 값을 다른 열에 옮겨 적었을 수 있다(11-23 18차 단계별: 협약 목표 10건을
            # 실적에도 적어 달성률 100%, 문서의 실적은 9건). 우연히 같을 수도 있어 후보로만
            same = []
            for r in data_rows:
                nums_ = [(j, c.strip()) for j, c in enumerate(r) if j > 0 and re.fullmatch(r"[\d,]+(?:\.\d+)?\s*[가-힣]{0,2}", c.strip() or "x")]
                for a_ in range(len(nums_)):
                    for b_ in range(a_ + 1, len(nums_)):
                        if re.sub(r"\D", "", nums_[a_][1]) == re.sub(r"\D", "", nums_[b_][1]) and rows[0][nums_[a_][0]:nums_[a_][0] + 1] != rows[0][nums_[b_][0]:nums_[b_][0] + 1]:
                            same.append(f"{r[0][:14]}: {rows[0][nums_[a_][0]] if nums_[a_][0] < len(rows[0]) else ''}={nums_[a_][1]}·{rows[0][nums_[b_][0]] if nums_[b_][0] < len(rows[0]) else ''}={nums_[b_][1]}")
            # 자료 표에도 같은 수가 나란히 든 값(기준값 15.0 · 1차년도 15.0)은 옮겨 적은 것이 아니다(12-30 v4 1231 요청 33)
            same = [x for x in same if not _src_repeats(src_join_, x.rsplit("=", 1)[-1])]
            if same and len(same) < len(data_rows):
                issues.append(f"「{label}」 표{tno} 한 행의 다른 열에 같은 수가 있다({'; '.join(same[:3])}) — 한쪽 값(목표 등)을 다른 열에 옮겨 적었는지 근거와 대 본다.")
            if known and data_rows:
                odd = unknown_names(rows, known)
                if odd:
                    issues.append(f"「{label}」 표{tno} 에 모은 기록·근거 문서에 없는 이름이 있다: " + ", ".join(f"「{x[:24]}」" for x in odd[:5])
                                  + " — 문서에 있는 활동이면 그 이름으로 고치고, 지어낸 행이면 지운다(빈 달을 채우려 만든 행은 두지 않는다).")
            # 열 머리가 셈 단위를 밝힌 열(「참여 인원(명)」)인데 칸에 사람 갈래 글이 섞였다 — 24차 A 짧게: 「학생 33」「담당 교원 2」
            mixed_ = mixed_unit_cells(rows)
            if mixed_:
                h_, cells_ = mixed_
                issues.append(f"「{label}」 표{tno} 의 「{h_[:16]}」 열은 수만 적는 열인데 글이 섞인 칸이 있다(「{cells_[0]}」 등 {len(cells_)}칸) — "
                              "수만 남기고, 「학생」「교원」 같은 구분이 필요하면 내용 열이나 본문에 적는다.")
            blank_ = [i + 1 for i, r in enumerate(rows) if i > 0 and r and not any(c.strip() for c in r)]
            if blank_ and len(rows) - 1 > len(blank_):
                # 다 빈 행 — 넣을 값(예: 3일차 일정)이 빠졌거나 남은 견본 행이다(12-03 시나리오 D: 추진 경과 표 3일차가 빠지고 빈 행이 남음)
                issues.append(f"「{label}」 표{tno} 에 다 빈 행이 {len(blank_)}개다({', '.join(str(x) for x in blank_[:4])}행) — 근거에 넣을 값이 남았으면 그 행에 채우고, "
                              "없으면 hwp_table_edit delete_rows 로 지운다.")
            nl_ = nameless_rows(rows)
            if nl_:
                issues.append(f"「{label}」 표{tno} 에 행 이름(첫 칸)이 빈 행이 {len(nl_)}개다(「{nl_[0]}」 등) — 무엇의 값인지 알 수 없다. "
                              "근거의 이름(세목·과제·지표 이름)을 첫 칸에 넣는다(hwp_table_edit set_cells start: [행, 1]).")
            tw_ = twin_columns(rows)
            if tw_ and src_join_:
                ci_ = [j for j, h in enumerate(rows[0]) if h in (tw_[0], tw_[1])]
                pairs_ = [(r[ci_[0]].strip(), r[ci_[1]].strip()) for r in data_rows if len(ci_) == 2 and len(r) > max(ci_)
                          and r[ci_[0]].strip() and r[ci_[0]].strip() == r[ci_[1]].strip()]
                if pairs_ and all(_src_repeats(src_join_, v) for v, _w in pairs_):
                    tw_ = None
            if tw_:
                issues.append(f"「{label}」 표{tno} 의 「{tw_[0][:12]}」 열과 「{tw_[1][:12]}」 열에 같은 수가 든 행이 {tw_[2]}개다 — "
                              "한 값을 두 열에 넣었는지 본다. 그 열 값이 근거에 없으면 「확인 필요」 로 바꾼다(hwp_table_edit set_cells).")
            at_: list = []
            sc_ = scattered_counts(rows, texts, at_) if texts else []
            if sc_:
                # 문서 합으로 바꿀 바로 부를 인자를 붙인다 — 34차 B 한번에: 후보를 두 번 보고도 목표 8 을 달성치에 둔 채 마쳤다(문서 합 6)
                fix_ = "; ".join(json.dumps({"table": tno, "op": "set_cells", "start": [r_, c_], "values": [[str(t_)]]}, ensure_ascii=False)
                                 for r_, c_, t_ in at_[:3])
                issues.append(f"「{label}」 표{tno}: " + "; ".join(sc_[:3]) + " — 문서 하나의 수만 옮긴 것인지, 목표 같은 다른 값을 옮긴 것인지 본다. "
                              "여러 문서의 합이 실적이면 그 칸을 문서 합으로 바꾼다: hwp_table_edit " + fix_
                              + " (비율 열이 있으면 함께 다시 셈). 합이 아니라고 보면 collect_facts {items: [지표 이름 항목, 실적 항목]} 로 모은 뒤 "
                              "aggregate_facts 로 확인한다.")
            # 번호 칸(학번·사번·연락처·코드 등)은 쉼표를 넣는 수가 아니다 — 12-04 A 40차: 이 안내를 따라 학번이 「2,400,000」 이 됐다
            raw_ = [c for r in data_rows for j_, c in enumerate(r) if j_ and re.fullmatch(r"\d{5,}", c.strip())
                    and not re.search(r"번호|학번|사번|코드|연락처|전화|휴대|우편|계좌|등록|아이디|ID|No|연도|년도", r[j_ - 1] + (rows[0][j_] if j_ < len(rows[0]) else ""), re.I)]
            if raw_ and not any(re.search(r"\d{1,3}(?:,\d{3})+", c) for r in rows for c in r):
                issues.append(f"「{label}」 표{tno} 에 쉼표 없는 큰 수가 있다(「{raw_[0]}」 등 {len(raw_)}칸) — 금액·인원 같은 값이면 「1,234,000」 처럼 자리 쉼표를 넣는다.")
            gc_ = form_guide_cells(rows)
            if gc_:
                guide_t_.append((tno, gc_, len(rows)))
                for rr_, cc_, _h, _o in gc_:
                    tab_cells_[(tno, rr_, cc_)] = rows[rr_ - 1][cc_ - 1]
            guide_ = [(ri_ + 1, ci_ + 1, c) for ri_, r in enumerate(rows) for ci_, c in enumerate(r) if _FORM_HINT.search(c)]
            if guide_:
                # 양식의 예시·기재 안내 문구가 칸에 남음 — 「팀번호 기재 후 팀명 기재 ex) 우리사이팀 코드온」 처럼 안내 뒤에 값만 덧붙였다(12-03 27차 E).
                # 자리(행·열)를 함께 — 34차 E: 안내가 묻는 팀명(코드온)을 넣으려다 다른 칸(프로젝트명)에 넣고 되돌렸다
                gr_, gc_, gt_ = guide_[0]
                issues.append(f"「{label}」 표{tno} {gr_}행 {gc_}열 칸에 양식 안내 문구가 남았다: 「{gt_[:50]}」 — 안내가 묻는 값을 자료에서 찾아 "
                              f"그 칸을 값만으로 통째로 바꾼다: hwp_table_edit {{table: {tno}, op: set_cells, start: [{gr_}, {gc_}], values: [[값]]}} "
                              "(자료에 없으면 「확인 필요」).")
            for r in data_rows:
                for c in r:
                    if _PH.search(c):
                        issues.append(f"「{label}」 표{tno} 칸에 「{_PH.search(c).group(0)}」 이 남았다: 「{c[:40]}」.")
                        break
        for p in paras:
            if _PH.search(p):
                issues.append(f"「{label}」 본문에 「{_PH.search(p).group(0)}」 이 남았다: 「{p[:50]}」.")
            h = _HAN.search(p)
            if h:
                issues.append(f"「{label}」 본문에 한자·외국 글자 「{h.group(0)}」 가 섞였다: 「{p[max(0, h.start() - 15):h.end() + 15]}」.")
        raw_spec_ = raw_spec_lines(paras)
        if raw_spec_:
            # 도식 꼴 글이 그림이 되지 않고 본문에 남음 — 빠진 도식을 채워 달라는 요청에도 그대로 둔 채 새 도식만 넣었다(12-27 v4 1227 요청 30, 남은 줄 24)
            spec_issues.append(f"「{label}」 본문에 그림이 되지 않은 도식 꼴 글이 {len(raw_spec_)}줄 남았다(「{raw_spec_[0][:30]}」 등) — 그 줄과 아래 「- 」 항목으로 "
                          f"hwp_diagram {{spec, at: {{field: 절}}}} 을 넣고, 남은 글은 hwp_replace items 로 지운다(replace 를 빼면 지움).")
        for cm_ in cumulative_mismatches(paras)[:2]:
            # 누적 값과 연차 값이 어긋남 — 근거 자료에서 연차 값과 누적 값을 다시 찾아 둘 중 틀린 쪽을 고친다
            spec_issues.append(f"「{label}」 {cm_} — 자료에서 연차 값과 누적 값을 다시 찾아 틀린 쪽을 고친다(hwp_replace).")
        dbl_ = doubled_endings(paras)
        if dbl_:
            spec_issues.append(f"「{label}」 본문에 끝말이 겹친 낱말이 있다: " + ", ".join(f"「{x}」" for x in dbl_[:3]) + " — 겹친 글자를 지운다(hwp_replace).")
        guide_p_ = form_guide_lines(paras)
        if guide_p_:
            # 양식의 작성요령 글(「…등을 작성」「…구체적으로 기술」)이 채운 뒤에도 남음 — 사람이 쓴 완성본에는 없다(12-27 v4 1227 t20~t40)
            form_issues.append(f"「{label}」 본문에 양식 작성요령 글이 {len(guide_p_)}곳 남았다(「{guide_p_[0][:60]}」 등) — 제출 문서에는 남기지 않는다. "
                               "그 글을 hwp_replace {items: [{find: 「작성요령 글」}]} 로 지우고(replace 를 빼면 지움), 그 자리에 쓸 내용이 비었으면 자료로 채운다.")
        for tno_, gc_, nr_ in guide_t_:
            r_, c_, h_, one_ = gc_[0]
            mix_ = [(rr_, cc_, gp_) for rr_, cc_, _h, _o in gc_ for gp_ in [guide_prefix(tab_cells_.get((tno_, rr_, cc_), ""))] if gp_]
            if mix_:
                rr_, cc_, gp_ = mix_[0]
                form_issues.append(f"「{label}」 표{tno_} {rr_}행 {cc_}열 칸에 양식 작성요령 글 뒤에 내용이 이어 붙었다" + (f"(같은 꼴 {len(mix_)}칸)" if len(mix_) > 1 else "")
                                   + " — 작성요령 줄만 지운다(내용은 둔다): hwp_replace " + json.dumps({"items": [{"find": gp_[:120]}]}, ensure_ascii=False)
                                   + " (replace 를 빼면 지움, 칸마다 같은 꼴로).")
                if len(mix_) == len(gc_):
                    continue
            fix_ = (f"작성요령만 담은 표면 hwp_table_edit {{table: {tno_}, op: delete_table}} 로 표를 지우고, " if nr_ == 1
                    else f"표 아래 작성요령 줄이면 hwp_table_edit {{table: {tno_}, op: delete_rows, row: {r_}}} 로 그 행을 지우고, " if one_ else "")
            form_issues.append(f"「{label}」 표{tno_} {r_}행 {c_}열 칸에 양식 작성요령 글이 남았다(「{h_[:60]}」" + (f" 등 {len(gc_)}칸" if len(gc_) > 1 else "") + ") — "
                               + fix_ + f"내용 칸이면 hwp_table_edit {{table: {tno_}, op: set_cells, start: [{r_}, {c_}], values: [[그 칸에 쓸 내용]]}} 로 "
                               "안내 글을 내용으로 통째로 바꾼다(자료에 없으면 「확인 필요」).")
        gap_ = item_number_gaps(paras)
        if gap_:
            pt_, a_, b_ = gap_[0]
            num_issues.append(f"「{label}」 번호 항목이 {a_}) 다음 {b_}) 로 건너뛰었다(「{pt_[:30]}」 뒤" + (f", 같은 꼴 {len(gap_)}곳" if len(gap_) > 1 else "")
                          + ") — 빠진 항목을 자료로 채우거나, 뺀 것이 맞으면 뒤 번호를 당겨 고친다(hwp_replace).")
        sg_ = sub_item_gaps(paras)
        if sg_:
            pt_, a_, b_ = sg_[0]
            num_issues.append(f"「{label}」 하위 항목이 {a_}) 다음 {b_}) 로 건너뛰었다(「{pt_[:30]}」 뒤" + (f", 같은 꼴 {len(sg_)}곳" if len(sg_) > 1 else "")
                               + ") — 빠진 항목을 자료로 채우거나, 뺀 것이 맞으면 뒤 글자를 당겨 고친다(hwp_replace).")
        mx_ = mixed_first_marker(paras)
        if mx_:
            num_issues.append(f"「{label}」 첫 항목만 「(1)」 이고 다음은 「2)」 로 번호 꼴이 섞였다(「{mx_[0][:30]}」" + (f", 같은 꼴 {len(mx_)}곳" if len(mx_) > 1 else "")
                              + ") — 같은 층이면 「(1)」 을 「1)」 로 고친다(hwp_replace).")
        rep_ = item_number_repeats(paras)
        if rep_:
            pt_, a_, b_ = rep_[0]
            num_issues.append(f"「{label}」 번호 항목이 {a_}) 다음 다시 {b_}) 로 돌아갔다(「{pt_[:30]}」 뒤" + (f", 같은 꼴 {len(rep_)}곳" if len(rep_) > 1 else "")
                               + ") — 고쳐 쓴 글을 기존 글 앞에 덧붙여 같은 번호·같은 내용이 둘이 된 것이면 옛 항목을 지우고(hwp_replace 로 옛 문단 글을 빈 글로 바꿈) "
                               "남길 내용만 하나의 번호 차례로 다시 맞춘다.")
        bad_sub_ = skipped_sub_items(paras)
        if bad_sub_:
            issues.append(f"「{label}」 의 「{bad_sub_[0][0][:20]}」 아래 하위 항목이 「{bad_sub_[0][1]})」 부터 시작한다(「가)」 가 없다) — 번호를 「가)」 부터 다시 매긴다.")
        nums = [int(m.group(1)) for m in (_ITEM.match(p) for p in paras) if m]
        if nums and nums[0] != 1:
            issues.append(f"「{label}」 의 번호 항목이 {nums[0]}) 부터 시작한다(1) 이 없다).")
        m1 = re.match(r"절:(\d{1,2})\.", name)
        if (only and not (m1 and int(m1.group(1)) in only)) or (scope_ is not None and label not in scope_):
            issues = [x for x in issues if not x.startswith(f"「{label}」")]
            form_issues = [x for x in form_issues if not x.startswith(f"「{label}」")]
            num_issues = [x for x in num_issues if not x.startswith(f"「{label}」")]
        if name != "머리":
            outline.append(f"- {label}: 문단 {len(paras)}개" + (", " + ", ".join(heads) if heads else ", 표 없음"))
        elif heads:
            outline.append("- (표지·요약): " + ", ".join(heads))
    gone_ = missing_past_lines(sec_paras, past, " ".join([*(p for ps in sec_paras.values() for p in ps),
                                                         *(" | ".join(r) for _l, _n, rows_ in all_tables for r in rows_)]))
    if only:
        gone_ = [x for x in gone_ if (m_ := re.match(r"「(\d{1,2})\.", x)) and int(m_.group(1)) in only]
    if scope_ is not None:
        gone_ = [x for x in gone_ if any(x.startswith(f"「{lab}") for lab in scope_)]
    issues = issues + gone_ + stale_heading_names(sec_paras, all_tables, only or scope_)
    # 학과 수 엇갈림은 앞에 — 다른 절의 빈칸 후보에 밀려 MAX_ISSUES 에서 잘렸다(1227 요청 9~11 작업본에 대 봄)
    issues = whole_count_conflicts(sec_paras, all_tables, only or scope_) + issues
    issues = label_value_mismatches(all_tables, texts) + orphan_rates(all_tables) + issues
    issues = total_mismatches(all_tables, recs, start) + issues      # 표끼리 어긋난 합은 앞에 — 뒤로 밀려 MAX_ISSUES 에 잘리지 않게
    issues = twin_header_tables(all_tables) + issues                 # 같은 표 둘(양식 표가 자리표시째 남음)은 맨 앞에
    if only:
        spec_issues = [x for x in spec_issues if (m_ := re.match(r"「(\d{1,2})\.", x)) and int(m_.group(1)) in only] or spec_issues[:0]
    if scope_ is not None:
        # 이번 요청에서 바뀌지 않은 절의 도식 꼴 글은 뺀 뒤에 줄인다 — 줄인 「그 밖에 N절」 줄만 범위 거르기를 비켜 남았다(12-30 v4 1231 요청 38)
        spec_issues = [x for x in spec_issues if not x.startswith("「") or any(x.startswith(f"「{lab}」") for lab in scope_)]
    if len(spec_issues) > 4:
        spec_issues = spec_issues[:4] + ["그 밖에 " + str(len(spec_issues) - 4) + "절에도 그림이 되지 않은 도식 꼴 글이 남았다: "
                                         + ", ".join(x.split("」", 1)[0] + "」" for x in spec_issues[4:10]) + " — 위와 같이 고친다."]
    if len(form_issues) > 2:                                         # 다른 후보를 밀어내지 않게 둘만 자세히, 나머지는 절 이름만
        rest_ = list(dict.fromkeys(x.split("」", 1)[0] + "」" for x in form_issues[2:]))
        form_issues = form_issues[:2] + ["그 밖에 " + ", ".join(rest_[:6]) + (" 외" if len(rest_) > 6 else "")
                                         + " 에도 양식 작성요령 글이 남았다 — 위와 같이 지우거나 내용으로 바꾼다."]
    issues = form_issues + money_unit_mix(sec_paras, all_tables, only or scope_) + issues   # 작성요령 잔재·금액 단위 섞임은 확실한 결함 쪽 — 표 합 후보에 밀려 잘리지 않게
    issues = cut_titles(sec_paras, all_tables, src_join_)[:2] + unbacked_glosses(sec_paras, all_tables, texts) + issues          # 잘린 번호 이름도 확실한 결함 — 표 합 후보에 밀려 잘리지 않게(요청 41·42 에 대 보니 12번째 뒤였다)
    us_ = unit_slot_tables(all_tables)
    if only:
        us_ = [x for x in us_ if (m_ := re.match(r"「(\d{1,2})\.", x)) and int(m_.group(1)) in only]
    others_ = [lab for lab in sec_paras if scope_ is not None and lab not in scope_]
    def drop_(x: str) -> bool:
        """이번 요청이 안 바꾼 절 이름을 단 후보 — 첫머리 「절」, 또는 짚은 표(「표N(「절」)」)가 모두 그런 절의 것."""
        if any(x.startswith(f"「{lab}」") for lab in others_):
            return True
        labs = re.findall(r"표\d+\(「([^」]+)」\)", x)
        return bool(labs) and scope_ is not None and all(lab not in scope_ for lab in labs)
    us_ = [x for x in us_ if not drop_(x)]
    if len(us_) > 3:                                                 # 다른 후보를 밀어내지 않게 셋만 자세히
        us_ = us_[:3] + ["그 밖에 " + ", ".join(x.split(" 에 값", 1)[0] for x in us_[3:9]) + " 에도 단위만 든 빈 값 칸이 남았다 — 위와 같이 채운다."]
    body_ = "\n".join([*(p for ps in sec_paras.values() for p in ps), *(c for _l, _n, rows_ in all_tables for r in rows_ for c in r)])
    sir_ = [x for x in sample_item_rows(all_tables, texts) if not drop_(x)]
    issues = short_source_tables(all_tables, texts) + sir_ + unused_source_tables(body_, texts, request) + us_ + issues          # 자료보다 행이 크게 모자란 표 — 「이미 채워져 있었음」 으로 넘어가지 않게(v4 1230 요청 5)
    if scope_ is not None:                                         # 이번 요청이 안 바꾼 절 이름을 단 후보는 뺀다 — 이름 없는 후보는 둔다
        issues = [x for x in issues if not drop_(x)]
        spec_issues = [x for x in spec_issues if not drop_(x)]
    in_ = (lambda lab: scope_ is None or lab in scope_)              # noqa: E731
    wr_ = work_remarks([*(p for lab, ps in sec_paras.items() if in_(lab) for p in ps),
                        *(c for lab, _n, rows_ in all_tables if in_(lab) for r in rows_ for c in r)])
    if wr_:
        issues = [f"작업 메모가 문서에 들어갔다(「{wr_[0][:60]}」" + (f" 외 {len(wr_) - 1}곳" if len(wr_) > 1 else "")
                  + ") — 자료·칸을 두고 한 말은 담당자에게 남길 말이지 사업 내용이 아니다. 그 문단·상자를 지우고(hwp_replace 로 빈 글, 상자면 "
                  "hwp_table_edit op: delete_table 또는 칸을 비움), 비어 있던 값은 칸에 「확인 필요」 로 두고 finish 의 남은 일에 적는다."] + issues
    issues = num_issues[:4] + issues                               # 번호 건너뜀·되풀이 — 작성요령 묶음(「그 밖에 … 작성요령 글이 남았다」)에 섞이지 않게 따로
    issues = spec_issues[:5] + issues                                # 그림이 안 된 도식 꼴 글은 확실한 결함 — 표 합 후보에 밀려 잘리지 않게 맨 앞에
    issues = list(dict.fromkeys(issues))[:MAX_ISSUES]
    # 후보·안내를 문서 글보다 앞에 — 도구 결과 한도에 긴 문서 글이 먼저 차 후보가 잘리던 일(40차 A 한번에: 「취업 연계 52 → 문서 합 31」 후보를 못 봄)
    head = ("마치기 전에 이번에 쓴 절을 다시 읽는다(나머지 절은 제목만)." if only
            else "마치기 전에 작업본을 처음부터 다시 읽는다(문제 후보는 이번 요청에서 바뀐 절 것만)." if scope_ is not None
            else "마치기 전에 작업본을 처음부터 다시 읽는다.")
    return (head
            + ("\n\n코드가 본 문제 후보(참고 — 실제 문제인지는 직접 읽고 판단한다):\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(issues, 1))
               if issues else "\n\n코드가 본 문제 후보: 없음")
            + "\n\n담당자가 이 문서를 받았을 때 문제가 될 것을 찾는다 — 요청한 값이 빠지거나 다르게 들어간 곳, 요청한 꼴(한 행에 무엇을 적을지)과 다른 표, 다른 절에 들어간 글·표, "
              "남은 빈 표·빈칸·「확인 필요」, 어색하거나 틀린 글, 앞뒤가 맞지 않는 수치, 머리줄 없는 표, "
              "자료에 없는 장면·원인·생각·다짐을 지어낸 문장과 「뜻깊은 시간」 같은 교훈·상투 마무리(자료 사실로 바꾸거나 뺀다). 고칠 것은 도구로 고친 뒤 finish 하고, "
              "담당자에게 값을 받아야 하는 것만 finish 글에 적는다. 문제가 없으면 그대로 finish 한다. "
              "아래 문서 글이 중간에 끊겼으면 hwp_review {section: 절 이름} 으로 그 절을 읽는다."
            + "\n\n절별 모습:\n" + "\n".join([o_ for o_ in outline if any(o_.startswith(f"- {lab}:") for lab in named_)] if named_ else outline)
            + ("\n\n짚은 절의 글:\n\n" + _named_text(sec_paras, all_tables, named_) if named_
               else ("\n\n이번에 쓴 절의 글:\n\n" if only else "\n\n지금 문서 전체:\n\n") + full_text(data, only)))


def _named_text(sec_paras: dict, all_tables: list, labels: set) -> str:
    """짚은 절들의 글 — 문단과 그 절 표(「| 칸 | 칸 |」)를 절 차례대로."""
    out = []
    for lab, ps in sec_paras.items():
        if lab not in labels:
            continue
        out.append(f"## {lab}")
        out.extend(ps)
        for l_, no_, rows_ in all_tables:
            if l_ == lab:
                out.append(f"[표{no_}]")
                out.extend("| " + " | ".join(r) + " |" for r in rows_)
    return "\n".join(out)
