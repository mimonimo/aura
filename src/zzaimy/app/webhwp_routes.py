"""웹 한글 기안기 화면·프록시 — 부서 문서함(/hwp), 기안기로 열기(/webhwpctrl/aura-edit?id=), 저장, 편집기 고르기, 기안기 서버 프록시(/webhwpctrl/).

기안기 서버(Tomcat)는 127.0.0.1 에만 열려 있다. 브라우저는 플랫폼 주소의 /webhwpctrl/ 로 들어오고 이 프록시가 그대로 넘긴다 —
로그인 검사는 앱의 인증 단계가 먼저 한다(학생은 허용 목록 밖이라 저절로 막힌다). 규칙·저장 자리는 app/webhwp.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from urllib.parse import quote as _q

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from zzaimy.app import access_policy as _ap
from zzaimy.app import project_access as _pa
from zzaimy.app import webhwp

router = APIRouter()
_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding",
        "upgrade", "host", "content-length", "content-encoding", "cookie"}
MAX_BYTES = 100 * 1024 * 1024


async def _body(request: Request, limit: int | None = None) -> bytes:
    """본문을 한도까지만 읽는다 — 큰 본문을 다 받아 놓고 재지 않게(Content-Length 를 먼저 보고, 흘려 받으며 센다)."""
    limit = MAX_BYTES if limit is None else limit
    try:
        if int(request.headers.get("content-length") or 0) > limit:
            raise HTTPException(413, "파일이 너무 큽니다")
    except ValueError:
        raise HTTPException(400, "Content-Length 가 올바르지 않습니다")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise HTTPException(413, "파일이 너무 큽니다")
    return bytes(buf)


def _base(request: Request) -> Path:
    return Path(request.app.state.data_dir)


MINE = "~"          # 「내 폴더」 뿌리 이름의 앞 글자 — 부서 이름은 이 글자로 시작하지 않아 부서 디렉터리와 겹치지 않는다


def _mine(request: Request) -> str:
    """이 사람의 「내 폴더」 뿌리 키(부서 디렉터리 자리에 「~아이디」). 처음 열 때 저절로 생긴다."""
    from zzaimy.app import storage
    user = getattr(request.state, "user", "") or ""
    return storage.safe_name(MINE + user) if user else ""


def _depts(request: Request) -> list[str]:
    """이 사람이 쓰는 부서 디렉터리 + 자기 「내 폴더」. 관리자는 남의 「내 폴더」 도 열 수 있다(왼쪽 목록에는 안 보인다).
    공동 편집 시연 계정으로 판정한 요청(ADR-0071)은 시연 폴더 하나만 — 공통 양식·부서 문서·자기 내 폴더도 열지 못한다."""
    from zzaimy.app.user_admin import known_depts
    if getattr(request.state, "demo", ""):
        from zzaimy.app.webhwp_demo import ROOT
        return [ROOT]
    got = getattr(request.state, "_hwp_depts", None)
    if got is not None:
        return list(got)                  # 한 요청에서 한 번 — 파일마다 권한(_access)을 볼 때 부르며 관리자는 매번 설정 표를 훑어 문서함이 24~41초(12-10)
    out = _depts_build(request, known_depts)
    request.state._hwp_depts = tuple(out)
    return out


def _depts_build(request: Request, known_depts) -> list[str]:
    st = request.app.state
    role = getattr(request.state, "role", "")
    user = getattr(request.state, "user", "")
    also = tuple(_ap.extra_depts(user, st.data_dir)) if role in _ap.STAFF_ROLES else ()
    known = known_depts(st.db, getattr(st, "accounts", {}) or {}, st.data_dir) if role == "dev" else ()
    out = [d for d in webhwp.depts_for(role, getattr(request.state, "dept", ""), also, known) if not d.startswith(MINE)]
    if out and _mine(request):
        out.append(_mine(request))
    if role == "dev":
        r = webhwp.root(_base(request))
        if r.is_dir():
            out += sorted(c.name for c in r.iterdir() if c.is_dir() and c.name.startswith(MINE) and c.name not in out)
    return out


def _label(request: Request, dept: str) -> str:
    """화면에 보일 뿌리 이름 — 내 「내 폴더」 는 「내 폴더」, 관리자가 보는 남의 것은 「아이디 님 폴더」."""
    if dept and dept == _mine(request):
        return "내 폴더"
    from zzaimy.app.webhwp_demo import ROOT
    if dept == ROOT:
        return "공동 편집 시연"
    if dept.startswith(MINE):
        return f"{dept[len(MINE):]} 님 폴더"
    return dept


def _may_make(request: Request, dept: str) -> bool:
    """새 폴더·폴더 이름 바꾸기를 해도 되는 곳 — 내 부서(그 아래)와 「내 폴더」. 공통(공통 양식·양식)은 관리자만."""
    return dept in _depts(request) and (dept != webhwp.COMMON or getattr(request.state, "role", "") == "dev")


def _may_set_mode(request: Request, dept: str) -> bool:
    """폴더 「읽기 전용」 을 켜고 끌 수 있는가 — 관리자, 또는 그 부서 총괄 책임자(공통 부서는 관리자만). 「내 폴더」 는 본인 것이라 묻지 않는다."""
    if getattr(request.state, "role", "") == "dev":
        return True
    if dept == webhwp.COMMON or dept.startswith(MINE) or dept not in _depts(request):
        return False
    from zzaimy.app import grades
    user = getattr(request.state, "user", "")
    return grades.at_least(grades.grade_in(user, _ap._account(user, _base(request)), dept), "head")


def _not_into_readonly(request: Request, dept: str, folder: str) -> None:
    """읽기 전용 폴더에는 새 파일을 넣지 않는다(올리기·새 문서·사본·양식 작업본) — 권한을 바꿀 수 있는 사람만.
    공통의 지난 사업 문서·공통 양식 올리기는 past_forms 판정 길(따로)이 맡는다."""
    if webhwp.folder_read_only(request.app.state.db, dept, folder) and not _may_set_mode(request, dept):
        raise HTTPException(403, "읽기 전용 폴더입니다. 다른 폴더(내 폴더·작업)에 넣어 주세요")


def _need_staff(request: Request) -> None:
    if getattr(request.state, "role", "") not in ("dev", *_ap.STAFF_ROLES):
        raise HTTPException(403, "교직원·관리자만 쓸 수 있습니다")


def _not_view_only(request: Request, fid: int) -> None:
    """「읽기만」 으로 공유받은 프로젝트의 작업 문서 — 저장·칸 쓰기·잠금·이름 바꾸기·지우기를 막는다."""
    if _access(request, webhwp.get(request.app.state.db, fid)) == "view":
        raise HTTPException(403, "읽기만 공유된 프로젝트의 문서는 고칠 수 없습니다")


def _writable(request: Request, fid: int) -> None:
    """이 문서를 고쳐도(저장·이름 바꾸기·지우기) 되는가 — 잠긴 공통 양식은 관리자만,
    다른 사람이 편집 잠금을 잡고 있으면 409(편집 화면의 잠금만 믿지 않고 서버에서도 막는다)."""
    st = request.app.state
    if webhwp.read_only(st.db, fid) and getattr(request.state, "role", "") != "dev":
        raise HTTPException(403, "원본 문서(공통 양식·지난 사업 문서)는 관리자만 고칩니다. 「사본 만들기」로 내 폴더에 사본을 만들어 쓰세요")
    _not_view_only(request, fid)
    holder = webhwp.lock_holder(st.db, fid).get("user", "")
    if holder and holder != getattr(request.state, "user", ""):
        name = webhwp.display_name(st.db, holder, getattr(st, "accounts", None))
        raise HTTPException(409, f"{name} 님이 편집 중이라 저장하지 않았습니다")


def _file(request: Request, fid: int) -> dict:
    f = webhwp.get(request.app.state.db, fid)
    if not _access(request, f):
        raise HTTPException(404, "문서를 찾을 수 없습니다")
    return f


def _project_rows(request: Request) -> list[dict]:
    """프로젝트 전부(보관 포함) — 한 요청 안에서는 한 번만 읽는다(문서함 목록이 파일마다 묻는다)."""
    cache = getattr(request.state, "_hwp_projects", None)
    if cache is None:
        with request.app.state.db._conn() as conn:
            cache = [dict(r) for r in conn.execute("SELECT * FROM projects").fetchall()]
        request.state._hwp_projects = cache
    return cache


def chat_links(db) -> dict[int, list[int]]:
    """한글 파일 id → 그 파일을 이은 대화 id — 대화 문서 패널의 작업 문서(chat_hwp·chat_hwp_files 설정)."""
    import json as _json
    out: dict[int, list[int]] = {}
    with db._conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE 'chat_hwp:%' OR key LIKE 'chat_hwp_files:%'").fetchall()
    for r in rows:
        key, val = str(r["key"]), str(r["value"] or "")
        sid = key.rsplit(":", 1)[1]
        if not sid.isdigit():
            continue
        try:
            ids = [int(val)] if val.strip().isdigit() else [int(x) for x in _json.loads(val or "[]")]
        except (ValueError, TypeError):
            continue
        for fid in ids:
            if int(sid) not in out.setdefault(int(fid), []):
                out[int(fid)].append(int(sid))
    return out


def _chat_links(request: Request) -> dict[int, list[int]]:
    cache = getattr(request.state, "_hwp_chat_links", None)
    if cache is None:
        cache = request.state._hwp_chat_links = chat_links(request.app.state.db)
    return cache


def _folder_projects(request: Request, f: dict) -> list[dict]:
    """「작업/<이름>」 폴더 파일이 작업 문서인 프로젝트(대화 연결 말고). 만들 때 적은 meta project 가 있으면 그 하나만 —
    폴더 이름은 보지 않는다(같은 이름 프로젝트·프로젝트 이름 바꾸기·폴더 이름 바꾸기로 권한이 새지 않게, 10-27 보안 점검).
    meta 가 없는 옛 파일만 이름으로 맞춘다: 만든 사람이 담당자인 같은 이름 프로젝트가 있으면 그것만, 없으면 만든 사람이 지금 쓸 수 있는
    (함께 작업) 것, 그것도 없으면(공유가 풀렸거나 다른 사람이 둔 파일) 이 부서 사람이 담당자인 것 → 어디든 같은 이름인 것.
    여럿이면 _access 가 모두에서 열 수 있어야 연다. 마지막 갈래(어디든 같은 이름)는 _strict 표시 — 부서 폴더 규칙도 맞아야 연다."""
    from zzaimy.app import storage
    st = request.app.state
    db, base = st.db, _base(request)
    m = webhwp.meta(db, int(f["id"])) or {}
    rows = _project_rows(request)
    if str(m.get("project") or "").isdigit():
        p = next((x for x in rows if int(x["id"]) == int(m["project"])), None)
        return [p] if p else []
    parts = webhwp.folder_of(base, f["path"]).split("/")
    if not (len(parts) >= 2 and parts[0] == "작업" and parts[1]):
        return []
    accounts = getattr(st, "accounts", {}) or {}
    cands = [p for p in rows if storage.safe_name(p.get("name") or "")[:40] == parts[1]]
    if not cands:
        return []
    maker = str(m.get("owner") or "")
    a = accounts.get(maker) or {}
    if maker and a:
        owned = [p for p in cands if p.get("owner") == maker]
        if owned:
            return owned
        made = []
        for p in cands:
            owner_dept = ((accounts.get(p.get("owner") or "") or {}).get("dept") or "").strip()
            lv = _pa.access(p, user=maker, role=a.get("role", "staff"), dept=a.get("dept") or "",
                            also=tuple(_ap.extra_depts(maker, getattr(st, "data_dir", None))), share=_pa.shares(db, p, owner_dept))
            if _pa.can_write(lv):
                made.append(p)
        if made:
            return made
    fdept = webhwp.dept_of_path(base, f["path"])
    here = [p for p in cands if ((accounts.get(p.get("owner") or "") or {}).get("dept") or "").strip() == fdept]
    # 이 부서에 그런 담당자도 없으면(공유가 풀린 다른 부서 사람·관계없는 사람이 둔 파일) 어디든 같은 이름인 것 — 다만 그때는 부서 폴더 규칙도
    # 함께 맞아야 연다(_strict): 담당자 쪽 공유로 남의 부서 파일이 열리지도, 공유가 풀린 뒤 그 부서 전체로 풀리지도 않게
    return here or [{**p, "_strict": True} for p in cands]


def work_projects(request: Request, f: dict | None) -> list[tuple[dict, list[dict], bool]]:
    """이 한글 파일이 작업 문서인 프로젝트 — [(프로젝트, 그 파일을 이은 대화들, 「작업/」 폴더로 이어졌나)]. 둘 중 하나면 작업 문서다.
    - 「작업/<프로젝트 이름>」 폴더(에이전트·복사해 쓰기·양식 작업이 두는 자리) — _folder_projects(만들 때 적은 meta project 우선).
    - 그 프로젝트의 대화에 이은 파일(대화 문서 패널의 작업 문서, 대화에서 만든 파일)."""
    if not f:
        return []
    st = request.app.state
    db = st.db
    out: dict[int, tuple[dict, list[dict], bool]] = {}
    for p in _folder_projects(request, f):
        out[int(p["id"])] = (p, [], True)
    for sid in _chat_links(request).get(int(f["id"]), []) + _source_chat(db, int(f["id"])):
        sess = _session_once(request, int(sid))
        if not sess or not sess.get("project_id"):
            continue
        pid = int(sess["project_id"])
        if pid not in out:
            p = next((x for x in _project_rows(request) if int(x["id"]) == pid), None)
            if p is None:
                continue
            out[pid] = (p, [], False)
        if all(int(x["id"]) != int(sess["id"]) for x in out[pid][1]):
            out[pid][1].append(sess)
    return list(out.values())


def _session_once(request: Request, sid: int):
    """요청 하나 안에서 같은 대화를 다시 읽지 않는다 — 문서함 목록이 파일마다 대화를 DB 에서 읽어 0.4초 중 절반(12-14 표본 측정)."""
    memo = getattr(request.state, "_sess_memo", None)
    if memo is None:
        memo = {}
        try:                                          # 이은 대화는 한 번에 읽어 둔다
            ids = {int(x) for v in _chat_links(request).values() for x in v}
            memo.update(request.app.state.db.get_chat_sessions(ids))
            memo.update({i: None for i in ids if i not in memo})
        except Exception:
            pass
        request.state._sess_memo = memo
    if sid not in memo:
        memo[sid] = request.app.state.db.get_chat_session(sid)
    return memo[sid]


def _source_chat(db, fid: int) -> list[int]:
    """대화에서 만든 한글 파일(meta source 「대화-<id>」)의 대화."""
    src = str((webhwp.meta(db, fid) or {}).get("source") or "")
    return [int(src[3:])] if src.startswith("대화-") and src[3:].isdigit() else []


def _access(request: Request, f: dict | None) -> str:
    """이 사람이 이 한글 파일에 갖는 권한 — "edit"(고치기) · "view"(읽기만) · ""(못 엶). 판단은 여기 한 곳.
    - 프로젝트 작업 문서(work_projects)는 프로젝트 공유가 정한다: 담당자·관리자·「함께 작업」 은 고치기, 「읽기만」 은 보기만,
      「나만 보기」 면 담당자와 관리자만. 부서 폴더 규칙(같은 부서면 고치기)은 여기에 쓰지 않는다 — 같은 부서라도 공유 범위 밖이면 못 연다.
      여러 프로젝트에 걸린 파일은 걸린 프로젝트 모두에서 열 수 있어야 열고, 권한은 그 가운데 좁은 것(10-27 보안 점검 — 같은 이름의
      다른 프로젝트·다른 프로젝트 대화에 이어 붙이기로 넓어지지 않게).
      대화에 이은 파일은 그 대화가 비공개면(「작업/」 폴더에 있어도) 대화를 쓴 사람(과 관리자)만.
    - 그 밖의 파일은 부서 폴더 규칙(webhwp.may_open — 그 부서·겸직 교직원, 「내 폴더」 는 본인과 관리자).
    프로젝트 권한은 main._project_access 한 곳(app.state.project_access)."""
    if not f:
        return ""
    st = request.app.state
    folder_ok = webhwp.may_open(_base(request), f, _depts(request))
    acc = getattr(st, "project_access", None)
    if acc is None or getattr(request.state, "demo", ""):
        return "edit" if folder_ok else ""
    links = work_projects(request, f)
    if not links:
        return "edit" if folder_ok else ""
    role = getattr(request.state, "role", "")
    if role != "dev" and role not in _ap.STAFF_ROLES:
        return ""
    me = "" if getattr(request.state, "view_as", None) else getattr(request.state, "user", "")
    out = "edit"
    if not folder_ok and any(p.get("_strict") for p, _c, _b in links):
        return ""
    for p, chats, _by_folder in links:
        lv = acc(request, p)
        if not lv:
            return ""
        if chats and all(c.get("is_private") and c.get("owner") != me for c in chats) and not (role == "dev" and me):
            return ""                                   # 비공개 대화에 이은 파일 — 그 대화처럼 쓴 사람(과 관리자)만
        if lv != "edit":
            out = "view"
    return out


def stamp_project_files(request: Request, proj: dict) -> int:
    """프로젝트 이름을 바꾸기 전에 — 「작업/<지금 이름>」 폴더의 옛 파일(meta project 없음) 가운데 이 프로젝트의 작업 문서로 맞춰지는 것에
    meta project 를 적는다. 이름이 바뀌어 폴더 이름과 어긋나도 작업 문서 권한(공유 범위)이 그대로 남게(10-27 보안 점검). 적은 수."""
    import json as _json
    from zzaimy.app import storage
    st = request.app.state
    base = _base(request)
    want = storage.safe_name(proj.get("name") or "")[:40]
    if not want:
        return 0
    n = 0
    for r in st.db.list_files(kind="webhwp", limit=8000):
        parts = webhwp.folder_of(base, r["path"]).split("/")
        if len(parts) < 2 or parts[0] != "작업" or parts[1] != want:
            continue
        m = webhwp.meta(st.db, int(r["id"])) or {}
        if m.get("project"):
            continue
        if any(int(p["id"]) == int(proj["id"]) and not p.get("_strict") for p in _folder_projects(request, r)):
            m["project"] = int(proj["id"])
            st.db.set_setting(f"webhwp_meta:{int(r['id'])}", _json.dumps(m, ensure_ascii=False))
            n += 1
    return n


def _via_project(request: Request, f: dict) -> dict | None:
    """부서 폴더 규칙 밖에서 프로젝트 공유로 연 파일이면 그 프로젝트(편집 화면의 「돌아가기」 를 문서함 대신 프로젝트로)."""
    if webhwp.may_open(_base(request), f, _depts(request)):
        return None
    acc = getattr(request.app.state, "project_access", None)
    for p, _chats, _by in work_projects(request, f):
        if acc is not None and acc(request, p):
            return p
    return None


def hidden_here(request: Request, dept: str) -> set[int]:
    """부서 폴더 규칙으로는 보이지만 이 사람이 못 여는 파일 id — 나만 보기·공유 범위 밖 프로젝트의 작업 문서. 문서함 목록·폴더 수·찾기에서 뺀다.
    작업 문서가 될 수 있는 파일(「작업/」 폴더나 대화에 이은 것)만 판단한다. 한 요청에서 한 번만 훑고(목록·폴더 수가 같이 쓴다),
    파일마다 meta 를 따로 읽지 않고 한 번에 읽는다 — 천여 개 파일을 두 번씩 따로 읽어 문서함이 수십 초 걸렸다(10-27)."""
    every = getattr(request.state, "_hwp_hidden", None)
    if every is None:
        every = request.state._hwp_hidden = _hidden_all(request)
    return {fid for fid, d in every.items() if not dept or d == dept}


def _hidden_all(request: Request) -> dict[int, str]:
    st = request.app.state
    base = _base(request)
    linked = _chat_links(request)
    depts = _depts(request)
    out: dict[int, str] = {}
    with webhwp.preloaded_meta(st.db):
        for r in st.db.list_files(kind="webhwp", limit=8000):
            fid = int(r["id"])
            if not (webhwp.folder_of(base, r["path"]).startswith("작업/") or fid in linked or _source_chat(st.db, fid)
                    or (webhwp.meta(st.db, fid) or {}).get("project")):
                continue
            if not webhwp.may_open(base, r, depts):
                continue
            if not _access(request, r):
                out[fid] = webhwp.dept_of_path(base, r["path"])
    return out


def _browse(request: Request, dept: str, folder: str) -> dict:
    """한 폴더 보기 — 못 여는 파일은 처음부터 빼고(폴더의 최근 수정 시각에도 안 들어가게), 수정한 사람이 나면 「나」."""
    st = request.app.state
    return webhwp.browse(st.db, _base(request), dept, folder, skip=hidden_here(request, dept),
                         me=getattr(request.state, "user", "") or "", accounts=getattr(st, "accounts", None))


def _prune(request: Request, here: dict | None) -> dict | None:
    """문서함 한 폴더 보기에서 못 여는 파일을 빼고, 그 파일만 들어 있던 하위 폴더는 숨기고 남은 폴더의 수를 고친다."""
    if not here:
        return here
    hid = hidden_here(request, here["dept"])
    if not hid:
        return here
    base = _base(request)
    here["files"] = [x for x in here["files"] if int(x["id"]) not in hid]
    under: dict[str, int] = {}
    for fid in hid:
        r = webhwp.get(request.app.state.db, fid)
        if r:
            fo = webhwp.folder_of(base, r["path"])
            for fx in here["folders"]:
                if fo == fx["path"] or fo.startswith(fx["path"] + "/"):
                    under[fx["path"]] = under.get(fx["path"], 0) + 1
    kept = []
    for fx in here["folders"]:
        n = under.get(fx["path"], 0)
        if n and fx["count"] - n <= 0:
            continue
        kept.append({**fx, "count": fx["count"] - n})
    here["folders"] = kept
    return here


def _listing(request: Request, depts: list[str]) -> list[dict]:
    """왼쪽 부서 목록의 문서 수 — 못 여는 작업 문서는 세지 않는다."""
    rows = webhwp.listing(request.app.state.db, _base(request), depts)
    hid = hidden_here(request, "")
    if not hid:
        return rows
    base = _base(request)
    minus: dict[str, int] = {}
    for fid in hid:
        r = webhwp.get(request.app.state.db, fid)
        if r and Path(r["path"]).exists():
            d = webhwp.dept_of_path(base, r["path"])
            minus[d] = minus.get(d, 0) + 1
    return [{**x, "count": x["count"] - minus.get(x["dept"], 0)} for x in rows]


def _where(dept: str = "", folder: str = "") -> str:
    q = []
    if dept:
        q.append(f"dept={_q(dept)}")
    if folder:
        q.append(f"folder={_q(folder)}")
    return "/hwp" + ("?" + "&".join(q) if q else "")


def _back(msg: str, ok: bool = True, dept: str = "", folder: str = "") -> RedirectResponse:
    url = _where(dept, folder)
    return RedirectResponse(f"{url}{'&' if '?' in url else '?'}{'ok' if ok else 'err'}={_q(msg)}", status_code=303)


def _check_dept(request: Request, dept: str, folder: str = "") -> str:
    if dept not in _depts(request):
        raise HTTPException(403, "이 부서 폴더는 쓸 수 없습니다")
    try:
        return webhwp.clean_folder(folder)
    except ValueError as e:
        raise HTTPException(400, str(e))


_TEMPLATES_READY: set[str] = set()


def _ensure_templates(db, base: Path) -> None:
    """한글 공통 양식(공통/공통 양식)을 프로세스마다 한 번 맞춘다 — 정의가 바뀐 것만 새로 만든다."""
    key = str(base)
    if key in _TEMPLATES_READY:
        return
    _TEMPLATES_READY.add(key)
    try:
        from zzaimy.app import webhwp_templates
        webhwp_templates.ensure_all(db, base)
    except Exception:
        import logging
        logging.getLogger("zzaimy.app.webhwp").exception("한글 공통 양식 만들기 실패")


# 왼쪽 「즐겨찾기」·「최근 폴더」 — 사람마다 설정 키 하나(JSON 목록 [{dept, folder}]). 보여 줄 때마다 지금 쓸 수 있는 부서·있는 폴더만 남긴다
_FAV_MAX = 30
_RECENT_MAX = 8
_RECENT_SHOWN = 5


def _place_key(kind: str, user: str) -> str:
    return f"hwp_{kind}:{user}"


def _places(request: Request, kind: str) -> list[dict]:
    import json as _json
    user = getattr(request.state, "user", "")
    if not user:
        return []
    try:
        raw = _json.loads(request.app.state.db.get_setting(_place_key(kind, user), "[]") or "[]")
    except ValueError:
        return []
    out = []
    for x in raw if isinstance(raw, list) else []:
        if isinstance(x, dict) and isinstance(x.get("dept"), str) and isinstance(x.get("folder"), str):
            out.append({"dept": x["dept"], "folder": x["folder"]})
    return out


def _put_places(request: Request, kind: str, items: list[dict]) -> None:
    import json as _json
    user = getattr(request.state, "user", "")
    if user:
        request.app.state.db.set_setting(_place_key(kind, user), _json.dumps(items, ensure_ascii=False))


def _place_ok(request: Request, depts: list[str], dept: str, folder: str) -> bool:
    """이 사람이 지금 쓸 수 있는 부서의, 디스크에 있는 폴더인가."""
    if dept not in depts:
        return False
    try:
        return webhwp.folder_dir(_base(request), dept, folder).is_dir()
    except ValueError:
        return False


def _place_view(request: Request, depts: list[str], items: list[dict]) -> list[dict]:
    out = []
    for x in items:
        if not _place_ok(request, depts, x["dept"], x["folder"]):
            continue
        segs = [s for s in x["folder"].split("/") if s]
        lab = _label(request, x["dept"])
        out.append({"dept": x["dept"], "label": lab, "folder": x["folder"], "name": segs[-1] if segs else lab,
                    "where": " / ".join([lab, *segs[:-1]]) if segs else "", "href": _where(x["dept"], x["folder"])})
    return out


def _touch(request: Request, dept: str, folder: str) -> None:
    """최근 폴더에 올린다 — 연 폴더·문서를 만들거나 고친 폴더. 부서 맨 위는 왼쪽 부서 목록에 이미 있어 넣지 않는다."""
    if not dept or not folder:
        return
    try:
        items = [x for x in _places(request, "recent") if (x["dept"], x["folder"]) != (dept, folder)]
        _put_places(request, "recent", [{"dept": dept, "folder": folder}, *items][:_RECENT_MAX])
    except Exception:                                                   # 기록 실패로 화면·저장이 멈추면 안 된다
        import logging
        logging.getLogger("zzaimy.app.webhwp").exception("최근 폴더 기록 실패")


_RECENT_FILES_MAX = 20


def recent_files(request: Request) -> list[int]:
    """최근 연 문서 id(새것 먼저) — 사람마다 설정 키 하나. 지금 열 수 있는지는 쓰는 쪽(/api/finder/recent)이 다시 본다."""
    import json as _json
    user = getattr(request.state, "user", "")
    if not user:
        return []
    try:
        raw = _json.loads(request.app.state.db.get_setting(_place_key("recent_files", user), "[]") or "[]")
    except ValueError:
        return []
    return [int(x) for x in raw if isinstance(x, int)] if isinstance(raw, list) else []


def _touch_file(request: Request, fid: int) -> None:
    """기안기로 연 문서를 최근 문서 맨 앞에 — 파일 창의 「최근 문서」 가 읽는다."""
    import json as _json
    user = getattr(request.state, "user", "")
    if not user:
        return
    try:
        items = [fid, *[x for x in recent_files(request) if x != fid]][:_RECENT_FILES_MAX]
        request.app.state.db.set_setting(_place_key("recent_files", user), _json.dumps(items))
    except Exception:                                                   # 기록 실패로 편집 화면이 멈추면 안 된다
        import logging
        logging.getLogger("zzaimy.app.webhwp").exception("최근 문서 기록 실패")


def _side_places(request: Request, depts: list[str], here: dict | None) -> tuple[list[dict], list[dict]]:
    favs = _place_view(request, depts, _places(request, "fav"))
    fav_keys = {(x["dept"], x["folder"]) for x in favs}
    cur = (here["dept"], here["folder"]) if here else None
    recent = [x for x in _place_view(request, depts, _places(request, "recent"))
              if (x["dept"], x["folder"]) not in fav_keys and (x["dept"], x["folder"]) != cur][:_RECENT_SHOWN]
    return favs, recent


@router.post("/hwp/visited")
def hwp_visited(request: Request, dept: str = Form(""), folder: str = Form("")):
    """미리 그려 둔 폴더 화면이 실제로 보였을 때 — 최근 폴더에 올린다(hwp_home 이 미리 그리기 때는 건너뛴 일)."""
    _need_staff(request)
    depts = _depts(request)
    if dept in depts:
        folder = _check_dept(request, dept, folder)
        if _place_ok(request, depts, dept, folder):
            _touch(request, dept, folder)
    return {"ok": True}


@router.post("/hwp/folder-mode")
def hwp_folder_mode(request: Request, dept: str = Form(""), folder: str = Form(""), mode: str = Form("readonly")):
    """폴더 편집 권한 — readonly(읽기 전용, 복제해 쓰기)·edit(편집 가능)·inherit(위 폴더를 따름). 관리자·그 부서 총괄 책임자만."""
    _need_staff(request)
    if dept not in _depts(request) or not _may_set_mode(request, dept):
        raise HTTPException(403, "폴더 권한은 관리자와 그 부서 총괄 책임자만 바꿉니다")
    folder = _check_dept(request, dept, folder)
    if mode not in ("readonly", "edit", "inherit") or not folder:
        raise HTTPException(400, "바꿀 폴더와 권한을 확인하세요")
    webhwp.set_folder_mode(request.app.state.db, dept, folder, mode)
    return {"ok": True, "readonly": webhwp.folder_read_only(request.app.state.db, dept, folder)}


@router.get("/hwp", response_class=HTMLResponse)
def hwp_home(request: Request, dept: str = "", folder: str = "", ok: str = "", err: str = ""):
    """문서함 — 왼쪽 위치(즐겨찾기·최근 폴더·부서 폴더·구글 드라이브), 오른쪽 고른 곳의 폴더·문서(폴더 만들기·올리기·새 문서·지우기).
    한글 파일은 늘 웹 한글 기안기로 연다 — 편집기 고르기(/hwp/editor)는 다른 화면의 설정이라 여기서는 묻지 않는다."""
    _need_staff(request)
    st = request.app.state
    _ensure_templates(st.db, _base(request))
    depts = _depts(request)
    mine = getattr(request.state, "dept", "") or webhwp.COMMON
    dept = dept if dept in depts else (mine if mine in depts else (depts[0] if depts else ""))
    folder = _check_dept(request, dept, folder) if dept else ""
    here = _prune(request, _browse(request, dept, folder) if dept else None)
    if here:
        here["label"] = _label(request, dept)
        here["may_make"] = _may_make(request, dept)
        here["may_mode"] = _may_set_mode(request, dept)
        from zzaimy.app import past_forms
        here["sorts"] = past_forms.sorts_here(dept, folder)
        # 읽기 전용 폴더 — 권한을 바꿀 수 없는 사람에게는 만들기 메뉴 대신 「사본 만들기로 씀」 안내(넣기는 어차피 403, 12-15)
        here["locked_here"] = bool(here.get("readonly")) and not here["may_mode"]
    # 미리 그리기(크롬 speculation rules — 폴더 줄에 마우스를 올리면 다음 화면을 미리 만든다)는 연 것이 아니다 — 최근 폴더는 실제로 보일 때(/hwp/visited)
    prerender = "prerender" in (request.headers.get("sec-purpose") or "").lower()
    if here and not prerender and _place_ok(request, depts, dept, folder):
        _touch(request, dept, folder)
    favs, recent = _side_places(request, depts, here)
    mine = _mine(request)
    return st.templates.TemplateResponse(request, "hwp.html", st.ctx(request, {
        "depts": _listing(request, [d for d in depts if not d.startswith(MINE)]), "here": here,
        "mine": mine if mine in depts else "",
        "favorites": favs, "recent": recent, "fav_keys": {(x["dept"], x["folder"]) for x in favs}, "copy_at": _copy_at(request),
        "status": webhwp.status(), "ok": ok, "err": err}))


@router.post("/hwp/favorite")
def hwp_favorite(request: Request, dept: str = Form(""), folder: str = Form(""), on: str = Form("1")):
    """즐겨찾기 켜기·끄기 — 내 것만(사람마다 설정 키). 켤 때는 지금 쓸 수 있는 부서의 있는 폴더만 받는다.
    화면 스크립트는 JSON(목록 다시 그리기), 스크립트 없이 보낸 폼은 그 폴더로 돌아간다."""
    _need_staff(request)
    try:
        folder = webhwp.clean_folder(folder)
    except ValueError as e:
        raise HTTPException(400, str(e))
    depts = _depts(request)
    want = on not in ("0", "", "false", "off")
    items = [x for x in _places(request, "fav") if (x["dept"], x["folder"]) != (dept, folder)]
    if want:
        if not _place_ok(request, depts, dept, folder):
            raise HTTPException(403, "이 폴더는 즐겨찾기에 넣을 수 없습니다")
        if len(items) >= _FAV_MAX:
            raise HTTPException(400, f"즐겨찾기는 {_FAV_MAX}개까지입니다")
        items.append({"dept": dept, "folder": folder})
    _put_places(request, "fav", items)
    if "application/json" in (request.headers.get("accept") or ""):
        return {"ok": True, "on": want, "favorites": _place_view(request, depts, items)}
    return RedirectResponse(_where(dept, folder) if dept in depts else "/hwp", status_code=303)


def _folder_name(name: str) -> str:
    """새 폴더·이름 바꾸기 이름 — 경로 문자·숨김(점으로 시작)·너무 긴 이름은 받지 않는다."""
    n = (name or "").strip()
    if not n:
        raise ValueError("폴더 이름을 적어 주세요")
    if any(c in n for c in '/\\:*?"<>|') or n.startswith(".") or n in webhwp.HIDDEN:
        raise ValueError("폴더 이름에 / \\ : * ? \" < > | 와 앞쪽 점은 쓸 수 없습니다")
    if len(n) > 60:
        raise ValueError("폴더 이름은 60자까지입니다")
    return n


def _json_wanted(request: Request) -> bool:
    return "application/json" in (request.headers.get("accept") or "")


@router.post("/hwp/folder")
def hwp_folder(request: Request, dept: str = Form(""), folder: str = Form(""), name: str = Form("")):
    """새 폴더 — 내 부서·내 폴더 안에서만(공통은 관리자만). 같은 이름이 있으면 거절. 화면 스크립트는 JSON, 폼·파일 창은 돌아가기."""
    _need_staff(request)
    folder = _check_dept(request, dept, folder)
    if not _may_make(request, dept):
        raise HTTPException(403, "여기에는 폴더를 만들 수 없습니다. 내 부서 폴더나 내 폴더에서 만드세요")
    try:
        n = _folder_name(name)
        if webhwp.folder_dir(_base(request), dept, f"{folder}/{n}").exists():
            raise ValueError(f"「{n}」 폴더가 이미 있습니다")
        sub = webhwp.make_folder(_base(request), dept, folder, n)
    except ValueError as e:
        if _json_wanted(request):
            raise HTTPException(400, str(e))
        return _back(str(e), ok=False, dept=dept, folder=folder)
    _touch(request, dept, sub)
    if _json_wanted(request):
        return {"ok": True, "name": sub.split("/")[-1], "path": sub, "href": _where(dept, sub)}
    return _back(f"「{sub.split('/')[-1]}」 폴더를 만들었습니다", dept=dept, folder=sub)


@router.post("/hwp/folder-rename")
def hwp_folder_rename(request: Request, dept: str = Form(""), folder: str = Form(""), name: str = Form("")):
    """폴더 이름 바꾸기(JSON) — 새 폴더와 같은 곳·같은 이름 규칙. 안의 문서 장부 경로와 내 즐겨찾기·최근 폴더도 함께 고친다.
    안의 문서를 다른 사람이 편집 중이면 409."""
    _need_staff(request)
    folder = _check_dept(request, dept, folder)
    if not folder or not _may_make(request, dept):
        raise HTTPException(403, "이 폴더는 이름을 바꿀 수 없습니다")
    # 읽기 전용이거나 아래에 권한 설정이 걸린 폴더 — 권한을 바꿀 수 있는 사람만(이름을 바꿔 잠금을 푸는 길을 막는다, 12-15 보안 점검)
    if (webhwp.folder_read_only(request.app.state.db, dept, folder) or webhwp.modes_under(request.app.state.db, dept, folder)) \
            and not _may_set_mode(request, dept):
        raise HTTPException(403, "권한이 걸린 폴더는 관리자·그 부서 총괄 책임자만 이름을 바꿉니다")
    base = _base(request)
    old = webhwp.folder_dir(base, dept, folder)
    if not old.is_dir():
        raise HTTPException(404, "폴더가 없습니다")
    try:
        n = _folder_name(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    parent = "/".join(folder.split("/")[:-1])
    new_rel = webhwp.clean_folder(f"{parent}/{n}")
    if new_rel == folder:
        return {"ok": True, "name": n, "path": folder, "href": _where(dept, folder)}
    new = webhwp.folder_dir(base, dept, new_rel)
    if new.exists():
        raise HTTPException(400, f"「{n}」 폴더가 이미 있습니다")
    st, me = request.app.state, getattr(request.state, "user", "")
    prefix = str(old.resolve()) + "/"
    for r in st.db.list_files(kind="webhwp", limit=8000):
        if str(Path(r["path"]).resolve()).startswith(prefix):
            # 안에 내가 고칠 수 없는 파일(나만 보기·공유 밖·읽기만 프로젝트의 작업 문서)이 있으면 바꾸지 않는다 — 「작업/<프로젝트>」 폴더
            # 이름을 바꿔 작업 문서를 부서 폴더 규칙으로 빼내지 못하게(10-27 보안 점검)
            if _access(request, r) != "edit":
                raise HTTPException(403, "이 폴더에는 내가 고칠 수 없는 문서가 있어 이름을 바꿀 수 없습니다")
            who = webhwp.lock_holder(st.db, r["id"]).get("user", "")
            if who and who != me:
                who_name = webhwp.display_name(st.db, who, getattr(st, "accounts", None))
                raise HTTPException(409, f"「{r['name']}」 을(를) {who_name} 님이 편집 중이라 이름을 바꾸지 않았습니다")
    old.rename(new)
    st.db.repath_files(str(old) + "/", str(new) + "/")
    webhwp.move_folder_modes(st.db, dept, folder, new_rel)
    if str(old.resolve()) != str(old):
        st.db.repath_files(prefix, str(new.resolve()) + "/")
    for kind in ("fav", "recent"):
        items = []
        for x in _places(request, kind):
            f_ = x["folder"]
            if x["dept"] == dept and (f_ == folder or f_.startswith(folder + "/")):
                x = {"dept": dept, "folder": new_rel + f_[len(folder):]}
            items.append(x)
        _put_places(request, kind, items)
    return {"ok": True, "name": n, "path": new_rel, "href": _where(dept, new_rel)}


OPEN_FAIL_MIN = 10        # 서버 파일의 칸이 이만큼 넘는데 편집기가 칸을 하나도 못 잡으면 「기안기에서 안 열림」


def editor_broken(db, fid: int) -> bool:
    return bool((db.get_setting(f"webhwp_broken:{int(fid)}", "") or "").strip())


@router.post("/hwp/{fid}/opened")
async def hwp_opened(request: Request, fid: int):
    """편집기가 문서를 연 뒤 잡은 칸 수 — 서버 파일엔 칸이 많은데 0 이면 웹 기안기가 그리지 못한 파일로 표시한다(설정 webhwp_broken:<id>).
    에이전트 양식 찾기(hwp_forms)가 그 양식을 후보에서 뺀다. 다시 잘 열리면 표시를 지운다(10-26 시연: 실물 변환 양식 하나가 빈 쪽으로 열림).
    보안: 표시는 모두의 양식 후보를 바꾸므로 그 파일을 고칠 수 있는 사람(잠긴 공통 양식은 관리자)의 보고만 받는다. 칸 세기는 스레드에서,
    표시는 문서 메타와 따로 둔 열쇠에 — 메타를 읽고 다시 쓰다 다른 저장을 덮지 않게."""
    import time as _time

    from fastapi.concurrency import run_in_threadpool

    from zzaimy.app import webhwp_write as ww
    f = _file(request, fid)
    db = request.app.state.db
    role = getattr(request.state, "role", "")
    if (webhwp.read_only(db, fid) and role != "dev") or _access(request, f) != "edit":
        return {"ok": True, "broken": editor_broken(db, fid), "counted": False}
    try:
        n = int((await request.json()).get("fields") or 0)
    except Exception:
        n = 0
    key = f"webhwp_broken:{int(fid)}"
    if n == 0:
        def count() -> int:
            try:
                return len(ww.fields(Path(f["path"]).read_bytes()))
            except Exception:
                return 0
        if await run_in_threadpool(count) >= OPEN_FAIL_MIN and not editor_broken(db, fid):
            db.set_setting(key, _time.strftime("%Y-%m-%d %H:%M"))
    elif editor_broken(db, fid):
        db.set_setting(key, "")
    return {"ok": True, "broken": editor_broken(db, fid), "counted": True}


@router.post("/hwp/{fid}/presence")
async def hwp_presence(request: Request, fid: int):
    """같은 문서를 연 사람 표시 — 편집 화면이 커서 칸이 바뀔 때·몇 초마다 알린다(공동 편집 표, 바뀌면 알림 흐름으로 다른 화면에).
    없는(지웠거나 볼 수 없는) 문서는 조용히 넘긴다 — 시연 「새 빈 문서」 처럼 문서가 바뀌는 사이 옛 창이 보낸 것이다(people 이 없어 화면은 그대로)."""
    _need_staff(request)
    try:
        _file(request, fid)
    except HTTPException as e:
        if e.status_code == 404:
            return {"ok": False, "gone": True}
        raise
    from starlette.concurrency import run_in_threadpool
    from zzaimy.app import webhwp_coedit as ce
    try:
        body = await request.json()
    except Exception:
        body = {}
    body = body if isinstance(body, dict) else {}
    user = getattr(request.state, "user", "")
    try:                                     # 창 번호·칸 이름은 webhwp_coedit 한 곳에서 가른다(자르지 않는다)
        client = ce.clean_client(body.get("client") or f"{user}:page")
        pfield = ce.clean_field(body.get("field")) if body.get("field") else ""
    except ValueError as e:
        raise HTTPException(400, str(e))
    db = request.app.state.db
    try:
        page = int(body.get("page") or 0)
    except (TypeError, ValueError):
        page = 0
    await run_in_threadpool(ce.presence, db, fid, user, client, pfield, page)
    # 지금 같이 있는 사람을 함께 돌려준다 — 알림은 칸이 바뀔 때만 가서, 가만히 있는 사람이 30초 뒤 남의 화면에서 사라졌다(10-24).
    # 쪽 번호(목록에 「이름 · N쪽 · 절」), 살아 있는 창(같은 사람의 옛 창이 쥔 칸을 이어받을지)
    people = await run_in_threadpool(ce.people, db, fid)
    wins = await run_in_threadpool(ce.windows, db, fid)
    return {"ok": True, "people": [{"user": p["user"], "client": p["client"], "field": p["field"], "page": p.get("page", 0),
                                    # 이름은 칸 임대·알림과 같은 함수로 — 계정이 아닌 AURA(claude)를 여기만 아이디로 보내 이름표가 「Claude」·「claude」 로 번갈아 깜빡였다(11-15)
                                    "name": webhwp.display_name(db, p["user"], getattr(request.app.state, "accounts", None))} for p in people],
            "windows": [w for w in wins if w["user"] == user]}


@router.post("/hwp/{fid}/live")
async def hwp_live(request: Request, fid: int):
    """(예전 편집 화면) 칸 글 올리기·받기 — 이제 공동 편집 표 위에서. 새 화면은 /ops·/events 를 쓴다."""
    _need_staff(request)
    f = _file(request, fid)
    if (webhwp.read_only(request.app.state.db, fid) and getattr(request.state, "role", "") != "dev") or _access(request, f) == "view":
        return {"v": 0, "changes": []}
    try:
        body = await request.json()
    except Exception:
        body = {}
    st = request.app.state
    user = getattr(request.state, "user", "")
    from zzaimy.app import webhwp_coedit as _ce
    try:
        field = _ce.clean_field(body.get("field")) if body.get("field") else ""
    except ValueError as e:
        raise HTTPException(400, str(e))
    if field and isinstance(body.get("text"), str):
        webhwp.live_put(st.db, fid, user, field, body["text"])
    v, changes = webhwp.live_since(st.db, fid, int(body.get("since") or 0), user)
    names = {}
    for c in changes:
        names.setdefault(c["by"], webhwp.display_name(st.db, c["by"], getattr(st, "accounts", None)))
        c["name"] = names[c["by"]]
    return {"v": v, "changes": changes}


@router.get("/hwp/{fid}/state")
def hwp_state(request: Request, fid: int):
    """문서 상태 — 마지막 저장(누가), 에이전트 작성 중(AURA 커서), 같이 보는 사람, 구조 잠금."""
    _need_staff(request)
    f = _file(request, fid)
    from zzaimy.app import webhwp_agent
    from zzaimy.app import webhwp_coedit as ce
    st = request.app.state
    m = webhwp.meta(st.db, fid)
    me = getattr(request.state, "user", "")
    people = [{"user": p["user"], "name": webhwp.display_name(st.db, p["user"], getattr(st, "accounts", None)), "field": p["field"]}
              for p in ce.people(st.db, fid) if p["user"] != me]
    return {"saved": m.get("saved") or m.get("created") or "", "saved_by": m.get("saved_by", ""), "size": f.get("size", 0),
            "aura": webhwp_agent.activity(st.db, fid), "lock": webhwp.lock_holder(st.db, fid), "people": people}


@router.post("/hwp/{fid}/lock")
def hwp_lock(request: Request, fid: int):
    """편집 잠금 잡기·늘리기(편집 화면이 45초마다) — 다른 사람이 편집 중이면 ok=false 와 그 사람."""
    _need_staff(request)
    f = _file(request, fid)
    if (webhwp.read_only(request.app.state.db, fid) and getattr(request.state, "role", "") != "dev") or _access(request, f) == "view":
        return {"ok": False, "by": "", "readonly": True}
    r = webhwp.take_lock(request.app.state.db, fid, getattr(request.state, "user", ""))
    r["by_name"] = webhwp.display_name(request.app.state.db, r["by"], getattr(request.app.state, "accounts", None))     # 화면에는 계정 아이디가 아닌 이름
    return r


@router.post("/hwp/{fid}/unlock")
def hwp_unlock(request: Request, fid: int):
    _need_staff(request)
    _file(request, fid)
    webhwp.release_lock(request.app.state.db, fid, getattr(request.state, "user", ""))
    return {"ok": True}


def _google(request: Request) -> str:
    """이 사람이 연결한 학교 구글 계정 — 없으면 409(설정에서 연결하라고)."""
    from zzaimy.ingest import gdrive_files
    st = request.app.state
    user = getattr(request.state, "user", "")
    email = gdrive_files.account_for(st.db, user, getattr(request.state, "dept", "") or None)
    if not email:
        raise HTTPException(409, "학교 구글 계정이 연결되어 있지 않습니다. 설정 › 구글 계정에서 「구글 계정 연결」 뒤 다시 해 주세요")
    return email


def _dept_drives(request: Request) -> list[dict]:
    """왼쪽 「<부서> 드라이브」 — 내가 속한 부서(소속·추가 부서)의 연결된 부서 드라이브 폴더. 그 폴더는 부서 사람의 학교 계정에
    편집 권한이 주어져 있어(ingest/dept_drive 맞추기) 내 계정으로 연다 — 부서 계정의 다른 파일은 건드리지 않는다."""
    from zzaimy.ingest import dept_drive
    st = request.app.state
    user = getattr(request.state, "user", "")
    out = []
    for d in _depts(request):
        if d == webhwp.COMMON or d.startswith(MINE):
            continue
        try:
            stt = dept_drive.state(st.db, d, getattr(st, "accounts", {}) or {}, st.data_dir)
        except Exception:
            continue
        if stt.get("connected") and stt.get("folder") and (user in stt.get("members", []) or getattr(request.state, "role", "") == "dev"):
            out.append({"dept": d, "name": f"{d} 드라이브", "folder": stt["folder"]})
    return out


def _shared_with_me(email: str) -> dict:
    """공유 문서함(나와 공유됨) 맨 위 — 폴더와 한글 파일."""
    from zzaimy.app import webhwp_drive
    from zzaimy.ingest import gdrive, gdrive_files
    http = webhwp_drive._http()
    r = http.get(f"{gdrive.API}/files", headers=gdrive_files._headers(email, http),
                 params={"q": "sharedWithMe = true and trashed = false", "pageSize": 200, "orderBy": "folder,name",
                         "supportsAllDrives": "true", "includeItemsFromAllDrives": "true",
                         "fields": "files(id,name,mimeType,modifiedTime,size)"})
    if r.status_code != 200:
        raise RuntimeError(f"공유 문서함을 읽지 못했습니다({r.status_code})")
    items = r.json().get("files") or []
    return {"folders": [{"id": f["id"], "name": f["name"]} for f in items if f.get("mimeType") == webhwp_drive.FOLDER_MIME],
            "files": [f for f in items if webhwp_drive.accepts(f, "all")]}


@router.get("/api/hwp/drive/browse")
def hwp_drive_browse(request: Request, folder: str = "", drive: str = "", q: str = "", shared: int = 0):
    """문서함 왼쪽 구글 드라이브 — 드라이브 폴더의 하위 폴더·모든 파일(한글은 가져오기, 나머지는 미리보기). 맨 위를 물으면 공유 드라이브와 내 부서 드라이브 목록도.
    shared=1 이면 공유 문서함(나와 공유됨) 맨 위."""
    _need_staff(request)
    from zzaimy.app import webhwp_drive
    email = _google(request)
    try:
        out = _shared_with_me(email) if shared else webhwp_drive.browse(email, folder, drive, q, accept="all")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    if not folder and not drive and not q and not shared:
        out["drives"] = webhwp_drive.drives(email)
        out["dept_drives"] = _dept_drives(request)
    return {"account": email, **out}


@router.get("/api/hwp/drive/{file_id}/view")
def hwp_drive_view(request: Request, file_id: str):
    """드라이브 파일 열람(문서함 「열어 보기」) — 연결한 학교 계정으로 받아 PDF·그림·글로. 창 안 iframe 에 그대로 띄운다."""
    _need_staff(request)
    from fastapi.responses import FileResponse
    from zzaimy.app import webhwp_drive
    email = _google(request)
    try:
        path, mime = webhwp_drive.view_file(_base(request), email, file_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    return FileResponse(path, media_type=mime, headers={"Content-Disposition": "inline", "Cache-Control": "private, max-age=600"})


@router.post("/hwp/drive/import")
def hwp_drive_import(request: Request, file_id: str = Form(...), dept: str = Form(""), folder: str = Form("")):
    """드라이브 → 부서 디렉터리로 받아 기안기로 연다."""
    _need_staff(request)
    from zzaimy.app import webhwp_drive
    folder = _check_dept(request, dept, folder)
    import re as _re
    if not _re.fullmatch(r"[A-Za-z0-9_-]{10,128}", file_id.strip()):          # 드라이브 파일 id 꼴만 — 주소 조각을 끼워 넣지 못하게
        raise HTTPException(400, "드라이브 파일 id 가 올바르지 않습니다")
    email = _google(request)
    try:
        fid = webhwp_drive.import_file(request.app.state.db, _base(request), email, file_id.strip(), dept=dept, folder=folder,
                                       owner=getattr(request.state, "user", ""))
    except (RuntimeError, ValueError) as e:
        return _back(str(e), ok=False, dept=dept, folder=folder)
    _touch(request, dept, folder)
    return RedirectResponse(f"{EDIT_PAGE}?id={fid}", status_code=303)


@router.post("/hwp/{fid}/to-drive")
def hwp_to_drive(request: Request, fid: int):
    """지금 저장된 판을 드라이브에 최종본으로 올린다."""
    _need_staff(request)
    f = _file(request, fid)
    _not_view_only(request, fid)                         # 최종본 표시(meta drive_out)·앞 판 지우기를 바꾸는 쓰기 — 「읽기만」 은 막는다
    from zzaimy.app import webhwp_drive, webhwp_coedit
    email = _google(request)
    webhwp_coedit.fresh(request.app.state.db, _base(request), fid)
    try:
        up = webhwp_drive.upload_final(request.app.state.db, fid, email, dept=webhwp.dept_of_path(_base(request), f["path"]))
    except (RuntimeError, PermissionError) as e:
        raise HTTPException(502, str(e))
    return {"ok": True, "url": up["url"], "name": up["name"]}


@router.get("/api/hwp/browse")
def hwp_browse_api(request: Request, dept: str = "", folder: str = ""):
    """문서 패널의 부서 폴더 — 쓸 수 있는 부서 목록과 고른 부서·폴더의 하위 폴더·한글 파일(JSON)."""
    _need_staff(request)
    st = request.app.state
    depts = _depts(request)
    mine = getattr(request.state, "dept", "") or webhwp.COMMON
    dept = dept if dept in depts else (mine if mine in depts else (depts[0] if depts else ""))
    folder = _check_dept(request, dept, folder) if dept else ""
    here = _prune(request, _browse(request, dept, folder) if dept else None)
    if here:
        here["label"], here["may_make"] = _label(request, dept), _may_make(request, dept)
    mine = _mine(request)
    shown = [d for d in depts if not d.startswith(MINE) or d == mine]       # 관리자에게도 남의 「내 폴더」 는 목록에 띄우지 않는다
    return {"depts": [{**x, "label": _label(request, x["dept"]), "may_make": _may_make(request, x["dept"])}
                      for x in _listing(request, shown)], "here": here}


@router.get("/api/hwp/templates")
def hwp_templates(request: Request):
    """양식으로 새 문서 — 한글 문서함의 잠긴 양식(공통 양식·공문·학교 양식) 목록을 묶음별로."""
    _need_staff(request)
    st = request.app.state
    _ensure_templates(st.db, _base(request))
    groups: dict[str, list[dict]] = {}
    for r in st.db.list_files(kind="webhwp", limit=8000):
        if not webhwp.locked(st.db, r["id"]) or not Path(r["path"]).exists():
            continue
        folder = webhwp.folder_of(_base(request), r["path"]) or "기타"
        groups.setdefault(folder, []).append({"id": r["id"], "name": Path(r["name"]).stem})
    order = sorted(groups, key=lambda g: (not g.startswith("공통 양식/공문"), not g.startswith("공통 양식"), g))
    return {"groups": [{"group": g, "items": sorted(groups[g], key=lambda x: x["name"])} for g in order]}


@router.post("/doc/{doc_id}/webhwp")
def doc_to_webhwp(request: Request, doc_id: int, dept: str = Form(""), folder: str = Form("")):
    """사업 양식으로 작업 — 문서함·프로젝트의 한글 원본(hwp·hwpx)을 hwpx 로 바꾸고 쓸 자리 필드를 박아 부서 디렉터리에 작업본으로.
    열람 권한은 앱 인증 단계(/doc/{id} 경로 검사)가 이미 확인했다."""
    _need_staff(request)
    from zzaimy.app import storage, webhwp_convert
    st = request.app.state
    doc = st.db.get_document(doc_id)
    if not doc:
        raise HTTPException(404, "문서를 찾을 수 없습니다")
    ext = storage.original_ext(doc)
    if ext not in (".hwp", ".hwpx"):
        raise HTTPException(400, "한글 파일(hwp·hwpx)만 기안기로 작업할 수 있습니다")
    mine = getattr(request.state, "dept", "") or webhwp.COMMON
    dept = dept or (mine if mine in _depts(request) else webhwp.COMMON)
    project = st.db.get_project(int(doc["project_id"])) if doc.get("project_id") else None
    # 프로젝트 작업 폴더에는 그 프로젝트를 고칠 수 있는 사람(소유·함께 작업)만 — 「읽기만」·공유 밖 사람의 작업본은 「작업」 에
    acc = getattr(st, "project_access", None)
    if project is not None and (acc is None or not _pa.can_write(acc(request, project))):
        project = None
    in_project = project is not None and not folder
    folder = _check_dept(request, dept, folder or (f"작업/{storage.safe_name(project['name'])[:40]}" if project else "작업"))
    try:
        data = _original_bytes(st, doc)
        work, fields = webhwp_convert.work_form(data, ext)
    except (RuntimeError, ValueError, FileNotFoundError) as e:
        return RedirectResponse(f"/doc/{doc_id}?err=webhwp&msg={_q(str(e)[:120])}", status_code=303)
    title = storage.title_of(doc.get("filename") or "") or "양식"
    _not_into_readonly(request, dept, folder)
    fid = webhwp.add(st.db, _base(request), dept, f"{title} 작업본.hwpx", work, owner=getattr(request.state, "user", ""),
                     source=f"doc:{doc_id}", folder=folder, project=int(project["id"]) if in_project else None)
    m = webhwp.meta(st.db, fid)
    m["fields"] = [f["name"] for f in fields][:400]
    import json as _json
    st.db.set_setting(f"webhwp_meta:{fid}", _json.dumps(m, ensure_ascii=False))
    return RedirectResponse(f"{EDIT_PAGE}?id={fid}", status_code=303)


def _original_bytes(st, doc: dict) -> bytes:
    """문서 원본 바이트 — 플랫폼에 있으면 그것, DGX 원본(dgx://)이면 학교 원본에서 하나 받아 온다."""
    sp = str(doc.get("stored_path") or "")
    if sp and not sp.startswith("dgx://") and Path(sp).exists():
        return Path(sp).read_bytes()
    if sp.startswith("dgx://"):
        from zzaimy.app import archive, archive_original
        archive.ensure(st.db)
        with st.db._conn() as conn:
            row = conn.execute("SELECT rel, size, mtime FROM archive_files WHERE rel = ? AND removed_at = ''", (sp[6:],)).fetchone()
        if row:
            p = archive_original.fetch(dict(zip(("rel", "size", "mtime"), row)))
            try:
                return Path(p).read_bytes()
            finally:
                Path(p).unlink(missing_ok=True)
    raise FileNotFoundError("원본 파일을 찾을 수 없습니다")


def _copy_at(request: Request) -> dict:
    """복사해 쓰기 창이 처음 여는 곳 — 내 부서(공통 말고)에서 마지막으로 연·고친 폴더, 없으면 그 부서 맨 위.
    쓸 수 있는 내 부서가 없으면 빈 곳(창에서 고르게 한다 — 공통으로 몰래 넣지 않는다)."""
    depts = _depts(request)
    own = [d for d in depts if d != webhwp.COMMON]
    mine = getattr(request.state, "dept", "")
    dept = mine if mine in own else (own[0] if own else "")
    if not dept:
        return {"dept": "", "folder": ""}
    for x in _places(request, "recent"):
        if x["dept"] == dept and _place_ok(request, depts, dept, x["folder"]):
            return {"dept": dept, "folder": x["folder"]}
    return {"dept": dept, "folder": ""}


def _copy_name(src: Path, name: str) -> str:
    """복사본 이름 — 고른 이름에 원본 확장자를 붙인다(경로 문자 걸러내기는 webhwp.add 가). 비었으면 원본 이름에서 「 공통 양식」 을 뺀 것."""
    stem = (name or "").strip()
    if stem.lower().endswith((".hwpx", ".hwp")):
        stem = stem.rsplit(".", 1)[0].strip()
    stem = stem.replace("/", " ").replace("\\", " ")[:80].strip()
    return f"{stem}{src.suffix.lower()}" if stem else src.name.replace(" 공통 양식", "")


def _work_dept(request: Request) -> str:
    """프로젝트 작업본을 둘 부서 — 내 소속 부서(공통·내 폴더 말고). 없으면 빈 문자열."""
    depts = [d for d in _depts(request) if d != webhwp.COMMON and not d.startswith(MINE)]
    mine = getattr(request.state, "dept", "")
    return mine if mine in depts else (depts[0] if depts else "")


def _project_folder(proj: dict) -> str:
    """프로젝트의 한글 작업 폴더 — 프로젝트 화면(project_routes._hwp_work_docs)이 그 프로젝트 문서로 싣는 「작업/<프로젝트 이름>」."""
    from zzaimy.app import storage
    return webhwp.clean_folder(f"작업/{storage.safe_name(proj.get('name') or '')[:40]}")


def _writable_projects(request: Request) -> list[dict]:
    """복사본을 넣을 수 있는 프로젝트 — 진행 중이고 내가 소유·함께 작업(쓰기)인 것. 「읽기만」 공유는 뺀다."""
    from zzaimy.app import project_access as pa
    st = request.app.state
    acc = getattr(st, "project_access", None)
    if acc is None:
        return []
    with st.db._conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM projects WHERE archived = 0 ORDER BY id DESC LIMIT 400").fetchall()]
    return [p for p in rows if pa.can_write(acc(request, p))]


@router.get("/api/hwp/projects")
def hwp_projects(request: Request):
    """복사해 쓰기 창의 「프로젝트」 목록 — 쓸 수 있는 프로젝트만(이름·id)."""
    _need_staff(request)
    if not _work_dept(request):
        return {"projects": []}
    return {"projects": [{"id": int(p["id"]), "name": p.get("name") or ""} for p in _writable_projects(request)][:60]}


@router.post("/hwp/{fid}/copy")
def hwp_copy(request: Request, fid: int, dept: str = Form(""), folder: str = Form(""), name: str = Form(""),
             project: str = Form("")):
    """복사해 쓰기 — 공통 양식(또는 볼 수 있는 문서)을 고른 곳에 고른 이름으로 복사하고 기안기로 연다.
    곳은 화면의 위치 고르기 창에서 받는다: 부서 폴더·내 폴더, 또는 프로젝트(project=id → 내 부서의 「작업/<프로젝트 이름>」,
    프로젝트 화면이 그 폴더를 프로젝트 작업 문서로 싣는다 — 소유·함께 작업만, 「읽기만」 은 403).
    부서를 안 주면 내 부서(공통 말고) — 그것도 없으면 고르라고 돌려보낸다(공통으로 몰래 넣지 않는다)."""
    _need_staff(request)
    f = _file(request, fid)
    wants_json = _json_wanted(request)
    if project.strip():
        try:
            pid = int(project)
        except ValueError:
            raise HTTPException(400, "프로젝트 번호가 올바르지 않습니다")
        proj = next((p for p in _writable_projects(request) if int(p["id"]) == pid), None)
        if proj is None:
            raise HTTPException(403, "이 프로젝트에는 복사할 수 없습니다. 소유하거나 「함께 작업」으로 공유받은 프로젝트만 됩니다")
        dept = _work_dept(request)
        if not dept:
            raise HTTPException(400, "소속 부서가 있어야 프로젝트 작업본을 만들 수 있습니다")
        folder = _project_folder(proj)
    elif not dept:
        dept = _copy_at(request)["dept"]
        if not dept:
            msg = "복사할 부서 폴더를 골라 주세요"
            if wants_json:
                raise HTTPException(400, msg)
            return _back(msg, ok=False)
    folder = _check_dept(request, dept, folder)
    p = Path(f["path"])
    _not_into_readonly(request, dept, folder)
    new = webhwp.add(request.app.state.db, _base(request), dept, _copy_name(p, name), p.read_bytes(),
                     owner=getattr(request.state, "user", ""), source=f"복사:{fid}", folder=folder,
                     project=int(proj["id"]) if project.strip() else None)
    _touch(request, dept, folder)
    if wants_json:
        return {"ok": True, "id": new, "url": f"{EDIT_PAGE}?id={new}"}
    return RedirectResponse(f"{EDIT_PAGE}?id={new}", status_code=303)


@router.post("/hwp/delete-many")
async def hwp_delete_many(request: Request):
    """여러 문서 지우기(JSON {ids}) — 하나씩 지우기와 같은 검사(볼 수 있는 부서, 잠긴 양식은 관리자만, 남이 편집 중이면 안 됨).
    된 것과 안 된 것(까닭)을 따로 돌려준다."""
    _need_staff(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    ids = body.get("ids") if isinstance(body, dict) else None
    if not isinstance(ids, list) or not ids:
        raise HTTPException(400, "지울 문서를 골라 주세요")
    if len(ids) > 500:
        raise HTTPException(400, "한 번에 500개까지 지울 수 있습니다")
    done, rejected = [], []
    for x in ids:
        try:
            fid = int(x)
            f = _file(request, fid)
            _writable(request, fid)
        except (TypeError, ValueError):
            rejected.append({"id": x, "name": "", "why": "없는 문서입니다"})
            continue
        except HTTPException as e:
            rejected.append({"id": x, "name": "", "why": str(e.detail).replace("저장하지 않았습니다", "지우지 않았습니다")})
            continue
        webhwp.trash(request.app.state.db, _base(request), fid, user=getattr(request.state, "user", ""))
        done.append(fid)
    return {"ok": True, "deleted": done, "rejected": rejected}


@router.post("/hwp/{fid}/delete")
def hwp_delete(request: Request, fid: int):
    """지우기 — 부서 휴지통으로 옮긴다(관리자가 되살릴 수 있다). 화면 스크립트는 JSON(그 줄만 빼기), 폼은 문서함으로 돌아간다."""
    _need_staff(request)
    f = _file(request, fid)
    wants_json = "application/json" in (request.headers.get("accept") or "")
    dept, folder = webhwp.dept_of_path(_base(request), f["path"]), webhwp.folder_of(_base(request), f["path"])
    try:
        _writable(request, fid)
    except HTTPException as e:
        if e.status_code != 409:
            raise
        msg = str(e.detail).replace("저장하지 않았습니다", "지우지 않았습니다")
        if wants_json:
            raise HTTPException(409, msg)
        return _back(msg, ok=False, dept=dept, folder=folder)
    webhwp.trash(request.app.state.db, _base(request), fid, user=getattr(request.state, "user", ""))
    msg = f"「{f['name']}」 을(를) 휴지통으로 옮겼습니다"
    if wants_json:
        return {"ok": True, "message": msg}
    return _back(msg, dept=dept, folder=folder)


@router.post("/hwp/editor")
def hwp_editor(request: Request, editor: str = Form("gdocs"), back: str = Form("/hwp")):
    _need_staff(request)
    webhwp.set_editor(request.app.state.db, getattr(request.state, "user", ""), editor)
    back = back if back.startswith("/") and not back.startswith("//") else "/hwp"
    sep = "&" if "?" in back else "?"
    return RedirectResponse(f"{back}{sep}ok={_q('문서 편집기를 ' + webhwp.EDITORS.get(editor, '') + '(으)로 정했습니다')}", status_code=303)


@router.post("/hwp/upload")
async def hwp_upload(request: Request, dept: str = Form(""), folder: str = Form(""), file: UploadFile = File(...)):
    """올리기 — 공통의 「지난 사업 문서」·「공통 양식」 에서는 past_forms 판정으로 제자리(잠긴 양식)에 넣거나 까닭을 들어 거절하고,
    그 밖의 곳은 고른 폴더에 그대로 둔다. 화면 스크립트(Accept JSON)에는 JSON 으로 답한다."""
    _need_staff(request)
    folder = _check_dept(request, dept, folder)
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        if _json_wanted(request):
            return {"ok": False, "message": "100MB 보다 큰 파일은 올릴 수 없습니다"}
        return _back("100MB 보다 큰 파일은 올릴 수 없습니다", ok=False, dept=dept, folder=folder)
    from zzaimy.app import past_forms
    if past_forms.sorts_here(dept, folder):
        from starlette.concurrency import run_in_threadpool
        res = await run_in_threadpool(_take_past_form, request, file.filename or "", data)
        if _json_wanted(request):
            return res
        return _back(res["message"], ok=res["ok"], dept=dept, folder=folder)
    try:
        _not_into_readonly(request, dept, folder)
        webhwp.add(request.app.state.db, _base(request), dept, file.filename or "", data,
                   owner=getattr(request.state, "user", ""), source="upload", folder=folder)
    except ValueError as e:
        return _back(str(e), ok=False, dept=dept, folder=folder)
    _touch(request, dept, folder)
    return _back(f"「{file.filename}」 을(를) 올렸습니다", dept=dept, folder=folder)


def _programs(request: Request):
    """사업 장부(past_forms.Programs) — 올릴 때마다 지금 장부로."""
    from zzaimy.app import past_forms
    return past_forms.Programs(request.app.state.db, request.app.state.data_dir)


def _take_past_form(request: Request, filename: str, data: bytes) -> dict:
    from zzaimy.app import past_forms
    return past_forms.take_upload(request.app.state.db, _base(request), filename, data,
                                  owner=getattr(request.state, "user", ""), programs=_programs(request))


EDIT_PAGE = "/webhwpctrl/aura-edit"     # 기안기 스크립트는 「지금 페이지의 폴더」 + hwpctrlmain.html 로 편집 틀을 연다 — 그래서 /webhwpctrl/ 바로 아래


@router.get("/hwp/new")
def hwp_new(request: Request, dept: str = "", folder: str = ""):
    """빈 문서로 기안기 열기 — 처음 저장할 때 부서 디렉터리(그 폴더)에 파일이 생긴다."""
    _need_staff(request)
    folder = _check_dept(request, dept, folder)
    return RedirectResponse(f"{EDIT_PAGE}?dept={_q(dept)}" + (f"&folder={_q(folder)}" if folder else ""), status_code=303)


@router.get(EDIT_PAGE, response_class=HTMLResponse)
def hwp_edit_page(request: Request, id: int | None = None, dept: str = "", folder: str = "", embed: int = 0, view: int = 0):
    """기안기 편집 화면(전체 화면, 사이드바 없이) — id 가 있으면 그 문서, 없으면 dept 부서(folder 폴더)의 새 문서."""
    _need_staff(request)
    st = request.app.state
    if id is not None:
        f = _file(request, id)
        _touch_file(request, int(id))
        form_lock = webhwp.read_only(st.db, id) and getattr(request.state, "role", "") != "dev"
        view_only = not form_lock and _access(request, f) == "view"
        ctx = {"f": f, "dept": webhwp.dept_of_path(_base(request), f["path"]),
               "folder": webhwp.folder_of(_base(request), f["path"]), "meta": webhwp.meta(st.db, id),
               "readonly": form_lock or view_only, "readonly_why": ("공통 양식" if webhwp.locked(st.db, id) else "원본 문서") if form_lock else ("읽기만 공유" if view_only else "")}
        via = _via_project(request, f)                     # 다른 부서 문서를 프로젝트 공유로 연 것 — 돌아갈 곳은 그 프로젝트
    else:
        folder = _check_dept(request, dept, folder)
        ctx = {"f": None, "dept": dept, "folder": folder, "meta": {}, "readonly": False, "readonly_why": ""}
        via = None
    ctx["back"] = "/project/%d" % int(via["id"]) if via else _where(ctx["dept"], ctx["folder"])
    ctx["back_label"] = "프로젝트" if via else "문서함"
    ctx["copy_at"] = _copy_at(request) if ctx["readonly"] else {"dept": "", "folder": ""}   # 「복사해 쓰기」 창이 처음 여는 곳
    if view and id is not None and not ctx["readonly"]:      # 읽기 전용 대화 옆 문서 창 — 고칠 권한이 있어도 거기서는 보기만(12-14)
        ctx["readonly"], ctx["readonly_why"] = True, "읽기 전용"
    ctx["embed"] = bool(embed)                              # 채팅 문서 창 안 — 「문서함」 돌아가기는 빼고 새 창 열기는 창 머리줄에
    return st.templates.TemplateResponse(request, "hwp_edit.html", {"request": request, **ctx, "status": webhwp.status()})


@router.post("/hwp/new")
async def hwp_new_save(request: Request, dept: str = "", title: str = "", folder: str = ""):
    """새 문서 첫 저장 — 본문 바이트(HWPX)를 부서 디렉터리에 들이고 id 를 돌려준다."""
    _need_staff(request)
    folder = _check_dept(request, dept, folder)
    data = await _body(request)
    if data[:2] != b"PK":
        raise HTTPException(400, "한글(HWPX) 파일이 아닙니다")
    _not_into_readonly(request, dept, folder)
    fid = webhwp.add(request.app.state.db, _base(request), dept, f"{(title or '새 문서').strip()[:60]}.hwpx", data,
                     owner=getattr(request.state, "user", ""), source="new", folder=folder)
    _touch(request, dept, folder)
    return {"ok": True, "id": fid, "url": f"{EDIT_PAGE}?id={fid}"}


@router.get("/hwp/{fid}/file")
def hwp_file(request: Request, fid: int):
    _need_staff(request)
    f = _file(request, fid)
    from zzaimy.app import webhwp_coedit
    webhwp_coedit.fresh(request.app.state.db, _base(request), fid)       # 공동 편집 칸 글을 먼저 파일에 — 여는 판이 최신
    try:                                                                  # 고칠 수 있는 사람이 열면 칸 밖 문단도 칸으로(문서 전체 공동 편집, 10-26)
        _writable(request, fid)
        if Path(f["path"]).exists() and not isinstance((webhwp.meta(request.app.state.db, fid) or {}).get("paper"), dict):   # 논문은 목차·쪽 번호를 XML 로 고쳐 써 뺀다
            webhwp_coedit.wrap_paras(request.app.state.db, _base(request), fid, Path(f["path"]), getattr(request.state, "user", ""))
    except HTTPException:
        pass
    f = webhwp.get(request.app.state.db, fid) or f
    p = Path(f["path"])
    if not p.exists():
        raise HTTPException(404, "파일이 없습니다")
    return Response(p.read_bytes(), media_type="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_q(p.name)}", "Cache-Control": "no-store"})


@router.get("/hwp/{fid}/raw")
def hwp_raw(request: Request, fid: int):
    """대화 첨부용 — 열 수 있는 문서의 지금 파일을 그대로 받는다. /file 과 달리 공동 편집 칸 정리(파일 고쳐 쓰기)를 하지 않는다(12-15 「문서함에서 첨부」)."""
    _need_staff(request)
    f = _file(request, fid)
    from zzaimy.app import webhwp_coedit
    webhwp_coedit.fresh(request.app.state.db, _base(request), fid)       # 공동 편집 중인 글까지 — 받는 판이 최신
    f = webhwp.get(request.app.state.db, fid) or f
    p = Path(f["path"])
    if not p.exists():
        raise HTTPException(404, "파일이 없습니다")
    return Response(p.read_bytes(), media_type="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_q(p.name)}", "Cache-Control": "no-store"})


