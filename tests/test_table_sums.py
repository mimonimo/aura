from zzaimy.app.table_sums import derive
from zzaimy.verify.numbers import mask_unsupported

T = """| 월 | 프로그램 | 참여 인원(명) | 운영 횟수(회) | 집행액(원) |
|---|---|---|---|---|
| 3월 | 코딩 기초 특강 | 24 | 2 | 480,000 |
| 4월 | AI 활용 워크숍 | 31 | 1 | 650,000 |
| 5월 | 코딩 기초 특강 | 18 | 2 | 420,000 |
| 6월 | 진로 멘토링 | 42 | 3 | 900,000 |
| 7월 | AI 활용 워크숍 | 27 | 1 | 600,000 |
| 9월 | 진로 멘토링 | 35 | 2 | 720,000 |"""


def test_derived_sums_let_correct_totals_through_only():
    # 엑셀 월별 실적을 옮긴 합계 177·프로그램별 77 이 「근거에 없는 수치」 로 막혔다(12-04 시나리오 F 33차)
    d = derive([T])
    assert "월 합계" not in d
    ev = [T, d]
    assert mask_unsupported("합계 177명, 11회, 3,770,000원", ev)[1] == []
    assert mask_unsupported("진로 멘토링 77명, 5회 운영", ev)[1] == []
    assert mask_unsupported("합계 169명", ev)[1] == ["169"]


def test_no_tables_no_lines():
    assert derive(["표 없는 글 42명"]) == ""
