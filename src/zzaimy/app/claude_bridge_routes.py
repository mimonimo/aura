"""내 Claude 구독 연결 경로 — 설정 화면의 열쇠·범위, 연결 프로그램의 일감 묻기·답 돌려주기(app/claude_bridge)."""
from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from zzaimy.app import claude_bridge as cb

router = APIRouter()


def _me(request: Request) -> str:
    return getattr(request.state, "user", "") or ""


def _bridge_user(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    tok = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    accts = getattr(request.app.state, "accounts", {}) or {}
    users = [u for u, a in accts.items() if (a or {}).get("active", True)]
    return cb.user_of_token(request.app.state.db, tok, users)


@router.post("/settings/claude/token")
def claude_token(request: Request):
    """열쇠를 새로 만든다 — 화면에 한 번만 보인다(서버에는 해시만)."""
    me = _me(request)
    if not me or getattr(request.state, "role", "") == "student":
        return RedirectResponse("/settings", status_code=303)
    tok = cb.new_token(request.app.state.db, me)
    request.app.state.claude_token_once = {**(getattr(request.app.state, "claude_token_once", {}) or {}), me: tok}
    return RedirectResponse("/settings?s=ai#myClaude", status_code=303)


# ── 연결 프로그램 로그인(12-12 사용자 「로그인 할 수 있도록」) — 키를 화면에서 옮겨 적지 않게: 프로그램이 짝 번호를 받고,
#    사용자가 브라우저에서(로그인한 계정으로) 승인하면 그 계정 키가 프로그램으로 바로 간다. 짝 번호는 10분, 키는 한 번만 내준다.
_PAIR_TTL = 600.0
_PAIR_MAX = 50


def _pairs(request: Request) -> dict:
    import time as _t
    st = request.app.state
    d = getattr(st, "claude_pairs", None)
    if d is None:
        d = st.claude_pairs = {}
    now = _t.time()
    for k in [k for k, v in d.items() if now - v["at"] > _PAIR_TTL]:
        d.pop(k, None)
    return d


@router.post("/api/claude-bridge/pair/start")
def pair_start(request: Request):
    import secrets as _s, time as _t
    d = _pairs(request)
    if len(d) >= _PAIR_MAX:
        return JSONResponse({"detail": "잠시 뒤 다시"}, status_code=429)
    pid = _s.token_urlsafe(24)
    code = "".join(_s.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
    ip = request.client.host if request.client else ""
    d[pid] = {"code": code, "at": _t.time(), "token": None, "user": "", "ip": ip}
    # 주소에 번호를 싣지 않는다 — 남이 받은 번호를 링크로 보내 승인을 낚지 못하게, 승인하는 사람이 프로그램 창의 번호를 직접 넣는다(보안 검토 12-12)
    return {"pair": pid, "code": code, "path": "/claude/connect", "ttl": int(_PAIR_TTL)}


@router.get("/api/claude-bridge/pair/poll")
def pair_poll(request: Request, pair: str = ""):
    d = _pairs(request)
    v = d.get(pair)
    if not v:
        return JSONResponse({"detail": "없거나 지난 짝 번호"}, status_code=404)
    if not v["token"]:
        return Response(status_code=204)
    d.pop(pair, None)                                       # 키는 한 번만
    return {"token": v["token"], "user": v["user"]}


def _pair_by_code(request: Request, code: str):
    code = (code or "").strip().upper()
    return next(((k, v) for k, v in _pairs(request).items() if v["code"] == code and not v["token"]), (None, None))


def _same_origin(request: Request) -> bool:
    from urllib.parse import urlparse
    src = request.headers.get("origin") or request.headers.get("referer") or ""
    return bool(src) and urlparse(src).netloc == request.url.netloc


_CSS = ("<style>body{font-family:Pretendard,'Malgun Gothic',sans-serif;background:#f3f5f9;margin:0;display:flex;min-height:100vh;align-items:center;justify-content:center}"
        ".c{background:#fff;border-radius:14px;padding:28px 32px;box-shadow:0 4px 20px #0001;max-width:440px}input{font:700 20px monospace;letter-spacing:3px;width:12em;padding:6px 8px}"
        "button{background:#1f3a6b;color:#fff;border:0;border-radius:8px;padding:10px 18px;font-size:14px;cursor:pointer;margin-left:6px}.t{color:#667;font-size:13px}</style>")


def _page(body: str) -> Response:
    return Response(f"<!doctype html><meta charset='utf-8'><title>Claude 연결</title>{_CSS}<div class='c'>{body}</div>", media_type="text/html")


@router.get("/claude/connect")
def pair_page(request: Request, err: str = ""):
    from html import escape
    me = _me(request)
    if not me or getattr(request.state, "role", "") == "student":
        return RedirectResponse("/settings", status_code=303)
    msg = "<p style='color:#b42318'>번호가 맞지 않거나 10분이 지났습니다.</p>" if err else ""
    return _page("<h3>이 PC 의 Claude 구독 연결</h3>"
                 "<p>내 PC 에서 직접 띄운 연결 프로그램 창의 번호를 넣으세요. 남이 보낸 번호는 넣지 않습니다.</p>" + msg +
                 f"<form method='post' action='/claude/connect'><input name='code' maxlength='8' autocomplete='off' autofocus required><button>승인</button></form>"
                 f"<p class='t'>승인하면 계정 <b>{escape(me)}</b> 의 연결 키가 새로 만들어져 그 PC 로 갑니다(옛 키는 무효).</p>")


@router.post("/claude/connect")
def pair_approve(request: Request, code: str = Form("")):
    import time as _t
    from html import escape
    me = _me(request)
    if not me or getattr(request.state, "role", "") == "student":
        return RedirectResponse("/settings", status_code=303)
    if not _same_origin(request):
        return Response("다른 곳에서 온 승인은 받지 않습니다.", status_code=403)
    pid, v = _pair_by_code(request, code)
    if not v:
        return RedirectResponse("/claude/connect?err=1", status_code=303)
    v["token"] = cb.new_token(request.app.state.db, me)
    v["user"] = me
    when = _t.strftime("%H:%M:%S", _t.localtime(v["at"]))
    return _page(f"<h3>연결했습니다</h3><p class='t'>요청한 PC {escape(v.get('ip') or '')} · {when} 시작</p>"
                 "<p>이 창은 닫아도 됩니다. <a href='/settings?s=ai#myClaude'>설정으로</a></p>")


@router.post("/settings/claude/scope")
def claude_scope(request: Request, scope: str = Form("off"), model: str = Form(""), pick: str = Form("")):
    """「AI 모델」 고르기 — pick: 「default」(기본 서버) · 「conn:연결 id」(관리자가 허용한 다른 서버) · 「claude:범위」(내 Claude).
    예전 꼴(scope 만)도 받는다. 학생 계정은 고르지 않는다(보안 검토 12-10)."""
    me = _me(request)
    if me and getattr(request.state, "role", "") != "student":
        from zzaimy.app import user_llm
        db = request.app.state.db
        if pick.startswith("conn:"):
            user_llm.set_choice(db, me, pick[5:])
            cb.set_scope(db, me, "off", model)
        elif pick.startswith("claude:"):
            user_llm.set_choice(db, me, "")
            cb.set_scope(db, me, pick[7:], model)
        elif pick == "default":
            user_llm.set_choice(db, me, "")
            cb.set_scope(db, me, "off", model)
        else:
            cb.set_scope(db, me, scope, model)
    return RedirectResponse("/settings?s=ai&ok=" + "저장했습니다" + "#myClaude", status_code=303)


@router.post("/settings/claude/revoke")
def claude_revoke(request: Request):
    me = _me(request)
    if me:
        cb.revoke(request.app.state.db, me)
    return RedirectResponse("/settings?s=ai#myClaude", status_code=303)


@router.get("/api/claude-bridge/next")
def bridge_next(request: Request, wait: float = 25.0):
    user = _bridge_user(request)
    if not user:
        return JSONResponse({"detail": "bad token"}, status_code=401)
    job = cb.next_job(user, wait)
    return JSONResponse(job) if job else Response(status_code=204)


@router.post("/api/claude-bridge/result")
async def bridge_result(request: Request):
    user = _bridge_user(request)
    if not user:
        return JSONResponse({"detail": "bad token"}, status_code=401)
    body = await request.body()
    if len(body) > cb.MAX_RESULT + 65536:
        return JSONResponse({"detail": "too large"}, status_code=413)
    try:
        import json
        data = json.loads(body or b"{}")
    except ValueError:
        return JSONResponse({"detail": "bad json"}, status_code=400)
    ok = cb.put_result(user, str(data.get("id") or ""), data if isinstance(data, dict) else {})
    return JSONResponse({"ok": ok}, status_code=200 if ok else 404)


# ---- AURA MCP 서버(app/mcp_server) — 계정 열쇠로 그 계정이 볼 수 있는 문서·프로젝트를 읽고, 기안기 문서함(app/webhwp_mcp)을 읽고 고친다 ----

from zzaimy.app import mcp_server as _mcp  # noqa: E402
from zzaimy.app import webhwp_mcp as _wm  # noqa: E402


@router.post("/settings/mcp/token")
def mcp_token(request: Request):
    me = _me(request)
    if not me or getattr(request.state, "role", "") == "student":
        return RedirectResponse("/settings", status_code=303)
    tok = _mcp.new_token(request.app.state.db, me)
    request.app.state.mcp_token_once = {**(getattr(request.app.state, "mcp_token_once", {}) or {}), me: tok}
    return RedirectResponse("/settings?s=links#myMcp", status_code=303)


@router.post("/settings/mcp/revoke")
def mcp_revoke(request: Request):
    me = _me(request)
    if me:
        _mcp.revoke(request.app.state.db, me)
    return RedirectResponse("/settings?s=links#myMcp", status_code=303)


@router.get("/mcp")
def mcp_get():
    return Response(status_code=405, headers={"Allow": "POST"})       # 서버가 먼저 보내는 스트림은 두지 않는다


@router.post("/mcp")
async def mcp_post(request: Request):
    auth = request.headers.get("authorization", "")
    tok = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    st = request.app.state
    accts = getattr(st, "accounts", {}) or {}
    users = [u for u, a in accts.items() if (a or {}).get("active", True) and (a or {}).get("role") != "student"]
    user = _mcp.user_of_token(st.db, tok, users)
    if not user:
        return JSONResponse({"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
    body = await request.body()
    if len(body) > _wm.MAX_FILE_B64 * 4 // 3 + 1_000_000:          # 기안기 올리기(base64)까지
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "too large"}}, status_code=413)
    try:
        import json as _json
        msg = _json.loads(body or b"null")
    except ValueError:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, status_code=400)
    from pathlib import Path as _P
    ctx = _mcp.Ctx(st.db, getattr(st, "data_dir", None) or _P(getattr(st, "db_path", ".")).parent, user, accts.get(user) or {},
                   app_state=st)
    import anyio
    if isinstance(msg, list):
        outs = [o for o in [await anyio.to_thread.run_sync(_mcp.handle, ctx, m) for m in msg[:20]] if o is not None]
        return JSONResponse(outs) if outs else Response(status_code=202)
    out = await anyio.to_thread.run_sync(_mcp.handle, ctx, msg)
    return JSONResponse(out) if out is not None else Response(status_code=202)


