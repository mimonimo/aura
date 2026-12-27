"""규정 장부 — 같은 규정의 판을 묶고 현행·구판을 가린다(11-16 사용자: 규정 신규·구판 관리가 돼야 규정 설명이 정확하다).

규정 문서(doc_type=regulation)마다 본문 첫머리의 「학과장회 통과일자 : 2016년 3월 17일」, 조문의 「<개정 2012.2.23>」,
부칙의 「(2020. 3. 1.)」 같은 날짜를 읽어 가장 늦은 날짜를 그 판의 최종 개정일로 둔다. 규정 이름은 파일 이름·본문 첫 줄에서
규정 번호(「5-24-1」)·학교 이름·뒤에 붙은 날짜를 뗀 것이고, 같은 이름 열쇠(기준 등록의 rule_key)면 같은 규정의 판이다.
이름이 조금 다른 판(오타·「운영규정」/「규정」·영문 약칭 괄호)은 이름 글자 겹침·본문 겹침·날짜 차이로 합친다(_merge_renamed).
판 가운데 최종 개정일이 가장 늦은 것(같으면 나중에 들어온 것)이 현행, 나머지는 구판이다. 판정은 기계적으로 읽은 값뿐이라
본문에 날짜가 없으면 들어온 차례로만 가린다(「날짜 없음」 표시).
"""
from __future__ import annotations

import re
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


def dates_of(text: str) -> dict:
    """{passed, revisions[], latest} — 본문에서 읽은 날짜(YYYY-MM-DD)."""
    t = text or ""
    head = t[:600]
    p = _PASSED.search(head)
    passed = _date(*p.groups()) if p else ""
    revs = sorted({d for d in (_date(*m.groups()) for m in _REV.finditer(t)) if d} | {d for d in (_date(*m.groups()) for m in _ANNEX.finditer(t)) if d})
    latest = max([x for x in [passed, *revs] if x], default="")
    return {"passed": passed, "revisions": revs, "latest": latest}


_RULE_NAME = re.compile(r"(규정|학칙|세칙|규칙|지침|요령|내규|정관|기준)$")


def is_rule(name: str, code: str, d: dict) -> bool:
    """학교 규정인가 — 규정 번호가 있거나, 학과장회 통과일자가 있거나, 이름이 「…규정·학칙·세칙·지침」 으로 끝난다.
    기준 문서(doc_type=regulation)에는 공고·기본계획처럼 판을 따질 수 없는 문서도 들어 있어 장부에서는 뺀다(따로 센다)."""
    return bool(code or d.get("passed") or _RULE_NAME.search(re.sub(r"[\s)）\]]+$", "", name or "")))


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


OVERLAP_MIN = 0.3          # 새 판·이전 판 본문의 8글자 조각 겹침 하한 — 운영 실측: 같은 규정 개정판 0.37~0.72, 다른 규정 짝 p95 0.17(최대 0.46). 이름·개정 이력 상속이 주 판정이고 겹침은 보조


def _grams(text: str) -> set[str]:
    t = re.sub(r"\s+", "", text or "")[:30000]
    return {t[i:i + 8] for i in range(max(0, len(t) - 7))}


def _overlap(a: set, b: set) -> float:
    return len(a & b) / max(1, min(len(a), len(b)))


def _follows(new: dict, old: dict) -> bool:
    """새 판이 이전 판을 이은 것인가 — 개정 이력(「<개정 …>」·부칙 날짜)은 쌓이므로 이전 판의 개정 날짜를 모두 품고, 더 늦으며, 본문이
    크게 겹친다. 학과장회 통과일자는 판마다 새로 적혀 비교에서 뺀다."""
    return ((new["latest"] or "") > (old["latest"] or "") and old["_dates"] <= new["_dates"]
            and _overlap(new["_grams"], old["_grams"]) >= OVERLAP_MIN)


def _pick_current(vs: list[dict]) -> int:
    """늦은 판부터 보며 현행을 고른다(11-17 사용자: 사람 승인 없이 자동으로). 학교 원본(DGX)·관리자가 올린 판은 출처로 믿고,
    그 밖에 올라온 판(기준 등록·프로젝트 묶음)은 바로 아래 이전 판을 이은 것(_follows)일 때만 현행이 된다.
    이전 판이 없는 하나뿐인 판은 그대로 현행. 잇지 못한 더 늦은 판은 「확인 필요」 로 남아 현행을 차지하지 못한다."""
    for i, v in enumerate(vs):
        older = vs[i + 1:]
        if v["trusted"] or not older:
            return i
        anchor = next((o for o in older if o["trusted"]), older[0])
        if _follows(v, anchor):
            return i
    return len(vs) - 1


