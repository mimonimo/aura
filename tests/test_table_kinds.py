"""표 갈래 가리기·갈래별 디자인 입히기·담당자 지정 — export/table_kinds, app/table_styles, webhwp_style.style_table(kind)."""
from __future__ import annotations

import io
import re
import zipfile

import pytest

from zzaimy.app import table_styles as ts
from zzaimy.app import webhwp_style as ws
from zzaimy.export import table_kinds as tk

SCHEDULE = [["구분", "추진 내용", "기간"], ["1단계", "수요 조사", "2026.3.~2026.5."], ["2단계", "시범 운영", "6~8월"]]
GANTT = [["추진 과제", "3월", "4월", "5월", "6월"], ["교육과정 개발", "●", "●", "", ""], ["현장실습", "", "●", "●", "●"]]
BUDGET = [["비목", "금액(천원)", "산출 근거"], ["인건비", "24,000", "2명"], ["운영비", "8,500", "회의"], ["합계", "32,500", ""]]
STATS = [["학과", "재학생(명)", "졸업생(명)", "취업률"], ["기계과", "320", "98", "77.6%"], ["전기과", "280", "85", "81.2%"]]
ROLES = [["성명", "소속", "역할"], ["홍길동", "기획처", "사업 총괄"], ["김영희", "산학협력단", "예산 집행"]]
COMPARE = [["구분", "현행", "개선"], ["운영 주체", "학과별 분산 운영", "사업단 통합 운영"], ["평가 주기", "연 1회", "학기별 2회"]]
SUMMARY = [["사업명", "지역 산업 연계 실무 인재 양성"], ["사업 기간", "2026.3.1.~2027.2.28."], ["주관 부서", "산학협력단"]]
LISTED = [["번호", "프로그램", "내용"], ["1", "현장실습", "지역 협약 기업과 연계해 학기 중 4주간 현장실습을 운영함"],
          ["2", "멘토링", "기업 실무자를 멘토로 위촉해 학생 프로젝트를 월 1회 점검함"]]


@pytest.mark.parametrize("rows,kind", [(SCHEDULE, "schedule"), (GANTT, "schedule"), (BUDGET, "budget"), (STATS, "stats"),
                                       (ROLES, "roles"), (COMPARE, "compare"), (SUMMARY, "summary"), (LISTED, "list")])
def test_classify(rows, kind):
    assert tk.classify(rows)[0] == kind


def test_value_types():
    assert [tk.value_type(v) for v in ("3.5", "2025.3.", "3~6월", "1,200", "80%", "○", "12명", "홍길동")] == \
        ["number", "date", "date", "money", "percent", "symbol", "number", "label"]
    # 2열 표 첫 행이 「라벨 | 긴 값」 이면 머리줄이 아니다(요약표), 「구분 | 내용」 이면 머리줄
    assert tk.head_rows_of(SUMMARY) == 0 and tk.head_rows_of([["구분", "내용"], ["a", "b"]]) == 1


def _prof(kind: str, n: int = 40, docs: int = 10, **vals) -> dict:
    v = {k: {"mode": m, "share": 0.8, "n": n} for k, m in vals.items()}
    return {"kinds": {kind: {"n": n, "docs": docs, "values": v}}, "all": {"n": n, "docs": docs, "values": {}}}


def test_mined_design_needs_enough_samples():
    prof = _prof("budget", **{"head_fill:family": "#F2F2F2", "align:money": "RIGHT", "outer_lr": "none"})
    d = ts.design("budget", prof)
    assert d["head_fill"] == "#F2F2F2" and d["align"]["money"] == "RIGHT" and d["outer_lr"] == "none"
    # 표본이 적거나 한두 문서에서만 왔으면 기본값
    assert ts.design("budget", _prof("budget", n=5, **{"head_fill:family": "#F2F2F2"}))["head_fill"] == tk.BASE["head_fill"]
    assert ts.design("budget", _prof("budget", docs=1, **{"head_fill:family": "#F2F2F2"}))["head_fill"] == tk.BASE["head_fill"]
    # 정렬의 양쪽·배분은 왼쪽으로(좁은 칸에서 글자 사이가 벌어지지 않게)
    assert ts.design("list", _prof("list", **{"align:long": "JUSTIFY"}))["align"]["long"] == "LEFT"


