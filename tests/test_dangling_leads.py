from zzaimy.app import webhwp_agent as wa


def test_lead_then_next_numbered_item_is_dangling():
    t = "1) 충원율 및 취업률 추이는 다음과 같음\n2) 충원율이 3년 연속 100%를 유지함\n"
    assert wa.dangling_leads(t) == [("1) 충원율 및 취업률 추이는 다음과 같음", "바로 뒤가 다음 번호 항목")]


def test_lead_then_see_other_section_table():
    t = "· 연차별 목표값 연계는 다음과 같음.\n(「2.1.1. 추진배경 및 목표」의 표 참조)\n"
    assert wa.dangling_leads(t)[0][1] == "다른 절 표 참조로 미룸"


def test_lead_followed_by_table_list_or_diagram_is_fine():
    for nxt in ("<표 3> 현황", "| 구분 | 2025 |", "1) 핵심지표: 8.1%", "- 직무 매핑", "제목: 전환 구조", "① 첫째 항목"):
        assert wa.dangling_leads("성과지표는 다음과 같음\n\n" + nxt + "\n") == [], nxt


def test_no_lead_no_issue():
    assert wa.dangling_leads("1) 충원율은 100%임\n2) 취업률은 72.7%임") == []


def test_fence_with_kind_on_open_line_and_no_close_is_mended():
    from zzaimy.app import webhwp_write as ww
    b = "다. 사업 조직도\n```위계:\n- 총장\n- 사업단\n  - 지원팀\n라. 운영 규정\n1) 운영규정 마련"
    it = ww.parse_body(b)
    assert [k for k, _ in it] == ["text", "diagram", "text"]
    assert it[1][1].startswith("위계:") and "라. 운영 규정" in it[2][1]


def test_plain_fence_with_numbered_lines_is_left_alone():
    from zzaimy.app import webhwp_write as ww
    b = "앞 글\n```\n1) 첫째\n2) 둘째\n```\n뒤 글"
    assert "1) 첫째" in "\n".join(str(v) for _, v in ww.parse_body(b))
    assert all(k != "diagram" for k, _ in ww.parse_body(b))