@router.post("/settings/claude/review")
def claude_review_toggle(request: Request, on: str = Form("")):
    """마무리 검수 담당 켜기·끄기 — 개발자 계정만. 켜면 이 계정의 연결이 모든 문서 작업을 검수한다(app/claude_review)."""
    from zzaimy.app import claude_review as cr
    me = _me(request)
    if me and getattr(request.state, "role", "") == "dev":
        cr.set_on(request.app.state.db, me, on in ("1", "on", "true"))
    return RedirectResponse("/settings?tab=ai", status_code=303)


def _result(r: dict) -> str:
    from html import escape
    if r.get("ok"):
        return "문제 없음"
    if r.get("error"):
        return escape(str(r["error"]))
    return f"{len(r.get('issues') or [])}건"


@router.get("/dev/final-reviews")
def claude_reviews_page(request: Request):
    """마무리 검수 기록 — 개발자 계정만(무엇을 짚었나·작업 방법 후보)."""
    from html import escape
    from pathlib import Path
    from zzaimy.app import claude_review as cr
    if getattr(request.state, "role", "") != "dev":
        return Response(status_code=404)
    base = Path(getattr(request.app.state, "data_dir", "."))
    rows = cr.recent(base, 200)
    st = cr.load(request.app.state.db)
    items = []
    for r in rows:
        iss = "".join(f"<li>{escape(x)}</li>" for x in (r.get("issues") or []))
        mth = "".join(f"<li>{escape(x)}</li>" for x in (r.get("methods") or []))
        items.append(
            f"<tr><td>{escape(str(r.get('at', '')))}</td><td>{escape(str(r.get('user', '')))}</td>"
            f"<td>{escape(str(r.get('request', ''))[:120])}</td>"
            f"<td>{_result(r)}</td>"
            f"<td><ul>{iss}</ul>{'<b>작업 방법</b><ul>' + mth + '</ul>' if mth else ''}</td><td>{escape(str(r.get('sec', '')))}초</td></tr>")
    html = ("<!doctype html><meta charset='utf-8'><title>마무리 검수 기록</title>"
            "<style>body{font-family:Pretendard,'Malgun Gothic',sans-serif;margin:24px;font-size:13px}table{border-collapse:collapse;width:100%}"
            "td,th{border:1px solid #ddd;padding:6px;vertical-align:top}th{background:#f3f5f9}ul{margin:0;padding-left:16px}</style>"
            f"<h2>마무리 검수 기록</h2><p>{'켜짐' if st.get('on') else '꺼짐'} · 연결 계정 {escape(str(st.get('reviewer') or '없음'))} · 최근 {len(rows)}건 · <a href='/dev/work-knowledge'>작업 방법 지식</a> · <a href='/settings?s=ai#myClaude'>설정</a></p>"
            "<table><tr><th>때</th><th>계정</th><th>요청</th><th>결과</th><th>고칠 점</th><th>걸린 시간</th></tr>" + "".join(items) + "</table>")
    return Response(html, media_type="text/html")
