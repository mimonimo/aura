"""요청이 짚은 절 자료의 표가 작업본에 안 쓰인 곳 (v4 1231 요청 11: 학과 평가표 9행을 세 줄로 줄임)."""
from zzaimy.app import doc_review as dr

TBL = ("표3\n평가영역 | 평가항목 | 주요 평가내용 | 배점(100)\n"
       "경쟁력 | 교육역량 및 학과 운영 기반 | 실습실·기자재 등 교육인프라 보유 및 활용 수준 | 15\n"
       "경쟁력 | 산업연계 및 현장성 | 산업체 협약 실적 | 10\n"
       "성장성 | 국가·지역 전략산업 정합성 | 전략산업과의 부합 정도 | 15\n"
       "지속가능성 | 학과 운영의 안정성 | 학과 운영 여건 및 사업 참여의지 | 10\n")
TEXTS = [("자료_Ⅰ 1.3. 특성화 분야 및 특성화 학과 선정의 타당성", TBL), ("자료_Ⅱ 1.3. 다른 과제", TBL)]


def test_flags_unused_table_of_requested_section():
    out = dr.unused_source_tables("가) 평가 항목은 경쟁력, 성장성, 지속가능성 3개 영역", TEXTS, "1.3 특성화 분야랑 특성화 학과 선정 타당성 써 줘.")
    assert len(out) == 1 and "Ⅰ 1.3" in out[0] and "표3" in out[0]


def test_used_table_or_other_section_passes():
    body = "교육역량 및 학과 운영 기반 실습실·기자재 등 교육인프라 보유 및 활용 수준 산업연계 및 현장성 국가·지역 전략산업 정합성 학과 운영의 안정성"
    assert dr.unused_source_tables(body, TEXTS, "1.3 특성화 분야랑 특성화 학과 선정 타당성 써 줘.") == []
    assert dr.unused_source_tables("", TEXTS, "1.1 대외 여건 분석 써 줘.") == []
