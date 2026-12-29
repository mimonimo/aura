from zzaimy.app import diagram


def test_kindless_share_lines_become_donut():
    t = ("정원 감축 및 학과구조 개편 104백만원(1.04%)\n특성화분야 집중 육성 및 교육혁신 6,436백만원(64.36%)\n"
         "특성화분야 학생 진로 및 취업지원 944백만원(9.44%)\n사업운영 및 관리 2,516백만원(25.16%)")
    sp = diagram.parse(t)
    assert sp and sp["sections"][0]["kind"] == "donut" and len(sp["sections"][0]["items"]) == 4
    assert sp["sections"][0]["items"][1]["parts"] == ["특성화분야 집중 육성 및 교육혁신", "6,436백만원(64.36%)"]


def test_share_lines_not_summing_to_100_stay_unparsed():
    assert diagram.parse("가 학과 취업률 70%\n나 학과 취업률 80%") is None


def test_share_lines_long_whitespace_is_fast():
    import time
    t0 = time.time()
    diagram._share_lines(("가" + " " * 5000 + "1") + "\n" + ("나" + " \t" * 3000 + "2.3.4.5"))
    assert time.time() - t0 < 1.0
