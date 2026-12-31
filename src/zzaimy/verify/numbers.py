"""수치 대조 검증기(브리프 5.3).

생성 초안의 모든 수치는 인출된 근거에 존재해야 한다. 결정론적으로 판정하며
LLM 판단을 쓰지 않는다. 이 모듈은 Writer 학습 데이터 정제기와 공유된다
(model-plan §2 — 학습과 서빙이 같은 기준으로 수치를 판정).

한국어 행정문서는 같은 값을 "60,000,000원 / 6천만 원 / 60백만 원"처럼
여러 표기로 쓴다. 표면형 비교만 하면 가짜 위반이 폭주하므로, 표면형과
함께 단위를 환산한 정준값(canonical value)으로도 대조한다.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from dataclasses import dataclass, field
from decimal import Decimal

# 천단위 콤마 허용, 소수 허용. 예: 1,234 / 4.2 / 120
_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
# 목록 마커("1. ", "2) ")는 구조 숫자 — 수치가 아니다
_LIST_MARKER = re.compile(r"(?:^|\n)\s*\d+[.)]\s")

# 숫자 + 한국어 단위 토큰. "3억", "5천만", "60백만", "2,500만" 등
_UNIT_VALUE = {
    "조": 10**12, "억": 10**8,
    "천만": 10**7, "백만": 10**6, "십만": 10**5, "만": 10**4,
    "천": 10**3, "백": 10**2, "십": 10,
}
_NUM_UNIT = re.compile(
    r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(조|억|천만|백만|십만|만|천|백|십)?"
)


def extract_numbers(text: str) -> set[str]:
    """텍스트에서 수치를 정규형(콤마 제거)으로 추출한다."""
    cleaned = _LIST_MARKER.sub("\n", _defuse(text))
    return {m.group().replace(",", "") for m in _NUMBER.finditer(cleaned)}


def _fmt(value: Decimal) -> str:
    """정준값 문자열 — 정수는 정수로, 소수는 뒤 0 제거. int() 를 거치지 않는다 — 아주 긴 수(4300 자리 넘음)에서 ValueError 로
    관문이 멈췄다(12-28 보안 검토)."""
    if value == value.to_integral_value():
        t = format(value, "f")
        return t.rstrip("0").rstrip(".") if "." in t else t
    return format(value.normalize(), "f")


# 아주 긴 숫자 덩이(30자 넘게 이어진 숫자·쉼표·점) — 어떤 값과도 맞을 수 없는 꾸민 값. 초안 쪽은 가리고(mask_unsupported), 근거 쪽은
# 읽기 전에 빈칸으로 바꾼다(_defuse) — 근거에 2만 자리 수가 들어 int()·셈이 멈추던 것(12-28 보안 검토)
_HUGE_NUM = re.compile(r"\d[\d,.]{30,}")


# 찾은 근거 글의 문서·조각 번호(「(문서 55299)」「조각 1~5 / 전체 5」「조각 3 의 2째 줄」) — 값이 아니다. 같은 길이의 「#」 로 바꿔 수 후보에서
# 뺀다(자리는 그대로). 단위 선언이 든 검색 결과 덩이에서 문서 번호가 55,299백만원 근거 금액이 됐다(12-29 v4 1230 요청 4 점검)
_DOC_REF = re.compile(r"\(문서[ \t]*\d+\)|조각[ \t]*\d+[ \t]*~[ \t]*\d+[ \t]*/[ \t]*전체[ \t]*\d+|조각[ \t]*\d+[ \t]*의[ \t]*\d+째")


def _blank_digits(m: re.Match) -> str:
    return re.sub(r"\d", "#", m.group(0))


def _defuse(text):
    """근거 글 하나에서 아주 긴 숫자 덩이를 지우고 문서·조각 번호를 수 후보에서 뺀다(담당자 글 Given 표시는 그대로). 없으면 같은 객체 그대로."""
    if not text:
        return text
    huge, ref = _HUGE_NUM.search(text), _DOC_REF.search(text)
    if not huge and not ref:
        return text
    out = _HUGE_NUM.sub(" ", text) if huge else text
    out = _DOC_REF.sub(_blank_digits, out) if ref else out
    return Given(out) if isinstance(text, Given) else out


def _defuse_all(evidence_texts) -> list:
    return [_defuse(e) for e in (evidence_texts or [])]


def canonical_values(text: str) -> set[str]:
    """단위를 환산한 정준값 집합. '3억 5천만'처럼 이어지는 단위는 합산한다."""
    cleaned = _LIST_MARKER.sub("\n", _defuse(text))
    out: set[str] = set()
    matches = list(_NUM_UNIT.finditer(cleaned))
    i = 0
    while i < len(matches):
        m = matches[i]
        num = Decimal(m.group(1).replace(",", ""))
        unit = m.group(2)
        value = num * _UNIT_VALUE.get(unit or "", 1)
        out.add(_fmt(num))  # 표면 숫자 자체도 정준 집합에 (콤마 제거형)
        last_unit_rank = _UNIT_VALUE.get(unit or "", 0)
        j = i + 1
        # 바로 뒤에 더 작은 단위가 이어지면 합성 값 ("3억 5천만" = 3.5e8)
        while unit and j < len(matches):
            nm = matches[j]
            gap = cleaned[matches[j - 1].end():nm.start()]
            n_unit = nm.group(2)
            n_rank = _UNIT_VALUE.get(n_unit or "", 0)
            n_num = Decimal(nm.group(1).replace(",", ""))
            if (
                gap.strip() == "" and n_unit
                and 0 < n_rank < last_unit_rank
            ):
                value += n_num * n_rank
                out.add(_fmt(n_num))
                last_unit_rank = n_rank
                j += 1
            elif gap.strip() == "" and not n_unit and n_num == n_num.to_integral_value() and 0 < n_num < last_unit_rank:
                # 단위 뒤의 맨숫자 — 「1만 1799명」 = 11,799, 「3억 2500만」의 끝자리처럼 남은 자리. 합산하지 않으면 같은 수를 근거 없음으로 띄운다
                value += n_num
                out.add(_fmt(n_num))
                j += 1
                break
            else:
                break
        if unit:
            out.add(_fmt(value))
        i = j if j > i + 1 else i + 1
    return out


# 같은 값의 단위 바꿈 — 「500(백만원)」 처럼 숫자 바로 뒤 괄호의 금액 단위, 표·문단의 「(단위: 백만원)」 선언.
# 그 단위로 환산한 값도 같은 값으로 본다(5억 = 500,000,000원 = 500백만원 = 500(백만원), 단위가 백만원인 표의 500).
_MONEY_UNIT = {"원": 1, "천원": 10**3, "만원": 10**4, "백만원": 10**6, "천만원": 10**7, "억원": 10**8}
_UNIT_ALT = r"천만\s?원|백만\s?원|천\s?원|만\s?원|억\s?원|원"     # 「백만 원」 처럼 띄어 쓴 단위도(10-30 「(단위 : 백만 원, %)」 표)
_DECLARED = re.compile(r"단위\s*[:：]?\s*(" + _UNIT_ALT + r")")
_PAREN_UNIT = re.compile(r"\s*[(（]\s*(?:단위\s*[:：]?\s*)?(" + _UNIT_ALT + r")\s*[)）]")


@lru_cache(maxsize=8)
def _text_memo_by_content(text: str) -> dict:
    return {}


_TEXT_MEMO_SAME: dict = {}                             # id(글) → (글, 기억) — 같은 글 객체는 내용 비교 없이


def _text_memo(text: str) -> dict:
    """글 하나에 딸린 기억(줄바꿈 자리·줄 모양·표 머리줄) — memo 를 따로 넘기지 않은 부름도 같은 글이면 이것을 함께 쓴다.
    숫자마다 그 줄을 처음부터 다시 훑으면 숫자가 수천 개인 긴 줄 하나에서 일이 줄 길이 × 숫자 수로 커졌다(12-28 보안 검토 8차).
    글 내용이 열쇠라 같은 글이면 결과도 같다. 같은 내용의 다른 글 객체로 부르면 lru_cache 가 부를 때마다 글 전체를 견줘(숫자마다
    글 길이) 둘째 부름부터 제곱이 됐다(12-29, test_long_line_cost_grows_linearly 가 흔들린 까닭) — 객체가 같으면 먼저 그것으로."""
    hit = _TEXT_MEMO_SAME.get(id(text))
    if hit is not None and hit[0] is text:
        return hit[1]
    memo = _text_memo_by_content(text)
    if len(_TEXT_MEMO_SAME) >= 8:
        _TEXT_MEMO_SAME.pop(next(iter(_TEXT_MEMO_SAME)))
    _TEXT_MEMO_SAME[id(text)] = (text, memo)           # 글을 함께 쥐어 id 가 다른 글에 다시 쓰이지 않게
    return memo


def _line_shape(text: str, pos: int, memo: dict | None = None) -> tuple[int, int, int, bool, bool, list[int]]:
    """pos 가 든 줄의 (시작, 끝, 첫 글자 자리, 앞 「|」 줄인가, 「 | 」 가 둘 이상인가, 「|」 자리들) — 줄마다 한 번만 셈한다."""
    if memo is None:
        memo = _text_memo(text)
    ls, le = _line_bounds(text, pos, memo)
    info = memo.get(("shape", ls))
    if info is None:
        line = text[ls:le]
        body = line.lstrip()
        info = memo[("shape", ls)] = (le, ls + len(line) - len(body), body.startswith("|"), line.count(" | ") >= 2,
                                      [ls + i for i, ch in enumerate(line) if ch == "|"])
    return (ls,) + info


def _piped_before(text: str, pos: int, memo: dict | None = None) -> bool:
    """text[줄 시작:pos].lstrip().startswith("|") 와 같은 판정 — 줄의 첫 글자가 「|」 이고 pos 앞에 있는가. 줄을 자르지 않는다."""
    _ls, _le, first, lead, _many, _bars = _line_shape(text, pos, memo)
    return lead and first < pos


_DOC_HEAD_LINE = re.compile(r"(?m)^《[^\n》]{0,200}》[ \t]*\(문서[ \t]*[\d#]+\)")     # 찾은 근거 글의 문서 머리 줄(줄 시작)


def _decl_at(text: str, pos: int, memo: dict | None = None, keep_won: bool = False) -> int | None:
    """그 숫자에 걸리는 단위 선언 — 같은 덩이(빈 줄로 나뉜 문단·표) 안에서 그 숫자와 가장 가까운 선언 하나(표 위·아래 어느 쪽이든).
    보안: 글 어딘가의 선언을 모두 곱해 보면, 선언을 여러 개 넣는 것만으로 아무 숫자나 근거 값과 맞출 수 있다."""
    import bisect
    if memo is None:
        memo = _text_memo(text)
    bl = memo.get("bl")
    if bl is None:
        # 덩이 경계 — 빈 줄, 그리고 찾은 근거 글의 문서 머리 줄(「《제목》 (문서 N)」, 검색 결과 항목마다). 한 검색 결과에 이어 붙은 다른 문서의
        # 단위 선언(메모 「단위 백만원」)이 옆 문서 표의 수에 걸리지 않게(12-29 v4 1230 요청 4 점검)
        # 머리 줄 자체도 한 덩이 — 제목 속 번호(「Ⅳ 3.」)가 아래 메모의 선언으로 금액이 되지 않게
        heads = set()
        for m_ in _DOC_HEAD_LINE.finditer(text):
            if m_.start() > 0:
                heads.add(m_.start() - 1)                   # 머리 줄 앞 줄바꿈
            e_ = text.find("\n", m_.end())
            if e_ >= 0:
                heads.add(e_)
        bl = memo["bl"] = sorted({m_.start() for m_ in re.finditer(r"(?=\n\n)", text)} | heads)
    k = bisect.bisect_left(bl, pos - 1)               # rfind(…, 0, pos) — 끝이 pos 안에 드는 마지막 자리
    a = bl[k - 1] if k else -1
    start = 0 if a < 0 else a
    decls = memo.get(("d", start))
    if decls is None:
        kb = bisect.bisect_left(bl, pos)
        end = bl[kb] if kb < len(bl) else len(text)
        decls = memo[("d", start)] = [(d.start(), d.group(1)) for d in _DECLARED.finditer(text, start, end)]
        # 같은 덩이의 숫자마다 덩이 전체를 다시 훑던 것(12-10 관문 칸마다 수 초)
    best, gap = None, None
    for d_at, d_unit in decls:
        g = abs(d_at - pos)
        if gap is None or g < gap:
            best, gap = _MONEY_UNIT[re.sub(r"\s", "", d_unit)], g
    if keep_won:
        return best                                    # 「원」 선언(1)과 선언 없음(None)을 가른다 — 표 칸 금액 단위 정하기(_bare_cells)
    return best if best and best > 1 else None


def _col_unit(text: str, pos: int, bare: bool = False, memo: dict | None = None) -> int | None:
    """표 칸 숫자의 열 머리 단위 — 같은 표(이어진 「|」 줄)의 첫 줄에서 같은 열 머리 칸이 「금액(천원)」 처럼 금액 단위를 품으면 그 배수.
    선언과 달리 그 열 하나에만 걸린다(다른 열·다른 표의 숫자에 번지지 않게)."""
    # 같은 글의 숫자마다 줄 자리·줄 모양·「|」 수를 다시 세던 것 — 줄바꿈 없는 20만 자 작업본 글에서 숫자 4천 개 × 줄 전체(12-10)
    import bisect
    if memo is None:
        memo = _text_memo(text)
    ls, _le, _first, lead, many, bars = _line_shape(text, pos, memo)
    before = bisect.bisect_left(bars, pos)
    lead = bool(lead)
    # 앞 「|」 없이 칸을 「 | 」 로 이은 줄(엑셀·한글 표를 읽은 근거 글 「2026.04.07 | 홍보비 | 450000」)도 표 줄이다 — bare 는 근거 쪽만
    if not lead and not (bare and many):
        return None

    def _row(t: str) -> bool:
        return t.lstrip().startswith("|") if lead else t.count(" | ") >= 2
    col = before - (1 if lead else 0)
    key = ("h", ls, lead)
    head = memo.get(key)
    if head is None:
        head = ls
        while head > 0:                                   # 표의 첫 줄(머리줄)까지 거슬러
            if ("h", head, lead) in memo and head != ls:
                head = memo[("h", head, lead)]            # 윗줄의 머리줄을 이미 찾았다 — 표의 행마다 맨 위까지 다시 거스르던 것
                break
            prev = text.rfind("\n", 0, head - 1) + 1
            if not _row(text[prev:head - 1]):
                break
            head = prev
        memo[key] = head
    if head == ls:
        return None                                       # 이 줄이 머리줄이면 단위를 매기지 않는다
    he = text.find("\n", head)
    hl = text[head:len(text) if he < 0 else he].strip()
    cells = (hl.strip("|") if lead else hl).split("|")
    if col < 0 or col >= len(cells):
        return None
    m = re.search(r"[(（]\s*(?:단위\s*[:：]?\s*)?(" + _UNIT_ALT + r")\s*[)）]|단위\s*[:：]?\s*(" + _UNIT_ALT + r")", cells[col])
    if not m:
        return None
    # 「금액(원)」 열도 금액이다(배수 1) — 집행 내역 엑셀의 「지출액(원)」 열 값이 금액으로 읽히지 않아 천원 표의 값과 맞추지 못했다(11-23 묶음 B)
    return _MONEY_UNIT[re.sub(r"\s", "", m.group(1) or m.group(2))]


_WON_AFTER = re.compile(r"\s*원")
_COUNTER_AFTER = re.compile(r"\s*(명|건|개|회|곳|%|퍼센트|년|월|일|시간|학점|과목|팀|기관|대|점|차|기|위|배|쪽|㎡|m)")


def _money_value(text: str, m: re.Match, draft: bool = False, memo: dict | None = None, decl: bool = True) -> str | None:
    """금액으로 읽히는 숫자의 원 단위 값 — 뒤에 「원」, 바로 뒤 괄호 금액 단위, 또는 덩이 안 단위 선언이 있을 때만."""
    num = Decimal(m.group(1).replace(",", "")) * _UNIT_VALUE.get(m.group(2) or "", 1)
    if _WON_AFTER.match(text, m.end()):
        return _fmt(num)
    pm = _PAREN_UNIT.match(text, m.end())
    if pm:
        return _fmt(num * _MONEY_UNIT[re.sub(r"\s", "", pm.group(1))])
    # 단위 선언으로 금액이 되는 것은 표 칸의 숫자만, 뒤에 셈 단위(명·건·%·개…)가 붙지 않은 것만 — 문장 속 아무 숫자나
    # 선언 하나로 금액이 되어 근거의 금액과 맞춰지지 않게(보안)
    if not m.group(2) and not _COUNTER_AFTER.match(text, m.end()):
        piped = _piped_before(text, m.start(), memo)      # 숫자마다 줄을 자르지 않는다(12-28 보안 검토 8차)
        if piped or not draft:
            cu = _col_unit(text, m.start(), bare=not draft, memo=memo)     # 열 머리 「금액(천원)」 — 11-17 예산 표 10배 오기를 놓치던 것
            if cu:
                return _fmt(num * cu)
        if decl and (not draft or piped):   # 근거 쪽은 믿는 글이라 문단 선언도
            d = _decl_at(text, m.start(), memo)
            if d:
                return _fmt(num * d)
    return None


def _year_cell(src: str, m) -> bool:
    """m 이 표 칸 하나를 다 차지한(또는 칸 첫 문단인) 쉼표 없는 1990~2040 네 자리 수인가."""
    g = m.group(1)
    if not (len(g) == 4 and g.isdigit() and 1990 <= int(g) <= 2040):
        return False
    a = src.rfind("|", max(0, m.start(1) - 40), m.start(1))
    if a < 0 or src[a + 1:m.start(1)].strip():
        return False
    rest = src[m.end(1):m.end(1) + 40]
    return re.match(r"[ \t]*(?:\||$|\n| / )", rest) is not None


def scaled_values(text: str) -> set[str]:
    """근거 글의 금액 값(원 단위) — 단위 바꿈 비교는 금액끼리만 한다."""
    text = _defuse(text or "")
    cleaned = _LIST_MARKER.sub("\n", text)
    out: set[str] = set()
    memo: dict = {}
    # 표 수 칸은 _bare_cells 의 칸 판정(열 머리 → 머리줄 → 캡션 → 덩이 선언, 금액 칸인가)을 그대로 쓴다 — 애매하거나 금액이 아닌 칸을
    # 가장 가까운 선언(_decl_at)으로 금액이 되게 읽으면 그 길로 부풀린 값이 근거 금액이 되었다(12-28 보안 검토 4차)
    # 판정이 없는 표 줄의 수(글 칸 속 수·쉼표 없는 연도꼴)는 덩이 선언(_decl_at)으로 금액이 되지 않는다 — 원·괄호 단위·열 머리 단위만
    judged = {at: (unit, money) for _v, unit, money, at in _bare_cells(text)}
    for m in _NUM_UNIT.finditer(cleaned):
        j = judged.get(m.start(1))
        if j is not None and not m.group(2):
            unit, money = j
            if money and isinstance(unit, int) and unit >= 1:
                out.add(_fmt(Decimal(m.group(1).replace(",", "")) * unit))
            continue
        # 표 줄인가는 줄마다 한 번만 판정한다 — 숫자마다 줄 전체를 다시 잘라 세면 숫자 수천 개인 긴 줄에서 줄 길이 × 숫자 수(12-28 보안 검토 8차)
        _ls, _le, _first, lead_, many_, _bars = _line_shape(cleaned, m.start(), memo)
        in_table = lead_ or many_
        if in_table and not m.group(2) and _year_cell(cleaned, m):
            continue                                   # 표의 쉼표 없는 연도꼴 맨 수 칸(「2026」)은 _bare_cells 처럼 연도 — 열 머리 단위로 금액이 되지 않는다(보안 검토 32 남은 틈)
        v = _money_value(cleaned, m, memo=memo, decl=not in_table)
        if v:
            out.add(v)
    # 코드가 더한 집계 줄(「◇ 집계 홍보비 · 지출액: a+b=9,800,000」)의 큰 합계는 금액으로도 본다 — 기록 값에 「원」 이 없으면(엑셀 열 값)
    # 합계도 「원」 없이 남아, 천원 단위 표의 「9,800」 을 근거와 맞추지 못했다(11-23 묶음 B). 만 이상만(사람 수·건수와 섞이지 않게)
    for ln in cleaned.splitlines():
        if ln.startswith("◇ 집계"):
            for m in re.finditer(r"[=:]\s*(\d{1,3}(?:,\d{3})+|\d{5,})(?![\d.,/])", ln):
                v = Decimal(m.group(1).replace(",", ""))
                if v >= 10000:
                    out.add(_fmt(v))
    # 이어 적은 금액(「1억 2천만 원」「3억 3,750만 원」)은 덩이를 합한 값도 — 끝 덩이만 「원」 을 달고 있어 앞 덩이(1억)를 잃었다(11-17)
    for m in re.finditer(r"(?:" + _BIG + r"\s?)+(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)?\s?원", cleaned):
        v = _amount_value(m.group(0).replace("원", ""))
        if v is not None and v == int(v):
            out.add(_fmt(Decimal(int(v))))
    return out


def _allowed(evidence_texts: list[str]) -> tuple[set[str], set[str], set[str]]:
    surface: set[str] = set()
    canon: set[str] = set()
    money: set[str] = set()
    for ev in evidence_texts:
        s_, c_, m_ = _allowed_one(str(ev or ""))
        surface |= s_
        canon |= c_
        money |= m_
    return surface, canon, money


@lru_cache(maxsize=64)
def _allowed_one(ev: str) -> tuple[frozenset, frozenset, frozenset]:
    """근거 글 하나의 값 집합 — 같은 근거 글(작업본 글·찾은 근거)을 칸 값마다 관문에 다시 대는 일(hwp_fill 값 여럿·표 칸)이 잦아
    글마다 한 번만 셈한다. 숫자 글자만 담아 가볍다."""
    return frozenset(extract_numbers(ev)), frozenset(canonical_values(ev)), frozenset(scaled_values(ev))


_MONEY_HEAD = re.compile(r"예산|금액|사업비|집행|소요|비용|재원|투자|단가|경비|[(（]\s*(?:단위\s*[:：]?\s*)?(?:" + _UNIT_ALT + r")\s*[)）]")
_NOT_MONEY_HEAD = re.compile(r"[(（]\s*(?:명|건|회|개|곳|점|팀|개사|%)\s*[)）]|%|비율|비중|번호|인원|건수|횟수|(?<![가-힣])수(?![가-힣])|[가-힣][가-힣](?<![교우])수(?![가-힣])|(?<=[가-힣])[률율](?![가-힣])|순위|연번|NO\.?|No\.?")
_CELL_UNIT = re.compile(r"[(（]\s*(?:단위\s*[:：]?\s*)?(" + _UNIT_ALT + r")\s*[)）]|단위\s*[:：]?\s*(" + _UNIT_ALT + r")")
_PLAIN_CELL = re.compile(r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)")   # 칸 글은 strip 한 뒤 맞춘다(소수·쉼표 수 모두)
_SEP_ROW = re.compile(r"[\s\-:|]+")                            # 마크다운 구분 줄(strip 한 줄 전체)
_NUMERIC_CELL = re.compile(r"[\d.,%\s\-]*")                    # 수·기호만 든 칸(행 이름이 아니다)
_CELL_MAX = 200                                                # 이보다 긴 칸은 수 칸·행 이름으로 보지 않는다(검사 시간 상한)


@lru_cache(maxsize=64)
def _declared_one(ev: str) -> frozenset:
    """근거 글 하나의 단위 선언(「단위 백만원」「(단위: 천원)」)의 배수 — 표 줄 안의 것(열 머리 「총교육비(A)(단위: 원)」「소요예산(천원)」)은
    그 열에만 걸리므로 넣지 않는다. 줄마다 한 번만 본다."""
    out = set()
    for line in ev.split("\n"):
        if "단위" not in line or line.lstrip().startswith("|") or line.count(" | ") >= 2:
            continue
        out |= {_MONEY_UNIT[re.sub(r"\s", "", m.group(1))] for m in _DECLARED.finditer(line)}
    return frozenset(out)


def _cells(line: str) -> list[tuple[int, str]]:
    """표 줄의 칸 (줄 안 시작 자리, 글) — 앞 「|」 로 시작하는 줄과 「 | 」 로만 이은 줄 둘 다."""
    out, at = [], 0
    parts = line.split("|")
    # 「 | 주관부서 | … | 50,000」 처럼 「 | 」 로 시작하는 줄은 첫 칸이 빈 칸(세로로 합친 이름 칸 아래)이다 — 마크다운 앞 「|」 로 보고
    # 첫 칸을 버리면 행이 한 칸 짧아져 50,000 이 「소요예산 (천원)」 아닌 앞 열로 읽혔다(12-28 v4 1229 요청 27)
    lead = line.lstrip().startswith("|") and not line.startswith(" | ")
    for k, part in enumerate(parts):
        if not (lead and k == 0):
            out.append((at, part))
        at += len(part) + 1
    if lead and out and not out[-1][1].strip():
        out.pop()
    return out


# 칸 단위 후보가 서로 달라 정할 수 없는 칸은 후보 배수의 frozenset 으로 남긴다 — 금액으로 받지는 않지만(_bare_money), 단위 틀림 대조
# (_bare_units_map)에는 후보 모두로 읽은 값을 남겨 어느 후보와도 다른 단위로 쓴 금액은 가린다(12-28 보안 검토 4차)
def _ambiguous(unit) -> bool:
    return isinstance(unit, frozenset)


# 자리표시 글 — 칸이 비었다는 뜻이라 그 열이 글 열인 근거가 못 된다(12-28 보안 검토 15)
_PLACEHOLDER = re.compile(r"[-–—·○xX/\s]*|미정|별도|해당\s*없음|없음|추후(?:\s*결정)?|협의|예정|비예산|미해당|N/?A|n/?a|무|기타")
# 합계 행 첫 칸 — 머리로 올리지 않는다. 괄호 속·기호·번호를 걷은 이름이 합계 말로 시작하거나 끝나면(「[합계]」「합계(A)」「1. 소계」
# 「사업비 합계」). 「계」 「합」 「총」 한 글자는 그 글자만 남을 때만(「설계」「체계」 는 아니다). 같은 이름의 다른 정규식(_TOTAL_ROW, 열 합계용)과
# 겹치지 않게 이름을 따로 둔다(12-28 보안 검토 16: 이름이 겹쳐 뒤 정의가 이 판정을 덮고 있었다)
_TOTAL_WORD = re.compile(r"^(?:총\s*)?(?:합\s*계|소\s*계|누\s*계|총\s*계|총\s*합)|(?:합\s*계|소\s*계|누\s*계|총\s*계)$|^(?:계|합|총)$")
# 분명한 머리 칸 — 표 머리에만 오는 이름(행 이름 열의 머리)
_HEAD_NAME = re.compile(r"(?:구\s*분|항\s*목|비\s*목|세부\s*프로그램\s*명?|프로그램\s*명|사업\s*명|과제\s*명|단위\s*과제|영\s*역)")


def _total_row(r: list) -> bool:
    """행 첫 글 칸이 합계·소계 말인가 — 괄호 속(「(A)」)·기호·번호(「1.」「①」)를 걷고 본다."""
    # 첫 단위 이름표 칸 앞의 모든 글 칸을 본다 — 첫 칸이 「-」「1」 같은 기호·번호여도 합계 말을 놓치지 않게(검토 18).
    # 괄호 속을 걷은 꼴(「합계(A)」)과 괄호 글자만 걷은 꼴(「[합계]」「(소계)」) 둘 다 본다(검토 17)
    # 단위 이름표 칸도 앞에 글 칸이 없으면 본다 — 첫 칸 「합계(천원)」 은 합계 행, 「구분 | 합계(천원)」 의 합계 열 머리는 아님(검토 19)
    text_before = False
    for _o, c0 in r:
        c0 = c0[:_CELL_MAX]
        label = _unit_label(c0)
        if label and text_before:
            break
        for c in (re.sub(r"[(（\[【<〈][^)）\]】>〉]{0,12}[)）\]】>〉]", " ", c0), c0):
            c = re.sub(r"[^가-힣]+", " ", c).strip()
            if c and _TOTAL_WORD.search(c):
                return True
        if label:
            break
        text_before = text_before or bool(re.search(r"[가-힣A-Za-z]", c0))
    return False


# 표 번호만 있는 줄 — 「표2」「<표 3>」「[표 4]」
_TABLE_NO_LINE = re.compile(r"[<〈\[(（]?[ \t]{0,3}표[ \t]{0,3}\d{1,3}[ \t]{0,3}[>〉\])）]?")   # 앞뒤 공백은 strip 으로 — 긴 줄에서 되돌이 없게


def _note_cols(cells: list, width: int, text_cols: set, count_cols: set, text_ok: bool = True) -> None:
    """폭이 꽉 찬 행의 열 근거 — 맨 수 칸·수량 칸(「30명」「약 30명」「10~20명」「(30명)」「20%」)은 셈 열(밀어 읽기를 막는 근거),
    그 밖의 칸은 글 열(밀어 읽기를 여는 근거). 글 열은 실제 수 값이 든 자료 행(text_ok)에서만, 자리표시 글(「미정」「별도」「-」)은 빼고 —
    머리 후보로 모았다 버린 행은 막는 근거로만 쓴다(12-28 보안 검토 15). 집합은 그 자리에서 고친다(미룬 판정이 같은 집합을 본다)."""
    if not width or width != len(cells):
        return
    for k_, (_o, c_) in enumerate(cells):
        if not c_:
            continue
        if _NUMERIC_CELL.fullmatch(c_) or any(_num_kind(c_, x_) in ("count", "pct") for x_ in _NUM_UNIT.finditer(c_)):
            count_cols.add(k_)
        elif text_ok and not _PLACEHOLDER.fullmatch(c_):
            text_cols.add(k_)


def _hangul_left(c: str, cut: list) -> int:
    """칸 글에서 cut (시작, 끝) 자리들을 뺀 나머지 한글 글자 수 — 이름 글이 함께 있는가."""
    keep, at = [], 0
    for a_, b_ in sorted(cut):
        keep.append(c[at:a_])
        at = max(at, b_)
    keep.append(c[at:])
    return len(re.findall(r"[가-힣]", "".join(keep)))


def _value_cell(c: str) -> bool:
    """칸이 값을 담았는가 — 금액·셈·% 로 읽히는 수+단위(「약 30명」「총 5건」「3개」「5천원」「20%」「12(천원)」). 머리 이름 안의 연도·차년도·
    단계·인당 번호(「2026년 예산(천원)」「1차년도 금액(천원)」「1단계 세부 추진계획」「1인당 금액」)는 이름 글이 두 글자 넘게 함께 있을 때만
    값이 아니다(12-28 보안 검토 15)."""
    c = c[:_CELL_MAX]
    for x_ in _NUM_UNIT.finditer(c):
        if _num_kind(c, x_) not in ("money", "pct", "count"):
            continue
        cnt = _counter_at(c, x_.end())
        after = c[x_.end():x_.end() + 3]
        named = (not x_.group(2) and (cnt in _STRUCTURAL or re.match(r"[ \t]?(?:인|명)?당", after)
                                       or (cnt.startswith("년") and _YEAR_LIKE.match(x_.group(1)))))
        if named and _hangul_left(c, [(x_.start(), x_.end() + len(cnt) + (2 if after.lstrip().startswith("인당") else 0))]) >= 2:
            continue
        return True
    return False


def _unit_label(c: str) -> bool:
    """단위 이름표 칸인가 — 이름 글과 단위가 함께 있고(「소요예산 / (천원)」「예산(단위: 천원)」) 단위 바로 앞이 숫자가 아닌 칸.
    단위만 있는 칸(「(천원)」)·「12(천원)」 은 아니다."""
    um = _CELL_UNIT.search(c) or _DECLARED.search(c[:_CELL_MAX])
    if not um or re.search(r"\d[ \t]*$", c[:um.start()]):
        return False
    return _hangul_left(c.replace("단위", "  "), [(um.start(), um.end())]) >= 2


def _merge_judged(a: tuple, b: tuple) -> tuple:
    """두 머리로 읽은 칸 판정 (금액인가, 단위) 이 다르면 애매 — 금액으로 읽지 않고 단위는 후보 집합(fail-closed)."""
    if a == b:
        return a
    us: set = set()
    for u in (a[1], b[1]):
        if isinstance(u, frozenset):
            us |= u
        elif u is not None:
            us.add(u)
    return (False, frozenset(us) if us else None)


@lru_cache(maxsize=64)
def _bare_cells(ev: str) -> tuple:
    """근거 글 하나의 표 수 칸 — ((값, 칸 단위, 금액 칸인가, 글 안 자리), …). 칸 단위는 배수(int), 후보가 여럿이면 frozenset(애매), 없으면 None. 금액 칸으로 보는 것은 열 머리(표 위쪽 머리줄들의 같은 열 칸)나
    행 이름(줄 앞쪽 글 칸)이 금액 말(예산·금액·사업비·집행·소요·비용…)이나 금액 단위를 품고, 사람 수·건수·비율·번호 말(명·건·회·개·%·비율·
    …수·번호)을 품지 않은 칸만. 칸 단위는 열 머리의 금액 단위 → 머리줄의 단위 선언 → 표에 바로 붙은 캡션의 단위 선언 → 같은 덩이(빈 줄로 나뉜 글)의 가장 가까운 단위 선언(「원」 도) 순,
    같은 층의 선언끼리 다르면 후보 집합(애매 — 금액으로 읽지 않음), 없으면 None. 금액이 아니라고 본 칸(사람 수·비율 열·행)도 단위를 정해
    남긴다 — 금액으로 받지는 않고 단위 틀림 대조(_bare_units_map)와 근거 금액 값(scaled_values)이 같은 판정을 쓰게
    (근거 전체의 단위로 정하는 것은 _bare_money). 줄마다 한 번만 훑는다(글 길이에 선형)."""
    out: list = []
    src = _LIST_MARKER.sub("\n", _defuse(ev))
    memo: dict = {}
    pos = 0
    head_rows: list[list[tuple[int, str]]] = []
    in_table = False
    data_seen = False
    above: list[str] = []                              # 표에 바로 붙은 위 글 줄(캡션) 둘까지 — 빈 줄이 끼면 비운다
    cap_units: set = set()                             # 캡션의 단위 선언들
    hdr_units: set = set()                             # 머리줄 칸의 표 단위 선언들(「단위: 천원」)
    text_cols: set = set()                             # 이 표에서 폭이 꽉 찬 자료 행이 수 아닌 글을 담은 열(글 열인 근거)
    count_cols: set = set()                            # 폭이 꽉 찬 자료 행이 맨 수·수+단위를 담은 열(셈 열 근거 — 밀어 읽기 막음)
    pend_head: list = []                               # 자료 행 뒤에 온 수 없는 행들(다음 표 머리줄 후보)
    doubt = None                                       # 애매하게 올린 새 머리일 때 옛 (머리줄, 머리 단위) — 두 머리 판정이 다르면 금액 아님
    pending: list = []                                 # 짧은 행 끝 수 칸 — (out 자리, 열, 그 표의 text_cols, 민 판정) 표를 다 읽은 뒤 정한다
    widths: set = set()                                # 이 표 자료 행들의 칸 수
    carried = None                                     # 표 번호 줄(「표2」)로 끊긴 표의 머리 상태 — 바로 다음 자료 행이 같은 폭이면 잇는다
    for line in src.split("\n"):
        ls, pos = pos, pos + len(line) + 1
        if not (line.lstrip().startswith("|") or line.count(" | ") >= 2):
            # 엑셀 한 시트를 쪽·조각으로 나눠 그리며 표 중간에 「표2」 같은 번호 줄만 끼는 일이 있다 — 그 뒤 행이 머리 없이 읽혀 「예산액」 열의
            # 228·164 가 금액이 아니게 되었다(12-28 v4 1229 요청 38). 번호 줄 하나만 낀 경우, 바로 다음 행이 머리 없는 자료 행이고 칸 수가
            # 앞 표 자료 행과 같을 때만 앞 표의 머리 상태를 잇는다(새 머리가 오면 새 표)
            # 머리 후보(pend_head)가 남아 있으면 새 표가 시작된 것일 수 있어 잇지 않는다(보안 검토 25). 줄은 strip 한 뒤 20 자 이하만
            ln_ = line.strip()
            if in_table and data_seen and not pend_head and len(ln_) <= 20 and _TABLE_NO_LINE.fullmatch(ln_):
                carried = (head_rows, hdr_units, cap_units, doubt, text_cols, count_cols, set(widths))
            elif line.strip():
                carried = None
            if pend_head:                              # 표가 끝났다 — 모아 둔 행은 이 표의 막는 근거로만
                w_ = max((len(r) for r in head_rows), default=0)
                for r in pend_head:
                    _note_cols(r, w_, text_cols, count_cols, text_ok=False)
                pend_head = []
            in_table, head_rows, data_seen, doubt = False, [], False, None
            above = (above + [line[:400]])[-2:] if line.strip() else []
            continue
        if _SEP_ROW.fullmatch(line.strip()):
            continue                                   # 마크다운 구분 줄
        cells = [(o_ + len(c_) - len(c_.lstrip()), c_.strip()) for o_, c_ in _cells(line)]
        nums = [(k, cm) for k, (_o, c) in enumerate(cells) if len(c) <= _CELL_MAX for cm in [_PLAIN_CELL.fullmatch(c)] if cm]
        # 칸 안 여러 문단은 「 / 」 로 이어 읽힌다(「9,000 / 상담창구· / 설명회 운영」). 첫 문단이 수 하나이고 연도꼴이 아니며 그 열 머리가
        # 금액·단위 머리(「소요예산 / (천원)」)인 칸만 값 칸으로 — 온 칸이 수인 칸과 따로, 그 열 머리가 있는 표 안에서만(보안 검토 32)
        # 머리는 지금 표 머리, 자료 행 뒤에 수 없는 행이 모였으면 그 행들(이어 붙은 다음 표 머리 후보 — 아래 pend_head 판정이 새 머리로 올린다)
        fp_ = [] if not in_table else _first_para_cells(cells, pend_head if data_seen and pend_head else head_rows)
        if fp_ and not nums:
            nums = fp_
            fp_ = []
        if not in_table:
            in_table = True
            text_cols = set()
            count_cols = set()
            pend_head = []
            doubt = None
            # 표에 바로 붙은 캡션(「<표 3> 산출 내역 (단위: 천원)」)의 단위 선언 — 그 표 전체의 단위 후보
            cap_units = {_MONEY_UNIT[re.sub(r"\s", "", dm.group(1))] for cap in above for dm in _DECLARED.finditer(cap)}
            hdr_units = set()
            above = []
            widths = set()
            if carried is not None and nums and len(cells) in carried[6]:
                head_rows, hdr_units, cap_units, doubt, text_cols, count_cols, widths = carried
                data_seen = True
            carried = None
        if not nums and data_seen:
            # 빈 줄 없이 이어 붙은 다음 표의 머리줄 — 엑셀 한 시트에 표 여럿(「추진일정」 표 바로 밑 「1단계 세부 추진계획 … 소요예산 / (천원)」,
            # 12-28 v4 1229 요청 26). 수 없는 행을 모으고, 값 칸(_value_cell)이 든 행이 오면 모은 것과 함께 이 표의 자료 행(막는 근거로만)
            w_ = max((len(r) for r in head_rows), default=0)
            if any(_value_cell(c) for _o, c in cells):
                for r in pend_head + [cells]:
                    _note_cols(r, w_, text_cols, count_cols, text_ok=False)
                pend_head = []
                continue
            pend_head.append(cells)
            if len(pend_head) > 4:
                _note_cols(pend_head.pop(0), w_, text_cols, count_cols, text_ok=False)
            continue
        if pend_head:
            # 수 행이 왔다 — 모은 행(값 칸 없음)이 새 머리인가. 단위 칸이 하나도 없으면 옛 머리 그대로(모은 행은 막는 근거로만).
            # 분명한 머리(이름 글+단위 이름표 칸이 있고 합계 행이 아님)면 새 머리로. 그 밖에 단위 칸이 있으면 애매 — 새 머리로 읽되
            # 옛 머리로도 읽어 둘이 다르면 금액으로 읽지 않는다(12-28 보안 검토 15: 애매하면 금액 아님)
            w_ = max((len(r) for r in head_rows), default=0)
            if any(_CELL_UNIT.search(c) or _DECLARED.search(c[:_CELL_MAX]) for r in pend_head for _o, c in r):
                labels = [k_ for r in pend_head for k_, (_o, c) in enumerate(r) if _unit_label(c)]
                clear = bool(labels) and not any(_total_row(r) for r in pend_head)
                if not any(_HEAD_NAME.fullmatch(c[:_CELL_MAX]) for r in pend_head for _o, c in r):
                    # 분명한 머리 칸(「구분」「세부프로그램명」)이 없으면 늘 애매 — 옛 문맥을 쌓아 모든 판정이 같을 때만 금액(12-28 보안 검토 18:
                    # 열마다 사람 수·단위 차이를 하나씩 찾던 조건은 매번 틈이 남고 쌓인 문맥을 훑는 셈도 늘었다)
                    clear = False
                # 애매한 머리는 앞 문맥들을 쌓는다 — 연달아 오면 앞의 분명한 머리를 덮어쓰지 않게, 모든 판정이 같을 때만 금액(검토 16).
                # 다섯째부터는 더 쌓지 않는다 — 넷을 넘었다는 표시만 남아 그 표의 금액 판정이 모두 닫힌다(셈이 늘지 않게)
                doubt = None if clear else ((doubt or []) + [(head_rows, hdr_units, cap_units)])[:5]
                # 새 표는 옛 표 위 캡션의 단위 선언을 물려받지 않는다 — 제 머리 단위만(애매하면 금액 아님 쪽으로)
                head_rows, text_cols, count_cols, hdr_units, cap_units = list(pend_head), set(), set(), set(), set()
                for r in pend_head:
                    for _o, c in r:
                        dm = _DECLARED.search(c[:_CELL_MAX])
                        if dm and not re.search(r"[(（]", c[:dm.start()][-3:]):
                            hdr_units.add(_MONEY_UNIT[re.sub(r"\s", "", dm.group(1))])
            else:
                for r in pend_head:
                    _note_cols(r, w_, text_cols, count_cols, text_ok=False)
            pend_head = []
        if not nums and not data_seen:
            for _o, c in cells:                        # 머리줄 칸의 「단위: 천원」(괄호 없는 선언) — 표 전체의 단위 후보(캡션보다 먼저)
                dm = _DECLARED.search(c[:_CELL_MAX])
                if dm and not re.search(r"[(（]", c[:dm.start()][-3:]):
                    hdr_units.add(_MONEY_UNIT[re.sub(r"\s", "", dm.group(1))])
            head_rows.append(cells)
            if len(head_rows) > 4:
                head_rows.pop(0)
            continue
        data_seen = True
        widths.add(len(cells))
        # 수 칸 — 쉼표 없는 연도꼴(2026·2023.3)만 연도로 빼고, 소수·쉼표 든 값은 모두 판정한다(근거 금액 값도 이 판정을 쓴다)
        nums = [(k, cm) for k, cm in nums if "," in cm.group(1) or not _YEAR_LIKE.match(cm.group(1))]
        # 행 이름 — 첫 글 칸 뒤 첫 수 칸의 왼쪽 글 칸 전부(여러 층 이름 「② 특성화 | 5. 교원 역량강화 | ② 교수법 강화」), 뒤쪽 비고 열은 빼고.
        # 그 칸들 모두에 사람 수·비율 말 거르기를 건다(12-28 보안 검토 5차)
        texts_ = [k for k, (_o, c) in enumerate(cells) if c and len(c) <= _CELL_MAX and not _NUMERIC_CELL.fullmatch(c)]
        first_num = next((k for k, _cm in nums if texts_ and k > texts_[0]), len(cells))
        names = [cells[k][1] for k in texts_ if k < first_num]
        row_name = " ".join(names)
        # 빈 칸을 빼고 그린 행 — 플랫폼 반입 글은 표를 빈 칸 없이 그려(render_table_text) 행이 머리줄보다 짧고 끝의 값이 앞 열로 당겨진다:
        # 「특성화 교원 … 특강 | 주관부서 | ·교수학습지원센터 | (빈) | 65,000」 이 「… | ·교수학습지원센터 | 65,000」 이 되어 65,000 이
        # 「소요예산 (천원)」 이 아니라 「추진 내용 및 방법」 열로 읽혀 천원이 붙지 않았다(12-28 v4 1229 요청 24). 머리줄보다 d 칸 짧은 행의
        # 끝쪽 수 칸 덩이는 제 자리 열 머리가 단위·금액·셈 말 없는 글 열일 때 오른쪽으로 d 칸 민 열의 머리도 함께 본다 — 민 열 머리가
        # 사람 수·비율이면 금액으로 읽지 않는다
        width = max((len(r) for r in head_rows), default=0)
        short = width - len(cells)
        _note_cols(cells, width, text_cols, count_cols, text_ok=bool(nums))
        tail = set()
        if short > 0:
            for k_ in range(len(cells) - 1, -1, -1):
                if not _NUMERIC_CELL.fullmatch(cells[k_][1] or "-"):
                    break
                tail.add(k_)
        for k, cm in nums + fp_:
            v = _fmt(Decimal(cm.group(1).replace(",", "")))
            head = " ".join(r[k][1] for r in head_rows if k < len(r))
            judged = _judge_cell(src, ls + cells[k][0], head, row_name, hdr_units, cap_units, memo)
            if doubt is not None:
                merged = judged if len(doubt) <= 4 else _merge_judged(judged, (False, None))
                for d_head, d_units, d_caps in doubt[-4:]:
                    merged = _merge_judged(merged, _judge_cell(src, ls + cells[k][0], " ".join(r[k][1] for r in d_head if k < len(r)),
                                                               row_name, d_units, d_caps, memo))
                # 애매한 머리 아래에서는 밀어 읽기를 하지 않는다 — 판정이 모두 같을 때만 그 판정, 아니면 금액 아님(검토 16)
                out.append((v, merged[1], merged[0], ls + cells[k][0]))
                continue
            if (k in tail and not (_CELL_UNIT.search(head) or _MONEY_HEAD.search(head) or _NOT_MONEY_HEAD.search(head))
                    and not _countable_head(src, head, memo)):
                # 제 자리 열 머리가 단위·금액·셈 말이 없고 셀 수 있는 이름도 아닌 열이면 민 열 머리로도 읽어 두되, 표를 다 읽고
                # 그 열이 글 열임이 보일 때만(폭이 꽉 찬 자료 행이 그 열에 글을 담음) 민 판정을 쓴다(12-28 보안 검토 11)
                shifted = _judge_cell(src, ls + cells[k][0], head + " " + " ".join(r[k + short][1] for r in head_rows if k + short < len(r)),
                                      row_name, hdr_units, cap_units, memo)
                if shifted != judged:
                    pending.append((len(out), k, text_cols, count_cols, shifted))
            out.append((v, judged[1], judged[0], ls + cells[k][0]))
    if pend_head:                                      # 글 끝 — 모아 둔 행은 마지막 표의 막는 근거로만
        w_ = max((len(r) for r in head_rows), default=0)
        for r in pend_head:
            _note_cols(r, w_, text_cols, count_cols, text_ok=False)
    for at, k, cols, ccols, (money_, unit_) in pending:
        if k in cols and k not in ccols:
            v, _u, _m, pos_ = out[at]
            out[at] = (v, unit_, money_, pos_)
    return tuple(out)


def _first_para_cells(cells: list, head_rows: list) -> list:
    """「첫 문단 / 나머지」 꼴 칸 가운데 첫 문단이 수 하나(연도꼴 아님)이고 같은 열 머리가 금액 말·금액 단위를 품은 칸 — [(열, 첫 문단 일치)]."""
    out = []
    for k, (_o, c) in enumerate(cells):
        if " / " not in c or len(c) > _CELL_MAX or _PLAIN_CELL.fullmatch(c):
            continue
        cm = _PLAIN_CELL.fullmatch(c.split(" / ", 1)[0])
        if not cm or ("," not in cm.group(1) and _YEAR_LIKE.match(cm.group(1))):
            continue
        head = " ".join(r[k][1] for r in head_rows if k < len(r))
        if _MONEY_HEAD.search(head) or _CELL_UNIT.search(head):
            out.append((k, cm))
    return out


def _countable_head(src: str, head: str, memo: dict) -> bool:
    """열 머리 낱말이 근거에서 셈 단위로 센 이름으로 쓰였는가(「참여 30명」 의 「참여」) — 그 열 값은 사람·건수일 수 있다."""
    words = [w for w in re.findall(r"[가-힣]{2,}", head)]
    for w in words:
        key = ("cnt_head", w)
        if key not in memo:
            hit = False
            for mm in re.finditer(re.escape(w) + r"[ \t]*[:：]?[ \t]*(\d[\d,.]*)[ \t]?", src):
                c = _counter_at(src, mm.end(1))
                if c and c not in _STRUCTURAL and not c.endswith("원") and c not in _MONEY_UNIT:
                    hit = True
                    break
            memo[key] = hit
        if memo[key]:
            return True
    return False


def _judge_cell(src: str, at: int, head: str, row_name: str, hdr_units: set, cap_units: set, memo: dict) -> tuple:
    """표 수 칸 하나의 (금액 칸인가, 칸 단위) — 열 머리 글·행 이름·표 단위 선언으로."""
    head_cu = {_MONEY_UNIT[re.sub(r"\s", "", x.group(1) or x.group(2))] for x in _CELL_UNIT.finditer(head)}
    if _NOT_MONEY_HEAD.search(head):
        money = False
    elif not _MONEY_HEAD.search(head):
        # 금액 말이 행 이름에서만 왔으면 행 이름도 사람 수·건수·비율 말이 없어야 한다(「예산 집행 건수」「사업비 집행률」)
        money = bool(_MONEY_HEAD.search(row_name)) and not _NOT_MONEY_HEAD.search(row_name)
    else:
        # 열 머리가 금액 말(「집행 실적」「소요」)이어도 금액 단위가 적혀 있지 않으면, 행 이름이 사람 수·건수·비율이면 금액이 아니다
        money = bool(head_cu) or not _NOT_MONEY_HEAD.search(row_name)
    # 칸 단위 — 열 머리 단위 → 머리줄 선언 → 표에 붙은 캡션 → 같은 덩이의 가장 가까운 선언. 같은 층의 선언끼리 다르면 애매(후보 집합)
    row_cu = {_MONEY_UNIT[re.sub(r"\s", "", x.group(1) or x.group(2))] for x in _CELL_UNIT.finditer(row_name)}
    unit = None
    for layer in (head_cu, row_cu, hdr_units, cap_units):
        if layer:
            unit = next(iter(layer)) if len(layer) == 1 else frozenset(layer)
            break
    if unit is None:
        unit = _decl_at(src, at, memo, keep_won=True)
    return money, unit


def _bare_money(evidence_texts: list[str]) -> frozenset:
    """근거 금액 표 칸(_bare_cells)의 단위 없는 정수를 금액(원)으로 읽은 값. 칸 단위가 정해지지 않은 칸(엑셀 표만 읽은 자료)은 근거 전체에
    적힌 단위 선언(「단위 …」)의 서로 다른 금액 단위가 딱 하나일 때만 그 단위로 — 둘 이상이면 어느 쪽인지 모르므로 금액으로 읽지 않는다.
    보안 검토(12-28): 다른 글의 단위를 모두 대 보면 「(천원)」 표의 8,000 을 백만원으로 읽어 천 배 부풀린 값이 맞게 되고, 사람 수·비율 칸도
    금액이 되었다."""
    texts = [str(ev or "") for ev in evidence_texts]
    every = frozenset().union(*(_declared_one(t) for t in texts)) if texts else frozenset()
    only = next(iter(every)) if len(every) == 1 else None
    out: set = set()
    for t in texts:
        for v, unit, money, _at in _bare_cells(t):
            if not money or _ambiguous(unit):
                continue                               # 금액 칸이 아니거나 칸 단위 후보가 서로 다르다 — 금액으로 읽지 않는다
            u = unit if unit is not None else only
            if u:
                if Decimal(v):
                    out.add(_fmt(Decimal(v) * u))
    return frozenset(out)


def _bare_read(evidence_texts: list[str]) -> frozenset:
    """근거 금액 표 칸의 (칸 수, 원 값) — 칸 단위가 하나로 정해진 칸만(_bare_money 규칙: 칸 단위, 없으면 근거 전체 선언이 하나일 때 그 단위).
    근거 전체 선언 여럿에서 온 후보 단위·애매한 칸은 큰 단위 금액의 근거로 쓰지 않는다(보안 검토 32)."""
    texts = [str(ev or "") for ev in evidence_texts]
    every = frozenset().union(*(_declared_one(t) for t in texts)) if texts else frozenset()
    only = next(iter(every)) if len(every) == 1 else None
    out = set()
    for t in texts:
        for v, unit, money, _at in _bare_cells(t):
            if not money or _ambiguous(unit):
                continue
            u = unit if unit is not None else only
            if u and Decimal(v):
                out.add((v, _fmt(Decimal(v) * u)))
    return frozenset(out)


def _bare_units_map(evidence_texts: list[str]) -> dict:
    """근거 표 수 칸의 수 → [금액 칸이 있나, 금액 칸 읽기(원 값들), 단위를 모르는 금액 칸이 있나, 금액 아닌 칸이 있나].
    금액 칸의 읽기(확정 단위, 애매하면 후보 단위 모두)만 단위 틀림을 풀 수 있다. 금액 아닌 칸(사람 수·비율)은 그 수를 금액으로
    쓰면 틀림이라는 신호로만 쓴다 — 금액에서 뺀 칸이 단위 대조를 풀어 받아들이게 되지 않게(12-28 보안 검토 5차)."""
    texts = [str(ev or "") for ev in evidence_texts]
    every = frozenset().union(*(_declared_one(t) for t in texts)) if texts else frozenset()
    only = next(iter(every)) if len(every) == 1 else None
    out: dict = {}
    for t in texts:
        for v, unit, money, _at in _bare_cells(t):
            e = out.setdefault(v, [False, set(), False, False])
            if not money:
                e[3] = True
                continue
            e[0] = True
            u = unit if unit is not None else only
            if u is None:
                if every:
                    # 칸 단위를 모르지만 근거에 단위 선언이 여럿 있으면 그 단위들로 읽은 값만 후보 — 「단위를 모르는 금액 칸」 하나로 어떤 배수든
                    # 풀리면 과제 예산 칸 「20」 으로 「20억」 이 통과했다(12-29 덩이 경계 점검). 선언이 하나도 없으면 예전대로(엑셀 표만 읽은 자료)
                    e[1] |= {_fmt(Decimal(v) * x) for x in every}
                else:
                    e[2] = True
                continue
            us = u if _ambiguous(u) else (u,)
            e[1] |= {_fmt(Decimal(v) * x) for x in us}
    return out


_SCALED_EV = re.compile(r"(?<![\d.,])(\d[\d,]*(?:\.\d+)?)[ \t]?(조|억|천만|백만|십만|만|천)(?![가-힣])")
_SCALED_MONEY_LINE = re.compile(r"예산|금액|사업비|비용|재원|투자|소요액|단가|경비|매출|(?<=[\d조억만천백십])[ \t]?원(?![가-힣])")
_SCALED_WON = re.compile(r"[ \t]?원(?:(?![가-힣])|(?=(?:으로|을|이|은|의|에|과|와|씩)(?![가-힣])))")


def _scaled_amounts(evidence_texts: list[str]) -> frozenset:
    """근거가 배율 낱말로 적은 금액의 값(「총 100억」 → 10000000000) — 배율 없는 맨수(「12,000」)는 넣지 않는다.
    금액으로 읽히는 것만: 바로 뒤가 「원」 이거나, 뒤에 셈 단위(명·개·건…)가 붙지 않고 같은 줄에 예산·금액·사업비 같은 돈 낱말이 있을 때
    (「방문객 100만 명」 은 넣지 않는다, 보안 검토 12-30)."""
    out = set()
    for e in evidence_texts or []:
        e = e or ""
        for m in _SCALED_EV.finditer(e):
            after_ = e[m.end():m.end() + 6].lstrip(" \t")
            if not _SCALED_WON.match(e, m.end()):
                if re.match(r"[가-힣A-Za-z%]", after_) or _OTHER_UNIT_AFTER.match(e, m.end()):
                    continue
                ln_ = e[e.rfind("\n", 0, m.start()) + 1:(e.find("\n", m.end()) + 1 or len(e) + 1) - 1]
                if not _SCALED_MONEY_LINE.search(ln_):
                    continue
            try:
                out.add(_fmt(Decimal(m.group(1).replace(",", "")) * _UNIT_VALUE.get(m.group(2), 1)))
            except Exception:
                continue
    return frozenset(out)


def _unit_mismatch(src: str, m: re.Match, bare_map: dict, money_ok, bare_ok, derived, canon=frozenset()) -> bool:
    """금액으로 쓴 수가 표면 숫자로만 근거와 맞고, 근거는 그 수의 금액 단위를 정해 두었는데 원으로 바꾼 값이 다른가 — 「소요예산은 12천원임」
    (근거 사업비 표 칸 12, 단위 백만원 = 12,000천원). 표면 숫자 12 가 맞아 통과했다(12-28 v4 1228 요청 23). 근거 쪽 칸 단위가 정해질 때만
    (_bare_cells 규칙), 애매하면 예전처럼 둔다. 근거의 다른 금액·셈한 값과 같으면 단위가 맞는 것이다."""
    v = _money_value(src, m, draft=True)
    if not v or v in money_ok or v in bare_ok:
        return False
    s = m.group(1).replace(",", "")
    scaled_ = _fmt(Decimal(s) * _UNIT_VALUE.get(m.group(2) or "", 1))
    if m.group(2) and scaled_ != s and scaled_ in canon:
        # 근거가 배율까지 같은 값(「총 100억」)을 적었다 — 다른 표의 맨수 「100」(금액 아닌 칸) 때문에 단위가 다르다고 보지 않는다
        # (12-30 v4 1232 요청 4: 메모 「5개년 예산(총 100억)」 이 있는데 「총 100억 원」 이 막혀 「확인 필요」)
        return False
    keys = {s, scaled_} - set(derived)
    if v in derived:
        return False
    entries = [bare_map[k] for k in keys if k in bare_map]
    if not entries:
        return False
    fv = _fmt(Decimal(v))
    if any(e[0] for e in entries):
        # 금액 칸 읽기만 틀림을 푼다 — 단위를 모르는 금액 칸이 있거나, 확정·후보 읽기 가운데 하나와 같으면 단위가 맞을 수 있다
        return not any(e[2] or fv in e[1] for e in entries)
    return True                                        # 금액 아닌 칸(사람 수·비율)에서만 온 수를 금액으로 썼다


# 수 뒤 라틴·기호·괄호 단위(「30 kg」「20(명)」「15㎡」) — 셈 쪽 단위로 본다(금액 괄호 단위는 _money_value 가 먼저 읽는다)
_OTHER_UNIT_AFTER = re.compile(r"[ \t]?(?:[A-Za-z㎡㎏㎞㎝㎜°℃]+(?![가-힣])|[(（][ \t]*[가-힣A-Za-z%]{1,3}[ \t]*[)）])")


_PCT_AFTER = re.compile(r"[ \t]{0,2}(?:[%％]|퍼센트)")


def _pct_after(text: str, end: int) -> bool:
    """수 뒤가 % 꼬리인가 — 「%」「％」「 %」「퍼센트」 를 한 곳에서(보안 검토 27: 곳마다 「%」 한 글자만 봐 「7％」「7 %」 가 작은 수 길로 빠졌다)."""
    return _PCT_AFTER.match(text, end) is not None


def _num_kind(t: str, mm: re.Match, memo: dict | None = None, draft: bool = False) -> str:
    """수 하나의 갈래 — money(원·금액 단위, 금액 열 머리 표 칸), pct(%), count(셈 단위·라틴·기호·괄호 단위), none(단위를 못 읽음).
    금액은 정확한 통화 단위(원·_MONEY_UNIT 열쇠)만 — 「…원」 으로 끝나는 다른 낱말(「연구원」「지원」)은 금액이 아니다."""
    end = mm.end()
    if not mm.group(2) and "\n" in t[mm.end(1):end]:
        end = mm.end(1)                                # 줄 끝 칸(「… | 27.83\n교육…」) — 다음 줄 첫 낱말을 단위로 읽지 않는다
    if _pct_after(t, end):
        return "pct"
    # 셈 단위를 먼저 — 「(단위: 천원)」 표의 「인원(명)」 열 칸 12 는 단위 선언으로 금액처럼 읽혀도 사람 수다
    c = _counter_at(t, end, memo) if memo is not None else _counter_at(t, end)
    if c:
        if c in ("%", "퍼센트", "％"):
            return "pct"                               # 열 머리 「(%)」 아래 칸
        return "money" if (c == "원" or c in _MONEY_UNIT) else "count"
    if _money_value(t, mm, draft=draft, memo=memo):
        return "money"
    if _COUNTER_AFTER.match(t, end) or _OTHER_UNIT_AFTER.match(t, end):
        return "count"
    return "none"


def _value_kinds(evidence_texts: list) -> dict:
    """근거 수의 갈래 — 값(맨 숫자, 큰 단위 곱한 값 둘 다) → {"money", "pct", "count", "none"} (_num_kind). 목록 머리 번호(「1. 」)는
    다른 추출기처럼 먼저 지운다. 글 길이에 선형(수마다 한 번)."""
    kinds: dict = {}
    for ev in evidence_texts:
        t = _LIST_MARKER.sub("\n", str(ev or ""))
        memo: dict = {}
        for mm in _NUM_UNIT.finditer(t):
            k = _num_kind(t, mm, memo)
            raw = Decimal(mm.group(1).replace(",", ""))
            for key in {_fmt(raw), _fmt(raw * _UNIT_VALUE.get(mm.group(2) or "", 1))}:
                kinds.setdefault(key, set()).add(k)
    return kinds


def _kind_mismatch(src: str, m: re.Match, kinds: dict, money_ok, bare_ok, derived) -> bool:
    """본문 수의 갈래(금액·%·셈)가 근거에서 그 값이 나오는 갈래 어디에도 없는가 — 근거 「참여 300명 내외」 하나로 본문 「교원 연수 300천원」 이,
    거꾸로 「예산 300천원」 하나로 「참여 300명」·「30명」 하나로 「30%」 가 통과하던 것(표면 숫자만 맞으면 받고, 금액·%는 맥락 대조도
    건너뛰며, 맥락 대조는 금액 자리를 모르고 지나갔다). 근거의 그 값 자리가 모두 단위가 읽히고 본문과 갈래가 다를 때만 막는다 —
    단위를 못 읽은 자리가 하나라도 있으면 예전처럼 둔다(애매하면 통과). 셈 단위끼리(명·건)는 맥락 대조가 본다."""
    d = _num_kind(src, m, draft=True)
    if d == "none":
        return False
    if d == "count":
        c = _counter_at(src, m.end())
        if c and c in _STRUCTURAL:
            return False                               # 구조 숫자(단계·차년도·월)는 갈래 대조 밖
    if d == "money":
        v = _money_value(src, m, draft=True)
        if v in money_ok or v in bare_ok or v in derived:
            return False
    raw = Decimal(m.group(1).replace(",", ""))
    keys = {_fmt(raw), _fmt(raw * _UNIT_VALUE.get(m.group(2) or "", 1))}
    if keys & set(derived):
        return False                                   # 셈한 값
    seen = set()
    for k in keys:
        seen |= kinds.get(k, set())
    if d == "count" and "money" in seen and "count" not in seen:
        # 근거에서 그 값이 금액으로 읽힌 자리가 있고 셈으로 읽힌 자리는 없으면, 단위를 못 읽은 자리가 섞여 있어도 셈 값(명·개)의 근거가
        # 아니다 — 「진로·취업 944 / … (백만원)」(못 읽음)·「944백만원」(금액) 만 있는데 「입학정원 | 명 | 944」 가 통과했다(12-29 v4 1230 요청 32).
        # % 는 그대로 둔다(표 「(%)」 머리 아래 못 읽은 칸이 % 근거인 일이 많다 — 넓히면 비목 비중 「25%」 가 잘못 막혔다)
        return True
    return bool(seen) and "none" not in seen and d not in seen


# 이어 적은 금액·쌓인 단위 — 「1억 2천만원」「8조 5,000억원」「3천억원」「2천5백만원」「1만 2천원」. 수 뒤 작은 단위(천·백·십)와 큰 단위(조·억·만)가
# 이어진 덩이를 한 값으로 읽는다. 작은 단위는 덩이 안에서 줄어드는 차례, 큰 단위도 줄어드는 차례여야 읽힌다(보안 검토 31·32)
_K_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
# 공백은 _NUM_UNIT 과 같게(\s*), 앞 경계는 진짜 수 이어짐만 막는다(「1,2억」 의 2·「3.5억」 의 5 는 앞 수의 일부)(보안 검토 33)
# 끝의 맨수(원 자리)까지 — 「133억 9,494만 2,513원」 을 「133억 9,494만」 덩이로만 읽어 원 값과 맞지 않았다(12-30 v4 1232 요청 9)
_K_AMOUNT = re.compile(r"(?<!\d)(?<!\d[.,])" + _K_NUM + r"\s*[천백십조억만](?:\s*(?:" + _K_NUM + r")?\s*[천백십조억만])*"
                       r"(?:[ \t]?(?:\d{1,3},\d{3}|\d{1,4})(?![\d,.])(?=[ \t]?원))?")
_K_TOK = re.compile(r"(" + _K_NUM + r")|([천백십])|([조억만])|(원)")
_K_SMALL = {"천": 1000, "백": 100, "십": 10}
_K_BIG = {"조": 10**12, "억": 10**8, "만": 10**4}
_COMP_WIN = 80
_CLOSED = "closed"


def _read_k_amount(t: str):
    """덩이 글 → (값 Decimal, 토큰 수) — 차례가 어긋나거나 단위 없는 수가 둘 이어지면 None(못 읽음)."""
    total, group, pend, last_s, last_b, n = Decimal(0), Decimal(0), None, 10**5, 10**13, 0
    for x in _K_TOK.finditer(t):
        num, sm, bg = x.group(1), x.group(2), x.group(3)
        if num:
            if pend is not None:
                return None
            pend, n = Decimal(num.replace(",", "")), n + 1
        elif sm:
            u = _K_SMALL[sm]
            if pend is None or u >= last_s:
                return None
            group, pend, last_s = group + pend * u, None, u
        elif bg:
            u = _K_BIG[bg]
            if u >= last_b:
                return None
            if pend is not None:
                group, pend = group + pend, None
            if not group:
                return None
            total, group, last_s, last_b = total + group * u, Decimal(0), 10**5, u
    if pend is not None:
        group += pend
    return total + group, n


def _compound_at(src: str, pos: int):
    """pos 의 수가 이어 적은 금액·쌓인 단위 덩이의 한 토큰이면 (값 정준 글, 금액인가) — 수 토큰 하나에 단위 하나뿐인 덩이(「8억」「5천만원」)는
    None(한 토큰 길). 덩이를 못 읽으면 _CLOSED(겉모양 맞춤으로 빠지지 않게 닫는다). 앞뒤 _COMP_WIN 글자 창만 본다(길이에 선형)."""
    lo = max(0, pos - _COMP_WIN)
    for c in _K_AMOUNT.finditer(src[lo:pos + _COMP_WIN]):
        a, b = lo + c.start(), lo + c.end()
        if not a <= pos < b:
            continue
        t = c.group(0)
        units = re.findall(r"[천백십조억만]", t)
        simple = len(re.findall(_K_NUM, t)) == 1 and (len(units) == 1 or "".join(units) in ("천만", "백만", "십만"))
        if simple:
            return None
        r = _read_k_amount(t)
        if r is None:
            return _CLOSED
        # 덩이 끝 자리 단위(「…9,494만」 이면 만) — 그 자리까지 반올림해 적은 금액을 받는 폭(_supported)
        tail_u = 1 if re.search(r"\d\s*$", t) else (_K_BIG.get(units[-1]) or _K_SMALL.get(units[-1]) or 1)
        if _WON_AFTER.match(src, b):
            return _fmt(r[0]), True, b, tail_u if r[1] >= 2 else 1
        # 금액인가는 _money_value 와 같은 규칙 — 덩이 바로 뒤 「원」, 또는 괄호 금액 단위(배수를 합계에 곱한다)(보안 검토 33)
        pm = _PAREN_UNIT.match(src, b)
        if pm:
            return _fmt(r[0] * _MONEY_UNIT[re.sub(r"\s", "", pm.group(1))]), True, b
        return _fmt(r[0]), False, b
    return None


_JO_PEOPLE = re.compile(r"\d\s*명|학생|팀|조원")
_JO_MONEY = re.compile(_MONEY_HEAD.pattern + r"|기금|출연|총액|지원|원")
_SENT_END = re.compile(r"[.!?。](?=\s|$)")


_JO_MEMO: dict = {}                                    # id(src) → (src, {줄 시작: 문장 끝 자리 목록}, {문장 시작: (사람 말, 금액 말)})


def _jo_grouping(src: str, m) -> bool:
    """「2조 편성」「2조씩」 이 금액 아닌 조 편성인가 — 그 줄의 그 문장 전체에 사람·팀 말(「30명」·학생·팀·조원)이 있고 금액 말
    (_MONEY_HEAD·기금·출연·총액·지원·원)이 없을 때만. 애매하면 금액(보안 검토 33). 줄의 문장 끝과 문장별 판정은 한 번만 셈한다(길이에 선형)."""
    import bisect
    if not re.match(r"\s*(?:편성|씩)", src[m.end():m.end() + 4]):
        return False
    memo = _JO_MEMO.get(id(src))
    if memo is None or memo[0] is not src:
        if len(_JO_MEMO) >= 8:
            _JO_MEMO.pop(next(iter(_JO_MEMO)))
        memo = _JO_MEMO[id(src)] = (src, {}, {})
    ls = src.rfind("\n", 0, m.start()) + 1
    le = src.find("\n", m.end())
    le = len(src) if le < 0 else le
    ends = memo[1].get(ls)
    if ends is None:
        ends = memo[1][ls] = [x.end() for x in _SENT_END.finditer(src, ls, le)]
    k = bisect.bisect_right(ends, m.start())
    a = ends[k - 1] if k else ls
    b = ends[k] if k < len(ends) else le
    got = memo[2].get(a)
    if got is None:
        w = src[a:b]
        got = memo[2][a] = (bool(_JO_PEOPLE.search(w)), bool(_JO_MONEY.search(w)))
    return got[0] and not got[1]


_JO_EV = re.compile(r"(?<![\d,.제])(\d+)[ \t]?조(?![ \t]?(?:\d|원|억|만|천))")


def _jo_values(evidence_texts) -> frozenset:
    """근거에서 금액 아닌 「조」(「2조 편성」「3개 조」 꼴, 뒤에 금액 단위·원 없음)로 쓴 수."""
    return frozenset(_fmt(Decimal(x.group(1))) for t in evidence_texts or [] for x in _JO_EV.finditer(str(t or "")))


def _supported(src: str, m: re.Match, surface_ok: set[str], canon_ok: set[str], money_ok: set[str], bare_ok=frozenset(),
               bare_read=frozenset(), jo_ok=frozenset()) -> bool:
    """근거에 있는 값인가 — 표면형·단위 환산(조·억·만…) 비교는 전처럼, 금액 단위 바꿈(500(백만원)=5억 원)은
    초안 쪽도 금액으로 읽힐 때만, 근거의 금액 값과만 견준다(사람 수·건수 같은 값과 단위 바꿈으로 맞추지 않게)."""
    s = m.group(1).replace(",", "")
    unit = m.group(2)
    v = _money_value(src, m, draft=True)
    # 열 머리가 「집행액(천원)」 인 칸에 근거의 원 단위 금액(9,800,000)을 그대로 넣으면 천 배다 — 표면 글자는 근거에 있어도 받지 않는다.
    # 11-23 3차 녹화 01: 세목별 집행액(천원) 표에 9,800,000·22,700,000 이 들어감. 근거가 이 수를 원 금액으로 가질 때만 본다(좁게)
    if (not unit and v and v not in money_ok and _fmt(Decimal(s)) in money_ok and Decimal(v) > Decimal(s)
            and _piped_before(src, m.start())):
        return False
    # 큰 단위 금액은 근거에 단위가 붙은 같은 값(환산 포함)·원 값·금액 표 칸(_bare_money)으로만 받는다 — 단위 없는 칸의 맨 수(작업본 표
    # 「8 | 11 | … | 52」)로 「8억원」「11억원」 을 받지 않는다(12-29 v4 1230 요청 16: 실제는 8·11 백만원). 이어 적은 금액(「1억 2천만원」
    # 「8조 5,000억원」)은 전체 값으로만, 이어진 토큰도 같은 판정(보안 검토 30·31)
    # 단위 없는 수도 바로 뒤가 「원」 이면 이어 적은 금액의 끝 토큰(「133억 9,494만 2,513원」 의 2,513)일 수 있다
    comp_ = _compound_at(src, m.start(1)) if unit or re.match(r"[ \t]?원", src[m.end(1):m.end(1) + 2]) else None
    if comp_ is None and unit and re.match(r"\s*[천백십조억만]", src[m.end():m.end() + 8]):
        return False                                   # 단위 글자 뒤에 또 단위 글자 — 덩이로 못 읽었으면 겉모양 맞춤으로 빠지지 않게(보안 검토 33)
    if comp_ == _CLOSED:
        return False
    if comp_ is not None:
        # 금액이면 근거 금액 값(원 값·금액 표 칸)과만 — 「참여 12,000명」 의 12,000 으로 「1만 2천원」 을 받지 않는다(보안 검토 32)
        if comp_[1]:
            if comp_[0] in money_ok or comp_[0] in bare_ok:
                return True
            # 두 토큰 넘게 이어 적은 원 금액을 끝 자리(만·천)까지 반올림한 것 — 「72억 4,799만 원」 ← 근거 7,247,986,600원.
            # 끝 자리 반 단위 안에 근거 원 금액이 꼭 하나 있을 때만(12-30 v4 1232 요청 9)
            tail_u = comp_[3] if len(comp_) > 3 else 1
            if tail_u >= 10**3:
                cv_, half_ = Decimal(comp_[0]), Decimal(tail_u) / 2
                near_ = [x for x in money_ok if re.fullmatch(r"\d+", str(x)) and abs(Decimal(x) - cv_) <= half_]
                return len(near_) == 1
            return False
        # 금액 아닌 덩이는 합계 값으로 — 근거에 같은 값이 있고, 뒤에 셈 단위가 붙었는데 근거에서는 금액으로만 나온 값이면 아니다(갈래)
        if comp_[0] not in canon_ok:
            return False
        return not (_COUNTER_AFTER.match(src, comp_[2]) and comp_[0] in money_ok)
    if unit == "조" and not v and _jo_grouping(src, m):
        return _fmt(Decimal(s)) in jo_ok               # 조 편성이어도 근거에 같은 수의 금액 아닌 조가 있을 때만 — 맨 수 겉모양으로는 받지 않는다
    jo_article = unit == "조" and not v and src[max(0, m.start(1) - 1):m.start(1)] == "제"   # 조문 번호(「제3조」)
    # 억은 늘, 조는 조문 번호가 아니면, 만·천만·백만·십만·천은 금액으로 읽힐 때(원이 붙거나 금액 문맥, _money_value)
    if unit and _UNIT_VALUE.get(unit, 1) >= 10**3 and (unit == "억" or unit == "조" and not jo_article or v):
        big_ = _fmt(Decimal(s) * _UNIT_VALUE[unit])
        w_ = _fmt(Decimal(v or big_))
        # 근거 금액 표 칸은 칸 단위(애매하면 후보 단위 모두)로 읽은 값만 — 단위를 모르는 칸의 맨 수 겉모양으로는 받지 않는다(보안 검토 31)
        # 근거의 「2조 편성」 같은 금액 아닌 조가 환산값(2×10¹²)으로 금액 근거가 되지 않게 — 조는 근거 금액 값일 때만(보안 검토 33)
        canon_hit = big_ in canon_ok and not (unit == "조" and _fmt(Decimal(s)) in jo_ok and big_ not in money_ok)
        return canon_hit or bool(v) and v in money_ok or w_ in bare_ok or (s, w_) in bare_read
    if s in surface_ok or s in canon_ok or _fmt(Decimal(s) * _UNIT_VALUE.get(unit or "", 1)) in canon_ok:
        return True
    if v and v in money_ok:
        return True
    # 같은 금액을 다른 금액 단위로 옮겨 쓴 것 — 사업비 표 칸 「8」(자료 메모 「단위 백만원」)을 양식 열 「소요예산(천원)」 에 맞춰
    # 「8,000천원」 으로 쓰자 「8백만원」 이면 통과하던 같은 금액이 자릿수가 달라 가려졌다(12-28 v4 1228 요청 18). 금액으로 읽히는 수만,
    # 근거 표 칸을 근거에 적힌 금액 단위로 읽은 값과 원 단위로 꼭 같을 때만(_bare_money) — 근거에 없는 단위로 읽어 부풀린 값은 막는다
    if v and bare_ok and _fmt(Decimal(v)) in bare_ok:
        return True
    return False


@dataclass(frozen=True)
class NumberAudit:
    ok: bool
    violations: list[str]  # 근거 없는 수치들 (정규형)
    contexts: list[str] = field(default_factory=list)  # 위반별 초안 속 맥락


def _context_of(text: str, token: str, radius: int = 28) -> str:
    idx = text.find(token)
    if idx < 0:
        # 콤마 표기로 들어 있을 수 있다
        with_comma = re.sub(r"(\d)(?=(\d{3})+$)", r"\1,", token) if token.isdigit() else token
        idx = text.find(with_comma)
        token = with_comma if idx >= 0 else token
    if idx < 0:
        return token
    lo, hi = max(0, idx - radius), min(len(text), idx + len(token) + radius)
    snippet = text[lo:hi].replace("\n", " ")
    return ("…" if lo > 0 else "") + snippet + ("…" if hi < len(text) else "")


def verify_numbers(draft: str, evidence_texts: list[str]) -> NumberAudit:
    """초안의 수치가 전부 근거 텍스트에 존재하는지 대조한다.

    표면형(콤마 제거) 또는 정준값(단위 환산) 어느 쪽으로든 근거에 있으면 통과.
    """
    allowed_surface, allowed_canonical, allowed_money = _allowed(_defuse_all(evidence_texts))
    violations: list[str] = []
    contexts: list[str] = []
    for hm in _HUGE_NUM.finditer(draft or ""):           # 아주 긴 숫자 덩이는 그 자체로 위반(셈 전에 뗀다)
        violations.append(hm.group(0)[:12] + "…")
        contexts.append(_context_of(draft, hm.group(0)))
    cleaned = _LIST_MARKER.sub("\n", _HUGE_NUM.sub(" ", draft or ""))
    for m in _NUM_UNIT.finditer(cleaned):
        surface = m.group(1).replace(",", "")
        if _supported(cleaned, m, allowed_surface, allowed_canonical, allowed_money):
            continue
        if surface not in violations:
            violations.append(surface)
            contexts.append(_context_of(draft, m.group(1)))
    return NumberAudit(
        ok=not violations, violations=sorted(violations), contexts=contexts
    )


_YEAR_LIKE = re.compile(r"^(?:19|20)\d{2}(?:\.(?:0?[1-9]|1[0-2]))?$")   # 연도와 「연도.월」(2023.3·2024.12) — 날짜 표기는 수치가 아니다


def mask_unsupported(text: str, evidence_texts: list[str], context: bool = False) -> tuple[str, list[str]]:
    """근거에 없는 수치를 「○○」로 가린다(단위는 남긴다: 300명 → ○○명) — 절대 규칙 1(수치는 인출만).
    연도(2026)·목록 번호·10 이하의 구조 숫자(「2개년」「3대 전략」, % 가 붙으면 수치)는 그대로. 돌려주는 것은 (새 글, 가린 원래 수치).
    context=True 면 수치 맥락 대조(아래 「수치 맥락」)를 더한다 — 같은 숫자가 근거 어딘가에 있는 것만으로는 통과하지 않는다."""
    # 아주 긴 숫자 덩이(30자리 넘음)는 어떤 근거와도 맞을 수 없는 꾸민 값이다 — 먼저 가린다. 그대로 두면 int() 가 자릿수 한도로
    # ValueError 를 내 관문 전체가 멈췄다(12-28 보안 점검). 가린 뒤 나머지를 평소대로 본다
    long_ = [m.group(0) for m in _HUGE_NUM.finditer(text or "")]
    if long_:
        text = _HUGE_NUM.sub("○○", text)
    out, bad = _rewrite_unsupported(text, evidence_texts, mark=False, context=context)
    return out, long_ + bad




# ---------------------------------------------------------------- 수치 맥락
# 근거 글 어딘가에 같은 숫자만 있으면 통과하던 것 — 「2026. 2. 1.」 의 2 로 「대상 2학년」, 「총 4회」 를 지어 넣어도 막지 못했다(11-19).
# 맥락 대조: 숫자 바로 뒤 셈 단위(명·회·주·학년…, 글에서 그대로 떼어 낸다)가 근거의 같은 숫자와 맞아야 하고, 10 이하의 셈 숫자는
# 근거 쪽 둘레 낱말(앞뒤 몇 글자의 내용 낱말)도 하나 이상 겹쳐야 한다. 담당자가 직접 준 글(Given — 요청·대화)과 코드가 더한 집계 줄
# (「◇ 집계」)은 숫자+단위만 맞으면 근거로 본다. 금액(원·억·만…, 단위 환산)·%·날짜·셈 결과는 예전 판정 그대로.


class Given(str):
    """담당자가 직접 준 글(이번 요청·대화에 쓴 글) — 수치 맥락 대조에서 숫자+단위만 맞으면 근거로 본다."""


def given(text) -> "Given":
    return Given(str(text or ""))


def context_check_on() -> bool:
    """수치 맥락 대조 설정 — ZZAIMY_NUMBER_CONTEXT=0 이면 예전처럼 숫자만 대조한다."""
    return (os.environ.get("ZZAIMY_NUMBER_CONTEXT", "1") or "1").strip().lower() not in ("0", "off", "false", "no")


# 단위 뒤에 붙는 조사·어미(문법 낱말) — 「4명이」「2학년을」「4회의」 의 단위는 명·학년·회
_PARTICLES = ("으로", "에서", "에게", "부터", "까지", "이며", "이고", "이다", "이나", "마다",
              "이", "가", "을", "를", "은", "는", "의", "에", "와", "과", "로", "도", "만", "씩", "째")
# 10 이하일 때 사실 값이 아니라 글의 짜임·날짜를 세는 단위 — 예전처럼 대조하지 않는다(「3대 전략」「2단계」「2개 분야」「3월」)
_STRUCTURAL = {"대", "단계", "차", "차년도", "차년", "년차", "연차", "개년", "개년도", "가지", "번째", "장", "절", "항", "호", "개", "위", "순위",
               "등", "부", "편", "권", "쪽", "면", "단", "층", "월", "일", "시", "분", "초", "년도", "개소",
               "학기", "분기", "반기"}                        # 12-04 G 40·41차: 자료의 「2026년 2학기」 를 본문에 쓰자 둘레 낱말이 달라 막혔다
_SAME_COUNTER = {"인": "명", "번": "회", "차례": "회"}          # 같은 것을 세는 다른 이름
# 둘레 낱말로 치지 않는 말 — 어림·범위·모음 말과 한 글자 기능어(「총 4회」의 총은 대상을 말하지 않는다)
_GENERIC_WORDS = {"이상", "이하", "미만", "초과", "내외", "정도", "이내", "가량", "대비", "기준", "모두", "전체", "합계", "구분",
                  "총", "각", "약", "및", "등", "연", "월", "일", "주", "년", "중", "내", "외", "전", "후", "간", "수", "것", "더", "또", "매", "회", "명"}
_HANGUL_RUN = re.compile(r"[가-힣]{1,6}")
_COUNTER_RUN = re.compile(r"[가-힣]{1,10}")                 # 단위+끝말(「시간이었습니다」) 이 6 글자를 넘는다
_WORD = re.compile(r"[가-힣]+")


@lru_cache(maxsize=65536)
def _strip_particle(w: str) -> str:
    changed = True
    while changed and len(w) > 1:
        changed = False
        for p in _PARTICLES:
            if w.endswith(p) and len(w) > len(p):
                w, changed = w[:-len(p)], True
                break
    return w


# 이어진 조사의 첫 조각이 될 수 있는 말 — 셈 단위와 겹치지 않는 것만(「도」(도수)·「만」·「째」 는 단위일 수 있어 뺀다)
_CHAIN_HEAD = ("에서", "에게", "으로", "부터", "까지", "과", "와", "에", "로")


@lru_cache(maxsize=4096)
def _particle_chain(w: str) -> bool:
    """조사 둘 이상이 이어진 끝말인가(「과의」「와는」「에서의」「으로는」) — 첫 조각은 단위가 될 수 없는 조사(_CHAIN_HEAD)."""
    head = next((p for p in _CHAIN_HEAD if w.startswith(p) and len(w) > len(p)), None)
    if head is None:
        return False
    rest = w[len(head):]
    while rest:
        p = next((p for p in _PARTICLES if rest.endswith(p)), None)
        if p is None:
            return False
        rest = rest[:-len(p)]
    return True


def _label_number(text: str, end: int) -> bool:
    """end 바로 앞 수가 앞 이름에 붙은 번호인가 — 「프로그램3」「과제2」, 또는 그런 번호에 「·」「,」「~」 로 이은 번호(「프로그램1·3」).
    이름과 띄어 쓴 번호는 번호 목록일 때만(「프로그램 1·3과의」「과제 2, 4와」「표 3~5와」) — 12-28 v4 1229 요청 28: 「프로그램 1·3과의 연계」 의
    3 이 학과 셈 「3과」 로 읽혀 가려졌다. 띄어 쓴 번호 하나(「학생 3과를」)는 셈일 수 있어 그대로 본다(보안 검토 12-28)."""
    if end == 0 or text[end - 1].isspace():
        return False                                   # 수 뒤에 빈칸이 있으면 끝말이 수에 붙지 않았다
    i = end
    while i > 0 and text[i - 1].isdigit():
        i -= 1
    if i == end or i == 0:
        return False
    lo = max(0, i - 80)                                # 되짚기는 짧은 폭만
    listed = 0
    while True:
        k = i
        while k > lo and text[k - 1] in " \t":
            k -= 1
        if k > lo and text[k - 1] in "·,，~∼〜":
            k -= 1
            while k > lo and text[k - 1] in " \t":
                k -= 1
            j = k
            while j > lo and text[j - 1].isdigit():
                j -= 1
            if j < k and j > lo:
                i, listed = j, listed + 1
                continue
        break
    if re.match(r"[가-힣A-Za-z]", text[i - 1]):
        return True
    if listed and text[i - 1] in " \t" and i >= 2 and re.match(r"[가-힣A-Za-z]", text[i - 2]):
        return True
    return False


# 단위 뒤 서술 끝말(이다·이었으며·였고·입니다·임 …) — 떼면 단위만 남는다
_COPULA_END = re.compile(r"(?:(?:이었|였)(?:으며|으나|으므로|으니|고|지만|는데|던|음|다|습니다|어요)?|입니다|이며|이고|이다|이나|이지만|인데|임|이라(?:는|고|서|도|면|며)?|이므로|이면|이어서)$")   # 「무박 2일이라는」(12-06 69차 C)


def _line_bounds(text: str, pos: int, memo: dict | None = None) -> tuple[int, int]:
    """pos 가 든 줄의 (시작, 끝). memo 가 있으면 줄바꿈 자리를 한 번만 구해 bisect — 줄바꿈 없는 20만 자 글에서 숫자마다
    앞뒤로 글 전체를 훑던 것(12-10)."""
    import bisect
    if memo is None:
        memo = _text_memo(text)
    nl = memo.get("nl")
    if nl is None:
        nl = memo["nl"] = [i for i, ch in enumerate(text) if ch == "\n"]
    k = bisect.bisect_left(nl, pos)
    return (nl[k - 1] + 1 if k else 0), (nl[k] if k < len(nl) else len(text))


_SPACED_COUNTERS = {"명", "개", "건", "회", "곳", "개소", "개사", "대", "점", "년", "개월", "월", "일", "주", "시간", "분", "학점", "과목", "팀", "권",
                    "편", "종", "학과", "단계", "차", "배", "%", "학년", "기관", "박", "학급", "회차", "가구", "세", "차시", "강좌", "개교", "개팀",
                    "인", "쪽", "면", "개국", "개기관", "개학과", "개과정", "과정", "트랙", "모듈"}


_ARROW_STEP = re.compile(r"[ \t]*(?:→|->|⇒)[ \t]*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")   # 한 걸음만 — 반복은 아래 고리(보안 검토: 겹친 반복 정규식)


def _arrow_chain_end(text: str, end: int) -> int | None:
    """「2→5→8→12→15명」 의 이어진 화살표 수 끝 자리 — 끝에 한글·% 단위가 붙을 때만, 걸음은 30 까지."""
    pos, n = end, 0
    while n < 30:
        m = _ARROW_STEP.match(text, pos)
        if not m:
            break
        pos, n = m.end(), n + 1
    return pos if n and re.match(r"[가-힣%]", text[pos:pos + 1]) else None


def _attached_counter(text: str, end: int) -> bool:
    """수 바로 뒤에(화살표로 이은 수면 끝 수 뒤에) 셈 단위가 글로 붙었는지 — 표 열 머리 「(개)」·행 단위 칸에서 미루어 읽은 단위가 아닌지.
    구조 숫자 예외(「3단계」「2차년도」)는 글에 붙은 단위에만 준다: 머리·행 단위로 켜면 「학과 수(개)」 열이나 「개」 행의 근거 없는
    작은 수(8)가 통과했다(보안 검토 12-29)."""
    ch = _arrow_chain_end(text, end)
    return bool(_COUNTER_RUN.match(text, ch if ch is not None else end))


def _counter_at(text: str, end: int, memo: dict | None = None) -> str:
    """숫자 바로 뒤에 붙은 셈 단위 — 띄어 쓰지 않은 한글 덩이에서 조사를 뗀 것(「학년을」→학년). 없으면 표 열 머리의 「(명)」 단위."""
    ch = _arrow_chain_end(text, end)
    if ch is not None:
        # 「현장연수 2→5→8→12→15명」 — 화살표로 이은 수들은 끝의 단위를 함께 쓴다. 가운데 8 이 단위 없는 수로 읽혀 근거의 다른 「8건」 과
        # 단위가 다르다며 막혀 표 칸이 「현장연수 확인 필요」 가 됐다(12-23 v4 재회차 요청 24)
        end = ch
    m = _COUNTER_RUN.match(text, end)
    if m:
        # 개조식·서술 끝말(「112시간임」「28명이었음」「112시간이었으며」「45명입니다」)은 단위가 아니다 — 12-04 G 43차: 「시간임」,
        # 12-06 65차 G: 「시간이었으며」 로 읽혀 자료의 「총 봉사 시간: 112시간」 이 근거가 못 되고 본문이 열 번 막혔다
        raw = m.group(0)
        # 짜임 단위가 그대로 앞에 있으면 그것 — 조사 떼기가 「차년도」 의 「도」 를 떼어 「차년」 이 되고, 「2연차별」 은 「별」 이 남아
        # 셈 단위로 읽혀 막혔다(12-22 v4 요청 21). 뒤는 조사·「별」 만
        for k_ in range(len(raw), 0, -1):
            head_, rest_ = raw[:k_], raw[k_:]
            if head_ in _STRUCTURAL and (not rest_ or rest_ in _PARTICLES or rest_ == "별" or (rest_[:1] == "별" and rest_[1:] in _PARTICLES)):
                return head_
        # 숫자 뒤가 조사 한 덩이(「과제2는」「학과 2의」)나 일반어(「3전체」)뿐이면 셈 단위가 없다 — 조사·일반어를 단위로 읽어
        # 근거와 단위가 다르다며 막고, 막힌 수를 「확인 필요」 로 바꾸며 「과제확인 필요」 가 됐다(12-12 v4 11회차 요청 22)
        base_ = _strip_particle(raw)
        if raw in _PARTICLES or (len(base_) >= 2 and base_ in _GENERIC_WORDS):   # 한 글자 일반어(명·회·년)는 셈 단위다
            return ""
        if _particle_chain(raw) and (raw[:1] not in "과와" or _label_number(text, end)):
            # 조사가 둘 이어진 끝말(「프로그램3과의」「과제2와는」「단계 3에서의」)도 셈 단위가 없다 — 앞 조사만 남아 단위 「과」 로 읽혀
            # 「프로그램1·[확인 필요] 연계성」 이 됐다(12-28 v4 1228 요청 18). 「과·와」 로 시작하는 끝말은 수가 앞 이름에 붙은 번호일 때만 —
            # 「학생 3과를」 의 과는 학과를 세는 단위일 수 있다(보안 검토 12-28). 에서·으로·부터 같은 조사는 단위가 될 수 없어 그대로 면제
            return ""
        # 「별」(마다)은 단위를 바꾸지 않는다 — 「3주체별」 은 3주체. 근거 「교원·직원·학생 3주체 채널」 과 단위가 다르다며 가렸다(요청 19).
        # 수에 바로 붙은 덩이만(「51,000\n트랙별 …」 처럼 빈칸·줄바꿈 너머 낱말은 단위가 아니어서 예전대로 둔다)
        by_ = re.match(r"(.+?)별(?:로는|로도|로|의|은|는|이|가|을|를|과|와|에서|에)?$", raw) if end and not text[end - 1].isspace() else None
        if by_:
            raw = by_.group(1)
        t = _counter_word(raw)
        # 동안을 뜻하는 「간」 — 「3일간」「2주간」「6개월간」 은 3일·2주·6개월(12-05 53차 D: 자료의 「3일」 을 「3일간」 으로 써 막혔다)
        t3 = re.sub(r"간$", "", t)
        if t3 != t and t3 in ("일", "주", "개월", "달", "년", "시간", "분", "박", "일차"):
            t = t3
        if t in _QUALIFIERS:
            return ""
        return _SAME_COUNTER.get(t, t)
    k_ = _head_kind(text, end, memo)
    return "" if k_ == _INDEX_KIND else k_


_INDEX_KIND = "\x00지수"                                 # 열 머리 「(지수)」 — 단위는 없지만 작은 수 길로 빼지 않는 표시(셈 단위와 겹치지 않게)


def _head_kind(text: str, end: int, memo: dict | None = None) -> str:
    """표 칸 수의 열 머리·캡션 단위 — 셈 단위, "%"(「한도(비율)」「(%)」·캡션 「(단위: %)」), _INDEX_KIND(「(지수)」), 없으면 ""."""
    if not (_piped_before(text, end, memo) and not re.match(r"[%．.\d]", text[end:end + 1])):
        return ""
    head = _table_head_cell(text, end) or ""
    for u in re.finditer(r"[(（]\s*([가-힣]{1,3}|[%％])\s*[)）]", head):
        if u.group(1) in _QUALIFIERS:
            continue                                      # 「건수(누적)」 의 누적은 셈 단위가 아니다
        if u.group(1) in _RATIO_WORDS:
            return "%"                                    # 「한도(비율)」「(%)」 — 셈 단위가 아니라 % 갈래(12-28 v4 1229 요청 39)
        if u.group(1) in _INDEX_WORDS:
            return _INDEX_KIND                            # 「(지수)」 — 점수일 수도 % 일 수도 있어 단위 없음, 값은 근거에 있어야
        if not u.group(1).endswith("원"):
            return _SAME_COUNTER.get(u.group(1), u.group(1))
        return ""                                         # 「예산(천원)」 — 열 머리가 제 단위를 밝혔으니 캡션으로 넘어가지 않는다
    if _HEAD_PCT_DECL.search(head):
        return "%"                                        # 머리 칸 「한도(단위: %)」
    if _DECLARED.search(head):
        return ""                                         # 머리 칸 「단위: 천원」 — 캡션 「(단위: %)」 는 열 머리가 단위를 밝히지 않을 때만
    if any(w in head for w in _INDEX_WORDS):
        return _INDEX_KIND                                # 괄호 없는 「만족도 지수」 도 지수 칸(보안 검토 27)
    word_ = re.sub(r"\s+", "", head[-_CELL_MAX:])
    if any(word_.endswith(w) for w in _RATIO_WORDS):
        return "%"                                        # 괄호 없는 「비율」「취업률」「비중」 머리(보안 검토 27)
    ru = _row_unit(text, end)
    if ru:
        # 머리줄에 「단위」 열이 있는 표(성과지표 표 「지표명 | 단위 | 기준값 | 연차별 목표값」)는 그 행의 단위 칸이 행 수들의 단위 —
        # 「대학 전체 입학정원(G) | 명 | … | 944」 의 944 가 근거의 「944백만원」 으로 통과했다(12-29 v4 1230 요청 32)
        if ru in ("%", "％", "퍼센트"):
            return "%"
        return ru if (ru.endswith("원") or ru in _MONEY_UNIT) else _SAME_COUNTER.get(ru, ru)
    if _table_caption_pct(text, end):
        return "%"                                        # 표 캡션 「(단위: %)」 — 그 표 칸 수는 %
    return ""


_ROW_UNIT_CELL = re.compile(r"[가-힣]{1,4}|[%％]")


def _row_unit(text: str, pos: int) -> str:
    """pos 표 칸이 든 행의 「단위」 열 칸 글 — 머리줄에 글자가 「단위」 뿐인 칸이 하나 있고, 이 행 그 열 칸이 짧은 단위 말(「명」「개」「%」
    「백만원」)일 때만. 수가 그 단위 열 자체에 있으면 아니다. 없으면 빈 글. 줄·머리줄 자르기는 표 줄 기억(_text_memo)으로 한 번씩."""
    import bisect
    memo = _text_memo(text)
    ls, le, _first, _lead, _many, bars = _line_shape(text, pos, memo)
    _table_head_cell(text, pos)                           # 머리줄 자리·칸을 기억에 채운다
    head = memo.get(("th", ls), ls)
    if head == ls:
        return ""
    hc = memo.get(("thc", head)) or []
    key = ("ru", head)
    j = memo.get(key)
    if j is None:
        js = [k for k, c in enumerate(hc) if re.sub(r"\s+", "", c) == "단위"]
        j = memo[key] = js[0] if len(js) == 1 else -1
    if j < 0:
        return ""
    col = bisect.bisect_left(bars, pos) - 1
    if col == j:
        return ""
    rk = ("rc", ls)
    cells = memo.get(rk)
    if cells is None:
        cells = memo[rk] = text[ls:le].strip().strip("|").split("|")
    if j >= len(cells):
        return ""
    u = cells[j].strip()
    return u if _ROW_UNIT_CELL.fullmatch(u) else ""


def _alone_in_cell(text: str, a: int, b: int) -> bool:
    """text[a:b] 수가 표 줄(앞 「|」 줄이거나 「 | 」 가 둘 이상)의 한 칸에 홀로 든 수인가 — 줄 모양 기억의 「|」 자리로, 칸 앞뒤는 8 자까지만 본다."""
    import bisect
    ls, le, _first, lead, many, bars = _line_shape(text, a)
    if not (lead or many):
        return False
    k = bisect.bisect_left(bars, a)
    left = bars[k - 1] + 1 if k else ls
    right = bars[k] if k < len(bars) else le
    if a - left > 8 or right - b > 8:
        return False
    return not text[left:a].strip() and not text[b:right].strip()


def _small_num(src: str, mm: re.Match, memo: dict | None = None) -> bool:
    """근거 확인 없이 맥락 대조로만 보는 작은 수(≤10)인가 — 금액·% 가 붙거나, 열 머리·캡션이 % 나 지수로 정한 칸 수는 아니다
    (보안 검토 25: 「한도(비율)」 아래 근거 없는 ≤10 값이 작은 수 길로 빠져 통과). 그런 칸 수는 리터럴 % 와 같은 길(근거·단위·갈래 대조)."""
    try:
        if Decimal(mm.group(1).replace(",", "")) > 10:
            return False
    except Exception:
        return False
    if mm.group(2) or _pct_after(src, mm.end()):
        return False
    return _head_kind(src, mm.end(), memo) not in ("%", _INDEX_KIND)


# 열 머리 괄호의 비율 말 — 셈 단위가 아니라 % 갈래 신호. 지수는 단위 없음(점수일 수도 %일 수도)
_RATIO_WORDS = frozenset({"%", "％", "비율", "비중", "율", "률", "퍼센트"})
_INDEX_WORDS = frozenset({"지수"})
_HEAD_PCT_DECL = re.compile(r"단위\s*[:：]?\s*(?:%|％|퍼센트)")
_CAPTION_PCT = re.compile(r"단위\s*[:：]?\s*(?:%|％|퍼센트)\s*[)）\]]?\s*$")


def _table_caption_pct(text: str, pos: int) -> bool:
    """pos 가 든 표 바로 위 캡션 줄(머리줄 위 한 줄)이 「(단위: %)」 로 끝나는가."""
    memo = _text_memo(text)
    ls = _line_shape(text, pos, memo)[0]
    _table_head_cell(text, pos)                       # 머리줄 자리를 memo 에 채운다
    head = memo.get(("th", ls), ls)
    if head <= 0:
        return False
    key = ("cap_pct", head)
    if key not in memo:                               # 표마다 한 번만 — 칸마다 윗줄을 거슬러 자르지 않게(글 길이에 선형)
        memo[key] = bool(_CAPTION_PCT.search(text[max(0, head - 1 - 60):head - 1].rsplit("\n", 1)[-1]))
    return memo[key]


def _counter_word(raw: str) -> str:
    """숫자 뒤 한글 덩이에서 서술 끝말·조사를 뗀 낱말 — _counter_at 과 _qualifier_at 이 같은 꼴로 읽게 한 곳에(보안 검토:
    「9누적임」 을 한쪽은 꾸밈말로, 한쪽은 아닌 것으로 읽어 빠져나갔다)."""
    t2 = _COPULA_END.sub("", raw)
    t = _strip_particle(t2 if t2 else raw)
    t2 = _COPULA_END.sub("", t)
    return t2 if t2 else t


def _qualifier_at(text: str, end: int) -> str:
    """숫자 바로 뒤나 표 열 머리 괄호의 꾸밈말(누적·평균…) — 없으면 빈 글. 단위 비교에서 빠진 수를 따로 견주려고."""
    m = _COUNTER_RUN.match(text, end)
    if m:
        t = _counter_word(m.group(0))
        return t if t in _QUALIFIERS else ""
    if _piped_before(text, end):
        head = _table_head_cell(text, end)
        for u in re.finditer(r"[(（]\s*([가-힣]{1,3})\s*[)）]", head or ""):
            if u.group(1) in _QUALIFIERS:
                return u.group(1)
    return ""


# 셈 단위가 아니라 값의 성격을 꾸미는 말 — 열 머리 「건수(누적)」 나 「7누적」 의 누적을 단위로 읽어 자료의 「17건(누적)」 과 단위가 다르다며
# 맞는 수 넷을 「확인 필요」 로 지웠다(12-26 v4 1225 요청 28)
_QUALIFIERS = frozenset({"누적", "누계", "연간", "평균", "예정", "목표", "신규", "합계", "총계", "소계", "기준", "예상", "잠정", "추정"})


def _table_head_cell(text: str, pos: int) -> str:
    """표 칸 숫자의 같은 열 머리 칸 글(첫 「|」 줄)."""
    import bisect
    memo = _text_memo(text)
    ls, _le, _first, _lead, _many, bars = _line_shape(text, pos, memo)
    col = bisect.bisect_left(bars, pos) - 1
    head = memo.get(("th", ls))
    if head is None:
        head = ls
        while head > 0:
            if ("th", head) in memo and head != ls:
                head = memo[("th", head)]                 # 윗줄의 머리줄을 이미 찾았다 — 표의 행마다 맨 위까지 다시 거스르지 않게
                break
            prev = text.rfind("\n", 0, head - 1) + 1
            if not text[prev:head - 1].lstrip().startswith("|"):
                break
            head = prev
        memo[("th", ls)] = head
    if head == ls:
        return ""
    cells = memo.get(("thc", head))
    if cells is None:
        he = text.find("\n", head)
        cells = memo[("thc", head)] = text[head:len(text) if he < 0 else he].strip().strip("|").split("|")
    return cells[col] if 0 <= col < len(cells) else ""


# 「개」 는 무엇이든 세는 말이다 — 모으기 결과(「활동 5개」)도 늘 「개」 로 센다. 그 값을 표에 「5회」「5건」 으로 쓴 것을
# 다른 단위로 막아 「확인 필요」 로 바뀌던 일(11-23 21차 B). 사람(명)·금액·기간 같은 다른 갈래와는 여전히 다르다.
_THING_COUNTERS = {"개", "회", "건", "번", "차례", "곳", "종", "가지"}


def _same_counter(a: str, b: str) -> bool:
    if "개" in (a, b) and a in _THING_COUNTERS and b in _THING_COUNTERS:
        return True
    if {a, b} == {"회", "회차"}:                                   # 「4회차에 걸쳐」 = 「4회」(12-06 운영 기록 744·794·913: 근거 셈 「4회」)
        return True
    return a == b or a + "간" == b or b + "간" == a              # 「2주」 = 「2주간」


def _near_words(text: str, start: int, end: int, unit: str, before: int = 14, after: int = 10, memo: dict | None = None) -> set[str]:
    """숫자 둘레(같은 줄 앞 before 글자·단위 뒤 after 글자)의 내용 낱말 — 낱말 앞 두 글자(어간)로 견준다(「참여자」≈「참여」).
    표 칸이면 그 행 첫 칸과 열 머리 칸도 둘레로 본다."""
    if memo is None:
        memo = _text_memo(text)                       # 줄 단위 사실을 숫자마다 다시 셈하지 않게(12-28 보안 검토 8차)
    ls, _ = _line_bounds(text, start, memo)
    le = _line_bounds(text, end, memo)[1]
    a0 = end + len(unit)
    tail = text[a0:le]
    pm = re.match(r"\s*[(（]", tail)
    if pm:
        # 숫자 바로 뒤 괄호 덧말(「2일차(2026. 8. 5.(수) 10:00~16:00): 데이터 분석 실습」)은 건너뛰고 그 뒤 낱말을 둘레로 본다 —
        # 날짜 괄호가 뒤 몇 글자를 다 차지해 대상 낱말(데이터 분석)이 둘레에서 빠졌다(12-06 운영 기록 812·854)
        depth, k = 0, pm.end() - 1
        while k < len(tail):
            if tail[k] in "(（":
                depth += 1
            elif tail[k] in ")）":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        if depth == 0 and k < min(len(tail), 40):
            a0 += k + 1 + re.match(r"[\s:：\-—–]*", tail[k + 1:]).end()
    seg = text[max(ls, start - before):start] + " " + text[end + len(unit):a0] + " " + text[a0:min(le, a0 + after)]
    # 줄 단위 사실(표 줄인가·칸 낱말)은 같은 줄의 숫자마다 같다 — memo 가 있으면 줄마다 한 번만 셈한다. 작업본 글(form_text)은 문서 전체가
    # 한 줄이라, 숫자마다 그 줄 전체(13만 자)의 낱말을 다시 뽑아 쓰기 관문 한 번에 4~5분이 걸렸다(12-08 v4 요청 16~18)
    info = memo.get(("line", ls)) if memo is not None else None
    if info is None:
        line = text[ls:le]
        piped = line.lstrip().startswith("|")
        tabled = piped or line.count(" | ") >= 2
        info = (line, piped, tabled)
        if memo is not None:
            memo[("line", ls)] = info
    line, piped, tabled = info
    extra = ""
    if tabled:          # 읽은 자료의 표 줄은 앞 「|」 없이 「a | b | c」 꼴이다(특성화 v3 5번: 교원 수 표 10명·5명이 둘레 없이 막힘)
        # 표 한 행은 한 대상이다 — 행 이름 칸의 「2일차」 는 같은 행의 「데이터 분석 실습」 이 둘레다(12-06 68차 D: 자료 「2일차 데이터
        # 분석 실습」 을 일정 표 행으로 옮기자 둘레가 단위(일차)와 열 머리(구분)뿐이라 막혀 절을 끝내 못 씀). 단위는 여전히 같아야 한다
        seg += " " + (_table_head_cell(text, start) if piped else "")
    else:
        # 「이름: 값, 값」 줄(모으기 결과 「지역 연계 강좌: 기록 14개, 활동 5개」)은 줄 머리 이름이 그 값들의 대상이다
        colon = line.find(":")
        if 0 < colon <= 30 and ls + colon < start and not re.search(r"\d", line[:colon]):
            seg += " " + line[:colon]
    out = _seg_words(seg, unit)
    if tabled:
        key = ("cells", ls, unit)
        got = memo.get(key) if memo is not None else None
        if got is None:
            got = _seg_words(" ".join(line.strip().strip("|").split("|")), unit)
            if memo is not None:
                memo[key] = got
        out |= got
    return out


def _seg_words(seg: str, unit: str) -> set[str]:
    """글 조각의 내용 낱말(앞 두 글자) — 조사를 떼고, 어림·기능어와 셈 단위 자신은 뺀다. 조각마다 따로 셈해 합쳐도 같다(낱말마다 따로 본다)."""
    out = set()
    for raw in _WORD.findall(seg):
        w = _strip_particle(raw)
        if w and w not in _GENERIC_WORDS and w != unit:            # 한 글자 낱말(팀·반·조)도 내용 낱말로
            out.add(w[:2])
            if len(w) == 1 and len(raw) >= 2 and raw[:2] not in _GENERIC_WORDS:
                # 조사로 읽은 끝 글자가 낱말의 일부일 수 있다 — 「진로」 의 로·「경로」 를 떼면 「진」 만 남아 「진로멘토링」 과 겹치지 않았다(12-06 736)
                out.add(raw[:2])
    return out


@dataclass(frozen=True)
class _Occ:
    value: str
    unit: str
    words: frozenset
    given: bool
    cell: bool
    date: str = ""            # 숫자 앞 가까운 월·일(「10월 11일(토) 말벗 활동, 참여 9명」 의 10.11)
    count_line: bool = False  # 코드가 센 목록 항목 수 줄(「[셈] … 항목 수: 4개 4회」)
    name: str = ""            # 단위 없이 이름 바로 뒤에 적은 수의 이름(메모 「교내3·교외5」 의 교내) — _name_before·_occ_one
    label: str = ""           # 끝 꼴과 상관없이 수 바로 앞 이름(번호 이름 찾기 — 「과제1 …」 「프로그램 2 세부」)
    near: str = ""            # 단위·끝 꼴과 상관없이 수 바로 앞(또는 이름 바로 뒤 괄호 첫 수) 이름 — 줄임 이름 애매 판정용(_occ_names)


# 수 바로 앞 이름 낱말(붙거나 한 칸) — 「교내3」「혁신위 14(총장)」 의 교내·혁신위, 본문 「교내 3명」 의 교내
_NAME_BEFORE = re.compile(r"([가-힣]{2,12})[ \t]?$")
# 이름 뒤 수의 끝 — 다음 글자가 구분 기호·괄호·줄 끝일 때만(「교내3·」「14(총장)」「교외5)」). 「과제3 인재육성」「1. 」 처럼
# 낱말·마침표가 이어지면 번호일 수 있어 이름 수로 보지 않는다
_NAME_NUM_END = re.compile(r"[·/,，)\]）(（|;]|[ \t]*$|[ \t]*\n")


def _name_before(text: str, start: int) -> str:
    """start 앞 이름 낱말 — 수 바로 앞(붙거나 빈칸 하나)에 두 글자 넘는 한글 낱말이 있으면 그 낱말, 아니면 빈 글."""
    nm_ = _NAME_BEFORE.search(text[max(0, start - 14):start])
    return nm_.group(1) if nm_ else ""


def _draft_name_at(text: str, start: int) -> str:
    """본문 수 앞 이름 — 바로 앞 이름(「교내 3명」) 또는 이름 바로 뒤 괄호의 첫 수(「예산중복방지위원회(7명, 단장)」)."""
    nm_ = _name_before(text, start)
    if not nm_ and start > 0 and text[start - 1] in "(（":
        nm_ = _name_before(text, start - 1)
    return nm_


_OCC_NAMES: dict = {}                                  # id(occ) → (occ, 이름 모음) — 근거 묶음마다 한 번


def _occ_names(occ: dict) -> frozenset:
    hit = _OCC_NAMES.get(id(occ))
    if hit is not None and hit[0] is occ:
        return hit[1]
    # 애매 판정은 근거에서 수 바로 앞에 오는 모든 이름으로 — 「추진위원회 12명」「추진위원 5명」 처럼 셈 단위가 붙은 이름도(보안 검토 28)
    names = frozenset(n_ for os_ in occ.values() for o in os_ for n_ in (o.near, o.name) if n_)
    if len(_OCC_NAMES) >= 8:
        _OCC_NAMES.pop(next(iter(_OCC_NAMES)))
    _OCC_NAMES[id(occ)] = (occ, names)
    return names


_OCC_EV: dict = {}                                     # id(occ) → (occ, 근거 글을 이은 것) — 줄임 맞춤의 「온이름이 근거에 있나」 확인용


def _occ_register(occ: dict, evidence_texts) -> dict:
    if _OCC_EV.get(id(occ), (None,))[0] is not occ:
        if len(_OCC_EV) >= 8:
            _OCC_EV.pop(next(iter(_OCC_EV)))
        _OCC_EV[id(occ)] = (occ, "\n".join(str(e or "") for e in evidence_texts or []))
    return occ


def _name_refers(draft: str, ev_name: str, occ: dict) -> bool:
    """본문 이름이 근거 이름+수의 그 이름인가 — 정확히 같거나, 정해진 줄임 꼴 하나: 근거 이름이 「…위」 이고 본문이 정확히 「원회」 를 더한 것
    (「예산중복방지위」 → 「예산중복방지위원회」, 12-29 v4 1230 요청 4). 줄임 맞춤은 (가) 본문 온이름이 근거 어디에도 그대로 나오지 않고
    (나) 근거에서 수 바로 앞에 오는 이름들(셈 단위 유무와 상관없이) 가운데 본문 온이름과 같거나 그 앞이 되는 이름이 그 줄임 하나일 때만
    (보안 검토 28: 「추진위원회 12명」「추진위원 5명」 이 있어도 「추진위 9」 로 받던 것). 근거 글을 모르면 줄임 맞춤 안 함."""
    if not draft or not ev_name:
        return False
    if draft == ev_name:
        return True
    if not (len(ev_name) >= 3 and ev_name.endswith("위") and draft == ev_name + "원회"):
        return False
    reg = _OCC_EV.get(id(occ))
    if reg is None or reg[0] is not occ or draft in reg[1]:
        return False
    names = _occ_names(occ)
    return draft not in names and sum(1 for n in names if draft.startswith(n)) == 1


# 월·일 날짜 — 「10월 11일」「10. 11.」「2026.10.11」
_DATE_ANCHOR = re.compile(r"(?<![\d.])(0?[1-9]|1[0-2])\s*(?:월\s*(0?[1-9]|[12]\d|3[01])\s*일|\.\s*(0?[1-9]|[12]\d|3[01])\s*\.(?!\d))")


def _date_before(text: str, start: int, window: int, memo: dict | None = None) -> str:
    """숫자 앞 같은 줄 window 글자 안의 가장 가까운 월·일 — 날짜별 기록 줄(「10월 11일 … 참여 9명」)은 그 날짜가 대상이다."""
    ls = max(text.rfind("\n", max(0, start - window - 1), start) + 1, 0) if memo is None else _line_bounds(text, start, memo)[0]
    seg = text[max(ls, start - window):start]
    last = None
    for m in _DATE_ANCHOR.finditer(seg):
        last = m
    return f"{int(last.group(1))}.{int(last.group(2) or last.group(3))}" if last else ""


def _occurrences(evidence_texts: list[str]) -> dict[str, list[_Occ]]:
    """근거 글의 맨숫자(억·만 같은 큰 단위가 붙지 않은 것) 자리마다 (값, 셈 단위, 둘레 낱말, 담당자 글인가).
    근거 글마다 한 번 만든 색인을 기억한다(_occ_one) — 관문을 부를 때마다 같은 근거(작업본 글 20만 자)를 처음부터 다시 훑어
    칸 하나에 수 초, 그동안 다른 화면 요청까지 붙잡았다(12-10 v4 10회차 요청 16: 수치 관문 352초)."""
    idx: dict[str, list[_Occ]] = {}
    seen: set[tuple[bool, str]] = set()
    for ev in evidence_texts:
        is_given = isinstance(ev, Given)
        if (is_given, str(ev or "")) in seen:
            continue                                  # 같은 근거 글이 두 번(작업본 글·요청 시작 때 글) — 자리가 같아 판정이 같다
        seen.add((is_given, str(ev or "")))
        for v, occs in _occ_one(str(ev or ""), is_given):
            idx.setdefault(v, []).extend(occs)
    return idx


_NONSPACE = re.compile(r"\S")


@lru_cache(maxsize=48)
def _occ_one(text: str, is_given: bool) -> tuple:
    """근거 글 하나의 숫자 자리 색인 — ((값, (자리…)), …). 기억하는 것은 숫자와 둘레 낱말뿐이라 가볍다."""
    import bisect
    idx: dict[str, list[_Occ]] = {}
    src = _LIST_MARKER.sub("\n", text)
    nl = [i for i, ch in enumerate(src) if ch == "\n"]
    memo: dict = {"nl": nl}
    lead: dict[int, str] = {}                         # 줄 시작 → 그 줄 앞머리(공백 뗀 앞 몇 글자) — 숫자마다 줄을 통째로 자르지 않게
    first: dict[int, int] = {}
    for m in _NUM_UNIT.finditer(src):
        if m.group(2):
            continue
        k_ = bisect.bisect_left(nl, m.start())
        ls = nl[k_ - 1] + 1 if k_ else 0
        if ls not in lead:
            fm = _NONSPACE.search(src, ls)
            first[ls] = fm.start() if fm else len(src)
            lead[ls] = src[first[ls]:first[ls] + 64]
        head0 = lead[ls] if first[ls] < m.start() else ""            # 숫자 앞에 글이 없으면 앞머리도 없다
        unit = _counter_at(src, m.end(), memo)
        if unit and src[m.end(1):m.end(1) + 1].isspace() and unit not in _SPACED_COUNTERS:
            # 숫자와 띄어 쓴 다음 낱말(「+31,600 대경권」「181 실적:」)은 셈 단위가 아니다 — 단위로 읽어 본문의 「31,600명」 을
            # 단위가 다르다며 막고 「확인 필요」 로 바꿨다(12-12 v4 회차 12: 자료에 있는 값이 비었다)
            unit = ""
        name = ""
        label = _name_before(src, m.start(1)) if m.group(1) in ("1", "2") and not unit else ""   # 번호 이름 찾기용(근거 전체에서 본다)
        if (not unit and "." not in m.group(1) and "," not in m.group(1) and not _YEAR_LIKE.match(m.group(1))
                and _NAME_NUM_END.match(src, m.end(1))):
            name = _name_before(src, m.start(1))
            if name and src[m.end(1):m.end(1) + 1] in ")）]":
                # 닫는 괄호로 끝나면 앞에 열린 괄호가 있어야 한다(「(교학부총장, 교내3·교외5)」) — 「추진전략 3) …」 같은 목록 번호는 아니다
                w_ = src[max(ls, m.start() - 200):m.start()]
                if max(w_.rfind("("), w_.rfind("（"), w_.rfind("[")) <= max(w_.rfind(")"), w_.rfind("）"), w_.rfind("]")):
                    name = ""
        occ = _Occ(m.group(1).replace(",", ""), unit, frozenset(_near_words(src, m.start(), m.end(), unit, memo=memo)),
                   is_given or lead[ls].startswith("◇ 집계"),
                   head0.startswith("|"), _date_before(src, m.start(), 40, memo),
                   head0.startswith("[셈]") and "항목 수" in src[ls:m.start()], name, label, _draft_name_at(src, m.start(1)))
        idx.setdefault(occ.value, []).append(occ)
    return tuple((v, tuple(o)) for v, o in idx.items())


# 흔한 셈 단위 — 사람·횟수·날짜처럼 여러 사실에 두루 쓰여, 근거에 한 번만 나와도 다른 맥락의 값일 수 있다(맥락 대조를 그대로 한다)
_COMMON_COUNTERS = frozenset("명 회 건 개 곳 일 주 시간 개월 년 월 차 번 개사 팀 학점 과목 점 배 분 세 살 쪽 장 권 대 종 학년 학기 기 반 층 호".split())


def _context_fail(src: str, m: re.Match, occ: dict[str, list[_Occ]], small: bool) -> str | None:
    """맥락이 맞지 않으면 그 수치의 글(「2학년」), 맞으면 None. 금액·%·큰 단위가 붙은 수는 보지 않는다(예전 판정)."""
    if m.group(2):
        return None
    surface = m.group(1).replace(",", "")
    unit = _counter_at(src, m.end())
    if (unit and src[m.end(1):m.end(1) + 1].isspace() and unit not in _SPACED_COUNTERS
            and _COUNTER_RUN.match(src, m.end())):
        # 숫자와 띄어 쓴 다음 낱말(표 머리 단위 말고 글에 이어진 낱말)이 셈 단위 목록 밖이면 — 「과제3」 처럼 앞 이름에 붙은 번호이거나,
        # 근거에도 같은 수 뒤에 같은 낱말이 있을 때만 통과(12-23 v4 재회차 요청 20: 자료에 글자 그대로 있는 「과제3 인재육성」 이 막혀
        # 서브가 7분 쓴 과제1 전체가 버려짐). 그 밖은 단위로 보고 그대로 견준다 — 띄어 쓰기만으로 관문을 빠져나가지 않게(보안 검토)
        # 「자율성과지표-2 마이크로디그리」 처럼 줄표로 이은 번호도 앞 이름에 붙은 번호다(12-25 v4 1224b 요청 34: 표 제목이 「지표-[확인 필요]」 로)
        label_ = m.start(1) > 0 and bool(re.match(r"[가-힣A-Za-z]", src[m.start(1) - 1])
                                         or (m.start(1) > 1 and src[m.start(1) - 1] in "-–" and re.match(r"[가-힣A-Za-z]", src[m.start(1) - 2])))
        same_ = any(not o.unit and unit in o.words for o in occ.get(surface, []))
        if label_ or same_:
            return None
    if not unit:
        q_ = _qualifier_at(src, m.end())
        if q_:
            # 「9누적」·열 머리 「건수(누적)」 아래 「9」 — 꾸밈말은 단위가 아니어서 단위 비교는 하지 않지만, 단위 없는 작은 수로 그냥
            # 넘기면 지어낸 값이 빠져나간다(12-26 보안 검토). 근거에 같은 수가 둘레 낱말이 겹치거나 담당자 값·표 칸으로 있을 때만 통과
            found_q = occ.get(surface, [])
            if found_q and not small:
                return None                                          # 큰 수는 근거에 같은 수가 있으면(예전 단위 없는 수처럼)
            words_ = _near_words(src, m.start(), m.end(), q_)
            date_ = _date_before(src, m.start(), 40)
            for o in found_q:
                if date_ and o.date and date_ != o.date and not o.given:
                    continue                                         # 다른 날짜의 기록 값(옆 갈래와 같게)
                if o.given or (words_ & o.words):
                    return None
            return m.group(1) + q_
    if small and not unit and _alone_in_cell(src, m.start(1), m.end(1)):
        # 단위를 읽을 수 없는 표 칸(수 하나만 든 칸)의 작은 수 — 예전에는 그냥 통과했다(보안 검토 27). 근거에 같은 수가 있어야.
        # 날짜·이름이 함께 든 칸(「2026. 8. 5.(수)」)은 예전대로
        return None if occ.get(surface) else m.group(1)
    if not unit or unit == "%" or unit.startswith("원") or _pct_after(src, m.end()) or _money_value(src, m, draft=True):
        return None
    label = m.group(1) + unit
    found = occ.get(surface, [])
    if small:
        words = _near_words(src, m.start(), m.end(), unit)
        draft_name = _draft_name_at(src, m.start(1))
        date = _date_before(src, m.start(), 40)
        wide = None
        for o in found:
            if date and o.date and date != o.date and not o.given:
                continue                                             # 다른 날짜의 기록 값(「9월 13일 9명」 ← 근거 「10월 11일 … 참여 9명」)
            if o.unit and _same_counter(o.unit, unit) and (o.given or (words & o.words) or (date and date == o.date)):
                return None
            if o.unit and o.count_line and _same_counter(o.unit, unit):
                # 목록 항목 수(코드가 센 값)는 쓴 줄 전체를 둘레로 — 「…까지 총 4회 실시함」 의 대상 낱말(봉사활동)은 줄 앞쪽에 있다(12-06 828)
                if wide is None:
                    wide = _near_words(src, m.start(), m.end(), unit, before=200, after=200)
                if wide & o.words:
                    return None
            if not o.unit and (o.cell or o.given) and (words & o.words):   # 단위 없는 표 칸·집계 줄은 행·열·항목 이름이 겹칠 때만
                return None
            if (not o.unit and o.name and _name_refers(draft_name, o.name, occ)
                    and not any(any(x.label == n_ for x in occ.get("1", ())) and any(x.label == n_ for x in occ.get("2", ()))
                                for n_ in {o.name, draft_name})):   # 번호 이름 거름은 근거 이름·본문 이름 둘 다(보안 검토 28)
                # 메모·요약의 「이름+수」(「교내3·교외5」) — 본문이 같은 이름 바로 뒤에 수+셈 단위로 썼으면(「교내 3명」) 그 수의 근거.
                # 이름이 같아야 하고, 근거 쪽은 이름 뒤 수가 구분 기호·괄호·줄 끝으로 끝나며 번호 이름(1·2 가 다 있음)이 아니어야 한다
                # (12-28 v4 1229 요청 31: 「교내 [확인 필요]」). 금액·%·연도는 여기까지 오지 않는다. 번호 이름은 근거 전체에서 그 이름 바로
                # 뒤에 1 과 2 가 모두 있으면(「과제1 … 과제2」「프로그램 1·2」)
                return None
        # 근거에서 이 단위가 늘 이 수와만 쓰였으면(「4트랙」 뿐) 다른 맥락의 값과 헷갈릴 일이 없다 — 12-24 v4 회차 요청 4: 키워드만 늘어놓은
        # 메모 「…코어기업 JD, 4트랙 12MD…」 에 둘레 낱말이 겹치지 않아 「4트랙」 을 두 번 막았다. 「명」 처럼 여러 수와 쓰인 단위는 그대로 견준다
        same_unit = [(k, o) for k, os_ in occ.items() for o in os_ if o.unit and _same_counter(o.unit, unit)]
        if (unit not in _COMMON_COUNTERS and same_unit and all(k == surface for k, _ in same_unit)
                and any(o.unit == unit for _, o in same_unit)):
            return None
        return label
    if not found or any(not o.unit or _same_counter(o.unit, unit) for o in found):
        return None                                                  # 단위 환산으로 맞은 값(근거 쪽 맨숫자 없음)·단위 없는 근거 값은 예전처럼
    return label


FLAG = "(근거 확인 필요)"

# ---------------------------------------------------------------- 셈으로 나온 값
# 담당자가 준 값(월급·생년월)을 규정의 식에 넣어 셈한 결과는 근거 글에 없다. 셈을 「식 = 결과」 로 보이면 여기서 다시 셈해
# 맞을 때만 결과를 근거 있는 값으로 본다 — 틀린 셈의 결과와, 식의 근거 없는 항(지어낸 월급 등)은 그대로 표시된다(11-06 명예퇴직금 계산).
_OPERAND = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?:조|억|천만|백만|십만|만|천)?\s*(?:원|%|퍼센트|개월|월|년|명|일|배|회|주|시간|건|개|곳|팀|학점)?"
# 이어진 금액(「1억 800만」)은 앞 덩이가 큰 단위로 끝날 때만 잇는다 — 숫자를 여러 갈래로 나눠 보는 되짚기 폭주(ReDoS)를 막는다
_BIG = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s?(?:조|억|천만|백만|십만|만|천)"
# 항 앞 연도 이름표 — 「'26년 8백만원 + '27년 11백만원 = 19백만원」「1차년도 8 + 2차년도 11」. 이름표 때문에 식으로 읽지 못해 맞는 합계가
# 가려졌다(12-28 v4 1228 요청 18). 이름표 바로 뒤(빈칸·쌍점 뒤)는 수여야 한다(「2026년+3년」 같은 날짜 셈은 이름표가 아니다). 셈할 때는 지운다(_unlabel)
_CALC_LABEL = r"(?:['’‘]\d{2}[ \t]?년도?|(?:19|20)\d{2}[ \t]?년도?|\d{1,2}[ \t]?차[ \t]?년도?)[ \t]*(?:[:：][ \t]*)?(?=\d)"
_CALC_LABEL_RX = re.compile(_CALC_LABEL)
_RESULT = r"(?:" + _BIG + r"\s?)*" + _OPERAND           # 셈 결과(「= 19백만원」)에는 이름표를 붙이지 않는다
_AMOUNT = r"(?:" + _CALC_LABEL + r")?" + _RESULT
_OP = r"\s*[×xX*÷/+\-−]\s*"
# 셈 앞에 같은 줄의 연산 기호(줄 머리 글머리표 「* 」「- 」는 아님, 사이에 「주」「/일」 같은 짧은 글)나 닫는 괄호가 붙어 있으면 그 셈은 앞에서 이어진 것이다 — 꼬리만 다시 셈해 맞는 값
# (800,000·28·33.3)을 틀린 값(40·9·1)으로 바꿨다(12-27 규정 QA 전수조사)
_CHAIN_TAIL = re.compile(r"(?:\S[ \t]*[×xX*÷/+\-−][ \t]*[가-힣/()（）]{0,6}[ \t]*|[)）][ \t]*|\d[ \t]*[가-힣]{0,3}의[ \t]*)$")   # 「9명의 1/2」 도 앞 수가 셈에 든다
_CALC = re.compile(r"(" + _AMOUNT + r"(?:" + _OP + _AMOUNT + r")+)\s*[=＝]\s*(?:약\s*)?(" + _RESULT + r")")
# 기간 셈 — 「2034년 3월 ~ 2035년 8월 = 18개월」
_SPAN = re.compile(r"((?:19|20)\d{2})\s*년\s*(\d{1,2})\s*월(?:\s*\d{1,2}\s*일)?\s*(?:부터|~|∼|-|－|에서)\s*"
                   r"((?:19|20)\d{2})\s*년\s*(\d{1,2})\s*월(?:\s*\d{1,2}\s*일)?\s*(?:까지)?\s*[=＝:]?\s*(?:약\s*)?(\d+)\s*개월")


# 날짜 더하기·빼기 — 「2014년 3월 + 20년 = 2034년 3월」 「1970년 7월 + 65세 = 2035년 7월」
_DATE_ADD = re.compile(r"((?:19|20)\d{2})\s*년(?:\s*(\d{1,2})\s*월)?(?:\s*\d{1,2}\s*일)?(?:생)?\s*([+\-−])\s*(?:만\s*)?(\d{1,3})\s*(?:년|세|살)"
                       r"(?:\s*(\d{1,2})\s*개월)?\s*[=＝]\s*((?:19|20)\d{2})\s*년(?:\s*(\d{1,2})\s*월)?")


def wrong_dates(text: str) -> list[tuple[int, int]]:
    """틀린 날짜 셈의 결과 자리 — 연도는 수치 점검에서 빼므로 셈으로 적힌 것만 따로 맞춰 본다."""
    bad = []
    for m in _DATE_ADD.finditer(text or ""):
        y, mo = int(m.group(1)), int(m.group(2) or 0)
        sign = -1 if m.group(3) in "-−" else 1
        n, extra = int(m.group(4)), int(m.group(5) or 0)
        months = y * 12 + (mo or 1) - 1 + sign * (n * 12 + extra)
        want_y, want_m = divmod(months, 12)
        got_y, got_m = int(m.group(6)), int(m.group(7) or 0)
        if got_y != want_y or (mo and got_m and got_m != want_m + 1):
            bad.append((m.start(6), m.end()))
    return bad


def _unlabel(s: str) -> str:
    """셈 글에서 항 앞 연도 이름표(「'26년 」「1차년도 」)를 지운 것 — 이름표의 수는 항이 아니다."""
    return _CALC_LABEL_RX.sub(" ", s)


def _amount_value(s: str):
    """「3억 3,750만 원」·「75%」·「18개월」 의 값(Fraction) — 이어진 단위는 합산, % 는 100 으로 나눈다."""
    from fractions import Fraction
    s = _unlabel(s)
    total, pct, any_ = Fraction(0), False, False
    for m in _NUM_UNIT.finditer(s):
        total += Fraction(m.group(1).replace(",", "")) * _UNIT_VALUE.get(m.group(2) or "", 1)
        any_ = True
    if not any_:
        return None
    if re.search(r"%|퍼센트", s):
        pct = True
    return total / 100 if pct else total


def _eval_calc(expr: str):
    from fractions import Fraction
    parts = re.split(r"\s*([×xX*÷/+\-−])\s*", _unlabel(expr).strip())
    vals, ops = [], []
    for i, p in enumerate(parts):
        if i % 2:
            ops.append(p)
        else:
            v = _amount_value(p)
            if v is None:
                return None
            vals.append(v)
    # 곱·나눗셈 먼저
    acc, out_ops, cur = [], [], vals[0]
    for op, v in zip(ops, vals[1:]):
        if op in "×xX*":
            cur = cur * v
        elif op in "÷/":
            if v == 0:
                return None
            cur = cur / v
        else:
            acc.append(cur); out_ops.append(op); cur = v
    acc.append(cur)
    res = acc[0]
    for op, v in zip(out_ops, acc[1:]):
        res = res + v if op == "+" else res - v
    return res


def _calc_iter(src: str):
    """셈 줄만 — 400자 넘는 줄은 보지 않는다(검사 시간 상한)."""
    pos = 0
    for line in src.split("\n"):
        if len(line) <= 400 and ("=" in line or "＝" in line):
            for m in _CALC.finditer(line):
                yield _Shift(m, pos)
        pos += len(line) + 1


class _Shift:
    """줄 안 일치를 글 전체 자리로 옮긴 것."""
    def __init__(self, m, off):
        self._m, self._o = m, off

    def group(self, i):
        return self._m.group(i)

    def start(self, i=0):
        return self._m.start(i) + self._o

    def end(self, i=0):
        return self._m.end(i) + self._o


_PCT_CELL = re.compile(r"^\s*(\d{1,3}(?:\.\d+)?)\s*(%)?\s*$")
_CELL_NUM = re.compile(r"(?<![\d.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")


def _row_ratios(src: str) -> tuple[list[tuple[int, int]], set[str]]:
    """표 한 행에서 비율 칸(「90.0%」, 또는 열 머리가 「달성률(%)」·「비율」 인 칸의 수)이 같은 행의 다른 두 수의 a/b×100 과
    보인 자릿수까지 맞으면 셈한 값으로 본다 — 실적 9건·목표 10건의 달성률 90.0% 를 근거 없는 수로 막던 것(11-21 결과보고서 3차).
    두 수 자체는 따로 대조된다."""
    spans: list[tuple[int, int]] = []
    vals: set[str] = set()
    pos = 0
    for line in src.split("\n"):
        ls, pos = pos, pos + len(line) + 1
        if not line.lstrip().startswith("|") or line.count("|") < 3:
            continue
        cells, at = [], ls
        for part in line.split("|"):
            cells.append((at, part))
            at += len(part) + 1
        # 비율 칸 = 「%」 가 붙었거나 열 머리가 률·율·% 인 칸. 단위 없는 「300」「264」 도 수 모양은 같아 피연산자에서 빠지던 것(11-22 6차: 달성률 88.0% 막힘)
        pct = []
        for off, c in cells:
            m = _PCT_CELL.match(c)
            if m and (m.group(2) or re.search(r"%|률|율|비율", _table_head_cell(src, off + 1) or "")):
                pct.append((off, m))
        pct_offs = {off for off, _ in pct}
        nums = []
        for off, c in cells:
            m = _CELL_NUM.search(c)
            if m and off not in pct_offs:
                try:
                    nums.append(Decimal(m.group(0).replace(",", "")))
                except Exception:
                    pass
        if len(nums) < 2:
            continue
        for off, m in pct:
            p = Decimal(m.group(1))
            q = Decimal(1).scaleb(-len(m.group(1).partition(".")[2]))
            ok = any(b and abs((a / b * 100).quantize(q) - p) <= q / 2 + Decimal("0.0001")
                     for a in nums for b in nums if a is not b)
            if ok:
                spans.append((off + m.start(1), off + m.end(1)))
                vals.add(_fmt(p))
    return spans, vals


# 표 % 열(합계 대비 몫) 머리 — 「정원 비중」「구성비」「점유율」「비율(%)」
_SHARE_HEAD = re.compile(r"비중|비율|구성비|점유율|[(（]\s*%\s*[)）]")
_SHARE_NUM = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?")
_SHARE_MAX_COLS = 40


def _share_spans(src: str, term_ok) -> list[tuple[int, int]]:
    """본문 표의 % 열 칸(「정원 비중」 42.4) — 같은 행의 다른 수 열 값 ÷ 같은 열 합계 행 값 × 100 이 보인 자릿수 반올림으로 맞고, 맞는 열이
    하나뿐이며 그 두 값이 본 관문(term_ok)을 지날 때만 그 칸 자리. 합계 행의 100(.0) 은 그 % 열의 몫이 모두 한 열로 맞았고 그 열 합계가
    관문을 지날 때만. 합계 행이 없거나 둘 이상이면 판단하지 않는다(12-29 v4 1230 요청 9: 입학정원 917 ÷ 합계 2,161 = 42.4%)."""
    out: list[tuple[int, int]] = []
    pos, block = 0, []
    lines = []
    for line in src.split("\n"):
        lines.append((pos, line))
        pos += len(line) + 1
    tables, cur = [], []
    for ls, line in lines:
        if line.lstrip().startswith("|"):
            if not _SEP_ROW.fullmatch(line.strip()):
                cur.append((ls, line))
        elif cur:
            tables.append(cur)
            cur = []
    if cur:
        tables.append(cur)
    for rows in tables:
        if len(rows) < 3:
            continue
        grid = []
        for ls, line in rows:
            cells = [(ls + o, c) for o, c in _cells(line)]
            if line.rstrip().endswith("|") and cells and not cells[-1][1].strip():
                cells = cells[:-1]
            grid.append(cells)
        head = grid[0]
        w = len(head)
        if w > _SHARE_MAX_COLS or any(len(r) != w for r in grid):
            continue
        totals = [i for i, r in enumerate(grid[1:], 1) if _TOTAL_WORD.search(r[0][1].strip()[:_CELL_MAX])]
        if len(totals) != 1:
            continue
        ti = totals[0]
        pct_cols = [j for j in range(1, w) if _SHARE_HEAD.search(head[j][1][:_CELL_MAX])]
        if not pct_cols:
            continue

        def num(cell):
            off, c = cell
            st = c.strip()
            m_ = _SHARE_NUM.fullmatch(st.rstrip("%％ ").strip()) if len(st) <= 24 else None
            if not m_:
                return None
            at = off + (len(c) - len(c.lstrip()))
            return Decimal(m_.group(0).replace(",", "")), len(m_.group(2) or ""), at, at + len(m_.group(0))

        def gate_ok(cell) -> bool:
            n_ = num(cell)
            if not n_:
                return False
            mm = _NUM_UNIT.match(src, n_[2])
            return bool(mm) and mm.end(1) == n_[3] and term_ok(mm)

        for p in pct_cols:
            used, ok_rows = set(), []
            for i, r in enumerate(grid[1:], 1):
                if i == ti:
                    continue
                v = num(r[p])
                if not v:
                    continue
                q = Decimal(1).scaleb(-v[1])
                cands = []
                for j in range(1, w):
                    if j in pct_cols:
                        continue
                    a, t = num(r[j]), num(grid[ti][j])
                    if not a or not t or not t[0]:
                        continue
                    if abs((a[0] / t[0] * 100).quantize(q) - v[0]) <= q / 2:
                        cands.append(j)
                if len(cands) != 1:
                    continue
                j = cands[0]
                if gate_ok(r[j]) and gate_ok(grid[ti][j]):
                    used.add(j)
                    ok_rows.append((v[2], v[3]))
            if not ok_rows:
                continue
            out += ok_rows
            tv = num(grid[ti][p])
            if tv and tv[0] == 100 and len(used) == 1:
                out.append((tv[2], tv[3]))                 # 합계 행 100(.0)% — 몫이 모두 같은 열로 맞았다
    return out


# 근거에 원 단위로 다 적은 금액(「17,520,942,513원」) — 정수 억 반올림의 근거가 될 수 있는 값
_WON_FULL = re.compile(r"(?<![\d,.])(\d{1,3}(?:,\d{3}){2,}|\d{9,})[ \t]?원")


def _won_full_values(evidence_texts) -> frozenset:
    """근거에 원 단위로 다 적은 금액 가운데 억으로 나누어떨어지지 않는 실제 값(12-29 sec31)."""
    out = set()
    for t in evidence_texts or []:
        for m in _WON_FULL.finditer(str(t or "")):
            d = Decimal(m.group(1).replace(",", ""))
            if d % (10 ** 8):
                out.add(d)
    return frozenset(out)


def _rounded_money_spans(src: str, money_sorted: list, won_full=frozenset()) -> list[tuple[int, int]]:
    """본문의 큰 단위 금액(「175.2억」「72.5억」)이 근거 원 단위 금액을 보인 자릿수로 반올림한 값이면 그 자리 — 17,520,942,513원 → 175.2억.
    값 v 와 보인 마지막 자리 반 단위 h 로 [v − h, v + h) 안에 근거 금액이 있을 때만(12-29 v4 1230 요청 9). 금액 환산과 같은 길(_money_value).
    소수 자리를 보인 값이 기본 — 정수 「20억」 은 반 단위가 5천만이라 작업본 연도꼴 수(2,026백만)에 걸려 풀렸다. 정수 억은 반 단위(±0.5억) 안의
    근거 금액이 하나뿐이고 그것이 원 단위로 다 적은 실제 값(억으로 나누어떨어지지 않는 「4,126,000,000원」 꼴, _won_full_values)일 때만
    (175억 ← 17,520,942,513원). 백만원·천원 단위 근거·연도꼴 수는 이 길을 타지 않는다."""
    import bisect
    out = []
    if not money_sorted:
        return out
    for m in _NUM_UNIT.finditer(src):
        big = m.group(2)
        whole = "." not in m.group(1)
        if not big or _UNIT_VALUE.get(big, 1) < 10**4 or whole and (big != "억" or not won_full):
            continue                                       # 정수는 억만, 원 단위로 다 적은 근거가 있을 때만
        v = _money_value(src, m, draft=True)
        if not v:
            if _COUNTER_AFTER.match(src, m.end()) or _COUNTER_RUN.match(src, m.end()) and not src.startswith("원", m.end()):
                continue                                   # 「175.2만명」 처럼 셈 단위가 붙은 수는 금액이 아니다
            v = _fmt(Decimal(m.group(1).replace(",", "")) * _UNIT_VALUE[big])   # 「175.2억→135.5억」 — 원 없이 쓴 큰 단위 금액
        dec = len(m.group(1).partition(".")[2])
        h = Decimal(_UNIT_VALUE[big]) / 2 / (Decimal(10) ** dec)
        lo, hi = Decimal(v) - h, Decimal(v) + h
        k = bisect.bisect_left(money_sorted, lo)
        if whole:
            j = bisect.bisect_left(money_sorted, hi)
            if j - k == 1 and money_sorted[k] in won_full:
                out.append((m.start(1), m.end()))        # 반 단위 안 근거 금액이 그 하나뿐(둘 이상이면 어느 쪽인지 모른다)
            continue
        if k < len(money_sorted) and money_sorted[k] < hi:
            out.append((m.start(1), m.end()))
    return out


_SENT_PCT = re.compile(r"(\d{1,3}(?:\.\d{1,2})?)\s*%")
_SENT_NUM = re.compile(r"(?<![\d.])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d,])|(?<![\d.,])\d+(?:\.\d+)?(?![\d,.%])")


def _sentence_ratios(src: str) -> tuple[list[tuple[int, int]], set[str]]:
    """표 밖 문장에서 「사업비 120,000천원 대비 집행률 43.0%」 처럼 같은 문장의 다른 두 수의 a/b×100 과 보인 자릿수까지 맞는 비율 —
    표 행(_row_ratios)만 셈을 받아 결과보고서 본문의 집행률·달성률이 늘 「확인 필요」 가 되었다(12-12 결과보고서 A·B 집행률 ✗).
    셈은 코드가 검산하고, 두 수 자체는 따로 대조된다."""
    spans: list[tuple[int, int]] = []
    vals: set[str] = set()
    for seg in re.finditer(r"[^\n。]+?(?:[다임함음]\.|[.。](?=\s)|$|\n)", src):
        text, base = seg.group(0), seg.start()
        if text.lstrip().startswith("|"):
            continue
        pcts = list(_SENT_PCT.finditer(text))
        if not pcts:
            continue
        nums = []
        for m in _SENT_NUM.finditer(text):
            if any(m.start() == q.start(1) for q in pcts):
                continue
            try:
                nums.append(Decimal(m.group(0).replace(",", "")))
            except Exception:
                pass
        nums = [n for n in nums if n > 0]
        if len(nums) < 2:
            continue
        for m in pcts:
            p = Decimal(m.group(1))
            q = Decimal(1).scaleb(-len(m.group(1).partition(".")[2]))
            if any(a is not b and abs((a / b * 100).quantize(q) - p) <= q / 2 + Decimal("0.0001") for a in nums for b in nums):
                spans.append((base + m.start(1), base + m.end(1)))
                vals.add(_fmt(p))
    return spans, vals


_TOTAL_ROW = re.compile(r"^\s*(?:합\s*계|총\s*계|소\s*계|계|전\s*체|총\s*합)\s*$")


def _column_totals(src: str) -> tuple[list[tuple[int, int]], set[str]]:
    """표의 합계 행(첫 칸 「합계·계·소계」 이거나 마지막 행) 값이 같은 열 다른 자료 행들의 합과 맞으면 셈한 값으로 본다 —
    11-23 시연 04: 프로그램별 참여 인원은 넣고 합계 칸만 「확인 필요」 로 남았다(관문이 손셈으로 막을 것을 피함). 더하는 값들은 따로 대조된다.
    정수는 꼭 같아야, 소수(비율 합 100.0)는 보인 자릿수 반올림까지."""
    spans: list[tuple[int, int]] = []
    vals: set[str] = set()
    lines, pos = [], 0
    for line in src.split("\n"):
        lines.append((pos, line))
        pos += len(line) + 1
    blocks, cur = [], []
    for ls, line in lines:
        if line.lstrip().startswith("|") and line.count("|") >= 3:
            cur.append((ls, line))
        else:
            if cur:
                blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    for blk in blocks:
        rows = []
        for ls, line in blk:
            st_ = line.strip()
            if st_.startswith("|") and _SEP_ROW.fullmatch(st_):
                continue
            cells, at = [], ls
            for part in line.split("|")[1:]:
                at += 1
                cells.append((at, part))
                at += len(part)
            rows.append(cells)
        if len(rows) < 4:                                    # 머리 + 자료 둘 이상 + 합계
            continue
        data = rows[1:]
        tot_idx = [i for i, r in enumerate(data) if r and _TOTAL_ROW.match(r[0][1])] or [len(data) - 1]
        for ti in tot_idx:
            for j in range(1, len(data[ti])):
                off, c = data[ti][j]
                m = _CELL_NUM.search(c)
                if not m:
                    continue
                try:
                    v = Decimal(m.group(0).replace(",", ""))
                    adds = [Decimal(mm.group(0).replace(",", "")) for i, r in enumerate(data) if i not in tot_idx and j < len(r)
                            for mm in [_CELL_NUM.search(r[j][1])] if mm]
                except Exception:
                    continue
                if len(adds) < 2:
                    continue
                q = Decimal(1).scaleb(-len(m.group(0).partition(".")[2])) if "." in m.group(0) else Decimal(0)
                if abs(sum(adds, Decimal(0)) - v) <= q / 2 + (Decimal("0.0001") if q else 0):
                    spans.append((off + m.start(), off + m.end()))
                    vals.add(_fmt(v))
    return spans, vals


_PROSE_TOTAL = re.compile(r"(?:총|합계|합산|모두|전체|총액)[^\d\n|]{0,12}?(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+)(?![\d,.])")
_PARTICLE_TAIL = re.compile(r"(?:이다|이며|이고|이었다|입니다|임|으로|로|은|는|이|가|을|를|의|에|과|와|도|정도|규모|수준)?")
_COL_UNIT = re.compile(r"[(（]\s*(?:단위\s*[:：]?\s*)?([가-힣%]{1,4})\s*[)）]")
_CELL_WHOLE = re.compile(r"\s*(\d{1,3}(?:,\d{3})+|\d+)\s*([가-힣%]{0,4})\s*")


def _prose_table_total_spans(src: str, term_ok) -> list[tuple[int, int]]:
    """표 바로 앞뒤 글줄(셋 안)의 「총·합계 N단위」 가 그 표 한 열 자료 행(합계 행 빼고, 둘 이상) 합과 꼭 같은 자리 — _column_totals 의 글 꼴
    (12-30 v4 1231 요청 29: 「2차년도 예산은 총 28백만원」 뒤 표의 5·3·20 이 가려져 「총 [확인 필요]」 가 남았다).
    닫힌 쪽으로만(보안 검토 12-30): 그 열의 자료 행이 모두 수 하나뿐인 칸이고 단위(칸 단위, 없으면 머리 「(백만원)」)가 모두 같으며,
    글의 수 바로 뒤 단위가 그 단위로 시작하고, 더하는 칸이 모두 본 관문(term_ok)을 지날 때만. 값을 전역으로 허용하지 않고 그 자리 하나만."""
    out: list[tuple[int, int]] = []
    lines, pos = [], 0
    for line in src.split("\n"):
        lines.append((pos, line))
        pos += len(line) + 1
    is_tbl = [ln.lstrip().startswith("|") and ln.count("|") >= 3 for _p, ln in lines]
    i = 0
    while i < len(lines):
        if not is_tbl[i]:
            i += 1
            continue
        j = i
        while j < len(lines) and is_tbl[j]:
            j += 1
        rows = []                                            # [[(칸 시작, 칸 글)]]
        for p0, ln in lines[i:j]:
            if _SEP_ROW.fullmatch(ln.strip()):
                continue
            cells, at = [], p0
            for part in ln.split("|")[1:-1] if ln.rstrip().endswith("|") else ln.split("|")[1:]:
                at += 1
                cells.append((at, part))
                at += len(part)
            rows.append(cells)
        cols: list[tuple[str, Decimal, list]] = []           # (단위, 합, 칸 수 자리들)
        if len(rows) >= 3:
            head, data = rows[0], [r for r in rows[1:] if r and not _TOTAL_ROW.match(r[0][1])]
            for k in range(1, len(head)):
                hu = _COL_UNIT.search(head[k][1])
                unit, acc, terms, ok_ = None, Decimal(0), [], len(data) >= 2
                for r in data:
                    if k >= len(r) or not ok_:
                        ok_ = False
                        break
                    st_, txt_ = r[k]
                    cm = _CELL_WHOLE.fullmatch(txt_)
                    u_ = (cm.group(2) if cm else "") or (hu.group(1) if hu else "")
                    if not cm or not u_ or (unit is not None and u_ != unit):
                        ok_ = False
                        break
                    unit = u_
                    nm_ = next((x for x in _NUM_UNIT.finditer(src, st_, st_ + len(txt_))), None)
                    if nm_ is None:
                        ok_ = False
                        break
                    acc += Decimal(cm.group(1).replace(",", ""))
                    terms.append(nm_)
                if ok_ and unit:
                    cols.append((unit, acc, terms))
        if cols:
            near = [x for x in list(range(max(0, i - 3), i)) + list(range(j, min(len(lines), j + 3))) if not is_tbl[x]]
            for x in near:
                p0, ln = lines[x]
                for m in _PROSE_TOTAL.finditer(ln):
                    try:
                        v = Decimal(m.group(1).replace(",", ""))
                    except Exception:
                        continue
                    tm_ = re.match(r"\s*([가-힣%]+)", ln[m.end(1):])
                    tok_ = tm_.group(1) if tm_ else ""
                    if tm_ and re.match(r"\s*(?:[십백천만억조]|원)", ln[m.end(1) + tm_.end():]):
                        continue                                 # 「28천 만원」 — 띄어 쓴 뒤에 크기·돈 단위가 이어지면 그 단위로 읽힌다(보안 검토 12-30)
                    for unit, acc, terms in cols:
                        # 단위 낱말 전체가 그 단위(+ 조사·끝말)일 때만 — 「천」 과 「천만원」, 「개」 와 「개월」 처럼 앞머리만 같은 단위는 아니다(보안 검토 12-30)
                        if v == acc and tok_.startswith(unit) and _PARTICLE_TAIL.fullmatch(tok_[len(unit):]) \
                                and all(term_ok(t) for t in terms):
                            out.append((p0 + m.start(1), p0 + m.end(1)))
                            break
        i = j
    return out


_DIFF_NUM = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d,])|(?<![\d.,])\d+(?:\.\d+)?(?![\d,])")
_DIFF_SIGN = re.compile(r"(?:[+＋△▲▼↑↓]\s*|(?<=[(（|\s])[\-−–])$")      # 빼기표는 「(」「|」·빈칸 바로 뒤에 수와 붙은 것만(목록·범위 「-」 제외)
_DIFF_AFTER = re.compile(r"^\s*(?:%\s*p|pp|포인트|[가-힣%]{0,3}\s*(?:증가|감소|증감|확대|축소|차이|상승|하락|향상))")
_DIFF_BEFORE = re.compile(r"(?:증가|감소|증감|확대|축소|차이|상승|하락|향상|순증|순감)\s*[:：]?\s*$")
_DIFF_UNIT = re.compile(r"\s*(%\s*p|pp|포인트|%|[가-힣]{1,2})")


