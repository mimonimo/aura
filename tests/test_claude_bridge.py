"""내 Claude 구독 연결(app/claude_bridge) — 열쇠·범위·일감 주고받기·끊기면 교내 모델로."""
import threading
import time

from zzaimy.app import claude_bridge as cb
from zzaimy.app import llm_budget


class _DB:
    def __init__(self):
        self.s = {}

    def get_setting(self, k, d=""):
        return self.s.get(k, d)

    def set_setting(self, k, v):
        self.s[k] = v


def _fresh(monkeypatch):
    db = _DB()
    cb.install(db)
    cb._seen.clear(); cb._queues.clear(); cb._jobs.clear()
    monkeypatch.setattr(cb, "PICKUP_S", 1.0)
    return db


def test_token_is_hashed_and_maps_to_user(monkeypatch):
    db = _fresh(monkeypatch)
    tok = cb.new_token(db, "kim")
    assert tok not in str(db.s) and cb.user_of_token(db, tok, ["lee", "kim"]) == "kim"
    assert cb.user_of_token(db, tok + "x", ["kim"]) is None and cb.user_of_token(db, "", ["kim"]) is None
    assert cb.load(db, "kim")["scope"] == "sub"
    cb.revoke(db, "kim")
    assert cb.user_of_token(db, tok, ["kim"]) is None


def test_route_round_trip_only_for_requester_and_scope(monkeypatch):
    db = _fresh(monkeypatch)
    cb.new_token(db, "kim")                               # 범위 기본 sub
    cb.next_job("kim", 0)                                 # 살아 있음 표시
    got = {}

    def bridge():
        job = cb.next_job("kim", 5)
        got["job"] = job
        cb.put_result("lee", job["id"], {"ok": True, "content": "남의 답"})     # 다른 계정 답은 받지 않는다
        cb.put_result("kim", job["id"], {"ok": True, "content": "클로드 답", "usage": {"input_tokens": 3, "output_tokens": 2}})
    th = threading.Thread(target=bridge)
    th.start()
    with cb.acting_as("kim"), llm_budget.label("서브 · 쓰기"):
        resp = cb.route({"messages": [{"role": "system", "content": "지시"}, {"role": "user", "content": "써 줘"}]})
    th.join()
    assert resp.choices[0].message.content == "클로드 답" and resp.usage.completion_tokens == 2
    assert got["job"]["messages"][1]["content"] == "써 줘"
    with cb.acting_as("kim"), llm_budget.label("에이전트 · 1단계"):     # 범위 밖(메인) — 교내 모델로
        assert cb.route({"messages": [{"role": "user", "content": "x"}]}) is None
    assert cb.route({"messages": [{"role": "user", "content": "x"}]}) is None          # 보낸 사람 없음(배경 작업)


def test_route_falls_back_when_nobody_picks_up(monkeypatch):
    db = _fresh(monkeypatch)
    cb.new_token(db, "kim")
    cb.set_scope(db, "kim", "all")
    cb.next_job("kim", 0)
    t = time.monotonic()
    with cb.acting_as("kim"):
        assert cb.route({"messages": [{"role": "user", "content": "x"}]}) is None
    assert time.monotonic() - t < 5 and not cb._jobs and not cb._queues["kim"]


def test_dead_bridge_is_not_used(monkeypatch):
    db = _fresh(monkeypatch)
    cb.new_token(db, "kim")
    cb.set_scope(db, "kim", "all")
    with cb.acting_as("kim"):
        assert cb.route({"messages": [{"role": "user", "content": "x"}]}) is None         # 한 번도 묻지 않음 = 꺼짐


def test_stream_call_gets_one_chunk(monkeypatch):
    r = cb._response("글", {}, True, "")
    ch = next(iter(r))
    assert ch.choices[0].delta.content == "글" and ch.choices[0].finish_reason == "stop"


def test_bridge_prompt_flattening():
    import importlib.util
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / "src/zzaimy/app/static/aura_claude_bridge.py"
    spec = importlib.util.spec_from_file_location("bridge", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    sys_, text = m._prompt([{"role": "system", "content": "S"}, {"role": "user", "content": "Q"}])
    assert (sys_, text) == ("S", "Q")
    sys_, text = m._prompt([{"role": "user", "content": "Q"}, {"role": "assistant", "content": "A"}, {"role": "user", "content": "R"}])
    assert "[사용자]\nQ" in text and "[AURA(이전 답)]\nA" in text and text.endswith("이름표 없이).")


def test_settings_and_bridge_endpoints(tmp_path, monkeypatch):
    from tests.test_webhwp import _login, _setup
    app = _setup(tmp_path, monkeypatch)
    from fastapi.testclient import TestClient
    kim = TestClient(app)
    assert _login(kim, "kim", "pass-12345678")
    r = kim.get("/settings")
    assert r.status_code == 200 and "AI 모델" in r.text and "연결 전" in r.text and "기본 서버" in r.text
    kim.post("/settings/claude/token", follow_redirects=False)
    page = kim.get("/settings").text
    import re
    tok = re.search(r"aura-cb-[A-Za-z0-9_\-]+", page).group(0)
    assert tok not in kim.get("/settings").text                     # 한 번만 보인다
    from fastapi.testclient import TestClient
    anon = TestClient(app)
    assert anon.get("/api/claude-bridge/next?wait=0", headers={"Authorization": "Bearer nope"}).status_code == 401
    r = anon.get("/api/claude-bridge/next?wait=0", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 204 and cb.alive("kim")
    assert anon.post("/api/claude-bridge/result", headers={"Authorization": f"Bearer {tok}"}, json={"id": "x", "ok": True}).status_code == 404
    kim.post("/settings/claude/scope", data={"scope": "all", "model": "sonnet"}, follow_redirects=False)
    assert cb.load(app.state.db, "kim")["scope"] == "all" and cb.load(app.state.db, "kim")["model"] == "sonnet"
    kim.post("/settings/claude/scope", data={"scope": "off", "model": "--dangerous"}, follow_redirects=False)
    assert cb.load(app.state.db, "kim")["scope"] == "off" and cb.load(app.state.db, "kim")["model"] == ""


def test_reported_usage_is_clamped(monkeypatch):
    """보안 검토: 연결 프로그램이 알린 사용량은 믿지 않는다 — 정수·0~상한, 못 읽으면 0."""
    _fresh(monkeypatch)
    job = {"user": "kim", "event": threading.Event(), "result": None, "taken": True}
    cb._jobs["j1"] = job
    assert cb.put_result("kim", "j1", {"ok": True, "content": "x", "usage": {"input_tokens": "abc", "output_tokens": -5e30}})
    assert job["result"]["usage"] == {"input_tokens": 0, "output_tokens": 0}
    cb._jobs["j2"] = dict(job, event=threading.Event())
    cb.put_result("kim", "j2", {"ok": True, "content": "x", "usage": {"input_tokens": 10**12, "output_tokens": 7}})
    assert cb._jobs["j2"]["result"]["usage"] == {"input_tokens": cb.MAX_TOKENS_REPORTED, "output_tokens": 7}
