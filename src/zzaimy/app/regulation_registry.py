"""규정 장부 — 같은 규정의 판을 묶고 현행·구판을 가린다(11-16 사용자: 규정 신규·구판 관리가 돼야 규정 설명이 정확하다).

규정 문서(doc_type=regulation)마다 본문 첫머리의 「학과장회 통과일자 : 2016년 3월 17일」, 조문의 「<개정 2012.2.23>」,
부칙의 「(2020. 3. 1.)」 같은 날짜를 읽어 가장 늦은 날짜를 그 판의 최종 개정일로 둔다. 규정 이름은 파일 이름·본문 첫 줄에서
규정 번호(「5-24-1」)·학교 이름·뒤에 붙은 날짜를 뗀 것이고, 같은 이름 열쇠(기준 등록의 rule_key)면 같은 규정의 판이다.
이름이 조금 다른 판(오타·「운영규정」/「규정」·영문 약칭 괄호)은 이름 글자 겹침·본문 겹침·날짜 차이로 합친다(_merge_renamed).
판 가운데 최종 개정일이 가장 늦은 것(같으면 나중에 들어온 것)이 현행, 나머지는 구판이다. 두 판 모두 훈령·예규·고시 호수
(「교육부훈령 제381호」)가 적혀 있으면 호수가 큰 판이 새 판이다(개정마다 커진다, 12-30). 다만 「(안)」·빈 통과일자처럼
확정 전 판은 확정 판이 하나라도 있으면 현행이 될 수 없다(12-28). 이름의 사업 세대 표시(「LINC」/「LINC+」/「LINC 3.0」·「3단계」)가
다르면 다른 규정이다. 믿지 못할 판(학교 원본·관리자 등록이 아닌 올림)이 더 늦으면 믿을 판의 개정 이력을 이었을 때(이어받음)만
장부의 현행이 되지만, 답의 기준 판은 믿을 판으로만 정하고(trusted_ref, fail-closed) 그 판은 「확인 전 판」 으로 함께 보인다(12-30). 한 파일에 여러 규정이 든 묶음 문서는 규정마다 조각(part)으로 나눠 이름이 같은 묶음의 판으로 함께 따진다. 판정은 기계적으로 읽은 값뿐이라
본문에 날짜가 없으면 들어온 차례로만 가린다(「날짜 없음」 표시).
"""
from __future__ import annotations

import re
from functools import cmp_to_key, lru_cache
import threading

_CODE = re.compile(r"^\s*(\d{1,2}(?:-\d{1,3}){1,3})\s+")
_PASSED = re.compile(r"통과\s*일자\s*(?:년월일)?\s*[:：]?\s*(\d{4})\s*[년.\s]\s*(\d{1,2})\s*[월.\s]\s*(\d{1,2})")
_REV = re.compile(r"(?:개정|제정|일부개정|전부개정|시행)\s*[:：]?\s*(\d{4})\s*[.\-년]\s*(\d{1,2})\s*[.\-월]\s*(\d{1,2})")
_ANNEX = re.compile(r"부\s*칙\s*[<(（]?\s*(\d{4})\s*[.\-년]\s*(\d{1,2})\s*[.\-월]\s*(\d{1,2})")
_TAIL = re.compile(r"\s*(?:·\s*\d{4}년.*|\(\d{4}[-.]\d{1,2}[-.]\d{1,2}\)|\(\d{8}\))\s*$")


def _date(y, m, d) -> str:
    """YYYY-MM-DD — 오늘보다 늦은 날짜는 버린다(본문에 먼 미래 날짜를 적어 현행 판을 차지하지 못하게)."""
    import datetime as _dt
    try:
        v = _dt.date(int(y), int(m), int(d))
    except ValueError:
        return ""
    return v.isoformat() if _dt.date(1980, 1, 1) <= v <= _dt.date.today() else ""


def name_and_code(filename: str, text: str = "") -> tuple[str, str]:
    """(규정 이름, 규정 번호) — 파일 이름에서, 번호가 없으면 본문 첫 줄에서."""
    base = re.sub(r"\.(hwpx?|pdf|docx?)$", "", filename or "", flags=re.I).strip()
    base = _TAIL.sub("", base)
    from zzaimy.app.regulation_register import _PORTAL_HEAD
    base = _PORTAL_HEAD.sub("", base)                                  # 법령 누리집 PDF 쪽 머리(rule_key 와 같게)
    code = ""
    m = _CODE.match(base)
    if m:
        code, base = m.group(1), base[m.end():]
    if not code:
        m = _CODE.match((text or "")[:200])
        code = m.group(1) if m else ""
    name = re.sub(r"^\s*영남이공대학교\s*", "", base).strip()
    return name or base, code


def key_of(name: str) -> str:
    return re.sub(r"[\s·()\[\]「」]", "", name or "").lower()


# PDF 글자층에서 폭이 좁은 「1」 뒤나 마침표 앞에 띄어쓰기가 끼어 날짜가 갈라진다 — 「201 1 .09.29」·「2025. 1 1 . 27」·「2013.01 .17」
# (12-28 운영 47358: 2011.9.29·2025.11.27 을 못 읽어 새 판이 옛 판의 이력을 잇지 못한 것으로 보였다). 날짜를 읽을 때만 그 칸을 붙여
# 한 번 더 읽고 두 결과를 합친다(본문 자체는 고치지 않는다, 붙여 읽기로 「2025 10 30」 같은 꼴을 잃지 않게)
_SPLIT_ONE = re.compile(r"(?<=1) (?=[\d.])|(?<=\d) (?=\.)")


def _read_dates(t: str) -> tuple[str, set]:
    p = _PASSED.search(t[:600])
    passed = _date(*p.groups()) if p else ""
    revs = {d for d in (_date(*m.groups()) for m in _REV.finditer(t)) if d} | {d for d in (_date(*m.groups()) for m in _ANNEX.finditer(t)) if d}
    return passed, revs


def dates_of(text: str) -> dict:
    """{passed, revisions[], latest} — 본문에서 읽은 날짜(YYYY-MM-DD)."""
    t = text or ""
    passed, revs = _read_dates(t)
    p2, r2 = _read_dates(_SPLIT_ONE.sub("", t))
    passed, revs = passed or p2, sorted(revs | r2)
    latest = max([x for x in [passed, *revs] if x], default="")
    return {"passed": passed, "revisions": revs, "latest": latest}


_RULE_NAME = re.compile(r"(규정|학칙|세칙|규칙|지침|요령|내규|정관|기준)$")


