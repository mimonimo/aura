"""셈 도구 — 곱·나눗셈·합·비율·만/억 단위·날짜 차이·날짜 더하기를 코드가 정확히 센다.

12-30 규정 질의: 같은 명예퇴직 질문에 3억 1,500만 원·3,150만 원·30억 원이 섞여 나왔다. 맞은 답은 에이전트가 값을 정리해 넘겼고,
틀린 답은 답 작성기가 날짜 차이(58개월)·곱셈(60→6)을 머릿속으로 다시 하다 틀렸다. 어느 규정의 어느 식을 쓸지는 27B 가 정하고,
셈은 여기서 한다. 결과는 답 작성기에 「코드가 셈한 값」으로 그대로 넘긴다.

식 문법(한 항목 = {name, expr, unit?}):
- 사칙연산·괄호: 7,000,000 × 75% × 60 · (60 - 12) / 2 · 525만 × 60 · 1억 5,000만 + 3,000만
- 앞 항목 이름 쓰기: {잔여월수} × 7000000 × 0.75
- 날짜: months(2026-08-31, 2031-08-31) → 꽉 찬 달 수(남은 날은 따로 알림) · days(a, b) · add_years(1966-03-15, 65) ·
  add_months(a, n) · add_days(a, n) · 날짜 하나(기준일). 날짜는 2026-08-31 · 2026.8.31 · 2026년 8월 31일 꼴

근거 대조(evidence 를 줄 때): 식의 수는 담당자 요청·첨부·읽은 문서 본문·코드가 셈한 값에 있어야 한다. 셈과 대조는 같은
낱말 나누기(_num)를 거친다 — 따로 읽으면 대조를 빠져나가는 꼴(1e9·.5·날짜 모양 끼워 넣기)이 생긴다(12-31 보안 점검).
"""
from __future__ import annotations

import calendar
import re
from datetime import date, timedelta
from fractions import Fraction

MAX_ITEMS = 12
MAX_SRC = 300            # 식 길이 상한
MAX_BITS = 256           # 분자·분모 크기 상한 — 앞 결과를 거듭 곱해 수가 끝없이 커지는 것을 막는다
SMALL = 12               # 근거 없이 써도 되는 작은 수(달 수·배수 같은 짜임 상수)
UNITS = ("원", "명", "개월", "개", "일", "년", "건", "회", "시간", "분", "곳", "과목", "학점", "점", "%", "배")   # 수 크기 글자 없는 단위만

_DATE = re.compile(r"(\d{4})\s*(?:[-./]|년)\s*(\d{1,2})\s*(?:[-./]|월)\s*(\d{1,2})\s*일?")
_FUNC = re.compile(r"^\s*(months|days|add_years|add_months|add_days)\s*\((.*)\)\s*$", re.S)
_BIG = {"조": 10 ** 12, "억": 10 ** 8, "천만": 10 ** 7, "백만": 10 ** 6, "십만": 10 ** 5, "만": 10 ** 4, "천": 10 ** 3}
_NUM_RE = re.compile(r"\d{1,15}(?:,\d{3})*(?:\.\d{1,10})?")   # 수 한 덩이의 꼴 — 덩이를 먼저 떼고 fullmatch 로만 쓴다
_RUN = r"[\d.,]+"                                                  # 수 덩이(선형으로 뗀다 — 되돌아보기 없는 꼴)
MAX_RUN = 30
_TOK = re.compile(
    r"\s+|(?P<ref>\{[^{}]{1,40}\})"
    r"|(?P<num>" + _RUN + r")\s*(?P<pct>%|％|퍼센트)?\s*(?P<big>조|억|천만|백만|십만|만|천)?"
    r"|(?P<op>[+\-*/×÷−–xX])|(?P<par>[()])|(?P<word>[가-힣]+)")
_EV_NUM = re.compile(r"(" + _RUN + r")\s*(%|％|퍼센트)?\s*(조|억|천만|백만|십만|만|천)?")
_BIG_CH = re.compile(r"[조억만천백십]")
_MONEY = re.compile(r"원|금액|수당|급여|보수|봉급|연봉|월급|비용|예산|사업비|지원금|장학금|상금|수수료|퇴직금")
_OPS = {"×": "*", "x": "*", "X": "*", "÷": "/", "−": "-", "–": "-"}


