"""규정 검색 후보·꼬리 자르기 — 12-28 규정 QA 검색누락 진단에서 나온 두 규칙.

· 어휘 몫: 어휘 상위 조각은 융합 순위가 밀려도 리랭커 후보에 든다(어휘 가중 0.4 로는 임베딩 20위보다 늘 낮았다)
· 최소 남김: 리랭커 눈금이 가팔라도 순위대로 몇 개는 남긴다(1위 대비 비율로만 자르면 거의 늘 1개)
"""
from __future__ import annotations

from zzaimy.app import regulations as R
from zzaimy.app.rerank import prune_scored


def _chunk(i: int, text: str) -> dict:
    return {"id": i, "doc_id": 100 + i, "reg_title": f"규정{i}", "heading": f"제{i}조(내용)", "content": text}


def _body(i: int) -> str:
    return (f"제{i}조(내용) 이 조는 {i}번째 시험용 조문으로 학생 지원 업무의 처리 기준과 신청 절차, "
            f"제출 서류와 처리 기한을 정한다. 담당 부서는 접수한 날부터 {i + 3}일 안에 결과를 알린다.")


def test_prune_keeps_min_by_rank_even_with_steep_scores():
    a, b, c, d = ({"h": x} for x in "가나다라")
    scored = [(a, 0.98), (b, 0.004), (c, 0.002), (d, 0.0001)]
    kept, weak = prune_scored(scored)
    assert kept == [a] and weak is False                      # 예전 동작 그대로(최소 남김 없음)
    kept, weak = prune_scored(scored, 3)
    assert kept == [a, b, c] and weak is False                 # 순위대로 셋, 약함 표시는 1위 점수로


def test_prune_min_keep_still_marks_weak(monkeypatch):
    monkeypatch.setenv("ZZAIMY_RERANK_MIN", "0.9")
    a, b, c = ({"h": x} for x in "가나다")
    kept, weak = prune_scored([(a, 0.2), (b, 0.1), (c, 0.05)], 2)
    assert kept == [a, b] and weak is True


def test_lexical_top_hits_get_candidate_seats(monkeypatch):
    monkeypatch.setenv("ZZAIMY_LEXICAL_RESERVE", "2")
    chunks = [_chunk(i, _body(i)) for i in range(1, 31)]
    dense = list(range(1, 21))                                  # 임베딩 상위 20 이 후보를 다 채운다
    lexical = [25, 26, 3]                                       # 어휘 1·2위는 임베딩에 없다
    got = R.hybrid_candidates(None, "학생 지원 신청 절차", chunks=chunks, lexical_ids=lexical, dense_ids=dense, limit=20)
    ids = [c["id"] for c in got]
    assert len(ids) == 20
    assert 25 in ids and 26 in ids                              # 어휘 몫이 자리를 얻는다
    assert ids[:5] == [3, 1, 2, 4, 5]                           # 앞쪽 융합 순서는 그대로(겹친 3 이 1위)


def test_lexical_share_off_keeps_old_pool(monkeypatch):
    monkeypatch.setenv("ZZAIMY_LEXICAL_RESERVE", "0")
    chunks = [_chunk(i, _body(i)) for i in range(1, 31)]
    got = R.hybrid_candidates(None, "학생 지원 신청 절차", chunks=chunks, lexical_ids=[25, 26, 3],
                              dense_ids=list(range(1, 21)), limit=20)
    assert 25 not in [c["id"] for c in got]
