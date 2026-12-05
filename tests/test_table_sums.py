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


def test_list_lines_sum_per_label_unit():
    t = ("날짜별 활동\n- 9월 13일(토) 스마트폰 교실 1회차, 참여 12명, 봉사 24시간\n- 10월 11일(토) 말벗 활동, 참여 9명, 봉사 27시간\n"
         "- 11월 8일(토) 스마트폰 교실 2회차, 참여 10명, 봉사 30시간\n- 11월 29일(토) 생신 잔치, 참여 14명, 봉사 31시간\n총 봉사 시간: 112시간")
    got = derive([t])
    assert "45명" in got and "112시간" in got
    assert "13일" not in got.split("=")[-1]          # 날짜는 더하지 않는다
    assert "224" not in got                          # 합계 줄은 더하지 않는다


def test_derive_shares_only_when_table_has_share_column():
    from zzaimy.app.table_sums import derive
    t = ("| 프로그램 | 운영 횟수(회) | 총 참여 인원(명) | 비중(%) |\n| 코딩 기초 특강 | 4 | 42 | 확인 필요 |\n"
         "| AI 활용 워크숍 | 2 | 58 | 확인 필요 |\n| 진로 멘토링 | 5 | 80 | 확인 필요 |\n| 합계 | 11 | 180 | 확인 필요 |")
    d = derive([t])
    assert "진로 멘토링 44.4%" in d and "AI 활용 워크숍 32.2%" in d
    plain = t.replace(" 비중(%) |", " 비고 |")
    assert "44.4%" not in derive([plain])


def test_derive_reads_rows_without_leading_pipe():
    """엑셀 읽기 결과처럼 맨 앞 「|」 가 없는 줄도 표로 셈한다(12-04 F 38차: 「2회·3회」 가 막혔다)."""
    from zzaimy.app.table_sums import derive
    t = ("월 | 프로그램 | 참여 인원(명) | 운영 횟수(회) | 집행액(원)\n3월 | 코딩 기초 특강 | 24 | 2 | 480000\n"
         "4월 | AI 활용 워크숍 | 31 | 1 | 650000\n6월 | 진로 멘토링 | 42 | 3 | 900000")
    d = derive([t])
    assert "3회" in d and "운영 횟수(회) 합계 6회" in d


def test_derive_keeps_edited_work_table_beside_same_shape_source():
    """원본 표와 꼴이 같아도 값을 고친 작업본 표는 따로 셈한다(12-04 F 45차: 6월 42→45 뒤 프로그램별 합 80 이 막힘)."""
    src = ("월 | 프로그램 | 참여 인원(명)\n3월 | 코딩 | 24\n6월 | 멘토링 | 42\n7월 | 코딩 | 27\n9월 | 멘토링 | 35")
    work = src.replace("| 42", "| 45")
    out = derive([src, work])
    assert "멘토링 참여 인원(명) 77" in out and "멘토링 참여 인원(명) 80" in out
    assert "참여 인원(명) 합계 131" in out
    assert derive([src, src]).count("합계 128") == 1          # 같은 표는 한 번만(항목 수 줄은 따로)