def _group_key(filename: str, name: str) -> str:
    """판을 묶는 열쇠 — 기준 등록(regulation_register.rule_key)과 같은 열쇠(규정집 번호 「7-3.」·날짜 괄호 「(2026.02.27.)」·
    훈령 번호·학교 이름·영문 약칭 괄호를 뗀 이름). 그 열쇠가 비면 예전 열쇠(key_of)."""
    from zzaimy.app.regulation_register import rule_key
    return rule_key(filename) or key_of(name)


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

    bg = {k: _bigrams(k) for k in keys}
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            if not bg[a] or not bg[b]:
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
            m["name"] = g["name"]                                    # 묶음 이름은 믿을 판 가운데 가장 새 판의 이름                                    # 묶음 이름은 가장 새 판의 이름
        m["code"] = m["code"] or g["code"]
        m["versions"] = m["versions"] + g["versions"]
    return merged


def build(rows: list[dict], others: list | None = None) -> list[dict]:
    """rows: [{id, filename, created_at, text}] → 규정마다 {name, code, current(판), versions(판 목록, 새것 먼저)}.
    판: {id, filename, latest, passed, n_rev, status(현행|구판), created_at}."""
    groups: dict[str, dict] = {}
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
        g["versions"].append({"id": int(r["id"]), "filename": r.get("filename") or "", "latest": d["latest"], "passed": d["passed"],
                              "n_rev": len(d["revisions"]), "created_at": str(r.get("created_at") or "")[:10],
                              "trusted": bool(r.get("trusted")), "_dates": set(d["revisions"]),
                              "_repeals": repeals_of(r.get("text") or ""),
                              "_grams": _grams(r.get("text") or "")})
    groups = _merge_renamed(groups)
    out = []
    for g in groups.values():
        vs = sorted(g["versions"], key=lambda v: (v["latest"] or "", v["id"]), reverse=True)
        cur = _pick_current(vs)
        for i, v in enumerate(vs):
            v["status"] = "현행" if i == cur else ("확인 필요" if i < cur else "구판")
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


def superseded(db, doc_id: int) -> dict | None:
    """이 규정 문서가 구판이면 현행 판 {id, filename, latest} — 답의 출처에 「구판」 을 밝히는 데 쓴다. 현행이거나 규정이 아니면 None.
    다른 규정이 이 규정을 폐지했으면 why=「폐지」, by={name, id, date}.
    관리자가 올린 공통 규정 장부(shared_where) 안에서만 따진다."""
    where, args = shared_where(db)
    for g in registry(db, where, args):
        for v in g["versions"]:
            if v["id"] == int(doc_id):
                if g.get("repealed_by"):
                    return {**g["current"], "why": "폐지", "by": g["repealed_by"]}
                return None if v["status"] == "현행" else {**g["current"], "why": v["status"], "of": v["latest"]}
    return None


_ART_NO = re.compile(r"제\s*(\d+)\s*조(?:\s*의\s*(\d+))?")
COUNTERPART_MIN = 0.2      # 조 번호로 못 찾을 때 구판 조각과 현행 판 조각의 6글자 조각 겹침 하한 — 이보다 낮으면 같은 조항으로 보지 않는다


def _art_no(heading: str) -> str:
    m = _ART_NO.search(heading or "")
    return f"{m.group(1)}-{m.group(2) or ''}" if m else ""


def _g6(text: str) -> set[str]:
    t = re.sub(r"\s+", "", text or "")[:4000]
    return {t[i:i + 6] for i in range(max(0, len(t) - 5))}


def counterpart(old: dict, current_chunks: list[dict]) -> dict | None:
    """구판 조각에 맞는 현행 판 조각 — 같은 조 번호(제11조·제5조의2)의 조각 가운데 본문이 가장 많이 겹치는 것, 조 번호가 없거나
    현행 판에서 번호가 바뀌었으면 본문 겹침이 가장 큰 조각(COUNTERPART_MIN 이상일 때만). 못 찾으면 None.
    구판 조각만 검색에 잡히고 현행 판 조각은 순위에 못 들어 옛 수치로 답하던 것(12-27 규정 QA 옛판본: 전공심화과정 입학자격·졸업학점을
    2012 판으로 답함)을 막는다 — 같은 규정의 판끼리라 조항이 대응한다."""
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
        if score(top) >= 0.5 * score(best):
            return top
    return best if score(best) >= COUNTERPART_MIN else None