def _diff_unit(line: str, end: int) -> str:
    """수 뒤 단위 — %p·포인트는 % 와 같은 갈래로 본다. 단위 없으면 빈 글."""
    u = _DIFF_UNIT.match(line, end)
    if not u:
        return ""
    w = re.sub(r"\s+", "", u.group(1))
    return "%" if w in ("%p", "pp", "포인트", "%") else (w if re.fullmatch(r"명|개|원|건|과|회|년|억|만|천|팀|곳|개소|학과|과목", w) else w[:1])


def _differences(src: str) -> list[tuple[int, int, str, str, int, int]]:
    """증감 값 — 「26.7%→30.3%(+3.6%p)」「576명 | 627명 | +51명」 처럼 늘고 준 폭을 적은 수가 앞선 같은 단위 두 수의 차와
    보인 자릿수까지 맞는 자리 (시작, 끝, 피연산자1, 피연산자2). 셈 결과를 근거 없는 수로 보고 「확인 필요」 로 바꾸던 것(12-23 v4 재회차).
    부호·「%p·증가·감소」 표시가 붙은 수만, 피연산자는 같은 줄 앞쪽의 같은 단위 수 가운데 가까운 셋 안의 짝(증감 표시가 붙은 수·연도는 빼고),
    받는 쪽(_rewrite_unsupported)이 두 피연산자가 근거에 있을 때만 그 자리 하나를 셈으로 본다(값을 전역으로 허용하지 않는다, 보안 검토 12-23)."""
    out: list[tuple[int, int, str, str, int, int]] = []
    pos = 0
    for line in src.split("\n"):
        ls, pos = pos, pos + len(line) + 1
        ms = list(_DIFF_NUM.finditer(line))
        if len(ms) < 3 or len(ms) > 60:                     # 수가 아주 많은 줄은 짝 셈이 커진다 — 그런 줄은 증감 셈을 받지 않는다
            continue
        info = []
        for m in ms:
            try:
                v = Decimal(m.group(0).replace(",", ""))
            except Exception:
                continue
            before, after = line[max(0, m.start() - 8):m.start()], line[m.end():m.end() + 10]
            marked = bool(_DIFF_SIGN.search(before) or _DIFF_AFTER.match(after) or _DIFF_BEFORE.search(before))
            year = bool(re.fullmatch(r"(?:19|20)\d{2}", m.group(0))) or bool(re.match(r"\s*년", after))
            info.append((m, v, marked, year, _diff_unit(line, m.end())))
        for k, (m, v, marked, _, unit) in enumerate(info):
            if not marked or v == 0:
                continue
            q = Decimal(1).scaleb(-len(m.group(0).partition(".")[2])) if "." in m.group(0) else Decimal(0)
            ops = [(mm, d) for mm, d, mk, yr, u in info[:k] if not mk and not yr and u == unit][-3:]
            for i, (ma, a) in enumerate(ops):
                hit = next(((ma, mb) for mb, b in ops[i + 1:]
                            if a != b and abs(abs(a - b) - v) <= q / 2 + (Decimal("0.0001") if q else 0)), None)
                if hit:
                    out.append((ls + m.start(), ls + m.end(), hit[0].group(0).replace(",", ""), hit[1].group(0).replace(",", ""),
                                ls + hit[0].start(), ls + hit[1].start()))
                    break
    return out


