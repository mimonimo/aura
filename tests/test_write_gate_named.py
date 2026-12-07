"""직접 쓰기 전에 이 절 자료를 읽었나(12-07 v4 8번) — 요청이 짚은 절과 제목이 맞는 프로젝트 자료 찾기."""
from zzaimy.app import drafting


class _M(drafting.Materials):
    def __init__(self, docs):
        self._docs = docs

    def past_docs(self, forms=False):
        return self._docs


DOCS = [{"id": 1, "filename": "메모_Ⅰ 1.1. 국가 및 지역의 정책·전략산업 등 대외 여건 분석.docx"},
        {"id": 2, "filename": "자료_Ⅰ 1.1. 국가 및 지역의 정책·전략산업 등 대외 여건 분석.xlsx"},
        {"id": 3, "filename": "메모_Ⅲ 1.1. 전담조직 구축.docx"},
        {"id": 4, "filename": "메모_Ⅱ 1.1. [과제1] 정원감축 및 학과 개편 체계 구축·운영.docx"},
        {"id": 5, "filename": "2026년 전문대학 특성화 선도대학 육성사업 기본계획.hwpx"}]


def test_named_in_finds_title_matched_material():
    got = {d["doc_id"] for d in _M(DOCS).named_in("Ⅰ장 1.1 대외 여건 분석 써 줘. 올린 자료랑 기본계획 참고해서. 1. 대내·외 여건 분석 및 특성화분야 선정")}
    assert got == {1, 2}


def test_named_in_needs_section_number():
    assert _M(DOCS).named_in("대외 여건 분석 써 줘") == []
