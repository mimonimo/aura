

def test_label_value_mismatch_flags_source_value_under_unrelated_label():
    # 발표 자료의 「팀: 코드온」 이 캡스톤 양식 「목 적」 칸에 들어갔다(12-05 E 49차) — 비슷한 라벨(지도교수·담당교수)은 넘긴다
    from zzaimy.app.doc_review import label_value_mismatches
    texts = [("발표", "팀: 코드온(이몽룡, 성춘향) · 컴퓨터정보과 기간: 2026. 3. ~ 2026. 11. 지도교수: 홍길동")]
    tables = [("머리", 2, [["목 적", "코드온"], ["담당교수", "홍길동"], ["팀명", "코드온"]])]
    got = label_value_mismatches(tables, texts)
    assert len(got) == 1 and "「목 적」" in got[0] and "「팀」" in got[0]
    assert label_value_mismatches(tables, None) == []


def test_tables_reads_nested_and_unterminated_tables():
    # 절 필드가 표 칸 안에 있어 절 경계가 표 가운데를 지나면 머리의 표가 통째로 빠졌다(12-05 E 49차) — 짝 맞춰 꺼내고, 꼬리 없는 표는 끝까지
    from zzaimy.app.doc_review import _TBL
    x = "<p/><hp:tbl a>A<hp:tbl b>B</hp:tbl>C</hp:tbl><hp:tbl c>D"
    got = _TBL.findall(x)
    assert got == ["<hp:tbl a>AC</hp:tbl>", "<hp:tbl b>B</hp:tbl>", "<hp:tbl c>D"]
    assert _TBL.sub("", x) == "<p/>"
    assert [(m.start(), m.end()) for m in _TBL.finditer(x)] == [(4, 45), (45, 45), (45, 56)]


def test_orphan_rates_flags_rate_left_after_base_unknown():
    # 12-05 53차 D: 계획 금액은 「확인 필요」 로 고치고 집행률 100 은 남았다
    from zzaimy.app import doc_review as dr
    t = [("예산", 10, [["비목(단위: 천원)", "계획 금액", "집행 금액", "집행률(%)"], ["강사비", "확인 필요", "2,400", "100"], ["다과비", "1,800", "1,800", "100"]])]
    got = dr.orphan_rates(t)
    assert len(got) == 1 and "표10 2행" in got[0] and "집행률" in got[0]
    t[0][2].append(["재료비", "확인 필요", "1", "50"])
    assert "표10 2·4행" in dr.orphan_rates(t)[0]


def test_orphan_rates_flags_total_left_when_items_unknown():
    # 12-05 53차 F: 계획 금액 항목은 다 「확인 필요」 인데 합계만 3,770(집행 합계 베낌)
    from zzaimy.app import doc_review as dr
    t = [("예산", 10, [["비목", "계획 금액", "집행 금액", "집행률(%)"], ["특강", "확인 필요", "900", "확인 필요"],
                        ["워크숍", "확인 필요", "1,250", "확인 필요"], ["합계", "3,770", "3,770", ""]])]
    got = dr.orphan_rates(t)
    assert any("합계 행 「계획 금액」 3,770" in x for x in got) and not any("집행 금액」" in x for x in got)
