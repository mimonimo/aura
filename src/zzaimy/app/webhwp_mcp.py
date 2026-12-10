"""웹 기안기 MCP 도구 — 문서함(부서 폴더·내 폴더) 둘러보기·찾기·읽기·판·올리기·내려받기와 편집 도구.

AURA 의 /mcp(app/mcp_server)와 웹 기안기 단독 설치본의 /mcp(webhwp_standalone)가 이 모듈 하나를 함께 쓴다.

- 권한: 화면과 같은 함수(webhwp_routes._depts·_access·_writable·_check_dept·_may_make)로 가린다. MCP 요청에는 화면 요청이 없으므로
  그 함수들이 읽는 자리(request.app.state·request.state.user·role·dept)만 채운 요청 대역(_Req)을 넘긴다.
- 쓰기: 에이전트와 같은 실행부 — 칸 값·절 본문은 HwpTools.fill·write, 표·쪽·글 바꾸기 등은 EditTools.run. 수치 관문의 근거는
  호출에 함께 준 evidence 글과 작업본 글이며, 근거에 없는 수치는 넣지 않고 까닭을 돌려준다.
- 고칠 수 없는 문서(잠긴 공통 양식·읽기만 공유·다른 사람이 구조 잠금을 쥔 문서)는 쓰기 도구가 거절한다.
"""
from __future__ import annotations

import base64
import json
import zlib
from pathlib import Path
from types import SimpleNamespace

from zzaimy.app import webhwp

MAX_TEXT = 60_000
MAX_FILE_B64 = 30 * 1024 * 1024          # 올리기·내려받기 한 번의 파일 크기 상한(바이트, base64 전)
LIVE_ONLY = {"hwp_live", "hwp_action", "hwp_inspect"}   # 열린 기안기 화면이 있어야 하는 도구 — MCP 에서는 쓰지 않는다
READ_TOOLS = {"hwp_map", "hwp_table_view", "hwp_styles"}


def _edit_names() -> list[str]:
    from zzaimy.app import webhwp_edit_ops as eo
    return [t["name"] for t in eo.TOOLS if t["writes"] and t["name"] not in LIVE_ONLY] + ["hwp_style"]


_DOC = {"doc_id": {"type": "integer", "description": "문서 번호(hwp_browse·hwp_search 의 id)"}}
_EVID = {"evidence": {"type": "string", "description": "수치 근거 글(담당자가 준 값·출처 원문). 넣는 글의 수치는 이 글이나 작업본 글에 있어야 들어간다"}}

