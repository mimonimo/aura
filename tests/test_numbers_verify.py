

def test_fix_calculations_leaves_tail_of_longer_chain_alone():
    """셈의 꼬리만 읽고 맞는 값을 틀린 값으로 바꾸던 일(12-27 규정 QA: 800,000→40, 28→9, 33.3→1, 4.5→0, 1,200만→1,200)."""
    from zzaimy.verify.numbers import fix_calculations as f
    for t in ("20,000원(근거 확인 필요)/일 × 주5일 × 8주 = 800,000원",
              "(60−40) × 1.0 + 40 × 0.2 = 28명",
              "50점 × 8/12 = 약 33.3점",
              "9명의 1/2 = 4.5",
              "세 항목 합산(300+300+600=1,200만 원)"):
        assert f(t) == (t, []), t
    assert f("월 500만 원 × 75% × 12개월 = 6,750만 원")[1] == ["6,750만 → 4,500만"]
    assert f("3 × 4 = 13")[1] == ["13 → 12"]


def test_supported_calcs_needs_readable_and_correct_formula():
    """끝까지 못 읽은 셈·틀린 셈의 결과는 근거 있는 값으로 보지 않는다(보안 검토 12-27)."""
    from zzaimy.verify.numbers import supported_calcs as s
    ev = ["단가 3명, 4개 기준"]
    assert s("3 × 4 = 12", ev) == ["3 × 4 = 12"]
    assert s("3 × 4 = 13", ev) == []
    assert s("(9 - 3) × 3 × 4 = 72", ["3 4"]) == []


def test_labelled_operand_chain_is_not_rewritten():
    """「배점 50점 × 수행월 8 / 12 = 약 33.3점」 — 연산 기호 뒤 이름 말과 띄어쓰기가 있어도 긴 셈의 꼬리(8/12)만 셈해 고치지 않는다(12-27)."""
    from zzaimy.verify.numbers import fix_calculations
    s = "배점 50점 × 수행월 8 / 12 = 약 33.3점"
    assert fix_calculations(s) == (s, [])


def test_fix_calculations_skips_shorthand_period_rate():
    """「월 50만 + 600만 = 1,200만」 은 월 단가 × 12 를 줄여 쓴 셈 — 650만 으로 고쳐 결론을 뒤집지 않는다(12-30 규정 QA 889-3)."""
    from zzaimy.verify.numbers import fix_calculations
    for t in ("현재 안(월 50만 + 600만 = 1,200만 원)은 한도를 넘는다. 합산 1,200만 원",
              "매월 30만 원 + 성과급 100만 원 = 460만 원", "일당 8만 원 + 20만 원 = 180만 원"):
        assert fix_calculations(t) == (t, [])
    assert fix_calculations("월 50만 원 × 12개월 + 600만 원 = 1,300만 원")[1] == ["1,300만 → 1,200만"]
    assert fix_calculations("500만 원 + 600만 원 = 1,200만 원")[1] == ["1,200만 → 1,100만"]