def test_fill_family():
    assert [ts.fill_family(c) for c in ("#F2F2F2", "#D8D8D8", "#E0E5FA", "#FFFFCC", "none")] == ["gray", "gray", "blue", "yellow", "none"]


# ── 입히기 ──

def _doc(rows):
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    base = wt.build(wt.GRANT["budget_change"])
    data, _ = eo.table_insert(base, {"values": rows, "at": {"end": True}})
    return data


def _last_table(data: bytes) -> tuple[str, str]:
    z = zipfile.ZipFile(io.BytesIO(data))
    sec = z.read("Contents/section0.xml").decode()
    return list(ws._TBL.finditer(sec))[-1].group(0), z.read("Contents/header.xml").decode()


def _align_of(tbl: str, hdr: str, text: str) -> str:
    tc = next(m.group(0) for m in ws._TC.finditer(tbl) if ws._text(m.group(0)) == text)
    pp = re.search(r'paraPrIDRef="(\d+)"', tc).group(1)
    body = re.search(rf'<hh:paraPr\b[^>]*\bid="{pp}"[^>]*>.*?</hh:paraPr>', hdr, re.S).group(0)
    return re.search(r'<hh:align\b[^>]*horizontal="(\w+)"', body).group(1)


def _fill_of(tbl: str, hdr: str, text: str) -> str:
    tc = next(m.group(0) for m in ws._TC.finditer(tbl) if ws._text(m.group(0)) == text)
    bf = re.search(r'borderFillIDRef="(\d+)"', tc).group(1)
    body = re.search(rf'<hh:borderFill\b[^>]*\bid="{bf}"[^>]*>.*?</hh:borderFill>', hdr, re.S).group(0)
    m = re.search(r'faceColor="(#[0-9A-Fa-f]{6})"', body)
    return m.group(1).upper() if m else "none"


def test_insert_applies_kind_design(monkeypatch):
    prof = _prof("budget", **{"head_fill:family": "#F2F2F2", "align:money": "RIGHT", "total_fill:family": "none",
                              "outer_lr": "none", "outer_tb": "0.4 mm"})
    monkeypatch.setattr(ts, "current", lambda: prof)
    tbl, hdr = _last_table(_doc(BUDGET))
    assert _fill_of(tbl, hdr, "비목") == "#F2F2F2"                 # 캔 머리줄 음영
    assert _align_of(tbl, hdr, "24,000") == "RIGHT"                  # 금액 오른쪽
    assert _fill_of(tbl, hdr, "합계") == "none"                      # 합계 행 음영 없음(캔 값), 굵게는 기본
    # 좌우 열린 표 — 첫 열 칸의 왼쪽 선이 없다
    tc = next(m.group(0) for m in ws._TC.finditer(tbl) if ws._text(m.group(0)) == "인건비")
    bf = re.search(r'borderFillIDRef="(\d+)"', tc).group(1)
    body = re.search(rf'<hh:borderFill\b[^>]*\bid="{bf}"[^>]*>.*?</hh:borderFill>', hdr, re.S).group(0)
    assert 'leftBorder type="NONE"' in body


def test_summary_table_labels_and_no_head(monkeypatch):
    monkeypatch.setattr(ts, "current", lambda: {})
    tbl, hdr = _last_table(_doc(SUMMARY))
    # 기본값: 머리줄 없음, 라벨 열 음영(요약표), 첫 행 값 칸은 음영 없음
    assert _fill_of(tbl, hdr, "사업명") == tk.default_design("summary")["label_fill"].upper()
    assert _fill_of(tbl, hdr, "지역 산업 연계 실무 인재 양성") == "none"


def test_user_values_override_kind(monkeypatch):
    prof = _prof("budget", **{"head_fill:family": "#F2F2F2", "align:money": "CENTER"})
    monkeypatch.setattr(ts, "current", lambda: prof)
    data = _doc(BUDGET)
    no = ws.tables(data)[-1]["no"]
    out = ws.apply(data, [no], {"kind": "auto", "head_fill": ws.color_value("파란색"), "num_align": "RIGHT", "font_pt": 9.0,
                                "table_align": "CENTER"})
    tbl, hdr = _last_table(out)
    assert _fill_of(tbl, hdr, "비목") == ws.NAMED_FILLS["파란색"]
    assert _align_of(tbl, hdr, "8,500") == "RIGHT"                   # 담당자 지정이 캔 값(가운데)에 앞선다
    assert 'horzAlign="CENTER"' in tbl
    assert 'height="900"' in hdr                                     # 9pt
    # kind=none 이면 학교 표 공통 기본(머리 #E5E5E5)
    tbl2, hdr2 = _last_table(ws.apply(data, [no], {"kind": "none"}))
    assert _fill_of(tbl2, hdr2, "비목") == "#E5E5E5"