TOOLS = [
    {"name": "hwp_places", "description": "내가 쓸 수 있는 문서함 자리(부서 폴더·공통·내 폴더)와 문서 수.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "hwp_browse", "description": "문서함 폴더 하나의 하위 폴더와 문서(번호·이름·수정 시각·수정한 사람).",
     "inputSchema": {"type": "object", "properties": {
         "dept": {"type": "string", "description": "hwp_places 의 dept"}, "folder": {"type": "string", "default": ""}},
         "required": ["dept"], "additionalProperties": False}},
    {"name": "hwp_search", "description": "문서 이름으로 찾기 — 내가 열 수 있는 문서만.",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20}},
         "required": ["query"], "additionalProperties": False}},
    {"name": "hwp_read", "description": "문서 읽기. part: text(본문 글, 길면 start 부터) · fields(칸·절 필드와 채움 상태, under 로 좁힘) · "
                                        "map(절마다 서식 표) · tables(표 목록) · table(표 하나의 칸, table 번호·from 행).",
     "inputSchema": {"type": "object", "properties": {
         **_DOC, "part": {"type": "string", "enum": ["text", "fields", "map", "tables", "table"], "default": "text"},
         "under": {"type": "string"}, "table": {"type": "integer"}, "from": {"type": "integer"},
         "start": {"type": "integer", "minimum": 0, "default": 0}},
         "required": ["doc_id"], "additionalProperties": False}},
    {"name": "hwp_versions", "description": "문서의 남은 앞 판 목록(새 것부터). 판 하나는 hwp_download 의 version 으로 받는다.",
     "inputSchema": {"type": "object", "properties": {**_DOC}, "required": ["doc_id"], "additionalProperties": False}},
    {"name": "hwp_download", "description": "문서 파일(hwpx·hwp)을 base64 로 받기. version 을 주면 그 앞 판.",
     "inputSchema": {"type": "object", "properties": {**_DOC, "version": {"type": "string"}},
                     "required": ["doc_id"], "additionalProperties": False}},
    {"name": "hwp_upload", "description": "한글 파일(.hwp·.hwpx)을 문서함 폴더에 올리기. 같은 이름이 있으면 「(2)」 를 붙인다. 돌려주는 것은 문서 번호.",
     "inputSchema": {"type": "object", "properties": {
         "dept": {"type": "string"}, "folder": {"type": "string", "default": ""}, "name": {"type": "string", "description": "파일 이름(확장자 포함)"},
         "content_base64": {"type": "string"}}, "required": ["dept", "name", "content_base64"], "additionalProperties": False}},
    {"name": "hwp_make_folder", "description": "문서함에 새 폴더 만들기(내 부서 폴더·내 폴더 아래).",
     "inputSchema": {"type": "object", "properties": {
         "dept": {"type": "string"}, "parent": {"type": "string", "default": ""}, "name": {"type": "string"}},
         "required": ["dept", "name"], "additionalProperties": False}},
    {"name": "hwp_fill", "description": "칸·표 필드에 짧은 값 넣기(이름·날짜·금액·한 줄). 필드 이름은 hwp_read part=fields. 여러 줄 본문은 hwp_write.",
     "inputSchema": {"type": "object", "properties": {
         **_DOC, "values": {"type": "object", "description": "{필드 이름: 값}"}, **_EVID},
         "required": ["doc_id", "values"], "additionalProperties": False}},
    {"name": "hwp_write", "description": "절 필드에 본문 쓰기(마크다운 표·「> 」 상자·도식 블록을 한글 문단·표로). 절은 통째로 다시 쓰이며 append: true 면 뒤에 덧붙인다.",
     "inputSchema": {"type": "object", "properties": {
         **_DOC, "field": {"type": "string"}, "text": {"type": "string"}, "under": {"type": "string"},
         "append": {"type": "boolean", "default": False}, **_EVID},
         "required": ["doc_id", "field", "text"], "additionalProperties": False}},
    {"name": "hwp_edit", "description": "편집 도구 하나 부르기 — tool 은 표 만들기·고치기·복제, 페이지 설정, 쪽 번호, 머리말·꼬리말, 쪽 나누기, "
                                        "글자·문단 모양, 각주, 그림 빼기, 도식, 글 바꾸기, 글 비우기, 항목 늘리기, 목차 쪽 번호, 표 서식, 되돌리기. "
                                        "args 꼴은 tools/list 의 이 도구 설명 끝 목록과 AURA 에이전트 도구 설명과 같다.",
     "inputSchema": {"type": "object", "properties": {
         **_DOC, "tool": {"type": "string"}, "args": {"type": "object", "default": {}}, **_EVID},
         "required": ["doc_id", "tool"], "additionalProperties": False}},
]
NAMES = {t["name"] for t in TOOLS}
WRITE_NAMES = {"hwp_fill", "hwp_write", "hwp_edit", "hwp_upload", "hwp_make_folder"}


def tools() -> list[dict]:
    """tools/list 에 내보낼 목록 — hwp_edit 설명 끝에 쓸 수 있는 tool 이름과 그 인자 꼴을 붙인다."""
    from zzaimy.app import webhwp_edit_ops as eo
    names = _edit_names()
    desc = {t["name"]: t["desc"] for t in eo.TOOLS}
    desc["hwp_style"] = ("표 서식 — args {tables: [번호], head_fill, label_fill, total_fill, outer, inner, head_bottom, font_pt, head_pt, body_pt, "
                         "head_bold, head_align, label_align, body_align, num_align, table_align, kind}")
    out = []
    for t in TOOLS:
        if t["name"] == "hwp_edit":
            t = {**t, "description": t["description"] + "\n\n" + "\n".join(f"- {n}: {desc.get(n, '')}" for n in names)}
            t["inputSchema"] = {**t["inputSchema"], "properties": {**t["inputSchema"]["properties"], "tool": {"type": "string", "enum": names}}}
        out.append(t)
    return out


