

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


def test_twin_header_tables_flags_form_table_left_beside_new_copy():
    # 12-22 특성화 v4: 총괄표를 새로 만들어 채우고 양식 표(과제 칸 「1. OOO」)는 남김
    from zzaimy.app import doc_review as dr
    form = [["영역", "과제", "프로그램", "연차별 추진일정", "관련 지표"], ["① 정원", "1. OOO", "①", "", ""], ["", "2. OOO", "①", "", ""]]
    new = [["영역", "과제", "프로그램", "1차년도", "핵심"], ["① 정원", "1. 정원감축 체계", "① 규정 정비", "➜", "①"],
           ["", "2. 의견수렴", "① 설명회", "➜", "①"]]
    got = dr.twin_header_tables([("Ⅱ. 사업추진 계획", 28, form), ("Ⅱ. 사업추진 계획", 29, new)])
    assert len(got) == 1 and "표28 과 표29" in got[0] and "많은 표28" in got[0]
    assert dr.twin_header_tables([("가", 28, form), ("나", 29, new)]) == []       # 다른 절의 같은 꼴 표는 그대로
    assert dr._PH.search("1. OOO") and not dr._PH.search("GOOGLE") and not dr._PH.search("BOOK")


def test_review_table_numbers_match_table_tools():
    """다시 읽기의 표 번호는 표 도구 번호와 같다 — 칸 안에 표를 품은 바깥 표는 도구가 맨 뒤에 세어, 따로 세면 뒤 표 번호가 밀렸다(12-23 v4 재회차 요청 15)."""
    from zzaimy.app import webhwp_edit_ops as eo, doc_review as dr
    from test_webhwp_edit_ops import _doc
    d, _ = eo.table_insert(_doc(), {"values": [["가", "나"], ["1", "2"]], "at": {"after_text": "변경 사유"}})
    nos = dr.tool_numbers(d)
    doc = eo._Doc(d)
    tl = eo.list_tables(doc)
    assert sorted(nos) == [t["no"] for t in tl]
    ft = dr.full_text(d, cap=None)
    t = next(x for x in tl if x["head"].startswith("가"))
    assert f"[표{t['no']}]\n| 가 | 나 |" in ft


def test_stale_heading_name_flags_form_example_title():
    """12-26 회차 1226 요청 34: 양식 예시 제목 「자율성과지표-2 : 특성화학과 중도탈락률」 아래 다른 지표를 씀 → 제목 바꾸기 후보."""
    from zzaimy.app.doc_review import stale_heading_names as f
    body = ["1) 지표 개요", "가) 마이크로디그리 교육운영 지수란 특성화학과 학생의 이수 완료율과 개발 운영률을 합친 지수로 " * 12]
    out = f({"2.2.2. 자율성과지표-2 : 특성화학과 중도탈락률": body,
             "2.1.2. 핵심성과지표-2 : 특성화학과 중도탈락률": ["특성화학과 중도탈락률 산식과 근거 " * 40],
             "1. 추진배경 : 개요": ["다른 글 " * 200]}, [], None)
    assert len(out) == 1 and "자율성과지표-2 : 특성화학과 중도탈락률" in out[0] and "마이크로디그리 교육운영 지수" in out[0]


def test_whole_count_conflict_between_status_table_and_body():
    """현황표 「학과 수 | 27개」 와 본문 「전체 32개 학과」 가 다르면 후보로 짚는다(12-27 v4 1227 요청 9). 같으면 조용하다."""
    from zzaimy.app.doc_review import whole_count_conflicts
    tables = [("1. 대학 현황", 7, [["계열 수", "9개", "학과 수", "27개"]])]
    paras = {"1. 대내·외 여건 분석": ["2) 본교의 학과 구조는 전체 32개 학과·입학정원 2,161명 규모이며"]}
    got = whole_count_conflicts(paras, tables, {1})
    assert got and "27개" in got[0] and "32개" in got[0]
    assert whole_count_conflicts({"1. 여건": ["전체 27개 학과 규모"]}, tables, {1}) == []


def test_raw_diagram_spec_left_in_body_is_flagged():
    """그림이 되지 않은 「틀: 단계」「매핑:」 줄을 짚는다(12-27 v4 1227 요청 30: 빠진 도식 점검에서 남은 24줄을 못 봄). 본문 낱말 「틀」 은 아님."""
    from zzaimy.app import doc_review as dr
    paras = ["④ 5개년 추진단계는 아래 5단계로 구성함.", "틀: 단계", "- 1단계 | 진단 | '26년: 착수", "매핑: 트랙별 코어기업", "틀을 갖춘 운영 체계임."]
    assert dr.raw_spec_lines(paras) == ["틀: 단계", "매핑: 트랙별 코어기업"]


def test_sub_items_must_start_at_ga():
    """「3) 전담조직 운영도」 바로 아래가 「나)」 로 시작하면 짚는다(12-27 v4 1227 요청 31). 「가)」 부터면 조용히."""
    from zzaimy.app import doc_review as dr
    assert dr.skipped_sub_items(["2) 실무 조직", "가) 배치함.", "나) 둠.", "3) 전담조직 운영도", "나) 위계 구조는 아래와 같음."]) == [("3) 전담조직 운영도", "나")]
    assert dr.skipped_sub_items(["1) 근거", "가) 요건", "(1) 본부", "나) 활용"]) == []


def test_cumulative_total_vs_yearly_values():
    """누적 값 뒤 연차 값의 합도 마지막 값도 누적과 다르면 짚는다(12-27 v4 1227 요청 34). 합이 맞거나 마지막 값이 누적이면 조용히."""
    from zzaimy.app import doc_review as dr
    bad = "(1) 정량적 기대효과: 5개년 누적 MD 이수 627명(1차 150명 → 2차 150명 → 3차 180명 → 4차 200명 → 5차 250명)을 달성하며"
    assert dr.cumulative_mismatches([bad])
    assert not dr.cumulative_mismatches(["누적 이수 930명(1차 150명 → 2차 150명 → 3차 180명 → 4차 200명 → 5차 250명)"])
    assert not dr.cumulative_mismatches(["연도별 누적 기업 50개사('26년 15개사 → '27년 30개사 → '28년 40개사 → '30년 50개사)"])


def test_cumulative_check_is_fast_on_long_text():
    """긴 문단에서도 바로 끝난다(커밋 보안 검토: 되짚기 폭발)."""
    import time
    from zzaimy.app import doc_review as dr
    t0 = time.time()
    dr.cumulative_mismatches(["누적 " + "가" * 5000 + " 1" * 3000])
    assert time.time() - t0 < 1.0


def test_doubled_endings():
    """「밀접히히」 같은 겹친 끝말을 짚는다 — 「포함함」「책임임」 같은 낱말+끝말은 아니다(12-27 v4 1227 격차 분석)."""
    from zzaimy.app import doc_review as dr
    assert dr.doubled_endings(["두 사업은 밀접히히 연계됨.", "의의가 큼.", "예산을 포함함.", "운영 책임임."]) == ["접히히"]