def test_prose_total_of_following_table_column_1230():
    """표 바로 앞 「총 N」 이 그 표 한 열 자료 행의 합이면 셈한 값(12-30 v4 1231 요청 29) — 다른 값은 그대로 막는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["비목명 | 예산(백만원) | 산출내역", "기업 지원·협력 활동비 | 5 | 매칭 프로그램 : 1회×5백만원 = 5백만원",
          "개발운영비 | 3 | 추수지도 출장비 : 30회×0.1백만원 = 3백만원", "성과 활용·확산 지원비 | 20 | 성과 공유 : 5식×4백만원 = 20백만원"]
    body = ("프로그램2의 2차년도 예산은 총 28백만원이다.\n| 비목 | 금액(백만원) |\n|---|---|\n"
            "| 기업 지원·협력 활동비 | 5 |\n| 개발운영비 | 3 |\n| 성과 활용·확산 지원비 | 20 |")
    assert "28백만" not in mask_unsupported(body, ev, context=True)[1]
    assert "29백만" in mask_unsupported(body.replace("28백", "29백"), ev, context=True)[1]
    assert "28백만" in mask_unsupported("예산은 총 28백만원이다.", ev, context=True)[1]
    # 단위가 다르면(열은 백만원, 글은 천원) 면제 없음 — 보안 검토 12-30
    assert "28천" in mask_unsupported(body.replace("28백만원", "28천원"), ev, context=True)[1]
    # 더하는 칸이 근거에 없으면(지어낸 행) 합계도 면제 없음
    bad = body.replace("| 20 |", "| 20 |\n| 지어낸 비목 | 7 |").replace("28백", "35백")
    assert "35백만" in mask_unsupported(bad, ev, context=True)[1]
    # 단위 앞머리만 같으면(열 「천」, 글 「천만원」) 면제 없음
    th = body.replace("금액(백만원)", "금액(천)").replace("28백만원", "28천만원")
    assert "28천만" in mask_unsupported(th, ev, context=True)[1]
    for odd in ("28천만 원", "28천 만원", "28천만원"):        # 열은 「천」, 글은 천만 — 면제 없음
        assert "28" in " ".join(mask_unsupported(body.replace("금액(백만원)", "금액(천)").replace("28백만원", odd), ev, context=True)[1])
    # 열 단위를 알 수 없으면 면제 없음
    nounit = body.replace("금액(백만원)", "금액")
    assert "28백만" in mask_unsupported(nounit, ev, context=True)[1]


def test_chained_calcs_with_slash_separator_are_supported():
    """「a × 12개월 = b / b + c = d / d − e = f」 — 맞게 이은 셈의 결과는 근거 있는 값(12-30 규정 QA 889-3)."""
    from zzaimy.verify.numbers import flag_unsupported, fix_calculations
    ev = ["합산액은 연간 1인당 최대 1,000만 원", "보직수당 월 50만 원, 성과급 600만 원"]
    t = "- 셈: 50만 원 × 12개월 = 600만 원 / 600만 원 + 600만 원 = 1,200만 원 / 1,200만 원 − 1,000만 원 = 200만 원 초과"
    assert flag_unsupported(t, ev)[1] == []
    assert fix_calculations(t)[1] == []
    assert "1,500만" in flag_unsupported(t.replace("= 1,200만 원 /", "= 1,500만 원 /"), ev)[1]
    assert "700만" in flag_unsupported("50만 원 × 12개월 = 600만 원 / 600만 원 + 700만 원 = 1,300만 원", ev)[1]
    assert "13" in flag_unsupported("50만 원 × 13개월 = 650만 원", ev)[1]
    # 띄운 「 / 」 를 나눗셈으로 읽어 결과를 바꾸지 않는다
    assert fix_calculations("= 600만 원 / 600만 원 + 600만 원 = 1,100만 원")[1] == []


def test_chained_calcs_security_cases():
    """보안 검토 12-30: 나눔 앞 수·달력 단위 섞기·결과 이어 붙이기로 근거 없는 수가 통과하지 않는다."""
    from zzaimy.verify.numbers import flag_unsupported
    ev = ["합산액은 연간 1인당 최대 1,000만 원", "보직수당 월 50만 원, 성과급 600만 원"]
    assert "999만" in flag_unsupported("총 999만 원 / 600만 원 + 600만 원 = 1,200만 원", ev)[1]
    assert "12" in flag_unsupported("50만 원 × 12시간 × 12개월 = 7,200만 원", ev)[1] or \
        "7,200만" in flag_unsupported("50만 원 × 12시간 × 12개월 = 7,200만 원", ev)[1]
    # 앞 결과 「1,200만」 이 「200」 을 근거로 만들지 않는다
    got = flag_unsupported("- 셈: 600만 원 + 600만 원 = 1,200만 원 / 200 × 3 = 600", ev)[1]
    assert "200" in got


def test_chained_calcs_need_whole_value_match():
    """보안 검토 12-30: 근거 「6,000만」 의 글자 일부(600)나 단위 잘림(백만→백)으로 피연산자가 근거가 되지 않는다."""
    from zzaimy.verify.numbers import flag_unsupported
    ev = ["예산 6,000만 원, 한도 1,000만 원"]
    assert "600만" in flag_unsupported("600만 원 + 600만 원 = 1,200만 원", ev)[1]
    assert "7백만" in flag_unsupported("7백만 원 + 3백만 원 = 1,000만 원", ["한도 1,000만 원, 3백만 원"])[1]


def test_scaled_amount_stated_in_evidence_not_unit_mismatch():
    """근거가 「총 100억」 을 적었으면 다른 표 금액 아닌 칸의 맨수 100 때문에 「100억 원」 을 막지 않는다(12-30 v4 1232 요청 4)."""
    from zzaimy.verify.numbers import mask_unsupported
    A = "5개년 예산(총 100억): 지표·예산 엑셀 숫자"
    B = "장학금 | - | - | 100 | 5.0 | 200 | 10.0"
    assert mask_unsupported("5개년 총 100억 원 규모", [A, B], context=True)[1] == []
    assert mask_unsupported("장학금 예산 100만 원", [B], context=True)[1] == ["100만"]
    assert mask_unsupported("총 200억 원", [A, B], context=True)[1] == ["200억"]


def test_chained_calcs_unknown_count_operand_flagged():
    """보안 검토 12-30: 근거에 없는 개수(7개·37개)를 곱한 셈 결과는 근거가 되지 않는다."""
    from zzaimy.verify.numbers import flag_unsupported, supported_calcs
    ev = ["단가 50만 원"]
    assert supported_calcs("50만 원 × 7개 = 350만 원", ev) == []      # 7 같은 작은 개수는 관문의 원래 규칙대로(여기서 근거로 올리지 않음)
    assert supported_calcs("50만 원 × 37개 = 1,850만 원", ev) == []
    assert "37" in flag_unsupported("50만 원 × 37개 = 1,850만 원", ev)[1]


def test_scaled_count_not_money_keeps_unit_mismatch():
    """보안 검토 12-30: 근거 「방문객 100만 명」 은 금액이 아니다 — 맨수 100 칸과 함께 있어도 「100만 원」 을 통과시키지 않는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["방문객 100만 명", "장학금 | - | - | 100 | 5.0 | 200 | 10.0"]
    assert mask_unsupported("행사 예산 100만 원", ev, context=True)[1] == ["100만"]
    assert mask_unsupported("행사 예산 100만 원", ["방문객 100만 명 다녀감"], context=True)[1] == ["100만"]


