"""수치 맥락 대조(11-20) — 같은 숫자가 근거 어딘가에 있는 것만으로는 근거가 아니다.
숫자 뒤 셈 단위(글에서 떼어 낸 것)가 맞아야 하고, 10 이하의 셈 숫자는 근거 쪽 둘레 낱말도 겹쳐야 한다.
담당자가 직접 준 글(given)과 「◇ 집계」 줄은 숫자+단위만 맞으면 근거."""
from zzaimy.verify.numbers import given, mask_unsupported


def bad(text, ev):
    return mask_unsupported(text, ev, context=True)[1]


def test_grade_from_date_or_other_count_blocked():
    assert bad("가) 대상: 2학년", ["사업 기간 2026. 2. 1. ~ 2026. 12. 31."]) == ["2학년"]
    assert bad("가) 대상: 2학년", ["참여 학과: 2개 학과"]) == ["2학년"]
    assert bad("가) 대상: 2학년", [given("2026. 2. 1. 시작")]) == ["2학년"]      # 담당자 글이라도 단위가 다르면


def test_same_unit_needs_shared_word_in_documents():
    # 근거 문서의 「팀 4명」 은 팀 이야기 — 같은 낱말(팀)을 쓰면 근거, 「참여 인원」 으로 바꿔 쓰면 막는다
    assert bad("팀 인원 4명", ["팀 4명으로 운영"]) == []
    assert bad("참여 인원 4명", ["팀 4명"]) == ["4명"]
    # 담당자가 준 글이면 숫자+단위만 맞으면 된다
    assert bad("참여 인원 4명", [given("팀 4명")]) == []


def test_total_count_from_each_weeks_blocked():
    assert bad("방학 중 총 4회 운영", [given("여름·겨울 각 2주 운영")]) == ["4회"]
    assert bad("여름·겨울 각 2주간 운영", [given("여름·겨울 각 2주")]) == []


def test_staff_request_value_allowed_and_unit_mismatch_blocked():
    assert bad("참여 인원 30명", [given("인원 30명")]) == []
    assert bad("참여 인원 30명", ["작년 30개 기관 참여"]) == ["30명"]
    assert bad("참여 인원 30명", ["| 구분 | 인원 |\n| 학생 | 30 |"]) == []      # 단위 없는 근거 값은 예전처럼


def test_budget_table_with_declared_unit_still_allowed():
    t = "<표> 예산 (단위 : 백만 원)\n| 비목 | 금액 | 비율 |\n| 인건비 | 120 | 24% |\n| 합계 | 500 | 100% |"
    ev = ["총 사업비 5억 원, 인건비 1억 2천만 원, 인건비 비율 24%"]
    assert bad(t, ev) == mask_unsupported(t, ev)[1] and "500" not in bad(t, ev) and "120" not in bad(t, ev)
    assert bad("사업비 500(백만원)", ["5억 원"]) == []


def test_structure_dates_and_one_untouched():
    assert bad("3대 전략을 2단계로 추진, 3월 중 착수, 2개 분야", ["없음"]) == []
    assert bad("연 1회 점검", ["없음"]) == []


def test_table_header_unit_counts():
    t = "| 구분 | 횟수(회) |\n|---|---|\n| 캠프 | 4 |"
    assert bad(t, ["없음"]) == ["4회"]
    assert bad(t, [given("캠프 4회")]) == []


def test_ledger_aggregate_and_derived_still_allowed():
    assert bad("참가자 7명", ["◇ 집계 합계 · 참가자: 3 + 4 = 7명"]) == []
    assert bad("1회당 3명 × 2회 = 6명", [given("1회당 3명, 2회")]) == []          # 맞게 셈한 결과(회·주·건 같은 셈 단위 식도)
    assert bad("3명 × 2회 = 7명", [given("1회당 3명, 2회")]) == ["7명"]


def test_off_by_default_for_other_callers_and_setting(monkeypatch):
    from zzaimy.verify.numbers import context_check_on
    assert mask_unsupported("가) 대상: 2학년", ["2026. 2. 1."])[1] == []         # context 를 주지 않은 호출부(대화 답 등)는 예전 그대로
    monkeypatch.setenv("ZZAIMY_NUMBER_CONTEXT", "0")
    assert context_check_on() is False
    monkeypatch.delenv("ZZAIMY_NUMBER_CONTEXT")
    assert context_check_on() is True


def test_check_body_routes_to_confirm_needed():
    from zzaimy.app.webhwp_agent import check_body
    why = check_body("가) 대상: 2학년\n나) 방학 중 총 4회 운영", [given("여름·겨울 각 2주, 2026. 2. 1. 시작")], 262144)
    assert why and "2학년" in why and "4회" in why and "확인 필요" in why
    assert check_body("가) 여름·겨울 각 2주 운영", [given("여름·겨울 각 2주")], 262144) is None


def test_kpi_row_from_aggregate_and_given_target_passes():
    """집계 줄(「…=9건」)과 담당자가 준 목표(10건)로 채운 성과지표 행 — 실적·달성률이 막히지 않는다(11-21 결과보고서 3차)."""
    from zzaimy.verify import numbers as N
    ev = ["◇ 집계 합계 · 산업체 협약: 4+3+2=9건", "◇ 집계 합계 · 취업 연계: 6+11+14=31명",
          N.given("목표는 산업체 협약 10건, 취업 연계 40명")]
    table = ("| 성과지표 | 목표 | 실적 | 달성률(%) |\n|---|---|---|---|\n"
             "| 산업체 협약(건) | 10건 | 9건 | 90.0% |\n| 취업 연계(명) | 40명 | 31명 | 77.5 |")
    out, masked = N.mask_unsupported(table, ev, context=True)
    assert masked == [] and out == table
    bad = "| 성과지표 | 목표 | 실적 | 달성률(%) |\n|---|---|---|---|\n| 산업체 협약(건) | 10건 | 9건 | 95.0% |"
    assert N.mask_unsupported(bad, ev, context=True)[1]                     # 틀린 달성률은 그대로 막는다


def test_row_ratio_with_plain_small_numbers():
    # 11-22 6차: 단위 없는 「300」「264」 가 비율 칸으로 잘못 읽혀 달성률 88.0% 가 막혔다
    from zzaimy.verify.numbers import mask_unsupported
    md = "| 성과지표 | 목표 | 실적 | 달성률(%) |\n| --- | --- | --- | --- |\n| 교육 이수 인원 | 300 | 264 | 88.0% |\n| 취업 연계 | 40 | 31 | 80.0% |"
    _, bad = mask_unsupported(md, ["목표 교육 이수 인원 300명, 취업 연계 40명. 실적 264명, 31명"], context=True)
    assert "88.0" not in bad and "80.0" in bad


def test_thousand_won_table_matches_aggregate_and_won_column():
    # 11-23 묶음 B: 사업비 표가 천원 단위인데 근거(집계 줄·엑셀 「지출액(원)」 열)의 값이 「원」 없이 적혀 금액으로 읽히지 않았다
    from zzaimy.verify import numbers as n
    agg = "◇ 집계 홍보비 · 지출액: 450,000+9,350,000=9,800,000 (근거: 《지출 내역》)\n◇ 집계 합계 · 지출액: 51,600,000"
    _, bad = n.mask_unsupported("| 세목 | 집행액(천원) |\n| --- | --- |\n| 홍보비 | 9,800 |\n| 합계 | 51,600 |", [agg])
    assert bad == []
    xls = "지출일자 | 추진 과제 | 세목 | 내용 | 지출액(원)\n2026.04.07 | 지역 연계 강좌 | 홍보비 | 강좌 | 450000"
    _, bad = n.mask_unsupported("| 세목 | 집행액(천원) |\n| --- | --- |\n| 홍보비 | 450 |\n| 운영비 | 52 |", [xls])
    assert bad == ["52"]
    _, bad = n.mask_unsupported("| 과제 | 참석자(명) |\n| --- | --- |\n| 강좌 | 9,800 |", [agg])
    assert bad == ["9,800"]                                  # 금액 열이 아니면 단위 바꿈으로 맞추지 않는다


def test_section_number_references_pass_but_are_not_value_evidence():
    # 11-23: 본문의 「2.2표」「2.1및」 이 맥락 대조에 막혔다 — 절을 가리키는 말이다. 거꾸로 절 번호는 「2.2%」 의 근거가 아니다
    from zzaimy.verify import numbers as n
    ev = ["2. 추진 실적\n2.1 월별 추진 실적\n2.2 분야별 추진 실적\n만족도 4.2점"]
    assert n.mask_unsupported("월별은 2.1, 분야별은 2.2표에 정리함", ev, context=True)[1] == []
    assert n.mask_unsupported("2.1및 2.2에 정리함", ev, context=True)[1] == []
    assert n.mask_unsupported("달성률 2.2%", ev, context=True)[1] == ["2.2"]
    assert n.mask_unsupported("만족도 4.2점", ev, context=True)[1] == []


def test_table_total_row_passes_when_it_is_the_column_sum():
    # 11-23 시연 04: 프로그램별 인원은 넣고 합계만 「확인 필요」 — 열의 합과 맞는 합계는 셈한 값이다(틀린 합계는 막힌다)
    from zzaimy.verify import numbers as n
    ev = ["참여 인원 42명, 55명, 60명"]
    d = "| 프로그램 | 참여 인원(명) |\n| --- | --- |\n| 캠프 | 42 |\n| 특강 | 55 |\n| 세미나 | 60 |\n| 합계 | 157 |"
    assert n.mask_unsupported(d, ev, context=True)[1] == []
    assert n.mask_unsupported(d.replace("157", "158"), ev, context=True)[1] == ["158"]


def test_short_dates_from_evidence_pass_but_invented_dates_do_not():
    ev = ["지역 역사 탐방 강좌 운영일 | 2026년 11월 10일", "디지털 강좌 2026.4.7 참석자 30명"]
    _, bad = mask_unsupported("역사 탐방 강좌(11.10.), 디지털 강좌(4.7.) 운영", ev, context=True)
    assert bad == []
    _, bad = mask_unsupported("역사 탐방 강좌(12.15.) 운영", ev, context=True)
    assert bad == ["12.15"]


def test_aggregate_count_with_ge_matches_hoe_in_same_row():
    ev = ["  지역 연계 강좌: 기록 14개, 활동 5개, 참석자(명) 190명\n  성인 학습자 지원: 기록 9개, 활동 3개, 참석자(명) 27명"]
    table = "| 추진 과제 | 운영 횟수 | 참석자(명) |\n| 지역 연계 강좌 | 5회 | 190 |\n| 성인 학습자 지원 | 3회 | 27 |"
    assert mask_unsupported(table, ev, context=True)[1] == []
    # 사람 수는 「개」 와 같은 갈래가 아니다
    assert mask_unsupported("| 추진 과제 | 참여 |\n| 지역 연계 강좌 | 5명 |", ev, context=True)[1] == ["5명"]


def test_won_amount_written_into_thousand_won_column_is_caught():
    # 11-23 3차 녹화 01: 세목별 집행액(천원) 표에 근거의 원 금액 9,800,000 을 그대로 넣음 — 천 배
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["2026.04.07 | 지역 연계 강좌 | 홍보비 | 생활 속 디지털 기초 강좌 | 3150000",
          "◇ 집계 홍보비 · 집행액(천원): 3,150,000+6,650,000=9,800,000"]
    bad = "| 세목 | 집행액(천원) |\n|---|---|\n| 홍보비 | 9,800,000 |"
    good = "| 세목 | 집행액(천원) |\n|---|---|\n| 홍보비 | 9,800 |"
    _, v_bad = mask_unsupported(bad, ev)
    _, v_good = mask_unsupported(good, ev)
    assert v_bad and not v_good
    # 원 단위 열에 원 금액은 그대로 받는다
    _, v_won = mask_unsupported("| 세목 | 집행액(원) |\n|---|---|\n| 홍보비 | 9,800,000 |", ev)
    assert not v_won


def test_scale_slips_points_at_evidence_amount_off_by_powers_of_ten():
    # 26차 B 한번에: 「1억 2천만 원」 을 12,000,000원 으로 옮겨 관문에 다섯 번 막힘 — 자릿수만 다른 근거 금액을 보인다
    from zzaimy.verify.numbers import scale_slips
    ev = ["총 사업비는 1억 2천만 원이다."]
    assert scale_slips(["12000000"], ev) == ["12000000 → 근거 금액 120,000,000원과 자릿수만 다르다, 근거대로면 「120,000,000원」"]
    # 천원 단위로 적은 값은 같은 단위로 고친 값을 보인다(40차 B 한번에)
    assert scale_slips(["12,000천"], ev)[0].endswith("근거대로면 「120,000천원」")
    assert scale_slips(["777", "33"], ev) == []


def test_check_body_shows_scale_slip():
    from zzaimy.app.webhwp_agent import check_body
    why = check_body("총 사업비는 12,000,000원이다.", ["총 사업비는 1억 2천만 원이다."], 100000)
    assert why and "단위 셈 확인" in why and "120,000,000원" in why


def test_scale_slips_reads_thousand_unit():
    # 31차 B 한번에: 1억 2천만 원을 「12,000천원」 으로 옮겨 막히는데 단위 셈 알림이 없었다
    from zzaimy.verify.numbers import scale_slips
    out = scale_slips(["12,000천"], ["총 사업비는 1억 2천만 원이다."])
    assert out and "120,000,000원(=120,000천원)" in out[0]
    assert scale_slips(["120,000천"], ["총 사업비는 1억 2천만 원이다."]) == []


def test_numbers_gate_fails_closed_when_work_doc_unreadable():
    # 32차 B 한번에: 근거를 읽다 난 오류에 관문이 통과로 돌아가 「12,000천원」 이 들어간 것으로 봄 — 작업본을 못 읽으면 그 글만 빼고 대 본다
    from zzaimy.app import webhwp_agent as wa
    hw = wa.HwpTools.__new__(wa.HwpTools)
    hw.evidence = lambda: ["총 사업비는 1억 2천만 원이다."]
    def _boom():
        raise OSError("saving")
    hw.form_text = _boom
    assert "12,000천" in (hw.numbers_gate("| 총 사업비 | 12,000천원 |") or "")
    assert hw.numbers_gate("| 총 사업비 | 120,000천원 |") is None
    hw.evidence = lambda: (_ for _ in ()).throw(RuntimeError())
    assert hw.numbers_gate("| 총 사업비 | 120,000천원 |") == wa.GATE_UNREAD


def test_gate_bad_keeps_numbers_apart_from_scale_note():
    """11-24 34차: 단위 셈 꼬리까지 한 수로 읽으면 표 고치기가 걸린 수를 이번 칸 값이 아닌 것으로 보고 통과시켰다."""
    from zzaimy.app.webhwp_edit_ops import gate_bad
    why = "근거에 없는 수치: 12,000,000, 51,600 [단위 셈 확인: 12,000,000 → 근거 금액 120,000,000원과 자릿수만 다르다] — 담당자가…"
    bad, rest = gate_bad(why)
    assert bad == ["12,000,000", "51,600"]
    assert rest.startswith(" [단위 셈 확인")
    assert gate_bad("근거에 없는 수치: 7 (든 줄: 7명) — x")[0] == ["7"]
    assert gate_bad("다른 글") is None


def test_stream_stops_long_thinking():
    """11-25: 한 줄 답에 생각 10,072토큰·421초 — 상한을 넘도록 답 글이 없으면 ThinkTooLong 으로 끊는다."""
    import time as _t
    from types import SimpleNamespace as NS
    from unittest import mock
    from zzaimy.app import responder as R

    def chunks():
        for _ in range(50):
            yield NS(usage=None, choices=[NS(delta=NS(content=None, reasoning_content="생각"), finish_reason=None)])
    clock = iter(range(0, 10000, 5))
    seen = []
    with mock.patch.object(R.llm_budget, "create_fitted", lambda *a, **k: chunks()), \
         mock.patch.object(_t, "monotonic", lambda: float(next(clock))):
        try:
            R.AgentResponder._stream(NS(model="m", connection_id=None), [], 100, [], None, lambda t: None,
                                     gen={"extra_body": {}}, on_progress=seen.append, think_cap=60)
            raised = False
        except R.ThinkTooLong:
            raised = True
    assert raised and any(x.startswith("생각하는 중") for x in seen)


def test_duration_suffix_gan_reads_as_same_unit():
    # 12-05 53차 D: 자료의 「3일」 을 「3일간」 으로 쓰자 근거에 없는 수치로 막혔다
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["일시: 2026. 8. 4.(화) ~ 8. 6.(목), 3일, 매일 10:00~16:00, 강의 12시간"]
    assert mask_unsupported("3일간 체계적 교육 운영", ev, context=True)[1] == []
    assert mask_unsupported("15시간 운영", ev, context=True)[1]          # 없는 수는 여전히 막힌다


def test_numbers_gate_skips_text_without_digits():
    """12-10 v4 42요청: 「사업운영경비」 같은 숫자 없는 칸 값마다 근거 전체를 다시 읽어 칸마다 10~30초가 들었다."""
    from zzaimy.app import webhwp_agent as wa
    hw = wa.HwpTools.__new__(wa.HwpTools)
    def _never():
        raise AssertionError("근거를 읽지 않아야 한다")
    hw.evidence = _never
    assert hw.numbers_gate("| 비목 | 사업운영경비 |") is None
    hw.evidence = lambda: ["총 사업비는 1억 2천만 원이다."]
    hw.form_text = lambda: ""
    assert "12,000천" in (hw.numbers_gate("| 총 사업비 | 12,000천원 |") or "")


def test_scaled_values_memo_matches_plain_scan():
    """12-10: 숫자마다 줄·덩이·표 머리를 다시 거스르던 것을 한 번 센 자리 목록으로 — 결과는 같아야 한다."""
    from zzaimy.verify import numbers as n
    text = ("(단위: 천원)\n\n| 구분 | 금액(천원) | 인원 |\n| 인건비 | 12,500 | 3명 |\n| 장학금 | 4,000 | 10명 |\n\n"
            "본문 500 과 2,000 (단위 : 백만원)\n\n\n표 2026.04.07 | 홍보비 | 450000 | 비고\n2026.04.08 | 인쇄비 | 12000 | x\n"
            + "긴 줄 " + " | ".join(str(i * 1000) for i in range(200)))
    cleaned = n._LIST_MARKER.sub("\n", text)
    memo: dict = {}
    for m in n._NUM_UNIT.finditer(cleaned):
        assert n._money_value(cleaned, m, memo=memo) == n._money_value(cleaned, m)
        assert n._money_value(cleaned, m, draft=True, memo={}) == n._money_value(cleaned, m, draft=True)


