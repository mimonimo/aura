"""관리 화면 성능 고침의 동작 보존 — 여럿을 한 번에 볼 때(overview)와 한 사람씩 볼 때(user_status)가 같은 답,
토큰 파일 기억은 파일이 바뀌면 새로 읽기, 조직도 되돌리기는 자기가 건드리는 설정 갈래만. 사람·부서는 모두 가짜 값."""

from __future__ import annotations

import json
import os

from zzaimy.app import user_admin
from zzaimy.app.db import Database
from zzaimy.ingest import gdocs, gdrive


def _tokens(tmp_path, emails):
    p = tmp_path / "gdrive_tokens.json"
    p.write_text(json.dumps({e: {"granted_at": "2026-12-01", "scopes": [gdocs.DOCS_SCOPE]} for e in emails}), encoding="utf-8")
    return p


def test_overview_matches_one_by_one_status(tmp_path, monkeypatch):
    """overview 의 설정 묶음(_SettingsSnap)·memo 가 user_status 하나씩 부른 것과 같다 — 부서 드라이브(google_root_shared) 부서 포함."""
    monkeypatch.setenv("ZZAIMY_DATA_DIR", str(tmp_path))
    _tokens(tmp_path, ["a@ync.ac.kr", "dept@ync.ac.kr", "old@ync.ac.kr"])
    db = Database(tmp_path / "t.db")
    accounts = {f"u{i}": {"role": "staff", "dept": ("가팀" if i % 2 else "나팀"), "name": f"U{i}"} for i in range(6)}
    db.set_setting("google_account:u0", "a@ync.ac.kr")
    db.set_setting("google_account:u1", "gone@ync.ac.kr")                 # 토큰 없는 계정 — 이음은 있으나 허용 아님
    db.set_setting("google_account:u3", "a@ync.ac.kr")                    # 부서 드라이브 부서 사람 — 본인 이음보다 부서 계정이 먼저
    db.set_setting("google_account_dept:가팀", "dept@ync.ac.kr")
    db.set_setting("google_root_shared:가팀", "1")                       # 부서 드라이브 — doc_account_for 가 부서 계정을 먼저
    db.set_setting("google_account_dept:나팀", "old@ync.ac.kr")
    data = user_admin.overview(db, accounts, tmp_path)
    got = {u["user"]: u for u in data["users"]}
    for uid, a in accounts.items():
        one = user_admin.user_status(db, uid, a["dept"])
        for k in ("bound", "bound_ok", "effective", "via", "domain", "app_ready"):
            assert got[uid][k] == one[k], (uid, k)
    assert got["u1"]["via"] == "부서 공용" and got["u1"]["effective"] == "dept@ync.ac.kr"
    assert got["u0"]["via"] == "본인" and got["u2"]["effective"] == "old@ync.ac.kr"
    assert got["u3"]["effective"] == "dept@ync.ac.kr" and got["u3"]["via"] == "부서 공용"


def test_list_accounts_rereads_when_token_file_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("ZZAIMY_DATA_DIR", str(tmp_path))
    assert gdrive.list_accounts() == []
    p = _tokens(tmp_path, ["a@ync.ac.kr"])
    first = gdrive.list_accounts()
    assert [a["email"] for a in first] == ["a@ync.ac.kr"]
    first[0]["scopes"].append("x")                                          # 받은 쪽이 고쳐도 기억한 값은 그대로
    assert gdrive.list_accounts()[0]["scopes"] == [gdocs.DOCS_SCOPE]
    gdrive.revoke("a@ync.ac.kr")                                            # 저장(os.replace)은 열쇠를 바꾼다
    assert gdrive.list_accounts() == []
    _tokens(tmp_path, ["b@ync.ac.kr", "c@ync.ac.kr"])
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert [a["email"] for a in gdrive.list_accounts()] == ["b@ync.ac.kr", "c@ync.ac.kr"]


def test_bindings_and_disconnect_use_one_read(tmp_path):
    db = Database(tmp_path / "t.db")
    db.set_setting("google_account:kim", " k@ync.ac.kr ")
    assert user_admin.bindings(db, ["kim", "lee"]) == {"kim": "k@ync.ac.kr", "lee": ""}


def test_org_snapshot_restores_only_its_settings(tmp_path):
    """조직도 쓰기가 실패해 되돌릴 때 — 부서 구글 설정·프로젝트 공유만 되돌리고, 그 사이 남이 쓴 다른 설정(편집기 문서 정보 등)은 그대로."""
    from types import SimpleNamespace

    from zzaimy.app import org_routes
    db = Database(tmp_path / "t.db")
    db.set_setting("google_root:가팀", "folder-a")
    db.set_setting("project_shares:3", '{"items": []}')
    db.set_setting("webhwp_meta:1", '{"owner": "kim"}')
    st = SimpleNamespace(db=db, data_dir=None, accounts={})
    snap = org_routes.Snapshot(st)
    assert set(snap.settings) == {"google_root:가팀", "project_shares:3"}
    db.set_setting("google_root:가팀", "")                                  # 조직도 쓰기가 바꾼 것
    db.set_setting("google_root:나팀", "folder-b")
    db.set_setting("webhwp_meta:1", '{"owner": "lee"}')                     # 그 사이 다른 화면이 쓴 것
    snap.restore({})
    assert db.get_setting("google_root:가팀") == "folder-a" and db.get_setting("google_root:나팀") == ""
    assert db.get_setting("webhwp_meta:1") == '{"owner": "lee"}'