class CalcError(ValueError):
    pass


def _cap(v: Fraction) -> Fraction:
    if v.numerator.bit_length() > MAX_BITS or v.denominator.bit_length() > MAX_BITS:
        raise CalcError("수가 너무 크다")
    return v


def _value(num: str, pct: str | None, big: str | None) -> Fraction:
    if len(num) > MAX_RUN or not _NUM_RE.fullmatch(num):
        raise CalcError(f"수를 읽지 못했다: 「{num[:20]}」")
    v = Fraction(num.replace(",", ""))
    if pct:
        v /= 100
    if big:
        v *= _BIG[big]
    return _cap(v)


def numbers_in(text: str) -> set[Fraction]:
    """근거 글에 나온 수 값 — 만·억은 풀고, 수마다 100분의 그 수·100배(퍼센트와 소수)도 함께."""
    out: set[Fraction] = set()
    for m in _EV_NUM.finditer(text or ""):
        try:
            v = _value(m.group(1).rstrip(".,"), m.group(2), m.group(3))   # 문장 끝 마침표·쉼표는 뗀다
        except (ValueError, ZeroDivisionError, CalcError):
            continue
        out.add(v)
        if m.group(2):                                   # 75% → 75 와 0.75 둘 다 같은 값
            out.add(v * 100)
        elif 0 < v < 1:                                  # 0.75 → 75(퍼센트로 쓴 것)
            out.add(v * 100)
    return out


class _Ground:
    """식에 쓴 수를 근거와 맞대 본다. have 가 None 이면 대조하지 않는다."""

    def __init__(self, have: set | None, years: set | None = None):
        self.have, self.years, self.bad, self.grounded = have, set(years or ()), [], 0

    def num(self, v: Fraction, surface: str) -> None:
        if self.have is None:
            return
        small = abs(v) <= SMALL or v == 100
        if v in self.have:
            if not small:
                self.grounded += 1                # 작은 짜임 상수는 근거에 있어도 「근거 있는 수」로 치지 않는다
            return
        if not small:
            self.bad.append(surface.strip())

    def ref(self, grounded: bool) -> None:
        if grounded:
            self.grounded += 1

    def year(self, y: int) -> None:
        if self.have is None:
            return
        if Fraction(y) in self.have:
            self.grounded += 1
        elif y not in self.years:                 # 오늘 연도(「올해」)는 날짜 자리에만 — 셈 식의 근거로는 안 친다
            self.bad.append(str(y))


def _date(s: str, g: _Ground | None = None) -> date:
    m = _DATE.fullmatch(str(s or "").strip())
    if not m:
        raise CalcError(f"날짜를 읽지 못했다: 「{s}」 — 2026-08-31 꼴로")
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError as e:
        raise CalcError(f"없는 날짜: 「{s}」") from e
    if g:
        g.year(d.year)                                   # 날짜는 연도만 근거와 맞댄다 — 월·일은 달력이 막는다
    return d


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    if not 1 <= y <= 9999:
        raise CalcError("날짜 범위를 벗어났다")
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _fmt_date(d: date) -> str:
    return f"{d.year}년 {d.month}월 {d.day}일({'월화수목금토일'[d.weekday()]})"