def test_color_value_unknown_is_none():
    assert ws.color_value("연두색") == "#E2EFDA" and ws.color_value("abc") is None and ws.color_value("없음") == "none"


def test_column_weights_follow_types():
    d = tk.default_design("list")
    w = tk.column_weights(LISTED, d)
    assert w[0] < w[1] < w[2]                                        # 번호 < 짧은 이름 < 긴 내용


def test_text_style_role_caption_only():
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_write as ww
    from zzaimy.app import webhwp_templates as wt
    data = wt.build(wt.GRANT["budget_change"])
    data, _ = ww.write_section(data, "절:1. 변경 사유", [("text", "<표 1> 비목별 예산\n1) 본문 줄입니다 길게 씁니다")])
    out, msg = eo.text_style(data, {"role": "표 제목", "align": "가운데"})
    assert "문단 1개" in msg
    with pytest.raises(eo.EditError):
        eo.text_style(data, {"role": "엉뚱", "align": "가운데"})


def test_write_section_markdown_table_gets_kind(monkeypatch):
    """에이전트 본문 쓰기(마크다운 표 → hwpx)도 갈래 디자인 — 예산표 금액 오른쪽·열 폭은 값 꼴 비율."""
    from zzaimy.app import webhwp_templates as wt
    from zzaimy.app import webhwp_write as ww
    monkeypatch.setattr(ts, "current", lambda: _prof("budget", **{"align:money": "RIGHT", "head_fill:family": "#D8D8D8"}))
    data = wt.build(wt.GRANT["budget_change"])
    body = "1) 소요 예산\n| 비목 | 금액(천원) | 산출 근거 |\n|---|---|---|\n| 인건비 | 24000 | 연구원 2명 × 12개월 인건비 |\n| 합계 | 24000 |  |"
    out, _ = ww.write_section(data, "절:1. 변경 사유", ww.parse_body(body))
    z = zipfile.ZipFile(io.BytesIO(out))
    sec, hdr = z.read("Contents/section0.xml").decode(), z.read("Contents/header.xml").decode()
    tbl = next(m.group(0) for m in ws._TBL.finditer(sec) if "인건비" in m.group(0))
    # 양식에 음영 있는 서식 표가 있으면(공통 양식은 #E5E5E5 머리) 그 모양이 캔 값(#D8D8D8)에 앞선다 — 정렬·열 폭은 갈래 값
    assert _fill_of(tbl, hdr, "비목") == "#E5E5E5"
    money = next(t for t in ("24000", "24,000") if any(ws._text(m.group(0)) == t for m in ws._TC.finditer(tbl)))
    assert _align_of(tbl, hdr, money) == "RIGHT"
    widths = [int(w) for w in re.findall(r'<hp:cellSz width="(\d+)"', tbl)[:3]]
    assert widths[2] > widths[1]                                     # 긴 근거 열이 금액 열보다 넓다


def test_pt_delta_against_all_tables():
    prof = _prof("stats", body_pt=9.0)
    prof["all"]["values"]["body_pt"] = {"mode": 10.0, "share": 0.4, "n": 100}
    assert ts.pt_delta("stats", "body", prof) == -1.0 and ts.pt_delta("roles", "body", prof) == 0.0


def test_schedule_dates_with_weekday_and_time():
    from zzaimy.export import table_kinds as tk
    assert tk.value_type("11. 20.(목)") == "date" and tk.value_type("11. 20. 10:00~12:00") == "date"
    assert tk.value_type("1일차", "일정") == "date" and tk.value_type("오전", "내용") != "date"
    assert tk.classify([["일자", "내용", "비고"], ["11. 20.(목)", "협약 회의", "본관"], ["11. 21.(금)", "현장 방문", ""]])[0] == "schedule"