def is_rule(name: str, code: str, d: dict) -> bool:
    """학교 규정인가 — 규정 번호가 있거나, 학과장회 통과일자가 있거나, 이름이 「…규정·학칙·세칙·지침」 으로 끝난다.
    기준 문서(doc_type=regulation)에는 공고·기본계획처럼 판을 따질 수 없는 문서도 들어 있어 장부에서는 뺀다(따로 센다)."""
    name = re.sub(r"\s*[(（]\s*안\s*[)）]\s*$", "", name or "")          # 「…규정(안)」 도 규정(확정 전 판으로 따로 가린다)
    if code or d.get("passed") or _RULE_NAME.search(re.sub(r"[\s)）\]]+$", "", name)):
        return True
    # 이름 뒤에 훈령 호수·판 날짜 괄호가 붙은 것(「…관리운영에 관한 규정(교육부 훈령 제381호)」)도 규정 — 판 열쇠(rule_key)로 본다.
    # 예전에는 장부에서 빠져 같은 훈령의 옛 판(제366호)이 홀로 현행이 됐다(12-30 규정 QA b5-6313-6)
    from zzaimy.app.regulation_register import rule_key
    return bool(_RULE_NAME.search(rule_key(name)))


# 다른 규정을 폐지하는 문장 — 「이 규정의 시행과 동시에 우리대학교 사이버강좌 운영 규정 및 사이버강좌 운영 지침은 폐지한다」.
# 폐지되는 이름은 「규정·지침·내규·세칙…」 으로 끝나는 것만 잡는다(「학부는 폐지하고」·「이 규정은 …자로 폐지한다」 는 빠짐)
_REPEAL_SENT = re.compile(r"[^\n.。]{0,240}?폐지(?:한다|된다|하며|하고)")
_REPEAL_LEAD = re.compile(r"^.*?(?:동시에|시행일부터|시행일로부터|시행\s*후|따라|부터)\s*")
_REPEAL_SPLIT = re.compile(r"\s*(?:,|，|、|및|과\s|와\s)\s*")
_REPEAL_SCHOOL = re.compile(r"^(?:우리\s*대학교?|영남이공대학교?|영남공업전문대학|영남학원|각급학교의)\s*")
_REPEAL_NAME = re.compile(r"(?:규정|학칙|세칙|규칙|지침|요령|내규|훈령)$")
# 목록으로 폐지 — 「제3조(훈령의 폐지) 다음 각호의 훈령은 폐지한다. 1. …(교육부훈령)(제353호) … 7. …(LINC+) 운영 규정(교육부훈령)(제314호)」
# (12-27 규정 QA b5-6313-7: 훈령 제381호가 폐지한 LINC+ 운영규정을 유효하다고 답함)
_REPEAL_LIST = re.compile(r"다음\s*각\s*호의\s*[^\n.。]{0,20}?(?:은|는)\s*(?:이를\s*)?폐지(?:한다|된다)\.?")
_REPEAL_ITEM = re.compile(r"(?:^|\s)\d{1,2}\.\s*(.+?)(?=\s\d{1,2}\.\s|$)", re.S)


def repeals_of(text: str) -> list[str]:
    """이 규정이 폐지한다고 적은 다른 규정 이름들 — 본문의 폐지 문장에서 기계적으로만 읽는다(12-27 규정 QA 전수조사:
    2021년 원격수업 운영 규정이 폐지한 사이버강좌 운영 지침을 아직 유효하다고 답함)."""
    out: list[str] = []
    for m in _REPEAL_SENT.finditer(text or ""):
        body = re.sub(r"^\s*(?:제\s*\d+\s*조\s*(?:\([^)]{0,20}\))?|[①-⑳]|\d+\.)\s*", "", m.group(0))
        body = _REPEAL_LEAD.sub("", body)
        body = re.sub(r"\s*(?:은|는|을|를)?\s*(?:이를\s*)?폐지(?:한다|된다|하며|하고)$", "", body)
        for part in _REPEAL_SPLIT.split(body):
            name = _REPEAL_SCHOOL.sub("", re.sub(r"[“”\"'「」『』]", "", part).strip()).strip()
            if 3 <= len(name) <= 40 and _REPEAL_NAME.search(name) and not re.match(r"(?:이|다음)\s", name):
                out.append(name)
    for m in _REPEAL_LIST.finditer(text or ""):
        tail = "\n".join(ln for ln in (text or "")[m.end():m.end() + 2500].splitlines() if not ln.lstrip().startswith("#"))
        stop = re.search(r"제\s*\d+\s*조\s*[(（]|부\s*칙", tail)                # 다음 조·부칙 앞까지
        tail = re.sub(r"\s+", " ", tail[:stop.start()] if stop else tail)
        for it in _REPEAL_ITEM.finditer(tail):
            name = re.sub(r"(?:\s*[(（][^()（）]{0,20}[)）])+\s*$", "", it.group(1).strip())      # 꼬리 괄호(교육부훈령)(제314호)
            name = _REPEAL_SCHOOL.sub("", re.sub(r"[“”\"'「」『』]", "", name)).strip()
            if 3 <= len(name) <= 60 and _REPEAL_NAME.search(name):
                out.append(name)
    return list(dict.fromkeys(out))


# 확정 전 판 — 이름 끝의 「(안)」, 또는 머리의 통과일자가 비어 있음(「0000년 00월 00일」·「년 월 일」 뒤 줄바꿈)
_DRAFT_TITLE = re.compile(r"(?:규정|학칙|세칙|규칙|지침|요령|내규|정관)\s*[(（]\s*안\s*[)）]\s*$", re.M)
_DRAFT_PASSED = re.compile(r"통과\s*일자\s*[:：]?\s*(?:0{2,4}\s*년\s*0{1,2}\s*월\s*0{1,2}\s*일|년\s*월\s*일\s*[:：]?\s*$)", re.M)


def is_draft(filename: str, text: str = "", passed: str = "") -> bool:
    """확정 전 판인가 — 파일 이름이나 머리(첫 1,500자)의 규정 이름이 「…(안)」 으로 끝나거나 통과일자가 비어 있고,
    읽은 통과일자도 없다. 확정 전 판은 확정 판보다 현행이 될 수 없다(12-28 규정 QA: 2017 「운영 규정(안)」 의 임기 1년을 현행으로 답함)."""
    if passed:
        return False
    base = re.sub(r"\.(hwpx?|pdf|docx?)$", "", filename or "", flags=re.I).strip()
    if re.search(r"[(（]\s*안\s*[)）]", base):
        return True
    head = (text or "")[:1500]
    return bool(_DRAFT_TITLE.search(head) or _DRAFT_PASSED.search(head))