def _num(expr: str, vals: dict | None = None, g: _Ground | None = None, sure: set | None = None) -> Fraction:
    """사칙연산 식 → 분수. 낱말 나누기 한 번으로 셈과 근거 대조를 함께 한다(따로 읽으면 어긋난다)."""
    s = str(expr or "")
    if len(s) > MAX_SRC:
        raise CalcError("식이 너무 길다")
    toks: list[tuple] = []
    pos = 0
    while pos < len(s):
        m = _TOK.match(s, pos)
        if not m or m.end() == pos:
            raise CalcError(f"셈할 수 없는 꼴: 「{expr}」 — 수·사칙연산·괄호·{{앞 이름}}만")
        pos = m.end()
        if m.group("ref"):
            key = m.group("ref")[1:-1].strip()
            if vals is None or key not in vals:
                raise CalcError(f"앞에 없는 이름: {{{key}}}")
            toks.append(("n", vals[key], False))          # 코드가 셈한 값 — 대조하지 않는다
            if g:
                g.ref(sure is None or key in sure)
        elif m.group("num"):
            v = _value(m.group("num"), m.group("pct"), m.group("big"))
            if g:
                g.num(v, m.group(0))
            if toks and toks[-1][0] == "n" and toks[-1][2]:
                toks.append(("op", "+", False))           # 1억 5,000만 — 큰 단위 뒤에 바로 이은 수는 더한다
            toks.append(("n", v, bool(m.group("big"))))
        elif m.group("op"):
            toks.append(("op", _OPS.get(m.group("op"), m.group("op")), False))
        elif m.group("par"):
            toks.append(("par", m.group("par"), False))
        elif m.group("word") and _BIG_CH.search(m.group("word")):
            # 수에 붙지 않은 수 크기 글자(「억」「만 원」 따로 쓰기)를 건너뛰면 셈과 대조가 다른 값을 본다(12-31 보안 점검)
            raise CalcError(f"수 크기 글자는 수에 붙여 쓴다(525만): 「{m.group('word')}」")
        # 그 밖의 빈칸·한글 낱말(원·개월 같은 단위 글)은 건너뛴다
    if not toks:
        raise CalcError(f"셈할 것이 없다: 「{expr}」")

    i = 0

    def peek(kind: str, chars: str) -> bool:
        return i < len(toks) and toks[i][0] == kind and toks[i][1] in chars

    def atom() -> Fraction:
        nonlocal i
        if i >= len(toks):
            raise CalcError(f"식이 끝나지 않았다: 「{expr}」")
        kind, val, _ = toks[i]
        i += 1
        if kind == "op" and val in "+-":
            v = atom()
            return v if val == "+" else -v
        if kind == "n":
            return val
        if kind == "par" and val == "(":
            v = add()
            if not peek("par", ")"):
                raise CalcError(f"괄호가 맞지 않는다: 「{expr}」")
            i += 1
            return v
        raise CalcError(f"셈할 수 없는 꼴: 「{expr}」")

    def mul() -> Fraction:
        nonlocal i
        v = atom()
        while peek("op", "*/"):
            o = toks[i][1]
            i += 1
            b = atom()
            if o == "/" and b == 0:
                raise CalcError("0으로 나눌 수 없다")
            v = _cap(v * b if o == "*" else v / b)
        return v

    def add() -> Fraction:
        nonlocal i
        v = mul()
        while peek("op", "+-"):
            o = toks[i][1]
            i += 1
            b = mul()
            v = _cap(v + b if o == "+" else v - b)
        return v

    v = add()
    if i != len(toks):
        raise CalcError(f"셈할 수 없는 꼴: 「{expr}」")
    return v


def _func(name: str, args: list[str], vals: dict, g: _Ground | None, sure: set | None = None) -> tuple[Fraction | None, str]:
    if name in ("months", "days"):
        if len(args) != 2:
            raise CalcError(f"{name}(시작, 끝) — 날짜 둘")
        a, b = _date(args[0], g), _date(args[1], g)
        if name == "days":
            n = (b - a).days
            return Fraction(n), f"{n}일"
        sign = 1 if b >= a else -1
        a, b = (a, b) if sign > 0 else (b, a)
        n = (b.year - a.year) * 12 + (b.month - a.month)
        while n > 0 and _add_months(a, n) > b:
            n -= 1
        rest = (b - _add_months(a, n)).days
        return Fraction(sign * n), f"{sign * n}개월" + (f" {rest}일" if rest else "") + f"({n // 12}년 {n % 12}개월)"
    if len(args) != 2:
        raise CalcError(f"{name}(날짜, 수)")
    d = _date(args[0], g)
    k = _num(args[1], vals, g, sure)
    if k.denominator != 1 or abs(k) > 100000:
        raise CalcError("더하는 수는 100,000 이하 정수")
    k = int(k)
    try:
        out = {"add_years": lambda: _add_months(d, 12 * k), "add_months": lambda: _add_months(d, k),
               "add_days": lambda: d + timedelta(days=k)}[name]()
    except OverflowError as e:
        raise CalcError("날짜 범위를 벗어났다") from e
    return None, _fmt_date(out)


