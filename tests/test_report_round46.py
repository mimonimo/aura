"""46차 결과보고서 시험(11-29)에서 드러난 것 — 끝 다시 읽기에서만 보이던 표끼리 합 어긋남을 쓴 자리에서."""
from zzaimy.app import doc_review as d


def _tbl(rows):
    tr = "".join("<hp:tr>" + "".join(f"<hp:tc><hp:subList><hp:p><hp:run><hp:t>{c}</hp:t></hp:run></hp:p></hp:subList></hp:tc>" for c in r) + "</hp:tr>"
                 for r in rows)
    return f"<hp:tbl>{tr}</hp:tbl>"


def test_table_total_issue_names_written_table(monkeypatch):
    """B 기본·짧게: 분기 표에 운영위원회 참석자 15명이 섞여 315 — 과제별 표 300 과 다른 것을 분기 표를 쓴 걸음에 알린다."""
    a = [["추진 과제", "운영 횟수", "참석자(명)"], ["강좌", "5", "190"], ["네트워크", "4", "83"], ["지원", "3", "27"]]
    b = [["분기", "주요 활동", "참석자(명)"], ["2분기", "x", "88"], ["3분기", "y", "90"], ["4분기", "z", "137"]]
    c = [["세목", "집행액(천원)"], ["홍보비", "9,800"], ["운영비", "22,700"]]
    monkeypatch.setattr(d, "_sections", lambda data: [("절:Ⅱ. 과제별", _tbl(a)), ("절:Ⅲ. 분기별", _tbl(b) + _tbl(c))])
    assert d._rows(d._TBL.findall(_tbl(a))[0])[1] == ["강좌", "5", "190"]
    out = d.table_total_issues(b"", 2)
    assert len(out) == 1 and "300" in out[0] and "315" in out[0] and "표1" in out[0]
    out_a = d.table_total_issues(b"", 1)
    assert len(out_a) == 1 and "표1(" in out_a[0]
    assert d.table_total_issues(b"", 3) == [] and d.table_total_issues(b"", 9) == []


def test_finish_figure_not_in_doc_is_named():
    """B 짧게: 「합계 51,600천원」 을 채웠다고 마쳤지만 작업본엔 합계가 없었다."""
    from zzaimy.app.doc_agent import unbacked_figures
    rv = "후보\n지금 문서 전체:\n세목 | 집행액(천원) | 구성비(%)\n강사료 | 11,400 | 22.1%\n운영비 | 22,700 | 44.0%"
    msg = "④사업비 집행 현황(강사료 11,400천원 22.1%, 운영비 22,700천원 44.0%, 합계 51,600천원)을 채웠습니다. 사업 기간은 확인 필요(예: 2026.3.1.)로 두었습니다."
    out = unbacked_figures(msg, rv)
    assert len(out) == 1 and "51,600" in out[0], out
    assert unbacked_figures("강사료 11,400천원을 넣었습니다.", rv) == []
    assert unbacked_figures("총 사업비 120,000천원은 확인 필요로 두었습니다. 표를 채웠습니다.", rv) == []


def test_missing_past_line_even_when_section_has_other_text():
    """46·47차 B 한번에: 예산 절에 구성비 설명 글이 있어 집행률 줄 빠짐을 못 짚었다."""
    past = [["Ⅴ. 사업비 집행 현황", "사업비는 총 67,150천원을 집행하여 집행률은 70.7%이다."]]
    sec = {"Ⅴ. 사업비 집행 현황": ["운영비가 44.0%로 가장 큰 비중을 차지함.", "집행률을 높이기 위해 분기별 집행 계획을 세움."]}
    out = d.missing_past_lines(sec, past)
    assert out and "집행률" in out[0], out
    sec2 = {"Ⅴ. 사업비 집행 현황": ["총 51,600천원을 집행하여 집행률은 총 사업비 120,000천원 대비 43.0%임."]}
    assert d.missing_past_lines(sec2, past) == []


def test_ratio_hint_names_aggregate_base_for_hand_computed_rate():
    # 48차 B 짧게: 「집행률은 42.3%」 가 막히자 「확인 필요」 로 남김 — 손셈 비율이면 aggregate_facts base 인자를 알려 준다
    from zzaimy.app.webhwp_agent import ratio_hint
    ev = ["총 사업비는 1억 2천만 원이다.", "세목 | 집행액 \n 운영비 | 22,700,000"]
    h = ratio_hint("사업비는 총 50,750천원을 집행하여 집행률은 42.3%임.", ["42.3"], ev)
    assert "base: 120000000" in h and "aggregate_facts" in h
    assert ratio_hint("참석자는 41명이다. 만족도 4.5점", ["4.5"], ev) == ""


def test_unit_column_move_suggests_column_with_same_unit():
    # 49차 A 짧게: 「24명」 이 「활동 수」 열에 들어가고 「참여 인원(명)」 열은 비었다
    from zzaimy.app.webhwp_agent import unit_column_move
    pos = {"no": 3, "r": 1, "c": 1, "heads": ["분야", "활동 수", "참여 인원(명)", "대표 성과"], "row": ["교육과정 개발", "24명", "", ""]}
    mv = unit_column_move(pos, "24명")
    assert mv["to"] == "참여 인원(명)"
    assert mv["args"] == {"table": 3, "op": "set_cells", "start": [2, 2], "values": [["", "24명"]]}
    assert unit_column_move({**pos, "c": 2, "row": ["교육과정 개발", "", "24명", ""]}, "24명") is None
    assert unit_column_move(pos, "4") is None


def test_steady_draft_does_not_clear_or_restream_shown_answer():
    # 시연2: 끝맺음이 점검에 걸려 다시 쓸 때마다 답이 지워지고 처음부터 다시 흘렀다
    from zzaimy.app.doc_agent import steady_draft
    seen = []
    put = steady_draft(seen.append)
    put(""); put("작업본을 만들"); put("작업본을 만들었습니다.")
    put(""); put("작업본을"); put("작업본을 만들었습니다. 다음")
    assert seen == ["", "작업본을 만들", "작업본을 만들었습니다.", "작업본을 만들었습니다. 다음"]
