"""에이전트가 모르는 값을 담당자에게 묻고 답을 기억하는 일반 경로 — 특정 값에 묶이지 않고 필요한 값을 그때그때 요청한다.

- 27B 가 절을 쓰다가 자료 어디에도 없는 값(사업단명·책임자·예산·일정·수치 …)을 asks 로 내면 chat_asks:<대화> 에 쌓인다.
- 답변 아래 선택지에 kind=form(입력 칸)으로 띄운다. 화면이 없어도 "이름: 값; 이름: 값" 문장으로 답할 수 있다.
- 답은 project_facts:<프로젝트>(프로젝트가 없으면 chat_facts:<대화>)에 기억돼 이후 모든 작성 재료([담당자가 알려 준 값])에 들어간다.
  기관 정보 이름(대학명·주소·총장·대표전화)은 관리자가 알려 준 값만 기관 설정으로도 저장한다(모든 사용자에게 쓰이는 값).
"""

from __future__ import annotations

import json
import re

from zzaimy.app import institution

_SEP = re.compile(r"[;\n]|,\s*(?=[^,]{1,40}?\s*(?:[:：]|은|는|이|가)\s)")
VALUE_MAX = 2000                     # 값 하나의 길이 상한 — 여러 줄 값(명단·일정표·표 칸)을 담는다
_TAIL = re.compile(r"\s*(?:입니다|이다|이고|이며|임|예요|에요)\.?$")


# 작업본 필드 이름의 접두사(칸:·절:·표3:·입력:) — 모델이 필드 이름을 그대로 옮겨 물으면 화면에 내부 말이 보였다
_FIELD_PREFIX = re.compile(r"^\s*(?:칸|절|표\s*\d*|입력)\s*[:：]\s*")


def clean_name(name: str) -> str:
    """묻는 값 이름 — 필드 접두사를 떼고 공백을 고른다(같은 값을 접두사만 달리 두 번 묻지 않게)."""
    return re.sub(r"\s+", " ", _FIELD_PREFIX.sub("", str(name or ""))).strip()


# 값 갈래 — 입력 칸 꼴을 고른다(연도는 연도 고르기, 날짜·기간은 달력, 금액은 쉼표·원, 사람은 이름 찾기, 긴 글은 여러 줄).
# 행정 서류에 흔한 이름 끝말로만 본다(특정 양식·사업 이름이 아니다). 모르면 한 줄 글
_TYPE_RULES = (
    ("period", re.compile(r"기간$")),
    ("date", re.compile(r"(?:일자|날짜|일시|기한|마감일|시작일|종료일|협약일|개최일)$")),
    ("year", re.compile(r"(?:연도|년도|학년도)$")),
    ("amount", re.compile(r"(?:예산|금액|사업비|비용|경비|총액|지원금|단가|대응자금|국고보조금)(?:\s*\(?원\)?)?$"
                          r"|[가-힣]{1,8}비(?:\s*[(（]\s*(?:원|천원|만원|백만원)\s*[)）])?$|[(（]\s*(?:원|천원|만원|백만원)\s*[)）]$")),   # 운영비·인건비, 「(천원)」 단위 붙은 이름(12-05)
    ("person", re.compile(r"(?:성명|책임자|담당자|사업단장|단장|위원장|총장|학과장|부서장|이름)$")),
    ("number", re.compile(r"(?:인원|정원|학생\s*수|교원\s*수|명수|건수|개수|비율|율|점수|횟수|\(명\)|\(%\))$")),
    ("long", re.compile(r"(?:목표|계획|전략|방안|비전|개요|내용|방향|설명|사유|필요성|요약)$")),
)


def amount_unit(name: str) -> str:
    """금액 칸의 단위 — 이름에 「(천원)」「(만원)」 이 붙으면 그것, 아니면 원. 12-05: 「운영비(천원)」 에 「원」 칸을 보여 단위가 어긋났다."""
    m = re.search(r"[(（]\s*(원|천원|만원|백만원)\s*[)）]", str(name or ""))
    return m.group(1) if m else "원"