class _Req:
    """webhwp_routes 의 권한 함수가 읽는 자리만 채운 요청 대역."""

    def __init__(self, app_state, user: str, account: dict):
        self.app = SimpleNamespace(state=app_state)
        self.state = SimpleNamespace(user=user, role=(account or {}).get("role", "staff"), dept=((account or {}).get("dept") or "").strip(),
                                     demo="", view_as=None)
        self.headers: dict = {}
        self.cookies: dict = {}


class Scope:
    """MCP 요청 하나의 계정 범위 — app.state(db·data_dir·accounts…)와 계정."""

    def __init__(self, app_state, user: str, account: dict):
        self.st, self.user, self.account = app_state, user, account or {}
        self.req = _Req(app_state, user, self.account)
        self.db = app_state.db
        self.base = Path(app_state.data_dir)

    def staff(self) -> bool:
        from zzaimy.app import access_policy as ap
        if self.account.get("demo") or not self.account.get("active", True):
            return False                                 # 공동 편집 시연 계정·막힌 계정은 쓰지 않는다
        return self.req.state.role in ("dev", *ap.STAFF_ROLES)

    def depts(self) -> list[str]:
        from zzaimy.app import webhwp_routes as wr
        return wr._depts(self.req)

    def file(self, fid) -> dict | None:
        from zzaimy.app import webhwp_routes as wr
        try:
            f = webhwp.get(self.db, int(fid))
        except (TypeError, ValueError):
            return None
        return f if f and wr._access(self.req, f) else None

    def write_problem(self, fid: int) -> str:
        """고칠 수 없으면 까닭, 고칠 수 있으면 빈 글."""
        from fastapi import HTTPException
        from zzaimy.app import webhwp_routes as wr
        try:
            wr._writable(self.req, int(fid))
        except HTTPException as e:
            return str(e.detail)
        return ""


def _sid(user: str) -> int:
    """MCP 쓰기의 대화 번호 자리 — 실제 대화(양수)와 겹치지 않는 계정마다의 음수."""
    return -1 - (zlib.crc32(str(user).encode("utf-8")) % 1_000_000)


def doc_tools(scope: Scope, fid: int, evidence: str = "", request: str = ""):
    """문서 하나에 묶인 HwpTools(에이전트 쓰기 도구)와 EditTools(편집 도구 실행부)."""
    from zzaimy.app import webhwp_agent as wa
    from zzaimy.app import webhwp_edit_ops as eo

    class _OneDoc(wa.HwpTools):
        def fid(self_):                                  # noqa: N805 — 대화에 이은 작업본 대신 고른 문서 하나
            return int(fid) if webhwp.get(self_.db, int(fid)) else None

    hw = _OneDoc(scope.db, scope.base, _sid(scope.user), scope.user, scope.req.state.dept, None, lambda: [])
    hw.request = request or evidence
    ev = [x for x in (evidence, request) if x]
    hw.evidence = lambda: list(ev)
    hw.remember_start()
    et = eo.EditTools(hw)
    hw.edit_tools = et
    return hw, et


def _j(v) -> str:
    return json.dumps(v, ensure_ascii=False, indent=1)


def _places(s: Scope) -> str:
    from zzaimy.app import webhwp_routes as wr
    depts = s.depts()
    rows = wr._listing(s.req, depts)
    return _j([{"dept": r["dept"], "label": wr._label(s.req, r["dept"]), "documents": r["count"]} for r in rows])


def _browse(s: Scope, dept: str, folder: str) -> str:
    from fastapi import HTTPException
    from zzaimy.app import webhwp_routes as wr
    try:
        folder = wr._check_dept(s.req, dept, folder)
    except HTTPException as e:
        return str(e.detail)
    here = wr._prune(s.req, wr._browse(s.req, dept, folder))
    return _j({"dept": dept, "folder": here["folder"],
               "folders": [{"name": x["name"], "folder": x["path"], "documents": x["count"]} for x in here["folders"]],
               "files": [{"id": x["id"], "name": x["name"], "saved": x["saved"], "by": x.get("by_name") or x.get("by"),
                          "editing": x.get("editing") or ""} for x in here["files"]]})


