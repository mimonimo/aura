#!/usr/bin/env python3
"""관리·개발 화면 시간 재기 — 임시 폴더에 운영과 비슷한 크기의 설정 표(만여 줄, 큰 값)·계정·부서를 만들고 화면을 연다.

운영 DB·설정을 읽지 않는다(시험은 임시 DB). 처음·두 번째 시간과, --profile 이면 우리 코드 함수별 누적 시간을 보인다.
사용: PYTHONPATH=src .venv/bin/python scripts/240_admin_pages_bench.py [--settings 10500] [--users 120] [--profile]
"""
from __future__ import annotations

import argparse
import cProfile
import io
import json
import os
import pstats
import sys
import tempfile
import threading
import time
from pathlib import Path

_orig_start = threading.Thread.start


_SKIP = {"auto-reindex", "drive-share-sweep", "drive-share", "weekly-schedule", "org-reconcile", "requeue-stalled", "warm-nouns",
         "warm-graph", "dept-drive-sync"}


def _start(self):                                   # 이름 붙은 배경 작업만 끈다(측정만) — 요청 처리 스레드는 그대로(scripts/221 과 같은 목록)
    if self.name in _SKIP:
        return
    _orig_start(self)


PATHS = ["/team", "/api/org", "/api/org/accounts", "/api/org/members?dept={dept}", "/dev", "/dev/rag", "/dev/train",
         "/dev/tools", "/dev/docs", "/dev/pii"]


def build(tmp: Path, n_settings: int, n_users: int):
    os.environ["ZZAIMY_DATA_DIR"] = str(tmp)
    os.environ["ZZAIMY_DEV_PASSWORD"] = "bench-dev-pass-1"            # 임시 앱의 관리자(무작위면 첫 로그인이 설정 화면으로 간다)
    threading.Thread.start = _start
    from fastapi.testclient import TestClient

    from tests.test_app import FakeDrafter, FakeProcessor
    from zzaimy.app import dept_dictionary, rag_spaces
    from zzaimy.app.main import create_app

    app = create_app(db_path=tmp / "t.db", inbox_dir=tmp / "inbox", processor=FakeProcessor(), drafter=FakeDrafter(),
                     password="boot-pass-1")
    depts = [f"부서{i:02d}팀" for i in range(12)]
    tops = ["가처", "나처"]
    cfg = rag_spaces.config(tmp)
    for d in tops + depts:
        cfg, err = rag_spaces.create_dept_rag(cfg, d)
        assert not err, err
    rag_spaces.save_config(cfg, tmp)
    for i, d in enumerate(depts):
        dept_dictionary.set_parent(tmp, d, tops[i % 2])
    db = app.state.db
    big = "가" * 3000
    with db._conn() as conn:                          # 편집기 문서 정보·대화 기록처럼 큰 값이 대부분인 설정 표
        conn.executemany("INSERT INTO settings (key, value) VALUES (?, ?)",
                         [(f"webhwp_meta:{i}", big) for i in range(n_settings)])
    tokens = {}
    proto = app.state.new_account("user000", "pass-word-1", "staff", "USER000")    # 해시는 한 번만(계정마다 하면 준비만 몇 분)
    for i in range(n_users):
        uid = f"user{i:03d}"
        a = dict(proto, name=uid.upper())
        a["dept"] = depts[i % len(depts)]
        a["grade"] = "member"
        app.state.accounts[uid] = a
        if i % 3 == 0:
            email = f"{uid}@ync.ac.kr"
            db.set_setting(f"google_account:{uid}", email)
            tokens[email] = {"granted_at": "2026-12-01", "scopes": ["https://www.googleapis.com/auth/documents"]}
    app.state.save_accounts()
    for d in depts[:4]:
        db.set_setting(f"google_account_dept:{d}", "user000@ync.ac.kr")
        db.set_setting(f"google_root:{d}", "folder-id-0123456789")
    (tmp / "gdrive_tokens.json").write_text(json.dumps(tokens), encoding="utf-8")
    c = TestClient(app, raise_server_exceptions=False)
    r = c.post("/login", data={"username": "zzdev", "pw": os.environ["ZZAIMY_DEV_PASSWORD"]}, follow_redirects=False)
    if r.status_code != 303:
        print("로그인 실패", r.status_code, r.headers.get("location"), file=sys.stderr)
    return app, c, depts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--settings", type=int, default=10500)
    ap.add_argument("--users", type=int, default=120)
    ap.add_argument("--profile", action="store_true")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="aura-bench-") as td:
        app, c, depts = build(Path(td), args.settings, args.users)
        for p in PATHS:
            p = p.format(dept=depts[0])
            t = time.monotonic(); r = c.get(p, follow_redirects=False); a = time.monotonic() - t
            pr = cProfile.Profile() if args.profile else None
            if pr:
                pr.enable()
            t = time.monotonic(); c.get(p, follow_redirects=False); b = time.monotonic() - t
            print(f"{r.status_code} {a:6.3f} {b:6.3f} {p}", flush=True)
            if pr:
                pr.disable()
                s = io.StringIO(); pstats.Stats(pr, stream=s).sort_stats("cumulative").print_stats("/src/zzaimy/", 12)
                print("\n".join("   " + ln for ln in s.getvalue().splitlines() if "/src/zzaimy/" in ln))
    return 0


if __name__ == "__main__":
    sys.exit(main())