def test_text_style_text_scope_reaches_table_cell():
    """문단 글로 집은 범위는 표 칸 안 문단이어도 바꾼다 — 본문이 큰 칸 하나인 양식의 들여쓰기(12-04 G 34차)."""
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    from zzaimy.app import webhwp_write as ww
    data = wt.build(wt.GRANT["budget_change"])
    body = "| 비목 | 산출 근거 |\n|---|---|\n| 인건비 | 연구원 2명 인건비 |\n| 운영비 | 회의비 |"
    data, _ = ww.write_section(data, "절:1. 변경 사유", ww.parse_body(body))
    out, msg = eo.text_style(data, {"scope": {"text": "연구원 2명 인건비"}, "indent_mm": 5})
    assert "문단 1개" in msg and out != data



def test_text_style_scope_by_table_cell_id():
    """표 칸 번호(「표2:4,1」)로 짚은 범위도 그 칸 문단을 바꾼다 — 12-06 63차 G: 「필드가 없다」 로 막혀 들여쓰기가 반영되지 않음."""
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    from zzaimy.app import webhwp_write as ww
    data = wt.build(wt.GRANT["budget_change"])
    body = "| 비목 | 산출 근거 |\n|---|---|\n| 인건비 | 연구원 2명 인건비 |\n| 운영비 | 회의비 |"
    data, _ = ww.write_section(data, "절:1. 변경 사유", ww.parse_body(body))
    doc = eo._Doc(data)
    hit = next((t["no"], r, c) for t in eo.list_tables(doc) if not t.get("outer")
               for tb in [eo._Table(eo._table_xml(doc, t))] for r in range(tb.nr) for c in range(tb.nc)
               if eo._cell_text(tb, r, c) == "연구원 2명 인건비")
    out, msg = eo.text_style(data, {"scope": {"field": f"표{hit[0]}:{hit[1] + 1},{hit[2] + 1}"}, "left_mm": 5})
    assert "문단 1개" in msg and out != data and eo.check_bytes(out) == []
    # 칸을 다른 이름으로 짚어도 같다 — 12-06 65차 A: {cell: 「표2:4,1」} 이 막혀 「들여쓰기 도구가 없다」 고 답함
    for sc in ({"cell": f"표{hit[0]}:{hit[1] + 1},{hit[2] + 1}"}, {"table": hit[0], "cell": [hit[1] + 1, hit[2] + 1]}):
        assert eo.text_style(data, {"scope": sc, "left_mm": 5})[0] == out
    try:
        eo.text_style(data, {"scope": {"field": f"표{hit[0]}:99,1"}, "left_mm": 5})
        assert False
    except eo.EditError as e:
        assert "칸이 없다" in str(e)

def test_twin_note_names_plan_and_ratio_columns_only():
    """계획=집행 열 알림은 바꿀 열(계획·비율)과 둘 열(집행)을 열 번호로 — 12-04 D 35차: 집행 금액까지 지웠다."""
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    from zzaimy.app import webhwp_write as ww
    data = wt.build(wt.GRANT["budget_change"])
    body = ("| 비목 | 계획 금액 | 집행 금액 | 집행률(%) |\n|---|---|---|---|\n| 강사비 | 2,400 | 2,400 | 100 |\n"
            "| 재료비 | 1,800 | 1,800 | 100 |\n| 합계 | 4,200 | 4,200 | 100 |")
    data, _ = ww.write_section(data, "절:1. 변경 사유", ww.parse_body(body))
    doc = eo._Doc(data)
    t = [x for x in eo.list_tables(doc) if "계획" in eo._cell_text(eo._Table(eo._table_xml(doc, x)), 0, 1)][0]
    note = eo.twin_note(doc, t)
    assert "2열" in note and "4열" in note and "[2, 2]" in note and "[2, 4]" in note and "[2, 3]" not in note
    assert "3열(「집행 금액」)의 값은" in note
    assert eo.twin_note(doc, t, evidence="계획 금액 4,200천원") == ""


def test_tables_pipe_text_lets_derive_see_work_doc_tables():
    """작업본 표를 칸 꼴로 읽어 셈이 고친 값 기준 비중을 낸다 — 12-04 F 36차: 인원을 고친 뒤 비중(%)을 「확인 필요」 로 비웠다."""
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    from zzaimy.app import webhwp_write as ww
    from zzaimy.app.table_sums import derive
    data = wt.build(wt.GRANT["budget_change"])
    body = ("| 프로그램 | 총 참여 인원(명) | 비중(%) |\n|---|---|---|\n| 코딩 기초 특강 | 42 | 확인 필요 |\n"
            "| AI 활용 워크숍 | 58 | 확인 필요 |\n| 진로 멘토링 | 80 | 확인 필요 |\n| 합계 | 180 | 확인 필요 |")
    data, _ = ww.write_section(data, "절:1. 변경 사유", ww.parse_body(body))
    pipe = eo.tables_pipe_text(data)
    assert "| 진로 멘토링 | 80 |" in pipe
    assert "진로 멘토링 44.4%" in derive([pipe])


