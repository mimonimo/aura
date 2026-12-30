"""다시 읽기 후보를 이번 요청에서 바뀐 절로 — 요청 글에 「3. …」 번호가 없을 때(12-30 v4 1231 요청 28)."""
from pathlib import Path

import pytest

from zzaimy.app import doc_review as dr

R = Path("/Users/jun/aigen/aura/zzaimy-capstone/data/eval_sets/특성화2026_v4/runs/20261229-121449")


@pytest.mark.skipif(not (R / "turn_28.hwpx").exists(), reason="회차 작업본(로컬 전용)이 없다")
def test_touched_sections_limit_candidates():
    before, now = (R / "turn_27.hwpx").read_bytes(), (R / "turn_28.hwpx").read_bytes()
    t = dr.changed_sections(before, now)
    assert t and all("대내·외" not in x for x in t)
    whole = dr.review(now, "3.1 나머지 프로그램 두 개 이어서 써 줘.")
    scoped = dr.review(now, "3.1 나머지 프로그램 두 개 이어서 써 줘.", touched=t)
    cands = lambda o: o.split("담당자가 이 문서를 받았을 때")[0]   # noqa: E731
    assert "대내·외 여건 분석" in cands(whole) and "하위 항목이 가) 다음" not in cands(scoped)
    assert "이번 요청에서 바뀐 절" in scoped


def test_changed_sections_same_doc_is_empty():
    if not (R / "turn_27.hwpx").exists():
        pytest.skip("회차 작업본 없음")
    b = (R / "turn_27.hwpx").read_bytes()
    assert dr.changed_sections(b, b) == set()


def test_period_header_row_is_not_values():
    hdr = ["구분", "1차년도('26)", "2차년도('27)", "3차년도('28)", "4차년도('29)", "5차년도('30)"]
    assert not any(dr._value_cell_head(c) for c in hdr)
    assert not any(dr._value_cell_head(c) for c in ["2026 하반기", "2027 1Q", "1단계('27)", "기준값('26.4.)"])
    assert sum(dr._value_cell_head(c) for c in ["2,161명", "2,140명", "70명"]) == 3


def test_diagram_where_uses_field_chain_not_inline_reference():
    """도식 넣은 자리 — 글 가운데의 다른 절 참조(「1.1. 정원 감축…」)가 아니라 그 절 필드의 위 제목 사슬(12-30 v4 1231 요청 30)."""
    if not (R / "turn_29.hwpx").exists():
        pytest.skip("회차 작업본 없음")
    from zzaimy.app import webhwp_edit_ops as eo
    spec = "제목: 추진전략 | 시험\n열: P1. 가\n- 하나 | 설명\n- 둘 | 설명\n열: P2. 나\n- 셋 | 설명\n- 넷 | 설명"
    msg = eo.diagram_op((R / "turn_29.hwpx").read_bytes(), {"spec": spec, "at": {"field": "(2) 1단계(’26~’27년) 세부 추진계획#2", "where": "end"}})[1]
    assert "2.1.2 프로그램별 추진계획" in msg and "1.1. 정원 감축" not in msg.split("앞 글")[0]


def test_unfenced_spec_block_becomes_diagram():
    """울타리 없이 쓴 도식 글(「위계: 제목」 + 「- 」 항목)은 그림으로, 번호 문단 속 「단계:」 는 글로(12-30 v4 1231 요청 31)."""
    from zzaimy.app import webhwp_write as ww
    t = ("다) 위계 체계는 아래 도식과 같음.\n위계: 사업 추진체계\n- 총장\n    - 사업단\n        - 운영팀\n    - 분석센터\n"
         "2) 발전협의회\n가) 협의회를 구성·운영함.")
    kinds = [k for k, _v in ww.parse_body(t)]
    assert kinds == ["text", "diagram", "text"]
    t2 = "1) 추진 단계: 3단계로 운영함\n- 1단계 기반 구축\n- 2단계 확산\n2) 다음"
    assert [k for k, _v in ww.parse_body(t2)] == ["text"]
    assert dr.raw_spec_lines(["위계: 사업 추진체계", "- 총장", "    - 사업단"]) == ["위계: 사업 추진체계"]


