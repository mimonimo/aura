from fractions import Fraction
from zzaimy.app import calc_tool as ct


def test_honorary_retirement_chain():
    lines, errs = ct.run([
        {"name": "잔여월수", "expr": "months(2026-08-31, 2031-08-31)"},
        {"name": "정년일", "expr": "add_years(1966-03-15, 65)"},
        {"name": "수당", "expr": "7,000,000 × 75% × {잔여월수}"},
    ])
    assert not errs
    assert lines[0].endswith("60개월(5년 0개월)")
    assert "2031년 3월 15일" in lines[1]
    assert lines[2].endswith("315,000,000원(3억 1,500만 원)")


def test_korean_units_and_fraction():
    lines, _ = ct.run([{"name": "a", "expr": "525만 × 60"}, {"name": "b", "expr": "1억 5,000만 + 3,000만"},
                       {"name": "c", "expr": "1 / 3"}])
    assert lines[0].endswith("315,000,000(3억 1,500만)")   # 단위 없는 이름 — 모델이 3,150만으로 틀린 셈
    assert lines[1].endswith("180,000,000(1억 8,000만)")
    assert lines[2].endswith("0.3333")


def test_rejects_code_and_unknown_names():
    _, errs = ct.run([{"name": "x", "expr": "__import__('os').system('ls')"}, {"name": "y", "expr": "{없음} × 2"}])
    assert len(errs) == 2


def test_months_with_rest_days():
    lines, _ = ct.run([{"name": "m", "expr": "months(2026년 9월 15일, 2031년 8월 31일)"}])
    assert "59개월 16일" in lines[0]


def test_agent_prompt_and_tool_registered():
    from pathlib import Path
    src = Path("src/zzaimy/app/main.py").read_text()
    assert 'doc_agent.Tool("calc"' in src and "[코드가 셈한 값" in src
    from zzaimy.app import doc_agent
    assert "calc 로 셈하고 answer_question" in Path(doc_agent.__file__).read_text()


def test_caps_growth_and_length():
    items = [{"name": "a", "expr": "999999999999999"}] + [{"name": f"b{i}", "expr": "{a} × {a} × {a}"} for i in range(1)]
    items += [{"name": "c", "expr": "{b0} × {b0} × {b0} × {b0}"}, {"name": "d", "expr": "{c} × {c} × {c}"}]
    lines, errs = ct.run(items)
    assert errs and "너무" in " ".join(errs)
    _, errs = ct.run([{"name": "x", "expr": "1+" * 1500 + "1"}])
    assert errs


def test_numbers_must_come_from_evidence():
    ev = "월 보수 700만 원, 잔여 기간에 75%를 곱한다"
    lines, errs = ct.run([{"name": "수당", "expr": "7,000,000 × 75% × 60"}], evidence=ev)
    assert errs and "60" in errs[0] and not lines                     # 60 은 근거에 없다
    lines, errs = ct.run([{"name": "m", "expr": "months(2026-08-31, 2031-08-31)"},
                          {"name": "수당", "expr": "7,000,000 × 75% × {m}"}], evidence=ev + " 2026-08-31 2031-08-31")
    assert not errs and lines[1].endswith("315,000,000원(3억 1,500만 원)")
    _, errs = ct.run([{"name": "x", "expr": "123456 × 2"}], evidence=ev)
    assert errs


def test_money_result_passes_numbers_gate():
    from zzaimy.verify.numbers import flag_unsupported
    lines, _ = ct.run([{"name": "명예퇴직수당", "expr": "7000000 * 0.75 * 60"}, {"name": "인원", "expr": "12 × 3", "unit": "명"}])
    assert lines[0].endswith("315,000,000원(3억 1,500만 원)") and lines[1].endswith("36명")
    ev = "질문\n[코드가 셈한 값]\n" + "\n".join(lines)
    assert flag_unsupported("수당은 **3억 1,500만 원**(315,000,000원), 36명", [ev])[1] == []


def test_self_supplied_evidence_and_odd_forms_rejected():
    ev = "월 보수 700만 원"
    # 이름에 수를 적어 근거를 만들 수 없다
    _, errs = ct.run([{"name": "가짜 999999", "expr": "7,000,000 × 1"}, {"name": "y", "expr": "999999 × 2"}], evidence=ev)
    assert errs and "999999" in errs[0]
    # 지수·밑줄·16진 꼴은 셈하지 않는다
    for e in ("1e9", "1_000_000", "0o17"):   # 0x10 은 x 를 곱하기로 읽어 0×10 — 대조와 셈이 같다
        assert ct.run([{"name": "z", "expr": e}])[1]
    # 단위는 정해 둔 것만 — 수 크기 글자로 값을 꾸밀 수 없다
    lines, _ = ct.run([{"name": "n", "expr": "3", "unit": "억 원"}, {"name": "m", "expr": "3", "unit": "명"}])
    assert lines[0].endswith("= 3") and lines[1].endswith("= 3명")


