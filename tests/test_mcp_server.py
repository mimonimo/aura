"""AURA MCP 서버(/mcp) — 계정 열쇠, JSON-RPC 꼴, 계정이 볼 수 있는 문서만."""
import re

from fastapi.testclient import TestClient

from tests.test_webhwp import _login, _setup


def _rpc(c, tok, method, params=None, mid=1):
    return c.post("/mcp", headers={"Authorization": f"Bearer {tok}"},
                  json={"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})


def test_mcp_token_protocol_and_scope(tmp_path, monkeypatch):
    app = _setup(tmp_path, monkeypatch)
    db = app.state.db
    db.add_document("기획처 내부 계획.pdf", str(tmp_path / "a.pdf"), doc_type="grant")
    kim = TestClient(app)
    assert _login(kim, "kim", "pass-12345678")
    assert "MCP 연결" in kim.get("/settings").text
    kim.post("/settings/mcp/token", follow_redirects=False)
    tok = re.search(r"aura-mcp-[A-Za-z0-9_\-]+", kim.get("/settings").text).group(0)
    anon = TestClient(app)
    assert anon.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    assert _rpc(anon, "aura-mcp-wrong", "ping").status_code == 401
    r = _rpc(anon, tok, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    assert r.json()["result"]["serverInfo"]["name"] == "aura" and "tools" in r.json()["result"]["capabilities"]
    assert anon.post("/mcp", headers={"Authorization": f"Bearer {tok}"},
                     json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    names = [t["name"] for t in _rpc(anon, tok, "tools/list").json()["result"]["tools"]]
    from zzaimy.app import webhwp_mcp
    assert names == ["aura_search", "aura_read_document", "aura_my_projects", "aura_project_documents"] + [t["name"] for t in webhwp_mcp.TOOLS]
    r = _rpc(anon, tok, "tools/call", {"name": "aura_read_document", "arguments": {"doc_id": 999999}}).json()["result"]
    assert "범위 밖" in r["content"][0]["text"]
    r = _rpc(anon, tok, "tools/call", {"name": "aura_search", "arguments": {"query": "계획"}}).json()["result"]
    assert r["isError"] is False
    assert _rpc(anon, tok, "nope").json()["error"]["code"] == -32601
    assert anon.get("/mcp").status_code == 405
    kim.post("/settings/mcp/revoke", follow_redirects=False)
    assert _rpc(anon, tok, "ping").status_code == 401


def test_mcp_other_users_private_doc_not_visible(tmp_path, monkeypatch):
    """다른 부서 담당자 한정 문서는 찾기·읽기 모두에서 보이지 않는다."""
    from zzaimy.app import mcp_server
    app = _setup(tmp_path, monkeypatch)
    db = app.state.db
    did = db.add_document("다른부서 비밀 계획.pdf", str(tmp_path / "b.pdf"), doc_type="grant")
    with db._conn() as conn:
        conn.execute("UPDATE documents SET owner='lee', dept='산학협력단', access_level='private' WHERE id=?", (did,))
    ctx = mcp_server.Ctx(db, tmp_path, "kim", app.state.accounts["kim"])
    assert not ctx.can_see(db.get_document(did))
    assert "범위 밖" in mcp_server.call_tool(ctx, "aura_read_document", {"doc_id": did})[0]
    assert "다른부서 비밀 계획" not in mcp_server.call_tool(ctx, "aura_search", {"query": "비밀"})[0]


def test_mcp_webhwp_tools_scope_and_write(tmp_path, monkeypatch):
    """기안기 문서함 도구 — 내 부서 문서만 읽고, 고칠 수 있는 문서에만 쓰며, 쓰기는 수치 관문을 거친다."""
    import base64
    from zzaimy.app import webhwp, webhwp_templates as wt
    app = _setup(tmp_path, monkeypatch)
    kim = TestClient(app)
    assert _login(kim, "kim", "pass-12345678")
    kim.post("/settings/mcp/token", follow_redirects=False)
    tok = re.search(r"aura-mcp-[A-Za-z0-9_\-]+", kim.get("/settings").text).group(0)
    anon = TestClient(app)

    def call(name, args):
        r = _rpc(anon, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return r["content"][0]["text"]
    up = call("hwp_upload", {"dept": "기획처", "name": "변경.hwpx", "content_base64": base64.b64encode(wt.build(wt.GRANT["budget_change"])).decode()})
    fid = int(re.search(r'"id": (\d+)', up).group(1))
    assert "변경.hwpx" in call("hwp_search", {"query": "변경"})
    assert "근거에 없는 수치" in call("hwp_write", {"doc_id": fid, "field": "1. 변경 사유", "text": "1) 잔액 7,700천원"})
    assert "썼다" in call("hwp_write", {"doc_id": fid, "field": "1. 변경 사유", "text": "1) 잔액 7,700천원", "evidence": "잔액 7,700천원"})
    # 다른 부서 담당자는 보지도 고치지도 못한다
    lid = webhwp.add(app.state.db, tmp_path, "산학협력단", "남의 문서.hwpx", wt.build(wt.GRANT["budget_change"]), owner="lee")
    assert "범위 밖" in call("hwp_read", {"doc_id": lid})
    assert "범위 밖" in call("hwp_fill", {"doc_id": lid, "values": {"칸:사업명": "x"}})
    assert "남의 문서" not in call("hwp_search", {"query": "문서"})
