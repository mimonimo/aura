"""웹 기안기 단독 앱 — AURA 의 기안기 라우터를 그대로 붙이고 로그인·설정·판·에이전트·MCP 만 더한다.

기존 라우터(webhwp_routes 등)는 request.state.user·role·dept 와 app.state.db·data_dir·accounts·templates·ctx 만 읽는다.
이 앱은 그 자리를 같은 이름으로 채운다. 화면 틀 base.html 은 이 패키지의 templates 를 먼저 찾아 바꿔 끼운다.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from zzaimy.app import webhwp
from zzaimy.webhwp_standalone import accounts as acc
from zzaimy.webhwp_standalone import config

log = logging.getLogger("zzaimy.webhwp_standalone")
COOKIE = "zz_session"              # 기안기 프록시가 한컴 서버로 넘기지 않는 이름(webhwp_routes.webhwp_proxy)
APP_DIR = Path(__file__).resolve().parents[1] / "app"
OPEN_PREFIX = ("/static/", "/api/claude-bridge/")
OPEN_PATHS = {"/login", "/mcp", "/healthz"}
SERVER = {"name": "webhwp", "title": "웹 기안기 문서함", "version": "1.0"}
INSTRUCTIONS = "웹 한글 기안기 문서함(부서 폴더·내 폴더)의 문서를 찾고 읽고 고치는 도구. 내 계정이 열 수 있는 문서만 보이고, 쓰기는 고칠 수 있는 문서만."


def _asset_version() -> str:
    try:
        d = APP_DIR / "static"
        return str(int(max(p.stat().st_mtime for p in d.rglob("*") if p.is_file())))
    except Exception:
        return "0"


def create_app(data_dir: Path | str, *, editor_url: str | None = None) -> FastAPI:
    data_dir = Path(data_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg = config.load(data_dir)
    if editor_url:
        cfg["editor_url"] = config.clean_url(editor_url)
        config.save(data_dir, cfg)
    config.apply(cfg)

    from zzaimy.app.db import Database
    db = Database(data_dir / "webhwp.db")
    accounts = acc.load(data_dir)
    first_pw = acc.ensure_admin(data_dir, accounts)

    app = FastAPI(title="웹 기안기", docs_url=None, redoc_url=None, openapi_url=None)
    st = app.state
    st.db, st.data_dir, st.db_path, st.accounts, st.config = db, data_dir, data_dir / "webhwp.db", accounts, cfg
    st.standalone = True
    st.first_admin_password = first_pw          # 시작할 때 한 번 알린다(__main__) — 화면에는 보이지 않는다

    from zzaimy.app import claude_bridge
    claude_bridge.install(db)

    templates = Jinja2Templates(directory=[str(Path(__file__).parent / "templates"), str(APP_DIR / "templates")])
    templates.env.globals.update(asset_v=_asset_version(), standalone=True, site=lambda: st.config.get("title") or "웹 기안기")
    st.templates = templates

    def person_name(uid: str | None, fallback: str | None = None) -> str:
        """화면에 보일 이름 — 계정 장부 이름, 없으면 아이디(AURA 의 person_name 과 같은 자리)."""
        return webhwp.display_name(db, uid or "", st.accounts) or (fallback or uid or "")
    st.person_name = person_name
    templates.env.globals["person_name"] = person_name

    def ctx(request: Request, extra: dict) -> dict:
        me = getattr(request.state, "user", "") or ""
        a = st.accounts.get(me) or {}
        return {"request": request, "me": me, "me_name": a.get("name") or me, "is_admin": a.get("role") == "dev",
                "status": webhwp.status(), **extra}
    st.ctx = ctx

    def save_accounts() -> None:
        acc.save(data_dir, st.accounts)
    st.save_accounts = save_accounts

    @app.middleware("http")
    async def auth(request: Request, call_next):
        path = request.url.path
        request.state.user = request.state.role = request.state.dept = request.state.demo = ""
        tok = request.cookies.get(COOKIE, "")
        uid = acc.session_user(db, tok) if tok else ""
        a = st.accounts.get(uid) if uid else None
        if a and a.get("active", True):
            request.state.user, request.state.role, request.state.dept = uid, a.get("role", "staff"), (a.get("dept") or "").strip()
        elif path not in OPEN_PATHS and not path.startswith(OPEN_PREFIX):
            if request.method == "GET" and "text/html" in (request.headers.get("accept") or "") and not path.startswith("/webhwpctrl/js"):
                return RedirectResponse("/login?next=" + quote(str(request.url.path) + ("?" + request.url.query if request.url.query else "")), status_code=303)
            return JSONResponse({"detail": "login-required"}, status_code=401)
        with webhwp.request_scope():
            return await call_next(request)

    _routes(app, st)

    from zzaimy.webhwp_standalone.mcp import router as mcp_router       # 이 앱의 /mcp — claude_bridge_routes 의 AURA /mcp 보다 먼저
    app.include_router(mcp_router)
    from zzaimy.app.webhwp_routes import router as r1
    from zzaimy.app.webhwp_coedit_routes import router as r2
    from zzaimy.app.webhwp_live_routes import router as r3
    from zzaimy.app.webhwp_export_routes import router as r4
    from zzaimy.app.claude_bridge_routes import router as r5            # 내 Claude 구독 연결 열쇠·범위·일감 묻기(/api/claude-bridge/*)
    for r in (r1, r2, r3, r4, r5):
        app.include_router(r)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
    return app


def _admin(request: Request) -> None:
    if getattr(request.state, "role", "") != "dev":
        raise HTTPException(403, "관리자만 바꿀 수 있습니다")


def _back(msg: str, ok: bool = True, anchor: str = "") -> RedirectResponse:
    return RedirectResponse(f"/settings?{'ok' if ok else 'err'}={quote(msg)}" + (f"#{anchor}" if anchor else ""), status_code=303)


def _routes(app: FastAPI, st) -> None:
    db = st.db

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "editor": webhwp.status()}

    @app.get("/")
    def home():
        return RedirectResponse("/hwp", status_code=303)

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request, next: str = "/hwp", err: str = ""):
        return st.templates.TemplateResponse(request, "standalone_login.html", {"request": request, "next": _local(next), "err": err})

    @app.post("/login")
    def login(request: Request, username: str = Form(""), pw: str = Form(""), next: str = Form("/hwp")):
        uid = (username or "").strip()
        if not acc.check(st.accounts, uid, pw):
            return RedirectResponse("/login?err=" + quote("아이디나 비밀번호가 맞지 않습니다") + "&next=" + quote(_local(next)), status_code=303)
        r = RedirectResponse(_local(next), status_code=303)
        r.set_cookie(COOKIE, acc.new_session(db, uid), httponly=True, samesite="lax", secure=request.url.scheme == "https",
                     max_age=acc.SESSION_DAYS * 86400)
        return r

    @app.post("/logout")
    def logout(request: Request):
        acc.end_session(db, request.cookies.get(COOKIE, ""))
        r = RedirectResponse("/login", status_code=303)
        r.delete_cookie(COOKIE)
        return r

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request, ok: str = "", err: str = ""):
        from zzaimy.app import claude_bridge as cb, mcp_server
        me = request.state.user
        once = (getattr(st, "mcp_token_once", {}) or {}).pop(me, "")
        claude_once = (getattr(st, "claude_token_once", {}) or {}).pop(me, "")
        acct_once = (getattr(st, "acct_pw_once", {}) or {}).pop(me, None)
        users = [{"id": u, "name": a.get("name") or "", "dept": a.get("dept") or "", "role": a.get("role", "staff"),
                  "role_label": acc.ROLES.get(a.get("role", "staff"), a.get("role", "")), "active": a.get("active", True)}
                 for u, a in sorted(st.accounts.items())]
        base = str(request.base_url).rstrip("/")
        return st.templates.TemplateResponse(request, "standalone_settings.html", st.ctx(request, {
            "cfg": config.public(st.config), "data_dir": str(st.data_dir), "users": users, "roles": acc.ROLES,
            "mcp": mcp_server.status(db, me), "mcp_token": once, "mcp_url": base + "/mcp",
            "claude": cb.status(db, me), "claude_token": claude_once, "claude_on": bool(st.config.get("claude_bridge", True)),
            "acct_once": acct_once, "ok": ok, "err": err}))

    @app.post("/settings/editor")
    def set_editor(request: Request, editor_url: str = Form(""), title: str = Form("")):
        _admin(request)
        try:
            st.config["editor_url"] = config.clean_url(editor_url)
        except ValueError as e:
            return _back(str(e), False, "editor")
        st.config["title"] = (title or "").strip()[:40] or config.DEFAULTS["title"]
        config.save(st.data_dir, st.config)
        config.apply(st.config)
        return _back("기안기 서버 주소를 저장했습니다", anchor="editor")

    @app.post("/settings/llm")
    def set_llm(request: Request, base_url: str = Form(""), model: str = Form(""), api_key: str = Form(""), clear_key: str = Form(""),
                claude_bridge: str = Form(""), agent_steps: int = Form(12)):
        _admin(request)
        llm = dict(st.config.get("llm") or {})
        if base_url.strip():
            try:
                llm["base_url"] = config.clean_url(base_url)
            except ValueError as e:
                return _back(str(e), False, "llm")
        else:
            llm["base_url"] = ""
        llm["model"] = model.strip()[:120]
        if clear_key:
            llm["api_key"] = ""
        elif api_key.strip():
            llm["api_key"] = api_key.strip()[:400]           # 비운 칸은 지금 열쇠를 그대로 둔다(화면에 다시 보이지 않으므로)
        st.config["llm"] = llm
        st.config["claude_bridge"] = bool(claude_bridge)
        st.config["agent_steps"] = max(3, min(int(agent_steps or 12), 40))
        config.save(st.data_dir, st.config)
        return _back("LLM 연결을 저장했습니다", anchor="llm")

    @app.post("/settings/accounts/add")
    def add_account(request: Request, uid: str = Form(""), name: str = Form(""), dept: str = Form(""), role: str = Form("staff")):
        _admin(request)
        uid = uid.strip()
        if uid in st.accounts:
            return _back("이미 있는 아이디입니다", False, "accounts")
        pw = acc.temp_password()
        try:
            st.accounts[uid] = acc.make(uid, pw, role, dept, name)
        except ValueError as e:
            return _back(str(e), False, "accounts")
        st.save_accounts()
        st.acct_pw_once = {**(getattr(st, "acct_pw_once", {}) or {}), request.state.user: {"uid": uid, "pw": pw}}
        return _back(f"「{uid}」 계정을 만들었습니다", anchor="accounts")

    @app.post("/settings/accounts/{uid}/reset")
    def reset_account(request: Request, uid: str):
        _admin(request)
        a = st.accounts.get(uid)
        if not a:
            return _back("없는 계정입니다", False, "accounts")
        pw = acc.temp_password()
        acc.set_password(a, pw)
        st.save_accounts()
        st.acct_pw_once = {**(getattr(st, "acct_pw_once", {}) or {}), request.state.user: {"uid": uid, "pw": pw}}
        return _back(f"「{uid}」 임시 비밀번호를 만들었습니다", anchor="accounts")

    @app.post("/settings/accounts/{uid}/edit")
    def edit_account(request: Request, uid: str, name: str = Form(""), dept: str = Form(""), role: str = Form("staff"), active: str = Form("")):
        _admin(request)
        a = st.accounts.get(uid)
        if not a or role not in acc.ROLES:
            return _back("없는 계정이거나 역할이 맞지 않습니다", False, "accounts")
        if uid == request.state.user and (role != "dev" or not active):
            return _back("내 관리자 권한은 여기서 뺄 수 없습니다", False, "accounts")
        a.update(name=name.strip()[:40], dept=dept.strip()[:40], role=role, active=bool(active))
        st.save_accounts()
        return _back(f"「{uid}」 계정을 고쳤습니다", anchor="accounts")

    @app.post("/settings/password")
    def change_password(request: Request, current: str = Form(""), new: str = Form("")):
        me = request.state.user
        if not acc.check(st.accounts, me, current):
            return _back("지금 비밀번호가 맞지 않습니다", False, "me")
        try:
            acc.set_password(st.accounts[me], new)
        except ValueError as e:
            return _back(str(e), False, "me")
        st.save_accounts()
        return _back("비밀번호를 바꿨습니다", anchor="me")

    @app.get("/agent", response_class=HTMLResponse)
    def agent_page(request: Request, id: int | None = None):
        from zzaimy.app import webhwp_mcp
        scope = webhwp_mcp.Scope(st, request.state.user, st.accounts.get(request.state.user) or {})
        f = scope.file(id) if id else None
        return st.templates.TemplateResponse(request, "standalone_agent.html", st.ctx(request, {
            "f": f, "has_llm": bool((st.config.get("llm") or {}).get("base_url")), "claude_on": bool(st.config.get("claude_bridge", True))}))

    @app.get("/api/standalone/find")
    def find_docs(request: Request, q: str = ""):
        from zzaimy.app import webhwp_mcp
        scope = webhwp_mcp.Scope(st, request.state.user, st.accounts.get(request.state.user) or {})
        if not scope.staff():
            raise HTTPException(403, "쓸 수 없는 계정입니다")
        items = webhwp_mcp.find(scope, q, 20)
        return {"items": [{**x, "where": " / ".join(y for y in (x["dept"], x["folder"]) if y)} for x in items]}

    @app.post("/api/hwp/{fid}/agent")
    async def agent_run(request: Request, fid: int):
        from starlette.concurrency import run_in_threadpool
        from zzaimy.app import webhwp_mcp
        from zzaimy.webhwp_standalone import agent
        try:
            body = json.loads((await request.body()) or b"{}")
        except ValueError:
            raise HTTPException(400, "JSON 이 아닙니다")
        scope = webhwp_mcp.Scope(st, request.state.user, st.accounts.get(request.state.user) or {})
        if not scope.staff():
            raise HTTPException(403, "쓸 수 없는 계정입니다")
        return await run_in_threadpool(agent.run, scope, fid, str((body or {}).get("request") or ""), st.config)


def _local(url: str) -> str:
    u = str(url or "/hwp")
    return u if u.startswith("/") and not u.startswith("//") and "\\" not in u else "/hwp"