def test_sample_item_rows_counts_source_items():
    """양식 견본 항목 행(「학과1(B1)」「⋮」)이 빈 채 남으면 자료의 같은 꼬리표 항목 수와 함께 짚는다(12-30 v4 1231 요청 32)."""
    rows = [["지표명", "단위", "기준값", "1차년도"], ["탈락 학생 수(B)", "학과1(B1)", "명", ""], ["", "학과2(B2)", "명", ""],
            ["", "⋮", "명", ""], ["", "소계", "명", "174"]]
    src = [("자료", "| 기계자동차계열(B1) | 명 | 78 |\n| AI물류자동화과(B2) | 명 | 4 |\n| 사이버보안과(B3) | 명 | 12 |")]
    out = dr.sample_item_rows([("2.1.2. 지표", 159, rows)], src)
    assert out and "(B1)~(B3) 3개" in out[0] and "add_rows" in out[0]
    filled = [r[:] for r in rows]
    filled[1][3], filled[2][3] = "78", "4"
    filled[1][1], filled[2][1] = "기계자동차계열(B1)", "AI물류자동화과(B2)"
    assert dr.sample_item_rows([("x", 1, filled[:3] + filled[4:])], src) == []


def test_same_number_ok_when_source_repeats_it():
    """자료 표에도 기준값=1차년도 목표가 나란히 같으면(15.0 | 15.0) 옮겨 적음 후보에서 뺀다(12-30 v4 1231 요청 33)."""
    assert dr._src_repeats("| 성과율 | % | 15.0 | 15.0 | 45.0 |", "15.0")
    assert not dr._src_repeats("| 성과율 | % | 15.0 | 45.0 |", "15.0")


def test_gate_block_log_records_counts_not_text(tmp_path):
    """수치 관문 진단 기록 — 막힌 값·근거에 글자 그대로 있었는지·근거 조각 수만, 근거 글은 적지 않는다(12-30)."""
    import json as _j
    from types import SimpleNamespace
    from zzaimy.app.webhwp_agent import HwpTools
    fake = SimpleNamespace(sid=7, request="자율성과지표", db=SimpleNamespace(path=str(tmp_path / "platform.db")), base=tmp_path)
    HwpTools._log_gate_block(fake, "표", "근거에 없는 수치: 88, 314", ["지수 | 40 | 70 | 82 | 88 | 94", "비밀 글"])
    rec = _j.loads((tmp_path / "gate_blocks.jsonl").read_text().strip())
    assert rec["n_ev"] == 2 and {b["v"]: b["in_ev"] for b in rec["bad"]} == {"88": 1, "314": 0}
    assert "비밀" not in (tmp_path / "gate_blocks.jsonl").read_text()


def test_self_reported_unfinished():
    from zzaimy.app import doc_agent
    assert doc_agent.self_reported_unfinished("| ③ 특성화 직무역량인증 지수 (표164) | 미착수 | - |")
    assert doc_agent.self_reported_unfinished("8행(목표 근거) 미완")
    assert not doc_agent.self_reported_unfinished("2.1 핵심성과지표를 작성했습니다. 미완료된 칸은 없습니다".replace("미완료된", "남은"))
    assert not doc_agent.self_reported_unfinished("미완성 과제를 보완하는 프로그램을 썼다")


def test_cut_title_not_flagged_when_longer_is_description():
    """긴 쪽이 이름 뒤 수치 설명 글이면 잘린 이름이 아니다(12-30 v4 1231 요청 35)."""
    secs = {"요약": ["① 특성화분야 집중도 23.7% → 27.8% 달성(4.1%p 상승)"]}
    tbls = [("머리", 5, [["구분", "지표"], ["핵심", "① 특성화분야 집중도"]])]
    assert dr.cut_titles(secs, tbls) == []
    secs2 = {"절": ["2. 산업체 공동운영형 지산학협력 체계 구축 및 직무역량 교육 프로그램 개발·운영"]}
    tbls2 = [("표", 9, [["과제", "예산"], ["2. 산업체", "10"]])]
    assert dr.cut_titles(secs2, tbls2)


def test_scattered_counts_skips_scores_and_repeated_quotes():
    rows = [["지표", "기준값"], ["② 마이크로디그리 교육운영 지수", "40"]]
    texts = [("과제1", "마이크로디그리 교육운영 지수 40점"), ("과제3", "마이크로디그리 교육운영 지수 40점")]
    assert dr.scattered_counts(rows, texts) == []
    rows2 = [["활동", "실적"], ["취업 연계", "17"]]
    texts2 = [("가", "취업 연계 17명"), ("나", "취업 연계 14명")]
    assert dr.scattered_counts(rows2, texts2)


def test_period_head_nth_round():
    assert dr._PERIOD_HEAD.search("1차") and dr._PERIOD_HEAD.search("5차")
    assert not dr._PERIOD_HEAD.search("1차 년 예산 120")


def test_nest_numbers_resets_at_subheading():
    from zzaimy.app.webhwp_agent import tidy_lines
    t = ("1.2. 사업비 집행\n1) 사업비 집행 가이드라인\n가) 집행 관리 체계\n1) 집행 흐름은 내부결재를 따름\n나) 위원회 역할\n"
         "2) 사업비 집행 계획\n1.3. 중복 방지 대책\n1) 연계 재정지원사업 현황\n가) 본 사업과 연계되는 사업은 3개임\n2) 중복 투자 방지 절차")
    out = tidy_lines(t)
    assert "\n1) 연계 재정지원사업 현황" in out and "(1) 집행 흐름" in out