def test_computed_values_carry_to_next_call():
    made = set()
    ct.run([{"name": "정년일", "expr": "add_years(1966-03-15, 65)"}], evidence="1966년 3월 15일생, 정년 65세", out_vals=made)
    _, errs = ct.run([{"name": "m", "expr": "months(2026-08-31, 2031-08-31)"}], evidence="2026년 8월 31일", allowed=made)
    assert not errs


def test_one_tokenizer_for_check_and_eval():
    ev = "월 보수 700만 원 2026-08-31"
    # 날짜 모양을 셈 식에 끼워 넣어도 모든 수를 대조한다(날짜 예외는 날짜 자리에만)
    _, errs = ct.run([{"name": "x", "expr": "2031-08-31 × 1000000"}], evidence=ev)
    assert errs and "2031" in errs[0]
    for e in (".5e9", "5.", "1..2", "1,0000"):
        assert ct.run([{"name": "z", "expr": e}], evidence=ev)[1], e
    # 이름의 수는 지워져 결과 줄·근거에 남지 않는다
    lines, _ = ct.run([{"name": "수당 999,999원", "expr": "7,000,000 × 1"}], evidence=ev)
    assert "999" not in lines[0] and lines[0].startswith("수당 원 =") or lines[0].startswith("수당")
    assert ct.run([{"name": "a", "expr": "(1 + 2"}])[1] and ct.run([{"name": "a", "expr": "1 +"}])[1]


def test_fourth_review_round():
    import time
    t = time.time()
    ct.numbers_in("1," * 20000 + "1")                    # 긴 수 덩이도 빠르게
    assert time.time() - t < 1
    ev = "월 보수 700만 원, 지급률 75퍼센트, 정원 75"
    assert ct.numbers_in("정원 75") == {75}              # 그냥 수는 100배·100분의 1을 근거로 치지 않는다
    assert {Fraction(3, 4), 75} <= ct.numbers_in("75퍼센트")
    # 작은 상수끼리만 곱해 큰 수 만들기 금지
    assert ct.run([{"name": "x", "expr": "12 × 12 × 12 × 12"}], evidence=ev)[1]
    # 수에 붙지 않은 수 크기 글자는 거절(셈과 대조가 다른 값을 보지 않게)
    assert ct.run([{"name": "x", "expr": "700 × 억 × 2"}], evidence=ev)[1]
    assert ct.run([{"name": "x", "expr": "700 만원 × 2"}], evidence=ev)[0][0].endswith("14,000,000원(1,400만 원)")   # 빈칸 둔 만도 같은 값
    lines, errs = ct.run([{"name": "x", "expr": "700만원 × 75%"}], evidence=ev)
    assert not errs and lines[0].endswith("5,250,000원(525만 원)")


def test_timing_hint_when_raw_computed_date_is_used():
    ev = "제5조(교원정년) 교원의 정년은 만 65세로 하고, 정년으로 인한 퇴직의 시기는 정년이 되는 날이 속하는 학기의 말일로 한다."
    raw = [{"name": "정년일", "expr": "add_years(1966-03-31, 65)"}, {"name": "m", "expr": "months(2026-08-31, 2031-03-31)"}]
    assert "학기의 말일" in ct.timing_hint(raw, ev)
    fixed = [{"name": "정년일", "expr": "add_years(1966-03-31, 65)"}, {"name": "m", "expr": "months(2026-08-31, 2031-08-31)"}]
    assert ct.timing_hint(fixed, ev + " 제1학기 : 3월 1일부터 8월 31일 까지") == ""   # 학기 정의도 찾은 뒤면 알림 없음
    assert ct.timing_hint(raw, "정년은 만 65세로 한다.") == ""


def test_small_constants_and_today_do_not_ground():
    ev = "기준일 2026-12-31, 월 보수 700만 원"
    assert ct.run([{"name": "x", "expr": "12 × 12 × 12"}], evidence=ev)[1]            # 12 는 근거에 있어도 작은 상수
    lines, errs = ct.run([{"name": "a", "expr": "3 × 4"}, {"name": "b", "expr": "{a} × {a} × {a} × 1000"}], evidence=ev)
    assert errs and "b" in errs[-1]                                                     # 근거 없는 결과를 불러도 근거가 아니다
    # 「올해」 연도는 날짜 자리에만
    lines, errs = ct.run([{"name": "m", "expr": "months(2026-08-31, 2040-08-31)"}], evidence="1966년생 65세", years={2026})
    assert errs and "2040" in errs[0]
    assert ct.run([{"name": "x", "expr": "2026 × 1000"}], evidence="월 보수 700만 원", years={2026})[1]


