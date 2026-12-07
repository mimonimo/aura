"""칸 작성 안내를 값 머리말로 남기지 않기(12-07 v4 4번 요약본)."""
from zzaimy.app.webhwp_edit_ops import _strip_guide_lead

G1 = "본 사업을 통해 달성하고자 하는 추진배경 및 추진목표를 요약 기술"
G2 = "사업추진목표 및 성과지표(핵심, 자율)와 관련하여 대표성을 지닌 기대효과를 요약 기술하되, 단기적 기대효과(사업 1~2년차)와 중장기적 기대효과(사업 3~5년차)로 구분하여 작성"


def test_guide_prefix_is_removed():
    assert _strip_guide_lead(G1, "본 사업을 통해 달성하고자 하는 추진배경 및 추진목표: 코어기업 채용 연계로 충원율 100% 달성") == "코어기업 채용 연계로 충원율 100% 달성"
    assert _strip_guide_lead(G2, "사업추진목표 및 성과지표(핵심, 자율)와 관련하여 대표적 기대효과: 집중도 27.8% 달성") == "집중도 27.8% 달성"


def test_plain_values_untouched():
    assert _strip_guide_lead(G1, "코어기업 채용 연계로 충원율 100% 달성") is None
    assert _strip_guide_lead(G1, "목표: 충원율 100%") is None                       # 쌍점 앞이 안내 첫머리가 아니다
    assert _strip_guide_lead("영남이공대학교", "영남이공대학교 본교: 대구") is None     # 안내 글이 아닌 칸
    assert _strip_guide_lead(G1, 123) is None
