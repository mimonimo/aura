"""셈 도구 — 곱·나눗셈·합·비율·만/억 단위·날짜 차이·날짜 더하기를 코드가 정확히 센다.

12-30 규정 질의: 같은 명예퇴직 질문에 3억 1,500만 원·3,150만 원·30억 원이 섞여 나왔다. 맞은 답은 에이전트가 값을 정리해 넘겼고,
틀린 답은 답 작성기가 날짜 차이(58개월)·곱셈(60→6)을 머릿속으로 다시 하다 틀렸다. 어느 규정의 어느 식을 쓸지는 27B 가 정하고,
셈은 여기서 한다. 결과는 답 작성기에 「코드가 셈한 값」으로 그대로 넘긴다.

식 문법(한 항목 = {name, expr}):
- 사칙연산·괄호: 7,000,000 × 75% × 60 · (60 - 12) / 2 · 525만 × 60 · 1.5억 + 3,000만
- 앞 항목 이름 쓰기: {잔여월수} × 7000000 × 0.75
- 날짜: months(2026-08-31, 2031-08-31) → 꽉 찬 달 수(남은 날은 따로 알림) · days(a, b) · add_years(1966-03-15, 65) ·
  add_months(a, n) · add_days(a, n). 날짜는 2026-08-31 · 2026.8.31 · 2026년 8월 31일 꼴
"""
from __future__ import annotations

import ast
import calendar
import re
from datetime import date, timedelta
from fractions import Fraction

MAX_ITEMS = 12
_DATE = re.compile(r"(\d{4})\s*(?:[-./]|년)\s*(\d{1,2})\s*(?:[-./]|월)\s*(\d{1,2})\s*일?")
_FUNC = re.compile(r"^\s*(months|days|add_years|add_months|add_days)\s*\((.*)\)\s*$", re.S)
_UNIT = {"조": 10 ** 12, "억": 10 ** 8, "천만": 10 ** 7, "백만": 10 ** 6, "십만": 10 ** 5, "만": 10 ** 4, "천": 10 ** 3}


MAX_SRC = 2000           # 이름을 채운 뒤 식 길이 상한
MAX_BITS = 256           # 분자·분모 크기 상한 — 앞 결과를 거듭 곱해 수가 끝없이 커지는 것을 막는다
_LIT = re.compile(r"(?<![\d.])(\d{1,15}(?:,\d{3})*(?:\.\d{1,10})?)\s*(조|억|천만|백만|십만|만|천)?")
SMALL = 12               # 근거 없이 써도 되는 작은 수(달 수·배수 같은 짜임 상수)


class CalcError(ValueError):
    pass


def _lit_value(num: str, unit: str | None) -> Fraction:
    return Fraction(num.replace(",", "")) * (_UNIT[unit] if unit else 1)


def numbers_in(text: str) -> set[Fraction]:
    """글에 나온 수 값(만·억 풀고, 퍼센트는 그 수와 100분의 그 수 둘 다)."""
    out: set[Fraction] = set()
    for m in _LIT.finditer(text or ""):
        try:
            v = _lit_value(m.group(1), m.group(2))
        except (ValueError, ZeroDivisionError):
            continue
        out.add(v)
        out.add(v / 100)
    return out


def ungrounded(expr: str, evidence: str, allowed: set | None = None) -> list[str]:
    """식에 쓴 수 가운데 근거 글(요청·첨부·찾은 근거)과 코드가 셈한 값(allowed)에 없는 것 — 작은 짜임 상수는 뺀다.
    모델이 쓴 글(항목 이름·셈 결과 줄·메모)은 근거로 치지 않는다 — 이름에 수를 적어 스스로 근거를 만들 수 있다(12-31 보안 점검)."""
    have = numbers_in(evidence) | set(allowed or ())
    bad = []
    body = re.sub(r"\{[^{}]*\}", " ", expr or "")
    for m in _DATE.finditer(body):                      # 날짜는 연도만 근거와 맞댄다 — 월·일은 달력의 짜임
        if Fraction(int(m.group(1))) not in have:
            bad.append(m.group(1))
    body = _DATE.sub(" ", body)
    for m in _LIT.finditer(body):
        try:
            v = _lit_value(m.group(1), m.group(2))
        except (ValueError, ZeroDivisionError):
            continue
        if v <= SMALL or v == 100 or v in have:
            continue
        bad.append(m.group(0).strip())
    return bad


def _cap(v: Fraction) -> Fraction:
    if v.numerator.bit_length() > MAX_BITS or v.denominator.bit_length() > MAX_BITS:
        raise CalcError("수가 너무 크다")
    return v


def _date(s: str) -> date:
    m = _DATE.search(str(s or ""))
    if not m:
        raise CalcError(f"날짜를 읽지 못했다: 「{s}」 — 2026-08-31 꼴로")
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError as e:
        raise CalcError(f"없는 날짜: 「{s}」") from e


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _fmt_date(d: date) -> str:
    return f"{d.year}년 {d.month}월 {d.day}일({'월화수목금토일'[d.weekday()]})"


def _func(name: str, args: list[str]) -> tuple[Fraction | None, str]:
    if name in ("months", "days"):
        if len(args) != 2:
            raise CalcError(f"{name}(시작, 끝) — 날짜 둘")
        a, b = _date(args[0]), _date(args[1])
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
    d = _date(args[0])
    try:
        k = int(Fraction(_num(args[1])))
    except (ValueError, ZeroDivisionError) as e:
        raise CalcError(f"수를 읽지 못했다: 「{args[1]}」") from e
    if abs(k) > 100000:
        raise CalcError("더하는 수가 너무 크다")
    out = {"add_years": lambda: _add_months(d, 12 * k), "add_months": lambda: _add_months(d, k),
           "add_days": lambda: d + timedelta(days=k)}[name]()
    return None, _fmt_date(out)


