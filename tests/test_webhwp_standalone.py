"""웹 기안기 단독 설치본 — 로그인·관리자 처음 만들기·설정(기안기 주소·계정·LLM 열쇠 감춤)·문서함 권한·판·MCP 도구·에이전트 연결."""
from __future__ import annotations

import base64
import re

import pytest
from fastapi.testclient import TestClient

from zzaimy.app import webhwp, webhwp_mcp
from zzaimy.app import webhwp_templates as wt
from zzaimy.webhwp_standalone import accounts as acc
from zzaimy.webhwp_standalone import create_app


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("ZZAIMY_WEBHWP_URL", "http://127.0.0.1:9")       # create_app 이 바꾼 값은 시험 뒤 되돌린다
    monkeypatch.setattr(webhwp, "status", lambda *a, **k: {"ok": True, "version": "13.82.0.208", "error": ""})
    a = create_app(tmp_path / "store", editor_url="http://127.0.0.1:8090")
    for uid, dept in (("kim", "기획처"), ("lee", "산학협력단")):
        a.state.accounts[uid] = acc.make(uid, "pass-12345678", "staff", dept, uid)
    a.state.save_accounts()
    return a


def _login(c: TestClient, uid: str, pw: str) -> bool:
    r = c.post("/login", data={"username": uid, "pw": pw}, follow_redirects=False)
    return r.status_code == 303 and r.headers["location"] == "/hwp"


def _doc() -> bytes:
    return wt.build(wt.GRANT["budget_change"])