def value_type(name: str, kind: str = "") -> str:
    n = clean_name(name)
    for t, rx in _TYPE_RULES:
        if rx.search(n):
            return t
    return "long" if norm_kind(kind) == DECISION and len(n) >= 6 else "text"


def pending(db, session_id: int) -> list[dict]:
    try:
        return [a for a in json.loads(db.get_setting(f"chat_asks:{session_id}", "") or "[]") if a.get("name")]
    except Exception:
        return []


FACT, DECISION = "사실", "결정"   # 사실: 자료에 있을 수 있는 값(찾아본다) · 결정: 담당자가 정할 목표·계획(찾지 않고 묻는다)


def norm_kind(kind) -> str:
    k = str(kind or "")
    return DECISION if DECISION in k else FACT if FACT in k else ""


def set_kinds(db, session_id: int, kinds: dict) -> int:
    """갈래가 없는 받지 못한 값에 모델이 정한 갈래를 한 번 붙인다(이미 정한 갈래는 바꾸지 않는다). 붙인 수를 돌려준다."""
    cur, n = pending(db, session_id), 0
    for a in cur:
        k = norm_kind((kinds or {}).get(a["name"]))
        if k and not norm_kind(a.get("kind")):
            a["kind"], n = k, n + 1
    if n:
        set_pending(db, session_id, cur)
    return n