_YEAR_RANGE_N = re.compile(r"((?:19|20)\d{2})\s*(?:년)?\s*[~∼〜\-–]\s*((?:19|20)?\d{2})\s*년?[^\d\n]{0,12}?(\d{1,2})\s*(?:년|개년)")


_CALC_CUT_BEFORE = re.compile(r"(?:[−\-–—×*÷/✕△▲▽▼+＋]|[(（][ \t]*[−\-–△▲▽▼][ \t]*[)）])[ \t(（]*$")


def _calc_cut_before(src: str, start: int) -> bool:
    """셈 식 바로 앞(빈칸·여는 괄호 건너)이 연산자·음수 표시면 True — 식의 앞부분이 빠졌다. 줄머리 글머리표 「- 」 는 아니다."""
    seg = src[max(0, start - 8):start]
    cm = _CALC_CUT_BEFORE.search(seg)
    if not cm:
        return False
    nxt = src[max(0, start - 8) + cm.start() + 1:start][:1]
    if seg[cm.start():cm.start() + 1] in "-–—" and nxt and nxt in " \t":   # 부호 뒤에 실제 빈칸이 있어야 글머리표(「-10,000 + …」 는 음수)
        ls = src.rfind("\n", 0, start) + 1
        if not src[ls:max(0, start - 8) + cm.start()].strip():
            return False                               # 줄머리 「- 」 글머리표
    return True


