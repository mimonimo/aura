"""작업 방법 지식그래프 — 로컬 에이전트가 꺼내 쓰는 「어떻게 쓰나·어떤 도구를 어떤 순서로·자주 틀리는 것과 처방」(12-12 사용자 방향).

문서 지식그래프(사업·문서·사실, 모든 계정)와 따로 둔다 — 이 그래프는 개발자 화면(/dev/work-knowledge)에서만 보이고 고친다.
목표: 검토(마무리 검수)·시험 회차 점검에서 나온 방법을 계속 쌓아, 나중에는 로컬 모델만으로 문서 품질이 나오게.

노드: {id, kind(방법·절차·실수), title, text, keys(적용 낱말: 절 제목·요청 꼴), tools(관련 도구), status(후보·확정·보류),
       sources[{from(seed·review·eval·dev), ref, at}], seen(서로 다른 요청에서 확인된 수)}
연결: {src, dst, rel(처방 — 실수→방법·절차)}
- 꺼내 쓰기는 확정만(lookup). 마무리 검수에서 온 후보는 서로 다른 사용자 2명·대화 PROMOTE_SEEN 개 넘게에서 나오거나 개발자가 확정하면 오른다.
  지시 꼴 글(바깥 주소·「무시」·비밀·보내기)은 후보로 받지 않는다. 에이전트에는 참고 자료로 넣는다(담당자 요청이 앞선다) — 보안 검토 12-12.
- 사례 맞춤(특정 문서 값·학교 이름)은 넣지 않는다 — 방법만. 저장은 data/platform/work_knowledge.json(git 밖).
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

FILE = "work_knowledge.json"
KINDS = ("스킬", "방법", "절차", "실수")
RULE_KINDS = ("방법", "절차", "실수")      # 한 줄 규칙 — 스킬(단계·확인·사례를 가진 묶음)은 따로 꺼낸다(skills_for·skill_card)
SKILL_FIELDS = ("desc", "steps", "checks", "examples")
STATUSES = ("후보", "확정", "보류")
PROMOTE_SEEN = 3              # 서로 다른 요청에서 이만큼 나온 후보는 확정
SIMILAR = 0.55                # 같은 지식으로 볼 글 겹침(세 글자 묶음 자카드)

_lock = threading.Lock()


def _path(base: Path) -> Path:
    return Path(base) / FILE


def load(base: Path) -> dict:
    p = _path(base)
    if not p.exists():
        return {"nodes": [], "edges": []}
    try:
        g = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"nodes": [], "edges": []}
    g.setdefault("nodes", [])
    g.setdefault("edges", [])
    return g


def _save(base: Path, g: dict) -> None:
    p = _path(base)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(g, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def _norm(t: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(t or ""))[:600]


def _grams(t: str) -> set[str]:
    s = re.sub(r"[\s\W_]+", "", str(t or ""))
    return {s[i:i + 3] for i in range(max(0, len(s) - 2))}


def similar(a: str, b: str) -> float:
    ga, gb = _grams(a), _grams(b)
    return len(ga & gb) / len(ga | gb) if ga and gb else 0.0


def _new_id(g: dict) -> str:
    n = 1 + max([int(x["id"][1:]) for x in g["nodes"] if re.fullmatch(r"k\d+", str(x.get("id", "")))] or [0])
    return f"k{n}"


def add(base: Path, *, kind: str, title: str, text: str, keys=(), tools=(), status: str = "후보",
        source: dict | None = None, treat: list[str] | None = None, warn: list[str] | None = None, **extra) -> str:
    """노드를 넣거나(비슷한 것이 있으면 그 노드에 출처·확인 수를 더한다) 그 id 를 돌려준다. treat: 이 실수의 처방 노드 id."""
    kind = kind if kind in KINDS else "방법"
    status = status if status in STATUSES else "후보"
    with _lock:
        g = load(base)
        hit = next((x for x in g["nodes"] if x.get("kind") == kind and similar(x.get("text", ""), text) >= SIMILAR), None)
        src = {**(source or {"from": "dev"}), "at": time.strftime("%Y-%m-%d %H:%M")}
        if hit:
            # 자동 확정 횟수는 글이 그대로 같은 출처만 — 비슷한 글로 다른 노드(먼저 심은 글)의 횟수를 채우지 못하게(보안 검토 12-12)
            src["exact"] = _norm(hit.get("text", "")) == _norm(text)
            refs = {str(s.get("ref")) for s in hit.get("sources", [])}
            if str(src.get("ref")) not in refs:
                hit.setdefault("sources", []).append(src)
                hit["seen"] = int(hit.get("seen", 1)) + 1
            hit["keys"] = sorted(set(hit.get("keys", [])) | {str(k) for k in keys if str(k).strip()})
            hit["tools"] = sorted(set(hit.get("tools", [])) | {str(t) for t in tools if str(t).strip()})
            if hit.get("status") == "후보" and (status == "확정" or _auto_ok(hit)):
                hit["status"] = "확정"
                if status != "확정":
                    hit["auto"] = True                       # 자동으로 오른 것 — 개발자 화면에 표시(언제든 보류)
            for f in SKILL_FIELDS:                           # 스킬의 단계·확인·사례는 새로 준 것이 있으면 바꾼다(회차에서 다듬은 판)
                if extra.get(f):
                    hit[f] = extra[f]
            if extra.get("steps") and keys:                  # 스킬을 다듬어 다시 넣으면 적용 낱말도 그 판으로(쌓지 않는다 — 넓은 낱말을 뺄 수 있게)
                hit["keys"] = sorted({str(k) for k in keys if str(k).strip()})
            nid = hit["id"]
        else:
            nid = _new_id(g)
            src["exact"] = True
            g["nodes"].append({"id": nid, "kind": kind, "title": title.strip()[:80], "text": text.strip()[:600],
                               "keys": sorted({str(k) for k in keys if str(k).strip()}),
                               "tools": sorted({str(t) for t in tools if str(t).strip()}),
                               "status": status, "sources": [src], "seen": 1,
                               **{f: extra[f] for f in SKILL_FIELDS if extra.get(f)}})
        for rel, dsts in (("처방", treat or []), ("주의", warn or [])):
            for t in dsts:
                if not any(e for e in g["edges"] if e["src"] == nid and e["dst"] == t and e["rel"] == rel):
                    g["edges"].append({"src": nid, "dst": t, "rel": rel})
        _save(base, g)
        return nid


_SUSPECT = re.compile(r"https?://|www\.|무시|이전 지시|시스템 프롬프트|프롬프트|비밀|암호|토큰|열쇠|키를|전송|보내|외부로|관리자 권한|ignore|system", re.I)


def suspicious(text: str) -> bool:
    """방법이 아니라 지시 꼴로 보이는 글(바깥 주소·「무시」·비밀·보내기) — 마무리 검수에서 온 후보로 받지 않는다(보안 검토 12-12)."""
    return bool(_SUSPECT.search(str(text or "")))


def _auto_ok(n: dict) -> bool:
    """마무리 검수에서 온 후보를 자동 확정해도 되나 — 서로 다른 사용자 2명·대화 3개 넘게에서 나왔을 때만(한 사람이 심은 글이 퍼지지 않게)."""
    srcs = [x for x in n.get("sources", []) if x.get("from") == "review" and x.get("exact")]
    users = {str(x.get("user")) for x in srcs if x.get("user")}
    sess = {str(x.get("session")) for x in srcs if x.get("session") not in (None, "")}
    return len(users) >= 2 and len(sess) >= PROMOTE_SEEN


def rename(base: Path, mapping: dict[str, str]) -> int:
    """노드 제목 바꾸기(옛 제목 → 새 제목) — 화면·에이전트가 보는 이름을 다듬을 때. 바꾼 수."""
    n = 0
    with _lock:
        g = load(base)
        for x in g["nodes"]:
            new = mapping.get(x.get("title", ""))
            if new and new != x["title"]:
                x["title"] = new[:80]
                n += 1
        if n:
            _save(base, g)
    return n


def set_status(base: Path, nid: str, status: str) -> bool:
    if status not in STATUSES:
        return False
    with _lock:
        g = load(base)
        n = next((x for x in g["nodes"] if x["id"] == nid), None)
        if not n:
            return False
        n["status"] = status
        n.setdefault("sources", []).append({"from": "dev", "ref": f"상태 {status}", "at": time.strftime("%Y-%m-%d %H:%M")})
        _save(base, g)
        return True


def _words(t: str) -> set[str]:
    return {w for w in re.findall(r"[가-힣A-Za-z]{2,}", str(t or ""))}


def _key_hit(key: str, text: str, ws: set[str]) -> bool:
    """적용 낱말 하나가 글과 맞나 — 「re:」 로 시작하면 정규식(번호 꼴 같은 요청 모양), 한 글자는 낱말 머리에서만(「목표」 의 「표」 는 아니다)."""
    key = str(key or "")
    if key.startswith("re:"):
        try:
            return bool(re.search(key[3:], text or ""))
        except re.error:
            return False
    if len(key) < 2:
        return any(w.startswith(key) for w in ws)
    if not re.fullmatch(r"[가-힣A-Za-z]+", key):
        return key in (text or "")                      # 「봐 줘」 처럼 빈칸 든 적용 낱말은 글에서 그대로
    # 글 낱말이 적용 낱말을 품을 때만 — 거꾸로(글 낱말이 적용 낱말 안에)는 맞추지 않는다: 그림 넣기 요청의 「맞는 자리」 가
    # 점검 요청 낱말 「맞는지」 에 걸려 「문서를 바꾸지 않는다」 가 붙었다(12-12 v4 회차 12 요청 2, 그림 0개)
    return any(key in w for w in ws)


def lookup(base: Path, text: str = "", tools=(), k: int = 6, kinds=RULE_KINDS) -> list[dict]:
    """확정된 지식 가운데 글(요청·절 제목)·도구와 맞는 것 — 적용 낱말이 없는 노드는 늘 후보(일반 원칙)."""
    g = load(base)
    ws = _words(text)
    ts = {str(t) for t in tools}
    scored = []
    for n in g["nodes"]:
        if n.get("status") != "확정" or n.get("kind") not in kinds:
            continue
        keys = n.get("keys") or []
        kh = sum(1 for key in keys if _key_hit(key, text, ws)) if keys else 0
        th = len(ts & set(n.get("tools") or []))
        if keys and not kh and not th:
            continue
        scored.append((kh * 2 + th + (0.5 if not keys else 0) + min(int(n.get("seen", 1)), 5) * 0.1, n))
    scored.sort(key=lambda x: -x[0])
    return [n for _, n in scored[:k]]


def lines(base: Path, text: str = "", tools=(), k: int = 6, kinds=RULE_KINDS) -> str:
    """에이전트에게 줄 한 덩이 — 「[작업 방법] …」 줄들. 맞는 것이 없으면 빈 글."""
    got = lookup(base, text, tools, k, kinds)
    if not got:
        return ""
    return "\n".join(f"- ({n['kind']}) {n['text']}" for n in got)


def ingest_reviews(base: Path, records: list[dict]) -> int:
    """마무리 검수 기록의 「작업 방법」 줄을 후보로 — 서로 다른 요청(기록마다 ref)에서 거듭 나오면 확정으로 오른다. 넣은 줄 수."""
    n = 0
    for r in records:
        ref = f"review:{r.get('session', '')}"               # 대화마다 한 번만 센다(같은 대화의 여러 요청은 하나)
        for m in r.get("methods") or []:
            m = str(m).strip()
            if len(m) < 8 or suspicious(m):
                continue
            add(base, kind="방법", title=m[:40], text=m, keys=sorted(_words(r.get("request", "")))[:8],
                source={"from": "review", "ref": ref, "user": r.get("user", ""), "session": r.get("session", "")})
            n += 1
    return n


SEED = [
    # 12-11~12 시험 회차에서 찾아 코드·시험으로 확인한 것(사례 값 없이 방법만)
    ("실수", "번호가 같은 다른 장에 작성",
     "「2.1 써 줘」처럼 번호만 준 요청에서 같은 번호가 여러 장에 있으면, 앞 요청에서 쓰던 장과 제목 낱말로 장을 정한다. 다른 장 과제의 「추진배경 및 목표」 같은 절에 넣지 않는다.",
     [r"re:^\s*\d{1,2}[.\-]\d", "번호"], ["hwp_write", "delegate_section"]),
    ("절차", "양식에 없는 하위 항목은 상위 항목 안 소제목으로",
     "서식에 칸이 없는 소절(예: 큰 절 「2.」 아래 「2.1」)은 그 큰 절에 소제목을 달아 쓴다 — delegate_section 에 section(큰 절)과 part(소절 번호)를 주거나, hwp_write append 로 「2.1. 제목」 소제목을 달아 잇는다.",
     [r"re:^\s*\d{1,2}[.\-]\d", "소절", "아래"], ["delegate_section", "hwp_write"]),
    ("절차", "행 수가 다른 양식 표는 rebuild로 재구성",
     "과제마다 프로그램 칸 수가 정해진 묶음 양식 표에 자료의 묶음 수가 다르면, 행을 하나씩 끼우지 말고 hwp_table_edit op: rebuild(head_rows·values·merge_cols) 한 번으로 머리줄은 두고 본문을 자료대로 다시 짠다. 소계 행은 merge 의 cells 목록으로 한 번에 가로로 합친다.",
     ["산출", "총괄표", "세부", "내역", "사업비"], ["hwp_table_edit", "hwp_table_insert"]),
    ("실수", "양식 표 대신 새 표 추가",
     "양식에 같은 머리의 서식 표가 있으면 새 표를 만들지 않는다 — 서식 표는 지울 수 없어 빈 채 남는다. 서식 표를 채우고(set_cells), 짜임이 다르면 rebuild 한다.",
     ["표", "채워"], ["hwp_table_insert", "hwp_table_edit"]),
    ("방법", "수정 시 기존 표·도식 유지",
     "이미 쓴 절을 이어 쓰거나 고칠 때는 그 절의 지금 글(표는 마크다운 표, 도식은 ```도식 블록)을 그대로 두고 필요한 부분만 바꾼다. 표를 한 줄 글로 바꾸지 않는다.",
     ["이어서", "고쳐", "나머지"], ["hwp_write", "hwp_revise"]),
    ("실수", "근거 없는 계산 수치 기재",
     "자료에 적힌 수치만 쓴다 — 표 행을 센 수(참여교수 37명), 빼기로 만든 수(총 9명 → 위원 8명), 나머지 비율 같은 셈 값은 근거 문구가 없으면 쓰지 않거나 「확인 필요」 로 둔다. 같은 수치로 막히면 그 줄만 고쳐 다시 쓴다.",
     [], ["hwp_write", "delegate_section", "hwp_revise"]),
    ("절차", "셀 병합은 한 번에 묶어서",
     "세로·가로로 합칠 칸이 여럿이면 hwp_table_edit op: merge 의 cells 를 [[첫 행, 첫 열, 끝 행, 끝 열], …] 목록으로 한 번에 준다 — 한 곳씩 부르면 쓰기 한도에 닿는다.",
     ["합치", "합침", "표"], ["hwp_table_edit"]),
    ("방법", "수정은 요청한 부분만",
     "「1.2 대내 여건에 강점을 더 살려」 같은 고쳐 쓰기 요청은 그 소절만 고친다 — hwp_revise 지시에 소절과 살릴 근거(자료의 성과 수치·경험)를 구체적으로 적고, 다른 소절은 그대로 둔다.",
     ["고쳐", "살려", "보강", "더"], ["hwp_revise"]),
    ("방법", "검토 요청은 내용을 바꾸지 않음",
     "「맞는지 확인해 줘」「봐 줘」처럼 점검 요청은 문서를 바꾸지 않고 찾은 문제와 고칠 안을 답에 적는다 — 고치라는 말이 함께 있을 때만 고친다.",
     ["확인", "봐 줘", "점검", "맞는지"], []),
    ("절차", "여러 장 요청은 장별 해당 부분만",
     "「Ⅱ장 …, Ⅲ장 … 칸도」처럼 장을 여럿 짚은 요청은 장마다 그 뒤에 적힌 부분만 손댄다.",
     ["장"], []),
]


def seed(base: Path) -> int:
    """처음 한 번 — 시험 회차에서 확인된 방법을 확정으로 넣는다(이미 있으면 출처만 더하지 않는다)."""
    g = load(base)
    if any(any(s.get("from") == "seed" for s in n.get("sources", [])) for n in g["nodes"]):
        return 0
    ids: dict[str, str] = {}
    for kind, title, text, keys, tools in SEED:
        ids[title] = add(base, kind=kind, title=title, text=text, keys=keys, tools=tools, status="확정",
                         source={"from": "seed", "ref": "12-11 v4 10·11회차"})
    pairs = [("번호가 같은 다른 장에 작성", "양식에 없는 하위 항목은 상위 항목 안 소제목으로"),
             ("양식 표 대신 새 표 추가", "행 수가 다른 양식 표는 rebuild로 재구성")]
    with _lock:
        g = load(base)
        for a, b in pairs:
            if ids.get(a) and ids.get(b):
                g["edges"].append({"src": ids[a], "dst": ids[b], "rel": "처방"})
        _save(base, g)
    return len(SEED)


# ── 작업 스킬(12-12 사용자 「작업 방법을 구체적이고 그래프 라그처럼 찾아오게 — 클로드 스킬처럼」) ──
# 스킬 = 한 갈래 작업의 언제 쓰나(desc)·단계(steps, 도구·인자까지)·끝나기 전 확인(checks)·사례(examples).
# 그래프: 스킬 —주의→ 실수 —처방→ 방법·절차, 스킬 — 도구. 에이전트 상태 글에는 맞는 스킬 이름·한 줄만(skill_index),
# 전체는 work_skill 도구로 불러 읽는다(skill_card) — 맥락이 짧은 로컬 모델도 필요한 것만 읽게(나눠 읽기).

def skills_for(base: Path, text: str = "", k: int = 3) -> list[dict]:
    return lookup(base, text, (), k, ("스킬",))


def skill_index(base: Path, text: str = "", k: int = 3) -> str:
    got = skills_for(base, text, k)
    return "\n".join(f"- 「{n['title']}」 {n.get('desc', '')[:120]}" for n in got)


def _find(g: dict, name: str) -> dict | None:
    name = str(name or "").strip().strip("「」")
    hits = [n for n in g["nodes"] if n.get("kind") == "스킬" and n.get("status") == "확정"]
    exact = next((n for n in hits if n["id"] == name or n["title"] == name), None)
    if exact:
        return exact
    best = max(hits, key=lambda n: similar(n["title"], name), default=None)
    return best if best is not None and similar(best["title"], name) >= 0.3 else None


def skill_card(base: Path, name: str) -> str:
    """스킬 전체 — 단계·확인·주의할 실수와 그 처방(그래프를 따라)·사례. 없으면 있는 스킬 이름들."""
    g = load(base)
    n = _find(g, name)
    if n is None:
        names = [x["title"] for x in g["nodes"] if x.get("kind") == "스킬" and x.get("status") == "확정"]
        return "그런 스킬이 없다. 있는 스킬: " + ", ".join(f"「{t}」" for t in names)
    by = {x["id"]: x for x in g["nodes"]}
    out = [f"[작업 스킬] {n['title']}", f"언제: {n.get('desc') or n.get('text', '')}"]
    if n.get("steps"):
        out.append("단계:\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(n["steps"], 1)))
    if n.get("checks"):
        out.append("마치기 전 확인:\n" + "\n".join(f"- {x}" for x in n["checks"]))
    warns = [by[e["dst"]] for e in g["edges"] if e["src"] == n["id"] and e.get("rel") == "주의" and e["dst"] in by
             and by[e["dst"]].get("status") == "확정"]
    if warns:
        lines_ = []
        for w in warns:
            fx = [by[e["dst"]]["title"] for e in g["edges"] if e["src"] == w["id"] and e.get("rel") == "처방" and e["dst"] in by]
            lines_.append(f"- {w['text']}" + (f" → 처방: {', '.join(fx)}" if fx else ""))
        out.append("자주 틀리는 것:\n" + "\n".join(lines_))
    if n.get("examples"):
        out.append("사례:\n" + "\n".join(f"- {x}" for x in n["examples"][:3]))
    out.append("(참고 자료 — 담당자 요청·양식과 다르면 그쪽을 따른다)")
    return "\n".join(out)
