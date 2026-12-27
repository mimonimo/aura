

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


def test_form_guide_left_in_cells_and_body():
    """양식 작성요령 글(「…등을 작성」「…구체적으로 기술」「…계산하여 기재」「【작성방법】」)이 채운 뒤에도 남으면 짚는다.
    「도면 작성 및 실습」「…를 근거로 작성함」「원자료에 기재되지 않아」 같은 본문은 건드리지 않는다(12-27 v4 1227 t20~t40)."""
    from zzaimy.app import doc_review as dr
    hits = ["•지표의 목표값을 달성하기 위한 추진전략, 추진방법 및 추진내용 등을 작성",
            "•지표 달성에 따른 단기적 기대효과와 중장기적 기대효과를 기술",
            "5) 향상률 : 기준값 대비 목표값의 향상률로 다음과 같이 계산하여 기재 6) 달성 계획 및 전략 :",
            "3) 기준값은 4월 1일을 기준으로 작성하고, 목표값은 2월 28일을 기준으로 작성 - 연차별 목표값은 상향",
            "14) 조건 충족 여부 : 환산 인원이 필수 인원 이상인 경우 ‘TRUE’ 작성 ※ 환산",
            "【작성방법】 1) 표 서식은 변경 불가",
            "사업 개요를 1쪽 이내로 작성하시오.",
            "- 그림 또는 도표 등을 활용하여 자율적으로 작성 가능"]
    for h in hits:
        assert dr.form_guide_hit(h), h
    calm = ["2D CAD 기반 기계·부품 도면 작성 및 설계기초 실습",
            "본 분석은 기본계획 자료를 근거로 작성함",
            "직무 포트폴리오 제작의 분기별 표시는 원자료에 기재되지 않아 공란으로 두었음.",
            "기본계획은 연계를 명시하고 있으며, 본교는 집중 투자를 통해 시너지를 확보함.",
            "취업캠프·자기소개서 작성·AI 모의면접을 지원함.",
            "자동차 ECU 입력·출력 신호와 전자제어 원리 이해",
            "CAM기술",
            "- 특성화대학 모델 제시"]
    for c in calm:
        assert not dr.form_guide_hit(c), c
    rows = [["구분", "내용"], ["달성 전략", "•목표값을 달성하기 위한 추진내용 등을 작성"], ["5) 향상률 : 계산하여 기재"]]
    got = dr.form_guide_cells(rows)
    assert [(r, c, one) for r, c, _h, one in got] == [(2, 2, False), (3, 1, True)]
    assert dr.form_guide_lines(["의견을 수렴함.", "※ 서식2-2 와 동일하게 작성"]) == ["※ 서식2-2 와 동일하게 작성"]


def test_money_unit_mix_and_same_number_other_unit():
    """표 「(단위 : 백만원)」 인데 본문에 천원·억 원이 섞이면, 같은 수에 다른 돈 단위가 붙으면(「합계 52억」 과 「52백만원」) 짚는다.
    「10,000백만원(100억 원)」 처럼 괄호로 바꿔 보인 것은 섞임으로 세지 않고, 한 단위만 쓰면 조용히."""
    from zzaimy.app import doc_review as dr
    sec = {"1. 재정 계획": ["(단위 : 백만원)", "총사업비는 10,000백만원(100억 원)임.", "프로그램2 합계 52백만원임."],
           "2. 프로그램": ["프로그램2 예산은 1차 1억 → 2차 4억 → 합계 52억임.", "세부 예산 12,000천원, 교원 연수 10,000천원."]}
    got = dr.money_unit_mix(sec, [("1. 재정 계획", 3, [["비목", "예산"], ["인건비", "500"]])])
    assert len(got) == 2
    assert "「백만원」" in got[0] and "억 원 3곳" in got[0] and "천원 2곳" in got[0] and "hwp_replace" in got[0]
    assert "100억" not in got[0]              # 괄호로 바꿔 보인 「(100억 원)」 은 섞임으로 세지 않는다
    assert "「52억」" in got[1] and "「52백만원」" in got[1]
    assert "10,000" not in got[1]             # 「총사업비 10,000백만원」 과 「교원 연수 10,000천원」 은 앞말이 달라 우연히 같은 수로 본다
    # 고칠 것은 단위 글자 — 수를 곱하거나 표 칸을 바꾸라는 뜻으로 읽히지 않게(12-28 v4 1228 요청 17: 표 17 → 1,700)
    assert "단위 글자만" in got[1] and "표 칸의 수" in got[1] and "표 칸의 수" in got[0]
    one = {"1. 재정 계획": ["(단위 : 백만원)", "총사업비는 10,000백만원(100억 원)임.", "인건비 500백만원."]}
    assert dr.money_unit_mix(one, []) == []
    # 이번에 쓴 절(2절)만 보면 그 절의 섞인 단위만 센다
    only1 = dr.money_unit_mix(sec, [], only={1})
    assert not any("천원" in x for x in only1)