# 비율 식의 백분율 상수 — 「917÷2,161×100=42.4%」「60/80×100=75%」 의 ×100. 면제는 결과가 % 이고 식 꼴이 「근거 수(들) ÷ 근거 수(들) × 100」
# (상수 아닌 근거 항 둘 이상, 나누기 하나 이상, ×100 정확히 한 번, 식에 단위 없음)일 때 그 식 안 100 자리만(12-29 보안 검토 29). 그 밖의 식은 100 까지
# 모든 항이 근거 수여야 한다
_CALC_X100 = re.compile(r"[×xX*][ \t]*(100)(?![\d.,])")
_CALC_PLAIN = re.compile(r"[\d,.\s×xX*÷/()]+")


def _pct_formula(m, ev_nums) -> bool:
    """셈 일치 m 이 근거 수끼리의 백분율 식인가 — 결과 % ·퍼센트, 식은 수·곱하기·나누기·괄호만, ×100 한 번, 나머지 항은 둘 이상 모두 근거 수."""
    if ev_nums is None:
        return False
    expr, res = m.group(1), m.group(2)
    if re.sub(r"[\d,.\s]", "", res) not in ("%", "퍼센트") or not _CALC_PLAIN.fullmatch(expr):
        return False
    x = list(_CALC_X100.finditer(expr))
    if len(x) != 1:
        return False
    rest = expr[:x[0].start()] + expr[x[0].end():]
    terms = _NUMBER.findall(rest)
    return (len(terms) >= 2 and ("÷" in rest or "/" in rest)
            and all(t.replace(",", "") in ev_nums for t in terms))


