"""그래프 재구축 뒤 캐시 미리 채우기(12-07) — 앱 시작 때 뒤 스레드가 kg_store.version 이 바뀌면 사업·연차 뼈대를 채워 둔다."""
from __future__ import annotations

import time

from fastapi.testclient import TestClient

from tests.test_accounts import _app
from zzaimy.app import kg_view
from zzaimy.graph import kg_store


def test_graph_cache_is_warmed_after_rebuild(tmp_path, monkeypatch):
    monkeypatch.setenv("ZZAIMY_WARM_GRAPH", "1")
    app = _app(tmp_path)
    db = app.state.db
    kg_store.ensure(db)
    with db._conn() as conn:
        kg_store.put_node(conn, "program:x", "program", "은하 사업")
    kg_store.mark_built(db)
    kg_view._SKELETON.clear()
    with TestClient(app):                    # startup 훅이 돈다
        key = (str(db.path), kg_store.version(db))
        for _ in range(50):
            hit = kg_view._SKELETON.get("v")
            if hit and hit[0] == key:
                break
            time.sleep(0.1)
        hit = kg_view._SKELETON.get("v")
        assert hit and hit[0] == key and "program:x" in hit[1]