def _num(expr: str) -> Fraction:
    """사칙연산 식 → 분수(정확한 값). 단위 글자(원·개월·명…)는 무시하고 만·억은 곱한다."""
    s = str(expr or "").strip()
    if len(s) > MAX_SRC:
        raise CalcError("식이 너무 길다")
    s = s.replace("×", "*").replace("x", "*").replace("X", "*").replace("÷", "/").replace("−", "-").replace("–", "-")
    s = re.sub(r"(?<=\d),(?=\d{3})", "", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*(?:％|%|퍼센트)", r"(\1/100)", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*(조|억|천만|백만|십만|만|천)", lambda m: f"({m.group(1)}*{_UNIT[m.group(2)]})", s)
    # 만·억 뒤에 바로 이어진 수(1억 5,000만) — 더하기로 잇는다
    s = re.sub(r"\)\s*(?=\(?\d)", ")+", s)
    s = re.sub(r"[가-힣]+", " ", s)
    if not re.fullmatch(r"[\d.+\-*/()\s]*", s):
        # 지수(1e9)·밑줄(1_000)·0x 같은 꼴은 근거 대조(_LIT)와 셈이 달리 읽는다 — 수·사칙연산·괄호만 받는다(12-31 보안 점검)
        raise CalcError(f"셈할 수 없는 꼴: 「{expr}」 — 수·사칙연산·괄호만")
    try:
        tree = ast.parse(s, mode="eval")
    except SyntaxError as e:
        raise CalcError(f"식을 읽지 못했다: 「{expr}」") from e

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return _cap(Fraction(str(n.value)))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            v = ev(n.operand)
            return v if isinstance(n.op, ast.UAdd) else -v
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Add):
                return _cap(a + b)
            if isinstance(n.op, ast.Sub):
                return _cap(a - b)
            if isinstance(n.op, ast.Mult):
                return _cap(a * b)
            if b == 0:
                raise CalcError("0으로 나눌 수 없다")
            return _cap(a / b)
        raise CalcError(f"셈할 수 없는 꼴: 「{expr}」 — 수·사칙연산·괄호만")
    return ev(tree)


UNITS = ("원", "명", "개월", "개", "일", "년", "건", "회", "시간", "분", "곳", "과목", "학점", "점", "%", "배")   # 수 크기 글자(만·억) 없는 단위만
_MONEY = re.compile(r"원|금액|수당|급여|보수|봉급|연봉|월급|비용|예산|사업비|지원금|장학금|상금|수수료|퇴직금")


def unit_of(item: dict) -> str:
    """결과 단위 — 준 것(unit) 그대로, 없으면 이름·식이 돈이면 「원」. 수치 관문이 「3억 1,500만 원」 을 「…원」 근거와만 맞대 보기 때문(12-31)."""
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


def run(items: list[dict], evidence: str | None = None, allowed: set | None = None,
        out_vals: set | None = None) -> tuple[list[str], list[str]]:
    """항목마다 셈 — (결과 줄, 오류 줄). 앞 항목 결과는 {이름} 으로 다음 식에 쓸 수 있다.

    evidence 를 주면 식에 쓴 수가 근거(요청·첨부·찾은 글·앞 셈 결과)에 있어야 한다 — 없는 수로 셈한 값이
    「코드가 셈한 값」 으로 수치 관문을 지나가지 않게 한다(12-31 보안 점검)."""
    vals: dict[str, Fraction] = {}
    made: set = set()                    # 이번에 코드가 셈한 값(날짜는 연·월·일) — 다음 식의 근거로
    lines, errs = [], []
    for it in (items or [])[:MAX_ITEMS]:
        name = str((it or {}).get("name") or "").strip()[:40] or f"값{len(lines) + 1}"
        expr = str((it or {}).get("expr") or "").strip()[:300]
        try:
            if evidence is not None:
                bad = ungrounded(expr, evidence, set(allowed or ()) | made)
                if bad:
                    raise CalcError(f"근거에 없는 수 {', '.join(bad[:4])} — 먼저 search 로 찾은 값만 쓴다")
            src = re.sub(r"\{([^{}]{1,40})\}", lambda m: f"({vals[m.group(1).strip()]})" if m.group(1).strip() in vals
                         else (_ for _ in ()).throw(CalcError(f"앞에 없는 이름: {{{m.group(1)}}}")), expr)
            if len(src) > MAX_SRC:
                raise CalcError("식이 너무 길다")
            fm = _FUNC.match(src)
            if _DATE.fullmatch(src.strip()):
                v, shown = None, _fmt_date(_date(src))          # 날짜 하나(정년퇴직일 같은 기준일)
            elif fm:
                v, shown = _func(fm.group(1), [x.strip() for x in fm.group(2).split(",")])
            else:
                v = _num(src)
                shown = fmt_num(v, unit_of(it))
            if v is not None:
                vals[name] = v
                made.add(v)
            else:
                made.update(Fraction(int(x)) for x in re.findall(r"\d+", shown))   # 날짜 결과(2031년 3월 15일)
            lines.append(f"{name}: {expr} = {shown}")
        except CalcError as e:
            errs.append(f"{name}: {e}")
    if out_vals is not None:
        out_vals.update(made)
    return lines, errs
