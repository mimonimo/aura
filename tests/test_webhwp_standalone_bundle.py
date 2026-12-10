"""개발 현황 「배포」 탭 — 웹 기안기 단독 설치본 묶음(우리 코드만, 한컴 webhwpctrl·data 제외)과 관리자 전용."""
from __future__ import annotations

import io
import zipfile

from fastapi.testclient import TestClient

from tests.test_accounts import _app, _login
from zzaimy.webhwp_standalone import bundle


def test_bundle_has_only_our_code_and_runs_standalone_modules():
    mods = bundle.modules()
    assert "webhwp_standalone.app" in mods and "app.webhwp_mcp" in mods and "app.webhwp_edit_ops" in mods
    assert "app.main" not in mods                                       # AURA 앱 본체는 실리지 않는다
    names = zipfile.ZipFile(io.BytesIO(bundle.build())).namelist()
    assert "webhwp-standalone/INSTALL.txt" in names and "webhwp-standalone/src/zzaimy/webhwp_standalone/app.py" in names
    assert "webhwp-standalone/src/zzaimy/app/static/webhwp-wrapper.js" in names
    assert not [n for n in names if "webhwpctrl" in n.lower() or "/data/" in n or ".env" in n]
    assert "사용 허가" in zipfile.ZipFile(io.BytesIO(bundle.build())).read("webhwp-standalone/INSTALL.txt").decode("utf-8")
    assert bundle._DENY.search("src/zzaimy/app/static/webhwpctrl/js/x.js") and bundle._DENY.search("data/a.hwpx")


def test_deploy_tab_is_dev_only(tmp_path):
    app = _app(tmp_path)
    app.state.accounts["d1"] = app.state.new_account("d1", "pass-12345678", "dev")
    app.state.accounts["s1"] = app.state.new_account("s1", "pass-12345678", "staff")
    dev, staff = TestClient(app), TestClient(app)
    assert _login(dev, "d1", "pass-12345678") and _login(staff, "s1", "pass-12345678")
    page = dev.get("/dev?tab=deploy").text
    assert 'data-tab="paneDeploy"' in page and "한컴 웹기안기 사용 허가는 설치하는 기관이 따로 확인" in page
    s = dev.get("/dev/deploy/summary").json()
    assert s["modules"] > 10 and "webhwp_standalone.app" in s["own"]
    r = dev.get("/dev/deploy/webhwp-standalone.zip")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert staff.get("/dev/deploy/webhwp-standalone.zip", follow_redirects=False).status_code in (303, 403)
    assert staff.get("/dev/deploy/summary", follow_redirects=False).status_code in (303, 403)