def _rpc(c, tok, method, params=None, mid=1):
    return c.post("/mcp", headers={"Authorization": f"Bearer {tok}"}, json={"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})


def _call(c, tok, name, args):
    r = _rpc(c, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
    return r["content"][0]["text"], r["isError"]


def test_first_admin_login_and_redirects(app):
    pw = app.state.first_admin_password
    assert pw and app.state.accounts["admin"]["role"] == "dev" and "pw" not in app.state.accounts["admin"]
    c = TestClient(app)
    assert c.get("/hwp", headers={"accept": "text/html"}, follow_redirects=False).headers["location"].startswith("/login")
    assert c.get("/api/hwp/browse").status_code == 401
    assert not _login(c, "admin", "wrong-password")
    assert _login(c, "admin", pw)
    body = c.get("/hwp").text
    assert "문서함" in body and "구글 드라이브" not in body


def test_settings_editor_accounts_and_llm_key_hidden(app):
    import os
    c = TestClient(app)
    assert _login(c, "admin", app.state.first_admin_password)
    r = c.post("/settings/editor", data={"editor_url": "http://10.0.0.5:8090/", "title": "기관 문서함"}, follow_redirects=False)
    assert "ok=" in r.headers["location"] and os.environ["ZZAIMY_WEBHWP_URL"] == "http://10.0.0.5:8090"
    assert "err=" in c.post("/settings/editor", data={"editor_url": "javascript:alert(1)"}, follow_redirects=False).headers["location"]
    c.post("/settings/llm", data={"base_url": "http://127.0.0.1:8000/v1", "model": "m", "api_key": "sk-secret-xyz"})
    page = c.get("/settings").text
    assert "sk-secret-xyz" not in page and "저장된 열쇠 있음" in page and "기관 문서함" in page
    c.post("/settings/llm", data={"base_url": "http://127.0.0.1:8000/v1", "model": "m", "api_key": ""})
    assert app.state.config["llm"]["api_key"] == "sk-secret-xyz"           # 비운 칸은 지금 열쇠 그대로
    c.post("/settings/accounts/add", data={"uid": "park", "name": "박", "dept": "입학처", "role": "staff"}, follow_redirects=False)
    page = c.get("/settings").text
    temp = re.search(r"「park」 임시 비밀번호 <code>([^<]+)</code>", page).group(1)
    assert "pw_hash" in acc.load(app.state.data_dir)["park"] and temp not in (app.state.data_dir / "accounts.json").read_text()
    assert _login(TestClient(app), "park", temp)
    # 사용자는 관리자 설정을 못 바꾼다
    k = TestClient(app)
    assert _login(k, "kim", "pass-12345678")
    assert k.post("/settings/editor", data={"editor_url": "http://x:1"}).status_code == 403
    assert "LLM 연결" not in k.get("/settings").text


def test_box_permissions_versions_and_download(app):
    kim, lee = TestClient(app), TestClient(app)
    assert _login(kim, "kim", "pass-12345678") and _login(lee, "lee", "pass-12345678")
    r = kim.post("/hwp/upload", data={"dept": "기획처", "folder": ""}, files={"file": ("계획.hwpx", _doc(), "x")}, follow_redirects=False)
    assert "ok=" in r.headers["location"]
    fid = max(f["id"] for f in app.state.db.list_files(kind="webhwp"))
    assert "계획.hwpx" in kim.get("/hwp").text and "계획.hwpx" not in lee.get("/hwp").text
    assert lee.get(f"/hwp/{fid}/file").status_code == 404
    assert kim.get(f"/webhwpctrl/aura-edit?id={fid}").status_code == 200 and lee.get(f"/webhwpctrl/aura-edit?id={fid}").status_code == 404
    f = webhwp.get(app.state.db, fid)
    first = open(f["path"], "rb").read()
    webhwp.save(app.state.db, app.state.data_dir, fid, wt.build(wt.GRANT["equipment"]), user="kim")
    vs = kim.get(f"/api/hwp/{fid}/versions").json()["versions"]
    assert len(vs) == 1 and vs[0]["name"].startswith("계획 ")
    assert kim.get(f"/hwp/{fid}/versions/{vs[0]['name']}").content == first
    assert kim.get(f"/hwp/{fid}/versions/..%2F계획.hwpx").status_code == 404
    assert lee.get(f"/api/hwp/{fid}/versions").status_code == 404
    assert webhwp.version_path(f, "../../accounts.json") is None


def test_mcp_tools_scope_and_writes(app):
    kim = TestClient(app)
    assert _login(kim, "kim", "pass-12345678")
    kim.post("/settings/mcp/token", follow_redirects=False)
    tok = re.search(r"aura-mcp-[A-Za-z0-9_\-]+", kim.get("/settings").text).group(0)
    anon = TestClient(app)
    assert _rpc(anon, "aura-mcp-nope", "ping").status_code == 401
    init = _rpc(anon, tok, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert init["serverInfo"]["name"] == "webhwp"
    names = [t["name"] for t in _rpc(anon, tok, "tools/list").json()["result"]["tools"]]
    assert names == [t["name"] for t in webhwp_mcp.TOOLS]
    edit = next(t for t in _rpc(anon, tok, "tools/list").json()["result"]["tools"] if t["name"] == "hwp_edit")
    assert "hwp_live" not in edit["inputSchema"]["properties"]["tool"]["enum"] and "hwp_table_edit" in edit["inputSchema"]["properties"]["tool"]["enum"]
    # 올리기 → 찾기 → 읽기
    up, err = _call(anon, tok, "hwp_upload", {"dept": "기획처", "name": "변경 신청.hwpx", "content_base64": base64.b64encode(_doc()).decode()})
    assert not err and '"id"' in up
    fid = int(re.search(r'"id": (\d+)', up).group(1))
    assert "변경 신청.hwpx" in _call(anon, tok, "hwp_search", {"query": "변경"})[0]
    assert "기획처" in _call(anon, tok, "hwp_places", {})[0]
    assert "변경 신청.hwpx" in _call(anon, tok, "hwp_browse", {"dept": "기획처"})[0]
    assert "쓸 수 없습니다" in _call(anon, tok, "hwp_browse", {"dept": "산학협력단"})[0]
    assert "예산 변경 신청서" in _call(anon, tok, "hwp_read", {"doc_id": fid})[0]
    assert "절:1. 변경 사유" in _call(anon, tok, "hwp_read", {"doc_id": fid, "part": "fields"})[0]
    assert "표4" in _call(anon, tok, "hwp_read", {"doc_id": fid, "part": "tables"})[0]
    assert "당초(천원)" in _call(anon, tok, "hwp_read", {"doc_id": fid, "part": "table", "table": 4})[0]
    # 쓰기 — 수치 관문: 근거 없는 수치는 넣지 않는다
    out, _ = _call(anon, tok, "hwp_write", {"doc_id": fid, "field": "1. 변경 사유", "text": "1) 집행 잔액 3,400천원 발생"})
    assert "근거에 없는 수치" in out
    out, _ = _call(anon, tok, "hwp_write", {"doc_id": fid, "field": "1. 변경 사유", "text": "1) 집행 잔액 3,400천원 발생",
                                            "evidence": "집행 잔액은 3,400천원이다"})
    assert "썼다" in out
    assert "채웠다" in _call(anon, tok, "hwp_fill", {"doc_id": fid, "values": {"칸:사업명": "혁신 지원 사업"}})[0]
    assert "가로" in _call(anon, tok, "hwp_edit", {"doc_id": fid, "tool": "hwp_page_setup", "args": {"orientation": "가로"}})[0]
    assert "쓸 수 없는 편집 도구" in _call(anon, tok, "hwp_edit", {"doc_id": fid, "tool": "hwp_action", "args": {}})[0]
    text = _call(anon, tok, "hwp_read", {"doc_id": fid})[0]
    assert "혁신 지원 사업" in text and "3,400천원" in text
    vs = _call(anon, tok, "hwp_versions", {"doc_id": fid})[0]
    vname = re.search(r'"name": "([^"]+)"', vs).group(1)
    got = _call(anon, tok, "hwp_download", {"doc_id": fid, "version": vname})[0]
    assert base64.b64decode(re.search(r'"content_base64": "([^"]+)"', got).group(1))[:2] == b"PK"
    assert "판이 없다" in _call(anon, tok, "hwp_download", {"doc_id": fid, "version": "../webhwp.json"})[0]
    assert '"folder": "2026/공문"' in _call(anon, tok, "hwp_make_folder", {"dept": "기획처", "parent": "2026", "name": "공문"})[0]
    # 다른 부서 사람은 읽기·쓰기 모두 범위 밖
    s_lee = webhwp_mcp.Scope(app.state, "lee", app.state.accounts["lee"])
    assert webhwp_mcp.call_tool(s_lee, "hwp_read", {"doc_id": fid}) == ("그 문서가 없거나 열 수 있는 범위 밖이다.", True)
    assert "범위 밖" in webhwp_mcp.call_tool(s_lee, "hwp_fill", {"doc_id": fid, "values": {"칸:사업명": "x"}})[0]
    assert webhwp_mcp.find(s_lee, "변경") == []


def test_mcp_write_refused_on_locked_form_and_struct_lock(app):
    db, base = app.state.db, app.state.data_dir
    fid = webhwp.add(db, base, "공통", "공통 양식.hwpx", _doc(), owner="admin", source="양식:시험")
    s = webhwp_mcp.Scope(app.state, "kim", app.state.accounts["kim"])
    assert s.file(fid)                                                        # 공통은 읽을 수 있다
    out, _ = webhwp_mcp.call_tool(s, "hwp_fill", {"doc_id": fid, "values": {"칸:사업명": "x"}})
    assert out.startswith("고치지 않았다") and "공통 양식" in out
    fid2 = webhwp.add(db, base, "기획처", "잠긴 문서.hwpx", _doc(), owner="kim")
    webhwp.take_lock(db, fid2, "admin")
    out, _ = webhwp_mcp.call_tool(s, "hwp_write", {"doc_id": fid2, "field": "1. 변경 사유", "text": "가) 내용"})
    assert out.startswith("고치지 않았다") and "편집 중" in out


def test_agent_wiring_uses_doc_agent_tools(app, monkeypatch):
    from zzaimy.app import doc_agent
    from zzaimy.webhwp_standalone import agent
    fid = webhwp.add(app.state.db, app.state.data_dir, "기획처", "에이전트.hwpx", _doc(), owner="kim")
    scope = webhwp_mcp.Scope(app.state, "kim", app.state.accounts["kim"])
    # LLM 연결이 없고 내 Claude 도 꺼져 있으면 돌리지 않는다
    assert agent.run(scope, fid, "사업명을 넣어 줘", app.state.config)["stop"] == "no_model"
    seen = {}

    def fake_run(client, request, state, tools, **kw):
        reg = {t.name: t for t in tools}
        seen["names"] = list(reg)
        seen["state"] = state()
        seen["fill"] = reg["hwp_fill"].run({"values": {"칸:사업명": "혁신 지원 사업"}})
        seen["gate"] = reg["hwp_write"].run({"field": "1. 변경 사유", "text": "1) 예산 9,999천원 증액"})
        reg["finish"].run({"message": "사업명을 넣었습니다"})
        ep = doc_agent.Episode()
        ep.stop = "finished"
        return ep
    monkeypatch.setattr(doc_agent, "run", fake_run)
    res = agent.run(scope, fid, "사업명을 혁신 지원 사업으로 넣어 줘", app.state.config, client=object())
    assert res["ok"] and res["message"] == "사업명을 넣었습니다"
    assert {"hwp_fields", "hwp_fill", "hwp_write", "hwp_table_edit", "finish"} <= set(seen["names"]) and "hwp_live" not in seen["names"]
    assert "채웠다" in seen["fill"] and "근거에 없는 수치" in seen["gate"]
    # 다른 부서 사람의 요청은 돌리지 않는다
    s_lee = webhwp_mcp.Scope(app.state, "lee", app.state.accounts["lee"])
    assert agent.run(s_lee, fid, "고쳐 줘", app.state.config, client=object())["stop"] == "denied"
    c = TestClient(app)
    assert _login(c, "kim", "pass-12345678")
    assert "에이전트.hwpx" in c.get(f"/agent?id={fid}").text
    assert c.get("/api/standalone/find?q=에이전트").json()["items"][0]["id"] == fid