@router.get("/api/hwp/{fid}/versions")
def hwp_versions(request: Request, fid: int):
    """남은 앞 판 목록(새 것부터) — 저장할 때 .판/ 에 남긴 것. 문서를 열 수 있는 사람만."""
    _need_staff(request)
    f = _file(request, fid)
    return {"id": fid, "name": f["name"], "versions": webhwp.versions(f)}


@router.get("/hwp/{fid}/versions/{name}")
def hwp_version_file(request: Request, fid: int, name: str):
    """앞 판 하나 내려받기 — 이 문서의 판 이름만."""
    _need_staff(request)
    f = _file(request, fid)
    p = webhwp.version_path(f, name)
    if p is None or not p.exists():
        raise HTTPException(404, "그 판이 없습니다")
    return Response(p.read_bytes(), media_type="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_q(p.name)}", "Cache-Control": "no-store"})


@router.post("/hwp/{fid}/save")
async def hwp_save(request: Request, fid: int, quiet: int = 0):
    """기안기에서 받은 HWPX 를 그대로(본문 바이트) 저장 — 앞 판은 .판/ 으로.
    quiet=1 은 서식 고침을 파일에 남기는 저장(10-26) — 다른 화면은 서식을 이미 칸 길로 받았으므로 「문서 저장」 알림(새 판 다시 불러오기)을 내지 않는다."""
    _need_staff(request)
    f = _file(request, fid)
    _writable(request, fid)
    data = await _body(request)
    from starlette.concurrency import run_in_threadpool
    from zzaimy.app import webhwp_coedit as ce
    db, user = request.app.state.db, getattr(request.state, "user", "")

    base_sha = (request.headers.get("x-base-sha") or "").strip().lower()

    def run():
        # 칸 글은 공동 편집 표가 정답 — 이 판에 표의 칸 글을 덮어 써 저장한다(다른 사람이 동시에 쓴 칸이 사라지지 않게)
        with ce.file_lock(fid):
            cur = Path(webhwp.get(db, fid)["path"])
            old_bytes = cur.read_bytes() if cur.exists() else b""
            if base_sha and old_bytes:
                # 내가 연 판 뒤에 다른 사람이 문서 전체를 새로 저장했다 — 그대로 덮으면 그 사람이 칸 밖에 쓴 글이 사라진다(11-10 9명 동시 실측).
                # 덮지 않고 알린다: 화면은 세 판 합치기(/rescue)로 내 칸 밖 고침만 지금 판에 옮긴다. 서식만 남기는 조용한 저장(quiet)도 같다 —
                # 다른 사람 판 위에 옛 판 전체를 덮었다(11-10)
                if hashlib.sha256(old_bytes).hexdigest() != base_sha:
                    raise _Stale()
            if _wiped(old_bytes, data, quiet=bool(quiet)):
                raise _Wiped()
            own = ce.own_changes(db, fid, data, user) if not quiet else {}
            new, done, versions = ce.overlay(db, fid, data, keep_author=user if not quiet else "")
            wrapped = 0
            if not quiet and not isinstance((webhwp.meta(db, fid) or {}).get("paper"), dict):
                try:                                       # 구조 저장 — 새로 생긴 칸 밖 문단은 칸으로, 같은 이름 칸은 새 이름으로(10-26 일반 편집 모드)
                    from zzaimy.app import webhwp_fields as wf
                    new, wrapped = wf.wrap_rest(new, limit=int(ce.conf(db, "para_wrap_max")))
                except Exception:
                    wrapped = 0
            p_ = webhwp.save(db, _base(request), fid, new, user=user, quiet=bool(quiet))
            ce._mark_committed(db, fid, versions)
            if own:                                        # 저장한 사람의 칸은 파일이 정답 — DB 칸 글도 맞춘다(뒤이은 써 넣기가 되돌리지 않게)
                from zzaimy.app import webhwp_write as ww
                vals = ww.field_values(new)
                ce.put(db, fid, user, {k: vals[k] for k in own if k in vals}, client=f"{user}:save")
                ce._mark_committed(db, fid, {k: v["version"] for k, v in ce.state(db, fid, list(own), with_text=False).items()})
        return p_, new, done, wrapped
    try:
        p, data, merged, wrapped = await run_in_threadpool(run)
    except _Stale:
        raise HTTPException(409, "stale: 연 뒤에 다른 사람이 새 판을 저장했습니다")
    except _Wiped:
        raise HTTPException(409, "wiped: 본문 대부분이 빈 판이라 저장하지 않았습니다. 문서를 다시 열어 주세요")
    except ValueError as e:
        raise HTTPException(400, str(e))
    _touch(request, webhwp.dept_of_path(_base(request), f["path"]), webhwp.folder_of(_base(request), f["path"]))
    return {"ok": True, "name": p.name, "size": len(data), "merged": merged, "wrapped": wrapped,
            "sha": hashlib.sha256(Path(p).read_bytes()).hexdigest() if Path(p).exists() else ""}