def test_particle_or_generic_word_after_number_is_not_a_unit():
    """숫자 뒤 조사(「과제2는」「학과 2의」)·두 글자 넘는 일반어(「3전체」)는 셈 단위가 아니다 — 단위가 다르다며 막고
    「확인 필요」 로 바꿔 「과제확인 필요」 가 되던 것(12-12 v4 11회차 요청 22). 근거 없는 셈 값(4명·5회)은 그대로 막는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["과제는 세 갈래로 운영한다. 기대효과를 정리한다. 이수생 250명. 학과 운영."]
    for ok in ("과제2는 맡는다", "학과 2의 운영", "1) 3전체 학과 대상"):
        assert mask_unsupported(ok, ev, context=True)[1] == [], ok
    for bad, got in (("참여 학생 4명이 참가", "4명"), ("총 5회 운영", "5회"), ("참여 학생 14명이 참가", "14")):
        assert mask_unsupported(bad, ev, context=True)[1] == [got], bad


def test_sentence_ratio_from_two_supported_numbers_is_allowed():
    """본문 문장의 집행률·달성률 — 같은 문장 두 근거 수의 a/b×100 과 맞으면 셈한 값(12-12 결과보고서 A·B 집행률 ✗)."""
    from zzaimy.verify import numbers as N
    ev = ["사업비 지출 내역 합계 51,600천원", "협약 사업비 총 120,000천원", "수료 171명, 목표 250명"]
    assert N.mask_unsupported("총 집행액은 51,600천원으로 사업비 120,000천원 대비 집행률 43.0%임.", ev)[1] == []
    assert N.mask_unsupported("수료 171명으로 목표 250명 대비 68.4% 달성함.", ev)[1] == []
    assert N.mask_unsupported("수료 171명으로 목표 250명 대비 70.0% 달성함.", ev)[1] == ["70.0"]          # 셈이 틀리면 막는다
    assert N.mask_unsupported("집행률은 44.0%임. 사업비는 120,000천원, 집행액은 51,600천원임.", ev)[1] == ["44.0"]   # 다른 문장 수로는 셈하지 않는다


def test_spaced_word_is_not_a_unit_and_year_range_count():
    """근거의 「+31,600 대경권」「181 실적:」 — 띄어 쓴 다음 낱말은 단위가 아니다. 「2023~2025년 3년」 은 셈한 햇수(12-12 회차 12)."""
    from zzaimy.verify import numbers as N
    N._occ_one.cache_clear()
    ev = ["AI데이터센터 +31,600 대경권 성장엔진", "예술·디자인·콘텐츠 6개 181 실적: 충원율 100%(2023~26)", "참여 학생 120 명"]
    assert N.mask_unsupported("AI데이터센터 +31,600명 인력 수요", ev, context=True)[1] == []
    assert N.mask_unsupported("예술·디자인·콘텐츠 6개 학과 181명", ev, context=True)[1] == []
    assert N.mask_unsupported("참여 학생 120건", ev, context=True)[1] == ["120건"]                 # 띄어 쓴 「명」 은 단위
    assert N.mask_unsupported("충원율은 2023~2025년 3년 연속 100%임", ev, context=True)[1] == []
    assert N.mask_unsupported("충원율은 2023~2025년 4년 연속 100%임", ev, context=True)[1] == ["4년"]
    # 연도는 수치 대조에서 빠진다 — 근거 기간 밖의 지어낸 범위로는 햇수를 통과시키지 않는다(보안 검토 12-25)
    assert N.mask_unsupported("충원율은 2018~2025년 8년 연속 100%임", ev, context=True)[1] == ["8년"]


def test_evidence_index_reused_for_same_evidence_and_rebuilt_when_changed():
    """같은 근거 묶음이면 근거 색인을 다시 만들지 않는다 — 표 칸 48개를 칸마다 대 볼 때 근거(수 MB)를 칸마다 훑어 한 걸음이 217~336초였다
    (12-22 v4 요청 40). 근거가 바뀌면 새로 만들어 판정이 달라진다."""
    from zzaimy.verify import numbers as N
    ev = ["인건비 500 천원, 비율 25.0%", N.given("요청: 표 채워 줘")]
    N._EV_CACHE.clear()
    a = N.mask_unsupported("| 인건비 | 500 | 25.0 |", ev, context=True)
    b = N.mask_unsupported("| 인건비 | 500 | 25.0 |", [e for e in ev if e], context=True)
    assert a == b and not a[1] and len(N._EV_CACHE) == 1
    c = N.mask_unsupported("| 인건비 | 500 | 25.0 |", ["인건비 700 천원"], context=True)
    assert "500" in c[1] and len(N._EV_CACHE) == 2


def test_spaced_word_after_number_is_not_counter_in_draft_either():
    """근거 색인과 같은 규칙 — 「과제3 인재육성」 의 띄어 쓴 낱말은 셈 단위가 아니다(12-23 v4 재회차 요청 20: 과제1 전체가 막혀 버려짐)."""
    from zzaimy.verify import numbers as nm
    ev = ["과제3 인재육성 제도 — 회의 메모", "참여 학생 28명", "3학년 대상 운영"]
    assert nm.mask_unsupported("과제3 인재육성 제도와 연계한다", ev, context=True)[1] == []
    assert nm.mask_unsupported("2학년 대상 운영", ev, context=True)[1] == ["2학년"]
    assert nm.mask_unsupported("참여 학생 29명", ev, context=True)[1] == ["29"]


def test_spaced_real_counter_still_checked_and_header_units_kept():
    """보안 검토 — 띄어 쓴 진짜 단위(「2 학년」)는 그대로 견주고, 이름 번호(「과제3」)·근거에 같은 낱말이 뒤따른 수만 통과."""
    from zzaimy.verify import numbers as nm
    ev = ["3학년 대상 운영, 참여 2 기관", "과제3 인재육성 제도"]
    assert nm.mask_unsupported("2 학년 대상 운영", ev, context=True)[1] != []
    assert nm.mask_unsupported("3 인재육성 축으로 운영", ["3학년 대상 운영"], context=True)[1] != []
    assert nm.mask_unsupported("과제3 인재육성과 잇는다", ev, context=True)[1] == []


def test_difference_with_change_mark_counts_as_calculated():
    """「26.7%→30.3%(+3.6%p)」 같은 증감 폭이 「확인 필요」 로 바뀌던 것(12-23 v4 재회차 정원 감축 1.1.1).
    증감 표시가 붙고 같은 줄 두 수의 차와 맞을 때만 — 표시 없는 수·틀린 차·딴 셈 단위는 그대로 막힌다."""
    from zzaimy.verify import numbers as n
    ev = ["특성화 정원 576명(26.7%)에서 627명(30.3%)으로 확대. 전체 2,161명→2,070명"]
    ok = ["| 특성화 정원 | 576명(26.7%) | 627명(30.3%) | +51명(+3.6%p) |",
          "특성화 비율은 26.7%에서 30.3%로 3.6%p 증가함",
          "전체 정원은 2,161명에서 2,070명으로 91명 감소함"]
    for d in ok:
        assert n.mask_unsupported(d, ev, context=True)[1] == [], d
    assert n.mask_unsupported("특성화 비율은 26.7%에서 30.3%로 3.6% 수준임", ev, context=True)[1] == ["3.6"]
    assert n.mask_unsupported("특성화 비율은 26.7%에서 30.3%로 4.6%p 증가함", ev, context=True)[1] == ["4.6"]


def test_difference_needs_supported_operands_same_unit_and_real_mark():
    """보안 검토(12-23): 근거 없는 피연산자로 만든 차·단위가 다른 수의 차·목록 「-」 는 셈으로 받지 않는다."""
    from zzaimy.verify import numbers as n
    ev = ["특성화 정원 576명(26.7%)에서 627명(30.3%)으로 확대."]
    assert n.mask_unsupported("특성화 비율은 26.7%에서 99.0%로 72.3%p 증가함", ev, context=True)[1] == ["99.0", "72.3"]
    assert n.mask_unsupported("정원 576명, 비율 30.3%, 차이 545.7명 증가", ev, context=True)[1] == ["545.7"]
    assert n.mask_unsupported("- 576명 - 627명 - 51명", ev, context=True)[1] == ["51"]


def test_arrow_chain_shares_trailing_unit():
    """「현장연수 2→5→8→12→15명」 의 가운데 8 은 8명 — 단위 없는 수로 읽혀 근거의 다른 「8건」 과 다르다며 막혔다(12-23 v4 재회차 요청 24)."""
    from zzaimy.verify import numbers as n
    ev = ["P2 목표(누적): 현장연수 2→5→8→12→15명, AI 특강 3→7→10→12→14건\nJA 비교과 참여 8건"]
    assert n.mask_unsupported("| 기대효과(정량) | 현장연수 8명/AI특강 10건 |", ev, context=True)[1] == []
    assert n.mask_unsupported("AI 특강 8명 운영", ev, context=True)[1] == ["8명"]
    assert n.mask_unsupported("현장연수 9명", ev, context=True)[1] == ["9명"]


def test_arrow_chain_long_unitless_is_fast():
    """보안 검토(12-23): 단위 없는 긴 화살표 줄이 정규식 되돌이로 멈추지 않는다."""
    import time
    from zzaimy.verify import numbers as n
    s = "→".join("1" * 200) + "\n"
    t = time.time()
    n.mask_unsupported(s, ["1"], context=True)
    assert time.time() - t < 2


def test_unique_uncommon_counter_passes_without_shared_words():
    """근거에서 「트랙」 이 늘 4 와만 쓰였으면 둘레 낱말이 달라도 「4트랙」 은 근거 있는 값(12-24 v4 회차 요청 4: 키워드 나열 메모에 막힘).
    다른 수(「5트랙」)와 흔한 단위(「명」)의 다른 날짜 값은 그대로 막는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["키워드: 메카트로닉스 58년, 메가프로젝트, 코어기업 JD, 4트랙 12MD, 듀얼패스웨이"]
    assert mask_unsupported("- 4트랙 12마이크로디그리(MD) 설계", ev, context=True)[1] == []
    assert mask_unsupported("- 5트랙 설계", ev, context=True)[1] == ["5트랙"]
    ev2 = ["A반 4트랙 운영, B반 2트랙 운영"]
    assert mask_unsupported("교육과정 2트랙 설계", ev2, context=True)[1] == ["2트랙"]   # 단위가 여러 수와 쓰이면 맥락 대조
    assert "9명" in mask_unsupported("9월 13일 행사 9명 참석", ["10월 11일 봉사활동 참여 9명"], context=True)[1]


