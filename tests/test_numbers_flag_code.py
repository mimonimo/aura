"""코드 안의 숫자는 근거 수치 점검에서 뺀다(11-28 — 「range(1, 101(근거 확인 필요))」)."""
from zzaimy.verify.numbers import FLAG, flag_unsupported


def test_numbers_in_code_are_not_flagged():
    text = ("1~100단으로 확장하려면 `range(1, 101)`로 수정하시면 됩니다.\n\n```python\nfor i in range(2, 101):\n"
            "    for j in range(1, 10):\n        print(i * j)\n```\n참여자는 300명입니다.")
    out, flagged = flag_unsupported(text, ["관련 없는 근거"])
    assert "`range(1, 101)`" in out and "range(2, 101):" in out
    assert flagged == ["300"] and "300명" + FLAG in out


def test_code_without_backticks_in_document_tables_is_not_a_number_claim():
    """문서 표 칸·본문에 백틱 없이 넣은 코드의 숫자는 수치 관문이 막지 않는다 — 글 속 수치는 그대로 본다(11-28 구구단 문서)."""
    from zzaimy.verify.numbers import mask_unsupported
    table = ("| 번호 | 코드 |\n|---|---|\n| 1 | for i in range(1, 101): |\n| 2 |     for j in range(1, 10): |\n"
             "| 3 |         print(f\"{i} * {j} = {i * j}\") |")
    _, bad = mask_unsupported(table, ["파이썬 구구단 코드를 표에 넣어 줘"])
    assert bad == []
    _, bad = mask_unsupported("외부 반복문 range(1, 101) 은 단을 돈다. 참여 학생은 300명이다.", ["관련 없는 근거"])
    assert bad == ["300"]


def test_admin_parentheses_are_still_checked():
    from zzaimy.verify.numbers import mask_unsupported
    _, bad = mask_unsupported("성과지표 KPI(85%) 를 달성하고 LINC(4.5) 사업에 참여한다.", ["관련 없는 근거"])
    assert "85" in bad                                    # 「KPI(85%)」 는 코드가 아니다


def test_semester_is_an_order_unit_not_a_fact_value():
    """「2026년 2학기」 는 차례 말이다 — 둘레 낱말이 달라도 막지 않는다(12-04 G 40·41차). 지어낸 인원은 그대로 막는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["봉사 동아리 별빛나눔 2026년 2학기 활동 기록 참여 학생: 28명"]
    assert mask_unsupported("봉사동아리는 2026년 2학기에 요양원에서 봉사했다. 학생 30명이 참여했다.", ev, context=True)[1] == ["30"]


def test_bullet_style_ending_is_not_part_of_unit():
    """「112시간임」 의 「임」 은 단위가 아니다 — 집계로 근거가 된 값이 개조식 끝말 때문에 막혔다(12-04 G 43차)."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["전체: 기록 4개, 봉사 시간 112시간 《문서 1개》 참여 학생 28명"]
    assert mask_unsupported("총 봉사 시간은 112시간임. 참여 학생은 28명이었음.", ev, context=True)[1] == []
    assert mask_unsupported("총 봉사 시간은 120시간임.", ev, context=True)[1] != []


def test_connective_endings_after_counter_are_not_units():
    """「112시간이었으며」「45명입니다」 의 끝말을 단위로 읽어 자료의 「112시간」 이 근거가 못 됐다(12-06 65차 G)."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["총 봉사 시간: 112시간\n참여 학생: 28명"]
    for s in ("총 봉사 시간은 112시간이었으며, 만족도가 높았다.", "총 봉사 시간은 112시간이었습니다.",
              "참여 학생은 28명이었고 모두 수료했다.", "참여 학생은 28명입니다."):
        assert mask_unsupported(s, ev, context=True)[1] == [], s
    assert mask_unsupported("총 봉사 시간은 120시간이었으며", ev, context=True)[1] != []


def test_table_row_label_counter_uses_row_cells_as_context():
    """68차 D: 자료 「2일차 데이터 분석 실습」 을 일정 표 행(| 2일차 | 날짜 | 데이터 분석 실습 |)으로 옮긴 것은 근거가 있다.
    행에 없는 지어낸 값(4일차·조교 3명)은 여전히 막는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["내용: 1일차 파이썬 기초, 2일차 데이터 분석 실습, 3일차 미니 프로젝트 발표\n강사: 외부 강사 2명, 조교 4명"]
    d = ("| 구분 | 일시 | 프로그램 |\n|---|---|---|\n| 2일차 | 2026. 8. 5.(수) | 데이터 분석 실습 |\n"
         "| 3일차 | 2026. 8. 6.(목) | 미니 프로젝트 발표 |\n| 4일차 | 2026. 8. 7. | 데이터 분석 |\n| 조교 | 3명 |")
    assert mask_unsupported(d, ev, context=True)[1] == ["4일차", "3명"]


