"""도구·모델 연결(/dev/tools)·개인정보 점검(/dev/pii)·품질(/dev/quality) 화면 정리의 재발 방지."""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from tests.test_app import FakeDrafter, FakeProcessor
from zzaimy.app import pii_audit
from zzaimy.app.main import create_app
from zzaimy.eval import retrieval_eval as rev


@pytest.fixture
def client(tmp_path):
    app = create_app(
        db_path=tmp_path / "test.db", inbox_dir=tmp_path / "inbox",
        processor=FakeProcessor(), drafter=FakeDrafter(),
    )
    return TestClient(app)


def _active_nav(page: str) -> list[str]:
    """사이드바에서 켜진 메뉴 — 화면 안 탭 줄(class="on")은 세지 않는다."""
    return re.findall(r'<a[^>]*href="([^"]+)"[^>]*class="active"[^>]*aria-current="page"', page)


# ---- 도구·모델 연결 ----

def test_tools_has_own_address_and_sidebar_link(client):
    r = client.get("/dev/tools")
    assert r.status_code == 200
    assert "<title>도구·모델 연결" in r.text
    assert _active_nav(r.text) == [] and "data-developer-navigation" not in r.text   # 12-10: 설정 창 항목 — 개발 사이드바 밖
    assert 'data-settings-go="/dev/tools"' in r.text
    assert 'href="/dev/train?tab=settings"' not in r.text
    assert _active_nav(client.get("/dev/train").text) == ["/dev/train"]
    # 옛 주소(tab=settings) 넘기기는 10-25 에 지웠다 — 연결 안내는 처음부터 /dev/tools 로 간다
    assert client.get("/dev/train?tab=settings", follow_redirects=False).status_code == 200
    assert client.get("/dev/tools?ok=저장").text.count("저장") >= 1


def test_tools_holds_external_connections(client):
    """외부 연결은 웹 검색 제공자 한 줄 — 구독 CLI(Claude Code·Codex) 인증 확인은 실행 경로가 없어 지웠다(10-25)."""
    page = client.get("/dev/tools").text
    assert "외부 연결" in page and "웹 검색" in page
    assert "구독" not in page and "subscriptions/check" not in page
    assert client.post("/dev/pii/subscriptions/check", follow_redirects=False).status_code in (404, 405)


def test_tools_folds_internal_addresses(client, monkeypatch, tmp_path):
    from zzaimy.app import main as app_main
    from zzaimy.generate import llm_connections as lc, model_config

    lc.configure(tmp_path / "llm.json"); model_config.set_override("", ""); model_config.reset_status_cache()
    lc.add("교내 DGX", "vllm", "http://10.9.8.7:11434/v1", "", "")
    monkeypatch.setattr(app_main, "_live_models_cached", lambda cid, ttl=0: {"ok": True, "models": [], "error": ""})
    page = client.get("/dev/tools").text
    row = page.split('class="srv-row"', 1)[1].split("</div>", 1)[0]
    assert 'data-addr hidden>http://10.9.8.7:11434/v1' in row          # 주소는 접힌 칸에만
    assert "data-addr-toggle" in page and "연결 주소 보기" in page
    assert "<details" not in page and "▶" not in page
    lc.configure(tmp_path / "none.json"); model_config.set_override("", ""); model_config.reset_status_cache()


# ---- 개인정보 점검 ----

def test_pii_tab_bar_comes_first_on_every_tab(client):
    for view in ("policy", "checks", "history"):
        page = client.get(f"/dev/pii?view={view}").text
        body = page.split('<div class="privacy-page">', 1)[1]
        assert body.lstrip().startswith('<nav class="privacy-nav'), view
        assert "외부 연결" not in body.split("</nav>", 1)[0]


def test_pii_checks_use_korean_detector_labels_and_context(client):
    db = client.app.state.db
    db.set_setting(pii_audit.SCAN_KEY, json.dumps({
        "at": "2026-10-13T04:47:00+00:00", "detectors": ["KR_RRN", "KR_BRN", "KR_STUDENT_ID"],
        "scanned": {"docs": 1}, "hits": 2, "by_type": {"KR_BRN": 2}, "docs": [], "excluded_docs": 0,
        "elapsed_ms": 10,
    }))
    page = client.get("/dev/pii?view=checks").text
    assert "탐지 항목: 주민등록번호, 사업자등록번호, 학번·수험번호" in page
    assert ">KR_BRN" not in page and "탐지기:" not in page
    assert "2026-10-13 13:47" in page
    assert "scan-context" in page and "오탐" in page


def test_pii_history_empty_state_is_plain(client):
    page = client.get("/dev/pii?view=history").text
    assert "가리기 기록 없음" in page
    assert "보증하지 않습니다" not in page


# ---- 품질·성능 ----