def _calc_consts(m, ev_nums) -> list[tuple[int, int]]:
    """근거 수끼리의 백분율 식(_pct_formula)이 맞게 셈해졌을 때 그 식 안 ×100 의 100 자리. 아니면 빈 목록."""
    if not _pct_formula(m, ev_nums):
        return []
    b = m.start(1)
    return [(b + c.start(1), b + c.end(1)) for c in _CALC_X100.finditer(m.group(1))]


def derived_spans(text: str, ev_years=None, ev_units=None, ev_nums=None) -> tuple[list[tuple[int, int]], set[str]]:
    """맞게 셈한 결과의 자리와 값 — (결과 글의 (시작, 끝) 목록, 결과 정준값). 반올림(「약」)은 0.5% 까지 같은 값으로 본다.
    ev_years(근거에 있는 연도)를 주면 연도 범위 햇수는 범위 양 끝이 근거에 있을 때만 — 연도는 수치 대조에서 빠져 지어낸 범위로 통과하지 않게."""
    from fractions import Fraction
    spans: list[tuple[int, int]] = []
    vals: set[str] = set()
    src = text or ""
    for m in _calc_iter(src):
        got, want = _eval_calc(m.group(1)), _amount_value(m.group(2))
        if got is None or want is None:
            continue
        if _calc_cut_before(src, m.start()):
            continue                                   # 식이 앞에서 잘렸다 — 「(△) 10 + 65 = 75」「100 − 10 + 65」 의 앞부분이 빠진 채 셈(12-28 보안 검토 13)
        if abs(want - got) <= max(abs(got) / 200, 0.5):
            spans.append((m.start(2), m.end(2)))
            spans += _calc_consts(m, ev_nums)
            vals.add(_fmt(Decimal(want.numerator) / Decimal(want.denominator)))   # 결과 전체 값만(「1억 800만」 의 800 따로는 아니다)
            continue
        # 항은 맨숫자, 결과만 단위(「104+6,436=6,540백만원」「1.04+64.36=65.40%」 — 표 단위가 머리에 있는 값끼리의 셈). 12-25 v4 1224b 요청 38:
        # 맞는 합산이 단위 크기 차이로 틀린 셈으로 읽혀 가려졌다. 결과는 수 하나, 단위는 % 이거나 근거에 나온 단위일 때만(부풀린 단위 「억원」 막기)
        nums_ = _NUMBER.findall(m.group(2))
        unit_ = re.sub(r"[\d,.\s]|약", "", m.group(2))
        # 보안 검토: 항은 모두 근거의 온전한 수여야 한다(작은 수·연도는 뒤 대조에서 빠져 「9×10=90%」 가 통과할 수 있었다),
        # 허용 오차는 보인 자릿수의 반올림만(「약」 이 붙을 때만 0.5%)
        terms_ = _unlabel(m.group(1))
        if (len(nums_) == 1 and unit_ and ev_nums is not None and re.fullmatch(r"[\d,.\s×xX*÷/+\-−]+", terms_.strip())
                and (_pct_formula(m, ev_nums) or all(n.replace(",", "") in ev_nums for n in _NUMBER.findall(terms_)))
                and (unit_ in ("%", "퍼센트") or (ev_units is not None and unit_ in ev_units))):
            want_ = Fraction(nums_[0].replace(",", ""))
            dec = len(nums_[0].split(".")[1]) if "." in nums_[0] else 0
            tol = Fraction(1, 2 * 10 ** dec)
            if "약" in m.group(0):
                tol = max(tol, abs(got) / 200)
            if abs(want_ - got) <= tol:
                spans.append((m.start(2), m.end(2)))
                spans += _calc_consts(m, ev_nums)
    sp_, va_ = _row_ratios(src)
    spans += sp_
    vals |= va_
    sp_, va_ = _sentence_ratios(src)
    spans += sp_
    vals |= va_
    sp_, va_ = _column_totals(src)
    spans += sp_
    vals |= va_
    for m in _YEAR_RANGE_N.finditer(src):
        # 「2023~2025년 3년 연속」 — 같은 문장의 연도 범위에서 센 햇수(양 끝 넣기). 근거의 「2023~26」 과 꼴이 달라 막혔다(12-12 v4 회차 12)
        y1, y2, n = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y2 = y2 + (y1 // 100) * 100 if y2 < 100 else y2
        if 0 < y2 - y1 < 30 and n == y2 - y1 + 1 and (ev_years is None or (y1 in ev_years and y2 in ev_years)):
            spans.append((m.start(3), m.end(3)))
            vals.add(str(n))
    for m in _SPAN.finditer(src):
        y1, m1, y2, m2, n = (int(m.group(i)) for i in range(1, 6))
        diff = (y2 - y1) * 12 + (m2 - m1)
        if 1 <= m1 <= 12 and 1 <= m2 <= 12 and abs(diff - n) <= 1:     # 그 달을 넣고 빼는 셈법 차이까지
            spans.append((m.start(5), m.end(5)))
            vals.add(str(n))
    return spans, vals


# 기간 — 「2026. 3. ~ 2026. 11.」「2026.03.01.(일)~2026.11.30.(월)」「2026년 3월 ~ 11월」. 앞 날짜는 연도가 있어야 하고 뒤는 연도를 줄여도 된다
_DSPAN_D = (r"(?:\s*(\d{1,2})(?!\s*(?:개월|개|명|회|시간))\s*(?:일|\.)?)?\.?\s*(?:[(（]\s*[월화수목금토일]\s*[)）])?")
_DSPAN = re.compile(r"((?:19|20)\d{2})\s*(?:년|\.)\s*(\d{1,2})\s*(?:월|\.)" + _DSPAN_D
                    + r"\s*(?:~|∼|〜|–|-|부터)\s*(?:((?:19|20)\d{2})\s*(?:년|\.)\s*)?(\d{1,2})\s*(?:월|\.)" + _DSPAN_D)


_YEAR_RANGE = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*년?\s*(?:~|∼|-|–|부터|에서)\s*((?:19|20)?\d{2})(?!\d)\s*년?")


def _evidence_years(evidence_texts: list[str]) -> frozenset:
    """근거에 나온 연도 — 근거 범위(「2023~26」)는 그 사이 해까지 편다(그 기간 안의 「2023~2025」 는 근거 기간이다)."""
    out = {int(y) for t in evidence_texts for y in re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", t or "")}
    for t in evidence_texts:
        for m in _YEAR_RANGE.finditer(t or ""):
            a, b = int(m.group(1)), m.group(2)
            b = int(b) if len(b) == 4 else int(str(a)[:2] + b)
            if 0 < b - a <= 30:
                out.update(range(a, b + 1))
    return frozenset(out)


def _line_year_spans(src: str, pos: int, ev_years=frozenset()) -> set[int]:
    """pos 가 든 줄의 연도 범위마다 햇수(끝 포함·뺌 둘 다) — 「2023~2025」 → {3, 2}. 범위 양 끝 연도가 둘 다 근거에 있을 때만
    (연도는 수치 대조에서 빠지므로, 지어낸 범위로 햇수를 통과시키지 않게)."""
    memo = _text_memo(src)
    ls, le = _line_bounds(src, pos, memo)
    got = memo.get(("ys", ls, ev_years))
    if got is not None:
        return got                                    # 줄마다 한 번만(12-28 보안 검토 8차)
    line = src[ls:le]
    out: set[int] = set()
    for m in _YEAR_RANGE.finditer(line):
        a, b = int(m.group(1)), m.group(2)
        b = int(b) if len(b) == 4 else int(str(a)[:2] + b)
        if 0 < b - a <= 30 and a in ev_years and b in ev_years:
            out |= {b - a + 1, b - a}
    out = memo[("ys", ls, ev_years)] = frozenset(out)
    return out


def span_months(evidence_texts: list[str]) -> set[int]:
    """근거에 적힌 기간의 개월 수 — 「2026. 3. ~ 2026. 11.」 은 8·9개월(그 달을 넣는 셈과 빼는 셈 둘 다).
    12-06 운영 기록 25곳: 자료의 「기간: 2026. 3. ~ 2026. 11.」 을 양식 칸 「(9개월)」 로 옮기자 「근거에 없는 수치」 로 막혀 같은 칸을 되풀이했다."""
    out: set[int] = set()
    for ev in _defuse_all(evidence_texts):
        for m in _DSPAN.finditer(str(ev or "")):
            y1, m1, m2 = int(m.group(1)), int(m.group(2)), int(m.group(5))
            y2 = int(m.group(4)) if m.group(4) else y1
            if not (1 <= m1 <= 12 and 1 <= m2 <= 12):
                continue
            diff = (y2 - y1) * 12 + (m2 - m1)
            if 0 <= diff <= 120:
                out |= {diff, diff + 1} - {0}
    return out


# 열거 셈 — 「이몽룡, 성춘향 2명」「총 2명(이몽룡, 성춘향)」「3종(코딩 기초 특강·AI 활용 워크숍·진로 멘토링)」: 바로 붙은 열거의
# 항목이 모두 근거에 있고 그 수가 셈 숫자와 같으면 근거 있는 값이다(12-06 운영 기록 735·739·771·788·877 — 팀원 둘·프로그램 셋을 센 값이 막혔다)
_ENUM_UNITS = {"명", "인", "개", "곳", "종", "팀", "건", "가지", "개사", "개교", "기관", "과목", "개국"}
_ENUM_SPLIT = re.compile(r"\s*[,，·、/]\s*|(?<=[가-힣])(?:과|와|및|하고)\s+|\s+및\s+")
_ENUM_TRIM = re.compile(r"(?:\s*(?:총|모두|등|전체|합계|계|모두\s*합쳐))+\s*$")
_SELF = {"저", "나", "본인"}


def _in_evidence(item: str, ev_join: str) -> bool:
    item = item.strip(" '\"「」『』‘’“”[]")
    core = re.sub(r"\s+", "", item)
    if len(core) < 2:
        return False
    pat = r"(?<![가-힣])" + r"\s*".join(re.escape(c) for c in core) + r"(?![가-힣])"
    return re.search(pat, ev_join) is not None


def _enum_count_ok(src: str, m: re.Match, unit: str, ev_join: str) -> bool:
    try:
        n = int(m.group(1))
    except ValueError:
        return False
    if unit not in _ENUM_UNITS or not 2 <= n <= 20 or not ev_join:
        return False
    # 뒤 괄호 열거 「2명 (이몽룡, 성춘향)」
    run = _COUNTER_RUN.match(src, m.end())
    pm = re.match(r"\s*[(（]([^()（）\n]{1,120})[)）]", src[run.end() if run else m.end():])
    if pm:
        items = [x for x in _ENUM_SPLIT.split(pm.group(1)) if x and x.strip()]
        if len(items) == n and all(_in_evidence(x, ev_join) for x in items):
            return True
    # 앞 열거 「팀원은 이몽룡, 성춘향 2명」「홍길동과 김철수 2명」 — 끝에서부터 근거에 있는 항목을 센다. 앞말이 붙은 항목(「팀원은 이몽룡」)이
    # 나오면 거기서 멈춘다. 첫머리 항목은 말하는 사람(저·본인)이어도 된다
    ls = max(src.rfind(ch, 0, m.start()) for ch in "\n.!?:;(（「『|") + 1
    seg = _ENUM_TRIM.sub("", src[max(ls, m.start() - 120):m.start()].rstrip())
    pieces = [x for x in _ENUM_SPLIT.split(seg) if x is not None]
    count = 0
    for p in reversed(pieces):
        words = p.strip(" '\"「」『』‘’“”").split()
        if not words:
            break
        hit = next((k for k in range(len(words)) if _in_evidence(" ".join(words[k:]), ev_join)), None)
        if hit is None:
            if count and words[-1] in _SELF:
                count += 1
            break
        count += 1
        if hit > 0:
            break
    return count == n and count >= 2


def _won_text(v, like: str) -> str:
    """셈 결과를 모델이 쓴 꼴(억·만·맨숫자)로 — 4500만 → 「4,500만」, 1.08억 → 「1억 800만」."""
    from fractions import Fraction
    v = Fraction(v)
    if v.denominator != 1 and "%" not in like:
        v = Fraction(round(v))
    n = int(v) if v.denominator == 1 else None
    if n is None:
        return _fmt(Decimal(v.numerator) / Decimal(v.denominator))
    if "억" in like or ("만" in like and n >= 10**8):
        eok, rest = divmod(n, 10**8)
        man = rest // 10**4
        return f"{eok:,}억" + (f" {man:,}만" if man else "")
    if "만" in like and n % 10**4 == 0:
        return f"{n // 10**4:,}만"
    return f"{n:,}"


def _unreadable_calc(src: str, m: re.Match) -> bool:
    """이 셈을 끝까지 읽지 못했는가 — 더 긴 셈의 꼬리만 잡았거나(앞에 같은 줄 연산 기호·닫는 괄호·「9명의」, 「20,000원/일 × 주5일 × 8주」),
    피연산자는 단위(만·억)를 뺀 수인데 결과만 단위가 붙었다(「300+300+600=1,200만 원」). 이런 셈은 고치지도, 근거로 삼지도 않는다(12-27)."""
    if re.search(r"\s/\s", m.group(1)):
        # 띄운 「 / 」 가 낀 셈 — 셈 줄 사이 나눔(「= 600만 원 / 600만 원 + 600만 원 = 1,200만 원」)일 수 있어 나눗셈으로 읽지 않는다.
        # 고치지 않는다(마지막 마디만 근거 셈으로 보는 것은 supported_calcs, 12-30 규정 QA 889-3)
        return True
    if _CHAIN_TAIL.search(src[max(0, m.start() - 24):m.start()]):
        return True
    # 기간당 값(「월 50만」「매월 30만 원」「50만 원/월」「일당 8만」)을 곱하지 않고 다른 금액과 더한 셈은 줄여 쓴 셈이다 — 「월 50만 + 600만 =
    # 1,200만」 은 월 50만 × 12 + 600만 을 뜻했는데 650만 으로 고쳐 답 전체가 거꾸로 됐다(12-30 규정 QA r5 889-3). 곱셈이 없으면 고치지 않는다
    lead = src[max(0, m.start() - 4):m.start()]
    if not re.search(r"[×xX*]", m.group(1)) and (re.search(r"(?:^|[\s(（])(?:월|매월|연|매년|일당|주당|시간당)\s*$", lead)
                                                or re.search(r"(?:^|[\s(（+])(?:월|매월|연|매년|일당|주당|시간당)\s*\d", m.group(1))
                                                or re.search(r"/\s*(?:월|년|일|주|시간)", m.group(1))):
        return True
    return bool(re.search(r"[만억조]", m.group(2)) and not re.search(r"[만억조천]", m.group(1)))


def _eok_man(n: int) -> str:
    """정수 → 「2억 6,775만」 꼴 읽기(만 아래는 붙인다)."""
    parts, rest = [], abs(n)
    for unit, size in (("조", 10 ** 12), ("억", 10 ** 8), ("만", 10 ** 4)):
        q, rest = divmod(rest, size)
        if q:
            parts.append(f"{q:,}{unit}")
    if rest:
        parts.append(f"{rest:,}")
    return ("-" if n < 0 else "") + " ".join(parts)


def fix_calculations(text: str) -> tuple[str, list[str]]:
    """틀린 셈(「500만 원 × 75% × 12개월 = 6,750만 원」)의 결과를 다시 셈한 값으로 바꾼다 — 같은 틀린 값을 글의 다른 곳(결론)에 쓴 것도.
    돌려주는 것은 (새 글, 「틀린 값 → 바른 값」 목록). 날짜·기간은 손대지 않는다(점검 표시만)."""
    # 굵게(**…**)로 감싼 결과는 셈 꼴로 읽히지 않아 틀린 곱셈이 그대로 나갔다(12-31 재현 4242:
    # 「700만 원 × 75% × 54개월 = **267,750,000원**」) — 읽기는 굵게 표시를 뗀 글로, 바꾸기는 원래 글에서 한다
    # 굵게 표시만 뗀다 — 수 사이의 「**」(거듭제곱 꼴)는 남긴다(12-31 보안 점검)
    src = re.sub(r"\*\*|__", lambda m_: m_.group(0) if (m_.start() > 0 and (text or "")[m_.start() - 1] in "0123456789)"
                                                       and (text or "")[m_.end():m_.end() + 1] in tuple("0123456789(")) else "",
                 text or "")
    fixes: dict[str, str] = {}
    for m in _calc_iter(src):
        if _unreadable_calc(src, m):
            continue                                         # 셈을 다 못 읽었다(긴 셈의 꼬리·단위 다름) — 고치지 않는다
        got, want = _eval_calc(m.group(1)), _amount_value(m.group(2))
        if got is None or want is None or "%" in m.group(2) or abs(want - got) <= max(abs(got) / 200, 0.5):
            continue
        whole = m.group(1) + m.group(2)
        if re.search(r"(?:19|20)\d{2}\s*년|\d\s*월(?!급)|\d\s*일|\d\s*년", whole) and not re.search(r"원", m.group(2)):
            continue                                         # 날짜·기간 셈(「2014년 3월 + 20년」)은 금액 셈이 아니다 — 바꾸지 않는다(날짜는 wrong_dates 가 표시)
        num = re.match(r"[\d,.\s조억천백십만]+?(?=\s*(?:원|개월|월|년|명|일|배)?\s*$)", m.group(2).strip())
        wrong = (num.group(0) if num else m.group(2)).strip()
        fixes[wrong] = _won_text(got, wrong)
        w_val = _amount_value(wrong)
        if w_val is not None and float(w_val).is_integer() and float(got).is_integer() and abs(w_val) >= 10 ** 4:
            # 같은 틀린 값의 억·만 읽기(「(약 2억 6,775만 원)」)도 함께
            fixes.setdefault(_eok_man(int(w_val)), _eok_man(int(got)))
    out = text or ""
    for wrong, right in fixes.items():
        if re.search(r"[조억만]", wrong):
            # 억·만 읽기는 금액 한 덩이 전체일 때만 — 「12억 2억 6,775만」 의 일부나 뒤에 수가 더 붙은 것은 건드리지 않는다
            pat = r"(?<![\d,])(?<![조억만])(?<![조억만]\s)" + re.escape(wrong) + r"(?![\d,])(?!\s*\d)"
        else:
            pat = r"(?<![\d,])" + re.escape(wrong) + r"(?![\d,])"
        out = re.sub(pat, right, out)
    return out, [f"{w} → {r}" for w, r in fixes.items()]


def supported_calcs(text: str, evidence_texts: list[str]) -> list[str]:
    """답 안의 셈(「A × B = C」) 가운데 셈에 들어간 수가 모두 근거에 있는 것 — 그 셈 글 자체를 근거로 더해 결과(C)를 근거 있는 값으로 본다.
    셈이 맞는지는 fix_calculations 가 먼저 바로잡는다. 근거 수치끼리 셈한 값(만 나이·합계)에 「근거 확인 필요」가 붙던 일(11-10)."""
    joined = re.sub(r"[,\s]", "", "\n".join(_defuse_all(evidence_texts)))
    out: list[str] = []
    src = text or ""
    calcs = []
    for m in _calc_iter(src):
        expr, start = m.group(1), m.start()
        if re.search(r"\s/\s", expr):
            # 「= 600만 원 / 600만 원 + 600만 원 = 1,200만 원」 — 셈 마디 앞이 앞 셈의 「=」 로 끝날 때만 띄운 「 / 」 를 셈 줄 나눔으로 보고
            # 마지막 마디만 셈한다(12-30 규정 QA 889-3). 그 밖에는 나눗셈일 수 있어 근거로 삼지 않는다(닫힌 쪽, 보안 검토 12-30)
            if not re.search(r"[=＝]\s*(?:약\s*)?$", src[max(0, m.start(1) - 6):m.start(1)]):
                continue
            k_ = expr.rfind(" / ")
            first_ = expr[:k_].strip()
            if re.search(_OP, first_):
                continue                                     # 나눔 앞 마디가 셈이면(결과가 아니면) 나눔이 아니다
            expr = expr[k_ + 3:]
            start = m.start(1) + k_ + 3
            if not re.search(_OP, expr):
                continue
        else:
            src_ = src
            sep_ = re.search(r"[=＝] ?(?:약 ?)?\d[\d,.]*(?: ?[가-힣%]{1,4}){0,2} (/) $", src[max(0, m.start() - 40):m.start()])
            if sep_:
                # 앞 셈 결과 뒤 띄운 「 / 」 는 셈 줄 사이 나눔 — 같은 길이 줄바꿈으로 보고 이어진 셈의 꼬리인지 따진다(12-30 규정 QA 889-3)
                k_ = max(0, m.start() - 40) + sep_.start(1)
                src_ = src[:k_] + "\n" + src[k_ + 1:]
            if _unreadable_calc(src_, m):
                continue                                     # 끝까지 읽지 못한 셈의 결과는 근거로 보지 않는다(닫힌 쪽으로, 보안 검토 12-27)
        if re.search(r"[만억조]", m.group(2)) and not re.search(r"[만억조천]", expr):
            continue
        got, want = _eval_calc(expr), _amount_value(m.group(2))
        if got is None or want is None or abs(want - got) > max(abs(got) / 200, 0.5):
            continue                                         # 셈이 맞을 때만 그 결과를 근거 있는 값으로
        calcs.append((src[start:m.end()], expr, m.group(2)))
    # 앞 셈의 맞은 결과도 다음 셈의 근거 — 결과 값(수·단위)을 따로 모아 피연산자와 똑같을 때만(이어 붙인 글에서 찾지 않는다, 보안 검토 12-30)
    derived: set[str] = set()
    ev_surface, ev_canon, _money = _ev_index(list(evidence_texts or []))["allowed"]   # 본 관문과 같은 색인(절 번호 머리·긴 숫자 덩이를 뺀 근거)
    for _ in range(4):
        grew = False
        for whole, expr, res in calcs:
            if whole in out:
                continue
            # 셈 마디를 연산 기호로 나눠 마디마다 「수 + 배율 + 단위」 로 끝까지 읽혀야 한다 — 읽지 못한 마디가 있으면 근거로 삼지 않는다(닫힌 쪽, 보안 검토 12-30)
            terms_ = [x.strip() for x in re.split(_OP, _unlabel(expr)) if x.strip()]
            ops = [_CAL_OPERAND.fullmatch(x) for x in terms_]
            if not ops or not all(ops):
                continue
            ok = True
            for o in ops:
                n, unit = o.group(1).replace(",", ""), re.sub(r"\s", "", o.group(2) or "")
                if _CAL_NUMS.get(n) and unit == _CAL_NUMS[n]:
                    continue                                 # 그 자리의 단위가 그 수의 달력 단위일 때만(12개월·52주·365일·24시간)
                scale_ = re.match(r"천만|백만|십만|조|억|만|천|백|십", unit)
                try:
                    canon_ = _fmt(Decimal(str(_amount_value(o.group(0).strip()) if scale_ else Decimal(n))))
                except Exception:
                    ok = False
                    break
                # 값(배율까지 셈한 수)이 근거 값이나 앞 셈 결과와 똑같을 때만 — 글자 일부 겹침은 근거가 아니다(보안 검토 12-30)
                if canon_ in derived or canon_ in ev_canon or (not scale_ and n in ev_surface):
                    continue
                ok = False
                break
            if ok:
                out.append(whole)
                try:
                    derived.add(_fmt(Decimal(str(_amount_value(res)))))
                except Exception:
                    pass
                grew = True
        if not grew:
            break
    return out


# 달력 상수 — 「50만 원 × 12개월」 의 12 는 근거에서 옮긴 수가 아니라 한 해의 달 수다(그 자리 단위가 바로 그 달력 단위일 때만)
_CAL_NUMS = {"12": "개월", "52": "주", "365": "일", "24": "시간"}
_CAL_OPERAND = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s?((?:천만|백만|십만|조|억|만|천)?\s?(?:원|개월|개사|개|회|배|년|월|주|일|시간|명|건|곳|팀|학점|점|퍼센트|%)?)")


def flag_unsupported(text: str, evidence_texts: list[str]) -> tuple[str, list[str]]:
    """근거에 없는 수치 바로 뒤에 「(근거 확인 필요)」를 붙인다 — 대화 답은 수치를 지우지 않고, 어느 수치를 원문에서 확인해야 하는지
    보이게 한다(문서 초안은 mask_unsupported 로 가린다). 판정은 mask_unsupported 와 같다. 돌려주는 것은 (새 글, 표시한 수치).
    근거 수치끼리 셈한 결과(supported_calcs)는 근거가 있는 값으로 본다."""
    ev = list(evidence_texts or [])
    long_ = [m.group(0) for m in _HUGE_NUM.finditer(text or "")]   # 아주 긴 숫자 덩이는 셈·대조 전에 떼어 표시만(관문 멈춤 막기)
    if long_:
        text = _HUGE_NUM.sub(lambda m: m.group(0)[:12] + "…", text)
    ev2 = ev + supported_calcs(text, ev)
    out, bad = _rewrite_unsupported(text, ev2 + implied_operands(text, ev2), mark=True)
    return out, long_ + bad


def implied_operands(text: str, evidence_texts: list[str]) -> list[str]:
    """곱셈 사슬(「수당 = 700만 원 × 75% × 60개월 / = 525만 원 × 60개월 / = 3억 1,500만 원」)의 중간 마디 수.
    사슬 끝 값과 곱셈 마디의 다른 수가 모두 근거 색인에 있고(supported_calcs 와 같은 양의 확인 — 표시가 없다는 것은 근거가 아니다),
    남은 수 하나가 끝 값 ÷ 나머지 곱과 그 수의 마지막 표시 자리 반 칸 안에서 같을 때만 그 수를 근거 있는 값으로 본다
    (525만 = 3억 1,500만 ÷ 60). 12-31 4247: 맞는 중간 값 525만에 「근거 확인 필요」. 보안 검토 12-31: 양의 확인·정확한 값.
    더하기·빼기·나누기가 섞인 마디, 근거 없는 수가 둘 이상인 마디, 0 은 다루지 않는다(닫힌 쪽)."""
    from fractions import Fraction
    ev_surface, ev_canon, _money = _ev_index(list(evidence_texts or []))["allowed"]
    mults = {"천만": 10**7, "백만": 10**6, "십만": 10**5, "조": 10**12, "억": 10**8, "만": 10**4, "천": 10**3}

    def parse(term: str):
        """(값 Fraction, 반 칸 허용폭 Fraction, 근거 있음) — 읽지 못하면 None."""
        m = _CAL_OPERAND.fullmatch(term.strip())
        if not m:
            return None
        n, unit = m.group(1).replace(",", ""), re.sub(r"\s", "", m.group(2) or "")
        sc = re.match(r"천만|백만|십만|조|억|만|천", unit)
        mult = Fraction(mults[sc.group(0)]) if sc else Fraction(1)
        if unit.endswith("%") or unit.endswith("퍼센트"):
            mult /= 100
        try:
            val = Fraction(n) * mult
        except (ValueError, ZeroDivisionError):
            return None
        dec = len(n.split(".")[1]) if "." in n else 0
        half = mult / (2 * 10 ** dec)
        try:
            canon = _fmt(Decimal(str(_amount_value(m.group(0).strip()) if sc else Decimal(n))))
        except Exception:
            return None
        grounded = (_CAL_NUMS.get(n) == unit and unit != "") or canon in ev_canon or (not sc and n in ev_surface)
        return val, half, grounded

    view = re.sub(r"\*\*|__", "", text or "")
    view = re.sub(r"\n[ \t]*(?:[-*•>]\s*)?(?=[=＝])", " ", view)          # 「- = …」 로 이어 쓴 줄은 앞 줄의 이음
    out: list[str] = []
    for line in view.split("\n"):
        if len(line) > 600 or not re.search(r"[=＝]", line):
            continue
        segs = [x.strip() for x in re.split(r"[=＝]", line)]
        last = re.match(r"(?:약\s*)?(\d[\d,]*\s?(?:조|억)\s?\d[\d,]*\s?만\s?원?|\d[\d,]*(?:\.\d+)?\s?(?:천만|백만|십만|조|억|만|천)?\s?(?:원|명|개월|%)?)(?![\d,.])", segs[-1])
        fin = None
        if last and re.search(r"(?:조|억)\s?\d", last.group(1)):
            try:                                             # 「3억 1,500만 원」 같은 겹 단위 금액 — 값 전체가 근거 값과 같아야 한다
                v_ = _amount_value(last.group(1))
                fin = (Fraction(str(v_)), 0, _fmt(Decimal(str(v_))) in ev_canon) if v_ else None
            except Exception:
                fin = None
        elif last:
            fin = parse(last.group(1))
        if not fin or not fin[2] or fin[0] == 0:
            continue                                         # 끝 값부터 근거 색인에 있어야 한다
        for seg in segs[1:-1] + [re.sub(r"^[^\d]*", "", segs[0])]:
            if not re.search(r"[×xX*]", seg) or re.search(r"[+÷/]|\s[\-−]\s", seg):
                continue
            terms = [o.strip() for o in re.split(r"\s*[×xX*]\s*", seg) if o.strip()]
            parsed = [parse(o) for o in terms]
            if len(terms) < 2 or not all(parsed):
                continue
            bad = [k for k, q in enumerate(parsed) if not q[2]]
            if len(bad) != 1:
                continue
            k = bad[0]
            rest = Fraction(1)
            for idx, q in enumerate(parsed):
                if idx != k:
                    rest *= q[0]
            if rest == 0 or parsed[k][0] == 0:
                continue
            # 반 칸 폭과 0.5% 폭을 함께 — 거친 배율(「1천만」)의 반 칸은 너무 넓다(보안 검토 12-31)
            if abs(fin[0] / rest - parsed[k][0]) <= min(parsed[k][1], abs(parsed[k][0]) / 200):
                out.append(terms[k])
    return out


_MD = re.compile(r"(0?[1-9]|1[0-2])\.(0?[1-9]|[12]\d|3[01])")
_RANGE_SEP = "~∼〜–—-"
_WEEKDAY_AFTER = re.compile(r"\.?\s*[(（]\s*[월화수목금토일]")


def _month_day(src: str, m: re.Match) -> bool:
    """「11.30」「6.25」처럼 월.일로 쓴 날짜 덩이인가 — 기간 기호(~)·요일 괄호·「월」 같은 날짜 맥락이 붙은 것만(소수 4.95 는 아님).
    날짜는 수치가 아니다 — 근거 표시가 날짜·기간 중간에 끼어 「11.30(근거 확인 필요).~12.1.」처럼 깨지지 않게(11-10 대화 174)."""
    surface = m.group(1)
    if not _MD.fullmatch(surface):
        return False
    after = src[m.end(1):m.end(1) + 4]
    before = src[max(0, m.start(1) - 3):m.start(1)].rstrip()
    if re.match(r"\.?\s*[" + re.escape(_RANGE_SEP) + "]", after) or (before and before[-1] in _RANGE_SEP):
        return True
    if _WEEKDAY_AFTER.match(after):
        return True
    return False


_EV_DATE = re.compile(r"(?<!\d)(0?[1-9]|1[0-2])\s*월\s*(0?[1-9]|[12]\d|3[01])\s*일|(?:19|20)\d{2}\s*[.\-/]\s*(0?[1-9]|1[0-2])\s*[.\-/]\s*(0?[1-9]|[12]\d|3[01])(?!\d)")


def evidence_dates(evidence_texts: list[str]) -> set[str]:
    """근거 글의 월·일(「11월 10일」「2026.11.10」) — 「11.10.」 으로 줄여 쓴 날짜를 수치로 보지 않게."""
    out = set()
    for ev in _defuse_all(evidence_texts):
        for m in _EV_DATE.finditer(ev or ""):
            mo, d = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            out.add(f"{int(mo)}.{int(d)}")
    return out


def _norm_md(surface: str) -> str:
    mo, d = surface.split(".")
    return f"{int(mo)}.{int(d)}"


def b_end(spans, pos):
    return next(b for a, b in spans if a <= pos < b)


_SEC_HEAD = re.compile(r"(?m)^(\s*)(\d{1,2}(?:\.\d{1,2})+)(\.?\s+[가-힣A-Za-z])")


_FENCE = re.compile(r"(?ms)^[ \t]*```.*?(?:^[ \t]*```[^\n]*$|\Z)")
_INLINE_CODE = re.compile(r"`[^`\n]+`")
# 백틱 없이 쓴 코드 — 함수 부르기(영문 이름 바로 뒤 괄호: range(1, 101)·print(i * j)·arr[0:10])와, 코드 꼴 줄(영문 예약어로 시작하고
# 콜론·괄호·등호로 끝나는 줄: 「for i in range(1, 101):」). 문서 표 칸에 넣은 코드가 수치 관문에 막혀 같은 표를 다섯 번 다시 썼다(11-28)
_CALL = re.compile(r"\b[A-Za-z_][\w.]*[(\[](?=[^()\[\]\n]*[,*+/=:'\"{])[^()\[\]\n가-힣%]*[)\]]")   # 괄호 안이 코드 꼴(쉼표·연산자·따옴표)일 때만 — 「KPI(80%)」「LINC(3.0)」 는 아니다
_CODE_LINE = re.compile(r"(?m)(?:^|(?<=\|))[ \t]*(?:for|while|if|elif|else|def|class|return|import|from|print|let|const|var|int|float|"
                        r"System\.out|console\.log|printf|cout)\b[^\n|가-힣]*(?=\||$)")


def code_spans(text: str) -> list[tuple[int, int]]:
    """코드 자리(울타리 ``` 블록 — 닫히지 않았으면 끝까지 — 줄 안 `코드`, 함수 부르기 꼴, 코드 꼴 줄·표 칸) — 수치 점검·가림에서 뺀다.
    한글이 든 괄호(「(1단부터 9단까지)」)는 코드로 보지 않는다 — 글 속 수치는 그대로 점검한다."""
    src = text or ""
    out = [(m.start(), m.end()) for m in _FENCE.finditer(src)]
    for pat in (_INLINE_CODE, _CALL, _CODE_LINE):
        for m in pat.finditer(src):
            if m.end() > m.start() and not any(a <= m.start() < b for a, b in out):
                out.append((m.start(), m.end()))
    return out


_EV_CACHE: list[tuple[tuple, dict]] = []                # (근거 글 묶음, 근거에서 뽑은 색인) — 최근 몇 묶음만


def _ev_index(evidence_texts: list[str]) -> dict:
    """근거 글 묶음에서 뽑는 색인(허용 숫자·날짜·절 번호·기간·자리) — 같은 묶음이면 다시 만들지 않는다.
    표 칸 48개를 칸마다 대 볼 때 근거(대화 글·첨부·장부, 수 MB)를 칸마다 다시 훑어 set_cells 한 걸음의 수치 관문이 217~336초였다
    (12-22 v4 요청 40). 글이 같은 객체인지(is)로 맞추니 바뀐 근거는 늘 새로 만든다."""
    key = tuple(evidence_texts)
    for k, v in _EV_CACHE:
        if len(k) == len(key) and all(a is b for a, b in zip(k, key)):
            return v
    safe = _defuse_all(evidence_texts)                 # 아주 긴 숫자 덩이는 근거에서도 지운다(묶음마다 한 번)
    v = {"safe": safe, "allowed": _allowed([_SEC_HEAD.sub(r"\1§\3", e or "") for e in safe])}
    _EV_CACHE.insert(0, (key, v))
    del _EV_CACHE[4:]
    return v


_EV_UNIT = re.compile(r"(?:\d\s*|단위\s*[:：]?\s*)((?:조|억|천만|백만|십만|만|천)?\s*(?:원|명|건|개|곳|회|점|시간|학점|%))")


def _evidence_units(evidence_texts: list[str]) -> frozenset:
    """근거에 나온 수치 단위(숫자 뒤나 「단위: 백만원」) — 맨숫자 항 셈의 결과 단위가 근거에 있는 것인지 볼 때(부풀린 단위 막기)."""
    return frozenset(re.sub(r"\s+", "", m.group(1)) for e in (evidence_texts or []) for m in _EV_UNIT.finditer(e or ""))


def _ev_get(idx: dict, name: str, make):
    if name not in idx:
        idx[name] = make()
    return idx[name]


_ARITH_WORD = re.compile(r"더한|더하|합한|합산|합하|차감|뺀|빼면|순감|순증|증가|감소|늘어|줄어|감축|증원|신설")
_PLAIN_NUM = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+)(?![\d.,]|\.\d)")


def _worded_arith_spans(src: str, ok) -> list[tuple[int, int]]:
    """말로 적은 셈의 결과 자리 — 같은 줄(문장)에 셈 말이 있고 그 줄의 근거 있는 두 수 x·y 의 x+y 또는 |x−y| 와 같은 맨숫자."""
    out: list[tuple[int, int]] = []
    pos = 0
    for line in re.split(r"(?<=[.\n])", src):
        # 식(=)이 있는 줄은 셈 결과 대조(derived_spans)가 단위까지 본다 — 여기서는 말로만 적은 셈, 셈 단위(명·개·건…)나 맨숫자만
        # (돈·배수 단위가 붙은 결과는 단위로 부풀릴 수 있어 보지 않는다: 「104+6,436=6,540억원」)
        if _ARITH_WORD.search(line) and not re.search(r"[=＝]", line):
            nums = [(m.start(1) + pos, m.end(1) + pos, m.group(1).replace(",", "")) for m in _PLAIN_NUM.finditer(line)][:12]
            nums = [x for x in nums if not re.match(r"\s?(?:억|조|만|천|원|%|퍼센트|배)", src[x[1]:x[1] + 4])] if any(ok(x[2]) for x in nums) else nums
            # 셈은 같은 셈 단위끼리만(「…50개사로 35명 증가」 처럼 단위가 다른 결과를 받지 않게, 12-28 보안 점검)
            cnt = {a: _counter_at(src, b) for a, b, _z in nums}
            for c_ in set(cnt.values()):                       # 맨숫자(단위 없음)는 어느 단위 무리와도 셈한다(「2,161명에 50명을 더한 2,211」)
                grp = [(a, b, z) for a, b, z in nums if cnt[a] == c_ or not cnt[a]]
                good = {int(z) for _a, _b, z in grp if ok(z)}
                for _ in range(3):                             # 셈 결과를 같은 줄에서 다시 쓴 이어 셈(2,161+50=2,211 → 2,211−70)
                    if len(good) < 2:
                        break
                    sums = {x + y for x in good for y in good if x != y} | {abs(x - y) for x in good for y in good if x != y}
                    new_ = {int(z) for _a, _b, z in grp if int(z) not in good and int(z) in sums and int(z) >= 10}
                    if not new_:
                        break
                    good |= new_
                for a, b, z in grp:
                    if not ok(z) and int(z) in good and not re.match(r"\s?(?:억|조|만|천|원|%|퍼센트|배)", line[b - pos:b - pos + 4]):
                        out.append((a, b))
        pos += len(line)
    return out


_PER_UNIT = re.compile(r"([가-힣A-Za-z]{1,8})당[ \t]*(\d{1,3}(?:,\d{3})+|\d+)(?![\d.,])")


# 나열한 항목을 센 개수 — 「A, B, C, D의 4대축으로」「…의 4단계체계로」「…의 3대 영역」. 수에 붙은 개수 말이 구조 명사(축·영역·전략·단계·
# 가지·종…)일 때만(허용 목록 — 개월·개사 같은 기간·대상 수는 여기 오지 않는다, 대상 수는 _enum_count_ok 가 본다)
_LIST_COUNT_WORD = re.compile(
    r"(?:대|개)[ \t]?(?:(?:핵심|추진|중점|주요|세부)[ \t]?)?(?:축|영역|분야|전략|방향|원칙|요소|유형|과제|체계|역할|기능|기둥|단계|중점|핵심|가치|목표)"
    r"|단계(?:[ \t]?체계)?|가지|종(?![가-힣])")
_LIST_SEG_STOP = re.compile(r"[\n.。:：;；!?]")
_LIST_COMMA = re.compile(r"(?<!\d),|,(?!\d{3})")        # 숫자 사이 쉼표(1,234)는 나열 쉼표가 아니다
_LIST_WORD = re.compile(r"[가-힣A-Za-z]{2,}")


def _list_item_in_evidence(item: str, ev_join: str) -> bool:
    """나열 항목의 내용 낱말(두 글자 넘음, 끝 조사 한 글자 뗀 꼴도) 하나라도 근거에 있는가 — 항목 글은 고쳐 써도 낱말은 근거에서 온다."""
    for w in _LIST_WORD.findall(item)[:8]:
        if w in ev_join or (len(w) > 2 and w[:-1] in ev_join):
            return True
    return False


def _list_count_ok(src: str, m: re.Match, ev_join: str) -> bool:
    """수 바로 앞(같은 문장, 200 자 안)에 쉼표·「·」·「및」 으로 나열한 항목 수가 이 수와 꼭 같은가 — 구조 명사 개수 말이 수에 붙은 경우만,
    항목마다 내용 낱말이 근거에 있을 때만. 쉼표가 있으면 쉼표(숫자 사이 쉼표 빼고)로 나눈 수(마지막 항목 안의 「및·과·와」 를 한 번 더
    나눈 수도), 없으면 「·」 나 「및」 으로 나눈 수. 12-28 v4 1228 요청 26·29: 「데이터 기반 실습운영의 [확인 필요]」. 나열 수와 다르면 받지 않는다."""
    if m.group(2) or not ev_join:
        return False
    try:
        n = int(m.group(1))
    except ValueError:
        return False
    if not 2 <= n <= 20 or (m.end() > 0 and src[m.end() - 1].isspace()) or not _LIST_COUNT_WORD.match(src, m.end()):
        return False
    lo = max(0, m.start() - 200)
    seg = src[lo:m.start()]
    stops = [x.end() for x in _LIST_SEG_STOP.finditer(seg)]
    if stops:
        seg = seg[stops[-1]:]
    seg = seg.rstrip()
    if not seg or seg.endswith((",", "·", "및")):
        return False
    lists = []
    parts = [x for x in _LIST_COMMA.split(seg) if x.strip()]
    if len(parts) > 1:
        lists.append(parts)
        sub = [x for x in re.split(r"\s및\s|(?<=[가-힣])(?:과|와)\s", parts[-1]) if x.strip()]
        if len(sub) > 1:
            lists.append(parts[:-1] + sub)
    else:
        for sep in ("·", " 및 "):
            if sep in seg:
                lists.append([x for x in seg.split(sep) if x.strip()])
    return any(len(items) == n and all(_list_item_in_evidence(x, ev_join) for x in items) for items in lists)


_ARROW = re.compile(r"\s*(?:→|->|⇒)\s*")
_CHAIN_VAL = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)[ \t]?([가-힣%]{0,3})"     # 소수까지 한 값으로(대조·셈 모두)
_CHAIN_LABEL = r"(?:[ \t]*[(（][^()（）\n]{0,12}[)）])?"
_CHAIN_FIRST = re.compile(_CHAIN_VAL + _CHAIN_LABEL + r"[ \t]*$")
_CHAIN_MID = re.compile(r"[ \t]*" + _CHAIN_VAL + _CHAIN_LABEL + r"[ \t]*")
_CHAIN_LAST = re.compile(r"[ \t]*" + _CHAIN_VAL + _CHAIN_LABEL)
_CHANGE_NUM = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?[ \t]?([가-힣%]{1,3})")
_MONEYISH = re.compile(r"원|^(?:조|억|천만|백만|십만|만|천)")


