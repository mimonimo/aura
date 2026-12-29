"""표 행의 「단위」 칸·금액으로만 읽힌 근거 값 — 12-29 v4 1230 요청 32: 성과지표 표 「대학 전체 입학정원(G) | 명 | … | 944」 가
근거의 「944백만원」(예산)으로 통과했다(자료의 다른 「944」 는 단위를 못 읽은 자리라 갈래 대조가 비켜 갔다)."""
from zzaimy.verify.numbers import mask_unsupported

HEAD = "| 지표명 |  | 단위 | 기준값 | 1차년도 | 2차년도 |\n| --- | --- | --- | --- | --- | --- |\n"
EV_MONEY = ["영역별 5년 합계: 정원·개편 104 / 진로·취업 944 / 공동 관리 2,516 (백만원)",
            "진로·취업 지원 | 944백만원 / (9.44%)",
            "| 구분 | 1차 | 2차 | 합계 | 비중 |\n|---|---|---|---|---|\n| 진로·취업 | 209 | 193 | 944 | 9.44 |"]
EV_REAL = ["대학 전체 입학정원 2,161 2,140 2,070", "특성화학과 입학정원 218명, 비율 26.7%"]


def _row(name, unit, *vals):
    return "|  | " + name + " | " + unit + " | " + " | ".join(vals) + " |"


def test_count_row_value_only_money_in_evidence_is_masked():
    md = HEAD + _row("대학 전체 입학정원(G)", "명", "", "944", "")
    assert mask_unsupported(md, EV_MONEY)[1] == ["944"]


def test_prose_count_value_only_money_in_evidence_is_masked():
    assert mask_unsupported("대학 전체 입학정원은 944명이다.", EV_MONEY)[1] == ["944"]


def test_same_value_also_count_in_evidence_passes():
    assert mask_unsupported("대학 전체 입학정원은 944명이다.", EV_MONEY + ["신입생 944명"])[1] == []


def test_inverse_denominator_cells_are_masked():
    # 비율 26.7% 와 분자 218 로 거꾸로 셈한 분모 817 — 자료 어디에도 없다
    md = HEAD + _row("대학 전체 입학정원(G)", "명", "817", "944", "885")
    assert set(mask_unsupported(md, EV_REAL + EV_MONEY)[1]) == {"817", "944", "885"}


def test_evidence_values_pass():
    md = (HEAD + _row("학과1(F1)", "명", "218", "218", "218") + "\n" + _row("학과2(F2)", "명", "-", "50", "50") + "\n"
          + _row("대학 전체 입학정원(G)", "명", "2,161", "2,140", "2,070"))
    ev = EV_REAL + ["학과2 입학정원 50명"]
    assert mask_unsupported(md, ev)[1] == []


def test_unit_column_needs_unit_head():
    # 머리줄에 「단위」 칸이 없으면 행 칸 글(「명」)을 단위로 읽지 않는다 — 예전 그대로
    md = "| 지표명 | 구분 | 기준값 |\n| --- | --- | --- |\n| 입학정원 | 명 | 944 |"
    assert mask_unsupported(md, ["944"])[1] == []


def test_cell_path_blocks_inverse_denominator_and_passes_checked_subtotal(monkeypatch):
    """운영 길(칸마다 _numbers_check: 머리줄+그 행, 합계 칸은 같은 열 셈으로 확인) — 역산 분모·예산 수 칸은 막고, 자료 값·셈 맞는 소계는 통과."""
    from types import SimpleNamespace
    from zzaimy.app import webhwp_edit_ops as eo

    cur = [["지표명", "", "", "단위", "기준값", "1차년도", "2차년도"],
           ["특성화학과 입학정원 비율[E=F/G×100]", "", "", "%", "", "", ""],
           ["", "특성화학과 입학정원(F)", "학과1(F1)", "명", "218", "218", "218"],
           ["", "", "학과2(F2)", "명", "-", "50", "50"],
           ["", "", "소계", "명", "", "", ""],
           ["", "대학 전체 입학정원(G)", "", "명", "", "", ""]]
    cells = [{"r": r, "c": c, "text": v} for r, row in enumerate(cur) for c, v in enumerate(row)]
    monkeypatch.setattr(eo.webhwp, "get", lambda db, fid: {"path": __file__})
    monkeypatch.setattr(eo, "_Doc", lambda data: None)
    monkeypatch.setattr(eo, "list_tables", lambda d: [{"no": 137, "head": " | ".join(cur[0])}])
    monkeypatch.setattr(eo, "_table_xml", lambda d, t: "")
    monkeypatch.setattr(eo.ws, "_cells", lambda x: cells)
    ev = EV_REAL + EV_MONEY + ["학과1 218명, 학과2 50명"]

    def gate(md):
        _, bad = mask_unsupported(md, ev, context=True)
        return ("근거에 없는 수치: " + ", ".join(bad)) if bad else None
    t = eo.EditTools(SimpleNamespace(numbers_gate=gate, db=None))

    def one(r, c, v):
        return t._numbers_check(1, "hwp_table_edit", {"op": "set_cells", "table": 137, "start": [r, c], "values": [[v]]})
    assert "944" in (one(6, 6, "944") or "")           # 예산 「944백만원」 의 수를 입학정원(명) 칸에
    assert "817" in (one(6, 5, "817") or "")           # 비율로 거꾸로 셈한 분모
    assert one(6, 5, "2,161") is None                  # 자료에 있는 값
    assert one(5, 6, "268") is None                    # 같은 열 셈이 맞는 소계(218+50)


