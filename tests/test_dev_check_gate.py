"""앞단 nginx auth_request 용 /auth/dev-check — 개발자만 204(TensorBoard 같은 로그인 없는 도구를 그 뒤에 둔다, 12-10)."""
from pathlib import Path

from fastapi.testclient import TestClient


def test_nginx_conf_gates_tb_and_redirects_http():
    conf = (Path(__file__).resolve().parents[1] / "deploy/nginx/aura-https.conf").read_text()
    assert "auth_request /_aura_dev_check" in conf and "/auth/dev-check" in conf
    assert "return 301 https://$host$request_uri" in conf
    assert "location /lf/" not in conf              # 앱을 평문으로 여는 옛 길은 없다


def test_dev_check_roles(tmp_path):
    from tests.test_accounts import _app, _login
    app = _app(tmp_path)
    app.state.accounts["kim"] = app.state.new_account("kim", "pass-12345678", "staff")
    app.state.accounts["dv"] = app.state.new_account("dv", "pass-12345678", "dev")
    h = {"Sec-Fetch-Dest": "empty"}
    assert TestClient(app).get("/auth/dev-check", headers=h, follow_redirects=False).status_code == 401
    c = TestClient(app)
    _login(c, "kim", "pass-12345678")
    assert c.get("/auth/dev-check", headers=h, follow_redirects=False).status_code == 403
    d = TestClient(app)
    _login(d, "dv", "pass-12345678")
    assert d.get("/auth/dev-check", headers=h, follow_redirects=False).status_code == 204