def _arrow_change_spans(src: str, term_ok, money_ok) -> list[tuple[int, int]]:
    """화살표 연차 줄(「15개사('26) → 30개사('27) → … → 50개사('30)로 5개년 간 3.3배 증가함」)의 처음→끝 차이·배수 자리.
    사슬 값마다 본 관문(term_ok — 합계 면제의 항과 같은 근거·단위·맥락 대조)을 지나고 단위가 같을 때만. 금액 단위 사슬은 값마다 근거
    금액(money_ok)이 있어야 하고, 배수(「배」) 사슬은 받지 않는다. 차이는 꼭 같은 값(같은 단위), 배수(「배」)는 보인 자릿수 반올림까지
    (비율 규칙과 같게). 12-28 v4 1228 요청 29 「5개년 간 [확인 필요] 증가함」. 줄은 400 자, 사슬은 30 걸음까지."""
    out: list[tuple[int, int]] = []
    pos = 0
    for line in src.split("\n"):
        ls, pos = pos, pos + len(line) + 1
        if len(line) > 400 or not _ARROW.search(line):
            continue
        cuts = [(x.start(), x.end()) for x in _ARROW.finditer(line)]
        if len(cuts) > 30:
            continue
        bounds = [0] + [e for _s, e in cuts]
        ends = [s_ for s_, _e in cuts] + [len(line)]
        segs = [(bounds[i], line[bounds[i]:ends[i]]) for i in range(len(bounds))]
        fm = _CHAIN_FIRST.search(segs[0][1])
        if not fm:
            continue
        vals = [(fm.group(1), fm.group(2), ls + segs[0][0] + fm.start(1))]
        good = True
        for off, mid in segs[1:-1]:
            mm = _CHAIN_MID.fullmatch(mid)
            if not mm:
                good = False
                break
            vals.append((mm.group(1), mm.group(2), ls + off + mm.start(1)))
        lm = _CHAIN_LAST.match(segs[-1][1])
        if not good or not lm:
            continue
        lu = lm.group(2)
        for pt in ("으로", "까지", "로", "에", "의", "이", "가", "을", "를", "은", "는"):   # 끝 값 뒤 조사(「27.8%로」「50개사로」)
            if vals[0][1] and lu == vals[0][1] + pt:
                lu = vals[0][1]
                break
        vals.append((lm.group(1), lu, ls + segs[-1][0] + lm.start(1)))
        unit = vals[0][1]
        if any(u != unit for _v, u, _a in vals) or unit.startswith("배"):
            continue
        moneyish = bool(_MONEYISH.search(unit))
        ok_all = True
        for _v, _u, at in vals:
            nm_ = _NUM_UNIT.match(src, at)
            if not nm_ or not term_ok(nm_):
                ok_all = False
                break
            if moneyish:
                mv = _money_value(src, nm_, draft=True)
                if not mv or mv not in money_ok:
                    ok_all = False
                    break
        if not ok_all:
            continue
        a, b = Decimal(vals[0][0].replace(",", "")), Decimal(vals[-1][0].replace(",", ""))
        tail_at = ls + segs[-1][0] + lm.end()
        for cm in _CHANGE_NUM.finditer(src, tail_at, ls + len(line)):
            x = Decimal(cm.group(1).replace(",", "") + (cm.group(2) or ""))
            u = _counter_word(cm.group(3)) or cm.group(3)
            if u == unit and x == abs(b - a) and x:
                out.append((cm.start(1), cm.end(2) if cm.group(2) else cm.end(1)))
            elif u == "배" and a:
                dec = len(cm.group(2) or "") - 1 if cm.group(2) else 0
                q = Decimal(1).scaleb(-dec)
                if abs((b / a).quantize(q) - x) <= q / 2 + Decimal("0.0001"):
                    out.append((cm.start(1), cm.end(2) if cm.group(2) else cm.end(1)))
    return out


