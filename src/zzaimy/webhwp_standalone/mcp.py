"""단독 설치본의 /mcp — 계정 열쇠(app/mcp_server 와 같은 열쇠·해시 저장)로 webhwp_mcp 도구를 쓴다."""
from __future__ import annotations

import json

import anyio
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from zzaimy.app import mcp_server, webhwp_mcp

router = APIRouter()


@router.get("/mcp")
def mcp_get():
    return Response(status_code=405, headers={"Allow": "POST"})


@router.post("/mcp")
async def mcp_post(request: Request):
    from zzaimy.webhwp_standalone.app import INSTRUCTIONS, SERVER
    auth = request.headers.get("authorization", "")
    tok = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    st = request.app.state
    accts = getattr(st, "accounts", {}) or {}
    users = [u for u, a in accts.items() if (a or {}).get("active", True)]
    user = mcp_server.user_of_token(st.db, tok, users)
    if not user:
        return JSONResponse({"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
    body = await request.body()
    if len(body) > webhwp_mcp.MAX_FILE_B64 * 4 // 3 + 1_000_000:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "too large"}}, status_code=413)
    try:
        msg = json.loads(body or b"null")
    except ValueError:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, status_code=400)
    scope = webhwp_mcp.Scope(st, user, accts.get(user) or {})

    def one(m):
        return webhwp_mcp.handle(scope, m, server=SERVER, instructions=INSTRUCTIONS)
    if isinstance(msg, list):
        outs = [o for o in [await anyio.to_thread.run_sync(one, m) for m in msg[:20]] if o is not None]
        return JSONResponse(outs) if outs else Response(status_code=202)
    out = await anyio.to_thread.run_sync(one, msg)
    return JSONResponse(out) if out is not None else Response(status_code=202)