def test_free_form_note_on_bullet_body_in_free_form_template():
    """양식이 「자유롭게 작성」 인데 칸에 개조식 줄을 넣으면 서술형으로 다시 쓰라고 알린다(12-04 G 37·38차)."""
    from zzaimy.app import webhwp_edit_ops as eo
    st = ["사진을첨부하여자유롭게작성하여주세요.한페이지이상작성부탁드립니다."]
    body = ("1. 활동 개요\n가. 봉사 동아리 별빛나눔은 2026년 2학기 동안 해바라기 요양원에서 봉사활동을 진행함.\n나. 참여 학생은 총 28명임.\n\n"
            "2. 활동 내용\n가. 스마트폰 교실: 기본 조작·영상통화 실습 중심 교육\n나. 말벗 활동: 어르신과 1:1 대화\n다. 생신 잔치 준비")
    assert "[문체]" in eo.free_form_note({"values": [[body]]}, st)
    prose = "별빛나눔은 2학기 동안 해바라기 요양원에서 봉사했다. " * 6
    assert eo.free_form_note({"values": [[prose]]}, st) == ""
    assert eo.free_form_note({"values": [[body]]}, ["1. 개요 작성방법"]) == ""


def test_derive_counts_bulleted_list_items_but_not_loose_lines():
    """61차 G: PDF 날짜별 활동 4줄을 「총 4회」 로 쓰면 근거가 된다 — 틀린 횟수는 여전히 근거 밖."""
    from zzaimy.app.table_sums import derive
    src = ("날짜별 활동\n- 9월 13일(토) 교실, 참여 12명, 봉사 24시간\n- 10월 11일(토) 말벗, 참여 9명, 봉사 27시간\n"
           "- 11월 8일(토) 교실, 참여 10명, 봉사 30시간\n- 11월 29일(토) 잔치, 참여 14명, 봉사 31시간\n총 봉사 시간: 112시간\n"
           "만족도: 21명 응답, 평균 4.7점\n성과: 어르신 8명이 혼자 함\n")
    got = derive([src])
    assert "4회" in got and "4건" in got
    assert "2회" not in got                      # 목록 표시 없는 두 줄(만족도·성과)은 항목으로 세지 않는다
    from zzaimy.verify.numbers import mask_unsupported, context_check_on
    assert not mask_unsupported("봉사활동은 총 4회 진행하였다.", [src, got], context=context_check_on())[1]
    assert mask_unsupported("봉사활동은 총 5회 진행하였다.", [src, got], context=context_check_on())[1] == ["5회"]


def test_sum_put_one_row_below_points_to_total_row():
    """6월 45 와 합계 180 을 values [[45],[180]] 로 한 번에 넣으면 180 이 7월 행에 든다 — 합계 행에 따로 넣는 인자를 알린다(12-06 65차 F)."""
    from zzaimy.app.webhwp_edit_ops import _sum_in_wrong_row
    rows = [["월", "참여 인원(명)"], ["3월", "24"], ["4월", "31"], ["5월", "18"], ["6월", "42"], ["7월", "27"], ["9월", "35"], ["합계", "177"]]
    grid = {(r, c): v for r, row in enumerate(rows) for c, v in enumerate(row)}
    got = _sum_in_wrong_row(grid, 5, 2, [["45"], ["180"]], ["180"], "2")
    assert "start: [8, 2]" in got and "7월" in got
    assert _sum_in_wrong_row(grid, 5, 2, [["45"], ["99"]], ["99"], "2") == ""


def test_live_failure_on_cell_id_points_to_text_style():
    """기안기 명령이 「표2:4,1」 을 필드로 못 찾으면 hwp_text_style 칸 범위를 알린다(12-06 65차 A)."""
    from zzaimy.app.webhwp_edit_ops import _live_fail_hint
    got = _live_fail_hint({"status": "error", "result": "필드 「표2:4,1」 을 찾지 못했습니다."})
    assert "hwp_text_style" in got and '"표2:4,1"' in got
    assert _live_fail_hint({"status": "done", "result": "필드 「표2:4,1」"}) == ""
    assert _live_fail_hint({"status": "error", "result": "필드 「본문」 을 찾지 못했습니다."}) == ""