def test_new_cell_ink_applies_plain_char_only_with_text():
    from zzaimy.app import webhwp_edit_ops as eo
    cls = next(v for k, v in vars(eo).items() if isinstance(v, type) and hasattr(v, "new_cell"))
    like = {"xml": '<hp:tc name="x"><hp:subList id=""><hp:p id="1" paraPrIDRef="5"><hp:run charPrIDRef="9"><hp:t>예시</hp:t></hp:run></hp:p></hp:subList></hp:tc>'}
    ink = lambda cp: "1" if cp == "9" else cp
    got = cls.new_cell(None, like, "500", ink=ink)["xml"]
    assert 'charPrIDRef="1"' in got and 'charPrIDRef="9"' not in got
    assert 'charPrIDRef="9"' in cls.new_cell(None, like, "", ink=ink)["xml"]


def test_label_value_under_matching_header_not_flagged():
    """「계열명 | 참여학과명」 표의 「공학계열 | ICT반도체전자계열」 — 값 칸 머리가 자료 라벨(학과)과 같은 뜻이면 짚지 않는다(12-30 1232 요청 5)."""
    from zzaimy.app.doc_review import label_value_mismatches
    texts = [("자료", "학과: ICT반도체전자계열\n")]
    rows = [["계열명", "참여학과명", "정원"], ["공학계열", "ICT반도체전자계열", "104"]]
    assert label_value_mismatches([("3-1", 9, rows)], texts) == []
    bad = [["목 적", "ICT반도체전자계열"]]
    assert label_value_mismatches([("개요", 1, bad)], texts)


def test_scattered_counts_total_row_matching_column_sum_and_mixed_units():
    from zzaimy.app.doc_review import scattered_counts
    texts = [("가", "합계 150명"), ("나", "합계 70명"), ("다", "합계 576명")]
    rows = [["구분", "정원"], ["A", "500"], ["B", "76"], ["합계", "576"]]
    assert scattered_counts(rows, texts) == []
    rows_bad = [["구분", "정원"], ["A", "500"], ["B", "70"], ["합계", "576"]]
    assert scattered_counts(rows_bad, texts)
    assert scattered_counts([["구분", "수"], ["합계", "150"]], [("가", "합계 150명"), ("나", "합계 6개")]) == []


def test_in_touched_scopes_extra_review_items():
    from zzaimy.app.main import _in_touched
    t = {"3-1. 특성화 참여학과 일반 현황", "1. 대학 현황"}
    assert _in_touched("field:1. 대학 현황", t)
    assert _in_touched("1.  대학 현황", t)
    assert not _in_touched("field:2. 특성화 계획 및 사업수행 의지", t)
    assert _in_touched("field:2. 특성화 계획 및 사업수행 의지", None)


def test_lint_prose_calc():
    import re
    from zzaimy.app import webhwp_lint as wl
    t = "반도체 분야가 전체 수요의 약 73%(127,000÷173,600×100=73.2%)를 차지하며"
    assert wl._PROSE_CALC.search(t)
    assert not wl._PROSE_CALC.search("다) 중도탈락률 A = 174/2,139×100 = 8.1%")
    assert not wl._PROSE_CALC.search("집중도(23.7%)를 높인다")


def test_review_named_section_scopes_issues_and_text():
    """hwp_review {section: 절 이름} — 다른 장 같은 번호 절 후보를 빼고, 짚은 절 글을 앞쪽에(12-30 1232 요청 10)."""
    from zzaimy.app import doc_review as dr
    import zzaimy.app.doc_review as m
    secs = [("절:1. 대내·외 여건 분석", "<hp:p><hp:t>강점은 충원율이다</hp:t></hp:p>"),
            ("절:1. 정원 감축 계획", "<hp:p><hp:t>OOO 남음</hp:t></hp:p>")]
    orig = m._sections
    m._sections = lambda data: secs
    try:
        out = dr.review(b"", "1. 대내·외 여건 분석")
    finally:
        m._sections = orig
    assert "짚은 절의 글" in out and "강점은 충원율이다" in out
    assert "정원 감축" not in out.split("짚은 절의 글")[0], out[:800]


def test_scattered_counts_skips_column_with_other_unit():
    from zzaimy.app.doc_review import scattered_counts
    rows = [["구분", "대학 공급('27년, 명)"], ["피지컬AI", "189"]]
    assert scattered_counts(rows, [("가", "피지컬AI 1회"), ("나", "피지컬AI 2회")]) == []
    assert scattered_counts(rows, [("가", "피지컬AI 100명"), ("나", "피지컬AI 50명")])