_GEN_PLUS = re.compile(r"[A-Za-z가-힣)]\s{0,2}[+＋]|\(\s*(?:plus|플러스)\s*\)|(?<![A-Za-z])plus(?![A-Za-z])|플러스", re.I)
_GEN_VER = re.compile(r"[A-Za-z]\s{0,2}(\d)\s{0,1}\.\s{0,1}(\d)(?!\d)")
_GEN_STEP = re.compile(r"(\d)\s{0,2}단계")


def gen_marks(filename: str) -> frozenset:
    """이름에 적힌 사업 세대 표시 — 「LINC+」·「LINC(plus)」·「LINC(플러스)」 → plus, 「LINC 3.0」 → v3.0, 「3단계」 → 3단계.
    이름 열쇠(rule_key)는 이 표시를 떼므로 세대가 다른 사업의 규정(「LINC사업단 운영 규정」 과 「LINC+사업단 규정」)이 한 규정의
    판으로 합쳐졌다(12-28 규정 QA b1-15836-2). 판을 묶는 열쇠(_group_key)에 붙이고, 이름이 조금 다른 판을 합칠 때(_merge_renamed)도
    표시가 다르면 합치지 않는다."""
    # 한글 이름 뒤에 붙은 약칭 괄호(「선도전문대학(LINC+) 육성사업」)는 앞 이름의 다른 표기라 세대 표시로 보지 않는다 — 「LINC(plus)」 처럼 영문에 붙은 것만
    s = re.sub(r"(?<=[가-힣\s])[(（][A-Za-z0-9+＋.\s]{1,15}[)）]", "", filename or "")
    out = set()
    if _GEN_PLUS.search(s):
        out.add("plus")
    out |= {f"v{a}.{b}" for a, b in _GEN_VER.findall(s)}
    out |= {f"{n}단계" for n in _GEN_STEP.findall(s)}
    return frozenset(out)


# 묶음 문서 안의 규정 머리 — 「…규정」「…지침(안)」 으로 끝나는 짧은 줄 바로 뒤(빈 줄 빼고 석 줄 안)에 통과일자나 제1조(목적)
_PART_TITLE = re.compile(r"^[^\n]{2,70}?(?:규정|학칙|세칙|규칙|지침|요령|내규)\s*(?:[(（]\s*안\s*[)）])?\s*$")
_PART_START = re.compile(r"통과\s*일자|제\s*1\s*조\s*[(（]\s*목\s*적")
PART_TEXT_MIN = 300        # 나눈 조각 하나의 글자 하한 — 이보다 짧으면(표지·목차의 이름 줄) 규정으로 보지 않는다


def parts_of(text: str) -> list[dict]:
    """한 파일에 여러 규정이 든 묶음 문서를 규정마다 나눈다 — [{title, text}]. 이름 열쇠가 다른 규정이 둘 이상일 때만,
    아니면 빈 목록(보통 규정). 쪽마다 되풀이되는 머리 줄은 뒤에 통과일자·제1조(목적)가 오지 않아 나눔 자리가 아니다."""
    lines = (text or "").splitlines()
    starts = []
    for i, ln in enumerate(lines):
        t = ln.strip().lstrip("#").strip()
        if not t or len(t) > 70 or re.match(r"^제\s*\d+\s*조", t) or not _PART_TITLE.match(t):
            continue
        nxt = [x for x in lines[i + 1:i + 8] if x.strip() and not x.strip().startswith("#")][:3]
        if any(_PART_START.search(x) for x in nxt):
            starts.append((i, t))
    if len(starts) < 2:
        return []
    by_key: dict[str, dict] = {}
    for j, (i, t) in enumerate(starts):
        end = starts[j + 1][0] if j + 1 < len(starts) else len(lines)
        body = "\n".join(lines[i:end])
        if len(body) < PART_TEXT_MIN:
            continue
        k = _group_key(t, name_and_code(t)[0])
        if k in by_key:                                      # 같은 규정이 두 번 나오면(쪽이 갈린 경우) 한 조각으로 잇는다
            by_key[k]["text"] += "\n" + body
        else:
            by_key[k] = {"title": t, "text": body}
    return list(by_key.values()) if len(by_key) >= 2 else []


OVERLAP_MIN = 0.3          # 새 판·이전 판 본문의 8글자 조각 겹침 하한 — 운영 실측: 같은 규정 개정판 0.37~0.72, 다른 규정 짝 p95 0.17(최대 0.46). 이름·개정 이력 상속이 주 판정이고 겹침은 보조


def _grams(text: str) -> set[str]:
    t = re.sub(r"\s+", "", text or "")[:30000]
    return {t[i:i + 8] for i in range(max(0, len(t) - 7))}


def _overlap(a: set, b: set) -> float:
    return len(a & b) / max(1, min(len(a), len(b)))


# 훈령·예규·고시 호수 — 파일 이름이나 본문 머리(600자)의 「교육부훈령 제366호」·「(교육부 훈령 제381호)」. 개정마다 커져 판 순서가 된다
_ORDER_HEAD = re.compile(r"(?:훈령|예규|고시)\s{0,3}(?:[)\]」』]\s{0,3})?제\s{0,3}(\d{1,6})\s{0,3}호")


def order_of(filename: str, text: str = "") -> int:
    """판의 훈령·예규·고시 호수 — 파일 이름에 있으면 그것, 없으면 본문 머리의 첫 호수. 없으면 0."""
    m = _ORDER_HEAD.search(filename or "") or _ORDER_HEAD.search((text or "")[:600])
    return int(m.group(1)) if m else 0


def orders_or_dates(versions: list[dict]) -> list[dict]:
    """판 순서 잣대를 하나로 — 믿을 판끼리·믿지 못할 판끼리 따로, 그 무리의 모든 판에 호수가 있으면 호수, 하나라도 없으면 그 무리의
    호수를 지워 날짜로만(newer 가 무리 안에서 이행적이게). 믿지 못할 올림은 믿을 판들의 잣대를 바꾸지 못한다(12-30 보안 검토)."""
    for trusted in (True, False):
        part = [v for v in versions if bool(v.get("trusted")) is trusted]
        if not all(int(v.get("order") or 0) for v in part):
            for v in part:
                v["order"] = 0
    return versions


