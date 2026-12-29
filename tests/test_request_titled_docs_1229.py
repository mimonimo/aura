"""요청 글이 짚은 자료 이름으로 프로젝트 자료 제목 맞추기 (v4 1231 요청 3: 표지 자료를 못 찾고 대학명을 지어 넣음)."""
import re
from zzaimy.app import doc_agent


def _nouns(t):
    return re.findall(r"[가-힣]{2,}", re.sub(r"(랑|이랑|을|를|쪽|에|은|는)(?=\s|$)", "", t))


DOCS = [(1, "자료 표지 표지·신청서"), (2, "메모 표지 표지·신청서"), (3, "자료 현황 1. 대학 현황"), (4, "메모 현황 1. 대학 현황"),
        (5, "자료 Ⅰ 1.1. 대외 여건 분석"), (6, "메모 Ⅰ 1.1. 대외 여건 분석"), (7, "자료 Ⅱ 2.2. 과제 지산학협력"), (8, "메모 Ⅱ 2.2. 과제 지산학협력")]


def test_request_names_cover_material():
    got = {i for _n, i, _t in doc_agent.request_titled_docs("표지 신청서 채워 줘. 표지 자료 엑셀 회의 메모 올려 놨어", DOCS, _nouns)}
    assert got == {1, 2}


def test_common_title_words_do_not_match_everything():
    assert doc_agent.request_titled_docs("자료 메모 보고 써 줘", DOCS, _nouns) == []