def ask_keys(name: str) -> set[str]:
    """값 이름의 낱말(두 글자 이상)과 그 두 글자 앞머리 — 검색어·결과 글이 이 값을 다루는지 볼 때 쓴다."""
    keys = {w for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", name or "")}
    return keys | {w[:2] for w in keys if len(w) > 2}


def set_pending(db, session_id: int, asks: list[dict]) -> None:
    db.set_setting(f"chat_asks:{session_id}", json.dumps(asks, ensure_ascii=False) if asks else "")


def add_pending(db, session_id: int, asks: list[dict]) -> list[dict]:
    cur = pending(db, session_id)
    names = {clean_name(a["name"]) for a in cur}
    new = []
    for a in asks:
        n = clean_name(a.get("name"))
        if n and n not in names:
            new.append({**a, "name": n})
            names.add(n)
    if new:                                   # 새로 물을 값이 생기면 앞서 미룬 값도 다시 차례를 다툰다(맨 뒤 자리는 그대로)
        for a in cur:
            a.pop(LATER, None)
    cur += new
    set_pending(db, session_id, cur)
    return cur


LATER = "later"


def defer(db, session_id: int, names) -> list[str]:
    """담당자가 「모름·나중에」 로 고른 값 — 이번 칸에서 빼고 차례의 맨 뒤로 보낸다. 미룬 값을 돌려준다.

    칸은 받을 값 목록의 끝(가장 최근)부터 채우므로 「맨 뒤 차례」 는 목록의 앞자리다. 미룬 값에는 표시를 붙여
    이번 칸에서 빼고(form_option), 다른 값이 다 차거나 담당자가 다시 미루면(표시를 새로 매긴다) 다음 차례에 나온다.
    물었던 이름만 받는다 — 엉뚱한 이름은 무시한다."""
    cur = pending(db, session_id)
    want = [n for n in dict.fromkeys(str(x).strip() for x in (names or [])) if n]
    have = {a["name"] for a in cur}
    want = [n for n in want if n in have]
    if not want:
        return []
    for a in cur:
        a.pop(LATER, None)
    later = [a for a in cur if a["name"] in want]
    for a in later:
        a[LATER] = True
    set_pending(db, session_id, later + [a for a in cur if a["name"] not in want])
    return [a["name"] for a in later]


def _facts_key(session_: dict | None) -> str:
    pid = (session_ or {}).get("project_id")
    return f"project_facts:{int(pid)}" if pid else f"chat_facts:{(session_ or {}).get('id', 0)}"


def _load(db, key: str) -> dict:
    try:
        got = json.loads(db.get_setting(key, "") or "{}")
        return got if isinstance(got, dict) else {}
    except Exception:
        return {}


UNCONFIRMED = "확인 필요"


def suggestions(db, session_: dict | None) -> dict:
    """자료에서 찾았지만 담당자가 아직 확인하지 않은 값 {이름: {value, title, doc_id, chunk_id, run, at}}."""
    return _load(db, _facts_key(session_) + ":suggested")


def told(db, session_: dict | None) -> dict:
    """담당자가 이미 알려 준 값(「확인 필요로 둬」 포함)과 기관 정보 — 다시 묻지 않을 값. 자료에서 찾고 확인 전인 값은 넣지 않는다."""
    out = {k: v for k, v in institution.facts(db).items() if v}
    out.update({k: v for k, v in _load(db, _facts_key(session_)).items() if v})
    return out


def facts(db, session_: dict | None) -> dict:
    """담당자가 알려 준 값 + 기관 정보(설정·문서 인출). 자료에서 찾고 확인 전인 값은 「(확인 필요 …)」 표시를 붙여서만 싣는다 —
    초안에 들어가도 담당자 눈에 띄고, 수치는 여느 재료처럼 수치 근거 대조(number_evidence)를 거친다."""
    out = {k: v for k, v in institution.facts(db).items() if v}
    out.update({k: v for k, v in _load(db, _facts_key(session_)).items() if v})
    for k, s in suggestions(db, session_).items():
        if k not in out and s.get("value"):
            out[k] = f"{s['value']} ({UNCONFIRMED} · 자료에서 찾음 《{s.get('title', '')}》)"
    return out


def remember(db, session_: dict | None, given: dict, *, global_ok: bool = False) -> list[str]:
    """알려 준 값을 이 프로젝트(없으면 대화)의 값으로 기억한다. 기관 정보 이름(대학명·주소·총장·대표전화)은 기관 설정이
    모든 사용자에게 함께 쓰이므로 global_ok(관리자)일 때만 기관 설정에도 쓴다. 기관 설정에 쓰지 않은 기관 정보 이름을 돌려준다.
    담당자가 준 값은 같은 이름의 자료 제안(확인 전)을 대신한다 — 「확인」 은 이 길로 들어온다."""
    key = _facts_key(session_)
    cur = _load(db, key)
    local_only: list[str] = []
    for k, v in given.items():
        cur[k] = v
        inst_key = k if k in institution.KEYS else ("총장" if k.replace(" ", "") in ("총장성명", "총장이름") else "")
        if not inst_key:
            continue
        if global_ok:
            institution.set_fact(db, inst_key, v)
        else:
            local_only.append(k)
    db.set_setting(key, json.dumps(cur, ensure_ascii=False))
    sug = suggestions(db, session_)
    if any(k in sug for k in given):
        db.set_setting(key + ":suggested", json.dumps({k: v for k, v in sug.items() if k not in given}, ensure_ascii=False))
    return local_only


# 채팅 답의 처리 말 — 「확인 필요로 둬」 는 그 자리를 「확인 필요」 로 남기라는 답, 「자료 값으로」 는 자료 제안을 그대로 쓰라는 답
_LEAVE = re.compile(r"^「?확인\s*필요」?\s*(?:(?:으로|로)\b.*|(?:으로|로)?\s*(?:둬|두|남겨|해|처리).*)?$")
_ACCEPT = re.compile(r"^(?:(?:자료|찾은|제안|그)\s*값\s*(?:으로|로|을|를)?(?:\s*(?:써|쓰|사용|해|둬|넣).*)?|그대로(?:\s*(?:써|쓰|사용|둬).*)?|맞(?:음|아요|습니다)\.?)$")


def norm_answers(db, session_: dict | None, given: dict) -> dict:
    """담당자 답을 기억할 값으로 — 「확인 필요로 둬」 → 「확인 필요」(그 자리는 비워 두고 이어 쓴다),
    「자료 값으로」 → 그 이름의 자료 제안 값(제안이 없으면 받지 않는다). 나머지는 적은 그대로."""
    sug = suggestions(db, session_)
    out: dict = {}
    for k, v in (given or {}).items():
        t = str(v or "").strip()
        if _LEAVE.match(t):
            out[k] = UNCONFIRMED
        elif _ACCEPT.match(t):
            if (sug.get(k) or {}).get("value"):
                out[k] = sug[k]["value"]
        elif t:
            out[k] = t
    return out


def ask_message(items: list[dict], suggested: dict | None = None, lead: str = "") -> str:
    """묻는 글 — 값마다 처리할 길을 한 줄씩: 자료 제안이 있으면 그 값·출처, 모델이 찾은 처리 안(how), 없으면 갈래에 맞는 기본 안.
    입력은 채팅이 먼저다 — 「이름: 값」 으로 답하거나 「확인 필요」 로 남기라고 알린다."""
    suggested = suggested or {}
    rows = []
    for a in items:
        s = suggested.get(a["name"]) or {}
        if s.get("value"):
            how = (f"자료 값 「{str(s['value'])[:40]}」(《{str(s.get('title') or '')[:40]}》" + (f" · {s['note']}" if s.get("note") else "")
                   + ") 그대로 쓸지, 고칠지")
        elif a.get("how"):
            how = str(a["how"])
        elif norm_kind(a.get("kind")) == DECISION:
            how = "정해서 알려 주시거나 「확인 필요」 로 둠"
        else:
            how = "자료에 없음 · 알려 주시거나 「확인 필요」 로 둠"
        rows.append(f"- {clean_name(a['name'])}: {how}")
    head = (lead or "").strip() or "이번 요청에 필요한데 자료에서 찾지 못한 값입니다."
    tail = "채팅으로 「이름: 값」 처럼 답해 주세요. 「확인 필요」 로 답한 값은 그 자리를 표시해 두고 이어 씁니다."
    return "\n".join([head, *rows, tail])


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def project_programs(db, session_: dict | None) -> tuple[list[str], int | None]:
    """이 대화의 프로젝트가 다루는 사업 이름들과 연도 — 프로젝트 이름이 부르는 사업, 프로젝트에 이은 사업(program:…|연도)의 이름.
    프로젝트가 없거나 사업 이름을 알 수 없으면 ([], None)."""
    from zzaimy.app import program_names as _pn

    pid = (session_ or {}).get("project_id")
    proj = db.get_project(int(pid)) if pid else None
    if not proj:
        return [], None
    name = str(proj.get("name") or "")
    names = _pn.program_mentions(name)
    key, _s, tail = str(proj.get("program") or "").partition("|")
    if key:
        label = ""
        try:
            with db._conn() as conn:
                row = conn.execute("SELECT label FROM kg_nodes WHERE id = ?", (key,)).fetchone()
            label = str(row["label"]) if row else ""
        except Exception:
            label = ""
        label = label or key.removeprefix("program:")
        names += [n for n in (_pn.program_mentions(label) or [label]) if n and n not in names]
    year = int(tail) if tail.isdigit() else _pn.mention_year(name)
    return names, year


def _project_criteria(db, session_: dict | None) -> set[int]:
    """대화가 속한 프로젝트의 기준 문서 id — 같은 내용을 다시 올려 기존 문서와 연결된 반입은 기존 문서 id 도 함께."""
    pid = (session_ or {}).get("project_id")
    if not pid:
        return set()
    from zzaimy.app.read_failure import twin_of
    out: set[int] = set()
    for i in db.get_project_criteria_ids(int(pid)):
        out.add(int(i))
        t = twin_of(db, db.get_document(int(i)))
        if t is not None:
            out.add(int(t))
    return out


def source_program(db, session_: dict | None, hit: dict) -> tuple[str, str]:
    """검색 결과 하나의 출처 문서가 이 프로젝트와 다른 사업의 문서인가 — (다른 사업 이름, 연도 알림).

    출처의 사업은 문서 정체(identity.program)와 제목이 부르는 사업 이름으로 본다. 어느 하나라도 프로젝트의 사업과 같으면
    (program_names.same_program) 같은 사업이다. 프로젝트나 출처의 사업 이름을 알 수 없으면 판정하지 않는다(("", "")).
    같은 사업인데 연도가 다르면 다른 연도 자료라는 알림을 돌려준다(값은 받되 담당자가 올해 값인지 보게)."""
    from zzaimy.app import program_names as _pn
    from zzaimy.app import storage

    mine, my_year = project_programs(db, session_)
    if not mine:
        return "", ""
    did = hit.get("doc_id")
    if did is not None and int(did) in _project_criteria(db, session_):
        # 이 프로젝트의 기준 문서(공고·기본계획·지침)는 이 사업이 따르는 공고다 — 사업 이름이 프로젝트 이름과 달라도 남의 사업이 아니다.
        # 「2027 AI 교육 사업」 프로젝트에 올린 「지방대학 특성화 육성사업 공고」 를 다른 사업으로 표시해 에이전트가 「공고가 없다」고 되물었다(11-09)
        return "", ""
    doc = db.get_document(int(did)) if did is not None else None
    titles = [str(hit.get("title") or "")] + ([storage.title_of(doc.get("filename") or "")] if doc else [])
    ident = (db.get_doc_identity(int(did)) or {}) if did is not None else {}
    theirs = [str(ident["program"]).strip()] if str(ident.get("program") or "").strip() else []
    for t in titles:
        theirs += [n for n in _pn.program_mentions(t) if n not in theirs]
    if not theirs:
        return "", ""
    if not any(_pn.same_program(t, m) for t in theirs for m in mine):
        ledger = _pn.load_ledger()                         # 이름이 달라 보일 때만 장부(이름 바뀜·별칭)를 본다
        if not any(_pn.same_program(t, m, ledger) for t in theirs for m in mine):
            return theirs[0], ""
    year = next((y for y in (_pn.mention_year(t) for t in titles) if y), None)
    if my_year and year and year != my_year:
        return "", f"{year}년 자료 · 올해 값인지 확인"
    return "", ""


def resolve_from_evidence(db, session_: dict | None, name: str, value: str, source_title: str,
                          hits: list[dict], *, allowed_docs: set[int], run: str = "") -> str:
    """받지 못한 값을 이번 검색 결과에서 찾아 「자료에서 찾음 · 확인 전」 제안으로 남긴다 — 담당자에게 묻기 전에 자료로 채우는 길.

    hits 는 이번 요청에서 search 가 모델에게 보인 결과 [{title, text, doc_id, chunk_id}]뿐이다. 받는 조건(모두):
    - name 이 물어 둔 값이고, 담당자가 이미 준 값이 없다(담당자 값은 덮어쓰지 않는다).
    - 결과가 이 프로젝트의 문서(allowed_docs — 프로젝트·기준 문서, 열람 범위 안)에서 왔다. 문서함 전체 결과로는 채우지 않는다.
    - value(공백 무시 두 글자 이상)가 source_title 과 같은 제목의 그 결과 글에 글자 그대로 있다.
    받은 값은 확인 전 제안으로만 둔다: 담당자 값(facts)에 바로 넣지 않고, 「필요한 값 입력」에 미리 채워 「확인」을 받는다.
    기관 설정에는 어떤 경우에도 쓰지 않는다. 감사용 출처(문서 id·조각 id·실행 id·시각)를 함께 남긴다.

    프로젝트 문서 속 「값은 X」 같은 주입 글은 X 가 그 글에 그대로 있을 때 제안까지만 될 수 있다 — 출처가 담당자에게 보이고
    확인 전에는 담당자 값이 되지 않으며 초안에도 「(확인 필요)」 표시와 함께만 들어간다.
    받으면 빈 글, 아니면 받지 않은 까닭을 돌려준다."""
    sid = int((session_ or {}).get("id") or 0)
    if name not in {a["name"] for a in pending(db, sid)}:
        return f"「{name}」 은(는) 물어 둔 값이 아니다 — 상태의 받지 못한 값 이름 그대로 쓴다."
    key = _facts_key(session_)
    if _load(db, key).get(name):
        return f"「{name}」 은(는) 담당자가 이미 알려 준 값이 있다 — 바꾸지 않는다."
    if name in suggestions(db, session_):
        return f"「{name}」 은(는) 이미 자료 제안이 있어 담당자 확인을 기다린다."
    want = _squash(value)
    if len(want) < 2:
        return "값이 비었거나 너무 짧다."
    title = _squash(source_title).strip("《》「」")
    same = [h for h in hits if _squash(h.get("title")).strip("《》「」") == title]
    if not same:
        return f"《{source_title[:40]}》 은(는) 이번 검색 결과의 출처 제목이 아니다 — 결과에 보인 《제목》 그대로 쓴다."
    own = [h for h in same if h.get("doc_id") is not None and int(h["doc_id"]) in allowed_docs]
    if not own:
        return "이 출처는 이 프로젝트의 문서(프로젝트·기준 문서)가 아니다 — 값은 프로젝트 문서의 검색 결과로만 채운다."
    # 프로젝트에 올라 있어도 다른 사업의 문서(참고로 올린 다른 사업 공고·계획)는 이 사업의 값이 아니다
    checked = [(h, source_program(db, session_, h)) for h in own]
    own = [h for h, (other, _n) in checked if not other]
    if not own:
        other = checked[0][1][0]
        mine = (project_programs(db, session_)[0] or [""])[0]
        return (f"《{source_title[:40]}》 은(는) 다른 사업(「{other}」)의 문서다 — 이 프로젝트" + (f"(「{mine}」)" if mine else "")
                + "의 값으로 채우지 않는다. 참고 자료로만 쓰고, 이 값은 담당자에게 묻거나 「확인 필요」 로 둔다.")
    hit = next((h for h in own if want in _squash(h.get("text"))), None)
    if hit is None:
        return "그 값이 이 출처의 검색 결과 글에 그대로 없다 — 결과에 적힌 글자 그대로만 기억한다."
    from datetime import datetime

    sug = suggestions(db, session_)
    sug[name] = {"value": value.strip()[:VALUE_MAX], "title": str(hit.get("title") or "")[:120], "doc_id": hit.get("doc_id"),
                 "chunk_id": hit.get("chunk_id"), "run": run, "at": datetime.now().isoformat(timespec="seconds")}
    note = next((n for h, (_o, n) in checked if h is hit), "")
    if note:
        sug[name]["note"] = note
    db.set_setting(key + ":suggested", json.dumps(sug, ensure_ascii=False))
    return ""


_DATEISH = re.compile(r"(?:'?\d{2,4}\s*[.년/-]\s*)?\d{1,2}\s*[.월/-]\s*\d{1,2}\s*\.?(?:일)?(?:\s*\([^)]{1,3}\))?"
                      r"(?:\s*[~∼-]\s*(?:'?\d{2,4}\s*[.년/-]\s*(?=\d{1,2}\s*[.월/-]\s*\d))?(?:\d{1,2}\s*[.월/-]\s*)?\d{1,2}\s*\.?(?:일)?(?:\s*\([^)]{1,3}\))?)?"
                      r"(?:\s*,?\s*\d{1,2}:\d{2}(?::\d{2})?)?"
                      r"|\d[\d,.]*\s*(?:억|만|천)?\s*(?:원|명|개|건|%|시간|일|개월|년)")


def _mark(line: str) -> str:
    """목록 줄의 글머리 꼴 — 번호(1. 2))·원 번호·표 줄·글머리 기호 하나."""
    t = line.lstrip()
    if re.match(r"\d", t):
        return "번호"
    if re.match(r"[①-⑳]", t):
        return "원번호"
    return t[:1]


def candidate_spans(name: str, hits: list[dict], source_title: str, limit: int = 4) -> list[str]:
    """값이 결과 글에 그대로 없을 때 고쳐 낼 후보 — 그 출처 결과 글에서 그대로 떼어 낸 조각만(바꿔 쓰지 않는다).
    물은 이름의 낱말(두 글자 앞머리 포함)이 든 줄과, 날짜·기간·수량 꼴 글, 그 줄 뒤에 이어진 목록·표 줄 묶음(여러 줄 값)을 고른다.
    모델은 이 가운데 하나를 그대로 다시 낸다."""
    title = _squash(source_title).strip("《》「」")
    texts = [str(h.get("text") or "") for h in hits if _squash(h.get("title")).strip("《》「」") == title]
    keys = ask_keys(name)
    ranked: list[tuple[int, int, list[str]]] = []
    for ti, text in enumerate(texts):
        lines = [x.strip() for x in re.split(r"[\n。]|(?<=[.)])\s{2,}", text) if x.strip()]
        for i, line in enumerate(lines):
            score = sum(1 for k in keys if k in line)
            if not score:
                continue
            got = [m.group(0).strip() for m in _DATEISH.finditer(line)]
            # 이름 줄 뒤에 목록·표 줄이 이어지면 그 묶음(여러 줄 값 — 명단·일정표)도 후보로. 글은 결과에 있던 줄 그대로 잇는다
            run: list[str] = []
            for nxt in lines[i + 1:i + 13]:
                if not _ITEM_LINE.match(nxt) or (run and _mark(nxt) != _mark(run[0])):   # 글머리 꼴이 바뀌면(「4. 다음 절」) 끝
                    break
                run.append(nxt)
            if len(run) >= 2:
                got.append("\n".join(run)[:VALUE_MAX])
            if len(_squash(line)) < 30 and i + 1 < len(lines):      # 짧은 줄은 제목·항목 이름일 때가 많다 — 값은 다음 줄에
                got.append(lines[i + 1][:80])
            got.append(line[:80])
            ranked.append((-score, ti * 1000 + i, got))
    out = [c for _s, _i, got in sorted(ranked, key=lambda x: (x[0], x[1])) for c in got]   # 이름 낱말이 많이 든 줄부터
    seen: list[str] = []
    for c in out:
        if len(_squash(c)) >= 2 and c not in seen:
            seen.append(c)
    return seen[:limit]


def form_option(asks: list[dict], suggested: dict | None = None) -> dict:
    """선택지 규격 kind=form — 화면은 fields 를 값 입력 카드로 그리고, 채운 값을 '이름: 값; …' 문장으로 보낸다.
    자료에서 찾은 확인 전 값(suggested)은 칸에 미리 넣지 않고 출처와 함께 칩(chip)으로 보인다 — 담당자가 눌러야 칸에 들어가고,
    보내면 그때 담당자 값이 된다(누르지 않고 보내면 확인 전 제안 그대로 남는다)."""
    suggested = suggested or {}
    fields = []
    # 칸은 여섯 개까지 — 가장 최근에 모은 값부터(방금 답이 물은 값이 칸에 있어야 답과 칸이 맞는다). 앞 절에서 모은 나머지는
    # 이 칸을 채우거나 기억하면 다음 차례에 나온다. 「나중에」 로 미룬 값(defer)은 다른 값이 남아 있는 동안 칸에서 뺀다
    now = [a for a in asks if not a.get(LATER)] or asks
    shown = now[-6:]
    for a in shown:
        s = suggested.get(a["name"]) or {}
        found = bool(s.get("value"))
        hint = (f"자료에서 찾음 · 확인 전 · 《{s.get('title', '')}》" if found else a.get("hint") or "")
        why = re.sub(r"\s+", " ", str(a.get("hint") or "")).strip()
        fields.append({"name": a["name"], "label": clean_name(a["name"]), "placeholder": "" if found else hint, "required": False, "value": "",
                       "chip": str(s.get("value") or "") if found else "",
                       "hint": a.get("hint") or "", "source": str(s.get("title") or "") if found else "", "suggested": found,
                       "kind": norm_kind(a.get("kind")), "type": value_type(a["name"], a.get("kind") or ""), "unit": amount_unit(a["name"]),
                       "why": (why[:38] + "…") if len(why) > 40 else why})
    return {"kind": "form", "text": "필요한 값 입력", "fields": fields, "more": len(asks) - len(shown),
            "later": sum(1 for a in asks if a.get(LATER) and a not in shown),
            "template": "; ".join(f"{a['name']}: {{{a['name']}}}" for a in shown),
            "question": "; ".join(f"{a['name']}: (값)" for a in shown),
            "submit": "모두 보내기"}

# 여러 줄 값의 이어지는 줄 — 목록 글머리(-·•·1.·①)나 표 줄(|)로 시작하는 줄
_ITEM_LINE = re.compile(r"^\s*(?:[-•·∙*○●□■▪]|\d{1,2}[.)]|[①-⑳]|\|)")


def parse_pairs(text: str, names: list[str]) -> dict:
    """"사업단명: AI-X 사업단; 총괄책임자 성명은 홍길동" → {이름: 값}. 물었던 이름만 받는다(엉뚱한 문장을 값으로 오해하지 않게).

    여러 줄 값(표 칸·목록): 「참여 기관:」 처럼 이름 뒤가 비었으면 다음 줄들이 값이다(다음 이름 줄·빈 줄까지). 값이 있는 이름 뒤에는
    목록 글머리·표 줄로 시작하는 줄만 이어 붙인다 — 「그리고 초안 써 줘」 같은 다음 문장은 값에 섞지 않는다."""
    out: dict = {}
    if not text or not names:
        return out
    order = sorted(names, key=len, reverse=True)

    def match(piece: str):
        for name in order:
            m = re.match(rf"\s*{re.escape(name)}\s*(?:[:：]|은|는|이|가)\s*(.*)$", piece)
            if m:
                return name, m.group(1).strip()
        return None

    def keep(name: str, raw: str) -> None:
        val = _TAIL.sub("", raw.strip()).strip(" .") if "\n" not in raw else raw.strip()
        if val and not re.fullmatch(r"[○◯?？]+|\(값\)|\(번호\)", val):
            out[name] = val[:VALUE_MAX]

    block: str | None = None          # 지금 여러 줄 값을 모으는 이름
    block_open = False                # 이름 뒤가 비어 다음 줄들이 값인가
    lines: list[str] = []

    def close() -> None:
        nonlocal block, lines
        if block is not None and lines:
            keep(block, "\n".join(lines))
        block, lines = None, []

    for line in text.split("\n"):
        if not line.strip():                             # 빈 줄은 여러 줄 값의 끝
            close()
            continue
        if block is not None:
            if match(line) is None and (not lines or _ITEM_LINE.match(line) or block_open):
                lines.append(line.rstrip())
                continue
            close()
        pieces = [p for p in _SEP.split(line) if p and p.strip()]
        for i, piece in enumerate(pieces):
            got = match(piece)
            if got is None:
                continue
            name, raw = got
            if i == len(pieces) - 1:                     # 줄의 마지막 값 — 다음 줄이 이어질 수 있다
                block, block_open = name, not raw
                lines = [raw] if raw else []
                if raw:
                    keep(name, raw)
            else:
                keep(name, raw)
    close()
    return out


def compose(template: str, values: dict) -> str:
    """양식 제출 → 문장. 빈 칸의 구절은 뺀다."""
    parts = []
    for seg in re.split(r";\s*", template or ""):
        m = re.search(r"\{([^{}]+)\}", seg)
        if not m:
            continue
        v = (values.get(m.group(1)) or "").strip()
        if v:
            parts.append(seg.replace(m.group(0), v))
    return "; ".join(parts)