def newer(a: dict, b: dict) -> int:
    """판 a 가 b 보다 새것이면 1, 옛것이면 -1, 가릴 수 없으면 0 — 같은 믿음 무리의 두 판 모두 호수가 있고 다르면 호수로, 아니면
    최종 개정일로(12-30 규정 QA b5-6313-6: 날짜를 못 읽은 훈령 제381호보다 날짜가 적힌 옛 제366호가 현행이 됐다). 믿을 판과 믿지
    못할 판 사이는 날짜로만 — 꾸민 큰 호수로 믿을 판을 앞서지 못하게(12-30 보안 검토)."""
    oa, ob = int(a.get("order") or 0), int(b.get("order") or 0)
    if oa and ob and oa != ob and bool(a.get("trusted")) == bool(b.get("trusted")):
        return 1 if oa > ob else -1
    la, lb = a.get("latest") or "", b.get("latest") or ""
    return (la > lb) - (la < lb)


def _order_vs(v: dict, ref: dict) -> int:
    """기준 판과 견줄 이 판의 호수 — 믿음 무리가 다르면 0(날짜로만 견준다, newer 와 같은 규칙)."""
    return int(v.get("order") or 0) if bool(v.get("trusted")) == bool((ref or {}).get("trusted")) else 0


def ranked(versions: list[dict], cmp) -> list[dict]:
    """판을 새것부터 — 믿을 판·믿지 못할 판을 각각 cmp 로 줄 세운 뒤, 두 줄을 cmp(무리 사이는 날짜)로 앞에서부터 합친다.
    믿을 판끼리의 순서는 믿지 못할 판이 끼어도 바뀌지 않는다(12-30 보안 검토)."""
    key = cmp_to_key(cmp)
    t = sorted([v for v in versions if v.get("trusted")], key=key, reverse=True)
    u = sorted([v for v in versions if not v.get("trusted")], key=key, reverse=True)
    # 믿지 못할 판은 날짜가 있고 믿을 판(확정)의 가장 늦은 날짜보다도 늦을 때만, 그리고 앞에 둘 믿을 판에 날짜가 있을 때만 그 앞에 선다 —
    # 날짜 없는 믿을 판(「제381호」)을 날짜 적힌 올림이 앞지르지 못하게(보안 검토 12-30)
    t_late = max((v.get("latest") or "" for v in t if not v.get("draft")), default="")
    out, i, j = [], 0, 0
    while i < len(t) and j < len(u):
        if (u[j].get("latest") and t[i].get("latest") and u[j]["latest"] > t_late) and cmp(u[j], t[i]) > 0:
            out.append(u[j])
            j += 1
        else:
            out.append(t[i])
            i += 1
    return out + t[i:] + u[j:]


def _follows(new: dict, old: dict) -> bool:
    """새 판이 이전 판을 이은 것인가 — 개정 이력(「<개정 …>」·부칙 날짜)은 쌓이므로 이전 판의 개정 날짜를 모두 품고, 더 늦으며, 본문이
    크게 겹친다. 학과장회 통과일자는 판마다 새로 적혀 비교에서 뺀다."""
    if not (old.get("latest") and old.get("_dates")):
        return False                                         # 이전 판의 날짜·이력을 못 읽었으면 이었다고 볼 근거가 없다(빈 집합은 늘 품어진다, 보안 검토 12-30)
    if not ((new["latest"] or "") > (old["latest"] or "") and old["_dates"] <= new["_dates"]):
        return False
    return _overlap(new["_grams"], old["_grams"]) >= OVERLAP_MIN


def _pick_current(vs: list[dict]) -> int:
    """늦은 판부터 보며 현행을 고른다(11-17 사용자: 사람 승인 없이 자동으로). 학교 원본(DGX)·관리자가 올린 판은 출처로 믿고,
    그 밖에 올라온 판(기준 등록·프로젝트 묶음)은 바로 아래 이전 판을 이은 것(_follows)일 때만 현행이 된다.
    이전 판이 없는 하나뿐인 판은 그대로 현행. 잇지 못한 더 늦은 판은 「확인 필요」 로 남아 현행을 차지하지 못한다.
    현행이 된 까닭을 판에 basis 로 적는다 — 「출처」(믿을 판)·「이어받음」(믿을 판의 이력을 이은 판)·「단독」(그 밖)."""
    for i, v in enumerate(vs):
        older = vs[i + 1:]
        if v["trusted"]:
            v["basis"] = "출처"
            return i
        if not older:
            v["basis"] = "단독"
            return i
        anchor = next((o for o in older if o["trusted"]), older[0])
        if _follows(v, anchor):
            v["basis"] = "이어받음" if anchor["trusted"] else "단독"
            return i
    vs[-1]["basis"] = "출처" if vs[-1]["trusted"] else "단독"
    return len(vs) - 1


def _group_key(filename: str, name: str) -> str:
    """판을 묶는 열쇠 — 기준 등록(regulation_register.rule_key)과 같은 열쇠(규정집 번호 「7-3.」·날짜 괄호 「(2026.02.27.)」·
    훈령 번호·학교 이름·영문 약칭 괄호를 뗀 이름). 그 열쇠가 비면 예전 열쇠(key_of)."""
    from zzaimy.app.regulation_register import rule_key
    base = rule_key(filename) or key_of(name)
    marks = gen_marks(filename)
    return base + ("|" + "|".join(sorted(marks)) if marks else "")      # 세대 표시가 다르면 열쇠도 다르다(LINC / LINC+)


NAME_SIM = 0.75            # 이름이 조금 다른 같은 규정(「업저평가」 오타, 「학교법인」 머리, 「운영규정」/「규정」)의 두 글자 묶음 겹침(Dice) 하한
# 다른 두 글자 묶음 수 상한 — 사업 이름이 바뀐 지침(「특성화전문대학육성사업 … 지침」 → 「사회맞춤형 산학협력선도전문대학 육성사업 … 지침」)은
# 끝말이 같아 겹침 비율은 높아도 서로 다른 사업의 지침이라(둘 다 그 사업에는 유효) 합치지 않는다. 오타·「학교법인」·「운영」 차이는 4개 안팎
NAME_DIFF_MAX = 6
RENAMED_OVERLAP = 0.6      # 그때 본문 8글자 조각 겹침 하한 — 이 표본에서 다른 규정 짝(위원회 규정 틀 등)은 0.61 아래, 판 짝은 0.61~0.97


def _bigrams(k: str) -> set[str]:
    return {k[i:i + 2] for i in range(max(0, len(k) - 1))}


