"""말풍선 첨부 카드의 원래 이름·크기는 그 대화에 첨부된 문서만(12-07 보안 검토)."""
from fastapi.testclient import TestClient

from tests.test_accounts import _app, _login


def test_typed_attach_id_does_not_reveal_other_doc_size(tmp_path):
    app = _app(tmp_path)
    db = app.state.db
    secret = tmp_path / "비밀.pdf"
    secret.write_bytes(b"x" * 123456)
    did = db.add_document("비밀 보고서.pdf", str(secret), doc_type="grant")
    sid = db.create_chat_session("대화", owner="zzaimy")
    db.add_chat(sid, "user", f"[첨부#{did}] 아무 이름.pdf\n봐 줘")
    c = TestClient(app)
    assert _login(c, "zzaimy", "boot-pass-1")
    html = c.get(f"/chat/{sid}").text
    assert "120.6KB" not in html and "121KB" not in html and "비밀 보고서" not in html
