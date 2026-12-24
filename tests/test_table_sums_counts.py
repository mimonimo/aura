"""합친 칸이 행마다 풀린 총괄표에서 열마다·묶음마다 서로 다른 값 수를 코드가 센다(12-24 v4 회차 1224b 요청 4).
「3개 영역·10개 과제·21개 프로그램」「(2과제·4프로그램)」 이 근거에 없는 수치로 막혔다. 틀린 수·다른 묶음의 수는 그대로 막힌다."""
from zzaimy.app.table_sums import derive
from zzaimy.verify import numbers as nm

T = "\n".join([
    "영역 | 과제 | 프로그램 | 연차별 추진일정 | 연차별 추진일정",
    "영역 | 과제 | 프로그램 | 1차년도 | 2차년도",
    "① / 정원 감축 | 1. 체계 구축 | ① 규정 정비 | ➜ | ➜",
    "① / 정원 감축 | 1. 체계 구축 | ② 학과 지원 | ➜ | ➜",
    "① / 정원 감축 | 2. 의견 수렴 | ① 의견 수렴 운영 | ➜ | ➜",
    "② / 교육 혁신 | 1. 교육과정 혁신 | ① 직무모듈 개발 | ➜ | ➜",
    "② / 교육 혁신 | 1. 교육과정 혁신 | ② 마이크로디그리 운영 | ➜ | ➜",
    "② / 교육 혁신 | 2. 지산학 협력 | ① 거버넌스 운영 | ➜ | ➜",
    "② / 교육 혁신 | 3. 제도 혁신 | ① 역량인증 운영 | ➜ | ➜",
])


def test_distinct_counts_per_column_and_group():
    d = derive([T])
    assert "영역 항목 수: 2개 2영역 · 과제 항목 수: 5개 5과제 · 프로그램 항목 수: 7개 7프로그램" in d
    assert "프로그램 항목 수 — ① 정원 감축: 3개 3프로그램" in d and "과제 항목 수 — ② 교육 혁신: 3개 3과제" in d
    assert "연차별 추진일정 항목 수" not in d                      # 여러 열에 걸친 머리는 세지 않는다
    ev = [T, d]
    assert nm.mask_unsupported("2개 영역·5개 과제·7개 프로그램 체계\n- 정원 감축(2과제·3프로그램)\n- 교육 혁신(3과제·4프로그램)", ev, context=True)[1] == []
    assert nm.mask_unsupported("2개 영역·12개 과제 체계", ev, context=True)[1] == ["12"]      # 작은 수(10 이하)는 원래 맥락만 본다
    assert "4프로그램" in nm.mask_unsupported("- 정원 감축(2과제·4프로그램)", ev, context=True)[1]


def test_inline_slash_list_is_summed():
    """한 줄에 「/」 로 늘어놓은 값의 합(12-25 v4 1224b 요청 11: 세 분야 인력 수요 합 173,600명이 막힘). 틀린 합은 그대로 막힌다."""
    memo = "전국 인력 수요 참고치: 반도체 +127,000 / 피지컬AI +15,000 / AI데이터센터 +31,600"
    d = derive([memo])
    assert "127000+15000+31600=173,600" in d
    assert nm.mask_unsupported("인력 수요 합계 173,600명", [memo, d], context=True)[1] == []
    assert nm.mask_unsupported("인력 수요 합계 175,000명", [memo, d], context=True)[1] == ["175,000"]
    assert derive(["분야: 반도체 / 피지컬AI / AI데이터센터"]) == ""                 # 값 없는 나열은 셈하지 않는다


def test_year_count_of_same_line_range():
    """같은 줄 연도 범위의 햇수(「2023~2025년 3년 연속」)는 셈한 값이다(12-25 v4 1224b 요청 12). 범위가 없거나 햇수가 틀리면 막는다."""
    ev = ["정원내 신입생 충원율 2023~2025년 100% 유지"]
    assert nm.mask_unsupported("충원율 100%를 2023~2025년 3년 연속 달성", ev, context=True)[1] == []
    assert nm.mask_unsupported("충원율 100%를 2023~2025년 5년 연속 달성", ev, context=True)[1] == ["5년"]
    assert nm.mask_unsupported("충원율 100% 3년 연속 달성", ev, context=True)[1] == ["3년"]


def test_year_count_needs_range_years_in_evidence():
    """연도는 수치 대조에서 빠지므로 범위 양 끝이 근거에 없으면 햇수도 통과하지 않는다(지어낸 범위로 우회 금지)."""
    ev = ["정원내 신입생 충원율 2023~2025년 100% 유지"]
    assert nm.mask_unsupported("충원율 100%를 2019~2025년 7년 연속 달성", ev, context=True)[1] == ["7년"]


def test_cut_off_copy_of_evidence_number_is_flagged():
    """근거 「+2,300」 을 옮기다 자리가 잘린 「+2,30명」 은 「2」·「30」 으로 따로 보여 다른 곳의 30명으로 통과했다(12-25 v4 1224b 요청 26)."""
    ev = ["모빌리티 부품 1,800개사(+1,383), 제조로봇 233개사(+2,300) 참여 30명"]
    assert nm.mask_unsupported("제조로봇 +2,30명", ev, context=True)[1] == ["2,30"]
    assert nm.mask_unsupported("제조로봇 +2,300명", ev, context=True)[1] == []


def test_year_round_without_do_is_structural():
    """「5차년」 도 「5차년도」 처럼 차례 숫자다(12-25 v4 1224b 요청 28: 「5차년」 이 확인 필요로 바뀜)."""
    assert nm.mask_unsupported("5차년 동안 운영", ["1차년도 / 5차년도 성과 고도화"], context=True)[1] == []