def _merge_renamed(groups: dict[str, dict]) -> dict[str, dict]:
    """이름 열쇠가 조금 달라 갈라진 같은 규정의 판을 합친다 — 이름 두 글자 묶음 겹침 NAME_SIM 이상, 두 묶음의 가장 새 판 최종 개정일이
    서로 다르고(같은 날 함께 만든 자매 규정 「기계기술·전기기술 …학위과정 운영지침」 은 합치지 않는다), 본문 겹침 RENAMED_OVERLAP 이상일 때만.
    다른 글자 묶음이 NAME_DIFF_MAX 를 넘으면(사업 이름이 바뀐 지침) 합치지 않는다.
    판정은 이름·날짜·본문만 본다(12-27 규정 QA 옛판본: 「LINC＋사업단 규정」 과 「LINC(plus)사업단 운영규정」 이 따로 현행이 되어
    2018 판 위원 수로 답함)."""
    keys = list(groups)
    parent = {k: k for k in keys}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def newest(g):
        return max(g["versions"], key=lambda v: (v["latest"] or "", v["id"]))

    def newest_trusted(g):
        return max((v for v in g["versions"] if v.get("trusted")), key=lambda v: (v["latest"] or "", v["id"]), default=None)

    bg = {k: _bigrams(k.split("|")[0]) for k in keys}
    # 사업 세대 표시(LINC / LINC+ / LINC 3.0)가 다르면 다른 사업의 규정 — 이름이 비슷해도 합치지 않는다(12-28 규정 QA b1-15836-2).
    # 규정집 번호는 보지 않는다(「7-3.」 처럼 폴더 차례 번호가 섞여 같은 규정의 판도 번호가 갈린다)
    mk = {k: k.split("|")[1:] for k in keys}                 # _group_key 꼬리의 세대 표시
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            if not bg[a] or not bg[b] or mk[a] != mk[b]:
                continue
            if 2 * len(bg[a] & bg[b]) / (len(bg[a]) + len(bg[b])) < NAME_SIM or len(bg[a] ^ bg[b]) > NAME_DIFF_MAX:
                continue
            # 믿을 판(관리자 등록 규정)끼리만 대 본다 — 아무나 올린 문서가 이름을 비슷하게 지어 규정을 대신하거나, 새 날짜로 올려 묶음을 막지 못하게(커밋 보안 검토)
            na, nb = newest_trusted(groups[a]), newest_trusted(groups[b])
            if na is None or nb is None:
                continue
            if not (na["latest"] and nb["latest"]) or na["latest"] == nb["latest"]:
                continue
            if _overlap(na["_grams"], nb["_grams"]) < RENAMED_OVERLAP:
                continue
            parent[find(b)] = find(a)
    alias = {k: find(k) for k in keys}
    merged: dict[str, dict] = {}
    for k in keys:
        root = find(k)
        if root == k:
            merged[k] = groups[k]
    for k in keys:
        root = find(k)
        if root == k:
            continue
        m, g = merged[root], groups[k]
        tg, tm = newest_trusted(g), newest_trusted(m)
        if tg and tm and (tg["latest"] or "") > (tm["latest"] or ""):
            m["name"] = g["name"]                                    # 묶음 이름은 믿을 판 가운데 가장 새 판의 이름
        m["code"] = m["code"] or g["code"]
        m["versions"] = m["versions"] + g["versions"]
    for k in keys:
        merged[alias[k]].setdefault("_keys", set()).add(k)       # 묶음 문서의 조각을 이름 열쇠로 찾아 넣을 때 쓴다
    return merged


def _version(r: dict, filename: str, text: str, d: dict, part: str = "") -> dict:
    v = {"id": int(r["id"]), "filename": filename, "latest": d["latest"], "passed": d["passed"],
         "n_rev": len(d["revisions"]), "created_at": str(r.get("created_at") or "")[:10],
         "trusted": bool(r.get("trusted")), "draft": is_draft(filename if not part else part, text, d["passed"]),
         "order": order_of(filename if not part else part, text),
         "_dates": set(d["revisions"]), "_repeals": repeals_of(text) if not part else [], "_grams": _grams(text)}
    if part:
        v["part"] = part
    return v


def build(rows: list[dict], others: list | None = None) -> list[dict]:
    """rows: [{id, filename, created_at, text}] → 규정마다 {name, code, current(판), versions(판 목록, 새것 먼저)}.
    판: {id, filename, latest, passed, n_rev, status(현행|구판|확인 필요|확정 전), draft, basis, created_at, part(묶음 문서 조각이면 그 규정 이름)}."""
    groups: dict[str, dict] = {}
    bundles: list[tuple[dict, list[dict], str]] = []
    for r in rows:
        name, code = name_and_code(r.get("filename") or "", r.get("text") or "")
        d = dates_of(r.get("text") or "")
        if not is_rule(name, code, d):
            if others is not None:
                others.append({"id": int(r["id"]), "filename": r.get("filename") or ""})
            continue
        k = _group_key(r.get("filename") or "", name)
        g = groups.setdefault(k, {"name": name, "code": code, "versions": []})
        if code and not g["code"]:
            g["code"] = code
        g["versions"].append(_version(r, r.get("filename") or "", r.get("text") or "", d))
        ps = parts_of(r.get("text") or "") if r.get("trusted") else []   # 다른 규정 묶음에 판을 보태는 묶음 문서는 믿을 판만(보안 검토 12-28)
        if ps:
            bundles.append((r, ps, k))
    groups = _merge_renamed(groups)
    # 묶음 문서(한 파일에 여러 규정)의 조각을 이름 열쇠가 같은 규정 묶음의 판으로 — 이름이 정확히 같을 때만(비슷한 이름으로는 넣지 않는다).
    # 그 파일 자체의 묶음에는 넣지 않는다. 판 상태는 조각마다 따로라 파일 전체를 구판으로 보지 않는다(old_parts 로만 쓴다)
    by_key = {k: g for g in groups.values() for k in g.get("_keys", ())}
    for r, ps, own in bundles:
        for p in ps:
            pk = _group_key(p["title"], name_and_code(p["title"])[0])
            g = by_key.get(pk)
            if g is None or g is by_key.get(own):
                continue
            g["versions"].append(_version(r, f"{r.get('filename') or ''} › {p['title']}", p["text"], dates_of(p["text"]), part=p["title"]))
    out = []
    for g in groups.values():
        g["keys"] = sorted(g.pop("_keys", ()))                  # 이 묶음의 이름 열쇠들 — 사업 문서 색인의 규정 사본을 찾을 때(rule_copy)
        # 확정 판이 앞(확정 전 판은 확정 판이 하나라도 있으면 현행이 될 수 없다), 그 안에서 최종 개정일이 늦은 것부터
        # 날짜가 같으면 묶음 문서 조각보다 그 규정만 담은 파일을 현행으로(답에 그 파일 조각이 오면 다른 규정 조각까지 빼지 않게)
        # 두 판 모두 훈령 호수가 있으면 호수로(newer)
        def _cmp(a, b):
            return ((not a["draft"]) - (not b["draft"])) or newer(a, b) or (bool(not a.get("part")) - bool(not b.get("part"))) \
                or (a["id"] > b["id"]) - (a["id"] < b["id"])
        # 호수는 묶음의 모든 판에 있을 때만 순서로 쓴다 — 호수 있는 판·없는 판이 섞이면 호수·날짜 비교가 엇갈려 순서가 이행적이지 않다
        # (A>B 호수, B>C 날짜, C>A 날짜). 그때는 묶음 전체를 날짜로(12-30 보안 검토: 믿지 못할 올림이 순서를 흔들지 못하게)
        orders_or_dates(g["versions"])
        vs = ranked(g["versions"], _cmp)
        cur = _pick_current(vs)
        c = vs[cur]
        for i, v in enumerate(vs):
            v["status"] = ("현행" if i == cur else "확정 전" if v["draft"] and not c["draft"]
                           else "확인 필요" if i < cur
                           # 믿을 판이고 최종 개정일이 현행과 같으면 같은 판의 다른 파일(사본·묶음 문서 조각) — 구판이 아니다
                           else "같은 판" if (v["trusted"] and v["latest"] and v["latest"] == c["latest"] and v["draft"] == c["draft"]
                                              and newer(v, c) == 0)
                           else "구판")
        # 폐지 문장은 출처를 믿는 판(학교 원본·관리자)에서만 읽는다 — 아무나 올린 문서가 다른 규정을 「폐지」 로 표시하지 못하게(보안 검토 12-27)
        g["_repeals"] = (vs[cur].get("_repeals") or []) if vs[cur].get("trusted") else []
        for v in vs:
            v.pop("_dates", None)
            v.pop("_grams", None)
            v.pop("_repeals", None)
        g["versions"] = [vs[cur]] + [v for i, v in enumerate(vs) if i != cur]
        g["current"] = vs[cur]
        out.append(g)
    # 폐지 — 현행 판이 다른 규정을 폐지한다고 적었으면 그 규정(이름이 같은 묶음)에 「폐지」 와 폐지한 규정을 단다.
    # 폐지한 쪽의 판 날짜가 폐지된 쪽의 현행 판보다 늦을 때만(옛 규정의 폐지 문장이 그 뒤에 다시 만든 같은 이름 규정을 덮지 않게)
    by_key = {key_of(g["name"]): g for g in out}
    for g in out:
        for name in g.pop("_repeals", []):
            t = by_key.get(key_of(name))
            if t is None or t is g or t.get("repealed_by"):
                continue
            if (g["current"]["latest"] or "") > (t["current"]["latest"] or ""):
                t["repealed_by"] = {"name": g["name"], "id": g["current"]["id"], "date": g["current"]["latest"]}
    out.sort(key=lambda g: (g["code"] == "", [int(x) for x in g["code"].split("-")] if g["code"] else [], g["name"]))
    return out


