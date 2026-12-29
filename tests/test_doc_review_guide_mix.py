"""12-29 v4 1230 요청 34 — 작성요령 줄 뒤에 내용이 이어 붙은 칸은 그 줄만 지우라고 알린다."""
from zzaimy.app import doc_review as dr


def test_guide_prefix_only_when_content_follows():
    c = "•자율성과지표의 목표값을 달성하기 위한 추진전략, 추진방법 및 추진내용 등을 작성\n① 1차년도: 4트랙 12개 MD 개설 완료 및 이수인증 시작"
    assert dr.guide_prefix(c) == "•자율성과지표의 목표값을 달성하기 위한 추진전략, 추진방법 및 추진내용 등을 작성"
    assert dr.guide_prefix("•자율성과지표의 목표값을 달성하기 위한 추진전략, 추진방법 및 추진내용 등을 작성") == ""
    assert dr.guide_prefix("① 1차년도: 4트랙 12개 MD 개설 완료") == ""


def test_item_number_gaps_within_heading_block():
    paras = ["가. 기본 방향", "1) 첫째 항목입니다", "3) 셋째 항목입니다", "나. 대상별 방안", "1) 다른 묶음", "2) 이어짐", "다. 수단", "3) 새 묶음 셋째"]
    gaps = dr.item_number_gaps(paras)
    assert [(a, b) for _t, a, b in gaps] == [(1, 3)]


def test_euro_sanchul_is_body_not_guide():
    assert dr.form_guide_hit("두 지표의 가중평균(각 50%)으로 산출") == ""
    assert dr.form_guide_hit("표 형식으로 작성")


def test_item_number_repeat_after_prepended_rewrite():
    paras = ["1.2. 대내 여건", "(1) 강점", "가) a", "2) 계열별 강점", "가) b", "5) 종합", "가) c", "2) 계열별 분석", "3) 인프라"]
    rep = dr.item_number_repeats(paras)
    assert rep and rep[0][1:] == (5, 2)
    assert dr.item_number_repeats(["가. x", "1) a", "2) b", "나. y", "1) c", "2) d"]) == []


def test_item_number_repeat_skips_level_change():
    paras = ["1) 프로그램 하나", "가) x", "1) 기대효과: 역량", "2) 대내·외 파급효과: 교원 교류 확대", "2) 특성화 전담교원 교수법·신기술 역량 강화"]
    assert dr.item_number_repeats(paras) == []


def test_sub_item_gap_hangul():
    paras = ["2) 선정 절차", "가) 흐름", "라) 일정", "3) 역할", "가) a", "나) b"]
    g = dr.sub_item_gaps(paras)
    assert g and g[0][1:] == ("가", "라")
    assert dr.sub_item_gaps(["1) x", "가) a", "나) b", "2) y", "가) c"]) == []


def test_mixed_first_marker():
    assert dr.mixed_first_marker(["(1) 단계별 방향", "가) a", "2) 축별 전략"]) == ["(1) 단계별 방향"]
    assert dr.mixed_first_marker(["1) x", "(1) 세부", "(2) 세부", "2) y"]) == []


def test_work_remarks_found_in_body_and_boxes():
    got = dr.work_remarks(["1~3차년도 추진내용·방법 칸은 원자료에서 비어 있음. 해당 내용을 확인하여 보완이 필요함.",
                           "산업체 의견수렴 연계는 2027년 3Q~4Q에 ● 미표기임 — 의도적 미실시인지 확인 필요",
                           "(1) 학과 수는 36개에서 32개로 감축함", "예산은 [확인 필요]", "자료에 따르면 감축 인원은 70명임",
                           "1) 소요예산 합계는 [확인 필요](세부프로그램별 12,000천원씩 2건이나 합산 근거 미확인)"])
    assert len(got) == 4 and all("36개" not in g and "70명" not in g for g in got)