def unit_of(item: dict) -> str:
    """결과 단위 — 정해 둔 단위(unit)만, 없으면 이름·식이 돈이면 「원」. 수치 관문이 「3억 1,500만 원」 을 「…원」 근거와만 맞대기 때문(12-31)."""
    u = str((item or {}).get("unit") or "").strip()
    if u in UNITS:
        return u
    return "원" if _MONEY.search(f"{(item or {}).get('name') or ''} {(item or {}).get('expr') or ''}") else ""


def fmt_num(v: Fraction, unit: str = "") -> str:
    """정수는 천 단위 쉼표, 아니면 소수 넷째 자리까지. 1만 이상 정수는 「3억 1,500만」 읽기를 덧붙인다."""
    if v.denominator == 1:
        n = v.numerator
        txt = f"{n:,}{unit}"
        if abs(n) >= 10 ** 4:
            parts, rest = [], abs(n)
            for big, size in (("조", 10 ** 12), ("억", 10 ** 8), ("만", 10 ** 4)):
                q, rest = divmod(rest, size)
                if q:
                    parts.append(f"{q:,}{big}")
            if rest:
                parts.append(f"{rest:,}")
            txt += f"({'-' if n < 0 else ''}{' '.join(parts)}{' ' + unit if unit else ''})"
        return txt
    return f"{float(v):,.4f}".rstrip("0").rstrip(".") + unit


def clean_name(name: str) -> str:
    """항목 이름은 보이기용 — 수·수 크기 글자를 지워 이름으로 근거를 꾸미지 못하게 한다(12-31 보안 점검)."""
    n = re.sub(r"\d[\d,.]*\s*(?:%|％|퍼센트)?\s*(?:조|억|천만|백만|십만|만|천)?", "", str(name or ""))
    n = re.sub(r"[{}]", "", n)
    return re.sub(r"\s+", " ", n).strip(" _-·")[:40]


def run(items: list[dict], evidence: str | None = None, allowed: set | None = None,
        out_vals: set | None = None, years: set | None = None) -> tuple[list[str], list[str]]:
    """항목마다 셈 — (결과 줄, 오류 줄). 앞 항목 결과는 {이름} 으로 다음 식에 쓸 수 있다.

    evidence 를 주면 식의 수는 근거(요청·첨부·읽은 문서)와 allowed(앞서 코드가 셈한 값)에 있어야 한다 — 없는 수로 셈한 값이
    「코드가 셈한 값」 으로 수치 관문을 지나가지 않게 한다. 결과 줄에는 식을 싣지 않고 이름(수 지움)과 값만 쓴다."""
    vals: dict[str, Fraction] = {}
    made: set = set()                    # 이번에 코드가 셈한 값(날짜는 연·월·일) — 다음 식의 근거로
    sure: set = set()                    # 근거 있는 수에서 나온 항목 이름 — {이름} 으로 불러도 근거로 친다
    have = None if evidence is None else numbers_in(evidence) | set(allowed or ())
    lines, errs = [], []
    for k, it in enumerate((items or [])[:MAX_ITEMS]):
        raw = str((it or {}).get("name") or "").strip()[:40]
        name = clean_name(raw) or f"값{k + 1}"
        expr = str((it or {}).get("expr") or "").strip()
        try:
            g = _Ground(None if have is None else have | made, years)
            fm = _FUNC.match(expr)
            if _DATE.fullmatch(expr):
                v, shown = None, _fmt_date(_date(expr, g))          # 날짜 하나(정년퇴직일 같은 기준일)
            elif fm:
                v, shown = _func(fm.group(1), [x.strip() for x in fm.group(2).split(",")], vals, g, sure)
            else:
                v = _num(expr, vals, g, sure)
                shown = fmt_num(v, unit_of(it))
            if have is not None and not g.grounded and not g.bad and v is not None and abs(v) > SMALL:
                # 작은 짜임 상수끼리만 곱해 큰 수를 만들 수 없다 — 근거에 있는 수나 앞 셈 값이 하나는 있어야 한다
                raise CalcError("근거에 있는 수가 하나도 없다 — search 로 찾은 값이나 {앞 이름} 을 넣는다")
            if g.bad:
                raise CalcError(f"근거에 없는 수 {', '.join(dict.fromkeys(g.bad[:4]))} — 근거에서 찾은 값만 쓴다. "
                                "근거 날짜에서 나오는 날짜는 add_years·add_months 로 먼저 셈해 그 결과를 쓴다")
            ok = have is None or g.grounded > 0           # 근거 있는 수에서 나온 결과만 다음 셈의 근거로
            if v is not None:
                vals[raw] = vals[name] = v
                if ok:
                    made.add(v)
                    sure.update((raw, name))
            elif ok:
                # 날짜 결과는 연도만 다음 셈의 근거로 — 월·일은 대조하지 않은 값이다(12-31 보안 점검)
                y_ = re.match(r"(\d{4})년", shown)
                if y_:
                    made.add(Fraction(int(y_.group(1))))
            lines.append(f"{name} = {shown}")
        except CalcError as e:
            errs.append(f"{name}: {e}")
    if out_vals is not None:
        out_vals.update(made)
    return lines, errs


