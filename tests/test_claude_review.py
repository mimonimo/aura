"""작업 다시 보기 담당(12-12) — 켜져 있고 연결이 살아 있을 때만, 짚은 점은 에이전트에게, 기록은 개발자 화면에."""
from pathlib import Path

from zzaimy.app import claude_bridge, claude_review as cr


class _DB(dict):
    def get_setting(self, k, d=""):
        return self.get(k, d)

    def set_setting(self, k, v):
        self[k] = v


def test_review_only_when_on_and_alive(tmp_path, monkeypatch):
    db = _DB()
    sent = []
    monkeypatch.setattr(claude_bridge, "alive", lambda u: u == "jun")
    monkeypatch.setattr(claude_bridge, "call_as", lambda u, m, label, wait=0: sent.append((u, m)) or
                        "- [2.1] 다른 장에 썼다 — 옮긴다\n- [표5] 서식 표가 빈 채 남았다 — rebuild\n[작업 방법] 번호만 준 요청은 앞 요청의 장을 따른다")
    kw = dict(request="2.1 써 줘", final_msg="썼다", before=None, after=b"", steps=["hwp_write"], meta={"session": 1, "user": "kim"})
    monkeypatch.setattr(cr, "changed_fields", lambda b, a: [("절:2.1.1. 추진배경", "", "새 글")])
    assert cr.review(db, tmp_path, **kw) == "" and not sent                   # 꺼짐
    cr.set_on(db, "jun", True)
    out = cr.review(db, tmp_path, **kw)
    assert out.startswith("- 2.1] ") is False and "다른 장에 썼다" in out and "rebuild" in out
    assert sent[0][0] == "jun" and "새 글" in sent[0][1][1]["content"] and "2.1 써 줘" in sent[0][1][1]["content"]
    rec = cr.recent(tmp_path)[0]
    assert rec["user"] == "kim" and len(rec["issues"]) == 2 and rec["methods"] == ["번호만 준 요청은 앞 요청의 장을 따른다"]
    monkeypatch.setattr(claude_bridge, "alive", lambda u: False)               # 연결 프로그램이 꺼지면 다시 보기 없이
    assert cr.review(db, tmp_path, **kw) == ""
    monkeypatch.setattr(claude_bridge, "alive", lambda u: True)
    monkeypatch.setattr(claude_bridge, "call_as", lambda *a, **k: "문제 없음")
    assert cr.review(db, tmp_path, **kw) == "" and cr.recent(tmp_path)[0]["ok"] is True


def test_reviews_page_and_toggle_are_dev_only(tmp_path):
    """다시 보기 기록·켜기는 개발자 계정만 — 일반 계정은 기록 화면이 없고(404) 켜기도 바뀌지 않으며 설정 화면에 그 줄이 없다."""
    from fastapi.testclient import TestClient
    from tests.test_accounts import _app, _login
    app = _app(tmp_path)
    app.state.accounts["kim"] = app.state.new_account("kim", "pass-12345678", "staff")
    app.state.accounts["dv"] = app.state.new_account("dv", "pass-12345678", "dev")
    c = TestClient(app)
    _login(c, "kim", "pass-12345678")
    assert c.get("/dev/claude-reviews", follow_redirects=False).status_code in (303, 403, 404)
    c.post("/settings/claude/review", data={"on": "1"}, follow_redirects=False)
    assert not cr.load(app.state.db).get("on")
    assert "작업 다시 보기" not in c.get("/settings").text
    d = TestClient(app)
    _login(d, "dv", "pass-12345678")
    d.post("/settings/claude/review", data={"on": "1"}, follow_redirects=False)
    assert cr.load(app.state.db) == {**cr.load(app.state.db), "on": True, "reviewer": "dv"}
    assert d.get("/dev/claude-reviews").status_code == 200 and "다시 보기 기록" in d.get("/dev/claude-reviews").text
