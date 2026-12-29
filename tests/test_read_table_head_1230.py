"""표 중간부터 이어 읽을 때 그 표의 머리 행(단위·열 이름)을 함께 — 12-30 v4 1231 요청 26."""
from zzaimy.app import doc_agent

T = "\n".join([
    "표6",
    "1단계 세부 추진계획 | 1단계 세부 추진계획 | 1단계 세부 추진계획",
    "세부프로그램명 | 항목 | 소요예산 / (천원)",
    "반도체 환경 고도화 | 주관부서 | 380,000",
    "반도체 환경 고도화 | 추진일정 | 380,000",
    "피지컬AI 인프라 구축 | 주관부서 | 300,000",
])


def test_head_rows_found_for_mid_table_read():
    h = doc_agent.table_head_before([T], 0, 5)
    assert h[-1] == "세부프로그램명 | 항목 | 소요예산 / (천원)" and len(h) == 2


def test_head_from_previous_chunk_and_none_outside_table():
    a, b = T.rsplit("\n", 1)
    assert doc_agent.table_head_before([a, b], 1, 0)[-1].endswith("(천원)")
    assert doc_agent.table_head_before(["머리말 글\n본문 글"], 0, 1) == []
    assert doc_agent.table_head_before([T], 0, 2) == []          # 머리 행부터 읽으면 덧붙이지 않는다


def test_gate_reads_unit_from_carried_head():
    from zzaimy.verify import numbers as N
    head = doc_agent.table_head_before([T], 0, 5)
    ev = "(표 중간부터 — 그 표의 머리 행을 앞에 붙임)\n" + "\n".join(head) + "\n" + T.split("\n")[5]
    assert N.mask_unsupported("피지컬AI 인프라 구축 300,000천원", [ev])[1] == []