_TIMING = re.compile(r"[^.\n]{0,60}(?:속하는|해당하는|이 되는)\s*(?:학기|달|월|연도|해|분기|학년도)의?\s*(?:말일|마지막 날|첫날|다음 날|초일)[^.\n]{0,40}")


def timing_hint(items: list[dict], evidence: str) -> str:
    """셈한 날짜(add_years 등)를 그대로 기간 끝으로 썼는데 근거에 시점 단서(「…이 속하는 학기의 말일」)가 있으면 짚어 준다.

    12-31 재현 4234: 근거에 「퇴직의 시기는 정년이 되는 날이 속하는 학기의 말일」 이 있었는데 만 65세 생일(2031-03-31)까지
    55개월로 셈했다(맞는 값은 학기 말일까지 60개월). 막지 않고 알리기만 한다 — 어느 단서를 쓸지는 에이전트가 정한다."""
    made_dates, used_raw = [], False
    for it in items or []:
        expr = str((it or {}).get("expr") or "")
        fm = _FUNC.match(expr)
        if not fm:
            continue
        args = [x.strip() for x in fm.group(2).split(",")]
        if fm.group(1).startswith("add_"):
            try:
                d = _date(args[0])
                k = int(_num(args[1]))
                made_dates.append({"add_years": _add_months(d, 12 * k), "add_months": _add_months(d, k),
                                   "add_days": d + timedelta(days=k)}[fm.group(1)])
            except (CalcError, ValueError, OverflowError):
                continue
        elif fm.group(1) in ("months", "days") and len(args) == 2:
            for a in args:
                try:
                    if _date(a) in made_dates:
                        used_raw = True
                except CalcError:
                    pass
    m = _TIMING.search(evidence or "")
    if not m:
        return ""
    out = []
    if used_raw:
        out.append(f"근거에 시점 단서가 있다: 「{m.group(0).strip()[:120]}」 — 셈한 날짜를 그대로 기간 끝으로 썼다. "
                   "그 단서대로 기준일을 맞춘 뒤 다시 셈해야 하는지 확인한다.")
    # 단서가 가리키는 기간(학기·학년도·분기)이 언제 시작·끝나는지 근거에 없으면 짐작하지 말고 찾게 한다
    # (12-31 재현 4239: 3월 16일 생일을 「2월 말에 끝나는 학기」로 짐작해 54개월 — 학칙 제8조는 제1학기 3월 1일~8월 31일)
    unit = re.search(r"(학기|학년도|연도|분기)", m.group(0))
    has_dates = bool(made_dates) or any(_FUNC.match(str((it or {}).get("expr") or "")) or _DATE.fullmatch(str((it or {}).get("expr") or "").strip())
                                        for it in items or [])
    if unit and has_dates and not re.search(unit.group(1) + r"[^.\n]{0,20}\d{1,2}\s*월\s*\d{1,2}\s*일\s*부터", evidence or ""):
        out.append(f"근거의 「{unit.group(1)}」 이 언제 시작·끝나는지(몇 월 며칠부터 며칠까지) 찾은 근거에 없다 — 짐작하지 말고 "
                   f"search 로 「{unit.group(1)} 시작 종료」 를 정한 규정(학칙 등)을 찾아 확인한 뒤 기준일을 정한다.")
    return "\n".join(out)