def _write_eval(tmp_path, embedding: str, n_chunks: int):
    eval_dir = tmp_path / "eval"
    eval_dir.mkdir(exist_ok=True)
    (eval_dir / "retrieval-latest.json").write_text(json.dumps({
        "schema": 1, "measured_at": "2026-09-29T10:00:00+09:00", "n_queries": 8, "n_chunks": n_chunks,
        "embedding_model": embedding,
        "rows": [{"method": "하이브리드", "production": True, "n": 8, "recall_at_1": 0.5,
                  "recall_at_5": 0.75, "recall_at_10": 1.0, "mrr_at_10": 0.625, "note": None}],
        "notes": [],
    }, ensure_ascii=False), encoding="utf-8")


def test_quality_folds_measurement_from_other_config(client, tmp_path, monkeypatch):
    from zzaimy.app import embed_search

    monkeypatch.setattr(rev, "QUERIES_PATH", tmp_path / "없음.jsonl")
    monkeypatch.setattr(rev, "LOG_PATH", tmp_path / "eval.log")
    monkeypatch.setattr(embed_search, "_index_model_name", lambda: "zzaimy-embed-v2")
    _write_eval(tmp_path, "KURE-v1", 539)
    main = client.get("/dev/quality").text
    assert "현재 구성 측정 없음" in main and "0.625" not in main          # 첫 화면은 타일·카드에 한 줄만, 옛 수치는 없음
    page = client.get("/dev/quality/regulation").text
    assert "현재 구성 측정 없음" in page and "지난 측정(구성 다름)" in page
    top = page.split("현재 구성 측정 없음", 1)[0]
    assert "0.625" not in top                                   # 옛 수치는 위에 내걸지 않는다
    assert "0.625" in page.split("지난 측정(구성 다름)", 1)[1]   # 접힌 칸 안에만
    assert "문답 학습 데이터 품질" not in page


def test_quality_same_config_shows_numbers_plainly(client, tmp_path, monkeypatch):
    from zzaimy.app import embed_search

    monkeypatch.setattr(rev, "QUERIES_PATH", tmp_path / "없음.jsonl")
    monkeypatch.setattr(rev, "LOG_PATH", tmp_path / "eval.log")
    monkeypatch.setattr(embed_search, "_index_model_name", lambda: "KURE-v1")
    _write_eval(tmp_path, "KURE-v1", 539)
    assert "0.625" in client.get("/dev/quality").text                     # 운영 구성 줄은 첫 화면 카드에
    page = client.get("/dev/quality/regulation").text
    assert "0.625" in page and "지난 측정(구성 다름)" not in page and "현재 구성 측정 없음" not in page


def test_quality_overview_is_tiles_and_short_cards(client, tmp_path, monkeypatch):
    """품질·성능 첫 화면(10-27) — 영역마다 같은 크기 타일 한 칸, 카드는 핵심 줄만, 자세히는 카드마다 하나.
    측정 중 표시는 카드 머리 배지 한 곳(카드 밖 떠 있는 문장 없음). 자세히 화면도 사이드바는 품질·성능."""
    import os
    from zzaimy.app import dev_nav, embed_search

    monkeypatch.setattr(rev, "QUERIES_PATH", tmp_path / "없음.jsonl")
    monkeypatch.setattr(rev, "LOG_PATH", tmp_path / "eval.log")
    monkeypatch.setattr(embed_search, "_index_model_name", lambda: "KURE-v1")
    _write_eval(tmp_path, "KURE-v1", 539)
    (tmp_path / "eval" / rev.RUNNING_NAME).write_text(json.dumps({"pid": os.getpid(), "started_at": "2026-10-27T03:00:00+09:00"}))
    page = client.get("/dev/quality").text
    tiles = page.split('class="q-tiles"', 1)[1].split("</nav>", 1)[0]
    assert tiles.count('class="q-tile"') == 4
    for name in ("규정 검색", "사업 문서 검색", "모델 비교", "추출 품질"):
        assert name in tiles
    assert "R@1 0.500 · MRR 0.625" in tiles
    assert "측정 상태를 확인하고 있습니다" not in page and page.count('id="eval-live"') == 1
    assert 'class="pill processing" id="eval-live"' in page.split('id="regulation"', 1)[1].split("</h2>", 1)[0]
    for href in ("/dev/quality/regulation", "/dev/quality/grant-search"):
        assert page.count(f'href="{href}"') == 1
        sub = client.get(href)
        assert sub.status_code == 200 and '<a href="/dev/quality" class="active" aria-current="page">' in sub.text
        assert dev_nav.owner(href) == "/dev/quality" and dev_nav.parent(href)[0] == "/dev/quality"
    for k in ('id="rcForm"', "왜 느린가", ">R@10</th>"):          # 비교 폼·설명·전체 표는 자세히 화면에만
        assert k not in page, (k, page[max(0, page.find(k) - 300):page.find(k) + 40])