def find(s: Scope, query: str, limit: int = 20) -> list[dict]:
    """이름에 query 가 든 문서 — 내가 열 수 있는 것만. [{"id", "name", "dept", "folder"}]."""
    q = (query or "").strip().lower()
    if not q:
        return []
    limit = max(1, min(int(limit or 20), 50))
    out = []
    with webhwp.preloaded_meta(s.db):
        for r in s.db.list_files(kind="webhwp", limit=8000):
            if q not in str(r["name"]).lower() or not Path(r["path"]).exists():
                continue
            if not s.file(r["id"]):
                continue
            out.append({"id": r["id"], "name": r["name"], "dept": webhwp.dept_of_path(s.base, r["path"]),
                        "folder": webhwp.folder_of(s.base, r["path"])})
            if len(out) >= limit:
                break
    return out


def _search(s: Scope, query: str, limit: int) -> str:
    if not (query or "").strip():
        return "찾을 말이 비었다."
    out = find(s, query, limit)
    return _j(out) if out else f"「{query}」 이름의 문서가 없다(내가 열 수 있는 범위)."


def plain_text(data: bytes) -> str:
    """hwpx 본문 글 — 문단마다 한 줄(표 칸 문단도 한 줄씩). 필드 설정 글·메모는 뺀다."""
    from zzaimy.app import webhwp_edit_ops as eo
    doc = eo._Doc(data)
    lines = []
    for n in doc.sec_names:
        for piece in doc.secs[n].split("</hp:p>"):
            t = eo._text(piece)
            if t:
                lines.append(t)
    return "\n".join(lines)


def _read(s: Scope, f: dict, a: dict) -> str:
    part = str(a.get("part") or "text")
    hw, et = doc_tools(s, f["id"])
    if part == "fields":
        return hw.fields({"under": a.get("under") or ""})
    if part == "tables":
        return hw.tables({})
    if part == "map":
        return et.run("hwp_map", {"under": a.get("under") or ""})
    if part == "table":
        if a.get("table") in (None, ""):
            return "table(표 번호)을 준다 — 번호는 part=tables."
        return et.run("hwp_table_view", {"table": a.get("table"), **({"from": a["from"]} if a.get("from") else {})})
    try:
        text = plain_text(Path(f["path"]).read_bytes())
    except Exception:                                    # noqa: BLE001 — 옛 hwp 등 hwpx 가 아닌 파일은 작업본 글 읽기로
        text = hw.form_text()
    start = max(0, int(a.get("start") or 0))
    body = text[start:start + MAX_TEXT]
    more = f"\n\n(이어 읽기: start={start + MAX_TEXT})" if start + MAX_TEXT < len(text) else ""
    return f"《{f['name']}》 (문서 {f['id']}) — 글 {start}~{start + len(body)} / 전체 {len(text)}자\n\n{body}{more}"


def _versions(f: dict) -> str:
    vs = webhwp.versions(f)
    return _j(vs) if vs else "남은 앞 판이 없다."


def _download(f: dict, version: str) -> str:
    p = Path(f["path"])
    if version:
        p = webhwp.version_path(f, version)
        if p is None:
            return "그 판이 없다 — 이름은 hwp_versions."
    if not p.exists():
        return "파일이 없다."
    if p.stat().st_size > MAX_FILE_B64:
        return f"파일이 커서({p.stat().st_size // 1024 // 1024}MB) MCP 로 내보내지 않는다 — 화면에서 내려받는다."
    return _j({"name": p.name, "size": p.stat().st_size, "content_base64": base64.b64encode(p.read_bytes()).decode("ascii")})


def _upload(s: Scope, a: dict) -> str:
    from fastapi import HTTPException
    from zzaimy.app import past_forms, webhwp_routes as wr
    dept = str(a.get("dept") or "")
    try:
        folder = wr._check_dept(s.req, dept, str(a.get("folder") or ""))
    except HTTPException as e:
        return str(e.detail)
    if past_forms.sorts_here(dept, folder):
        return "이 폴더(지난 사업 문서·공통 양식)는 화면에서 올린다 — 올리면서 양식 판정을 거친다."
    raw = str(a.get("content_base64") or "")
    if len(raw) > MAX_FILE_B64 * 4 // 3 + 8:
        return "파일이 너무 크다."
    try:
        data = base64.b64decode(raw, validate=True)
    except (ValueError, TypeError):
        return "content_base64 를 읽지 못했다."
    try:
        fid = webhwp.add(s.db, s.base, dept, str(a.get("name") or ""), data, owner=s.user, source="mcp", folder=folder)
    except ValueError as e:
        return str(e)
    return _j({"id": fid, "name": webhwp.get(s.db, fid)["name"], "dept": dept, "folder": folder})


