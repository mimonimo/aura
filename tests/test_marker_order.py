"""본문 항목 번호 차례 검사(webhwp_write.marker_order_slips)와 쓰기 관문(check_body·order_note) — 12-28 특성화 회차 1229 요청 8 꼴.
시험 글은 그 꼴만 본떠 직접 만든 글이다."""
from zzaimy.app import webhwp_agent as wa
from zzaimy.app import webhwp_write as ww

# 1) → 가) → (1) 꼴. 「2)」 여야 할 줄을 「(2)」 로, 「다)」 아래 문장을 「가)」 로 다시 시작한 글
TANGLED = """1) 국가 정책 및 산업 전략 환경
가) 국가 핵심 산업 전략 방향
(1) 정부는 반도체와 피지컬AI 분야를 전략산업으로 지정함
(2) 관련 인력 양성 사업을 확대하고 있음
(3) 지역 거점 대학의 역할을 강조함
나) 대학에 주는 시사점
(1) 전략산업 연계 교육과정이 필요함
(2) 산업체 협력 기반을 넓혀야 함
(2) 지역 전략산업 및 인력 수요
가) 권역 성장엔진 산업 현황
나) 권역 인력 수요
다) 권역 수급 전망
3) 대외 여건 분석 종합
가) 정책 방향과 대학 강점이 맞음
나) 지역 수요와 공급 격차가 큼
다) 다음 절과의 연계
가)위 분석을 바탕으로 다음 절에서 특성화 계획을 세움"""

RIGHT = """1) 국가 정책 및 산업 전략 환경
가) 국가 핵심 산업 전략 방향
(1) 정부는 반도체와 피지컬AI 분야를 전략산업으로 지정함
(2) 관련 인력 양성 사업을 확대하고 있음
나) 대학에 주는 시사점
(1) 전략산업 연계 교육과정이 필요함
2) 지역 전략산업 및 인력 수요
가) 권역 성장엔진 산업 현황
| 산업 | 기업 수 |
|---|---|
| 1) 반도체 | 300 |
| 1) 로봇 | 200 |
나) 권역 인력 수요
권역 수요 요약
다) 권역 수급 전망
권역 수급 격차가 커짐
3) 대외 여건 분석 종합
가) 다음 절과의 연계
(1) 위 분석을 바탕으로 다음 절에서 특성화 계획을 세움
```도식
1) 진단 → 1) 설계
```
<표 3> 권역 산업 현황
2026. 3. 기준"""


def _kinds(text):
    return [(x["kind"], x["prev"], x["line"].split()[0]) for x in ww.marker_order_slips(text)]


def test_tangled_case_found_with_prev_and_want():
    slips = ww.marker_order_slips(wa.tidy_lines(TANGLED))     # 「가)위 …」 처럼 붙여 쓴 부호는 쓰기 손질이 띄운다
    first = slips[0]
    assert first["kind"] == "거듭" and first["prev"] == "(2)" and first["want"] == "(3)"
    assert first["up"] == ["2)", "다)"]                       # 위 단계로 돌아온 것이면 이어 번호
    last = slips[-1]
    assert last["kind"] == "다시 1" and last["prev"] == "다)" and last["want"] == "라)" and last["down"] == "(1)"


def test_right_text_passes_tables_fences_captions_paragraphs():
    """표 줄·도식 블록·「<표 N>」·날짜 줄은 건너뛰고, 부호 없는 문단 줄은 차례를 끊지 않는다."""
    assert ww.marker_order_slips(RIGHT) == []


def test_backward_and_new_level_not_one():
    assert _kinds("1) 가\n2) 나\n1) 다") == [("다시 1", "2)", "1)")]
    assert _kinds("1) 가\n3) 나\n2) 다") == [("거꾸로", "3)", "2)")]
    assert _kinds("1) 지표\n가) 정의\n4) 목표값\n라) 향상률") == [("첫 번호", "4)", "라)")]
    # 글 맨 처음 항목은 앞 절에서 이어질 수 있다 — 1 이 아니어도 괜찮다
    assert _kinds("3) 이어 쓰는 항목\n가) 내용\n4) 다음 항목") == []


def test_higher_item_restarts_lower_level():
    assert _kinds("1) 가\n가) a\n나) b\n2) 나\n가) c\n나) d") == []
    # 「2.1」「Ⅱ.」 같은 위 제목 줄 아래는 새로 센다
    assert _kinds("1) 가\n2) 나\n2.2 다음 소절\n1) 다") == []


def test_unmarked_heading_restarts_top_level_only():
    """맨 바깥 단계는 부호 없는 소제목(「[프로그램 2] …」) 아래에서 1 로 다시 시작해도 된다. 위 단계 항목 아래에서는 안 된다."""
    assert _kinds("[프로그램 1] 교육모델 개발\n(1) 5개년 추진계획\n[프로그램 2] 교육과정 운영\n(1) 5개년 추진계획") == []
    assert _kinds("1) 가\n가) a\n나) b\n소제목 줄\n가) c") == [("다시 1", "나)", "가)")]


def test_first_seen_depth_matches_unify():
    """깊이는 이 글에 처음 나온 차례(unify_markers 와 같은 기준) — 「가) → 1)」 로 쓴 글도 제 모양대로 본다."""
    assert _kinds("가) 개요\n1) 목적\n2) 대상\n나) 내용\n1) 설계\n2) 운영") == []


def test_circled_items_split_levels_but_are_not_counted():
    """①②③ 은 단계를 나누기만 하고 차례는 보지 않는다(글머리표처럼 쓰인다). 한 줄에 여럿 늘어놓은 줄은 항목이 아니다."""
    assert _kinds("① 개요\n1) 목적\n2) 대상\n② 계획\n③ 예산\n1) 특강\n2) 진단") == []
    assert _kinds("(1) 대상\n(2) 기간\n② 주관") == []
    assert _kinds("③ 지수 ④ 취업률\n1) 가\n2) 나") == []


def test_gate_returns_lines_and_expected_numbers():
    why = wa.check_body(TANGLED, None, 100000)
    assert why and why.startswith("항목 번호 차례가 꼬였다")
    assert "「(2) 지역 전략산업 및 인력 수요」" in why and "앞 항목도 (2)" in why and "위 단계 항목이면 다) 또는 2)" in why
    assert "아래 내용이면 (1)" in why
    assert wa.check_body(RIGHT, None, 100000) is None


def test_tidy_nesting_does_not_create_order_slips():
    """쓰기 손질(_nest_numbers)이 차례를 꼬지 않는다 — 「다)」 뒤 긴 바깥 항목 「2) …」 을 (2) 로 바꾸던 것(12-24 1014),
    맨 바깥이 가) 인 글의 「1) 목적」 만 (1) 로 바꾸던 것(12-27 1228)."""
    outer = ("1) 국가 정책 여건\n가) 정부는 전략산업을 육성하고 있음\n나) 인력 수요가 늘고 있음\n"
             "다) 시사점: 현장형 인재 양성 체계 구축이 요구됨\n"
             "2) 지역 전략산업 여건: 권역 성장엔진 산업의 기업 수 증가와 인력 수요 확대\n가) 반도체 소재 기업이 늘고 있음")
    assert ww.marker_order_slips(wa.tidy_lines(outer)) == []
    assert "\n2) 지역 전략산업 여건" in wa.tidy_lines(outer)
    top_han = "가) 프로그램 개요\n1) 목적: 기업 현안 기반 학습을 운영하여 산업 수요에 맞는 인재를 기른다\n2) 대상: 특성화학과 재학생\n3) 주관: 참여학과"
    assert wa.tidy_lines(top_han) == top_han
