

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