def test_new_review_checks_are_fast_on_long_text():
    """긴 문단에서도 바로 끝난다(되짚기 폭발 없음)."""
    import time
    from zzaimy.app import doc_review as dr
    long = ["을 " * 20000 + "작" * 5000, "1" * 50000 + "억", ("12,345," * 5000) + "천원", "을" + " " * 30000 + "작성하"]
    t0 = time.time()
    for t in long:
        dr.form_guide_hit(t)
    dr.money_unit_mix({"1. 가": long}, [])
    assert time.time() - t0 < 1.0


def test_cut_titles_and_kana():
    """표 칸 이름이 문서의 같은 번호 이름 앞머리만 남으면 짚고, 일본 가나도 외국 글자로 짚는다(12-27 v4 1227 요청 41·42)."""
    from zzaimy.app import doc_review as dr
    sec = {"Ⅱ": ["2. 산업체 공동운영형 지산학협력 체계 구축 및 직무역량 교육 프로그램 개발·운영", "본문"]}
    tabs = [("Ⅳ", 30, [["과제", "금액"], ["2. 산업체", "276"], ["1. 반도체 교육", "34"]])]
    out = dr.cut_titles(sec, tabs)
    assert len(out) == 1 and "2행 1열" in out[0] and "공동운영형" in out[0]
    assert dr.cut_titles({"Ⅱ": ["2. 산업체 협력"]}, tabs) == []           # 6자 넘게 길지 않으면 줄임으로 보지 않는다
    assert dr._HAN.search("추진 기반として 마련").group(0) == "として"
    import time
    t0 = time.time(); dr.cut_titles({"a": ["1. " + "가" * 100000]}, [("a", 1, [["1. " + "나 " * 50000]])]); assert time.time() - t0 < 1


def test_unbacked_glosses():
    """자료에 있는 약어에 자료에 없는 풀이를 붙이면 짚는다 — 자료의 풀이·두 글자 약어·자료에 없는 약어는 넘긴다(12-28 v4 1228 요청 10)."""
    from zzaimy.app import doc_review as dr
    texts = [("메모", "실적: NCSI 13년 연속 1위, REPA(제조설비정비) 과정, JD 기반")]
    sec = {"1.2": ["NCSI(전문대학 교육역량 지수)에서 13년 연속 1위", "REPA(제조설비정비) 운영", "JD(직무기술서) 반영", "ABC(아무 풀이) 없음"]}
    out = dr.unbacked_glosses(sec, [], texts)
    assert len(out) == 1 and "NCSI(전문대학 교육역량 지수)" in out[0]
    assert dr.unbacked_glosses(sec, [], None) == []
    t2 = [("메모", "점검 리듬: 월별 / 수시 / 반기, 3단계 CQI, PDCA(계획-실행-점검-개선)")]
    s2 = {"2.3": ["3단계 CQI(계획–실행–개선) 순환", "PDCA(계획–실행–점검–개선) 적용"]}
    o2 = dr.unbacked_glosses(s2, [], t2)
    assert len(o2) == 1 and "CQI(계획–실행–개선)" in o2[0]          # 자료의 풀이는 줄표 모양이 달라도 넘긴다