def test_scaled_amount_needs_real_money_context():
    """보안 검토 12-30: 「인원」 의 원·괄호 셈 단위는 돈 근거가 아니다."""
    from zzaimy.verify.numbers import mask_unsupported, _scaled_amounts
    cell = "장학금 | - | - | 100 | 5.0"
    assert _scaled_amounts(["참여 인원 100만"]) == frozenset()
    assert _scaled_amounts(["예산 심의 참석 100만(명)"]) == frozenset()
    assert _scaled_amounts(["총 100만 원"]) and _scaled_amounts(["예산(총 100억)"])
    assert mask_unsupported("행사 예산 100만 원", ["참여 인원 100만", cell], context=True)[1] == ["100만"]


def test_compound_amount_rounded_to_last_unit_and_full_won():
    """이어 적은 원 금액 — 끝 자리(만)까지 반올림한 값, 원 자리 끝 토큰까지 적은 값은 근거 금액과 같게 본다(12-30 v4 1232 요청 9).
    반 단위 밖·사람 수 단위·홀로 쓴 끝 토큰은 그대로 막는다."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["전문대학 혁신지원사업 | 13,394,942,513원 | 7,247,986,600원 / 앵커 사업 | 4,126,000,000원"]
    assert mask_unsupported("혁신지원 133억 9,494만 원+앵커 41억 2,600만 원", ev, context=True)[1] == []
    assert mask_unsupported("혁신지원 72억 4,799만 원", ev, context=True)[1] == []
    assert mask_unsupported("혁신지원 133억 9,494만 2,513원", ev, context=True)[1] == []
    assert mask_unsupported("혁신지원 133억 9,496만 원", ev, context=True)[1]
    assert mask_unsupported("혁신지원 133억 9,494만 2,514원", ev, context=True)[1]
    assert mask_unsupported("혁신지원 2,513원", ev, context=True)[1] == ["2,513"]
    assert mask_unsupported("참여 72억 4,799만 명", ev, context=True)[1]