def _make_folder(s: Scope, a: dict) -> str:
    from zzaimy.app import webhwp_routes as wr
    dept = str(a.get("dept") or "")
    if not wr._may_make(s.req, dept):
        return "이 자리에는 폴더를 만들 수 없다(내 부서 폴더·내 폴더만, 공통은 관리자)."
    try:
        sub = webhwp.make_folder(s.base, dept, webhwp.clean_folder(str(a.get("parent") or "")), wr._folder_name(str(a.get("name") or "")))
    except ValueError as e:
        return str(e)
    return _j({"dept": dept, "folder": sub})


def _write(s: Scope, f: dict, name: str, a: dict) -> str:
    why = s.write_problem(f["id"])
    if why:
        return f"고치지 않았다 — {why}"
    hw, et = doc_tools(s, f["id"], evidence=str(a.get("evidence") or ""))
    if name == "hwp_fill":
        vals = a.get("values")
        if not isinstance(vals, dict) or not vals:
            return "values 를 {필드 이름: 값} 으로 준다."
        return hw.fill({"values": vals})
    if name == "hwp_write":
        return hw.write({k: a[k] for k in ("field", "text", "under", "append") if k in a}, by="MCP")
    tool = str(a.get("tool") or "")
    args = a.get("args") if isinstance(a.get("args"), dict) else {}
    if tool == "hwp_style":
        return hw.style(args)
    if tool not in _edit_names():
        return f"쓸 수 없는 편집 도구: {tool} — tools/list 의 hwp_edit 목록에서 고른다."
    return et.run(tool, args)


def call_tool(s: Scope, name: str, args: dict) -> tuple[str, bool]:
    args = args if isinstance(args, dict) else {}
    if not s.staff():
        return "이 계정은 문서함을 쓸 수 없다.", True
    try:
        if name == "hwp_places":
            return _places(s), False
        if name == "hwp_browse":
            return _browse(s, str(args.get("dept") or ""), str(args.get("folder") or "")), False
        if name == "hwp_search":
            return _search(s, str(args.get("query") or ""), args.get("limit") or 20), False
        if name == "hwp_upload":
            return _upload(s, args), False
        if name == "hwp_make_folder":
            return _make_folder(s, args), False
        if name in ("hwp_read", "hwp_versions", "hwp_download", "hwp_fill", "hwp_write", "hwp_edit"):
            f = s.file(args.get("doc_id"))
            if not f:
                return "그 문서가 없거나 열 수 있는 범위 밖이다.", True
            if name == "hwp_read":
                return _read(s, f, args), False
            if name == "hwp_versions":
                return _versions(f), False
            if name == "hwp_download":
                return _download(f, str(args.get("version") or "")), False
            return _write(s, f, name, args), False
    except (KeyError, TypeError, ValueError) as e:
        return f"인자를 읽지 못했다: {type(e).__name__}", True
    return f"모르는 도구: {name}", True


def handle(s: Scope, msg: dict, *, server: dict, instructions: str, protocol: str = "2025-06-18") -> dict | None:
    """JSON-RPC 요청 하나 → 응답(알림이면 None). 단독 설치본의 /mcp 가 쓴다(AURA 는 mcp_server.handle 이 이 도구를 함께 낸다)."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    if method == "initialize":
        ver = params.get("protocolVersion") if isinstance(params, dict) else None
        return ok({"protocolVersion": ver if isinstance(ver, str) and ver else protocol,
                   "capabilities": {"tools": {"listChanged": False}}, "serverInfo": server, "instructions": instructions})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": tools()})
    if method == "tools/call":
        text, err = call_tool(s, str(params.get("name") or ""), params.get("arguments") or {})
        return ok({"content": [{"type": "text", "text": text}], "isError": err})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
