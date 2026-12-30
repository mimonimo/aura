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
    assert lines[2].endswith("315,000,000(3억 1,500만)")


def test_korean_units_and_fraction():
    lines, _ = ct.run([{"name": "a", "expr": "525만 × 60"}, {"name": "b", "expr": "1억 5,000만 + 3,000만"},
                       {"name": "c", "expr": "1 / 3"}])
    assert lines[0].endswith("315,000,000(3억 1,500만)")   # 모델이 3,150만으로 틀린 셈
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