def _per_unit_spans(src: str, ok, ev_join: str) -> list[tuple[int, int]]:
    """「…당」 으로 적은 몫의 자리 — 「코어기업 12개사(트랙당 3개사)」 의 3. 같은 줄에 근거 있는 같은 단위 수 A(12개사)가 있고, A 를 이 수로
    나눈 몫 K 가 「K트랙」「K개 트랙」 꼴로(당 앞 낱말과 함께) 근거에 있을 때만(나누어떨어질 때만). 12-28 v4 1228 요청 20:
    「코어기업 12개사(트랙당 [확인 필요])」. 근거 없는 몫(나누어떨어지지 않음·그 수의 「트랙」 이 어디에도 없음)은 그대로 막는다.
    당 자리는 글마다 40 개까지만 본다(검사 시간 상한)."""
    out: list[tuple[int, int]] = []
    hay = ev_join                                        # 나누는 개수는 근거에서만 — 초안이 스스로 적은 「4개 트랙」 은 근거가 아니다(보안 검토 12-28)
    for n_, pm in enumerate(_PER_UNIT.finditer(src)):
        if n_ >= 40:
            break
        word, raw = pm.group(1), pm.group(2).replace(",", "")
        per = int(raw)
        unit = _counter_at(src, pm.end(2))
        if per < 1 or not unit:
            continue
        ls, le = _line_bounds(src, pm.start(2))
        for am in _PLAIN_NUM.finditer(src, ls, le):
            if am.start() == pm.start(2):
                continue
            a = int(am.group(1).replace(",", ""))
            if a <= per or a % per or not ok(am.group(1).replace(",", "")) or not _same_counter(_counter_at(src, am.end()), unit):
                continue
            k = a // per
            # 낱말 뒤 경계 — 「4트랙」 이 「4트랙터」 같은 더 긴 낱말과 맞지 않게(「별」·조사 하나까지는 같은 낱말)
            if re.search(r"(?<![\d.,])" + str(k) + r"[ \t]*(?:개[ \t]*)?" + re.escape(word)
                         + r"(?:별)?(?:에서|으로|[은는이가을를의에와과로도])?(?![가-힣A-Za-z0-9])", hay):
                out.append((pm.start(2), pm.end(2)))
                break
    return out


_TOTAL_BEFORE = re.compile(r"(?:합계|총계|총액|총합|소계|총|합|계|모두|전체)[ \t]*(?:은|는|이|가|로|으로)?[ \t]*[:：]?[ \t]*$")


def _total_spans(src: str, term_ok) -> list[tuple[int, int]]:
    """합계 말(합계·총·소계·모두)이나 「=」 바로 뒤 수가 같은 줄 앞쪽의 이어진 같은 단위 수 둘 이상(끝에서부터 이은 것)의 합과 꼭 같은 자리.
    단위는 금액이면 원으로 바꾼 값, 아니면 셈 단위(명·건…)가 같아야 한다. 더하는 수는 모두 근거 있는 값(term_ok)이어야 한다.
    줄마다 수 30 개까지만 본다(검사 시간 상한)."""
    out: list[tuple[int, int]] = []
    pos = 0
    for line in src.split("\n"):
        ls, pos = pos, pos + len(line) + 1
        if not re.search(r"합|총|계|모두|전체|[=＝]", line):
            continue
        items = []
        for mm in list(_NUM_UNIT.finditer(src, ls, ls + len(line)))[:30]:
            v = _money_value(src, mm, draft=True)
            if v:
                kind, val = "원", Decimal(v)
            else:
                c = _counter_at(src, mm.end())
                if not c or c in _STRUCTURAL or mm.group(2):
                    items.append(None)
                    continue
                kind, val = c, Decimal(mm.group(1).replace(",", ""))
            items.append((mm, kind, val))
        for i, it in enumerate(items):
            if it is None or i < 2:
                continue
            before_ = src[max(ls, it[0].start() - 12):it[0].start()]
            if not _TOTAL_BEFORE.search(before_):
                eq_ = re.search(r"[=＝][ \t]*$", before_)
                # 「10,000천원 + 65,000천원 = 75,000천원」 의 「=」 — 왼쪽 식 전체가 「+」 로만 이은 항이고 그 합이 꼭 같을 때만(12-28 v4 1229 요청 24,
                # 보안 검토 11: 뒤에서부터 일부 항만 더해 맞추면 「100 − 10 + 65 = 75」「30 + 10 + 65 = 75」 가 통과했다)
                if eq_ and _eq_sum_ok(src, ls, max(ls, it[0].start() - 12) + eq_.start(), it[1], it[2], term_ok):
                    out.append((it[0].start(), it[0].end()))
                continue
            mm, kind, val = it
            acc, terms = Decimal(0), []
            for prev in reversed(items[:i]):
                if prev is None or prev[1] != kind:
                    break
                acc += prev[2]
                terms.append(prev[0])
                if len(terms) >= 2 and acc == val:
                    if all(term_ok(t) for t in terms):
                        out.append((mm.start(), mm.end()))
                    break
                if acc > val:
                    break
    return out


_EQ_BAD_OP = re.compile(r"[−\-–—×*÷/xX✕△▲▽▼]|각")
# 항 사이·식 앞뒤에 둘 수 있는 글자 — 한글·영문 이름, 빈칸, 「+」, 가운뎃점, 쉼표(수 안), 단위 글자. 그 밖(괄호·연산 기호·음수 표시)이 끼면 면제 없음
_EQ_SAFE_GAP = re.compile(r"[가-힣A-Za-z \t+＋·ㆍ%]*")


def _eq_left_start(src: str, ls: int, eq: int) -> int | None:
    """「=」 왼쪽 식의 시작 — 「=」 에서 거슬러 가며 괄호 깊이를 세어, 아직 닫히지 않은 여는 괄호나 깊이 0 의 마디 경계(앞 「=」·;·:·줄·
    수 밖 쉼표·문장 끝) 바로 뒤. 300 자 안에서 못 찾거나 괄호가 맞지 않으면 None."""
    lo = max(ls, eq - 300)
    depth = 0
    i = eq - 1
    while i >= lo:
        ch = src[i]
        if ch in ")）":
            depth += 1
        elif ch in "(（":
            if depth == 0:
                return i + 1
            depth -= 1
        elif depth == 0:
            if ch in "=＝;；:：\n":
                return i + 1
            if ch == "," and not (i > 0 and src[i - 1].isdigit() and src[i + 1:i + 2].isdigit()):
                return i + 1
            if ch in ".!?。" and src[i + 1:i + 2].isspace():
                return i + 1
        i -= 1
    if depth != 0 or lo > ls:
        return None
    return lo


# 이름 괄호 — 글자로 시작하고 수·연산자·부호·「각」 이 없는 것만(「(공간혁신)」). 「(-)」「(−)」「(△)」 는 이름이 아니다(12-28 보안 검토 13)
_EQ_PAREN_LABEL = re.compile(r"[(（][ \t]*[가-힣A-Za-z][^()（）\d−\-–—×*÷/✕△▲▽▼+＋=＝각]{0,39}[)）]")


def _eq_sum_ok(src: str, ls: int, eq: int, kind: str, val: Decimal, term_ok) -> bool:
    """「=」 왼쪽 식(아직 닫히지 않은 여는 괄호·마디 경계·앞 「=」 뒤부터 「=」 까지)이 「+」 로만 이은 같은 갈래 항 둘 이상이고, 못 읽은 수·
    다른 연산자·음수 표시·괄호로 묶인 항·남는 항 없이 모든 항의 합이 val 과 꼭 같고 항이 모두 근거 있는 값일 때만 True. 애매하면 False
    (면제하지 않고 보통 근거 대조로). 수 없는 이름 괄호(「P1(공간혁신)」 의 「(공간혁신)」)와 글자에 붙은 번호(「P1」)는 이름으로 본다."""
    b = _eq_left_start(src, ls, eq)
    if b is None:
        return False
    terms, labels = [], []
    for mm in _NUM_UNIT.finditer(src, b, eq):
        prev = src[mm.start() - 1] if mm.start() > b else ""
        if (not terms and prev and re.match(r"[가-힣A-Za-z]", prev) and not mm.group(2) and not _money_value(src, mm, draft=True)
                and not _pct_after(src, mm.end()) and not _counter_at(src, mm.end())):
            labels.append(mm)                          # 첫 항 앞 이름에 붙은 번호(「P1」「과제2」) — 항이 아니다. 항 사이의 번호는 이름으로 치지 않는다
            continue                                   # (「+ 나머지5 +」 를 걷으면 합이 줄어 틀린 합계가 맞아 보인다, 12-28 보안 검토 13)
        terms.append(mm)
    if len(terms) < 2:
        return False

    raw_gaps = [src[b:terms[0].start()]] + [src[x.end():y.start()] for x, y in zip(terms, terms[1:])] + [src[terms[-1].end():eq]]
    if any(_EQ_BAD_OP.search(g_) for g_ in raw_gaps):
        return False                                   # 걷기 전 원래 틈에서 먼저 — 「(−)」「(△)」 가 이름 괄호로 사라지지 않게

    def _gap(x: int, y: int) -> str:
        g = src[x:y]
        for lm in labels:
            if x <= lm.start() and lm.end() <= y:
                g = g.replace(lm.group(0), "", 1)
        return _EQ_PAREN_LABEL.sub(" ", g)             # 수 없는 이름 괄호만 걷는다 — 항을 감싼 괄호는 남아 아래에서 막힌다
    gaps = [_gap(b, terms[0].start())] + [_gap(x.end(), y.start()) for x, y in zip(terms, terms[1:])] + [_gap(terms[-1].end(), eq)]
    if any(_EQ_BAD_OP.search(g_) or not _EQ_SAFE_GAP.fullmatch(g_) for g_ in gaps):
        return False                                   # 빼기·곱하기·나누기·음수 표시·「각」·항을 감싼 괄호 등 알려진 안전한 글자 밖이 든 식
    if re.search(r"[+＋]", gaps[0]) or re.search(r"[+＋]", gaps[-1]):
        return False
    if any(len(re.findall(r"[+＋]", g_)) != 1 for g_ in gaps[1:-1]):
        return False                                   # 항 사이가 모두 「+」 하나여야 한다(쉼표 나열·덧셈 없는 이음은 아님)
    total = Decimal(0)
    for mm in terms:
        v = _money_value(src, mm, draft=True)
        if v:
            k_, x_ = "원", Decimal(v)
        else:
            c = _counter_at(src, mm.end())
            if not c or c in _STRUCTURAL or mm.group(2):
                return False                           # 못 읽은 수(연도·번호·단위 없는 수)
            k_, x_ = c, Decimal(mm.group(1).replace(",", ""))
        if k_ != kind:
            return False
        total += x_
    return total == val and all(term_ok(t) for t in terms)


# 합계 뒤 괄호 식 — 「24백만원(재학생 지원 9백만원 + 교원 지원 10백만원 + 이행점검 비예산)」 처럼 수 A 바로 뒤 괄호(또는 「=」「:」)에
# 「+」 로 이은 항이 둘 이상이면 그 합을 A 와 견준다(12-28 v4 1229 요청 18: 9 + 10 = 19 를 24 로 썼는데 24 가 근거 어딘가에 있어 통과).
# 쉼표로만 나열한 괄호(「총 52백만원(1차년도 8백만원, 2~5차년도 각 11백만원)」)는 A 앞에 「총·합계·계」 가 있을 때만. 「각 N」 은 기간 범위
# (2~5차년도 = 4개)를 셀 수 있을 때만 곱한다. 수 없는 항(「비예산」「-」)은 0. 막는 규칙이라 애매하면(항 단위가 다르거나 못 읽는 수) 판단하지 않는다.
_SUM_OPEN = re.compile(r"[ \t]?(?:%|원|[가-힣]{1,3})?[ \t]*([(（]|[=＝]|[:：])[ \t]*")
# 이름표 토큰 뒤 경계 — 끝·한글 아닌 글자·조사 한 덩이일 때만(「3차량비」「5일반관리비」 의 3·5 는 이름표가 아니다, 12-28 보안 검토 10)
_SUM_LABEL_END = r"(?=$|[^가-힣]|(?:은|는|이|가|을|를|의|에|도|와|과|로|별|부터|까지|에서|에는|으로)(?![가-힣]))"
_SUM_LABEL_WORD = r"(?:차[ \t]?년도?|차|년도?|단계|분기|학기|월|일)"
_SUM_LABEL_AFTER = re.compile(r"[ \t]*(?:" + _SUM_LABEL_WORD + _SUM_LABEL_END
                              + r"|[~∼〜][ \t]*\d{1,4}[ \t]*" + _SUM_LABEL_WORD + _SUM_LABEL_END + ")")
_SUM_RANGE = re.compile(r"(\d{1,4})[ \t]*[~∼〜\-–][ \t]*(\d{1,4})[ \t]*(" + _SUM_LABEL_WORD.replace("|월|일", "") + ")" + _SUM_LABEL_END)
_SUM_LIST_COMMA = re.compile(r"(?<!\d),|,(?!\d{3})")


def _sum_term(src: str, lo: int, hi: int):
    """괄호 식의 항 하나 → (갈래, 원 단위 등으로 바꾼 값, 반올림 허용 폭, 수 자리) — 수 없는 항은 (None, 0, 0, None), 못 읽으면 False."""
    nums = []
    covered = 0
    for mm in _NUM_UNIT.finditer(src, lo, hi):
        covered += sum(ch.isdigit() for ch in mm.group(0))
        prev = src[mm.start() - 1] if mm.start() > lo else ""
        if _SUM_LABEL_AFTER.match(src, mm.end()):
            # 차년도·단계·범위 앞 번호(「1차년도」「2~5차년도」 의 2)는 항 값이 아니다. 크기 단위(만·억…)·금액·% 가 붙은 수는 이름표가 아니라
            # 못 읽는 항이다(12-28 보안 검토 10)
            if mm.group(2) or _money_value(src, mm, draft=True) or _pct_after(src, mm.end()):
                return False
            continue
        if (prev and prev in "'’‘~∼〜") or (prev and re.match(r"[가-힣A-Za-z]", prev)):
            # 연도·이름에 붙은 번호(「'26년」「과제1」)만 건너뛴다 — 금액·%·셈 단위가 붙은 수(「3~5백만원」 의 5백만원, 「A반 30명」)를
            # 건너뛰면 그 항이 0 으로 셈해지므로 식 전체를 판단하지 않는다(12-28 보안 검토 9)
            c = _counter_at(src, mm.end())
            if (_money_value(src, mm, draft=True) or _pct_after(src, mm.end())
                    or (c and c not in _STRUCTURAL and not re.match(r"년", c))):
                return False
            continue
        nums.append(mm)
    if sum(ch.isdigit() for ch in src[lo:hi]) != covered:
        return False                                       # 수처럼 보이는데 읽지 못한 글자(전각 숫자 등)가 있다 — 「수 없음」 이 아니라 「못 읽음」
    if not nums:
        return (None, Decimal(0), Decimal(0), None, None)
    if len(nums) > 1:
        return False
    mm = nums[0]
    seg = src[lo:mm.start()]
    times = 1
    rng = None
    if re.search(r"각[ \t]*$", seg):
        rg = _SUM_RANGE.search(seg)
        if not rg:
            return False                                   # 「각」 인데 몇 개인지 셀 수 없다
        times = int(rg.group(2)) - int(rg.group(1)) + 1
        if times < 2:
            return False
        rng = (rg.group(1), rg.group(2), re.sub(r"\s+", "", rg.group(3)), mm.group(1))   # 범위 앞뒤 수·이름표·곱한 수
    raw = Decimal(mm.group(1).replace(",", ""))
    dec = len(mm.group(1).partition(".")[2])
    v = _money_value(src, mm, draft=True)
    if v:
        val = Decimal(v)
        kind = "원"
    elif _pct_after(src, mm.end()) and not mm.group(2):
        val, kind = raw, "%"
    else:
        c = _counter_at(src, mm.end())
        if not c or c in _STRUCTURAL:
            return False
        val, kind = raw * _UNIT_VALUE.get(mm.group(2) or "", 1), c
    scale = val / raw if raw else Decimal(1)
    q = scale * Decimal(1).scaleb(-dec)
    return (kind, val * times, q / 2, mm, rng)   # 「각」 항의 허용 폭은 곱하지 않는다(해마다 같은 값은 보통 꼭 그 값), rng = 곱한 기간 범위 글


def _range_in_evidence(rng: tuple, segs: list) -> bool:
    """「각 N × 기간 범위」 의 범위와 N 이 근거의 같은 마디(줄·표 행)에 함께 있는가 — 숫자 경계로 찾는다(「12~5차년도」「2~50」 은 아님)."""
    lo_, hi_, lab, n_ = rng
    lab_re = r"[ \t]?".join(re.escape(ch) for ch in lab)
    r_pat = re.compile(r"(?<![\d.,~∼〜])" + re.escape(lo_) + r"[ \t]*[~∼〜\-–][ \t]*" + re.escape(hi_) + r"(?![\d.,])[ \t]*" + lab_re)
    n_pat = re.compile(r"(?<![\d.,~∼〜])" + re.escape(n_) + r"(?![\d]|[.,]\d)")
    for seg in segs:
        rm = r_pat.search(seg)
        if rm and (n_pat.search(seg, 0, rm.start()) or n_pat.search(seg, rm.end())):
            return True
    return False


def _sum_checks(src: str) -> tuple[list[tuple[int, int, list]], dict]:
    """합계 뒤 괄호 식 — (맞는 합계 자리(시작, 끝, 항 수들, 곱한 기간 범위 글들), 틀린 합계 {수 자리: 글}). 줄마다 괄호 식 20 개까지."""
    good: list = []
    wrong: dict = {}
    pos = 0
    for line in src.split("\n"):
        ls, pos = pos, pos + len(line) + 1
        if "(" not in line and "（" not in line and "=" not in line and "＝" not in line and ":" not in line:
            continue
        n_ = 0
        for am in _NUM_UNIT.finditer(src, ls, ls + len(line)):
            om = _SUM_OPEN.match(src, am.end())
            if not om:
                continue
            n_ += 1
            if n_ > 20:
                break
            prev = src[am.start() - 1] if am.start() > ls else ""
            if prev and re.match(r"[가-힣A-Za-z'’~]", prev) or _SUM_LABEL_AFTER.match(src, am.end()):
                continue
            if re.search(r"\d[ \t]?(?:조|억|천만|백만|만)[ \t]?$", src[max(ls, am.start() - 6):am.start()]):
                continue                                   # 이어 적은 금액의 뒤 덩이(「1억 2천만원」 의 2천만) — 앞 덩이와 함께 읽어야 한다
            ka = _sum_term(src, am.start(), om.start() + len(om.group(0).rstrip()) - 1)   # A 의 단위는 여는 괄호 앞까지(「24백만원(」)
            if not ka or ka[0] is None or ka[3].start() != am.start():
                continue
            kind_a, val_a, tol_a = ka[0], ka[1], ka[2]
            o = om.end()
            if om.group(1) in "(（":
                close = src.find(")" if om.group(1) == "(" else "）", o, ls + len(line))
                if close < 0 or "(" in src[o:close] or "（" in src[o:close] or close - o > 300:
                    continue
                body_hi = close
            else:
                cut = re.search(r"[,;)\]）]|$", src[o:ls + len(line)])
                body_hi = o + cut.start()
            body = src[o:body_hi]
            if "+" in body or "＋" in body:
                bounds, st = [], o
                for pm in re.finditer(r"[+＋]", body):
                    bounds.append((st, o + pm.start()))
                    st = o + pm.end()
                bounds.append((st, body_hi))
            elif om.group(1) in "(（" and kind_a in ("원", "%") and _TOTAL_BEFORE.search(src[max(ls, am.start() - 12):am.start()]):
                # 쉼표 나열은 금액·백분율만 — 사람 수 나열(「총 14명(위원장 1명, 교내 13명, 간사 1명)」)은 겹쳐 셀 수 있어 애매
                bounds, st = [], o
                for pm in _SUM_LIST_COMMA.finditer(body):
                    bounds.append((st, o + pm.start()))
                    st = o + pm.end()
                bounds.append((st, body_hi))
                if len(bounds) < 2:
                    continue
            else:
                continue
            terms = [_sum_term(src, x, y) for x, y in bounds]
            if any(t is False for t in terms):
                continue
            numeric = [t for t in terms if t[0] is not None]
            if len(numeric) < 2:
                continue
            if kind_a not in ("원", "%") and len(numeric) < len(terms):
                continue                                   # 사람 수 식의 수 없는 항(「학과장 위원장+교수 1명」)은 0 이 아니라 한 사람일 수 있다
            if any(t[0] != kind_a for t in numeric):
                continue
            total = sum((t[1] for t in numeric), Decimal(0))
            # 반올림 허용 폭 — 보인 자릿수가 가장 성긴 값의 반 자리(9.4 → 「9백만원」 처럼 반올림해 적은 항을 셈하는 몫)
            # 틀림은 이 넓은 폭 밖일 때만. 맞음(면제)은 합계 자신의 표시 자릿수 폭(tol_a) 안일 때만 — 항 쪽 반올림으로만 맞는 합은
            # 근거 대조로 보낸다(판단 안 함, 12-28 보안 검토 9)
            tol = max([tol_a] + [t[2] for t in numeric]) + Decimal("0.0001")
            diff_ = abs(total - val_a)
            if diff_ > tol:
                wrong[am.start(1)] = am.group(0).strip()
            elif diff_ <= tol_a + Decimal("0.0001"):
                good.append((am.start(), am.end(), [t[3] for t in numeric], [t[4] for t in numeric if t[4]]))
    return good, wrong


def _rewrite_unsupported(text: str, evidence_texts: list[str], mark: bool, context: bool = False) -> tuple[str, list[str]]:
    # 줄 머리 절 번호(「2.2 분야별 추진 실적」)는 값의 근거가 아니다 — 「달성률 2.2%」 가 절 번호 2.2 로 통과했다(11-23)
    idx = _ev_index(evidence_texts)
    evidence_texts = idx["safe"]
    allowed_surface, allowed_canonical, allowed_money = idx["allowed"]
    occ_box: list[dict] = []

    def occ() -> dict:                                   # 맥락 대조가 실제로 필요한 숫자가 나올 때만 근거 자리를 모은다(숫자 없는 칸 값은 건너뜀)
        if not occ_box:
            occ_box.append(_occ_register(_ev_get(idx, "occ", lambda: _occurrences(evidence_texts)), evidence_texts) if context else {})
        return occ_box[0]
    out, masked, last = [], [], 0
    src = text or ""
    spans, derived = derived_spans(src, _ev_get(idx, "years", lambda: _evidence_years(evidence_texts)),
                                   _ev_get(idx, "units", lambda: _evidence_units(evidence_texts)),
                                   _ev_get(idx, "whole", lambda: frozenset(n.replace(",", "") for e in evidence_texts for n in _NUMBER.findall(e or ""))))   # 맞게 셈한 결과는 근거 있는 값(같은 값을 뒤에 다시 써도)
    diff_cands = [d_ for d_ in _differences(src)          # 증감 폭 — 두 피연산자가 근거에 있을 때만 그 자리 하나(맥락 대조는 아래)
                  if all(_fmt(Decimal(z)) in allowed_canonical or z in allowed_surface for z in (d_[2], d_[3]))]
    # 말로 적은 셈 — 「'27년 2,211명은 '26년 2,161명에 신설 50명을 더한 값」「2,211명에서 감축 70명을 차감한 2,141명」. 식(=)이 없어
    # 셈 결과로 보지 못하고 「확인 필요」 로 바꿔 문장이 깨졌다(12-28 v4 1228 요청 17). 같은 줄에 셈 말이 있고, 그 줄의 근거 있는 두 수의
    # 합·차와 같을 때만(맨숫자, 줄마다 수 12개까지)
    spans = spans + _worded_arith_spans(src, lambda z: _fmt(Decimal(z)) in allowed_canonical or z in allowed_surface)
    # 「…당」 으로 적은 몫(「12개사(트랙당 3개사)」) — 같은 줄의 근거 있는 수를 근거·글에 있는 개수로 나눈 값일 때만
    spans = spans + _per_unit_spans(src, lambda z: _fmt(Decimal(z)) in allowed_canonical or z in allowed_surface,
                                    _ev_get(idx, "join", lambda: re.sub(r"\s+", " ", "\n".join(str(e or "") for e in evidence_texts))))
    spans = spans + code_spans(src)                      # 코드(``` 블록·`글`)의 숫자는 수치가 아니다 — 「range(1, 101(근거 확인 필요))」(11-28)
    # 「(표81 참조)」「<표 3>」「그림 2」「[증빙 1]」 — 문서 안 표·그림·증빙을 가리키는 번호는 수치가 아니다. 겹친 표를 코드가 「(표81 참조)」 로
    # 바꿔 넣자 81 이 근거에 없는 수치로 막혀 서브 글이 버려졌다(12-24 v4 회차 요청 24). 뒤가 닫는 괄호·참조·조사·줄 끝일 때만 번호로 본다
    # (fail-closed — 「증빙 500명」「도표 95%」「표 81개」 처럼 단위가 붙으면 수치 그대로)
    spans = spans + [(m_.start(1), m_.end(1)) for m_ in
                     re.finditer(r"(?<![가-힣])(?:표|그림|도식|도표|증빙|붙임|별첨|서식)[ \t]*(\d{1,4}(?:[-.]\d{1,3})?)(?![\d,.])"
                                 r"(?=[ \t]*[)\]>〉］）》]|[ \t]*(?:참조|참고)|(?:과|와|의|에서|에|은|는|을|를|이|가|처럼)(?![가-힣])|[ \t]*$)", src, re.M)]
    allowed_canonical = allowed_canonical | derived
    bare_ = _ev_get(idx, "bare", lambda: _bare_money(evidence_texts))
    # 근거 금액 표 칸의 (칸 수, 칸 단위로 읽은 원 값) — 겉모양 수와 읽은 값이 함께 맞아야(_supported 의 큰 단위 금액)
    bare_read_ = _ev_get(idx, "bare_read", lambda: _bare_read(evidence_texts))
    jo_ok_ = _ev_get(idx, "jo_ok", lambda: _jo_values(evidence_texts))
    # 셈 말 없이 「합계」「총」 으로 적은 합 — 「… 12,000천원, … 12,000천원으로 합계 24,000천원」(12-28 v4 1228 요청 23 「합계 [확인 필요]」).
    # 같은 줄 앞쪽의 이어진 같은 단위 수(둘 이상, 모두 근거 있는 값)의 합과 꼭 같을 때만 그 자리 하나
    bmap_ = None

    def _term_ok(mm) -> bool:
        """더한 항이 본 관문을 그대로 통과하는가 — 근거 대조·단위 대조에 더해 맥락 대조(작은 수 처리 포함)까지(보안 검토 12-28)."""
        nonlocal bmap_
        # 크기와 상관없이 먼저 근거 대조·단위 대조, context 면 맥락 대조까지(보안 검토 12-28 3차: 작은 수·구조 숫자를 바로 통과시켜
        # 근거 없는 항으로도 합계가 면제됐다). 작은 항은 맥락 대조 없이는 확인할 수 없으니 context 가 꺼져 있으면 그 합계는 면제하지 않는다
        small_ = _small_num(src, mm)
        if not _supported(src, mm, allowed_surface, allowed_canonical, allowed_money, bare_, bare_read_, jo_ok_):
            return False
        if bmap_ is None:
            bmap_ = _ev_get(idx, "bare_map", lambda: _bare_units_map(evidence_texts))
        if _unit_mismatch(src, mm, bmap_, allowed_money, bare_, derived,
                          _ev_get(idx, "scaled", lambda: _scaled_amounts(evidence_texts))):
            return False
        if _kind_mismatch(src, mm, _ev_get(idx, "kinds", lambda: _value_kinds(evidence_texts)), allowed_money, bare_, derived):
            return False
        if not context:
            return not small_
        if _context_fail(src, mm, occ(), small=small_) is not None:
            return False
        # 본 관문과 같게 — 반대 뜻·다른 것을 가리키는 라벨에 딸린 값이면 항으로 쓰지 않는다(보안 검토 12-30)
        return (_flipped_label(src, mm, evidence_texts, idx) or _mismatched_label(src, mm, evidence_texts, idx)) is None
    spans = spans + _total_spans(src, _term_ok)
    spans = spans + _prose_table_total_spans(src, _term_ok)
    # 합계 뒤 괄호 식(「24백만원(9백만원 + 10백만원 + 비예산)」) — 합이 맞고 항이 모두 본 관문을 지나면 그 합계 자리는 근거 있는 값,
    # 합이 틀리면 그 합계는 근거가 있어도 가린다(12-28 v4 1229 요청 18). 「합계 24」 처럼 앞 항을 더하는 꼴은 위 _total_spans
    sum_good, wrong_sums = _sum_checks(src)
    for a_, b_, terms_, ranges_ in sum_good:
        if ranges_:
            # 「각 N × 기간 범위」 로 맞춘 합은 그 범위와 N 이 근거의 같은 마디(줄·표 행)에 함께 있을 때만 면제 — 본문이 지은 기간으로
            # 합을 맞출 수 있다(12-28 보안 검토 9·10). 아니면 판단 안 함(근거 대조로)
            segs = _ev_get(idx, "sumsegs", lambda: [x for e in evidence_texts for x in re.split(r"\n|‖", str(e or "")) if x.strip()])
            if not all(_range_in_evidence(r_, segs) for r_ in ranges_):
                continue
        if all(_term_ok(t_) for t_ in terms_):
            spans.append((a_, b_))
    # 증감 폭의 피연산자도 context 면 맥락 대조를 지나야 한다 — 근거의 「15명·50명」 으로 「15개사 → 50개사로 35개사」 의 35 가 받아지던 것
    # (12-28 보안 검토 5차, 화살표 사슬과 같은 기준)
    for a_, b_, _x, _y, pa_, pb_ in diff_cands:
        if context:
            ms_ = [_NUM_UNIT.match(src, p_) for p_ in (pa_, pb_)]
            if not all(ms_) or any(_context_fail(src, mm_, occ(), small=_small_num(src, mm_)) is not None
                                   for mm_ in ms_):
                continue
        spans.append((a_, b_))
    # 화살표 연차 줄의 처음→끝 차이·배수(「15개사 → … → 50개사로 3.3배 증가」) — 사슬 값마다 본 관문(_term_ok)을 지날 때만
    spans = spans + _arrow_change_spans(src, _term_ok, allowed_money | bare_)
    # 본문 표 % 열(합계 대비 몫) — 같은 행 수 열 ÷ 같은 열 합계 행 × 100 이 맞고 두 값이 본 관문을 지날 때만 그 칸
    spans = spans + _share_spans(src, _term_ok)
    # 큰 단위 금액의 반올림(「175.2억」 ← 근거 17,520,942,513원) — 보인 자릿수 반 단위 안에 근거 금액이 있을 때만
    money_sorted_ = _ev_get(idx, "money_sorted", lambda: sorted(Decimal(x) for x in (allowed_money | bare_) if re.fullmatch(r"\d+(?:\.\d+)?", str(x))))
    spans = spans + _rounded_money_spans(src, money_sorted_, _ev_get(idx, "won_full", lambda: _won_full_values(evidence_texts)))
    if derived:
        # 셈한 값을 다음 식에 다시 쓴 이어진 금액(「2억 2,500만 원 + …」)은 합친 값으로 본다 — 「2억」「2,500만」 을 따로 보면 근거 없음이 된다
        for am in re.finditer(r"(?:" + _BIG + r"\s?)+(?:\d{1,3}(?:,\d{3})+|\d+)?", src):
            v = _amount_value(am.group(0))
            if v is not None and _fmt(Decimal(v.numerator) / Decimal(v.denominator)) in derived:
                spans.append((am.start(), am.end()))
    bad_dates = wrong_dates(src) if mark else []         # 틀린 날짜 셈 — 연도라도 표시(대화 답만)
    # 근거(작업본 글 포함)에서 줄 머리 절 번호(「2.2 분야별 추진 실적」) — 본문의 「2.2표」「2.1및」 은 절을 가리키는 말이다(11-23: 관문이
    # 맥락 대조로 막아 「2. 추진 실적」 절이 두 번 거절당했다)
    ev_dates = _ev_get(idx, "dates", lambda: evidence_dates(evidence_texts))   # 근거에 있는 날짜를 「11.10.」 처럼 줄여 쓴 것은 날짜다(11-23 21차 B)
    sec_nos = _ev_get(idx, "secs", lambda: {m_.group(2) for ev in evidence_texts for m_ in _SEC_HEAD.finditer(ev or "")})
    months_ok = _ev_get(idx, "months", lambda: span_months(evidence_texts))    # 근거 기간의 개월 수(「2026. 3. ~ 2026. 11.」 → 8·9)
    ev_join = _ev_get(idx, "join", lambda: re.sub(r"\s+", " ", "\n".join(str(e or "") for e in evidence_texts))) if context else ""
    # 근거 수를 옮기다 자리가 잘린 수(「+2,300」 → 「+2,30명」) — 쉼표 뒤가 세 자리가 아니면 「2」 와 「30」 으로 따로 보여 30 이 다른 곳의
    # 30 으로 통과했다(12-25 v4 1224b 요청 26: 제조로봇 인력 수요 +2,30명이 두 절에 그대로). 근거에 그 꼴로 시작하는 더 긴 수가 있을 때만
    # 면제 자리는 합쳐 정렬해 두고 bisect — 숫자마다 면제 목록 전체를 훑으면 숫자 수 × 면제 수가 됐다(12-29 긴 글 시간 점검)
    import bisect
    cover_a, cover_b = [], []
    for a_, b_ in sorted(x for x in spans if x[0] < x[1]):
        if cover_a and a_ <= cover_b[-1]:
            cover_b[-1] = max(cover_b[-1], b_)
        else:
            cover_a.append(a_)
            cover_b.append(b_)
    cuts = {}
    for cm in re.finditer(r"(?<![\d,.])(\d{1,3},\d{1,2})(?![\d,])", src):
        dg_ = cm.group(1).replace(",", "")                    # 근거 쪽은 쉼표를 뺀 꼴(「2300」)로 모여 있다
        if dg_ not in allowed_surface and any(len(str(x)) > len(dg_) and f"{int(x):,}".startswith(cm.group(1))
                                              for x in allowed_surface if str(x).isdigit()):
            cuts[cm.start(1)] = cm.end(1)
    for m in _NUM_UNIT.finditer(src):
        if m.start(1) in wrong_sums and m.start() >= last:
            # 괄호 식의 합과 다른 합계 — 다른 면제·근거와 상관없이 가린다(셈이 틀린 수)
            if mark:
                end = m.end()
                while end < len(src) and src[end] in "%개명원건회배년월일점":
                    end += 1
                out.append(src[last:end] + FLAG)
                last = end
            else:
                out.append(src[last:m.start(1)] + "○○")
                last = m.end(1)
            masked.append(wrong_sums[m.start(1)])
            continue
        k_cov = bisect.bisect_right(cover_a, m.start()) - 1
        if k_cov >= 0 and m.start() < cover_b[k_cov]:
            continue
        if m.start() in cuts and m.start() >= last:
            end = cuts[m.start()]
            if mark:
                out.append(src[last:end] + FLAG)
            else:
                out.append(src[last:m.start()] + "○○")
            masked.append(src[m.start():end])
            last = end
            continue
        surface = m.group(1).replace(",", "")
        unit = m.group(2)
        after = src[m.end():m.end() + 2]
        # 숫자 앞이 줄 머리 공백뿐인가 — 줄의 첫 글자 자리로 본다(숫자마다 줄 앞을 자르지 않게, 12-28 보안 검토 8차)
        if _line_shape(src, m.start())[2] >= m.start() and re.match(r"[.)]\s", after):
            continue                                          # 목록 번호 「1. 」「2) 」
        if m.start() < last:
            continue
        if any(a <= m.start() < b for a, b in bad_dates):
            end = b_end(bad_dates, m.start())
            out.append(src[last:end] + FLAG)
            masked.append(src[m.start():end].strip())
            last = end
            continue
        if _YEAR_LIKE.match(surface) and not unit and "," not in m.group(1):
            continue                                          # 연도 — 큰 단위가 붙거나 쉼표로 적은 수(「2,026천원」「2026천원」)는 금액이라 본다(보안 검토 32 남은 틈)
        if "." in surface and surface in sec_nos and not unit and not _pct_after(src, m.end()) \
                and _counter_at(src, m.end()) not in ("명", "원", "건", "회", "개", "곳", "점", "배", "시간"):
            continue                                          # 절 번호를 가리키는 말(「2.2표」「2.1 및」)
        if _month_day(src, m) or (not unit and _MD.fullmatch(surface) and _norm_md(surface) in ev_dates
                                  and re.match(r"\.?\s*[),·]|\.\s|\.$", src[m.end(1):m.end(1) + 2] or ".")):
            continue                                          # 월.일 날짜(「11.30.~12.1.」「6.25(월)」) — 날짜는 수치 점검 대상이 아니다
        if re.fullmatch(r"\d{2}(?:\.(?:0?[1-9]|1[0-2]))?", surface) and src[max(0, m.start() - 1):m.start()] in ("’", "'", "‘"):
            continue                                          # 줄인 연도 「’26」「’26.9월」 — 날짜다
        before, after1 = src[max(0, m.start() - 1):m.start()], src[m.end(1):m.end(1) + 2]
        if (before in ("-", "/", ":", "~", ".") and m.start() >= 2 and src[m.start() - 2].isdigit()) or re.match(r"[-/:]\d", after1) \
                or re.match(r"\.\d", after1):
            continue                                          # 전화번호·날짜·코드(010-1234-5678, 2026.4.3, 3/4)는 수치가 아니다
        tail = src[m.end():m.end() + 1]
        if (not unit and "." not in surface and _counter_at(src, m.end()) == "년"
                and int(surface) in _line_year_spans(src, m.start(), _ev_get(idx, "years", lambda: _evidence_years(evidence_texts)))):
            continue                                          # 같은 줄 연도 범위의 햇수(「2023~2025년 3년 연속」) — 셈한 값(12-25 v4 1224b 요청 12)
        if not unit and "." not in surface and int(surface) in months_ok and _counter_at(src, m.end()) == "개월":
            continue                                          # 근거 기간을 개월 수로 셈한 값
        if context and not unit and "." not in surface and _enum_count_ok(src, m, _counter_at(src, m.end()), ev_join):
            continue                                          # 바로 붙은 열거(근거의 항목들)를 센 값
        if not unit and "." not in surface and _list_count_ok(
                src, m, _ev_get(idx, "join", lambda: re.sub(r"\s+", " ", "\n".join(str(e or "") for e in evidence_texts)))):
            continue                                          # 바로 앞에 나열한 항목 수(「A, B, C, D의 4대축」)
        small = not unit and _small_num(src, m)
        ctx_label = None
        if small:
            if not context or Decimal(surface) <= 1 or (_counter_at(src, m.end()) in _STRUCTURAL and _attached_counter(src, m.end())):
                continue                                      # 구조 숫자·날짜 단위·「1」 은 예전처럼 보지 않는다
            ctx_label = _context_fail(src, m, occ(), small=True)
            if ctx_label is None and _kind_mismatch(src, m, _ev_get(idx, "kinds", lambda: _value_kinds(evidence_texts)),
                                                    allowed_money, bare_, derived):
                ctx_label = m.group(0).strip()             # 근거에서 다른 갈래(금액·%·셈)로만 나오는 값
            if ctx_label is None:
                ctx_label = _flipped_label(src, m, evidence_texts, idx) or _mismatched_label(src, m, evidence_texts, idx)   # 반대 뜻·다른 것을 가리키는 라벨에 딸린 값
                if ctx_label is None:
                    continue
        elif _supported(src, m, allowed_surface, allowed_canonical, allowed_money, bare_, bare_read_, jo_ok_) \
                and not _unit_mismatch(src, m, _ev_get(idx, "bare_map", lambda: _bare_units_map(evidence_texts)),
                                       allowed_money, bare_, derived,
                                       _ev_get(idx, "scaled", lambda: _scaled_amounts(evidence_texts))) \
                and not _kind_mismatch(src, m, _ev_get(idx, "kinds", lambda: _value_kinds(evidence_texts)), allowed_money, bare_, derived):
            ctx_label = _context_fail(src, m, occ(), small=False) if context else None
            if ctx_label is None and context:
                ctx_label = _flipped_label(src, m, evidence_texts, idx) or _mismatched_label(src, m, evidence_texts, idx)   # 반대 뜻·다른 것을 가리키는 라벨에 딸린 값
            if ctx_label is None:
                continue
        if mark:
            end = m.end()
            while end < len(src) and src[end] in "%개명원건회배년월일점":
                end += 1                                   # 단위까지 붙여 「300명(근거 확인 필요)」
            out.append(src[last:end] + FLAG)
            last = end
        else:
            out.append(src[last:m.start(1)] + "○○")
            last = m.end(1)
        masked.append(ctx_label or m.group(0).strip())
    out.append(src[last:])
    return "".join(out), masked