_CACHE: dict = {}                                   # (규정 수·최근 id, 열람 조건) → 장부. 조건마다 따로 둔다
_LOCK = threading.Lock()


def registry(db, where: str = "", args: list | None = None) -> list[dict]:
    """열람 조건(where — access_policy.doc_sql 의 ' AND …', 별칭 d.) 안의 규정 장부. 규정 수·최근 id 가 같으면 지난 계산을 쓴다."""
    args = list(args or [])
    with db._conn() as conn:
        sig = conn.execute(f"SELECT COUNT(*), MAX(d.id) FROM documents d WHERE d.doc_type = 'regulation'{where}", args).fetchone()
        key = (tuple(sig), where, tuple(args))
        with _LOCK:
            if key in _CACHE:
                return _CACHE[key]
        tsql, targs = trusted_sql(db)
        rows = [dict(r) for r in conn.execute(
            f"SELECT d.id, d.filename, d.created_at, SUBSTR(COALESCE(d.masked_text, ''), 1, 200000) AS text, "
            f"CASE WHEN {tsql} THEN 1 ELSE 0 END AS trusted FROM documents d "
            f"WHERE d.doc_type = 'regulation'{where}", targs + args)]
    val = build(rows)
    with _LOCK:
        if len(_CACHE) > 32:
            _CACHE.clear()
        _CACHE[key] = val
    return val


# 판 정하기에 드는 문서 — 관리자 계정이 올린 공통 공개 규정만. 담당자가 프로젝트에 올린 파일이 이름·날짜만으로 「현행」 을
# 차지하거나, 부서 한정 판의 날짜가 그 판을 못 보는 사람의 답에 드러나지 않게 한다(11-17 보안 점검).
def shared_where(db) -> tuple[str, list]:
    import json
    from pathlib import Path
    try:
        acc = json.loads((Path(db.path).parent / "accounts.json").read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, AttributeError, TypeError):
        acc = {}
    admins = sorted(u for u, v in acc.items() if isinstance(v, dict) and v.get("role") == "dev") or ["\x00"]
    return (" AND COALESCE(d.access_level, 'public') = 'public' AND COALESCE(d.dept, '공통') = '공통'"
            f" AND (d.owner IN ({','.join('?' * len(admins))}) OR d.stored_path LIKE 'dgx://%' OR d.stored_path LIKE '%/기준/%')"), admins


def trusted_sql(db) -> tuple[str, list]:
    """출처로 믿는 판 — 학교 원본 폴더(dgx://)에서 동기화된 것이나 관리자 계정이 올린 것. 사람이 꾸밀 수 없는 표시다."""
    import json
    from pathlib import Path
    try:
        acc = json.loads((Path(db.path).parent / "accounts.json").read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, AttributeError, TypeError):
        acc = {}
    admins = sorted(u for u, v in acc.items() if isinstance(v, dict) and v.get("role") == "dev") or ["\x00"]
    return f"(d.stored_path LIKE 'dgx://%' OR d.owner IN ({','.join('?' * len(admins))}))", admins


def trusted_ref(g: dict) -> dict | None:
    """판을 가리는 기준 판 — 현행 판이 믿을 판이면 그 판, 아니면 그 묶음의 가장 새 믿을 판(확정 전 판 제외). 없으면 None.
    믿지 못할 새 판 하나를 올려 옛 믿을 판의 「구판」 표시·바꿔 끼우기를 막지 못하게 한다(보안 검토 12-28). 기준 판은 서버가 정한
    trusted 로만 정한다(fail-closed) — 믿을 판의 이력을 이은 더 늦은 판(이어받음)도 기준 판이 되지 않고 「확인 전」 판으로 함께
    보인다(superseded, 12-30 보안 검토). 순서는 날짜·훈령 호수(newer)."""
    cur = g.get("current") or {}
    if cur.get("trusted"):
        return cur
    vs = [v for v in g.get("versions") or [] if v.get("trusted") and not v.get("draft")]
    return max(vs, key=cmp_to_key(lambda a, b: newer(a, b) or (bool(not a.get("part")) - bool(not b.get("part")))
                                  or ((a.get("id") or 0) > (b.get("id") or 0)) - ((a.get("id") or 0) < (b.get("id") or 0))), default=None)