def test_year_from_evidence_year_plus_age():
    ev = "1966년 3월생, 교원의 정년은 만 65세로 하고 학기의 말일로 한다. 2026년 8월 31일 퇴직"
    _, errs = ct.run([{"name": "m", "expr": "months(2026-08-31, 2031-08-31)"}], evidence=ev)
    assert errs and "add_years" in errs[0]                          # 셈하지 않은 연도는 근거가 아니다 — 먼저 add_years
    lines, errs = ct.run([{"name": "정년일", "expr": "add_years(1966-03-01, 65)"},
                          {"name": "m", "expr": "months(2026-08-31, 2031-08-31)"}], evidence=ev)
    assert not errs and lines[1].endswith("60개월(5년 0개월)")


def test_timing_hint_asks_for_term_definition():
    ev = "교원의 정년은 만 65세로 하고, 정년으로 인한 퇴직의 시기는 정년이 되는 날이 속하는 학기의 말일로 한다."
    items = [{"name": "기준일", "expr": "2031-02-28"}, {"name": "m", "expr": "months(2026-08-31, 2031-02-28)"}]
    h = ct.timing_hint(items, ev)
    assert "학기" in h and "시작·끝" in h
    ev2 = ev + " 제8조(학기) 제1학기 : 3월 1일부터 8월 31일 까지 제2학기 : 9월 1일부터 다음해 2월말일 까지"
    assert ct.timing_hint(items, ev2) == ""


def test_fix_calculations_reads_bold_results():
    from zzaimy.verify.numbers import fix_calculations
    out, fixed = fix_calculations("> 700만 원 × 75% × 54개월 = **267,750,000원 (약 2억 6,775만 원)**\n| A | **2억 6,775만 원** |")
    assert "283,500,000원" in out and "2억 8,350만" in out and "2억 6,775만" not in out and fixed


def test_fix_calculations_whole_amount_only_and_keeps_power():
    from zzaimy.verify.numbers import fix_calculations
    out, _ = fix_calculations("700만 원 × 75% × 54개월 = 267,750,000원(2억 6,775만 원). 다른 값 12억 2억 6,775만 원은 그대로")
    assert "12억 2억 6,775만" in out
    out, _ = fix_calculations("2**3 = 8")
    assert out == "2**3 = 8"


def test_chain_intermediate_value_is_supported():
    from zzaimy.verify.numbers import flag_unsupported
    ev = "월 봉급 700만 원\n별표: 월보수액 × 75％ × 잔여월수\n[코드가 셈한 값]\n- 정년잔여월수 = 60개월(5년 0개월)\n- 명예퇴직수당 = 315,000,000원(3억 1,500만 원)"
    ans = "- 수당 = 700만 원 × 75% × 60개월\n- = 525만 원 × 60개월\n- = **315,000,000원 (3억 1,500만 원)**"
    out, bad = flag_unsupported(ans, [ev])
    assert bad == [] and "근거 확인 필요" not in out
    # 근거 없는 수가 둘이면 그대로 표시한다
    out, bad = flag_unsupported("- 수당 = 999만 원 × 77개월 = 315,000,000원(3억 1,500만 원)", [ev])
    assert bad


def test_chain_intermediate_needs_exact_value_and_positive_grounding():
    from zzaimy.verify.numbers import implied_operands
    ev = ["월 봉급 700만 원, 지급률 75％\n명예퇴직수당 = 315,000,000원(3억 1,500만 원)\n정년잔여월수 = 60개월"]
    assert implied_operands("수당 = 700만 원 × 75% × 60개월\n= 525만 원 × 60개월\n= 3억 1,500만 원", ev) == ["525만 원"]
    # 0.5% 안이지만 정확한 값(525만)이 아닌 수는 근거로 보지 않는다
    assert implied_operands("= 526만 원 × 60개월 = 315,000,000원", ev) == []
    # 끝 값이 근거에 없으면 아무것도 인정하지 않는다
    assert implied_operands("= 999만 원 × 60개월 = 599,400,000원", ev) == []
    # 다른 마디 수가 근거에 없으면(표시만 없을 뿐인 작은 수 포함) 인정하지 않는다
    assert implied_operands("= 5,250만 원 × 6 = 315,000,000원", ev) == []
    # 거친 배율의 반 칸(500만) 안이라도 값이 다르면 인정하지 않는다
    assert implied_operands("= 1천만 원 × 60개월 = 315,000,000원", ev) == []
