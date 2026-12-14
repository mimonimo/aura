"""마무리 검수 담당(12-12) — 켜져 있고 연결이 살아 있을 때만, 짚은 점은 에이전트에게, 기록은 개발자 화면에."""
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
    from zzaimy.generate import outbound
    monkeypatch.setattr(outbound, "mask_messages", lambda m, v: m)          # 가림 도구 없이 — 가림은 아래 따로 본다
    monkeypatch.setitem(claude_bridge._DB, "role_of", lambda u: "dev")
    kw = dict(request="2.1 써 줘", final_msg="썼다", before=None, after=b"", steps=["hwp_write"], meta={"session": 1, "user": "kim"})
    monkeypatch.setattr(cr, "changed_fields", lambda b, a: [("절:2.1.1. 추진배경", "", "새 글")])
    assert cr.review(db, tmp_path, **kw) == "" and not sent                   # 꺼짐
    cr.set_on(db, "jun", True)
    out = cr.review(db, tmp_path, **kw)
    assert out.startswith("- 2.1] ") is False and "다른 장에 썼다" in out and "rebuild" in out
    assert sent[0][0] == "jun" and "새 글" in sent[0][1][1]["content"] and "2.1 써 줘" in sent[0][1][1]["content"]
    rec = cr.recent(tmp_path)[0]
    assert rec["user"] == "kim" and len(rec["issues"]) == 2 and rec["methods"] == ["번호만 준 요청은 앞 요청의 장을 따른다"]
    monkeypatch.setattr(claude_bridge, "alive", lambda u: False)               # 연결 프로그램이 꺼지면 마무리 검수 없이
    assert cr.review(db, tmp_path, **kw) == ""
    monkeypatch.setattr(claude_bridge, "alive", lambda u: True)
    monkeypatch.setattr(claude_bridge, "call_as", lambda *a, **k: "문제 없음")
    assert cr.review(db, tmp_path, **kw) == "" and cr.recent(tmp_path)[0]["ok"] is True


def test_reviews_page_and_toggle_are_dev_only(tmp_path):
    """마무리 검수 기록·켜기는 개발자 계정만 — 일반 계정은 기록 화면이 없고(404) 켜기도 바뀌지 않으며 설정 화면에 그 줄이 없다."""
    from fastapi.testclient import TestClient
    from tests.test_accounts import _app, _login
    app = _app(tmp_path)
    app.state.accounts["kim"] = app.state.new_account("kim", "pass-12345678", "staff")
    app.state.accounts["dv"] = app.state.new_account("dv", "pass-12345678", "dev")
    c = TestClient(app)
    _login(c, "kim", "pass-12345678")
    assert c.get("/dev/final-reviews", follow_redirects=False).status_code in (303, 403, 404)
    c.post("/settings/claude/review", data={"on": "1"}, follow_redirects=False)
    assert not cr.load(app.state.db).get("on")
    assert "마무리 검수" not in c.get("/settings").text
    d = TestClient(app)
    _login(d, "dv", "pass-12345678")
    d.post("/settings/claude/review", data={"on": "1"}, follow_redirects=False)
    assert cr.load(app.state.db) == {**cr.load(app.state.db), "on": True, "reviewer": "dv"}
    assert d.get("/dev/final-reviews").status_code == 200 and "마무리 검수 기록" in d.get("/dev/final-reviews").text
    assert "마무리 검수" not in d.get("/settings").text and "마무리 검수 켜짐" in d.get("/dev/work-knowledge").text   # 켜고 끄기는 작업 방법 지식 화면(12-14)


def test_reviewer_must_still_be_dev_and_masking_failure_blocks(tmp_path, monkeypatch):
    """보안 검토 12-12 — 담당이 개발자 권한을 잃으면 맡기지 않고, 가림을 못 하면 보내지 않는다."""
    from zzaimy.generate import outbound
    db = _DB()
    cr.set_on(db, "jun", True)
    monkeypatch.setattr(claude_bridge, "alive", lambda u: True)
    sent = []
    monkeypatch.setattr(claude_bridge, "call_as", lambda *a, **k: sent.append(a) or "- [x] y — z")
    monkeypatch.setattr(cr, "changed_fields", lambda b, a: [("절:1", "", "글")])
    kw = dict(request="써 줘", final_msg="썼다", before=None, after=b"", steps=[], meta={})
    monkeypatch.setitem(claude_bridge._DB, "role_of", lambda u: "staff")
    assert cr.reviewer(db) == "" and cr.review(db, tmp_path, **kw) == "" and not sent
    monkeypatch.setitem(claude_bridge._DB, "role_of", lambda u: "dev")
    def _boom(m, v):
        raise outbound.OutboundBlocked("가림 도구 없음")
    monkeypatch.setattr(outbound, "mask_messages", _boom)
    assert cr.review(db, tmp_path, **kw) == "" and not sent and "가림 실패" in cr.recent(tmp_path)[0]["error"]


def test_issue_about_mask_token_is_not_passed_to_agent(tmp_path, monkeypatch):
    """보낼 때 가린 표지([[KR_NAME_1]])를 문서 글로 보고 짚은 점은 에이전트에게 돌려주지 않는다(12-12 첫 검수)."""
    db = _DB()
    monkeypatch.setattr(claude_bridge, "alive", lambda u: True)
    monkeypatch.setitem(claude_bridge._DB, "role_of", lambda u: "dev")
    monkeypatch.setattr(claude_bridge, "call_as", lambda *a, **k:
                        "- [표 머리] 「[[KR_NAME_1]] 감축」 가림 표지가 남았다 — 고친다\n- [표23] 같은 표를 하나 더 붙였다 — 지운다")
    from zzaimy.generate import outbound
    monkeypatch.setattr(outbound, "mask_messages", lambda m, v: m)
    monkeypatch.setattr(cr, "changed_fields", lambda b, a: [("절:1.1", "", "새 글")])
    cr.set_on(db, "jun", True)
    out = cr.review(db, tmp_path, request="1.1 써 줘", final_msg="썼다", before=None, after=b"", steps=[], meta={})
    assert "표23" in out and "KR_NAME" not in out and "가림" not in out