def _status_vs(v: dict, ref: dict) -> str:
    """기준 판(ref)에 견준 판 상태 — 현행 판이 믿을 판이면 장부의 상태 그대로, 아니면 날짜로 다시 가린다."""
    if ref is v or (ref.get("id") == v.get("id") and ref.get("part") == v.get("part")):
        return "현행"
    if v.get("draft") and not ref.get("draft"):
        return "확정 전"
    late, mine = ref.get("latest") or "", v.get("latest") or ""
    n = newer(v, ref)
    if n < 0:
        return "구판"
    if v.get("trusted") and mine and mine == late and n == 0:
        return "같은 판"
    return "구판" if mine < late or not mine else "확인 필요"


def superseded(db, doc_id: int) -> dict | None:
    """이 규정 문서가 구판이면 기준 판 {id, filename, latest, …, why, of} — 답의 출처에 「구판」 을 밝히는 데 쓴다. 현행이거나 규정이 아니면 None.
    다른 규정이 이 규정을 폐지했으면 why=「폐지」, by={name, id, date}.
    기준 판은 trusted_ref — 현행 판이 믿을 판도, 믿을 판의 이력을 이은 판도 아니면 가장 새 믿을 판이다. 그때 믿지 못할 판 자신은 why=「미확인」(기준 판을 함께 돌려준다,
    믿을 판이 없는 묶음이면 예전처럼 None). 관리자가 올린 공통 규정 장부(shared_where) 안에서만 따진다."""
    where, args = shared_where(db)
    for g in registry(db, where, args):
        for v in g["versions"]:
            if v["id"] == int(doc_id) and not v.get("part"):
                if g.get("repealed_by"):
                    return {**g["current"], "why": "폐지", "by": g["repealed_by"]}
                cur = g["current"]
                ref = trusted_ref(g)
                mine = {"of": v["latest"], "of_order": _order_vs(v, ref or cur)}
                if ref is cur:                               # 현행 판이 믿을 판 — 장부의 상태 그대로
                    return None if v["status"] == "현행" else {**cur, "why": v["status"], **mine}
                if ref is None:
                    return None if v["status"] == "현행" else {**cur, "why": v["status"], **mine}
                late = cur.get("basis") == "이어받음" and newer(cur, ref) > 0
                if not v.get("trusted"):
                    # 믿을 판의 이력을 이은 더 늦은 판 자신 — 「확인 전」(값은 쓰되 확인 전임을 밝힌다), 그 밖의 믿지 못할 판은 「미확인」
                    return {**ref, "why": "확인 전" if (late and v is cur) else "미확인", **mine}
                st = _status_vs(v, ref)
                if st == "현행":
                    # 기준 판(믿을 판) 자신 — 더 늦은 확인 전 판이 있으면 그 판을 함께 돌려준다(효력을 깎지 않고 「확인 필요」 만)
                    return {**cur, "why": "늦은 판 확인 전", **mine} if late else None
                return {**ref, "why": st, **mine}
    return None


def old_parts(db, doc_id: int) -> list[dict]:
    """묶음 문서(한 파일에 여러 규정) 안의 구판·확정 전 조각마다 그 규정의 기준 판(trusted_ref) — [{기준 판…, why, of, part}].
    기준 판이 이 파일 자신이면 뺀다. superseded 와 같은 장부(shared_where) 안에서만 따진다(12-28 규정 QA: 2017 묶음 문서의
    「운영 규정(안)」 조각이 홀로 현행으로 보여 단장 임기를 옛 값으로 답함)."""
    where, args = shared_where(db)
    out = []
    for g in registry(db, where, args):
        if g.get("repealed_by"):
            # 폐지된 규정의 조각 — superseded 와 같은 규칙으로 「폐지」 와 폐지한 규정(by)을 돌려준다. 현행 판으로 바꿔 끼우지 않는다
            # (폐지한 규정의 판은 다른 규정이다, 12-28 보안 검토 8차). 폐지 표시는 믿을 판의 폐지 문장에서만 나온다(build)
            for v in g["versions"]:
                if v["id"] == int(doc_id) and v.get("part"):
                    out.append({**g["current"], "why": "폐지", "by": g["repealed_by"], "of": v["latest"], "part": v["part"],
                                "cur_part": g["current"].get("part") or ""})
            continue
        ref = trusted_ref(g)
        if ref is None or ref["id"] == int(doc_id):
            continue
        for v in g["versions"]:
            if v["id"] == int(doc_id) and v.get("part"):
                st = v["status"] if ref is g["current"] else _status_vs(v, ref)
                if st != "현행":
                    # part 는 이 묶음 문서 속 규정 이름, cur_part 는 기준 판이 또 다른 묶음 문서 조각일 때 그 안의 규정 이름
                    # (기준 판 파일의 조각 가운데 그 규정 것만 짝 후보로 쓰게, part_chunks)
                    out.append({**ref, "why": st, "of": v["latest"], "of_order": _order_vs(v, ref), "part": v["part"],
                                "cur_part": ref.get("part") or ""})
    return out


def rule_named(filename: str) -> bool:
    """파일 이름이 규정 이름인가 — 규정 번호가 있거나, 판 괄호·훈령 번호를 뗀 이름(rule_key)이 「…규정·지침…」 으로 끝난다."""
    name, code = name_and_code(filename or "")
    return bool(is_rule(name, code, {}) or _RULE_NAME.search(_group_key(filename or "", name).split("|")[0]))


_ORDER = re.compile(r"제\s{0,3}(\d{1,6})\s{0,3}호")
_FN_DATE = re.compile(r"((?:19|20)\d{2})\s*[.\-년]\s*(\d{1,2})\s*[.\-월]\s*(\d{1,2})")