class _Wiped(Exception):
    """저장하려는 판이 본문을 거의 잃었다 — 불러오는 도중이거나 깨진 편집기 내용."""


def _plain_len(raw: bytes) -> int:
    """HWPX 본문 글자 수(태그 뺀 글) — 읽지 못하거나 한도를 넘으면 -1. 풀기는 합치기와 같은 한도(항목 수·압축률·실제로 풀린 양)로(압축 폭탄)."""
    from zzaimy.app import webhwp_merge as wm
    try:
        _z, secs, _h = wm._sections(raw)
    except Exception:
        return -1
    return sum(len(t.strip()) for x in secs.values() for t in re.findall(r"<hp:t(?:\s[^>]*)?>([^<]*)</hp:t>", x))


def _wiped(old: bytes, new: bytes, quiet: bool = False) -> bool:
    """본문이 넉넉하던 문서(300자 넘게)를 빈 판으로 덮는 저장은 사고로 본다 — 불러오는 도중의 빈 편집기 내용이 파일을 덮은 일(11-10 9명 시험, 본문 2만8천 자 → 0자).
    서식만 남기는 조용한 저장은 본문을 크게 바꿀 일이 없어 5% 아래로 줄어도 거절한다. 사람이 누른 저장은 글이 한 자라도 있으면 그대로(양식을 비우고 새로 쓰기)."""
    if not old or not new:
        return False
    a, b = _plain_len(old), _plain_len(new)
    if a <= 300 or b < 0:
        return False
    return b < a * 0.05 if quiet else b == 0