def test_quoting_copula_after_counter_is_not_unit():
    """69차 C: 자료 「무박 2일」 을 「무박 2일이라는 짧은 시간」 으로 쓰자 단위를 「일이라」 로 읽어 본문 전체가 막혔다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["대회: 2026.11.26(목) 13시 ~ 11.27(금) 12시, 무박 2일"]
    for d in ("무박 2일이라는 짧은 시간 동안 개발했다.", "| 무박 2일이라 힘들었다 |", "무박 2일이라고 해서"):
        assert mask_unsupported(d, ev, context=True)[1] == [], d
    assert mask_unsupported("참가자 5명이라는 숫자", ev, context=True)[1] == ["5명"]


# ---- 12-06 운영 기록(doc_agent_episodes 끝 600줄) 「근거에 없는 수치」 막힘 189번(요청 86개) 재현 — 유형별 오탐과 지어낸 값 반례

_CAMP = ("일시: 2026. 8. 4.(화) ~ 8. 6.(목), 3일, 매일 10:00~16:00\n대상: 재학생 40명 신청, 36명 수료(수료율 90%)\n"
         "내용: 1일차 파이썬 기초, 2일차 데이터 분석 실습, 3일차 미니 프로젝트 발표\n강사: 외부 강사 2명(○○테크), 조교 4명")
_VOLUNTEER = ("참여 학생: 28명 (컴퓨터정보과 16명, 간호학과 12명)\n활동 내용: 어르신 스마트폰 사용 교실, 말벗 활동, 생신 잔치 준비\n날짜별 활동\n"
              "- 9월 13일(토) 스마트폰 교실 1회차, 참여 12명, 봉사 24시간\n- 10월 11일(토) 말벗 활동, 참여 9명, 봉사 27시간\n"
              "- 11월 8일(토) 스마트폰 교실 2회차, 참여 10명, 봉사 30시간\n- 11월 29일(토) 생신 잔치, 참여 14명, 봉사 31시간\n총 봉사 시간: 112시간")


def _bad(text, ev):
    from zzaimy.verify.numbers import mask_unsupported
    return mask_unsupported(text, ev, context=True)[1]


def test_months_counted_from_evidence_period():
    """자료 「기간: 2026. 3. ~ 2026. 11.」 을 양식 칸 「(9개월)」 로 옮긴 것은 근거 기간의 셈이다(운영 기록 25곳). 기간과 안 맞는 개월 수는 막는다."""
    ev = ["캡스톤 프로젝트 「스마트 출석」 발표\n기간: 2026. 3. ~ 2026. 11.\n지도교수: 홍길동"]
    for d in ("| 운영기간 | 2026.03.01.~2026.11.30.(9개월) |", "2026. 3. ~ 2026. 11. (9개월)", "(9개월)", "수행 기간: 2026.03.~2026.11.( 9 개월)"):
        assert _bad(d, ev) == [], d
    assert _bad("| 운영기간 | 2026. 3. ~ 2026. 11. (12개월) |", ev) == ["12"]
    assert _bad("운영 기간은 총 5개월이다.", ev) == ["5개월"]


def test_count_of_listed_evidence_items():
    """「이몽룡, 성춘향 2명」「총 2명 (이몽룡, 성춘향)」「3종(…)」 — 바로 붙은 열거가 근거 항목이고 수가 같으면 근거 있는 값(운영 기록 735·771·788·877)."""
    ev = ["팀: 코드온(이몽룡, 성춘향) · 컴퓨터정보과\n기간: 2026. 3. ~ 2026. 11."]
    for d in ("가. 팀원은 이몽룡, 성춘향 2명으로 구성됨.", "라. 팀원 구성: 총 2명 (이몽룡, 성춘향)",
              "본교 컴퓨터정보과 소속 이몽룡과 성춘향 2명이 참여했다."):
        assert _bad(d, ev) == [], d
    assert _bad("팀원은 이몽룡, 성춘향 3명으로 구성됨.", ev) == ["3명"]
    assert _bad("팀원은 이몽룡, 성춘향, 변학도 3명으로 구성됨.", ev) == ["3명"]
    assert _bad("팀원 구성: 총 3명 (이몽룡, 성춘향)", ev) == ["3명"]
    ev2 = ["팀: 새벽코더 (홍길동, 김철수 — 둘 다 컴퓨터정보과)"]
    assert _bad("우리 팀은 컴퓨터정보과 소속의 저와 김철수 2명으로 구성되었다.", ev2) == []
    ev3 = ["| 월 | 프로그램 | 참여 인원(명) |\n|---|---|---|\n| 3월 | 코딩 기초 특강 | 24 |\n| 4월 | AI 활용 워크숍 | 31 |\n| 6월 | 진로 멘토링 | 42 |"]
    assert _bad("운영 프로그램은 3종(코딩 기초 특강·AI 활용 워크숍·진로 멘토링)이다.", ev3) == []
    assert _bad("운영 프로그램은 4종(코딩 기초 특강·AI 활용 워크숍·진로 멘토링·창업 캠프)이다.", ev3) == ["4종"]


def test_parenthetical_after_ordinal_is_skipped_for_context():
    """「2일차(2026. 8. 5.(수) 10:00~16:00): 데이터 분석 실습」 — 날짜 괄호 뒤 낱말이 둘레다(운영 기록 812). 근거에 없는 4일차는 막는다."""
    assert _bad("나. 2일차(2026. 8. 5.(수) 10:00~16:00): 데이터 분석 실습\n다. 3일차(2026. 8. 6.(목)): 미니 프로젝트 발표", [_CAMP]) == []
    assert _bad("라. 4일차(2026. 8. 7.(금)): 데이터 분석 실습", [_CAMP]) == ["4일차"]
    assert "3명" in _bad("다. 3일차(2026. 8. 6.(목)): 조교 3명 배치", [_CAMP])


def test_dated_record_values_follow_their_date():
    """날짜별 기록(「10월 11일(토) 말벗 활동, 참여 9명」)의 값은 같은 날짜와 함께 쓰면 근거다(운영 기록 913). 다른 날짜에 붙인 값은 막는다."""
    assert _bad("나. 회차별 참여 인원은 9월 13일 12명, 10월 11일 9명, 11월 8일 10명, 11월 29일 14명이다.", [_VOLUNTEER]) == []
    assert _bad("나. 9월 13일 활동에는 학생 9명이 참여했다.", [_VOLUNTEER]) == ["9명"]
    assert _bad("| 11월 8일(토) | 스마트폰 교실 2회차 | 9명 |", [_VOLUNTEER]) == ["9명"]


def test_counted_list_items_use_whole_line_and_round_counter():
    """근거 셈 「[셈] … 항목 수: 4회」 를 「…까지 4회차에 걸쳐 진행」「총 4회 실시함」 으로 쓴 것(운영 기록 744·828). 다른 대상의 4회·5회차는 막는다."""
    from zzaimy.app.table_sums import derive
    ev = [_VOLUNTEER, derive([_VOLUNTEER])]
    assert "항목 수" in ev[1]
    for d in ("나. 주요 활동은 말벗 활동, 생신 잔치 준비이며, 9월 13일부터 11월 29일까지 4회차에 걸쳐 진행하였다.",
              "가. 본 봉사활동은 해바라기 요양원에서 2026. 9. 13.(토)부터 11. 29.(토)까지 총 4회 실시함."):
        assert _bad(d, ev) == [], d
    assert _bad("나. 봉사활동은 9월부터 11월까지 5회차에 걸쳐 진행하였다.", ev) == ["5회차"]
    assert _bad("다. 외부 강사를 4회 초청했다.", ev) == ["4회"]


def test_two_letter_noun_not_cut_as_particle():
    """「진로」 의 「로」 를 조사로 떼 「진」 만 남아 「6월 진로멘토링 3회」 가 표 행 「| 6월 | 진로 멘토링 | 42 | 3 |」 과 안 겹쳤다(운영 기록 736)."""
    ev = ["| 월 | 프로그램 | 참여 인원(명) | 운영 횟수(회) |\n|---|---|---|---|\n| 3월 | 코딩 기초 특강 | 24 | 2 |\n| 6월 | 진로 멘토링 | 42 | 3 |"]
    assert _bad("월별 운영: 3월 코딩기초특강 2회, 6월 진로멘토링 3회", ev) == []
    assert _bad("6월 진로멘토링 4회", ev) == ["4회"]


def test_unpiped_evidence_table_rows_give_row_context():
    """특성화 v3 5번: 읽은 자료의 표 줄(「공학계열 | … | 10명 | 26명」, 앞 「|」 없음)이 표 행으로 안 보여 교원 수 10명·5명이 막혔다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["표2\n계열명 | 참여학과명 | 학과 / 정원 | 전임 | 비전임\n"
          "공학계열 | 스마트융합기계계열 | 138명 | 10명 | 26명\n공학계열 | ICT반도체전자계열 | 104명 | 9명 | 2명"]
    d = "| 계열명 | 참여학과명 | 정원 | 전임 | 비전임 |\n|---|---|---|---|---|\n| 공학계열 | 스마트융합기계계열 | 138명 | 10명 | 26명 |\n| 공학계열 | ICT반도체전자계열 | 104명 | 9명 | 2명 |"
    assert mask_unsupported(d, ev, context=True)[1] == []
    assert mask_unsupported(d.replace("| 9명 |", "| 8명 |"), ev, context=True)[1] == ["8명"]