def test_structural_row_unit_does_not_exempt_small_ungrounded_cells():
    """행 단위 칸 「개」 가 구조 단위 예외를 켜 근거 없는 작은 수가 통과하면 안 된다(보안 검토 12-29)."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["특성화학과는 6개이며 전체 학과는 36개이다"]
    t = "| 지표명 | 단위 | 기준값 | 1차년도 |\n|---|---|---|---|\n| 특성화학과 수(C) | 개 | 6 | 8 |"
    assert [x[:1] for x in mask_unsupported(t, ev, context=True)[1]] == ["8"]


def test_header_or_row_structural_unit_does_not_exempt_small_ungrounded_cells():
    """열 머리 「(개)」 나 행 단위 「개」 로 미루어 읽은 구조 단위는 작은 수 예외를 켜지 않는다 — 단위 비교는 그대로(보안 검토 12-29)."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["특성화학과는 6개이며 전체 학과는 36개이다. 교원 8명, 학생 36명"]
    assert mask_unsupported("| 구분 | 학과 수(개) |\n|---|---|\n| 특성화 | 8 |", ev, context=True)[1][0].startswith("8")
    assert mask_unsupported("| 구분 | 학과 수(개) |\n|---|---|\n| 특성화 | 6 |", ev, context=True)[1] == []
    assert mask_unsupported("| 지표명 | 단위 | 기준값 |\n|---|---|---|\n| 학과 수 | 개 | 8 |", ev, context=True)[1][0].startswith("8")
    assert mask_unsupported("특성화학과는 3단계로 운영한다", ev, context=True)[1] == []


def test_cell_share_uses_table_total_row(monkeypatch):
    """칸 하나의 비중(%)은 그 표의 합계 행을 분모로 셈해 확인한다 — 합계 행이 맥락에 없어 20.28 이 막혔다(12-29 v4 1230 요청 38)."""
    from types import SimpleNamespace
    from zzaimy.app import webhwp_edit_ops as eo

    cur = [["영역", "소과제", "5개년 합계(백만원)", "비중(%)"],
           ["② 교육혁신", "교육·실습 공간", "2,050", "20.50"],
           ["", "현장직무역량 교육", "2,028", ""],
           ["", "소계", "4,078", "40.78"],
           ["합계", "", "10,000", "100.00"]]
    cells = [{"r": r, "c": c, "text": v} for r, row in enumerate(cur) for c, v in enumerate(row)]
    monkeypatch.setattr(eo.webhwp, "get", lambda db, fid: {"path": __file__})
    monkeypatch.setattr(eo, "_Doc", lambda data: None)
    monkeypatch.setattr(eo, "list_tables", lambda d: [{"no": 158, "head": " | ".join(cur[0])}])
    monkeypatch.setattr(eo, "_table_xml", lambda d, t: "")
    monkeypatch.setattr(eo.ws, "_cells", lambda x: cells)
    ev = ["교육·실습 공간 2,050백만원(20.50%), 현장직무역량 교육 2,028백만원, 합계 10,000백만원"]

    def gate(md):
        _, bad = mask_unsupported(md, ev, context=True)
        return ("근거에 없는 수치: " + ", ".join(bad)) if bad else None
    t = eo.EditTools(SimpleNamespace(numbers_gate=gate, db=None))

    def one(v):
        return t._numbers_check(1, "hwp_table_edit", {"op": "set_cells", "table": 158, "start": [3, 4], "values": [[v]]})
    assert one("20.28") is None
    assert one("20.82")
