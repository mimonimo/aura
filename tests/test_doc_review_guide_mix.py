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