def test_table_and_figure_reference_numbers_are_not_values():
    """「(표81 참조)」「[증빙 3]」 은 문서 안 번호 — 수치로 막지 않는다. 「표 81개」 처럼 세는 말이 붙으면 수치(12-24 v4 회차 요청 24)."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["JA교원 12명 확보"]
    assert mask_unsupported("JA교원 12명 확보(표81 참조)", ev, context=True)[1] == []
    assert mask_unsupported("[증빙 3] 참조, <표 45> 참고, 그림 2-1 참조", ev, context=True)[1] == []
    assert mask_unsupported("표 81개를 만들었다", ev, context=True)[1]
    assert mask_unsupported("JA교원 15명 확보(표81 참조)", ev, context=True)[1]
    assert mask_unsupported("표81과 같이 운영한다", ev, context=True)[1] == []
    for bad in ("증빙 500명 확보", "도표 95% 달성", "그림 300만 원", "증빙\n500명", "표 81 명"):
        assert mask_unsupported(bad, ev, context=True)[1], bad        # 단위가 붙거나 줄을 넘으면 수치


def test_hyphen_index_after_name_is_not_a_quantity():
    """「자율성과지표-2 마이크로디그리」 의 2 는 이름 번호 — 「지표-[확인 필요]」 로 가렸다(12-25 v4 1224b 요청 34). 띄어 쓴 진짜 단위는 그대로 견준다."""
    from zzaimy.verify import numbers as nm
    ev = ["자율성과지표-2 마이크로디그리 교육운영 지수", "3학년 대상 운영"]
    assert nm.mask_unsupported("<표 98> 자율성과지표-2 마이크로디그리 교육운영 지수", ev, context=True)[1] == []
    assert nm.mask_unsupported("과제-2 학년 대상 운영", ev, context=True)[1] != []


def test_correct_formula_of_evidence_values_is_kept_in_documents():
    """맨숫자 항 + 단위 붙은 결과 「104+6,436=6,540백만원(1.04+64.36=65.40%)」 의 맞는 셈은 결과를 가리지 않는다(12-25 v4 1224b 요청 38).
    보안 검토: 틀린 셈·식 없는 결과·근거에 없는 단위로 부풀린 결과·항이 근거에 없는 식은 그대로 막는다."""
    from zzaimy.verify import numbers as nm
    ev = ["(단위: 백만원) ① 정원 감축 104 1.04 ② 특성화분야 6,436 64.36 총계 10,000", "2010년 개교, 학생 2,030명"]
    assert nm.mask_unsupported("①+② 합산 104+6,436=6,540백만원(1.04+64.36=65.40%)", ev, context=True)[1] == []
    assert nm.mask_unsupported("합산 104+6,436=6,999백만원", ev, context=True)[1] == ["6,999백만"]
    assert nm.mask_unsupported("①+② 합산 6,540백만원", ev, context=True)[1] == ["6,540백만"]
    assert nm.mask_unsupported("합산 104+6,436=6,540억원", ev, context=True)[1] != []          # 근거에 없는 단위로 부풀림
    assert nm.mask_unsupported("합산 104+777=881백만원", ev, context=True)[1] != []            # 항이 근거에 없음
    assert nm.mask_unsupported("모두 10+20=30명이다", ev, context=True)[1] != []               # 「2010」 속 「10」 은 근거가 아님
    assert nm.mask_unsupported("3억+200만=203억원", ev, context=True)[1] != []
    assert nm.mask_unsupported("1,000명×50%=50,000명", ev, context=True)[1] != []
    assert nm.mask_unsupported("합산 104+6,436=6,570백만원", ev, context=True)[1] != []        # 근사 허용 안 함(「약」 없이)
    other = ["사업 개요 문서, 2026년 시작"]
    assert nm.mask_unsupported("총액 12×10=120백만원", other + ["(단위: 백만원)"], context=True)[1] != []   # 항도 근거의 수여야
    assert nm.mask_unsupported("차액 2050-1900=150백만원", other + ["(단위: 백만원)"], context=True)[1] != []


def test_cumulative_qualifier_is_not_a_counter():
    """열 머리 「건수(누적)」·「7누적」 의 누적은 셈 단위가 아니다 — 자료 「17건(누적)」 과 단위가 다르다며 맞는 수를 지웠다
    (12-26 v4 1225 요청 28). 근거에 없는 수는 그대로 잡는다."""
    from zzaimy.verify.numbers import mask_unsupported, context_check_on
    ev = ["AI 비교과 7건 / 포트폴리오 참여 6팀 | AI 비교과 17건(누적) / 포트폴리오 참여 14팀"]
    t = "| 연차 | 비교과 건수(누적) | 참여 팀 수(누적) |\n|---|---|---|\n| 1차 | 7 | 6 |\n| 2차 | 17 | 14 |"
    assert mask_unsupported(t, ev, context=context_check_on())[1] == []
    assert mask_unsupported("AI 비교과 7누적 운영", ev, context=context_check_on())[1] == []
    assert mask_unsupported("| 연차 | 건수(누적) |\n|---|---|\n| 1차 | 58 |", ev, context=context_check_on())[1] == ["58"]
    # 꾸밈말만 붙은 작은 수도 근거에 없으면 잡는다(보안 검토 — 단위 없는 작은 수로 빠져나가지 않게)
    assert mask_unsupported("AI 비교과 9누적 운영", ev, context=context_check_on())[1] == ["9누적"]
    assert mask_unsupported("| 연차 | 건수(누적) |\n|---|---|\n| 1차 | 9 |", ev, context=context_check_on())[1] == ["9누적"]


def test_qualifier_with_sentence_ending_is_still_checked():
    """「9누적임」「9누적이었으며」 도 꾸밈말로 같은 꼴로 읽어 근거와 견준다(보안 검토: 두 읽기가 달라 빠져나감)."""
    from zzaimy.verify.numbers import mask_unsupported, context_check_on
    ev = ["AI 비교과 7건 / 포트폴리오 참여 6팀 | AI 비교과 17건(누적)"]
    for t in ("AI 비교과 9누적임", "AI 비교과 9누적입니다", "AI 비교과 9누적이었으며 확대"):
        assert mask_unsupported(t, ev, context=context_check_on())[1], t
    assert mask_unsupported("AI 비교과 7누적임", ev, context=context_check_on())[1] == []


# 12-28 v4 1228 요청 18·19 — 맞는 수가 「[확인 필요]」 로 가려져 문장이 깨졌다. 근거는 평가 자료(자료 Ⅳ 2 사업비 표·자료 Ⅱ 1.2 도식 표)를 줄인 것
_EV_1228 = ["표1\n영역 | 과제 | 프로그램 | 1차년도 / (2026년) | 1차년도 / (2026년) | 2차년도 / (2027년) | 2차년도 / (2027년) | 합계\n"
            "영역 | 과제 | 프로그램 | 예산액 | 비율 | 예산액 | 비율 | 예산액\n"
            "① 정원 감축 | 1. 정원감축 및 학과 개편 체계 구축·운영 | ② 비특성화 학과 지원(통합·축소·폐지 학과 지원) | 8 | 0.4 | 11 | 0.55 | 52\n",
            "·비특성화 학과 지원(통합·축소·폐지): 52백만원\n산출 엑셀 그대로, 단위 백만원",
            "표1\n영역 | As-Is | 전환동력\n구성원 의견수렴 | 학칙 심의 단계 중심 사후 승인 | 사전 수렴 신설 + 혁신위 정례 상정 + / "
            "교원·직원·학생 3주체 채널 / 산업수요 의견 심의 반영",
            "2010년 개교, 학생 2,030명"]


def test_formula_terms_with_year_labels_are_read_as_one_calc():
    """「'26년 8백만원 + '27년 11백만원 = 19백만원」 — 항 앞 연도 이름표 때문에 식으로 읽지 못해 맞는 합계 19 가 가려졌다(요청 18).
    이름표(「'26년」「2026년」「1차년도」)는 항이 아니다 — 틀린 셈·항이 근거에 없는 식은 그대로 막는다."""
    from zzaimy.verify.numbers import mask_unsupported
    assert mask_unsupported("소요예산은 '26년 8백만원 + '27년 11백만원 = 19백만원임", _EV_1228, context=True)[1] == []
    assert mask_unsupported("소요예산은 2026년 8백만원 + 2027년 11백만원 = 19백만원임", _EV_1228, context=True)[1] == []
    assert mask_unsupported("소요예산은 1차년도 8백만원 + 2차년도 11백만원 = 19백만원임", _EV_1228, context=True)[1] == []
    assert mask_unsupported("소요예산은 '26년 8백만원 + '27년 11백만원 = 21백만원임", _EV_1228, context=True)[1] == ["21백만"]
    assert mask_unsupported("소요예산은 '26년 8백만원 + '27년 13백만원 = 21백만원임", _EV_1228, context=True)[1] == ["13백만"]   # 맞는 셈의 결과는 통과, 근거 없는 항은 막는다
    # 연도 이름표의 수(26·2026)는 셈에 들지 않는다 — 넣으면 「'26년 8 + 11 = 45」 가 맞는 셈이 된다
    assert mask_unsupported("'26년 8백만원 + 11백만원 = 45백만원", _EV_1228, context=True)[1] == ["45백만"]


def test_same_amount_in_smaller_money_unit_matches_bare_budget_cell():
    """사업비 표(단위 없는 칸 8·11)의 값을 양식 단위 천원으로 옮긴 「8,000천원」 — 「8백만원」 이면 통과하던 같은 금액이 자릿수가 달라
    가려졌다(요청 18 「'26년 [확인 필요] + '27년 [확인 필요] = [확인 필요]」). 근거의 단위 없는 수를 근거에 적힌 금액 단위(「단위 백만원」)로만
    읽는다 — 사람 수(2,030명)를 금액으로 바꿔 맞추거나, 근거에 없는 단위로 읽어 천 배 부풀린 값, 근거에 없는 금액은 그대로 막는다."""
    from zzaimy.verify.numbers import mask_unsupported
    t = "프로그램2 사업예산 1단계 합계 19,000천원('26년 8,000천원 + '27년 11,000천원 = 19,000천원)을 배분함"
    assert mask_unsupported(t, _EV_1228, context=True) == (t, [])
    assert mask_unsupported("| 소요예산은 '26년 8,000천원 + '27년 11,000천원 = 19,000천원임 |", _EV_1228, context=True)[1] == []
    assert mask_unsupported("1차년도 8,000,000원 배분", _EV_1228, context=True)[1] == []
    assert mask_unsupported("1차년도 9,000천원 배분", _EV_1228, context=True)[1] == ["9,000천"]
    assert mask_unsupported("인건비 20,300,000천원", _EV_1228, context=True)[1] != []     # 2,030명 × 천만 — 사람 수는 금액 근거가 아니다
    assert mask_unsupported("인건비 2,030,000천원", _EV_1228, context=True)[1] != []
    assert mask_unsupported("합계 19,000천원", _EV_1228, context=True)[1] == ["19,000천"]   # 식 없이 쓴 합계는 근거가 없다
    # 근거에 금액 단위가 적혀 있지 않으면 단위 없는 칸을 금액으로 읽지 않는다
    assert mask_unsupported("1차년도 8,000천원 배분", _EV_1228[:1], context=True)[1] == ["8,000천"]
    # 「35백만원」 을 천 배로 부풀린 「35,000백만원」 — 표 칸 350 을 억원으로 읽으면 맞지만 근거의 단위는 백만원뿐이다
    ev = _EV_1228 + ["프로그램 | 1차 예산액 | 비율 | 합계 예산액 | 비율\n③ 특성화 학과 확대 지원 | 5 | 0.25 | 350 | 3.5"]
    assert mask_unsupported("총사업비 35,000백만원", ev, context=True)[1] == ["35,000백만"]
    assert mask_unsupported("총사업비 350,000천원", ev, context=True)[1] == []           # 350백만원 = 350,000천원


def test_label_number_with_particle_chain_is_not_a_counter():
    """「프로그램1·3과의 연계성」「프로그램3과의」 — 조사 둘(과+의)이 이어진 끝말을 단위 「과」 로 읽어 번호 3 을 가렸다(요청 18 「프로그램1·[확인 필요] 연계성」)."""
    from zzaimy.verify.numbers import mask_unsupported
    for t in ("(마) 프로그램1·3과의 연계성", "(마) 프로그램3과의 연계성", "과제2와는 별도로 운영", "단계 3에서의 점검"):
        assert mask_unsupported(t, _EV_1228, context=True)[1] == [], t
    # 진짜 셈 단위 뒤 조사(「4명과의」「7회와의」)는 단위 그대로 견준다
    assert mask_unsupported("참여 학생 4명과의 면담", _EV_1228, context=True)[1] == ["4명"]


def test_distributive_suffix_byeol_keeps_the_counter():
    """「교원·직원·학생 3주체별 의견수렴 채널」 — 근거 「3주체 채널」 과 「별」 하나 때문에 단위가 달라 가려졌다(요청 19).
    「별」 은 단위를 바꾸지 않는다 — 근거에 없는 수·다른 단위는 그대로 막는다."""
    from zzaimy.verify.numbers import mask_unsupported
    assert mask_unsupported("교원·직원·학생 3주체별 의견수렴 채널을 운영함", _EV_1228, context=True)[1] == []
    assert mask_unsupported("교원·직원·학생 3주체별로 의견을 받음", _EV_1228, context=True)[1] == []
    assert mask_unsupported("교원·직원·학생 4주체별 의견수렴 채널을 운영함", _EV_1228, context=True)[1] == ["4주체"]
    assert mask_unsupported("참여 학생 3명별 면담", _EV_1228, context=True)[1] == ["3명"]


def test_per_unit_quotient_from_supported_total_and_count():
    """「코어기업 12개사(트랙당 3개사)」 — 12개사 ÷ 4개 트랙 의 몫이 가려졌다(12-28 v4 1228 요청 20 「트랙당 [확인 필요]」).
    같은 줄의 근거 있는 같은 단위 수를 근거·글에 있는 「K트랙」 으로 나눈 몫일 때만 — 나누어떨어지지 않거나 그 개수가 없으면 막는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["I²TDA 4개 트랙·12개 MD 편성·운영", "코어기업 12개사 협약"]
    assert mask_unsupported("코어기업 12개사(트랙당 3개사)와 연계함", ev, context=True)[1] == []
    assert mask_unsupported("코어기업 12개사(트랙당 6개사)와 연계함", ev, context=True)[1] == ["6개사"]    # 2트랙은 어디에도 없다
    assert mask_unsupported("코어기업 12개사(트랙당 5개사)와 연계함", ev, context=True)[1] == ["5개사"]    # 나누어떨어지지 않음
    assert mask_unsupported("코어기업 12개사(트랙당 3명)와 연계함", ev, context=True)[1] == ["3명"]          # 단위가 다른 몫
    assert mask_unsupported("코어기업 30개사(트랙당 3개사)와 연계함", ev, context=True)[1] == ["30", "3개사"]   # 나뉘는 수가 근거에 없으면 몫도


def test_security_review_1228_per_unit_divisor_only_from_evidence():
    """보안 검토(12-28): 「…당」 몫의 나누는 개수(「4개 트랙」)는 근거에서만 — 초안이 스스로 적은 개수는 근거가 아니다. 낱말 뒤 경계도 본다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["I²TDA 4개 트랙·12개 MD 편성·운영", "코어기업 12개사 협약"]
    assert mask_unsupported("코어기업 12개사(트랙당 3개사)와 연계함", ev, context=True)[1] == []
    assert mask_unsupported("코어기업 12개사(트랙당 3개사)와 연계함", ev + ["4트랙별 담당"], context=True)[1] == []
    ev2 = ["코어기업 12개사 협약", "4트랙터 실습장"]
    # 초안이 「2개 분과」 를 스스로 적고 그것으로 나눈 몫 — 근거에 「2개 분과」 가 없으면 막는다
    assert mask_unsupported("2개 분과로 운영하며 코어기업 12개사(분과당 6개사)와 연계함", ev2, context=True)[1] == ["6개사"]
    # 「4트랙터」 는 「4트랙」 이 아니다
    assert mask_unsupported("코어기업 12개사(트랙당 3개사)와 연계함", ev2, context=True)[1] == ["3개사"]


def test_security_review_1228_bare_money_unit_per_cell():
    """보안 검토(12-28): 단위 없는 금액 칸의 단위는 칸마다 — 열 머리 단위 → 같은 덩이의 단위 선언 → 근거 전체 단위 선언이 하나뿐일 때만.
    애매하면(선언이 둘 이상) 금액으로 읽지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    table = "프로그램 | 1차 예산액 | 2차 예산액\n② 비특성화 학과 지원 | 8 | 11\n"
    assert mask_unsupported("1차년도 8,000천원 배분", [table, "단위 백만원"], context=True)[1] == []
    # 근거 단위 선언이 백만원·원 둘 — 어느 단위인지 모른다
    assert mask_unsupported("1차년도 8,000천원 배분", [table, "단위 백만원", "(단위: 원) 집행 내역"], context=True)[1] == ["8,000천"]
    # 표 열 머리 안의 「(단위: 원)」 은 그 열의 단위라 근거 전체 단위를 애매하게 만들지 않는다
    assert mask_unsupported("1차년도 8,000천원 배분", [table, "단위 백만원", "| 연도 | 총교육비(단위: 원) |\n| 2025 | 7 |"],
                            context=True)[1] == []
    # 열 머리 단위(천원)가 있는 칸은 그 단위만 — 다른 글의 백만원으로 읽어 천 배 부풀리지 않는다
    t2 = "| 세부 | 소요예산 (천원) |\n| 특강 | 8,000 |\n"
    assert mask_unsupported("특강 8,000천원", [t2, "단위 백만원"], context=True)[1] == []
    assert mask_unsupported("특강 8,000,000천원", [t2, "단위 백만원"], context=True)[1] == ["8,000,000천"]
    # 같은 덩이의 단위 선언이 근거 전체 단위보다 먼저
    t3 = "(단위: 천원)\n| 세부 | 예산 |\n| 특강 | 8 |\n"
    assert mask_unsupported("특강 8,000원", [t3, "단위 백만원"], context=True)[1] == []
    assert mask_unsupported("특강 8,000천원", [t3, "단위 백만원"], context=True)[1] == ["8,000천"]


def test_security_review_1228_non_money_cells_are_not_amounts():
    """보안 검토(12-28): 사람 수·건수·비율·번호 열의 단위 없는 칸은 금액으로 읽지 않는다 — 금액 열(예산·금액·사업비…)만."""
    from zzaimy.verify.numbers import mask_unsupported
    for head in ("참여 인원", "참여 학생(명)", "운영 횟수", "MD 수", "비율(%)", "연번", "건수"):
        t = f"| 프로그램 | {head} |\n| ② 비특성화 학과 지원 | 7 |\n"
        assert mask_unsupported("사업비 7,000천원", [t, "단위 백만원"], context=True)[1] == ["7,000천"], head
    # 금액 말이 없는 열(「1차년도」)도 행 이름이 금액이 아니면 읽지 않는다
    t = "| 프로그램 | 1차년도 |\n| ② 비특성화 학과 지원 | 7 |\n"
    assert mask_unsupported("사업비 7,000천원", [t, "단위 백만원"], context=True)[1] == ["7,000천"]
    t = "| 구분 | 1차년도 |\n| 사업비 | 7 |\n"
    assert mask_unsupported("사업비 7,000천원", [t, "단위 백만원"], context=True)[1] == []


def test_security_review_1228_particle_chain_only_for_label_numbers():
    """보안 검토(12-28): 「과·와」 로 시작하는 이어진 조사는 수가 앞 이름에 붙은 번호일 때만 면제 — 「학생 3과를」 의 과는 학과 단위일 수 있다."""
    from zzaimy.verify.numbers import mask_unsupported
    for t in ("(마) 프로그램1·3과의 연계성", "(마) 프로그램3과의 연계성", "과제2와는 별도로 운영", "단계 3에서의 점검", "프로그램3과를 잇는다"):
        assert mask_unsupported(t, _EV_1228, context=True)[1] == [], t
    for t in ("통합 대상 3과를 정리함", "신설 3과가 출범함", "감축 3과는 폐지함"):
        assert mask_unsupported(t, _EV_1228, context=True)[1] == ["3과"], t


_EV_1228_23 = ["| 세부 | 소요예산 (천원) | 비고 |\n| 기초역량 진단 | 12,000 | - |\n| 학습지속 | 12,000 | - |\n",
               "| 프로그램 | 1차 예산액 | 2차 예산액 |\n| ② 신입생 전공적응 | 12 | 12 |\n", "단위 백만원",
               "| 세부 | 사업비 (천원) | 비고 |\n| PBL | 60,000 | - |\n| X+AI | 290,000 | - |\n"]


def test_amount_with_wrong_money_unit_is_caught_when_evidence_unit_is_known():
    """「소요예산은 12천원임」 — 근거 사업비 표 칸 12(단위 백만원) 의 표면 숫자만 맞아 통과했다(12-28 v4 1228 요청 23). 근거가 그 수의 금액
    단위를 정해 둘 때 원으로 바꾼 값이 다르면 가린다. 단위가 맞는 값·애매한 근거는 예전처럼 둔다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = _EV_1228_23
    assert mask_unsupported("소요예산은 12천원임", ev, context=True)[1] == ["12천"]
    assert mask_unsupported("소요예산은 12억원임", ev, context=True)[1] == ["12억"]
    assert mask_unsupported("| 세부 | 소요예산(천원) |\n|---|---|\n| 진단 | 12 |", ev, context=True)[1] == ["12"]
    for ok in ("소요예산은 12백만원임", "소요예산은 12,000천원임", "| 세부 | 소요예산(백만원) |\n|---|---|\n| 진단 | 12 |"):
        assert mask_unsupported(ok, ev, context=True)[1] == [], ok
    # 근거 단위 선언이 둘(백만원·천원)이라 사업비 표 칸 12 의 단위가 애매하면 예전처럼 둔다
    assert mask_unsupported("소요예산은 12천원임", ev[1:2] + ["단위 백만원", "단위: 천원"], context=True)[1] == ["12천"]   # 근거 전체 선언 여럿에서 온 후보 단위로는 받지 않는다(보안 검토 32)


def test_total_without_arith_word_is_kept_only_when_exact():
    """「… 12,000천원, … 12,000천원으로 합계 [확인 필요]」 — 셈 말 없이 「합계」 로 적은 합(12-28 v4 1228 요청 23). 앞쪽 이어진 같은 단위
    근거 값들의 합과 꼭 같을 때만 받는다 — 틀린 합·근거 없는 항·단위가 다른 항은 그대로 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = _EV_1228_23
    t = "(5) 1단계 예산: “진단” 12,000천원, “학습지속” 12,000천원으로 합계 24,000천원"
    assert mask_unsupported(t, ev, context=True)[1] == []
    assert mask_unsupported("사업비 60,000천원임. 다른 것은 사업비 290,000천원임. 합계 350,000천원.", ev, context=True)[1] == []
    assert mask_unsupported(t.replace("24,000", "25,000"), ev, context=True)[1] == ["25,000천"]
    assert mask_unsupported("“진단” 12,000천원, “기타” 13,000천원으로 합계 25,000천원", ev, context=True)[1] == ["13,000천", "25,000천"]
    assert mask_unsupported("“진단” 12,000천원, 참여 12명으로 합계 24,000천원", ev, context=True)[1] != []
    assert mask_unsupported("총사업비 24,000천원", ev, context=True)[1] == ["24,000천"]          # 더한 항이 없는 합계


def test_security_review_1228b_regex_linear_on_space_runs():
    """보안 검토(12-28 2차): 겹치는 빈칸 반복(「\\s*[…\\s…]*\\s*」)을 없앴다 — 빈칸이 아주 긴 칸·줄에서도 곧 끝난다."""
    import time
    from zzaimy.verify import numbers as nm
    ev = ["| 구분 | 예산 |" + " " * 200000 + "x |\n| 사업" + " " * 200000 + " | 7 |\n|" + " -" * 100000 + " |\n", "단위 백만원"]
    t0 = time.time()
    nm._bare_cells.cache_clear()
    nm._bare_money(ev)
    nm.scale_slips(["1" + " " * 50000 + "x"], ["5억 원"])
    nm._column_totals("| a | b |\n|" + " " * 100000 + "-|\n| 1 | 2 |\n| 3 | 4 |\n| 4 | 6 |")
    assert time.time() - t0 < 3


def test_security_review_1228b_won_and_caption_units_per_table():
    """보안 검토(12-28 2차): 표 머리줄·캡션의 단위 선언(「단위: 원」 포함)은 그 표 전체에 건다 — 「원」 을 선언 없음으로 보아 근거 전체
    단위(백만원)로 읽으면 8원 칸이 8백만원이 되었다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["| 구분 | 예산 | 단위: 원 |\n| 특강 | 8 | - |\n", "단위 백만원"]
    assert mask_unsupported("특강 8,000천원", ev, context=True)[1] == ["8,000천"]
    # 표에 바로 붙은 캡션의 「(단위: 천원)」 도 그 표의 단위 — 근거 전체 단위가 둘이라 애매해도 칸 단위가 정해진다
    ev2 = ["<표 3> 산출 내역 (단위: 천원)\n| 구분 | 예산 | 비고 |\n| 특강 | 8 | - |\n", "단위 백만원"]
    assert mask_unsupported("특강 8,000원", ev2, context=True)[1] == []
    assert mask_unsupported("특강 8,000천원", ev2, context=True)[1] == ["8,000천"]
    # 빈 줄로 떨어진 글 줄은 그 표의 캡션이 아니다(보안 검토 12-28 3차) — 근거 전체 단위가 둘이라 애매, 금액으로 읽지 않는다
    ev3 = ["<표 3> 산출 내역 (단위: 천원)\n\n| 구분 | 예산 | 비고 |\n| 특강 | 8 | - |\n", "단위 백만원"]
    assert mask_unsupported("특강 8,000원", ev3, context=True)[1] == ["8,000"]


def test_security_review_1228b_row_name_money_word_still_excludes_counts():
    """보안 검토(12-28 2차): 금액 말이 행 이름에서 온 칸도 행 이름에 사람 수·건수·비율 말이 있으면 금액이 아니다(중립 열 머리 아래)."""
    from zzaimy.verify.numbers import mask_unsupported
    for row in ("예산 집행 건수", "사업비 참여 인원", "사업비 집행률", "예산 비율(%)", "소요 인원(명)"):
        t = f"| 구분 | 1차년도 | 비고 |\n| {row} | 7 | - |\n"
        assert mask_unsupported("사업비 7,000천원", [t, "단위 백만원"], context=True)[1] == ["7,000천"], row
    t = "| 구분 | 1차년도 | 비고 |\n| 사업비 | 7 | - |\n"
    assert mask_unsupported("사업비 7,000천원", [t, "단위 백만원"], context=True)[1] == []


def test_security_review_1228b_total_terms_must_pass_full_gate():
    """보안 검토(12-28 2차): 합계 면제는 더한 항이 모두 본 관문(맥락 대조·작은 수 처리 포함)을 통과할 때만 — 맥락이 다른 「4명」 을 더한
    합계 7명은 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["교원 연수 3명 참여", "직원 4명 배치"]
    assert mask_unsupported("교원 연수 3명, 학생 멘토링 4명으로 합계 7명", ev, context=True)[1] == ["4명", "7명"]
    assert mask_unsupported("교원 연수 3명, 직원 배치 4명으로 합계 7명", ev, context=True)[1] == []


def test_security_review_1228c_total_terms_checked_regardless_of_size():
    """보안 검토(12-28 3차): 합계 면제의 항은 크기와 상관없이 근거 대조·단위 대조를 먼저 지나야 하고, context 가 꺼져 작은 항을 맥락으로
    확인할 수 없으면 그 합계는 면제하지 않는다. 괄호 단위 붙은 작은 금액 항도 근거에 없으면 합계를 받지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["교원 연수 6명 참여", "직원 9명 배치"]
    # context 꺼짐 — 근거 없는 작은 항(8명)·확인할 수 없는 작은 항(9명)으로는 합계를 받지 않는다
    assert "14" in mask_unsupported("연수 6명, 멘토링 8명으로 합계 14명", ev, context=False)[1]
    assert "15" in mask_unsupported("연수 6명, 배치 9명으로 합계 15명", ev, context=False)[1]
    # 괄호 금액 단위가 붙은 작은 항 — 근거 금액은 8백만원뿐, 7(백만원)은 근거가 없다
    ev2 = ["| 구분 | 예산 | 비고 |\n| 특강 | 8 | - |\n| 멘토링 | 20 | - |\n", "단위 백만원"]
    bad = mask_unsupported("특강 8(백만원), 캠프 7(백만원)으로 합계 15(백만원)", ev2, context=True)[1]
    assert "15" in bad, bad
    # 항이 모두 근거에 있으면 큰 합계는 그대로 받는다
    assert mask_unsupported("특강 8,000천원, 멘토링 20,000천원으로 합계 28,000천원", ev2, context=True)[1] == []


def test_security_review_1228c_header_declaration_over_caption_and_ambiguous_layers():
    """보안 검토(12-28 3차): 칸 단위는 머리줄 선언 → 붙은 캡션 → 같은 덩이 선언 순(머리줄이 캡션을 덮음). 같은 층의 선언끼리 다르면 애매 —
    금액으로 읽지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["(단위: 백만원)\n| 구분 | 예산 | 단위: 천원 |\n| 특강 | 8 | - |\n"]
    assert mask_unsupported("특강 8,000원", ev + ["단위 백만원"], context=True)[1] == []           # 머리줄 천원이 캡션 백만원을 덮음
    assert mask_unsupported("특강 8,000천원", ev + ["단위 백만원"], context=True)[1] == ["8,000천"]
    # 머리줄 선언끼리 다름(천원·백만원) — 표 칸 금액 읽기(_bare_cells)는 애매로 보고 넣지 않는다
    from zzaimy.verify import numbers as nm
    ev2 = ["| 구분 단위: 천원 | 예산 | 비고 단위: 백만원 |\n| 특강 | 8 | - |\n", "단위 백만원"]
    assert [c[:3] for c in nm._bare_cells(ev2[0])] == [("8", frozenset({1000, 1000000}), True)]
    assert nm._bare_money(ev2) == frozenset()
    assert mask_unsupported("특강 8,000원", ev2, context=True)[1] == ["8,000"]
    # 붙은 캡션 두 줄의 선언이 다름 — 애매
    ev3 = ["(단위: 천원)\n(단위: 백만원)\n| 구분 | 예산 | 비고 |\n| 특강 | 8 | - |\n", "단위 백만원"]
    assert [c[:3] for c in nm._bare_cells(ev3[0])] == [("8", frozenset({1000, 1000000}), True)]


def test_security_review_1228c_count_row_under_money_word_column():
    """보안 검토(12-28 3차): 열 머리가 금액 말(「집행 실적」「소요」)이어도 금액 단위가 적혀 있지 않으면, 행 이름이 사람 수·건수·비율인
    칸(「참여 인원(명)」)은 금액이 아니다. 열 머리에 「(천원)」 같은 금액 단위가 있으면 예외."""
    from zzaimy.verify.numbers import mask_unsupported
    for head in ("집행 실적", "소요"):
        t = f"| 구분 | {head} | 비고 |\n| 참여 인원(명) | 7 | - |\n"
        assert mask_unsupported("사업비 7,000천원", [t, "단위 백만원"], context=True)[1] == ["7,000천"], head
        t = f"| 구분 | {head} | 비고 |\n| 운영비 | 7 | - |\n"
        assert mask_unsupported("운영비 7,000천원", [t, "단위 백만원"], context=True)[1] == [], head
    t = "| 구분 | 소요예산(백만원) | 비고 |\n| 참여 인원(명) | 7 | - |\n"
    assert mask_unsupported("사업비 7,000천원", [t], context=True)[1] == []


_EV_1228_29 = ["산업체 DB 등록기업 15개사('26) → 30개사('27) → 40개사('28) → 45개사('29) → 50개사('30)",
               "교육인프라: 특화공간·기자재·AI 플랫폼·실습운영", "메모: 채용직결 매칭, 멘토링, 취업역량, 정주 관리, 교원 연수, 기업 협력", "단위 백만원"]


def test_list_count_matches_items_listed_right_before():
    """「A, B, C, D의 4대축으로」「…의 4단계체계로」 — 바로 앞에 나열한 항목 수를 센 개수가 가려졌다(12-28 v4 1228 요청 26·29
    「데이터 기반 실습운영의 [확인 필요]」). 나열 항목 수가 정확히 N 일 때만 받고, 다르면 그대로 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = _EV_1228_29
    t = ("3) 추진방향은 분야별 특화공간 구축, 산업 동기 기자재 확충, AI 교육플랫폼 구축, 데이터 기반 실습운영의 4대축으로, "
         "특성화분야 집중도 달성에 기여함")
    assert mask_unsupported(t, ev, context=True)[1] == []
    t2 = ("(1) 목적: 산업체 DB 기반 채용직결 매칭, 기업 밀착 멘토링, 취업역량 집중 강화, 유지·취업성과 및 대구·경북 정주 관리의 "
          "4단계체계로 특성화학과 학생의 기업 연계 취업을 지원함")
    assert mask_unsupported(t2, ev, context=True)[1] == []
    assert mask_unsupported("교원 연수, 학생 멘토링 및 기업 협력의 3대영역을 운영함", ev, context=True)[1] == []
    # 나열 수와 다르면 가린다
    assert mask_unsupported(t.replace("4대축", "5대축"), ev, context=True)[1] == ["5대축"]
    assert mask_unsupported(t2.replace("4단계체계", "6단계체계"), ev, context=True)[1] == ["6단계체계"]
    # 나열이 없으면 가린다
    assert mask_unsupported("본교는 4대축으로 운영함", ev, context=True)[1] == ["4대축"]
    # 기간(개월)은 나열 개수가 아니다
    assert mask_unsupported("교원 연수, 학생 멘토링, 기업 협력을 7개월간 운영함", ev, context=True)[1] != []
    # 대상 수(개사)는 나열 개수로 받지 않는다 — 「기계, 전기, 화학, 반도체 분야의 4개사」 의 4 는 기업 수다
    assert mask_unsupported("기계, 전기, 화학, 반도체 분야의 4개사와 협약함", ev, context=True)[1] == ["4개사"]


def test_arrow_chain_first_to_last_change():
    """「15개사('26) → … → 50개사('30)로 5개년 간 35개사 증가함」 — 화살표 사슬 처음·끝의 차이(배수)가 가려졌다(12-28 v4 1228 요청 29).
    사슬 값이 모두 근거에 있고 단위가 같을 때만, 차이는 꼭 같게, 배수는 보인 자릿수 반올림까지. 틀린 값·근거 없는 사슬은 그대로 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = _EV_1228_29
    chain = "①산업체 DB 등록기업 수: 15개사('26) → 30개사('27) → 40개사('28) → 45개사('29) → 50개사('30)로 5개년 간 "
    assert mask_unsupported(chain + "35개사 증가함", ev, context=True)[1] == []
    assert mask_unsupported(chain + "3.3배 증가함", ev, context=True)[1] == []
    assert mask_unsupported(chain + "36개사 증가함", ev, context=True)[1] == ["36"]
    assert mask_unsupported(chain + "3.5배 증가함", ev, context=True)[1] == ["3.5배"]
    assert mask_unsupported(chain + "35명 증가함", ev, context=True)[1] == ["35"]            # 단위가 다르다
    # 사슬 값 41 이 근거에 없으면 처음→끝 차이를 받지 않는다(셈 말 「증가」 가 없는 꼴로 — 말로 적은 셈 규칙과 따로 본다)
    ok_ = "①등록기업 수: 15개사('26) → 30개사('27) → 40개사('28) → 50개사('30)로 35개사 확대"
    assert mask_unsupported(ok_, ev, context=True)[1] == []
    bad = "①등록기업 수: 15개사('26) → 30개사('27) → 41개사('28) → 50개사('30)로 35개사 확대"
    assert mask_unsupported(bad, ev, context=True)[1] == ["41", "35"]


def test_worded_arith_same_counter_only():
    """말로 적은 셈은 같은 셈 단위끼리(맨숫자는 어느 쪽과도) — 「15개사에서 30개사로 15명 증가」 처럼 단위가 바뀐 결과는 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["재학생 2,161명", "신설 50명", "기업 15개사 30개사"]
    assert mask_unsupported("재학생 2,161명에 신설 50명을 더한 2,211로 증가함", ev, context=True)[1] == []
    assert mask_unsupported("재학생 2,161명에 신설 50명을 더한 2,211명으로 증가함", ev, context=True)[1] == []
    assert mask_unsupported("15개사에서 30개사로 15개사 증가함", ev, context=True)[1] == []
    assert "2,211" in mask_unsupported("2,161명에서 50개사를 더해 2,211명 증가", ev, context=True)[1]


def test_security_review_1228d_ambiguous_cells_keep_candidate_readings():
    """보안 검토(12-28 4차) 1: 칸 단위 후보가 여럿인 애매한 칸은 금액으로 받지 않지만, 단위 틀림 대조에는 후보 모두로 읽은 값을 남긴다 —
    어느 후보와도 다른 단위로 쓴 금액(「8억원」)은 가린다. 애매한 칸이 다른 표의 확정된 읽기를 지우지도 않는다."""
    from zzaimy.verify import numbers as nm
    from zzaimy.verify.numbers import mask_unsupported
    amb = "| 구분 단위: 천원 | 예산 | 비고 단위: 백만원 |\n| 특강 | 8 | - |\n"
    ev = [amb, "단위 백만원"]
    assert nm._bare_units_map(ev)["8"][1] == {"8000", "8000000"}
    assert mask_unsupported("특강 8억원", ev, context=True)[1] == ["8억"]
    assert mask_unsupported("특강 8백만원", ev, context=True)[1] == ["8백만"]   # 칸 단위가 애매하면 큰 단위 금액의 근거가 아니다(보안 검토 32)
    # 다른 표의 확정된 읽기(백만원)는 애매한 칸 때문에 지워지지 않는다
    ev2 = [amb, "<표 2> 내역 (단위: 백만원)\n| 구분 | 예산 | 비고 |\n| 캠프 | 8 | - |\n"]
    assert "8000000" in nm._bare_units_map(ev2)["8"][1]
    assert mask_unsupported("캠프 8억원", ev2, context=True)[1] == ["8억"]


def test_security_review_1228d_row_name_first_cell_and_word_end():
    """보안 검토(12-28 4차) 2: 행 이름 거르기는 줄의 첫 이름 칸만(비고 열 「참여율 제고」 는 보지 않음), 「률·율」 은 낱말 끝에서만
    (「효율화 사업비」 는 금액 행). 금액에서 뺀 칸도 단위가 정해졌으면 단위 틀림 대조에 남는다 — 사람 수 칸 12 를 「12백만원」 으로 못 쓴다."""
    from zzaimy.verify.numbers import mask_unsupported
    for row, note in (("운영비", "참여율 제고"), ("효율화 사업비", "-")):
        t = f"| 구분 | 예산 | 비고 |\n| {row} | 7 | {note} |\n"
        assert mask_unsupported("운영비 7,000천원", [t, "단위 백만원"], context=True)[1] == [], row
    t = "| 구분 | 예산 | 비고 |\n| 사업비 집행률 | 7 | - |\n"
    assert mask_unsupported("사업비 7,000천원", [t, "단위 백만원"], context=True)[1] == ["7,000천"]
    people = "(단위: 천원)\n| 구분 | 인원(명) | 비고 |\n| 특강 | 12 | - |\n"
    assert mask_unsupported("특강 12백만원", [people], context=True)[1] == ["12백만"]
    assert mask_unsupported("특강 12,000원", [people], context=True)[1] == ["12,000"]   # 사람 수 칸은 근거 금액이 아니다
    assert mask_unsupported("특강 참여 12명", [people], context=True)[1] == []


def test_security_review_1228d_scaled_values_use_cell_verdict():
    """보안 검토(12-28 4차) 3: 근거 금액 값(scaled_values)도 _bare_cells 의 칸 판정을 쓴다 — 애매하거나 금액이 아닌 칸은 같은 덩이의
    가장 가까운 선언(_decl_at)으로 금액이 되지 않는다(지난 한계 「8,000천원 이 그 길로 통과」). 정해진 칸 단위는 그대로 쓴다."""
    from zzaimy.verify import numbers as nm
    from zzaimy.verify.numbers import mask_unsupported
    amb = "(단위: 천원)\n(단위: 백만원)\n| 구분 | 예산 | 비고 |\n| 특강 | 8 | - |\n"
    assert "8000000" not in nm.scaled_values(amb) and "8000" not in nm.scaled_values(amb)
    assert mask_unsupported("특강 8,000천원", [amb], context=True)[1] == ["8,000천"]
    assert mask_unsupported("특강 8억원", [amb], context=True)[1] == ["8억"]
    same_block = "(단위: 백만원)\n| 구분 | 인원(명) | 예산(천원) |\n| 특강 | 12 | 8,000 |\n"
    sv = nm.scaled_values(same_block)
    assert "8000000" in sv and "12000000" not in sv                         # 열 머리 천원은 그대로, 인원 칸은 금액 아님
    assert mask_unsupported("특강 8,000천원", [same_block], context=True)[1] == []
    assert mask_unsupported("특강 12억원", [same_block], context=True)[1] == ["12억"]          # 인원 칸 12 의 어느 단위 읽기와도 다름


def test_huge_digit_run_is_masked_not_crashing():
    """아주 긴 숫자 덩이는 관문을 멈추지 않고 가린다(int 자릿수 한도 ValueError, 12-28 보안 점검)."""
    from zzaimy.verify.numbers import mask_unsupported
    out, bad = mask_unsupported("기간은 " + "9" * 20000 + "개월이다.", ["기간은 3개월"], context=True)
    assert "9" * 31 not in out and bad and "○○" in out


def test_security_review_1228e_list_count_allowlist_and_evidence_items():
    """보안 검토(12-28 5차) 1: 나열 개수는 숫자 사이 쉼표(1,234)를 나열로 세지 않고, 개수 말은 구조 명사 허용 목록(축·영역·전략·단계·
    가지·종…)만, 나열 항목마다 내용 낱말이 근거에 있을 때만 받는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["메모: 특화공간, 기자재, 플랫폼, 실습운영"]
    ok = "특화공간 구축, 기자재 확충, 플랫폼 구축, 실습운영의 4대축으로 추진함"
    assert mask_unsupported(ok, ev, context=True)[1] == []
    # 숫자 사이 쉼표 — 「1,234」 를 두 항목으로 세면 3 이 된다
    assert "3대축" in mask_unsupported("특화공간 1,234, 기자재의 3대축으로 추진함", ev, context=True)[1]
    # 허용 목록 밖 개수 말(「4대학」「4개사」「4개월」)은 나열 개수로 받지 않는다
    for w in ("4대학", "4개사", "4개월"):
        assert mask_unsupported(f"특화공간 구축, 기자재 확충, 플랫폼 구축, 실습운영의 {w}과 협력함", ev, context=True)[1] != [], w
    # 근거에 낱말이 없는 항목이 섞이면 받지 않는다
    bad = "우주항공 거점, 기자재 확충, 플랫폼 구축, 실습운영의 4대축으로 추진함"
    assert mask_unsupported(bad, ev, context=True)[1] == ["4대축"]


def test_security_review_1228e_arrow_chain_values_pass_full_gate():
    """보안 검토(12-28 5차) 2: 화살표 사슬 값은 소수까지 한 값으로 보고, 값마다 본 관문(근거·단위·맥락 대조)을 지나야 한다.
    금액 단위 사슬은 값마다 근거 금액이 있어야 하고, 배수 사슬은 받지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["등록기업 15개사 30개사 50개사", "집중도 23.7%에서 27.8%로", "사업비 100백만원, 200백만원", "참여 인원 15명 50명"]
    assert mask_unsupported("등록기업 15개사 → 30개사 → 50개사로 35개사 확대", ev, context=True)[1] == []
    # 소수 사슬 — 23.7 의 「.7」 을 떼어 23 으로 대조·셈하지 않는다
    assert mask_unsupported("집중도 23.7% → 27.8%로 4.1% 높임", ev, context=True)[1] == []
    assert mask_unsupported("집중도 23.9% → 27.8%로 3.9% 높임", ev, context=True)[1] == ["23.9", "3.9"]
    # 맥락이 다른 값(근거의 15·50 은 명)으로 만든 개사 사슬 — 사슬 값이 맥락 대조에 걸리면 차이도 받지 않는다
    bad = mask_unsupported("협약기업 15개사 → 50개사로 35개사 확대", ["참여 인원 15명 50명"], context=True)[1]
    assert "35개사" in bad or "35" in bad, bad
    # 금액 사슬 — 근거 금액이 있는 값끼리만
    assert mask_unsupported("사업비 100백만원 → 200백만원으로 100백만원 증액", ev, context=True)[1] == []
    ev2 = ev + ["참여 350명"]
    from zzaimy.verify import numbers as nm
    line = "사업비 200백만원 → 350백만원으로 150백만원 확대"
    assert nm._arrow_change_spans(line, lambda mm: True, {"200000000", "350000000"}) != []
    assert nm._arrow_change_spans(line, lambda mm: True, {"200000000"}) == []           # 350 은 금액 근거가 없다
    assert mask_unsupported("사업비 100백만원 → 200백만원으로 100백만원 확대", ev2, context=True)[1] == []
    # 배수 사슬은 받지 않는다
    assert nm._arrow_change_spans("배율 1.5배 → 3배로 1.5배 확대", lambda mm: True, set()) == []
    # 사슬 값 하나라도 본 관문에 걸리면 받지 않는다
    seen = []
    assert nm._arrow_change_spans("15개사 → 30개사 → 50개사로 35개사 확대",
                                  lambda mm: seen.append(mm.group(1)) or mm.group(1) != "30", set()) == []
    assert seen[:2] == ["15", "30"]


def test_security_review_1228e_huge_number_in_evidence():
    """보안 검토(12-28 5차) 6: 근거에 아주 긴 숫자 덩이(2만 자리)가 들어도 관문이 멈추지 않고, 그 덩이는 근거 값이 되지 않는다."""
    import time
    from zzaimy.verify import numbers as nm
    huge = "9" * 20000
    ev = ["사업비 " + huge + "원, 참여 12명", "| 구분 | 예산 |\n| 특강 | " + huge + " |\n", nm.given("요청 " + huge)]
    t0 = time.time()
    assert nm.mask_unsupported("참여 12명", ev, context=True)[1] == []
    assert nm.mask_unsupported("참여 12명", ev, context=False)[1] == []
    assert nm.verify_numbers("참여 12명", ev).ok
    assert not nm.verify_numbers("값 " + huge, ev).ok
    assert nm.flag_unsupported("참여 12명", ev)[1] == []
    assert isinstance(nm.scaled_values(ev[0]), set) and isinstance(nm.canonical_values(ev[0]), set)
    nm.scale_slips(["12,000천"], ev)
    nm.unsupported_dates("3월 2일", ev)
    nm._bare_money(ev)
    assert len(nm._fmt(__import__("decimal").Decimal(huge))) == 20000
    assert time.time() - t0 < 10


def test_security_review_1228e_row_names_left_of_first_number():
    """보안 검토(12-28 5차) 3: 행 이름은 첫 수 칸 왼쪽의 글 칸 전부(여러 층 이름), 그 칸들 모두에 사람 수·비율 말 거르기 — 뒤쪽 비고 열은 빼고.
    「…수」 는 「우수·교수」 같은 낱말에 걸리지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    t = "| 구분 | 세부 | 1차년도 | 비고 |\n| 사업비 | 참여 인원 | 7 | - |\n"
    assert mask_unsupported("사업비 7,000천원", [t, "단위 백만원"], context=True)[1] == ["7,000천"]
    t = "| 구분 | 예산 | 비고 |\n| 운영비 | 7 | 참여율 제고 |\n"
    assert mask_unsupported("운영비 7,000천원", [t, "단위 백만원"], context=True)[1] == []
    t = "| 구분 | 세부 | 예산 |\n| 5. 우수 교원 확보 | 교수 역량 강화 | 29 |\n"
    assert mask_unsupported("교수 역량 강화 29,000천원", [t, "단위 백만원"], context=True)[1] == []
    t = "| 구분 | 세부 | 예산 |\n| 교원 | 참여 학생수 | 29 |\n"
    assert mask_unsupported("29,000천원", [t, "단위 백만원"], context=True)[1] == ["29,000천"]


def test_security_review_1228e_every_number_cell_judged():
    """보안 검토(12-28 5차) 4: 소수·쉼표 든 연도꼴 값까지 표 수 칸은 모두 _bare_cells 가 판정하고(쉼표 없는 연도꼴만 연도), 판정 없는 표 칸
    (글 섞인 칸)은 덩이 선언으로 금액이 되지 않는다."""
    from zzaimy.verify import numbers as nm
    sv = nm.scaled_values("(단위: 천원)\n| 구분 | 인원(명) | 비율(%) |\n| 특강 | 2,026 | 0.6 |\n")
    assert "2026000" not in sv and "600" not in sv
    assert "500000" in nm.scaled_values("| 구분 | 예산(백만원) |\n| 특강 | 0.5 |\n")
    assert "7000000" not in nm.scaled_values("(단위: 백만원)\n| 구분 | 내용 |\n| 특강 | 약 7 |\n")
    assert "7000000" in nm.scaled_values("(단위: 백만원)\n| 구분 | 예산 |\n| 특강 | 7 |\n")
    assert "7000000" in nm.scaled_values("단위 백만원 사업비 7 을 쓴다")                    # 표 밖 문단 선언은 그대로


def test_security_review_1228e_non_money_cells_only_signal():
    """보안 검토(12-28 5차) 5: 단위 대조에서 금액 칸 읽기(확정·애매 후보)만 불일치를 푼다. 금액 아닌 칸(사람 수)은 그 수를 금액으로 쓰면
    틀림이라는 신호로만 — 사람 수 칸 12 에 캡션 단위(백만원)를 붙여 「12백만원」 으로 쓰면 가린다."""
    from zzaimy.verify import numbers as nm
    from zzaimy.verify.numbers import mask_unsupported
    people = "(단위: 백만원)\n| 구분 | 인원(명) | 비고 |\n| 특강 | 12 | - |\n"
    assert nm._bare_units_map([people])["12"] == [False, set(), False, True]
    assert mask_unsupported("특강 12백만원", [people], context=True)[1] == ["12백만"]
    assert mask_unsupported("특강 12명", [people], context=True)[1] == []
    # 같은 수의 금액 칸이 따로 있으면 그 칸의 읽기로 푼다
    both = people + "\n<표 2> 내역 (단위: 백만원)\n| 구분 | 예산 | 비고 |\n| 캠프 | 12 | - |\n"
    assert mask_unsupported("캠프 12백만원", [both], context=True)[1] == []


_EV_1229_13 = [
    "| 연차 | 구분 | 학과 수 | 정원 | 비율 |\n"
    "| 3차년도 | 특성화 / 분야 | 7개 학과(21.9%) | 627명 | 30.3% |\n"
    "| 〃 | 비특성화 / 분야 | 25개 학과(78.1%) | 1,443명 | 69.7% |\n"
    "| 〃 | 대학 전체 | 32개 학과(100.0%) | 2,070명 | 100% |\n",
    "▪ 특성화분야 정원은 576명(26.7%)에서 627명(30.3%)으로 51명 증가, 비특성화분야는 1,585명에서 1,443명으로 142명 감소",
]


def test_value_from_opposite_label_is_masked():
    """수는 자료에 있지만 반대 뜻 라벨(비특성화)의 값을 접두 없는 낱말(특성화)의 값으로 쓴 경우 — 12-28 v4 1229 요청 13
    「6개 특성화 학과는 … 정원 1,443명」. 1,443명은 자료에서 비특성화 행의 값이다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = _EV_1229_13
    t = "6개 특성화 학과는 전체 32개 학과 중 18.8%이나, 정원 1,443명(전체 2,070명의 69.7%)에 해당함"
    assert "1,443" in mask_unsupported(t, ev, context=True)[1]
    # 표 행으로 써도
    assert mask_unsupported("| 구분 | 정원 | 비율 |\n| 특성화 분야 | 1,443명 | 69.7% |", ev, context=True)[1] == ["1,443", "69.7"]
    # 바르게 쓰면 통과
    assert mask_unsupported("비특성화 분야는 25개 학과, 정원 1,443명(69.7%)임", ev, context=True)[1] == []
    assert mask_unsupported("| 구분 | 정원 | 비율 |\n| 비특성화 분야 | 1,443명 | 69.7% |", ev, context=True)[1] == []
    assert mask_unsupported("특성화 분야 정원은 627명(30.3%)으로 늘어남", ev, context=True)[1] == []
    # 반대로(자료는 접두 없음, 본문은 「비…」)
    assert "30.3" in mask_unsupported("비특성화 분야 비율은 30.3%로 늘어남", ev, context=True)[1]


def test_value_from_opposite_label_full_time_staff():
    """비전임 ↔ 전임 — 같은 꼴. 한 문장에 둘 다 있으면 각 수 바로 앞(같은 단위 앞 수 뒤)의 라벨로 본다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["| 구분 | 인원 |\n| 전임교원 | 12명 |\n| 비전임교원 | 30명 |\n"]
    assert mask_unsupported("전임교원 12명, 비전임교원 30명을 배치함", ev, context=True)[1] == []
    assert mask_unsupported("전임교원 30명을 배치함", ev, context=True)[1] == ["30"]
    assert mask_unsupported("비전임교원 12명을 배치함", ev, context=True)[1] == ["12"]
    assert mask_unsupported("비전임교원 12명, 전임교원 30명을 배치함", ev, context=True)[1] == ["12", "30"]


def test_opposite_label_rule_false_positive_guards():
    """접두처럼 보이는 낱말(비율·비용)은 접두가 아니고, 같은 수가 두 라벨 모두에 있으면 통과, % 값과 셈 값은 다른 값."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = _EV_1229_13 + ["비율 69.7%, 운영 비용 1,443천원"]
    assert mask_unsupported("특성화 분야 비율 69.7%", ["특성화 분야 비율 69.7%"], context=True)[1] == []
    assert mask_unsupported("운영 비용 1,443천원", ["운영 비용 1,443천원"], context=True)[1] == []
    assert mask_unsupported("비율 69.7%, 비용 1,443", ev, context=True)[1] == []
    both = ["| 구분 | 인원 |\n| 전임교원 | 30명 |\n| 비전임교원 | 30명 |\n"]
    assert mask_unsupported("전임교원 30명", both, context=True)[1] == []
    assert mask_unsupported("비전임교원 30명", both, context=True)[1] == []
    # % 값(99.0%)은 자료의 다른 라벨 셈 값(비특성화 99명)과 같은 값으로 보지 않는다
    ev2 = ["| 구분 | 인원 |\n| 비특성화 분야 | 99명 |\n", "특성화 분야 충원율 99.0%"]
    assert mask_unsupported("특성화 분야 충원율 99.0%", ev2, context=True)[1] == []


_EV_1229_18 = ["프로그램 2 예산: 재학생 지원 9백만원, 교원 지원 10백만원, 이행점검 비예산", "1차년도 8백만원, 2~5차년도 각 11백만원, 5개년 52백만원",
               "1차년도 1백만원, 2차년도 4백만원, 5백만원", "참고: 협력기관 24개, 24백만원 별도"]


def test_sum_in_parentheses_must_add_up():
    """「24백만원(재학생 지원 9백만원 + 교원 지원 10백만원 + 이행점검 비예산)」 — 괄호 식의 합(19)과 다른 합계는 근거에 같은 수가 있어도
    가린다(12-28 v4 1229 요청 18). 맞게 쓴 꼴(단위 환산·「각」 곱셈)은 그대로 통과."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = _EV_1229_18
    t = ("(5) 1단계 예산: 24백만원(재학생 지원 9백만원 + 교원 지원 10백만원 + 이행점검 비예산), "
         "5개년 총 52백만원(1차년도 8백만원, 2~5차년도 각 11백만원)")
    assert mask_unsupported(t, ev, context=True)[1] == ["24백만"]
    assert mask_unsupported(t.replace("24백만원", "19백만원"), ev + ["1단계 19백만원"], context=True)[1] == []
    assert mask_unsupported("5백만원(1차년도 1백만원 + 2차년도 4,000천원)", ev, context=True)[1] == []
    assert mask_unsupported("6백만원(1차년도 1백만원 + 2차년도 4,000천원)", ev + ["6백만원"], context=True)[1] == ["6백만"]
    assert mask_unsupported("5개년 총 52백만원(1차년도 8백만원, 2~5차년도 각 11백만원)", ev, context=True)[1] == []
    assert mask_unsupported("5개년 총 53백만원(1차년도 8백만원, 2~5차년도 각 11백만원)", ev + ["53백만원"], context=True)[1] == ["53백만"]


def test_sum_in_parentheses_percent_and_ambiguous_cases():
    """백분율 합(100%)은 보인 자릿수 반올림까지 허용. 애매한 꼴(쉼표만·「각」 인데 셀 수 없음·갈래가 다른 항·이어 적은 금액)은 판단하지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["비율 30%, 70%, 60%, 33.3%, 100%", "교원 10명 학생 20명 30명 31명", "예산 20백만원 60백만원 1억 2천만원 8천만원 4천만원 52백만원 8백만원 11백만원"]
    assert mask_unsupported("100%(30% + 70%)", ev, context=True)[1] == []
    assert mask_unsupported("100%(33.3% + 33.3% + 33.3%)", ev, context=True)[1] == []
    assert mask_unsupported("100%(30% + 60%)", ev, context=True)[1] == ["100"]
    assert mask_unsupported("30명(교원 10명 + 학생 20명)", ev, context=True)[1] == []
    assert mask_unsupported("31명(교원 10명 + 학생 20명)", ev, context=True)[1] == ["31"]
    assert "31" in mask_unsupported("합계 31명 = 10명 + 20명", ev, context=True)[1]
    # 애매하면 통과
    assert mask_unsupported("30명(교원 10명 + 예산 20백만원)", ev, context=True)[1] == []          # 갈래가 다르다
    assert mask_unsupported("52백만원(1차년도 8백만원, 2~5차년도 각 11백만원)", ev, context=True)[1] == []   # 총·합계 없는 쉼표 나열
    assert mask_unsupported("총 60백만원(각 20백만원)", ev, context=True)[1] == []                   # 몇 개인지 셀 수 없다
    assert mask_unsupported("1억 2천만원(8천만원 + 4천만원)", ev, context=True)[1] == []             # 이어 적은 금액


_EV_1229_20 = ["<표> 계열별 교육역량 현황\n| 계열 구분 | 교원 수 | 교원 수 | 취업률(%) | 운영 교육과정 수 |\n"
               "| 계열 구분 | 전임교원(명) | 비전임교원(명) | 취업률(%) | 운영 교육과정 수 |\n"
               "| 공학·ICT계열 | 54명 | 119명 | 76.4% | 57(5.7) |\n| 보건·의료계열 | 51명 | 90명 | 72.6% | 4(1) |\n",
               "학생 상담: 학생 200명, 재학생 2,161명", "특성화학과 중도탈락률 p.119"]


def test_value_from_other_label_is_masked():
    """수는 자료에 있지만 자료에서 그 수가 딸린 라벨(비전임교원)과 본문 라벨(학생)이 다른 것을 가리키는 경우 — 12-28 v4 1229 요청 20
    「공학·ICT계열 취업률 76.4%(교원 54명, 학생 119명)」. 119 는 비전임교원 열의 값이다. 쪽 번호 「p.119」 처럼 단위가 다른 자리는 판단에서 뺀다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = _EV_1229_20
    t = "공학·ICT계열 취업률 76.4%(교원 54명, 학생 119명)로 4개 계열 중 최고"
    assert mask_unsupported(t, ev, context=True)[1] == ["119"]
    assert mask_unsupported(t.replace("학생 119명", "비전임교원 119명"), ev, context=True)[1] == []


def test_other_label_rule_false_positive_guards():
    """줄임(전임교원 → 교원)·포함(재학생 → 학생)·수 뒤에 적은 이름(「119명 비전임」)·같은 수가 본문 라벨에도 딸린 경우·행 머리만 있는 표는 통과.
    자료에 같은 단위로 세는 이름으로 나오지 않는 말(「강사」)도 판단하지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = _EV_1229_20
    assert mask_unsupported("공학·ICT계열 교원 54명", ev, context=True)[1] == []
    assert mask_unsupported("공학·ICT 54명 전임/119명 비전임, 취업률 76.4%", ev, context=True)[1] == []
    assert mask_unsupported("공학·ICT계열 강사 119명", ev, context=True)[1] == []
    assert mask_unsupported("학생 2,161명", ["| 구분 | 재학생(명) |\n| 전체 | 2,161 |\n", "학생 200명"], context=True)[1] == []
    both = ev + ["상담 참여 학생 119명"]
    assert mask_unsupported("공학·ICT계열 학생 119명", both, context=True)[1] == []
    rows = ["| 비전임교원 | 119명 |\n| 전임교원 | 54명 |\n", "학생 200명"]
    assert mask_unsupported("비전임교원 119명, 전임교원 54명", rows, context=True)[1] == []
    assert mask_unsupported("학생 119명", rows, context=True)[1] == ["119"]


def test_security_review_9_sum_exemption_is_narrow():
    """12-28 보안 검토 9 — 괄호 합계 식의 면제를 좁힌다.
    (1) 항 쪽 반올림 폭으로만 맞는 합계는 면제하지 않는다(합계 자신의 자릿수 폭 안일 때만), 틀림 판정 폭은 그대로.
    (2) 「각 N × 기간 범위」 로 맞춘 합계는 그 범위가 자료에도 있을 때만 면제.
    (3) 금액·%·셈 단위가 붙은 수를 이름표처럼 건너뛰었거나 못 읽는 숫자가 남은 항이 있으면 식 전체를 판단하지 않는다."""
    from zzaimy.verify import numbers as n
    from zzaimy.verify.numbers import mask_unsupported
    # (1) 9.4 는 5+4=9 와 항 반올림 폭(0.5)으로만 맞는다 — 면제 없이 근거 대조로 가서 가려진다
    assert n._sum_checks("합계 9.4백만원(5백만원 + 4백만원)")[0] == []
    assert n._sum_checks("합계 9.4백만원(5백만원 + 4백만원)")[1] == {}
    assert mask_unsupported("합계 9.4백만원(5백만원 + 4백만원)", ["가 5백만원, 나 4백만원"], context=True)[1] == ["9.4백만"]
    assert n._sum_checks("합계 9백만원(5백만원 + 4백만원)")[0] != []
    # (2) 자료에 없는 기간(2~5차년도)을 지어 곱한 합 — 면제 없음. 자료에 그 범위가 있으면 면제
    t = "5개년 총 52백만원(1차년도 8백만원, 2~5차년도 각 11백만원)"
    assert mask_unsupported(t, ["1차년도 8백만원, 연차별 11백만원"], context=True)[1] == ["52백만"]
    assert mask_unsupported(t, ["1차년도 8백만원, 2∼5차년도 각 11백만원"], context=True)[1] == []
    # (3) 「~3백만원」 은 이름표가 아니라 금액 — 0 으로 세지 않는다. 연도 이름표(「'26년」)·수 없는 항(「비예산」)은 그대로
    assert n._sum_checks("총 12백만원(7백만원 + 5백만원 + 기타 ~3백만원)") == ([], {})
    assert n._sum_checks("총 12백만원('26년 7백만원 + '27년 5백만원)")[0] != []
    assert n._sum_checks("총 12백만원(7백만원 + 5백만원 + 이행점검 비예산)")[0] != []


def test_security_review_9_other_label_unit_first():
    """12-28 보안 검토 9 — 다른 이름 라벨 규칙에서 단위가 다른 자리(「학생 상담 119건」)의 라벨 겹침이 판정을 무력화하지 않는다.
    같은 단위 자리 중 라벨을 못 읽은 것이 있으면 여전히 통과."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = _EV_1229_20 + ["학생 상담 119건 운영"]
    t = "공학·ICT계열 취업률 76.4%(교원 54명, 학생 119명)로 4개 계열 중 최고"
    assert mask_unsupported(t, ev, context=True)[1] == ["119"]
    assert mask_unsupported(t, _EV_1229_20 + ["| 119명 |"], context=True)[1] == []
    # 단위를 못 읽은 자리(펼친 표 「취업대상자 수(명) ; 600」)의 빈 라벨은 여전히 애매 — 통과(ep_1018 실제 본문)
    ev2 = ["체험캠프 참여 600명, 학생 200명", "‖ 특성화학과 취업대상자 수(명) ; 600 ; 620⟧", "취업대상자 200명, 취업자 444명"]
    assert mask_unsupported("'26 취업자 444명/취업대상자 600명", ev2, context=True)[1] == []


def test_security_review_10_sum_label_boundary_and_range_match():
    """12-28 보안 검토 10 — 괄호 합계 식.
    (1) 「3차량비」「5일반관리비」 의 3·5 는 이름표 번호가 아니다(이름표 뒤 경계). 크기 단위·금액·% 가 붙은 수를 이름표로 건너뛰면 못 읽는 항.
    (2) 「각 N × 기간 범위」 면제는 범위를 숫자 경계로 찾고, 범위와 N 이 근거의 같은 줄(표 행)에 함께 있을 때만."""
    from zzaimy.verify import numbers as n
    from zzaimy.verify.numbers import mask_unsupported
    assert n._sum_checks("총 12백만원(7백만원 + 5백만원 + 3차량비)")[0] == []
    assert n._sum_checks("총 12백만원(7백만원 + 5백만원 + 5일반관리비)")[0] == []
    assert n._sum_checks("총 12백만원(7백만원 + 5백만원 + 참가 3만 일)") == ([], {})
    assert n._sum_checks("총 12백만원(1차년도 7백만원 + 2차년도 5백만원)")[0] != []
    assert n._sum_checks("총 12백만원(1차년도에 7백만원 + '27년 5백만원)")[0] != []
    t = "5개년 총 52백만원(1차년도 8백만원, 2~5차년도 각 11백만원)"
    assert mask_unsupported(t, ["1차년도 8백만원, 12~5차년도 11백만원"], context=True)[1] == ["52백만"]
    assert mask_unsupported(t, ["1차년도 8백만원, 2~50차년도 11백만원"], context=True)[1] == ["52백만"]
    assert mask_unsupported(t, ["1차년도 8백만원, 2~5차년도 운영", "연 11백만원"], context=True)[1] == ["52백만"]
    assert mask_unsupported(t, ["1차년도 8백만원", "| 2 ~ 5차년도 | 각 11백만원 |"], context=True)[1] == []


_EV_1229_24 = ["표12\n\n1단계 세부 추진계획 | 1단계 세부 추진계획 | 1단계 세부 추진계획 | 1단계 세부 추진계획 | 1단계 세부 추진계획\n"
               "세부프로그램명 | 추진체계 및 일정 | 추진체계 및 일정 | 추진 내용 및 방법 | 소요예산 / (천원)\n"
               "세부프로그램명 | 항목 | 세부내용 | 추진 내용 및 방법 | 소요예산 / (천원)\n"
               "교원 신기술 연수·산업체 현장연수 | 주관부서 | ·교수학습지원센터 | 10,000\n"
               "교원 신기술 연수·산업체 현장연수 | 추진일정 | ·2026.10.~2028.02. | 10,000\n"
               "특성화 교원 현장직무· / AI 역량강화 특강 | 주관부서 | ·교수학습지원센터 | 65,000\n"
               "특성화 교원 현장직무· / AI 역량강화 특강 | 추진일정 | ·2026.10.~2028.02. | 65,000\n"]


# 같은 표에 폭이 꽉 찬 자료 행(「추진 내용 및 방법」 열에 글)이 하나 있는 꼴 — 그 열이 글 열임이 보인다
_EV_1229_24_FULL = [_EV_1229_24[0] + "교원 연수 성과 점검 | 주관부서 | ·교수학습지원센터 | 참여 교원 결과 보고 | 5,000\n"]


def test_short_row_value_reads_right_aligned_head():
    """플랫폼 반입 글은 표를 빈 칸 없이 그려 행이 머리줄보다 짧고 끝 값이 앞 열로 당겨진다 — 65,000 이 「소요예산 (천원)」 이 아니라
    「추진 내용 및 방법」 열로 읽혀 「65,000천원」 이 근거 없는 수치로 가려졌다(12-28 v4 1229 요청 24). 짧은 행의 끝 수 칸은 같은 표의
    폭이 꽉 찬 행이 그 열에 글을 담을 때만(글 열인 근거) 오른쪽으로 민 열 머리로 읽는다(12-28 보안 검토 11). 그 근거가 없으면 애매 —
    금액으로 읽지 않는다(실제 표12 는 꽉 찬 자료 행이 없어 이 꼴)."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = _EV_1229_24_FULL
    assert mask_unsupported("특성화 교원 현장직무·AI 역량강화 특강: 주관 교수학습지원센터, 65,000천원", ev, context=True)[1] == []
    assert mask_unsupported("교원 신기술 연수·산업체 현장연수 10백만원", ev, context=True)[1] == []
    assert mask_unsupported("1단계 예산 75,000천원(10,000천원 + 65,000천원)", ev, context=True)[1] == []
    assert mask_unsupported("1단계 예산은 75백만원(교원 신기술 연수 10백만원 + AI 역량강화 특강 65백만원)임", ev, context=True)[1] == []
    assert mask_unsupported("AI 역량강화 특강 65,000백만원", ev, context=True)[1] == ["65,000백만"]      # 천 배 부풀림은 그대로 막힘
    assert mask_unsupported("1단계 예산 80백만원(10백만원 + 65백만원)", ev, context=True)[1] == ["80백만"]
    # 꽉 찬 자료 행이 없는 표(실제 표12 꼴) — 글 열인지 모르므로 금액으로 읽지 않는다
    assert mask_unsupported("특성화 교원 현장직무·AI 역량강화 특강 65,000천원", _EV_1229_24, context=True)[1] == ["65,000천"]


def test_short_row_guard_conflicting_heads():
    """짧은 행이어도 넓히지 않는 경우 — 민 열 머리가 사람 수(「참여 인원(명)」)면 금액으로 읽지 않고, 제 자리 열 머리가 이미 단위를 가진
    열(「소요예산(백만원)」)이면 그 판정 그대로, 끝 예산 열이 비고 앞 열이 인원 값인 표(제 자리 머리가 근거에서 셈 단위로 센 이름이거나
    글 열인 근거가 없음)는 금액으로 읽지 않는다(12-28 보안 검토 11). 머리줄과 폭이 같은 행은 제 자리 열만."""
    from zzaimy.verify.numbers import mask_unsupported
    people = ["구분 | 항목 | 세부 | 비고 | 참여 인원(명)\n교원 연수 | 주관 | 센터 | 65,000\n", "단위: 천원"]
    assert mask_unsupported("교원 연수 65,000천원", people, context=True)[1] == ["65,000천"]
    units = ["구분 | 항목 | 소요예산(백만원) | 집행액(천원)\n교원 연수 | 주관 | 65,000\n"]
    assert mask_unsupported("교원 연수 65,000천원", units, context=True)[1] == ["65,000천"]
    full = ["구분 | 항목 | 소요예산(백만원) | 집행액(천원)\n교원 연수 | 주관 | 65,000 | \n"]
    assert mask_unsupported("교원 연수 65,000천원", full, context=True)[1] == ["65,000천"]
    # 끝 예산 열이 빈 행 — 앞 열 「참여」 는 인원 값(근거 「참여 30명」), 꽉 찬 행이 그 열에 글을 담아도 셀 수 있는 이름이라 금액 아님
    head_cnt = ["구분 | 대상 | 참여 | 예산(천원)\n교원 연수 | 교원 | 300\n현장 실습 | 학생 | 안내 | 5,000\n\n참여 300명 내외"]
    assert mask_unsupported("교원 연수 300천원", head_cnt, context=True)[1] == ["300천"]
    # 글 열인 근거(꽉 찬 행)가 없으면 애매 — 금액 아님
    no_proof = ["구분 | 대상 | 비고 | 예산(천원)\n교원 연수 | 교원 | 300\n현장 실습 | 학생 | 400\n"]
    assert mask_unsupported("교원 연수 300천원", no_proof, context=True)[1] == ["300천"]
    proof = ["구분 | 대상 | 비고 | 예산(천원)\n교원 연수 | 교원 | 300\n현장 실습 | 학생 | 기업 파견 | 400\n"]
    assert mask_unsupported("교원 연수 300천원", proof, context=True)[1] == []
    mid = ["구분 | 항목 | 세부내용 | 추진 내용 | 소요예산 (천원)\n교원 연수 | 주관부서 | 센터 | 65,000\n"
           "현장 실습 | 주관부서 | 센터 | 기업 파견 | 3,000\n", "예산 총괄 (단위: 백만원)"]
    assert mask_unsupported("교원 연수 65,000천원", mid, context=True)[1] == []


def test_equals_after_terms_is_total():
    """「10,000천원 + 65,000천원 = 75,000천원」 — 「=」 뒤 수도 앞 항의 합과 꼭 같고 항이 모두 근거 있으면 근거 있는 값(12-28 v4 1229 요청 24).
    합이 틀리거나 항이 근거 없으면 그대로 막힌다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = _EV_1229_24_FULL
    t = "1단계 예산(교원 신기술 연수·산업체 현장연수 10,000천원 + 특성화 교원 현장직무·AI 역량강화 특강 65,000천원 = 75,000천원)"
    assert mask_unsupported(t, ev, context=True)[1] == []
    assert mask_unsupported(t.replace("= 75,000", "= 76,000"), ev, context=True)[1] == ["76,000천"]
    assert mask_unsupported("연수 10,000천원 + 특강 66,000천원 = 76,000천원", ev, context=True)[1] == ["66,000천", "76,000천"]


def test_security_review_11_equals_reads_whole_left_side():
    """12-28 보안 검토 11 — 「=」 합계는 왼쪽 식 전체가 「+」 로만 이은 항이고 그 합이 꼭 같을 때만 면제. 뒤에서부터 일부 항만 더해
    맞추던 것(「100 − 10 + 65 = 75」「5 × 10 + 65 = 75」「30 + 10 + 65 = 75」)은 면제하지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["가 10,000천원, 나 65,000천원, 다 30,000천원, 라 100,000천원, 5천원"]
    assert mask_unsupported("예산 10,000천원 + 65,000천원 = 75,000천원", ev, context=True)[1] == []
    assert mask_unsupported("예산(100,000천원 − 10,000천원 + 65,000천원 = 75,000천원)", ev, context=True)[1] == ["75,000천"]
    assert mask_unsupported("예산(100,000천원 - 10,000천원 + 65,000천원 = 75,000천원)", ev, context=True)[1] == ["75,000천"]
    assert mask_unsupported("예산(5천원 × 10,000 + 65,000천원 = 75,000천원)", ev, context=True)[1] == ["75,000천"]
    assert mask_unsupported("예산(30,000천원 + 10,000천원 + 65,000천원 = 75,000천원)", ev, context=True)[1] == ["75,000천"]
    assert mask_unsupported("예산(30,000천원, 10,000천원 + 65,000천원 = 75,000천원)", ev, context=True)[1] == []   # 쉼표 앞은 다른 마디


def test_money_value_from_count_only_evidence_is_masked():
    """근거가 「참여 300명 내외」 하나뿐인데 본문 「교원 연수 300천원」 이 통과하던 것 — 표면 숫자 300 만 맞으면 받고, 금액은 맥락 대조도
    건너뛰었다. 근거의 그 값 자리가 모두 셈 단위·%(금액 아님)로 읽히면 막는다. 단위를 못 읽은 자리·금액 자리가 있으면 예전처럼 통과."""
    from zzaimy.verify.numbers import mask_unsupported
    for v in ("300", "1,200", "65,000"):
        assert mask_unsupported(f"교원 연수 {v}천원", [f"참여 {v}명 내외"], context=True)[1] == [f"{v}천"]
        assert mask_unsupported(f"교원 연수 {v}천원", [f"참여율 {v}%"], context=True)[1] == [f"{v}천"]
        assert mask_unsupported(f"교원 연수 {v}천원", [f"참여 {v}명, 예산 {v}"], context=True)[1] == [f"{v}천"]   # 단위 못 읽은 맨 수로는 금액을 받지 않는다(보안 검토 31)
        assert mask_unsupported(f"교원 연수 {v}천원", [f"참여 {v}명, 교원 연수 {v}천원"], context=True)[1] == []
    assert mask_unsupported("교원 연수 3백만원", ["참여 3,000,000명"], context=True)[1] == ["3백만"]
    assert mask_unsupported("교원 연수 300명", ["참여 300명 내외"], context=True)[1] == []


def test_security_review_12_equals_paren_and_count_columns():
    """12-28 보안 검토 12.
    (1) 「=」 합계의 왼쪽 식 경계 — 닫힌 괄호 뒤 「=」(「100 − (10 + 65) = 75」「2 × (10 + 65) = 75」「30 + (10 + 65) = 75」)는 괄호 안만
    읽어 면제하지 않는다. 음수 표시(△)도 연산자. (2) 짧은 행 밀어 읽기의 글 열 근거 — 꽉 찬 행의 「30명」 같은 수+단위 칸·맨 수 칸은
    셈 열이라 밀어 읽지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["가 10,000천원, 나 65,000천원, 다 30,000천원, 라 100,000천원, 2천원"]
    for t in ("예산 100,000천원 − (10,000천원 + 65,000천원) = 75,000천원",
              "예산 2천원 × (10,000천원 + 65,000천원) = 75,000천원",
              "예산 30,000천원 + (10,000천원 + 65,000천원) = 75,000천원",
              "예산(△10,000천원 + 65,000천원 = 55,000천원)"):
        assert mask_unsupported(t, ev, context=True)[1][-1:] in (["75,000천"], ["55,000천"]), t
    assert mask_unsupported("예산(10,000천원 + 65,000천원 = 75,000천원)", ev, context=True)[1] == []
    cnt = ["구분 | 대상 | 참여 | 예산(천원)\n교원 연수 | 교원 | 300\n현장 실습 | 학생 | 30명 | 5,000\n"]
    assert mask_unsupported("교원 연수 300천원", cnt, context=True)[1] == ["300천"]
    bare = ["구분 | 대상 | 참여 | 예산(천원)\n교원 연수 | 교원 | 300\n현장 실습 | 학생 | 30 | 5,000\n현장 견학 | 학생 | 안내 | 4,000\n"]
    assert mask_unsupported("교원 연수 300천원", bare, context=True)[1] == ["300천"]
    # 이름 괄호·이름 번호는 그대로 — 「P1(공간혁신) … 380,000천원 + … 300,000천원 = 680,000천원」「84백만원(설명) + 12백만원(설명) = 96백만원」
    ev2 = ["반도체 환경 고도화 380,000천원, 피지컬AI 인프라 구축 300,000천원, 개발 84백만원, 수강 12백만원"]
    assert mask_unsupported("예산: P1(공간혁신) 반도체 환경 고도화 380,000천원 + 피지컬AI 인프라 구축 300,000천원 = 680,000천원.",
                            ev2, context=True)[1] == []
    assert mask_unsupported("소요예산은 84백만원(MD 교육과정 개발·운영) + 12백만원(수강지원·학습관리) = 96백만원임", ev2, context=True)[1] == []


def test_security_review_13_paren_ops_count_cells_and_kinds():
    """12-28 보안 검토 13 과 같은 갈래 스스로 훑기.
    (1) 「=」 식의 이름 괄호 걷기 전 원래 틈에서 연산자 먼저 — 「(-)」「(−)」「(△)」 는 이름이 아니다. 항 사이의 글자 붙은 번호(「나머지5」)는
    이름으로 걷지 않는다(걷으면 합이 줄어 틀린 합계가 맞아 보임).
    (2) 짧은 행 밀어 읽기 — 꽉 찬 행의 「약 30명」「총 5건」「10~20명」「(30명)」 같은 수량 칸도 셈 열 근거.
    (3) 갈래 읽기 — 금액은 정확한 통화 단위만(「연구원」 은 금액 아님), 라틴·기호·괄호 단위는 셈, 목록 머리 번호는 지움.
    (4) 거꾸로 — 근거에 금액으로만 있는 값을 사람 수로, 사람 수로만 있는 값을 %로 쓴 것도 막는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["가 10,000천원, 나 65,000천원, 다 5천원"]
    for t in ("예산(10,000천원 (-) + 65,000천원 = 75,000천원)", "예산(10,000천원 (−) + 65,000천원 = 75,000천원)",
              "예산((△) 10,000천원 + 65,000천원 = 75,000천원)", "예산(10,000천원 + 나머지5 + 65,000천원 = 75,000천원)"):
        assert "75,000천" in mask_unsupported(t, ev, context=True)[1], t
    assert mask_unsupported("예산(가 사업 10,000천원 + 나 사업 65,000천원 = 75,000천원)", ev, context=True)[1] == []
    for cell in ("약 30명", "총 5건", "10~20명", "(30명)", "20%"):
        tb = [f"구분 | 대상 | 참여 | 예산(천원)\n교원 연수 | 교원 | 300\n현장 실습 | 학생 | {cell} | 5,000\n현장 견학 | 학생 | 안내 | 4,000\n"]
        assert mask_unsupported("교원 연수 300천원", tb, context=True)[1] == ["300천"], cell
    assert mask_unsupported("교원 연수 300천원", ["연구원 300원로"], context=True)[1] == ["300천"]   # 단위 붙은 같은 값이 없다(보안 검토 31)
    assert mask_unsupported("장비 30천원", ["무게 30 kg"], context=True)[1] == ["30천"]
    assert mask_unsupported("장비 20천원", ["인원 20(명)"], context=True)[1] == ["20천"]
    assert mask_unsupported("참여 300명", ["예산 300천원"], context=True)[1] == ["300"]
    assert mask_unsupported("참여율 30%", ["참여 30명"], context=True)[1] == ["30"]
    assert mask_unsupported("참여 300명", ["예산 300천원, 참여 300명"], context=True)[1] == []


def test_stacked_table_new_header_unit():
    """엑셀 한 시트에 표가 빈 줄 없이 이어지면(「추진일정」 표 밑 「1단계 세부 추진계획 … 소요예산 / (천원)」) 아래 표의 금액이 앞 표 머리
    (「학과구조 개편연계」)로 읽혀 천원이 붙지 않았다 — 「450,000천원」 이 가려지고 「200,000천원」 은 빠졌다(12-28 v4 1229 요청 26).
    자료 행 뒤 수 없는 행 묶음에 단위가 적힌 칸이 있으면 새 머리로. 단위 없는 행은 머리를 바꾸지 않고, 새 머리가 사람 수면 금액 아님."""
    from zzaimy.verify.numbers import mask_unsupported
    top = ("세부프로그램명 | 2026. 하반기 | 2027 | 학과구조 개편연계\n"
           "반도체 분야 실습기자재 확충 | ● | ● | 개편 모집단위 우선 배정\n")
    ev = [top + "1단계 세부 추진계획 | 1단계 세부 추진계획 | 1단계 세부 추진계획 | 1단계 세부 추진계획\n"
          "세부프로그램명 | 항목 | 추진 내용 및 방법 | 소요예산 / (천원)\n"
          "반도체 분야 실습기자재 확충 | 주관부서 | · 실습 기자재 확충 | 450,000\n"
          "피지컬AI 분야 실습기자재 확충 | 주관부서 | · 피지컬AI 실습 장비 | 200,000\n"]
    assert mask_unsupported("반도체 분야 실습기자재 확충: 주관 특성화학과, 450,000천원", ev, context=True)[1] == []
    assert mask_unsupported("피지컬AI 분야 실습기자재 확충 200,000천원", ev, context=True)[1] == []
    assert mask_unsupported("반도체 분야 실습기자재 확충 450,000백만원", ev, context=True)[1] == ["450,000백만"]
    textrow = [top + "비고 | 내용 | 운영 방식 | 연중 상시\n반도체 분야 실습기자재 확충 | 주관부서 | 장비 | 450,000\n"]
    assert mask_unsupported("반도체 분야 실습기자재 확충 450,000천원", textrow, context=True)[1] == ["450,000천"]
    people = [top + "세부프로그램명 | 항목 | 내용 | 참여 인원(명)\n반도체 분야 실습기자재 확충 | 주관부서 | 장비 | 450,000\n(단위: 천원)"]
    assert mask_unsupported("반도체 분야 실습기자재 확충 450,000천원", people, context=True)[1] == ["450,000천"]
    second = ["(단위: 백만원)\n구분 | 2026년 | 2027년\n구분 | 예산액 | 예산액\n가 사업 | 34 | 56\n"]   # 단위 없는 둘째 머리줄은 위 단위를 이어 씀
    assert mask_unsupported("가 사업 56백만원", second, context=True)[1] == []
    # 세로로 합친 세부프로그램명 칸 아래 행은 첫 칸이 빈 칸(「 | 주관부서 | ·AI-X추진단 |  |  | 50,000」) — 첫 칸을 버리지 않는다(요청 27)
    merged = ["1단계 세부 추진계획 | 1단계 세부 추진계획 | 1단계 세부 추진계획 | 1단계 세부 추진계획 | 1단계 세부 추진계획 | 1단계 세부 추진계획\n"
              "세부프로그램명 | 항목 | 세부내용 | 추진 내용 및 방법 | 추진 내용 및 방법 | 소요예산 / (천원)\n"
              " | 주관부서 | ·AI-X추진단, / 취업지원처 |  |  | 6,000\n | 추진일정 | ·2026.10.~2027.02. |  |  | 6,000\n"
              " | 주관부서 | ·AI-X추진단 |  |  | 50,000\n | 추진일정 | ·2027.03.~2027.08. |  |  | 50,000\n"]
    assert mask_unsupported("AI 진로설계 시스템 구축: 주관 AI-X추진단, 2027.03.~2027.08., 50,000천원", merged, context=True)[1] == []
    assert mask_unsupported("AI 진로설계 시스템 구축 50,000백만원", merged, context=True)[1] == ["50,000백만"]


def test_spaced_label_number_list_particle():
    """「프로그램 1·3과의 연계」 의 3 은 띄어 쓴 이름 뒤 번호 목록의 번호, 「과의」 는 조사 — 학과 셈 「3과」 로 가렸다(12-28 v4 1229 요청 28).
    번호 목록(「·」「,」「~」 로 이은 번호)일 때만 띄어 쓴 이름 번호로 보고, 번호 하나(「학생 3과를」)는 셈 단위로 그대로 본다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["프로그램 1 운영, 학과 3개"]
    for t in ("⑥ 프로그램 1·3과의 연계", "과제 2, 4와는 별도로 운영", "표 3~5와의 비교"):
        assert mask_unsupported(t, ev, context=True)[1] == [], t
    assert mask_unsupported("학생 3과를 신설", ev, context=True)[1] == ["3과"]


def test_security_review_14_pending_rows_and_sign():
    """12-28 보안 검토 14. (1) 자료 행 뒤 수 없는 행을 머리 후보로 모으는 동안에도 열 근거를 잃지 않는다 — 「약 30명」 칸이 든 행이
    셈 열 근거가 되어 짧은 행의 300 을 그 열로 밀어 금액으로 읽지 않는다. (2) 새 머리로 올리는 것은 값 없는 행이고 단위 칸이 숫자 없는
    이름표일 때만(「합계 | 12(천원)」 은 자료 행). (3) 줄 첫머리 「-10,000」 은 음수(부호 뒤 빈칸이 있어야 글머리표)."""
    from zzaimy.verify.numbers import mask_unsupported
    tb = ["구분 | 대상 | 참여 | 예산(천원)\n교원 연수 | 교원 | 300\n현장 실습 | 학생 | 약 30명 | 별도\n현장 견학 | 학생 | 안내 | 4,000\n"]
    assert mask_unsupported("교원 연수 300천원", tb, context=True)[1] == ["300천"]
    tb_end = ["구분 | 대상 | 참여 | 예산(천원)\n교원 연수 | 교원 | 300\n현장 견학 | 학생 | 안내 | 4,000\n현장 실습 | 학생 | 약 30명 | 별도\n"]
    assert mask_unsupported("교원 연수 300천원", tb_end, context=True)[1] == ["300천"]
    people = ["구분 | 참여 인원(명) | 비고\n특강 | 12 | -\n합계 | 12(천원) | 별도\n특강 | 120 | -\n"]
    assert mask_unsupported("특강 120천원", people, context=True)[1] == ["120천"]
    three = ["구분 | 참여 인원(명) | 비고\n특강 | 12 | -\n합계 | 3개 | (천원)\n특강 | 120 | -\n"]   # 셈 칸이 든 행도 자료 행
    assert mask_unsupported("특강 120천원", three, context=True)[1] == ["120천"]
    ev = ["가 10,000천원, 나 65,000천원"]
    assert "75,000천" in mask_unsupported("-10,000천원 + 65,000천원 = 75,000천원", ev, context=True)[1]
    assert "75,000천" in mask_unsupported("가\n-10,000천원 + 65,000천원 = 75,000천원", ev, context=True)[1]
    assert mask_unsupported("- 10,000천원 + 65,000천원 = 75,000천원", ev, context=True)[1] == []


def test_security_review_15_head_promotion_fail_closed():
    """12-28 보안 검토 15 — 한 시트에 붙은 다음 표 머리 판단을 애매하면 금액 아님으로 닫는다.
    (1) 머리 이름 안의 연도·차년도(「2026년 예산(천원)」「1차년도 금액(천원)」)는 값이 아니라 그 행은 새 머리로 올라간다.
    (2) 모았다 버린 행·자리표시 글(「미정」)은 글 열 근거가 아니다(밀어 읽기를 열지 않는다).
    (3) 단위만 있는 칸·합계 행·단위 바로 앞 숫자는 분명한 머리가 아니어서 옛 머리(사람 수)와 판정이 다르면 금액으로 읽지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    old = "구분 | 참여 인원(명) | 비고\n특강 | 12 | -\n"
    assert mask_unsupported("특강 450천원", [old + "구분 | 2026년 예산(천원) | 비고\n특강 | 450 | -\n"], context=True)[1] == []
    assert mask_unsupported("특강 450천원", [old + "구분 | 1차년도 금액(천원) | 비고\n특강 | 450 | -\n"], context=True)[1] == []
    assert mask_unsupported("특강 450백만원", [old + "구분 | 2026년 예산(천원) | 비고\n특강 | 450 | -\n"], context=True)[1] == ["450백만"]
    assert mask_unsupported("교원 연수 300천원", ["구분 | 대상 | 참여 | 예산(천원)\n교원 연수 | 교원 | 300\n비고 | 내용 | 안내 | 별도\n"],
                            context=True)[1] == ["300천"]
    assert mask_unsupported("교원 연수 300천원", ["구분 | 대상 | 참여 | 예산(천원)\n교원 연수 | 교원 | 300\n현장 견학 | 학생 | 미정 | 4,000\n"],
                            context=True)[1] == ["300천"]
    for row in ("구분 | (천원) | 비고", "합계 | 예산(천원) | 비고", "구분 | 예산 2(천원) | 비고"):
        assert mask_unsupported("특강 120천원", [old + row + "\n특강 | 120 | -\n"], context=True)[1] == ["120천"], row


def test_security_review_16_doubt_stack_shift_total():
    """12-28 보안 검토 16. (1) 애매한 머리가 연달아 와도 앞 문맥(사람 수 머리)을 잃지 않는다 — 모든 판정이 같을 때만 금액.
    (2) 애매한 머리 아래에서는 짧은 행 밀어 읽기를 하지 않는다. (3) 「[합계]」「합계(A)」「1. 소계」 행은 머리가 아니고,
    분명한 머리 칸(「구분」) 없이 사람 수 머리 열에 단위 칸이 오면 애매."""
    from zzaimy.verify.numbers import mask_unsupported
    old = "구분 | 참여 인원(명) | 비고\n특강 | 12 | -\n"
    twice = old + "구분 | (천원) | 비고\n특강 | 5 | -\n구분 | (천원) | 비고\n특강 | 120 | -\n"
    assert mask_unsupported("특강 120천원", [twice], context=True)[1] == ["120천"]
    shift = ("구분 | 대상 | 참여 인원(명) | 비고\n특강 | 교원 | 12 | -\n구분 | 대상 | 내용 | (천원)\n교육 | 학생 | 안내 | 7\n"
             "연수 | 교원 | 300\n")
    assert mask_unsupported("연수 300천원", [shift], context=True)[1] == ["300천"]
    for row in ("[합계] | 예산(천원) | 비고", "합계(A) | 예산(천원) | 비고", "1. 소계 | 예산(천원) | 비고", "내용 | 예산(천원) | 비고"):
        assert mask_unsupported("특강 120천원", [old + row + "\n특강 | 120 | -\n"], context=True)[1] == ["120천"], row
    assert mask_unsupported("특강 120천원", [old + "구분 | 예산(천원) | 비고\n특강 | 120 | -\n"], context=True)[1] == []


def test_security_review_17_total_brackets_and_all_columns():
    """12-28 보안 검토 17. (1) 괄호 속 합계 말(「(합계)」「【소계】」)도 합계 행 — 사람 수 머리가 아닌 옛 머리 아래에서도.
    (2) 분명한 머리 칸이 없으면 단위 칸 열만이 아니라 옛 머리(쌓인 애매 문맥 포함)의 모든 열을 본다."""
    from zzaimy.verify.numbers import mask_unsupported
    plain = "구분 | 참여 | 비고\n특강 | 12 | -\n"
    for row in ("(합계) | 예산(천원) | 비고", "【소계】 | 예산(천원) | 비고", "[합계] | 예산(천원) | 비고"):
        hit = mask_unsupported("특강 120천원", [plain + row + "\n특강 | 120 | -\n"], context=True)[1]
        assert hit == ["120천"], (row, hit)
    other_col = "구분 | 금액 | 인원(명)\n특강 | 5 | 12\n내용 | 예산(천원) | 비고\n특강 | 120 | 3\n"
    assert mask_unsupported("특강 120천원", [other_col], context=True)[1] == ["120천"]
    # 분명한 머리는 그대로 통과
    assert mask_unsupported("특강 120천원", [plain + "구분 | 예산(천원) | 비고\n특강 | 120 | -\n"], context=True)[1] == []


def test_security_review_18_no_head_name_always_doubt():
    """12-28 보안 검토 18. 분명한 머리 칸이 없으면 늘 애매(옛 머리 금액 단위가 달라도 새 단위로만 받던 틈),
    합계 말은 첫 칸이 기호·번호여도 단위 이름표 칸 앞 모든 칸에서 찾는다."""
    from zzaimy.verify.numbers import mask_unsupported
    won = "구분 | 금액(원) | 비고\n특강 | 120 | -\n"
    assert mask_unsupported("특강 120천원", [won + "내용 | 예산(천원) | 비고\n특강 | 120 | -\n"], context=True)[1] == ["120천"]
    plain = "구분 | 참여 | 비고\n특강 | 12 | -\n"
    assert mask_unsupported("특강 120천원", [plain + "- | 합계 | 예산(천원)\n특강 | 교원 | 120\n"], context=True)[1] == ["120천"]
    many = plain + "".join(f"내용{i} | 예산(천원) | 비고\n특강 | {i} | -\n" for i in range(40))
    assert mask_unsupported("특강 39천원", [many], context=True)[1] == ["39천"]
    assert mask_unsupported("특강 120천원", [plain + "구분 | 예산(천원) | 비고\n특강 | 120 | -\n"], context=True)[1] == []


def test_security_review_19_total_in_first_unit_cell():
    """12-28 보안 검토 19. 첫 칸이 단위 이름표인 합계(「합계(천원)」「합계 단위: 천원」)도 합계 행 — 머리로 올리지 않는다.
    앞에 글 칸이 있는 「구분 | 합계(천원)」 은 합계 열 머리라 그대로 분명한 머리."""
    from zzaimy.verify.numbers import mask_unsupported
    old = "구분 | 참여 인원(명) | 비고\n특강 | 12 | -\n"
    for row in ("합계(천원) | 구분 | 비고", "합계 단위: 천원 | 항목 | 비고"):
        assert mask_unsupported("특강 120천원", [old + row + "\n120 | 특강 | -\n"], context=True)[1] == ["120천"], row
    assert mask_unsupported("특강 120천원", [old + "구분 | 합계(천원) | 비고\n특강 | 120 | -\n"], context=True)[1] == []


def test_memo_name_number_supports_count():
    """메모·요약의 「이름+수」(「교내3·교외5」) — 본문이 같은 이름 바로 뒤에 수+셈 단위(「교내 3명」)로 쓰면 근거(12-28 v4 1229 요청 31).
    이름이 다르거나, 값이 다르거나, 근거 쪽 수가 번호(「과제1 … 과제2 … 과제3」「과제3 인재육성」「추진전략 3)」)면 받지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["위원 수: 혁신위 14(총장) / 예산중복방지위 7(단장) / 추진위 9(총장, 교내6·교외2) / 특성화자체평가위 9(교학부총장, 교내3·교외5)"]
    assert mask_unsupported("위원 구성: 교내 3명, 교외 5명", ev, context=True)[1] == []
    assert mask_unsupported("추진위 9명", ev, context=True)[1] == []
    assert mask_unsupported("교내 4명", ev, context=True)[1] == ["4명"]
    assert mask_unsupported("교외 3명", ev, context=True)[1] == ["3명"]
    assert mask_unsupported("혁신위 7명", ev, context=True)[1] == ["7명"]
    assert mask_unsupported("과제 3명", ["과제1 … 과제2 … 과제3·"], context=True)[1] == ["3명"]
    assert mask_unsupported("과제 3명", ["과제3 인재육성"], context=True)[1] == ["3명"]
    assert mask_unsupported("추진전략 3명", ["추진전략 3) 인재 양성"], context=True)[1] == ["3명"]
    assert mask_unsupported("과제 3명", ["과제1 운영", "과제2 운영", "과제3·과제4"], context=True)[1] == ["3명"]   # 번호 이름은 근거 전체에서 본다


def test_value_with_paren_formula():
    """「값(식)」 — 값 바로 뒤 괄호의 셈식(「약 6.7점((80−60)÷3)」「75.0%(60/80×100)」)이 근거 수로만 되어 있고 셈이 값과 맞으면 면제
    (12-28 v4 1229 요청 34). 셈이 다르거나(7.5·「약」 이라도 6.9), 식 안 수가 근거에 없거나(61), 식이 아니면(「(제3조)」) 그대로 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["직무역량인증 지수 목표: 1차 40점, 2차 60점, 5차 80점, 기간 3"]
    # 12-29 보안 검토 26: 값(식) 면제를 뺐다 — 값(식)은 면제하지 않는다(가림). 75.0% 는 예전부터 있던 비율 셈(derived_spans)으로 통과, 식 안 100 은 가림
    assert mask_unsupported("2차 이후 연평균 증가폭은 약 6.7점((80−60)÷3)으로 둔화됨", ev, context=True)[1] == ["6.7점"]
    assert mask_unsupported("달성률 75.0%(60/80×100)", ev, context=True)[1] == ["100"]
    assert mask_unsupported("증가폭 7.5점((80−60)÷3)", ev, context=True)[1] == ["7.5점"]
    assert mask_unsupported("증가폭 약 6.9점((80−60)÷3)", ev, context=True)[1] == ["6.9점"]
    assert "6.7점" in mask_unsupported("증가폭 6.7점((80−61)÷3)", ev, context=True)[1]
    assert mask_unsupported("달성률 76.0%(60/80×100)", ev, context=True)[1] == ["76.0", "100"]
    assert mask_unsupported("제3조 6.7점(제3조)", ev, context=True)[1] == ["6.7점"]
    # 식 안 수가 근거에 사람 수로만 있으면 금액 합계로 받지 않는다(갈래 어긋남)
    assert "75,000천" in mask_unsupported("합계 75,000천원(10,000+65,000)", ["참여 10,000명, 방문 65,000명"], context=True)[1]
    assert "75,000천" in mask_unsupported("합계 75,000천원(10,000+65,000)", ["가 10,000천원, 나 65,000천원"], context=True)[1]


def test_security_review_22_paren_formula():
    """12-28 보안 검토 22 — 「값(식)」 면제는 그 자리만(글 다른 곳의 같은 수는 근거가 되지 않음), 금액 값은 항을 값의 단위로 읽은 금액이
    근거일 때만(근거 「10,000원」 으로 「…천원」 합계 아님), 항은 본 관문(맥락 포함)을 지나야 하고 더하고 빼는 셈 항은 같은 셈 단위."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["직무역량인증 지수 목표: 1차 40점, 2차 60점, 5차 80점, 기간 3"]
    ev30 = ["직무역량인증 지수 목표: 1차 30점, 2차 60점, 5차 80점, 기간 3"]
    # 12-29 보안 검토 26: 값(식) 면제를 뺐다 — 값(식)은 면제하지 않는다(가림)
    assert mask_unsupported("증가폭 약 16.7점((80−30)÷3), 별도 과정 16.7점", ev30, context=True)[1] == ["16.7", "16.7"]
    assert "75,000천" in mask_unsupported("합계 75,000천원(10,000+65,000)", ["가 10,000원, 나 65,000원"], context=True)[1]
    assert "75,000천" in mask_unsupported("합계 75,000천원(10,000+65,000)", ["가 10,000천원, 나 65,000천원"], context=True)[1]
    assert "6.7점" in mask_unsupported("증가폭 약 6.7점((80−60)÷3)", ["참여 80명, 60명, 3년"], context=True)[1]


def test_security_review_23_paren_formula_kinds():
    """12-28 보안 검토 23 — 「값(식)」 은 애매하면 면제 안 함. (1) 곱·나눗셈 항뿐인 셈 값(「6점(18÷3)」)도 같은 셈 단위로 근거에 나온 항이
    하나는 있어야, (2) 금액 아닌 값에 크기 단위(「2만명(1+1)」)면 면제 안 함, (3) % 값은 나눗셈 비율 꼴, 또는 모든 항이 근거에 % 인 더하기·빼기만."""
    from zzaimy.verify.numbers import mask_unsupported
    # 12-29 보안 검토 26: 값(식) 면제를 뺐다 — 값(식)은 면제하지 않는다(가림). 75.0% 는 예전부터 있던 비율 셈(derived_spans)으로 통과, 식 안 100 은 가림
    assert mask_unsupported("평균 6점(18÷3)", ["참여 18명, 3년"], context=True)[1] == ["6점"]
    assert mask_unsupported("평균 6점(18÷3)", ["총점 18점, 기간 3"], context=True)[1] == ["6점"]   # 검토 24: 평균은 분자 항 둘 이상만
    assert "20만" in mask_unsupported("참여 20만명(15+5)", ["가 15명, 나 5명"], context=True)[1]
    assert mask_unsupported("합 20명(15+5)", ["가 15명, 나 5명"], context=True)[1] == ["20"]
    assert "45" in mask_unsupported("달성률 45%(30+15)", ["참여 30명, 15명"], context=True)[1]
    assert mask_unsupported("달성률 45%(30+15)", ["가 30%, 나 15%"], context=True)[1] == ["45"]
    assert "60" in mask_unsupported("달성률 60%(30×2)", ["가 30%, 나 2%"], context=True)[1]
    assert mask_unsupported("달성률 75.0%(60/80×100)", ["2차 60점, 5차 80점"], context=True)[1] == ["100"]


def test_table_number_line_inside_table_keeps_head():
    """엑셀 한 시트를 나눠 그리며 표 중간에 「표2」 번호 줄만 끼면, 그 뒤 행이 머리 없이 읽혀 「예산액」 열의 228·164 가 금액이 아니게 됐다
    (12-28 v4 1229 요청 38). 번호 줄 하나 뒤 바로 같은 폭 자료 행이면 앞 표 머리를 잇는다 — 새 머리가 오거나, 폭이 다르거나, 다른 글 줄이 끼면 잇지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    cap = "(단위: 백만원)\n구분 | 1차년도 예산액 | 비율 | 2차년도 예산액 | 비율\n가 | 10 | 1.0 | 20 | 2.0\n"
    assert mask_unsupported("나 228백만원, 연 164백만원", [cap + "표2\n나 | 228 | 11.4 | 164 | 8.2\n"], context=True)[1] == []
    assert mask_unsupported("나 228백만원", [cap + "표2\n구분 | 참여 인원(명) | 비율 | 참여 인원(명) | 비율\n나 | 228 | 11.4 | 164 | 8.2\n"],
                            context=True)[1] == ["228백만"]
    assert mask_unsupported("나 228백만원", [cap + "표2\n나 | 228 | 11.4\n"], context=True)[1] == ["228백만"]
    assert mask_unsupported("나 228백만원", [cap + "표2\n설명 글 한 줄\n나 | 228 | 11.4 | 164 | 8.2\n"], context=True)[1] == ["228백만"]


def test_draft_table_ratio_head_and_pct_caption():
    """본문 표 열 머리 「한도(비율)」 를 셈 단위 「비율」 로 읽어 가렸다(12-28 v4 1229 요청 39). 비율·비중·율·(%) 머리와 캡션 「(단위: %)」 는
    % 갈래 — 근거에 % 로 있으면 통과, 근거에 다른 갈래(명)로만 있으면 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["인건비는 총 사업비의 25% 이내, 그 밖의 사업운영경비는 10% 이내로 편성한다. 간접비는 5% 이내."]
    d = ("<표 114> 비목별 한도 (단위: %)\n| 비목 | 한도(비율) | 비고 |\n|---|---|---|\n| 인건비 | 25 | 기본계획 상한 25% 준수 |\n"
         "| 그 밖의 사업운영경비 | 10 | 기본계획 상한 10% 준수 |\n| 간접비 | 5 | 5% 이내 편성 가능 |")
    assert mask_unsupported(d, ev, context=True)[1] == []
    assert mask_unsupported(d.replace("한도(비율)", "한도"), ev, context=True)[1] == []
    ev2 = ["인건비 25명, 사업운영경비 10명, 간접비 5명"]
    assert set(mask_unsupported(d.replace("한도(비율)", "한도"), ev2, context=True)[1]) == {"25", "10", "5"}
def test_security_review_24_paren_formula_allow_list():
    """12-28 보안 검토 24 — 「값(식)」 은 받는 꼴 목록(금액 합·차, 셈 합·차, 셈 평균 (+·−)÷n, 비율 A÷B×100, % 합·차)만, 값 바로 뒤
    단위로 갈래를 정하고 식은 짜임으로 본다. 평균의 n 이 근거에서 다른 단위(「3년」「3점」)로만 나오면, 비율 아닌 % 식, 괄호 뒤 단위는 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    assert mask_unsupported("증가폭 약 6.7점((80−60)÷3)", ["1차 40점, 2차 60점, 5차 80점, 3년"], context=True)[1] == ["6.7점"]
    assert mask_unsupported("비율 20%(60÷3)", ["참여 60명, 3년"], context=True)[1] == ["20"]
    assert mask_unsupported("비율 15%((30+15)÷3)", ["가 30명, 나 15명, 기간 3"], context=True)[1] == ["15"]
    assert mask_unsupported("평균 6점(18÷3)", ["참여 18명, 배점 3점"], context=True)[1] == ["6점"]
    assert "45" in mask_unsupported("달성률 45(30+15)%", ["가 30%, 나 15%"], context=True)[1]
    assert "45" in mask_unsupported("참여 45(30+15)명", ["가 30명, 나 15명"], context=True)[1]
    assert mask_unsupported("달성률 75.0%(100×60÷80)", ["2차 60점, 5차 80점"], context=True)[1] == ["100"]
    # 검토 26 이 짚은 꼴 — 괄호 뒤 단위·맨 A÷B 의 %·뺄셈 분자 평균도 가림
    assert "500" in mask_unsupported("합 500(200+300)(천원)", ["가 200천원, 나 300천원"], context=True)[1]
    assert mask_unsupported("달성률 0.75%(60÷80)", ["2차 60점, 5차 80점"], context=True)[1] == ["0.75"]
    assert mask_unsupported("평균 10점((80−60)÷2)", ["2차 60점, 5차 80점"], context=True)[1] == ["10점"]


def test_security_review_24_unitless_sum_same_counter():
    """12-28 보안 검토 24 F — 단위 없는 「값(식)」 은 +·− 만, 모든 항이 근거에서 같은 셈 단위로 나올 때만 면제. 항 하나가 다른 단위이거나
    단위 없이만 나오거나, 곱·나눗셈이 있거나, 괄호 뒤에 단위가 붙으면 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["반도체 344개사, 모빌리티 1,800개사, 로봇 233개사"]
    # 12-29 보안 검토 26: 값(식) 면제를 뺐다 — 값(식)은 면제하지 않는다(가림)
    assert mask_unsupported("합 2,377 (344+1,800+233)", ev, context=True)[1] == ["2,377"]
    assert mask_unsupported("차 1,567 (1,800−233)", ev, context=True)[1] == ["1,567"]
    assert mask_unsupported("합 2,377 (344+1,800+233)", ["반도체 344개사, 모빌리티 1,800명, 로봇 233개사"], context=True)[1] == ["2,377"]
    assert mask_unsupported("합 2,377 (344+1,800+233)", ["반도체 344개사, 모빌리티 (+1,800), 로봇 233개사"], context=True)[1] == ["2,377"]
    assert mask_unsupported("합 2,377 (344+1,800×1+233)", ev + ["1개"], context=True)[1] == ["2,377"]
    assert mask_unsupported("평균 15 (30÷2)", ["가 30명, 2명"], context=True)[1] == ["15"]
    assert "45" in mask_unsupported("참여 45(30+15) 명", ["가 30명, 나 15명"], context=True)[1]
    assert "45" in mask_unsupported("참여 45(30+15) %", ["가 30%, 나 15%"], context=True)[1]


def test_security_review_25_pct_head_small_cells_and_carry():
    """12-29 보안 검토 25 — 열 머리·캡션이 % 나 지수로 정한 칸의 작은 수(≤10)는 작은 수 길(맥락 대조만)로 빼지 않고 리터럴 % 처럼 근거·단위·
    갈래 대조, 「표N」 줄 앞에 새 머리 후보가 있으면 앞 표 머리를 잇지 않음, 열 머리가 제 단위(천원)를 밝히면 캡션 「(단위: %)」 로 넘어가지 않음."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["인건비는 총 사업비의 25% 이내로 편성한다."]
    d = "| 비목 | 한도(비율) | 비고 |\n|---|---|---|\n| 인건비 | 25 | 상한 준수 |\n| 간접비 | 7 | 편성 가능 |"
    assert mask_unsupported(d, ev, context=True)[1] == ["7"]
    assert mask_unsupported(d.replace("한도(비율)", "만족도(지수)"), ["만족도 지수 25"], context=True)[1] == ["7"]
    assert mask_unsupported("<표 1> 한도 (단위: %)\n" + d.replace("한도(비율)", "한도"), ev, context=True)[1] == ["7"]
    cap = "(단위: 백만원)\n구분 | 1차년도 예산액 | 비율 | 2차년도 예산액 | 비율\n가 | 10 | 1.0 | 20 | 2.0\n"
    assert mask_unsupported("나 228백만원", [cap + "구분 | 참여 인원(명) | 비율 | 참여 인원(명) | 비율\n표2\n나 | 228 | 11.4 | 164 | 8.2\n"],
                            context=True)[1] == ["228백만"]
    d3 = "<표 2> 비목별 예산 (단위: %)\n| 비목 | 예산(천원) |\n|---|---|\n| 인건비 | 5,000 |"
    assert mask_unsupported(d3, ["인건비 5,000천원"], context=True)[1] == []


def test_security_review_27_memo_entry_checks_same_text():
    """12-29 보안 검토 27 — 글 자리 기억은 항목에 글을 함께 두고 같은 글 객체일 때만 쓴다. 풀린 글의 id 가 다른 글에 다시 쓰인 꼴을
    dict 에 가짜 항목을 넣어 재현 — 다른 글의 칸·행 조각·줄바꿈 자리를 돌려주지 않는다."""
    from zzaimy.verify import numbers as N
    text = "| 구분 | 인원 |\n|---|---|\n| 교원 | 12 |"
    other = "| 가짜 | 칸 |\n|---|---|\n| 학생 | 99 |"
    pos = text.index("12")
    ls = text.rfind("\n", 0, pos) + 1
    want = N._label_at(text, pos, pos + 2, memo={})
    fake = {("cells", id(text), len(text), ls): (other, ([(0, " 학생 "), (6, " 12 ")], [0, 6])),
            ("rowparts", id(text), len(text), ls): (other, [(0, "학생")]),
            (id(text), len(text), ls): (other, None)}
    assert N._label_at(text, pos, pos + 2, memo=fake) == want
    assert "교원" in want and "학생" not in want
    fake_memo = {"nl": [0, 1, 2]}
    N._TEXT_MEMO_SAME[id(text)] = (other, fake_memo)
    try:
        assert N._text_memo(text) is not fake_memo
        assert N._line_bounds(text, pos) == (ls, len(text))
    finally:
        N._TEXT_MEMO_SAME.pop(id(text), None)


def test_security_review_27_pct_tail_and_bare_heads():
    """12-29 보안 검토 27 — % 꼬리는 「%」「％」「 %」「퍼센트」 를 한 도우미로, 괄호 없는 비율·지수 머리(「비율」「만족도 지수」「한도(단위: %)」)도
    %·지수 칸, 단위를 읽을 수 없는 표 칸(수 하나만 든 칸)의 작은 수는 근거에 같은 수가 있어야. 날짜가 든 칸은 예전대로."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["인건비는 총 사업비의 25% 이내로 편성한다."]
    for d in ("간접비 7％ 이내", "간접비 7 % 이내", "간접비 7퍼센트 이내"):
        assert mask_unsupported(d, ev, context=True)[1] == ["7"], d
    t = "| 비목 | {h} | 비고 |\n|---|---|---|\n| 인건비 | 25 | 상한 |\n| 간접비 | 7 | 가능 |"
    for h in ("비율", "만족도 지수", "한도(단위: %)"):
        assert mask_unsupported(t.format(h=h), ev + ["만족도 지수 25"], context=True)[1] == ["7"], h
    assert mask_unsupported(t.format(h="값"), ev, context=True)[1] == ["7"]
    assert mask_unsupported(t.format(h="값"), ev + ["간접비 7"], context=True)[1] == []
    dated = "| 구분 | 일시 |\n|---|---|\n| 1회 | 2026. 8. 5.(수) |"
    assert mask_unsupported(dated, ["일시: 2026. 8. 4.(화) ~ 8. 6.(목), 1회"], context=True)[1] == []


def test_memo_short_name_refers_to_full_name():
    """12-29 v4 1230 요청 4 — 메모 「예산중복방지위 7(단장) / 추진위 9(총장, 교내6·교외2)」 를 본문이 「예산중복방지위원회(7명, 단장)」
    「추진위원회(9명, …)」 로 쓰면 근거. 이름 뒤 괄호의 첫 수도 이름 수로, 근거 이름이 본문 이름의 앞(세 글자 넘게, 본문이 두 글자까지 더함)이고
    그런 근거 이름이 하나일 때만. 다른 이름의 수·애매한 줄임·많이 더한 이름은 그대로 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["위원 수: 혁신위 14(총장) / 예산중복방지위 7(단장) / 추진위 9(총장, 교내6·교외2) / 특성화자체평가위 9(교학부총장, 교내3·교외5)"]
    d = "- 예산중복방지위원회(7명, 단장): 중복 방지\n- 추진위원회(9명, 총장 — 교내 6명·교외 2명): 점검\n- 특성화자체평가위원회(9명, 교학부총장): 평가"
    assert mask_unsupported(d, ev, context=True)[1] == []
    assert mask_unsupported("- 예산중복방지위원회(9명, 단장): 중복 방지", ev, context=True)[1] == ["9명"]
    assert mask_unsupported("- 혁신추진단(7명): 운영", ev, context=True)[1] == ["7명"]
    assert mask_unsupported("- 추진위원회의장단(9명): 운영", ev, context=True)[1] == ["9명"]
    ev2 = ["위원 수: 추진위 9(총장) / 추진위원 5(교내)"]
    assert mask_unsupported("- 추진위원회(9명): 점검", ev2, context=True)[1] == ["9명"]



def test_security_review_28_short_name_ambiguous_with_counted_names():
    """12-29 보안 검토 28 — 줄임 맞춤은 정해진 꼴(근거 「…위」 + 본문 「원회」)만. 본문 온이름이 근거에 그대로 있거나, 근거에서 수 바로 앞에
    오는 이름(셈 단위가 붙은 「추진위원회 12명」「추진위원 5명」 도) 가운데 겹치는 이름이 있으면 받지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    for ev in (["위원 수: 추진위 9(총장) / 추진위원회 12명"], ["위원 수: 추진위 9(총장) / 추진위원 5명"],
               ["위원 수: 추진위 9(총장) / 추진위원회 5명"]):
        assert mask_unsupported("- 추진위원회(9명): 점검", ev, context=True)[1] == ["9명"], ev
    ev = ["위원 수: 추진위 9(총장) / 혁신위 14(총장)"]
    assert mask_unsupported("- 추진위원회(9명): 점검", ev, context=True)[1] == []
    assert mask_unsupported("- 추진위원장(9명): 점검", ev, context=True)[1] == ["9명"]
    assert mask_unsupported("- 추진위간사(9명): 점검", ev, context=True)[1] == ["9명"]
    assert mask_unsupported("- 연구원장 5명: 점검", ["참여 기관: 연구원 5(부설) / 혁신위 14(총장)"], context=True)[1] == ["5명"]
def test_doc_header_cuts_unit_scope_and_doc_numbers_are_not_values():
    """12-29 — 찾은 근거 글의 「《제목》 (문서 N)」 머리 줄마다 단위 선언의 덩이를 끊고(머리 줄도 한 덩이), 문서·조각 번호는 수 후보에서 뺀다.
    칸 단위를 모르는 금액 칸은 근거에 선언이 여럿이면 그 단위들로 읽은 값만 후보(「과제 예산 20」 으로 「20억」 이 풀리지 않게)."""
    from zzaimy.verify.numbers import mask_unsupported
    res = "《메모 Ⅳ 3. 비목별》 (문서 55299)\n예산 엑셀 그대로, 단위 백만원·%\n《자료 Ⅰ 2. 계획》 (문서 55336) — 조각 1~5 / 전체 5\n추진 과제 3개\n"
    assert "55,299백만" in mask_unsupported("문서 55,299백만원", [res], context=True)[1]
    assert mask_unsupported("예산 300만원", [res], context=True)[1] == ["300만"]
    assert mask_unsupported("예산 3억원", ["《메모》 (문서 1)\n단위 백만원\n합계 300\n"], context=True)[1] == []
    ev = ["회의 메모: 단위 백만원", "다른 표 (단위: 천원)\n구분 | 금액\n가 | 10", "《자료》 (문서 3)\n표1\n영역 | 과제 | 과제 예산\n① | 정원 감축 | 20\n"]
    assert mask_unsupported("연도별 20억 원", ev, context=True)[1] == ["20억"]
    assert mask_unsupported("과제 예산 20백만원", ev, context=True)[1] == ["20백만"]   # 근거 전체 선언 여럿에서 온 후보 단위(보안 검토 32)


def test_table_share_of_total_column():
    """12-29 v4 1230 요청 9 — 본문 표 % 열(「정원 비중」)은 같은 행 수 열 ÷ 같은 열 합계 행 × 100 이 보인 자릿수 반올림으로 맞고, 맞는 열이 하나이며
    두 값이 근거로 통과할 때만. 합계 행 100.0 도. 어긋난 값·근거 없는 분자·합계 행 없음은 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["입학정원 2,161 / 공학·ICT 10개 917, 보건·의료 383, 인문사회 680, 예체능 181"]
    d = ("| 계열 구분 | 입학정원(명) | 정원 비중 |\n|---|---|---|\n| 공학·ICT계열 | 917 | 42.4% |\n| 보건·의료계열 | 383 | 17.7% |\n"
         "| 인문사회계열 | 680 | 31.5% |\n| 예체능계열 | 181 | 8.4% |\n| 합계 | 2,161 | 100.0% |")
    assert mask_unsupported(d, ev, context=True)[1] == []
    assert mask_unsupported(d.replace("42.4%", "42.6%"), ev, context=True)[1] == ["42.6"]
    assert set(mask_unsupported(d.replace("| 917 |", "| 920 |"), ev, context=True)[1]) == {"920", "42.4"}
    assert "42.4" in mask_unsupported(d.replace("| 합계 |", "| 기타 |"), ev, context=True)[1]
    assert "42.4" in mask_unsupported("전체 정원의 42.4%(917명)", ev, context=True)[1]


def test_big_unit_money_rounding():
    """12-29 v4 1230 요청 9 — 근거 원 단위 금액을 보인 자릿수로 반올림한 큰 단위 금액(17,520,942,513원 → 175.2억)은 근거. 반올림이 다른 값·셈 단위가
    붙은 수는 가리고, 실제 감소율 22.6% 를 22.8% 로 쓴 것도 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["구분 | 2025년 | 2026년 | 비고\n전문대학 혁신지원사업 | 13,394,942,513원 | 7,247,986,600원 | 가\n"
          "앵커 사업 | 4,126,000,000원 | 5,306,000,000원 | 나\n합계 | 17,520,942,513원 | 13,553,986,600원 | 다\n"]
    assert mask_unsupported("합계 175.2억→135.5억, 혁신지원사업 133.9억→72.5억", ev, context=True)[1] == []
    assert mask_unsupported("합계 175.3억 원", ev, context=True)[1] == ["175.3억"]
    assert mask_unsupported("합계 176억 원", ev, context=True)[1] == ["176억"]   # 정수 억은 원 단위로 다 적은 근거의 반올림만(sec31)
    assert mask_unsupported("참여 175.2만명", ev, context=True)[1] == ["175.2만"]
    assert mask_unsupported("합계는 22.8% 감소", ev, context=True)[1] == ["22.8"]



def test_ratio_formula_hundred_constant_only_in_matched_formula():
    """12-29 — 맞게 셈한 비율 식 안의 ×100·÷100 상수는 그 식 안에서만 면제. 값이 틀린 식 안의 100 은 그대로 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["입학정원 2,161 / 공학·ICT 10개 917, 정원 80 중 60"]
    assert mask_unsupported("전체 정원의 42.4%(917÷2,161×100=42.4%)", ev, context=True)[1] == []
    assert mask_unsupported("충원율 75%(60/80×100=75%)", ev, context=True)[1] == []
    assert "100" in mask_unsupported("전체 정원의 42.9%(917÷2,161×100=42.9%)", ev, context=True)[1]
    assert mask_unsupported("정원 100명 가운데 42.4%(917÷2,161×100=42.4%)", ev, context=True)[1] == ["100"]


def test_security_review_29_hundred_constant_only_in_percent_ratio():
    """12-29 보안 검토 29 — ×100 면제는 결과가 % 이고 식이 「근거 수 ÷ 근거 수 × 100」 꼴일 때만. 단위 붙은 100 항·% 아닌 결과·÷100 은
    100 까지 모든 항이 근거 수여야 한다(근거에 100 이 없으면 가림)."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["입학정원 2,161 / 공학·ICT 10개 917, 정원 80 중 60, 단가 50만원"]
    assert mask_unsupported("50만원 × 100명 = 5,000만원", ev, context=True)[1] == ["100"]
    assert "100" in mask_unsupported("917÷100=9.17%", ev, context=True)[1]
    assert "100" in mask_unsupported("60×100=6,000백만원", ev, context=True)[1]
    assert "100" in mask_unsupported("917÷2,161×100×100=4243%", ev, context=True)[1]
    assert mask_unsupported("917÷2,161×100=42.4%", ev, context=True)[1] == []
    assert mask_unsupported("60/80×100=75%", ev, context=True)[1] == []


def test_big_unit_amount_needs_unit_bearing_evidence():
    """12-29 v4 1230 요청 16 — 억·조 금액은 근거에 금액 단위가 붙은 같은 값(환산 포함)이 있어야 한다. 단위 없는 작업본 표 칸의 맨 수(8·11)로는
    받지 않고, 근거가 같은 값을 백만원으로 적었으면 더더욱 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["작업본 표33\n| 구분 | 1차 | 2차 | 3차 | 4차 | 5차 | 합계 |\n|---|---|---|---|---|---|---|\n"
          "| ② 비특성화 학과 지원 | 8 | 11 | 11 | 11 | 11 | 52 |", "자료: 비특성화 학과 지원: 52백만원"]
    d = "이 프로그램(②)의 5개년 사업비는 1차('26년) 8억원, 2~5차년도 각 11억원, 합계 52억원(5.2%)임."
    assert set(mask_unsupported(d, ev, context=True)[1]) == {"8억", "11억", "52억", "5.2"}
    assert mask_unsupported("1차 8억", ev[:1], context=True)[1] == ["8억"]
    for ok in (["사업비 8억원"], ["사업비 800백만원"], ["총 800,000,000원"]):
        assert mask_unsupported("1차 8억원", ok, context=True)[1] == [], ok


def test_whole_eok_rounding_of_full_won_amount():
    """12-29 sec31 — 정수 억은 반 단위(±0.5억) 안 근거 금액이 하나뿐이고 그것이 원 단위로 다 적은 실제 값일 때만 반올림으로 받는다.
    백만원 단위 근거·연도꼴 수(2,026백만)·반 단위 안 근거 둘·반올림이 다른 값은 가린다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["구분 | 2025년 | 2026년 | 비고\n전문대학 혁신지원사업 | 13,394,942,513원 | 7,247,986,600원 | 가\n"
          "앵커 사업 | 4,126,000,000원 | 5,306,000,000원 | 나\n합계 | 17,520,942,513원 | 13,553,986,600원 | 다\n"]
    assert mask_unsupported("2025년 175억(앵커 41억), 2026년 혁신지원 72억+앵커 53억", ev, context=True)[1] == []
    assert mask_unsupported("합계 176억", ev, context=True)[1] == ["176억"]
    assert mask_unsupported("예산 20억", ["예산 2,026백만원"], context=True)[1] == ["20억"]
    assert mask_unsupported("앵커 41억", ["가 4,126,000,000원, 나 4,090,000,000원"], context=True)[1] == ["41억"]


def test_security_review_30_31_jo_compound_and_small_money_units():
    """12-29 보안 검토 30·31 — 조는 조문 번호(「제3조」)·조 편성(「2조 편성」)만 금액이 아니고, 「8조 규모」「8조 5,000억원」 은 억과 같은 규칙.
    이어 적은 금액은 전체 값으로만 판정하고 이어진 토큰도 함께 가린다. 만·천 단위도 금액으로 읽히면 단위 붙은 근거·원 값·금액 칸만."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["규정 제3조, 학생 2조 편성\n구분 | 1차 | 2차\n지원 | 8 | 5,000"]
    assert mask_unsupported("8조 규모", ev, context=True)[1] == ["8조"]
    assert mask_unsupported("8조 5,000억원", ev, context=True)[1] == ["8조", "5,000억"]
    assert mask_unsupported("제3조 위반", ev, context=True)[1] == []
    assert mask_unsupported("학생 2조 편성", ev, context=True)[1] == []
    assert mask_unsupported("2조 편성", ev, context=True)[1] == ["2조"]   # 사람·팀 말이 없으면 금액(보안 검토 33)
    assert mask_unsupported("1억 2천만원", ["예산 1억원"], context=True)[1] == ["1억", "2천만"]
    assert mask_unsupported("1억 2천만원", ["예산 120,000,000원"], context=True)[1] == []
    assert mask_unsupported("5천만원", ["구분 | 1차\n지원 | 5"], context=True)[1] == ["5천만"]
    assert mask_unsupported("5천만원", ["예산 50,000,000원"], context=True)[1] == []


def test_money_cell_first_paragraph_number():
    """12-29 보안 검토 31 뒤 — 칸 안 여러 문단이 「 / 」 로 이어 읽힌 금액 칸(「9,000 / 상담창구· / 설명회 운영」, 소요예산(천원))은 첫 문단 수가 칸 값."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["세부 프로그램명 | 추진 내용 | 소요예산 / (천원)\n재학생 지원 | 상담 | 9,000 / 상담창구· / 설명회 운영\n교원 지원 | 연수 | 10,000"]
    assert mask_unsupported("재학생 지원 9,000천원", ev, context=True)[1] == []
    assert mask_unsupported("재학생 지원 9,000백만원", ev, context=True)[1] == ["9,000백만"]



def test_security_review_32_compound_stacked_jo_and_cells():
    """12-29 보안 검토 32 — 이어 적은 금액은 근거 금액 값과만, 쌓인 단위(천억·2천5백만)는 한 금액으로 읽어 온 값만, 못 읽으면 닫는다.
    조 편성 면제는 근거에 같은 수의 금액 아닌 조가 있거나 사람·팀 말만 가까이 있을 때. 칸 첫 문단 값은 금액 머리 열·연도꼴 아님만."""
    from zzaimy.verify.numbers import mask_unsupported
    assert mask_unsupported("1만 2천원", ["참여 12,000명"], context=True)[1] == ["1만", "2천"]
    assert mask_unsupported("1만 2천원", ["예산 12,000원"], context=True)[1] == []
    bare = ["구분 | 1차 | 2차 | 3차\n지원 | 3 | 25 | 2"]
    for d in ("3천억원", "25백억원", "2천5백만원", "2천조원", "3천억"):
        assert mask_unsupported(d, bare, context=True)[1], d
    assert mask_unsupported("3천억원", ["예산 300,000,000,000원"], context=True)[1] == []
    assert mask_unsupported("2천5백만원", ["예산 25,000,000원"], context=True)[1] == []
    assert mask_unsupported("2천5백만원", ["예산 2,500원"], context=True)[1] != []
    assert mask_unsupported("5백2천만원", ["예산 25,000,000원"], context=True)[1] != []   # 차례가 어긋나 못 읽음 — 닫는다
    ev = ["구분 | 1차\n지원 | 2 | 8"]
    assert mask_unsupported("학생 2조 편성", ev, context=True)[1] == ["2조"]   # 근거에 금액 아닌 「2조」 가 없다(보안 검토 33)
    assert mask_unsupported("예산 2조 편성", ev, context=True)[1] == ["2조"]
    assert mask_unsupported("사업비 8조씩 투자", ev, context=True)[1] == ["8조"]
    assert mask_unsupported("학생 2조 편성", ["실습은 2조 편성으로 운영"], context=True)[1] == []
    head = "세부 프로그램명 | 추진 내용 | 비고 | 소요예산 / (천원)\n"
    assert mask_unsupported("재학생 지원 9,000천원", [head + "재학생 지원 | 상담 | 가 | 9,000 / 상담창구· / 설명회 운영\n교원 지원 | 연수 | 나 | 10,000"],
                            context=True)[1] == []
    assert mask_unsupported("재학생 지원 9,000천원", [head + "재학생 지원 | 상담 | 9,000 / 상담창구 | 가\n교원 지원 | 연수 | 나 | 10,000"],
                            context=True)[1] == ["9,000천"]        # 금액 머리 열이 아닌 칸의 첫 문단
    from zzaimy.verify.numbers import _bare_cells
    assert [c[0] for c in _bare_cells(head + "재학생 지원 | 상담 | 가 | 2026 / 운영\n교원 지원 | 연수 | 나 | 10,000")] == ["10000"]   # 첫 문단이 연도꼴


def test_year_like_cell_in_money_column_is_not_money():
    """12-29 sec33 — 금액 머리 열의 쉼표 없는 연도꼴 맨 수 칸(「2026」, 칸 첫 문단도)은 금액 근거가 아니다. 쉼표로 적은 「2,026」 칸은 금액.
    본문 쪽도 큰 단위가 붙거나 쉼표로 적은 연도꼴 수(「2,026천원」)는 연도로 건너뛰지 않고 대조한다."""
    from zzaimy.verify.numbers import mask_unsupported, scaled_values
    h = "세부 프로그램명 | 추진 내용 | 비고 | 소요예산 / (천원)\n"
    for cell in ("2026", "2026 / 운영"):
        ev = [h + "재학생 지원 | 상담 | 가 | " + cell + "\n교원 지원 | 연수 | 나 | 10,000"]
        assert "2026000" not in scaled_values(ev[0])
        assert mask_unsupported("예산 2,026천원", ev, context=True)[1] == ["2,026천"], cell
        assert mask_unsupported("예산 20억", ev, context=True)[1] == ["20억"], cell
    ev = [h + "재학생 지원 | 상담 | 가 | 2,026\n교원 지원 | 연수 | 나 | 10,000"]
    assert mask_unsupported("예산 2,026천원", ev, context=True)[1] == []
    assert mask_unsupported("2026년 사업", ["가 10"], context=True)[1] == []



def test_security_review_33_compound_spacing_money_rule_and_jo():
    """12-29 보안 검토 33 — 덩이 공백은 _NUM_UNIT 과 같게, 단위 글자가 이어지는데 덩이로 못 읽으면 가림. 덩이 금액 판정은 뒤 「원」·괄호 금액 단위
    (배수는 합계에), 금액 아닌 덩이는 합계 값과 갈래로. 조 편성은 그 문장에 사람·팀 말만 있고 금액 말이 없으며, 근거에 같은 수의 금액 아닌 조가 있을 때만."""
    from zzaimy.verify.numbers import mask_unsupported
    assert mask_unsupported("1억  2천만원", ["예산 1억원"], context=True)[1] == ["1억", "2천만"]
    assert mask_unsupported("1억  2천만원", ["예산 120,000,000원"], context=True)[1] == []
    assert mask_unsupported("1만 2천 (천원)", ["예산 12,000,000원"], context=True)[1] == []         # 괄호 단위 배수를 합계에
    assert mask_unsupported("1만 2천 (천원)", ["예산 12,000원"], context=True)[1] == ["1만", "2천"]
    assert mask_unsupported("1만 2천명", ["예산 12,000원"], context=True)[1] == ["1만", "2천"]       # 근거는 금액, 본문은 사람 수
    assert mask_unsupported("1만 2천명", ["참여 12,000명"], context=True)[1] == []
    ev = ["팀 편성: 2조 편성(학생 30명)"]
    assert mask_unsupported("학생 30명을 2조 편성", ev, context=True)[1] == []
    assert mask_unsupported("학생 30명을 2조 편성, 예산 지원", ev, context=True)[1] == ["2조"]      # 같은 문장에 금액 말 — 애매하면 금액
    assert mask_unsupported("명단 2조 편성", ev, context=True)[1] == ["2조"]                     # 맨 「명」 글자는 사람 말이 아니다
    assert mask_unsupported("학생 3조 편성", ev + ["구분 | 1차\n가 | 3"], context=True)[1] == ["3조"]   # 근거 3 은 맨 수


def test_prose_total_not_exempt_when_addend_has_opposite_label():
    """글 총액 면제(12-30) — 더하는 칸이 반대 뜻 라벨의 값이면(칸이 가려지면) 그 칸에 기댄 총액도 면제하지 않는다(보안 검토 12-30)."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["| 구분 | 학과 수 | 정원(명) |", "| 비특성화 분야 | 25개 | 1,443 |", "| 특성화 분야 | 6개 | 627 |"]
    good = "정원은 모두 2,070명이다.\n| 구분 | 정원(명) |\n|---|---|\n| 비특성화 분야 | 1,443 |\n| 특성화 분야 | 627 |"
    bad = "정원은 모두 2,070명이다.\n| 구분 | 정원(명) |\n|---|---|\n| 특성화 분야 | 1,443 |\n| 비특성화 분야 | 627 |"
    assert mask_unsupported(good, ev, context=True)[1] == []
    assert "2,070" in mask_unsupported(bad, ev, context=True)[1]
