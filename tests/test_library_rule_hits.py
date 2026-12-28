"""질문에 답하는 요청에서 문서함(사업 문서 색인)을 찾으면 규정 색인의 센 근거도 함께 보인다.

사업 지침·공고·기본계획 같은 기준 문서는 규정 색인에만 있어, 문서함만 찾던 에이전트가 답 조각을 끝내 못 봤다(12-28 규정 QA 검색누락).
두 색인은 합치지 않고(절대 규칙 6) 결과에만 「규정·지침 색인」 으로 구분해 덧붙인다."""
from __future__ import annotations

from test_resolve_asks import _app, _hit, _obs, _run, _step
from zzaimy.app.regulations import split_regulation

RULE_TEXT = ("제1조(목적) 이 지침은 기술사관 육성사업의 현장실습 운영에 필요한 사항을 정한다.\n"
             "제7조(현장실습비) 현장실습비는 20일 이상 실습한 학생에게 기업 일 30,000원, 학생 일 15,000원 이내로 지급한다.")


def test_library_search_in_question_shows_strong_rule_hits(tmp_path, monkeypatch):
    app, client = _app(tmp_path, monkeypatch, [], library_hits=[_hit("지난 결과보고서", "현장실습 운영 실적 요약", doc_id=55)])
    db = app.state.db
    did = db.add_document("기술사관 육성사업 세부운영지침.pdf", "/x", doc_type="regulation")
    db.add_regulation_chunks(did, "기술사관 육성사업 세부운영지침", split_regulation(RULE_TEXT))
    sid = db.create_chat_session("질문", owner="zzaimy")
    _run(client, monkeypatch, sid, [_step("search", source="library", query="기술사관 육성사업 현장실습비 지급"),
                                     _step("finish", message="끝")], "기술사관 육성사업 현장실습비는 하루 얼마야?")
    obs, _ = _obs(tmp_path, "search")
    assert obs and "규정·지침 색인" in obs[0] and "30,000원" in obs[0]
    assert obs[0].index("지난 결과보고서") < obs[0].index("규정·지침 색인")      # 문서함 결과가 먼저


def test_library_search_while_drafting_stays_library_only(tmp_path, monkeypatch):
    app, client = _app(tmp_path, monkeypatch, [], library_hits=[_hit("지난 결과보고서", "현장실습 운영 실적 요약", doc_id=55)])
    db = app.state.db
    did = db.add_document("기술사관 육성사업 세부운영지침.pdf", "/x", doc_type="regulation")
    db.add_regulation_chunks(did, "기술사관 육성사업 세부운영지침", split_regulation(RULE_TEXT))
    sid = db.create_chat_session("쓰기", owner="zzaimy")
    _run(client, monkeypatch, sid, [_step("search", source="library", query="기술사관 육성사업 현장실습비 지급"),
                                     _step("finish", message="끝")], "현장실습 운영 계획서를 작성해 줘")
    obs, _ = _obs(tmp_path, "search")
    assert obs and "규정·지침 색인" not in obs[0]