# ---------------------------------------------------------------- 반대 뜻 라벨
# 수는 자료에 있는데 그 수가 「반대 뜻의 라벨」(비특성화 ↔ 특성화, 비전임 ↔ 전임)에 딸린 값인 경우 — 12-28 v4 1229 요청 13: 「6개 특성화 학과는 …
# 정원 1,443명」 의 1,443명은 자료에서 「비특성화 분야」 행의 값이라 사실이 뒤집혔는데 수가 자료에 있어 관문을 지났다.
# 부정 접두(비·미·무·불·非)는 떼어 낸 나머지가 자료·본문에 접두 없이도 낱말로 쓰일 때만 접두로 본다(「비율·비용·미래」 는 나머지가 한 글자거나
# 따로 쓰이지 않아 접두가 아니다 — 낱말 목록 없이 자료로 판단). 막는 규칙이라 애매하면 통과: 자료 쪽 그 수의 자리가 모두 반대 라벨이고,
# 본문 쪽 그 수 앞(같은 문장·같은 표 행)에 한쪽 꼴만 있을 때만 근거 없음으로 본다.
_NEG_CH = "비미무불非"
_NEG_TOKEN = re.compile(r"(?<![가-힣])[비미무불非]([가-힣]{2,8})")
_NUMERIC_ONLY = re.compile(r"[\d.,]+\s*[가-힣%]{0,3}")
_DITTO = {"〃", "″", '"', "”", "''", "〃〃"}
_CLAUSE_CUT = re.compile(r"(?<!\d),|,(?!\d)|[;，；\n]|다\.|[.!?。](?=\s)")    # 숫자 사이 쉼표(1,585)는 마디 끝이 아니다
_POLAR_MAX_OCC = 200


def _is_table_line(line: str) -> bool:
    return line.lstrip().startswith("|") or line.count(" | ") >= 2


def _clause_before(text: str, lo: int, pos: int, limit: int = 160) -> str:
    """pos 앞 같은 마디(쉼표·문장 끝 뒤)의 글 — 자료 쪽 수의 라벨 자리."""
    seg = text[max(lo, pos - limit):pos]
    cuts = [x.end() for x in _CLAUSE_CUT.finditer(seg)]
    return seg[cuts[-1]:] if cuts else seg


def _row_text_cells(text: str, ls: int, cells: list) -> list:
    """표 행의 글 칸 (열, 글) — 「〃」 는 윗줄 같은 열 칸으로, 수 칸·빈 칸은 뺀다."""
    parts = []
    prev_rows = None
    for j in range(len(cells)):
        c = cells[j][1].strip()
        if not c or _NUMERIC_ONLY.fullmatch(c):
            continue
        if c in _DITTO:
            if prev_rows is None:                       # 윗줄들(같은 표, 30 줄까지)
                prev_rows, end = [], ls - 1
                while end > 0 and len(prev_rows) < 30:
                    st = text.rfind("\n", 0, end) + 1
                    pl = text[st:end]
                    if not _is_table_line(pl):
                        break
                    prev_rows.append([x[1].strip() for x in _cells(pl)])
                    end = st - 1
            c = next((r[j] for r in prev_rows if j < len(r) and r[j] and r[j] not in _DITTO), "")
        parts.append((j, c[:_CELL_MAX]))
    return parts


def _tm_get(memo: dict, key, text: str, default):
    """글 자리 기억 꺼내기 — 항목에 글을 함께 두고 같은 글 객체일 때만(보안 검토 27: id(글) 만 열쇠면 풀린 글의 id 가 다른 글에 다시 쓰여
    그 글의 칸·행 조각을 돌려줄 수 있다). 글을 쥐고 있으니 항목이 있는 동안 id 가 다시 쓰이지도 않는다."""
    v = memo.get(key)
    return v[1] if v is not None and v[0] is text else default


def _tm_put(memo: dict, key, text: str, val) -> None:
    memo[key] = (text, val)


def _table_labels(text: str, ls: int, line: str, k: int, cells: list, memo: dict | None = None) -> str:
    """표 수 칸의 라벨 — 같은 행의 왼쪽 글 칸(「〃」 는 윗줄 같은 열 칸으로)과 표 첫 줄의 같은 열 칸."""
    # 행의 글 칸은 행마다 한 번만 모은다 — 칸이 수천인 한 행에서 수마다 왼쪽 칸을 다 훑으면 칸 수의 제곱이 됐다(12-29 긴 글 시간 점검)
    rkey = ("rowparts", id(text), len(text), ls)
    row_parts = _tm_get(memo, rkey, text, None) if memo is not None else None
    if row_parts is None:
        row_parts = _row_text_cells(text, ls, cells)
        if memo is not None:
            _tm_put(memo, rkey, text, row_parts)
    parts = [c for j, c in row_parts if j < k]
    # 표 첫 줄 — 윗줄로 거슬러 찾되, 이미 찾은 줄의 표 첫 줄은 다시 쓴다(같은 표의 수마다 맨 위까지 거스르면 행 수의 제곱이 된다)
    if memo is None:
        memo = {}
    key0 = (id(text), len(text), ls)
    head = _tm_get(memo, key0, text, False)
    if head is False:
        head, end, seen = None, ls - 1, []
        while end > 0:
            st = text.rfind("\n", 0, end) + 1
            hit = _tm_get(memo, (id(text), len(text), st), text, False)
            if hit is not False:
                head = hit if hit is not None else st
                break
            pl = text[st:end]
            if not _is_table_line(pl):
                break
            head, end = st, st - 1
            seen.append(st)
            if ls - st > 20000:
                break
        _tm_put(memo, key0, text, head)
        for st in seen:
            if _tm_get(memo, (id(text), len(text), st), text, False) is False:
                _tm_put(memo, (id(text), len(text), st), text, head)
    # 머리줄 — 표 첫 줄부터 수 칸이 나오기 전 줄까지(넷까지, 「교원 수」 아래 「전임교원 | 비전임교원」 같은 둘째 머리줄도)
    hp = head
    for _ in range(4):
        if hp is None or hp >= ls:
            break
        he = text.find("\n", hp)
        he = len(text) if he < 0 else he
        hc = [x[1].strip() for x in _cells(text[hp:he])]
        if any(_NUMERIC_ONLY.fullmatch(c) for c in hc if c):
            break
        if k < len(hc) and hc[k] and hc[k] not in _DITTO:
            parts.append(hc[k][:_CELL_MAX])
        hp = he + 1
    return " | ".join(parts)


def _label_at(text: str, pos: int, end: int, draft: bool = False, memo: dict | None = None) -> str:
    """수 하나의 라벨 글 — 표 수 칸이면 행 왼쪽 글 칸·열 머리, 글 칸·문단이면 같은 마디의 앞 글(본문은 같은 문장, 같은 단위 앞 수 뒤부터)."""
    import bisect
    ls = text.rfind("\n", 0, pos) + 1
    # 표 줄의 칸 나누기는 줄마다 한 번(memo 에) — 칸이 수천인 한 행에서 수마다 줄을 자르고 다시 나누면 칸 수의 제곱이 됐다(12-29 긴 글 시간 점검)
    ckey = ("cells", id(text), len(text), ls)
    ent = _tm_get(memo, ckey, text, None) if memo is not None else None
    if ent is None:
        le = text.find("\n", pos)
        line = text[ls:len(text) if le < 0 else le]
        ent = False
        if _is_table_line(line):
            cells_ = _cells(line)
            ent = (cells_, [o for o, _c in cells_])
        if memo is not None:
            _tm_put(memo, ckey, text, ent)
    if ent:
        cells, starts = ent
        rel = pos - ls
        k = bisect.bisect_right(starts, rel) - 1
        if k < 0 or not (rel < cells[k][0] + len(cells[k][1])):
            k = None
        if k is not None:
            if _NUMERIC_ONLY.fullmatch(cells[k][1].strip()):
                return _table_labels(text, ls, "", k, cells, memo)
            lo = ls + cells[k][0]
            return text[max(lo, pos - 160):pos] if draft else _clause_before(text, lo, pos)
    if not draft:
        return _clause_before(text, ls, pos)
    # 본문: 같은 문장 앞부분, 같은 셈 단위의 앞 수가 있으면 그 뒤부터(「비전임 12명, 전임 30명」 의 30 은 「전임」 만)
    seg_lo = max(ls, pos - 200)
    seg = text[seg_lo:pos]
    cuts = [x.end() for x in re.finditer(r"다\.|[.!?。](?=\s)", seg)]
    if cuts:
        seg_lo += cuts[-1]
    unit = _counter_at(text, end)
    for nm_ in _NUM_UNIT.finditer(text, seg_lo, pos):
        if nm_.end() <= pos and _counter_at(text, nm_.end()) == unit and not nm_.group(2):
            seg_lo = nm_.end()
    return text[seg_lo:pos] + " ‖ " + _after_label(text, end)


def _after_label(text: str, end: int) -> str:
    """본문 수 뒤에 붙인 라벨 — 단위 뒤 같은 마디에서 다음 수 앞까지(24 자). 「119명 비전임」「450명 인증」 처럼 이름을 수 뒤에 적은 꼴."""
    seg = text[end:end + 24]
    cut = re.search(r"[\d\n,;，；(（)）]|다\.|[.!?。](?=\s)", seg)
    return seg[:cut.start()] if cut else seg


def _polarity(label: str, word: str) -> str | None:
    """라벨 글에서 낱말의 꼴 — 접두 없는 꼴만 있으면 "plain", 부정 접두 꼴만 있으면 "neg", 둘 다이거나 없으면 None."""
    plain = neg = False
    for mm in re.finditer(re.escape(word), label):
        i = mm.start()
        c = label[i - 1] if i else ""
        if c and c in _NEG_CH and (i < 2 or not ("가" <= label[i - 2] <= "힣")):
            neg = True
        elif not c or not ("가" <= c <= "힣"):
            plain = True
    if plain == neg:
        return None
    return "plain" if plain else "neg"


def _num_occurrences(evidence_texts: list) -> dict:
    out: dict = {}
    for ti, e in enumerate(evidence_texts):
        for nm_ in _NUMBER.finditer(str(e or "")):
            try:
                key = _fmt(Decimal(nm_.group(0).replace(",", "")))
            except Exception:
                continue
            pct = _pct_after(str(e), nm_.end())     # % 값과 셈 값(99% ↔ 99명)은 다른 값
            out.setdefault((key, pct), []).append((ti, nm_.start(), nm_.end()))
    return out


# ---------------------------------------------------------------- 다른 것을 가리키는 라벨
# 8회차(반대 뜻 라벨)를 넓힌 것 — 수는 자료에 있는데 자료에서 그 수가 딸린 라벨과 본문에서 그 수에 붙인 라벨이 서로 다른 것을 가리키는 경우.
# 12-28 v4 1229 요청 20: 「공학·ICT계열 취업률 76.4%(교원 54명, 학생 119명)」 의 119 는 자료 표에서 「비전임교원(명)」 열의 값이다.
# 가리는 조건(막는 규칙이라 애매하면 통과): 본문 수 바로 앞 낱말 L 이 (가) 자료에 낱말로 나오고, (나) 자료에서 그 수의 모든 자리 라벨
# (열 머리·행 머리·앞 마디)에 L 이 없고 L 과 겹치는 라벨 낱말(서로 포함 — 「전임교원」 ↔ 「교원」, 「재학생」 ↔ 「학생」)도 없으며,
# (다) 자료 쪽 자리마다 같은 셈 단위(명이면 명)가 읽히고 라벨 낱말이 있을 때만. 낱말 목록은 두지 않는다.
_LABEL_WORD = re.compile(r"[가-힣A-Za-z][가-힣A-Za-z·]*[가-힣A-Za-z]")
_LEAD_WORD = re.compile(r"([가-힣A-Za-z][가-힣A-Za-z·]*[가-힣A-Za-z])[ \t]*[:：]?[ \t]*$")
_PAREN_UNIT_IN = re.compile(r"[(（][ \t]*([가-힣%]{1,3})[ \t]*[)）]")
_POST_PARTICLE = re.compile(r"(?:은|는|이|가|을|를|의|도|와|과|로|으로|에|에서)$")
_MISMATCH_MAX_OCC = 30


def _occ_unit(text: str, end: int, label: str) -> str | None:
    """자료 쪽 수 자리의 셈 단위 — 수 뒤 단위, 없으면 라벨(열 머리 「비전임교원(명)」)의 괄호 단위 하나."""
    c = _counter_at(text, end)
    if c:
        return c
    if _pct_after(text, end):
        return "%"
    us = {x.group(1) for x in _PAREN_UNIT_IN.finditer(label)}
    return next(iter(us)) if len(us) == 1 else None


def _mismatched_label(src: str, m: re.Match, evidence_texts: list, idx: dict) -> str | None:
    """본문 수 앞 라벨이 자료에서 그 수가 딸린 라벨과 다른 것을 가리키면 그 수의 글, 아니면 None(애매하면 None)."""
    ls = src.rfind("\n", 0, m.start(1)) + 1
    line_end = src.find("\n", m.start(1))
    if _is_table_line(src[ls:len(src) if line_end < 0 else line_end]):
        return None                                    # 본문 표 칸은 보지 않는다(라벨이 머리줄·행에 흩어져 애매)
    lm = _LEAD_WORD.search(src[max(ls, m.start(1) - 24):m.start(1)])
    if not lm:
        return None
    word = _POST_PARTICLE.sub("", lm.group(1)) if len(lm.group(1)) > 2 else lm.group(1)
    if len(word) < 2 or word in _QUALIFIERS:
        return None                                    # 「누적·평균·목표」 같은 꾸밈말은 무엇을 세는 이름이 아니다
    unit = _counter_at(src, m.end())
    if not unit or m.group(2) or _pct_after(src, m.end()) or unit in _STRUCTURAL or unit.startswith("원"):
        return None                                    # 셈 단위(명·개·건…)로 센 수만 — 비율·금액·구조 숫자는 라벨이 지표 이름이라 맞대기 어렵다
    ev_join = _ev_get(idx, "join", lambda: re.sub(r"\s+", " ", "\n".join(str(e or "") for e in evidence_texts)))
    wcache = _ev_get(idx, "labelword", dict)
    if (word, unit) not in wcache:
        w_ = re.escape(word)
        u_ = re.escape(unit)
        # (가) 자료에서도 같은 단위로 무엇을 세는 이름으로 쓰인 낱말만 — 「학생 2,161명」「학생 수(명)」. 「기준」「입력」 같은 말은 판단하지 않는다
        wcache[(word, unit)] = bool(re.search(r"(?<![가-힣A-Za-z])" + w_ + r"[ \t]?(?:수)?[ \t]*[:：]?[ \t]*(?:\d[\d,]*[ \t]?" + u_
                                              + r"(?![가-힣])|[(（][ \t]*" + u_ + r"[ \t]*[)）])", ev_join))
    if not wcache[(word, unit)]:
        return None
    pct = False
    occs = _ev_get(idx, "numocc", lambda: _num_occurrences(evidence_texts)).get((_fmt(Decimal(m.group(1).replace(",", ""))), pct))
    if not occs or len(occs) > _MISMATCH_MAX_OCC:
        return None
    after_words = [w for w in _LABEL_WORD.findall(_after_label(src, m.end())) if len(w) >= 2]
    # 수 앞 같은 마디의 다른 낱말(셋까지) — 「전체 정원은 2,161명」 의 「전체」 가 자료 라벨 「전체」 와 겹치면 같은 것을 가리킨다
    pre = src[max(ls, m.start(1) - 40):m.start(1)]
    cut_ = [x.end() for x in re.finditer(r"[\d\n,;，；(（)）]|다\.|[.!?。](?=\s)", pre)]
    after_words += [w for w in _LABEL_WORD.findall(pre[cut_[-1]:] if cut_ else pre) if len(w) >= 2][-3:]
    lab_cache = _ev_get(idx, "numlabel", dict)
    conflict = 0
    for ti, a, b in occs:
        if (ti, a) not in lab_cache:
            lab_cache[(ti, a)] = _label_at(str(evidence_texts[ti]), a, b, memo=_ev_get(idx, "tabtop", dict))
        lab = lab_cache[(ti, a)]
        o_unit = _occ_unit(str(evidence_texts[ti]), b, lab)
        if o_unit is not None and o_unit != unit:
            continue                                   # 단위가 읽히고 다른 자리(「학생 상담 119건」)는 이 수(…명)의 근거가 아니어서 판단에서 뺀다
        # 아래 면제(빈 라벨·라벨 겹침)는 같은 단위이거나 단위를 못 읽은 자리에만 — 다른 단위 자리의 라벨이 판정을 무력화하지 않게(12-28 보안 검토 9)
        words = [w for w in _LABEL_WORD.findall(_PAREN_UNIT_IN.sub(" ", lab)) if len(w) >= 2]
        if not words:
            return None                                # 라벨을 못 읽었다(「취업대상자 수(명) ; 600」 처럼 펼친 표) — 애매
        if any(word in w or w in word for w in words) or any(x in w or w in x for x in after_words for w in words):
            return None                                # (나) 같은 것을 가리키는 라벨(줄임·포함, 수 뒤에 적은 이름 「450명 인증」 도)이 있다
        if o_unit == unit:
            conflict += 1                              # (다) 같은 단위를 세는 다른 이름에 딸린 자리(단위 못 읽은 자리는 세지 않는다 — 쪽 번호 「p.119」)
    return m.group(0).strip() if conflict else None


def _flipped_label(src: str, m: re.Match, evidence_texts: list, idx: dict) -> str | None:
    """본문 수가 자료에서 반대 뜻 라벨에만 딸린 값이면 그 수의 글, 아니면 None(애매하면 None)."""
    # 본문 표 칸 라벨도 글 기억(_text_memo)으로 표 첫 줄을 한 번만 찾는다 — 넘기지 않으면 칸마다 표 맨 위까지 거슬러 행 수의 제곱이 됐다
    # (12-29 보안 검토 25 뒤 % 머리 칸이 이 길로 오며 드러남)
    d_label = _label_at(src, m.start(1), m.end(), draft=True, memo=_text_memo(src))
    if not d_label:
        return None
    pct = _pct_after(src, m.end()) and not m.group(2)
    occs = _ev_get(idx, "numocc", lambda: _num_occurrences(evidence_texts)).get((_fmt(Decimal(m.group(1).replace(",", ""))), pct))
    if not occs or len(occs) > _POLAR_MAX_OCC:
        return None
    lab_cache = _ev_get(idx, "numlabel", dict)          # 자료 쪽 자리의 라벨은 묶음마다 한 번(표 머리까지 거스르는 일을 수마다 되풀이하지 않게)
    labels = []
    for ti, a, b in occs:
        if (ti, a) not in lab_cache:
            lab_cache[(ti, a)] = _label_at(str(evidence_texts[ti]), a, b, memo=_ev_get(idx, "tabtop", dict))
        labels.append(lab_cache[(ti, a)])
    words: set = set()
    plain_cache = _ev_get(idx, "plainword", dict)
    src_cache = _ev_get(idx, "plainsrc", dict)             # 본문 쪽도 낱말마다 한 번만 찾는다(본문 수가 많으면 수마다 본문 전체를 다시 훑게 된다)
    if src_cache.get("") is not src:
        src_cache.clear()
        src_cache[""] = src

    def _plain_in_src(w: str) -> bool:
        if w not in src_cache:
            src_cache[w] = bool(re.search(r"(?<![가-힣])" + re.escape(w), src))
        return src_cache[w]
    ev_join = _ev_get(idx, "join", lambda: re.sub(r"\s+", " ", "\n".join(str(e or "") for e in evidence_texts)))
    for lab in [d_label] + labels:
        for tm in _NEG_TOKEN.finditer(lab):
            rest = tm.group(1)
            for n_ in range(len(rest), 1, -1):          # 접두 없는 꼴로도 쓰이는 가장 긴 앞부분(「특성화분야는」 → 「특성화분야」·「특성화」)
                w = rest[:n_]
                if w not in plain_cache:
                    pat = re.compile(r"(?<![가-힣])" + re.escape(w))
                    plain_cache[w] = bool(pat.search(ev_join))
                if plain_cache[w] or _plain_in_src(w):
                    words.add(w)
                    break
    for w in sorted(words, key=len, reverse=True):
        side = _polarity(d_label, w)
        if side is None:
            continue
        other = "neg" if side == "plain" else "plain"
        sides = [_polarity(lab, w) for lab in labels]
        # 같은 수가 접두 없는(같은 꼴) 라벨이나 두 꼴이 섞인 라벨에도 있으면 통과. 라벨에 그 낱말이 없는 자리(「〃」 를 풀지 못한 첫 줄·
        # 다른 맥락의 같은 수)는 판단에서 빼되, 그런 자리가 반대 라벨 자리보다 많으면 애매로 보고 통과
        if any(x is not None and x != other for x in sides) or any(w in lab and x is None for lab, x in zip(labels, sides)):
            continue
        n_other = sum(1 for x in sides if x == other)
        if n_other and n_other >= len(sides) - n_other:
            return m.group(0).strip()
    return None


def scale_slips(bad: list[str], evidence_texts: list[str]) -> list[str]:
    """막힌 수치 가운데 근거의 금액과 자릿수만 다른 것(10·100·1000·10000배) — 「1억 2천만 원」 을 12,000,000 으로 옮겨
    관문에 다섯 번 막히고도 같은 값을 되풀이했다(11-24 26차 B 한번에). 맞는 값은 모델이 고른다 — 후보만 보인다."""
    money: set[str] = set()
    for ev in evidence_texts:
        money |= scaled_values(ev or "")
    out: list[str] = []
    for b in bad:
        # 「12,000천」(천원 단위로 적은 값)은 원으로 바꿔 견준다 — 31차 B 한번에: 1억 2천만 원을 12,000천원으로 옮겨 막히는데 단위 셈 알림이 없었다
        mu = re.fullmatch(r"([\d,]+(?:\.\d+)?)\s*(?:(천|만|백만|억)\s*)?원?", str(b).strip()[:80])
        if not mu:
            continue
        try:
            d = Decimal(mu.group(1).replace(",", ""))
        except Exception:
            continue
        unit = {"천": 1000, "만": 10000, "백만": 1000000, "억": 100000000}.get(mu.group(2) or "", 1)
        d *= unit
        if d < 1000:
            continue
        for k in (10, 100, 1000, 10000):
            hit = next((c for c in (d * k, d / k) if c == int(c) and _fmt(c) in money), None)
            if hit is not None:
                tail = f"(={int(hit) // unit:,}{mu.group(2)}원)" if unit > 1 and int(hit) % unit == 0 else ""
                # 같은 단위로 고친 값을 함께 — 26·31·40차 B 한번에: 「자릿수만 다르다」 만 보고 같은 값을 세 번 냈다
                fix = f"{int(hit) // unit:,}{mu.group(2)}원" if unit > 1 and int(hit) % unit == 0 else f"{int(hit):,}원"
                out.append(f"{b} → 근거 금액 {int(hit):,}원{tail}과 자릿수만 다르다, 근거대로면 「{fix}」")
                break
    return out


# ---------------------------------------------------------------- 날짜(월·일)
# 숫자 대조는 날짜의 낱 숫자(3·2·13)를 근거 어딘가의 같은 숫자로 통과시킨다 — 12-08 대화 947: 운영기간 「2025. 09. 01. ~ 2025. 12. 15.」 를
# 어느 자료에도 없는 「2026. 03. 02. ~ 2026. 06. 13.」 으로 바꿨는데 막히지 않았다. 날짜는 월·일 짝으로 근거와 견준다.
# 연도는 보지 않는다 — 「올해 결과보고서」 처럼 해만 바꾸라는 요청에서 자료의 월·일에 해만 바꾼 값(2025. 09. 01. → 2026. 09. 01.)은 지어낸 값이 아니다
# (연도는 다른 수치 대조에서도 수치로 보지 않는다, _YEAR_LIKE).
_YMD = re.compile(r"(?<![\d.])((?:19|20)\d{2})\s*(?:년\s*|[.\-/]\s*)(\d{1,2})\s*(?:월\s*|[.\-/]\s*)(\d{1,2})(?:\s*일)?(?![\d])")
_MD_WORD = re.compile(r"(?<![\d.])(\d{1,2})\s*월\s*(\d{1,2})\s*일")
_MD_DOT = re.compile(r"(?<![\d.])(\d{1,2})\.\s+(\d{1,2})\s*\.(?!\d)")       # 「9. 13.」 — 소수(3.5)와 가르려고 점 뒤 띄어쓰기를 둔 꼴만
_MD_DOT_LOOSE = re.compile(r"(?<![\d.])(\d{1,2})\.\s*(\d{1,2})\s*\.(?!\d)")  # 근거 쪽은 넓게(「9.13.」 도)


def _md_ok(m: str, d: str) -> tuple[int, int] | None:
    mo, dy = int(m), int(d)
    return (mo, dy) if 1 <= mo <= 12 and 1 <= dy <= 31 else None


def date_pairs(text: str, loose: bool = False) -> list[tuple[tuple[int, int], str]]:
    """글 속 날짜 — ((월, 일), 적힌 글). 연월일(2026. 9. 1.·2026년 9월 1일·2026-09-01)·월일(9월 1일·9. 1.) 꼴."""
    out: list[tuple[tuple[int, int], str]] = []
    taken: list[tuple[int, int]] = []
    for m in _YMD.finditer(text or ""):
        md = _md_ok(m.group(2), m.group(3))
        if md:
            out.append((md, m.group(0).strip()))
            taken.append((m.start(), m.end()))
    for rx in (_MD_WORD, _MD_DOT_LOOSE if loose else _MD_DOT):
        for m in rx.finditer(text or ""):
            if any(s <= m.start() < e for s, e in taken):
                continue
            md = _md_ok(m.group(1), m.group(2))
            if md:
                out.append((md, m.group(0).strip()))
    return out


def unsupported_dates(text: str, evidence_texts: list[str], today=None) -> list[str]:
    """근거(요청·자료·대화·작업본)에 없는 월·일 날짜 — 적힌 글 목록. 오늘 날짜(제출일·작성일)는 지어낸 값이 아니다.
    연도는 보지 않는다(위 머리글)."""
    import datetime as _dt
    got = date_pairs(text)
    if not got:
        return []
    ok = {md for ev in _defuse_all(evidence_texts) if ev for md, _ in date_pairs(str(ev), loose=True)}
    t = today or _dt.date.today()
    ok.add((t.month, t.day))
    return list(dict.fromkeys(s for md, s in got if md not in ok))
