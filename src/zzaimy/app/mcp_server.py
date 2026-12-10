"""AURA MCP 서버(12-10 사용자 요청) — Claude Code·Claude 데스크톱 같은 MCP 도구에서 AURA 의 문서 찾기·읽기·내 프로젝트를 쓴다.

- 주소: POST /mcp (MCP Streamable HTTP 의 요청-응답 꼴, JSON-RPC 2.0). 서버가 먼저 보내는 스트림(GET)은 두지 않는다.
- 계정: 설정 「계정」 의 「MCP 연결」 에서 계정마다 열쇠를 만든다(서버에는 해시만, 화면에 한 번만). 요청 머리 Authorization: Bearer 열쇠.
- 범위: 그 계정이 화면에서 볼 수 있는 것만 — 열람 규칙은 access_policy(visible·doc_sql), 본문 찾기 범위는 RAG 공간(access_guard.search_scope).
  학생 계정은 쓰지 않는다(문서 둘러보기 화면이 없는 계정).
- 반입 문서·프로젝트 도구는 읽기만. 웹 기안기 문서함 도구(app/webhwp_mcp — 둘러보기·읽기·판·올리기·내려받기·칸 채우기·절 쓰기·편집 도구)는
  화면과 같은 권한 함수로 가리고, 쓰기는 그 계정이 고칠 수 있는 문서(잠긴 공통 양식·읽기만 공유·남의 구조 잠금 제외)에만,
  에이전트와 같은 실행부(수치 관문 포함)로 한다.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time

PROTOCOL = "2025-06-18"
SERVER = {"name": "aura", "title": "AURA 영남이공대학교 문서 작업", "version": "1.0"}
MAX_TEXT = 60_000          # 도구 결과 한 번 글자 상한(읽기는 이어 읽기)


def _key(user: str) -> str:
    return f"mcp_token:{user}"


def _hash(tok: str) -> str:
    return hashlib.sha256(tok.encode("utf-8")).hexdigest()


def status(db, user: str) -> dict:
    try:
        v = json.loads(db.get_setting(_key(user), "") or "{}")
    except ValueError:
        v = {}
    return {"has_token": bool((v or {}).get("token")), "created": (v or {}).get("created", "")}


def new_token(db, user: str) -> str:
    tok = "aura-mcp-" + secrets.token_urlsafe(32)
    db.set_setting(_key(user), json.dumps({"token": _hash(tok), "created": time.strftime("%Y-%m-%d %H:%M")}))
    return tok


def revoke(db, user: str) -> None:
    db.set_setting(_key(user), "{}")


def user_of_token(db, token: str, users) -> str | None:
    if not token or not token.startswith("aura-mcp-") or len(token) > 200:
        return None
    h = _hash(token)
    for u in users:
        try:
            t = (json.loads(db.get_setting(_key(u), "") or "{}") or {}).get("token")
        except ValueError:
            t = None
        if t and hmac.compare_digest(str(t), h):
            return u
    return None


TOOLS = [
    {"name": "aura_search",
     "description": "AURA 문서함에서 문서를 찾는다(제목·본문 어휘). 내 계정이 볼 수 있는 문서만. 결과는 문서 번호·이름·본문 조각.",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "찾을 말"},
         "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 10}},
         "required": ["query"], "additionalProperties": False}},
    {"name": "aura_read_document",
     "description": "문서 하나의 본문(판독 글)을 읽는다. 길면 start 조각부터 이어 읽는다. 내 계정이 볼 수 있는 문서만.",
     "inputSchema": {"type": "object", "properties": {
         "doc_id": {"type": "integer"}, "start": {"type": "integer", "minimum": 0, "default": 0}},
         "required": ["doc_id"], "additionalProperties": False}},
    {"name": "aura_my_projects",
     "description": "진행 중인 내 프로젝트 목록(이름·업무 영역·자료 수). q 로 이름을 좁힌다.",
     "inputSchema": {"type": "object", "properties": {"q": {"type": "string", "default": ""}}, "additionalProperties": False}},
    {"name": "aura_project_documents",
     "description": "내 프로젝트 하나에 올린 자료 목록(문서 번호·이름·갈래). 읽기는 aura_read_document.",
     "inputSchema": {"type": "object", "properties": {"project_id": {"type": "integer"}},
                     "required": ["project_id"], "additionalProperties": False}},
]


def tools() -> list[dict]:
    """tools/list — 반입 문서·프로젝트 도구와 웹 기안기 문서함 도구."""
    from zzaimy.app import webhwp_mcp
    return TOOLS + webhwp_mcp.tools()


class Ctx:
    """도구가 쓰는 계정 범위 — 앱이 만들어 넘긴다(db, data_dir, 계정 표). app_state 를 주면 웹 기안기 도구도 쓴다."""

    def __init__(self, db, data_dir, user: str, account: dict, app_state=None):
        from zzaimy.app import access_policy as ap, grades
        self.db, self.data_dir, self.user, self.account = db, data_dir, user, account or {}
        self.role = ap.role_class(self.account.get("role", "staff"))
        self.dept = (self.account.get("dept") or "").strip() or None
        self.grade = grades.grade_of(self.account) if self.role != "dev" else ""
        self.viewer = ap.viewer(self.role, self.dept, user, data_dir, grade=self.grade)
        self.app_state = app_state

    def can_see(self, doc: dict | None) -> bool:
        from zzaimy.app import access_policy as ap
        return bool(doc) and ap.visible(doc, **self.viewer)


def _search(c: Ctx, query: str, limit: int) -> str:
    from zzaimy.app import access_guard, access_policy as ap, grant_lex, grant_search
    term = (query or "").strip()[:200]
    if not term:
        return "찾을 말이 비었다."
    limit = max(1, min(int(limit or 10), 30))
    acc, args = ap.doc_sql(c.viewer, "d.")
    with c.db._conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT d.id, d.filename, d.doc_type, d.owner, d.dept, d.access_level, d.audience FROM documents d"
            f" WHERE d.filename LIKE ?{acc} ORDER BY d.id DESC LIMIT ?", [f"%{term}%", *args, limit]).fetchall()]
    out = [{"doc_id": r["id"], "name": r["filename"], "snippet": ""} for r in rows if c.can_see(r)]
    space = access_guard.search_scope(c.dept, c.role, c.user, c.data_dir, grade=c.grade)
    ids: list[int] = []
    if space.get("grant") and len(out) < limit:
        try:                                          # 본문 색인이 없거나 읽기에 실패해도 제목 찾기 결과는 돌려준다
            ids = grant_lex.rank(c.db, grant_lex.lex_terms(term), None, None if c.role == "dev" else c.user,
                                 limit=60, depts=space.get("grant_depts"))
        except Exception:
            ids = []
    if ids:
        seen = {o["doc_id"] for o in out}
        for h in grant_search.chunks_by_ids(c.db, ids[:60]):
            if h["doc_id"] in seen or len(out) >= limit:
                continue
            if not c.can_see(c.db.get_document(int(h["doc_id"]))):
                continue
            seen.add(h["doc_id"])
            body = " ".join(str(h.get("content") or "").split())
            i = body.find(term)
            out.append({"doc_id": h["doc_id"], "name": h["filename"], "snippet": body[max(0, i - 60):max(0, i - 60) + 220] if i >= 0 else body[:220]})
    if not out:
        return f"「{term}」 로 찾은 문서가 없다(내 계정이 볼 수 있는 범위)."
    return json.dumps(out, ensure_ascii=False, indent=1)


def _read(c: Ctx, doc_id: int, start: int) -> str:
    from zzaimy.app import grant_search
    doc = c.db.get_document(int(doc_id))
    if not c.can_see(doc):
        return "그 문서가 없거나 볼 수 있는 범위 밖이다."
    chunks = [ch for ch in c.db.list_doc_chunks(int(doc_id)) if ch.get("kind") in grant_search.TEXT_KINDS]
    start = max(0, int(start or 0))
    parts, size, k = [], 0, start
    while k < len(chunks) and size < MAX_TEXT:
        t = grant_search._text(chunks[k])
        parts.append(t)
        size += len(t)
        k += 1
    head = f"《{doc.get('filename')}》 (문서 {doc_id}) — 조각 {start + 1}~{k} / 전체 {len(chunks)}"
    more = f"\n\n(이어 읽기: start={k})" if k < len(chunks) else ""
    return head + "\n\n" + "\n\n".join(parts)[:MAX_TEXT] + more


def _projects(c: Ctx, q: str) -> str:
    from zzaimy.app import project_search
    got = project_search.search(c.db, c.user, q or "")
    rows = [{"project_id": p["id"], "name": p["name"], "sector": p.get("sector"), "documents": p.get("n_docs")}
            for p in (got.get("items") or got.get("projects") or []) if p.get("owner") == c.user]
    return json.dumps(rows, ensure_ascii=False, indent=1) if rows else "진행 중인 내 프로젝트가 없다."


def _project_docs(c: Ctx, pid: int) -> str:
    p = c.db.get_project(int(pid))
    if not p or (p.get("owner") != c.user and c.role != "dev"):
        return "그 프로젝트가 없거나 내 프로젝트가 아니다."
    docs = [d for d in c.db.list_documents(project_id=int(pid), light=True) if c.can_see(d)]
    rows = [{"doc_id": d["id"], "name": d["filename"], "kind": d.get("kind") or d.get("doc_type")} for d in docs[:200]]
    return json.dumps(rows, ensure_ascii=False, indent=1) if rows else "이 프로젝트에 올린 자료가 없다."


def call_tool(c: Ctx, name: str, args: dict) -> tuple[str, bool]:
    args = args if isinstance(args, dict) else {}
    from zzaimy.app import webhwp_mcp
    if name in webhwp_mcp.NAMES:
        if c.app_state is None:
            return "웹 기안기 도구를 쓸 수 없는 연결이다.", True
        return webhwp_mcp.call_tool(webhwp_mcp.Scope(c.app_state, c.user, c.account), name, args)
    try:
        if name == "aura_search":
            return _search(c, str(args.get("query") or ""), args.get("limit") or 10), False
        if name == "aura_read_document":
            return _read(c, int(args["doc_id"]), int(args.get("start") or 0)), False
        if name == "aura_my_projects":
            return _projects(c, str(args.get("q") or "")), False
        if name == "aura_project_documents":
            return _project_docs(c, int(args["project_id"])), False
    except (KeyError, TypeError, ValueError) as e:
        return f"인자를 읽지 못했다: {type(e).__name__}", True
    return f"모르는 도구: {name}", True


def handle(c: Ctx, msg: dict) -> dict | None:
    """JSON-RPC 요청 하나 → 응답(알림이면 None)."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:                                   # 알림(notifications/initialized 등) — 답하지 않는다
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    if method == "initialize":
        ver = params.get("protocolVersion") if isinstance(params, dict) else None
        return ok({"protocolVersion": ver if isinstance(ver, str) and ver else PROTOCOL,
                   "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVER,
                   "instructions": "영남이공대학교 AURA 의 문서함·프로젝트를 읽는 도구와 웹 한글 기안기 문서함(hwp_*)을 읽고 고치는 도구. "
                                   "내 계정이 볼 수 있는 범위만 보이고, 기안기 문서 쓰기는 내가 고칠 수 있는 문서에만 된다."})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": tools()})
    if method == "tools/call":
        text, err = call_tool(c, str(params.get("name") or ""), params.get("arguments") or {})
        return ok({"content": [{"type": "text", "text": text}], "isError": err})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