class _Stale(Exception):
    """저장하려는 문서의 바탕 판이 지금 파일과 다르다(그 사이 다른 사람이 새 판을 저장)."""


@router.post("/hwp/{fid}/rescue")
async def hwp_rescue(request: Request, fid: int):
    """칸 밖 고침 살리기(11-10) — 다른 사람이 문서 틀을 고쳐 새 판을 저장해 내 화면을 다시 열어야 할 때, 내 화면이 칸 밖에 쓴 글을
    세 판(base=내가 연 판, mine=내 화면, theirs=지금 파일)으로 합쳐 지금 판에 옮긴다. 옮기지 못한 글은 충돌 사본(webhwp_conflicts)으로 남기고
    돌려준다 — 어떤 경우에도 소리 없이 버리지 않는다. 다른 사람이 문서 틀을 쥐고 있으면 기다리라고 돌려준다(그 사람 저장이 덮지 않게)."""
    _need_staff(request)
    f = _file(request, fid)
    if webhwp.read_only(request.app.state.db, fid) and getattr(request.state, "role", "") != "dev":
        raise HTTPException(403, "공통 양식은 관리자만 고칩니다")
    _not_view_only(request, fid)                      # 문서 틀 잠금은 아래에서 「기다림」 으로 돌려준다(_writable 의 409 대신)
    form = await request.form()
    try:
        base_b = await form["base"].read()
        mine_b = await form["mine"].read()
    except Exception:
        raise HTTPException(400, "base·mine 두 판이 필요합니다")
    if len(base_b) > MAX_BYTES or len(mine_b) > MAX_BYTES:
        raise HTTPException(413, "파일이 너무 큽니다")
    from starlette.concurrency import run_in_threadpool
    from zzaimy.app import webhwp_coedit as ce
    from zzaimy.app import webhwp_merge as wm
    db, user = request.app.state.db, getattr(request.state, "user", "")
    holder = webhwp.lock_holder(db, fid)
    if holder.get("user") and holder["user"] != user:
        return {"ok": False, "wait": True, "by": holder["user"],
                "by_name": webhwp.display_name(db, holder["user"], getattr(request.app.state, "accounts", None))}

    def run():
        import time as _t
        with ce.file_lock(fid):
            cur = Path(webhwp.get(db, fid)["path"])
            theirs = cur.read_bytes()
            merged, rep = wm.merge_outside(base_b, mine_b, theirs)
            saved = False
            if merged is not None:
                try:
                    from zzaimy.app import webhwp_fields as wf
                    merged, _w = wf.wrap_rest(merged, limit=int(ce.conf(db, "para_wrap_max")))
                except Exception:
                    pass
                webhwp.save(db, _base(request), fid, merged, user=user)
                saved = True
            lost = [t for t in rep.get("lost") or [] if t]
            if rep.get("error"):                           # 한도 초과·못 푸는 판 — 합치지 않았다. 글은 내 화면이 사본으로 남기고, 여기엔 그 사실을 남긴다
                lost = []
                rec = f"(칸 밖 글을 자동으로 옮기지 못함: {rep['error']}) 내 화면의 판은 그 사람 브라우저 사본으로 남겼습니다"
            else:
                rec = "\n".join(lost)
            if lost or rep.get("error"):
                ce.ensure(db)
                with db._conn() as conn:
                    conn.execute("INSERT INTO webhwp_conflicts (fid, field, user_id, base_version, server_version, text, reason, at)"
                                 " VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (int(fid), "(칸 밖)", user, 0, 0, rec, "struct", _t.time()))
        return saved, rep, lost
    saved, rep, lost = await run_in_threadpool(run)
    if saved:
        _touch(request, webhwp.dept_of_path(_base(request), f["path"]), webhwp.folder_of(_base(request), f["path"]))
    if rep.get("error"):
        return {"ok": False, "keep": True, "saved": False, "moved": 0, "lost": [], "error": rep["error"]}
    return {"ok": True, "saved": saved, "moved": int(rep.get("moved") or 0), "lost": lost,
            "skipped_deletes": int(rep.get("skipped_deletes") or 0), "error": rep.get("error", "")}


_STATIC_EDITOR = re.compile(r"\.(js|css|wasm|data|svg|png|jpg|gif|woff2?|ttf|otf|eot|cur|ico|bmp)$", re.I)   # 기안기 정적 파일(경로 끝 확장자) — 커서 그림(.cur)도: 열 때마다 수백 번 다시 묻던 것(10-27)
_GZIP_EDITOR = re.compile(r"\.(js|css|wasm|data|svg)$", re.I)                  # 압축이 듣는 것(그림·woff2 는 이미 압축됨). 수식 글꼴 묶음 .data 32MB → 17MB(11-10)
_GZ_CACHE: dict[bytes, bytes] = {}
# 여럿이 나눠 쓸 수 있는 기안기 정적 자산 — 편집기 배포물 폴더의 정해진 확장자만, 쿼리는 비었거나 판 번호뿐(11-10 보안 검토).
# 문서 내려받기·변환·API(경로에 확장자가 없거나 배포물 폴더 밖)와 문서·사용자·세션 값이 쿼리에 실린 요청은 절대 담지 않는다
_SHARED_DIRS = ("js/", "css/", "wasm/", "img/", "image/", "images/", "font/", "fonts/", "lib/", "commonFrame/", "resources/", "res/")
_SHARED_EXT = re.compile(r"\.(js|css|wasm|data|svg|png|jpg|gif|woff2?|ttf|otf|eot|cur|ico|bmp)$", re.I)
_SHARED_QUERY = re.compile(r"^(?:v=)?[0-9][0-9.]{0,31}$")


def _shared_static(raw: str, query: str) -> bool:
    if not _SHARED_EXT.search(raw) or not raw.startswith(_SHARED_DIRS):
        return False
    return query == "" or bool(_SHARED_QUERY.match(query))



def _gzipped(body: bytes) -> bytes:
    """기안기 정적 파일의 gzip 본 — 받은 내용의 해시(sha256)마다 한 번 만든다. 경로·ETag·쿼리로 기억하지 않아 다른 응답과 섞일 수 없다
    (같은 내용이면 같은 압축본). 모두 합쳐 80MB 를 넘으면 비운다."""
    import gzip
    import hashlib
    key = hashlib.sha256(body).digest()
    got = _GZ_CACHE.get(key)
    if got is None:
        got = gzip.compress(body, compresslevel=6)
        if sum(len(v) for v in _GZ_CACHE.values()) + len(got) > 80 * 1024 * 1024:
            _GZ_CACHE.clear()
        _GZ_CACHE[key] = got
    return got


@router.get("/webhwp-prefetch")
def webhwp_prefetch(request: Request):
    """편집기 정적 파일 미리 받기 목록 — 교직원 화면이 남는 시간에 받아 브라우저 캐시에 둔다(처음 한글 문서를 열 때 기다리지 않게, 11-10).
    판(version)이 바뀌면 다시 받는다."""
    _need_staff(request)
    from zzaimy.app.webhwp_static_cache import CACHE as _sc
    if _sc._disk is None:
        _sc.set_dir(_base(request))
    st = webhwp.status()
    urls = ["/webhwpctrl/" + k for k in _sc.largest(40)] if st.get("ok") else []
    return {"version": st.get("version", ""), "urls": urls}


@router.api_route("/webhwpctrl/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "HEAD", "OPTIONS"])
async def webhwp_proxy(request: Request, path: str):
    """기안기 서버로 그대로 넘긴다 — 교직원·관리자만(인증은 앱 단계에서 이미)."""
    _need_staff(request)
    import httpx
    from urllib.parse import quote, unquote
    # 기안기 앱(/webhwpctrl/) 밖으로 나가지 못하게 — ../ 나 인코딩한 ../, 역슬래시로 관리 화면·다른 앱에 닿는 길을 막는다
    raw = unquote(path)
    if raw.startswith("/") or "\\" in raw or any(seg in ("..", ".") for seg in raw.split("/")):
        raise HTTPException(400, "올바르지 않은 경로입니다")
    url = f"{webhwp.base_url()}/webhwpctrl/{quote(raw, safe='/-._~')}"
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP}
    # 플랫폼 로그인 쿠키(zz_session)는 기안기 서버에 넘기지 않는다 — 기안기 자기 세션 쿠키만
    jar = "; ".join(f"{k}={v}" for k, v in request.cookies.items() if k != "zz_session")
    if jar:
        headers["cookie"] = jar
    body = await _body(request)
    if request.method == "GET" and _shared_static(raw, request.url.query):
        # 편집기 정적 파일은 (경로·쿼리)마다 한 번만 받아 메모리·디스크에 둔다 — 여럿이 동시에 처음 열어도 기안기 서버·압축을 한 번만(11-10 9명 동시 85초)
        from zzaimy.app.webhwp_static_cache import CACHE as _sc
        if _sc._disk is None:
            _sc.set_dir(_base(request))
        params = list(request.query_params.multi_items())

        async def _fetch():
            async with httpx.AsyncClient(timeout=120) as client:
                rr = await client.get(url, params=params, headers={k: v for k, v in headers.items() if k.lower() not in ("range", "if-none-match", "if-modified-since")})
            return rr.status_code, dict(rr.headers), rr.content

        try:
            ver = webhwp.status().get("version", "")
            ent = (await _sc.get(_sc.key(raw, request.url.query), ver, _fetch,
                                 lambda b: bool(_GZIP_EDITOR.search(raw)) and len(b) > 4096)) if ver else None
        except httpx.HTTPError:
            raise HTTPException(503, "웹 한글 기안기 서버에 연결하지 못했습니다")
        if ent is not None:
            out = dict(ent.headers)
            out["Cache-Control"] = "private, max-age=604800"
            content = ent.body
            if ent.gz is not None and "gzip" in request.headers.get("accept-encoding", ""):
                content = ent.gz
                out["Content-Encoding"] = "gzip"
                out["Vary"] = "Accept-Encoding"
            return Response(content, status_code=200, headers=out)
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            r = await client.request(request.method, url, params=list(request.query_params.multi_items()),
                                     headers=headers, content=body)
    except httpx.HTTPError:
        raise HTTPException(503, "웹 한글 기안기 서버에 연결하지 못했습니다")
    out = {k: v for k, v in r.headers.items() if k.lower() not in _HOP and k.lower() != "set-cookie"}
    # 기안기 서버는 모든 파일을 no-cache 로 보내 문서를 열 때마다 wasm(13MB)·앱 스크립트(5MB)를 다시 받았다(느린 연결에서 1분 넘게).
    # 편집기 판(13.82.0.208)에 묶인 정적 파일만 하루 동안 이 브라우저에 둔다(private — 로그인한 교직원만 받는 파일). 문서·API 는 그대로
    content = r.content
    if request.method == "GET" and r.status_code == 200 and _STATIC_EDITOR.search(raw):
        out = {k: v for k, v in out.items() if k.lower() not in ("cache-control", "pragma", "expires")}
        out["Cache-Control"] = "private, max-age=604800"   # 판 번호(?13.82…)가 바뀌면 새 주소라 일주일 둬도 된다
        # 기안기 서버는 압축하지 않는다 — 큰 글·wasm 은 gzip 으로(수식 wasm 13MB → 7MB). 압축본은 내용 해시마다 한 번 만들어 둔다
        if (_GZIP_EDITOR.search(raw) and "gzip" in request.headers.get("accept-encoding", "")
                and not any(k.lower() == "content-encoding" for k in out) and len(content) > 4096):
            from starlette.concurrency import run_in_threadpool
            content = await run_in_threadpool(_gzipped, content)   # 큰 파일 압축이 이벤트 루프를 막지 않게
            out = {k: v for k, v in out.items() if k.lower() != "content-length"}
            out["Content-Encoding"] = "gzip"
            out["Vary"] = "Accept-Encoding"
    # 기안기 안쪽 창(hwpctrlmain.html)에도 큰 파일 저장소(editor-cache.js)를 — 수식 엔진 wasm(6.9MB)은 이 안쪽 창이 받는데
    # 바깥 화면에만 걸려 있어, 한 번 연 브라우저도 열 때마다 다시 받아 12초가 걸렸다(11-16 「항상 문서 여는 게 느려」)
    if (request.method == "GET" and r.status_code == 200 and raw.endswith("hwpctrlmain.html")
            and "html" in r.headers.get("content-type", "") and b"editor-cache.js" not in content):
        from pathlib import Path as _P
        try:
            v = int((_P(__file__).parent / "static" / "editor-cache.js").stat().st_mtime)
        except OSError:
            v = 0
        tag = f'<script src="/static/editor-cache.js?v={v}"></script>'.encode()
        m_ = re.search(rb"<head[^>]*>", content, re.I)
        if m_:
            content = content[:m_.end()] + tag + content[m_.end():]
            out = {k: v_ for k, v_ in out.items() if k.lower() not in ("content-length", "content-encoding")}
    resp = Response(content, status_code=r.status_code, headers=out)
    for c in r.headers.get_list("set-cookie"):          # 기안기 세션 쿠키는 경로를 /webhwpctrl 로 두고 그대로 넘긴다
        resp.headers.append("set-cookie", c)
    return resp
