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
    return RedirectResponse("/settings#myClaude", status_code=303)


@router.post("/settings/claude/scope")
def claude_scope(request: Request, scope: str = Form("off"), model: str = Form("")):
    me = _me(request)
    if me:
        cb.set_scope(request.app.state.db, me, scope, model)
    return RedirectResponse("/settings?ok=" + "저장했습니다" + "#myClaude", status_code=303)


@router.post("/settings/claude/revoke")
def claude_revoke(request: Request):
    me = _me(request)
    if me:
        cb.revoke(request.app.state.db, me)
    return RedirectResponse("/settings#myClaude", status_code=303)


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
