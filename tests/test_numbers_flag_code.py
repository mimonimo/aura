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