def rule_copy(db, filename: str, text: str = "") -> dict | None:
    """사업 문서 색인(doc_type 이 규정이 아닌 문서)에 든 규정 사본 — 파일 이름의 열쇠가 장부의 어느 규정 묶음과 같고 그 규정의
    현행 판이 이 사본보다 새것이면 {현행 판…, why: 「구판」, of}. 판의 날짜는 본문·파일 이름 꼬리 날짜 가운데 가장 늦은 것,
    어느 한쪽이라도 날짜가 없으면 훈령 번호(「제511호」 < 「제553호」)로 가린다. 모르면 None(12-28 규정 QA: 사업 문서로 들어온
    2012 지역사회봉사센터 운영 규정·훈령 제511호 RISE 운영규정을 현행처럼 인용함)."""
    if not rule_named(filename):
        return None
    name, _code = name_and_code(filename or "", text or "")
    k = _group_key(filename or "", name)
    where, args = shared_where(db)
    for g in registry(db, where, args):
        if k not in g.get("keys", ()):
            continue
        if g.get("repealed_by"):
            # 폐지된 규정의 사본 — 「현행 판」 이라 부르지 않고 폐지를 밝힌다(superseded 와 같은 규칙, 12-28 보안 검토 8차)
            fd = [_date(*m.groups()) for m in _FN_DATE.finditer(filename or "")]
            mine = max([x for x in [dates_of(text or "")["latest"], *fd] if x], default="")
            return {**g["current"], "name": g["name"], "why": "폐지", "by": g["repealed_by"], "of": mine}
        # 현행 판이 믿지 못할 판이면 가장 새 믿을 판(확정 전 제외)과 견준다 — 믿지 못할 새 판 하나로 표시를 막지 못하게, 없으면 표시 안 함(보안 검토 12-28)
        cur = trusted_ref(g)
        if cur is None:
            return None
        fd = [_date(*m.groups()) for m in _FN_DATE.finditer(filename or "")]
        mine = max([x for x in [dates_of(text or "")["latest"], *fd] if x], default="")
        if mine and cur.get("latest"):
            old = cur["latest"] > mine
        else:
            a, b = _ORDER.search(filename or ""), _ORDER.search(cur.get("filename") or "")
            old = bool(a and b and int(a.group(1)) < int(b.group(1)))
        return {**cur, "name": g["name"], "why": "구판", "of": mine} if old else None
    return None


_ART_NO = re.compile(r"제\s*(\d+)\s*조(?:\s*의\s*(\d+))?")
PART_MATCH_MIN = 0.5       # 묶음 문서 조각이 그 규정의 것으로 볼 6글자 조각 겹침 하한 — 같은 규정 판의 같은 조항은 대개 0.6 넘게 겹친다
COUNTERPART_MIN = 0.2      # 조 번호로 못 찾을 때 구판 조각과 현행 판 조각의 6글자 조각 겹침 하한 — 이보다 낮으면 같은 조항으로 보지 않는다


@lru_cache(maxsize=2)                                # 글 하나가 20만 자까지라 조각 집합이 크다 — 둘만 기억
def _parts_grams(text: str) -> tuple:
    """묶음 문서 글의 규정 조각마다 (이름, 6글자 조각 전체) — 조각 글 전체를 본다(_g6 처럼 앞 4천 자로 자르지 않는다)."""
    out = []
    for p in parts_of(text):
        t = re.sub(r"\s+", "", p["text"])
        out.append((p["title"], frozenset(t[i:i + 6] for i in range(max(0, len(t) - 5)))))
    return tuple(out)


def part_chunks(db, doc_id: int, part: str, chunks: list[dict]) -> list[dict]:
    """묶음 문서(doc_id) 조각 가운데 그 안의 규정 part 의 것만 — 조각 본문이 그 규정 글과 PART_MATCH_MIN 넘게 겹치고, 다른 어느
    규정 글보다 더 겹칠 때만. 묶음 문서 파일의 조각에는 다른 규정 조항(같은 「제11조」)도 섞여 있어, 그대로 짝 후보로 쓰면 엉뚱한
    규정 조항으로 바꿔 끼울 수 있었다(12-28 보안 검토 8차). 글을 못 읽거나 나눌 수 없으면 빈 목록(바꾸지 않고 표시만 단다)."""
    if not part:
        return list(chunks or [])
    if not chunks:
        return []
    try:
        with db._conn() as conn:
            row = conn.execute("SELECT SUBSTR(COALESCE(masked_text, ''), 1, 200000) FROM documents WHERE id = ?",
                               (int(doc_id),)).fetchone()
        parts = _parts_grams(str(row[0] or "") if row else "")
    except Exception:
        return []
    if not any(t == part for t, _g in parts):
        return []
    out = []
    for c in chunks:
        g = _g6(c.get("content") or "")
        if not g:
            continue
        sc = {t: len(g & pg) / len(g) for t, pg in parts}
        mine = sc.get(part, 0.0)
        if mine >= PART_MATCH_MIN and all(v < mine for t, v in sc.items() if t != part):
            out.append(c)
    return out


def _art_no(heading: str) -> str:
    m = _ART_NO.search(heading or "")
    return f"{m.group(1)}-{m.group(2) or ''}" if m else ""


def _g6(text: str) -> set[str]:
    t = re.sub(r"\s+", "", text or "")[:4000]
    return {t[i:i + 6] for i in range(max(0, len(t) - 5))}


def counterpart(old: dict, current_chunks: list[dict], min_score: float = 0.0) -> dict | None:
    """구판 조각에 맞는 현행 판 조각 — 같은 조 번호(제11조·제5조의2)의 조각 가운데 본문이 가장 많이 겹치는 것, 조 번호가 없거나
    현행 판에서 번호가 바뀌었으면 본문 겹침이 가장 큰 조각(COUNTERPART_MIN 이상일 때만). 못 찾으면 None.
    구판 조각만 검색에 잡히고 현행 판 조각은 순위에 못 들어 옛 수치로 답하던 것(12-27 규정 QA 옛판본: 전공심화과정 입학자격·졸업학점을
    2012 판으로 답함)을 막는다 — 같은 규정의 판끼리라 조항이 대응한다. min_score — 이보다 덜 겹치면 못 찾은 것으로
    (묶음 문서 조각처럼 그 조각이 그 규정의 것인지부터 본문 겹침으로 가려야 할 때 PART_MATCH_MIN 을 준다)."""
    if not current_chunks:
        return None
    og = _g6(old.get("content") or "")
    if not og:
        return None

    def score(c: dict) -> float:
        return len(og & _g6(c.get("content") or "")) / len(og)

    best = max(current_chunks, key=score)
    no = _art_no(old.get("heading") or "")
    same = [c for c in current_chunks if no and _art_no(c.get("heading") or "") == no]
    if same:
        top = max(same, key=score)
        # 같은 번호라도 본문이 딴판이면(부칙 「제1조(시행일)」 머리 아래 붙은 별표처럼 머리가 잘못 붙은 조각) 겹침이 큰 쪽
        if score(top) >= 0.5 * score(best) and score(top) >= min_score:
            return top
    return best if score(best) >= max(COUNTERPART_MIN, min_score) else None