def test_cell_width_skips_nested_table_cells():
    """절 본문에 표가 든 칸 — 안쪽 표 첫 칸 폭(48mm)이 아니라 바깥 칸 폭을 읽는다(12-06 66차 E: 본문 절을 짧은 값 칸으로 막음)."""
    from zzaimy.app.webhwp_write import _cell_width
    inner = ('<hp:tbl><hp:tr><hp:tc><hp:subList><hp:p>a</hp:p></hp:subList><hp:cellSz width="14200" height="1"/></hp:tc>'
             '<hp:tc><hp:subList><hp:p>b</hp:p></hp:subList><hp:cellSz width="9000" height="1"/></hp:tc></hp:tr></hp:tbl>')
    xml = ('<hp:tbl><hp:tr><hp:tc><hp:subList><hp:p>FIELD 제목</hp:p>' + inner + '<hp:p>뒤</hp:p></hp:subList>'
           '<hp:cellSz width="47600" height="1"/></hp:tc></hp:tr></hp:tbl>')
    assert _cell_width(xml, xml.index("FIELD")) == 47000
    assert _cell_width(xml, xml.index(">a<")) == 13600


def test_column_alignment_is_uniform_when_column_has_long_value():
    # 12-07 캡스톤 표5: 같은 열에서 「Qwen3.8-27B」 는 왼쪽, 「QLoRA」·「HNSW」 는 가운데로 갈렸다
    rows = [["구성 요소", "기술/모델", "주요 파라미터/성능"],
            ["베이스 모델", "Qwen3.8-27B", "-"],
            ["SFT", "QLoRA", "학습 데이터 4,434쌍"],
            ["색인", "HNSW", "halfvec 1,024차원, 청크 벡터 약 156만"]]
    data = _doc(rows)
    no = ws.tables(data)[-1]["no"]
    tbl, hdr = _last_table(ws.apply(data, [no], {"kind": "none"}))       # 갈래 디자인 없이 — 칸 값 길이 규칙만 도는 길
    col = {_align_of(tbl, hdr, t) for t in ("Qwen3.8-27B", "QLoRA", "HNSW")}
    assert len(col) == 1


def test_text_style_broad_scope_keeps_heading_and_cells_shape():
    """갈래 없이 절 넓이로 크기·굵기·정렬을 입히면 본문만 — 제목·표 칸·표 제목은 그대로(12-23 v4 재회차 요청 20)."""
    import re as _r
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_write as ww
    from zzaimy.app import webhwp_templates as wt
    data = wt.build(wt.GRANT["budget_change"])
    body = "가. 소제목\n1) 본문 줄입니다\n<표 1> 비목별 예산\n| 비목 | 금액 |\n|---|---|\n| 인건비 | 24000 |"
    data, _ = ww.write_section(data, "절:1. 변경 사유", ww.parse_body(body))
    def refs(d):
        sec = zipfile.ZipFile(io.BytesIO(d)).read("Contents/section0.xml").decode()
        out = {}
        for p in _r.findall(r"<hp:p\b.*?</hp:p>", sec, flags=_r.S):
            t = _r.sub(r"<[^>]+>", "", p)
            for key in ("가. 소제목", "비목", "<표 1>".replace("<", "&lt;").replace(">", "&gt;"), "1) 본문"):
                if key in t and key not in out:
                    out[key] = (_r.search(r'charPrIDRef="(\d+)"', p).group(1), _r.search(r'paraPrIDRef="(\d+)"', p).group(1))
        return out
    before = refs(data)
    data, _ = eo.text_style(data, {"scope": {"text": "가. 소제목"}, "bold": True})       # 제목 줄은 굵게 — 굵은 제목만 지킨다
    before = refs(data)
    out, msg = eo.text_style(data, {"scope": {"field": "절:1. 변경 사유"}, "pt": 13, "bold": False, "align": "양쪽", "tables": True})
    after = refs(out)
    assert after["가. 소제목"] == before["가. 소제목"] and after["비목"] == before["비목"]
    assert after["1) 본문"] != before["1) 본문"] and "role" in msg
