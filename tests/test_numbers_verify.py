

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
