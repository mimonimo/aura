"""절 작성 에이전트의 재료 — 지시에서 대상 절 고르기, 절의 현재 글, 재료 묶기."""

from zzaimy.app import drafting

INFO = {"title": "작성서식 작업본", "text": "(앞머리)\n1. 대학의 여건\n1.1. 교육여건 분석\n【작성방법】 지역 동향과 인력수요를 쓴다 | 표\n1.2. 특성화 방향\n【작성방법】 비전을 쓴다\n이미 쓴 글\n2. 목표\n2.1. 추진목표\n【작성방법】 목표를 쓴다",
        "sections": [
            {"index": 0, "level": 0, "heading": "(앞머리)", "start": 1, "end": 5, "chars": 5, "table_end": 0},
            {"index": 1, "level": 2, "heading": "1. 대학의 여건", "start": 5, "end": 20, "chars": 0, "table_end": 0},
            {"index": 2, "level": 3, "heading": "1.1. 교육여건 분석", "start": 20, "end": 30, "chars": 0, "table_end": 60},
            {"index": 3, "level": 3, "heading": "1.2. 특성화 방향", "start": 60, "end": 90, "chars": 40, "table_end": 0},
            {"index": 4, "level": 2, "heading": "2. 목표", "start": 90, "end": 95, "chars": 0, "table_end": 0},
            {"index": 5, "level": 3, "heading": "2.1. 추진목표", "start": 95, "end": 100, "chars": 0, "table_end": 120},
        ]}


def test_target_sections_from_command():
    assert drafting.looks_like_section_draft("1.1 절을 작성방법에 맞춰 작성해 줘")
    assert drafting.looks_like_section_draft("다음 절 채워 줘") and drafting.looks_like_section_draft("전체 절 작성해")
    assert not drafting.looks_like_section_draft("1.1 절이 뭐야?") and not drafting.looks_like_section_draft("검토해 줘")
    assert [s["heading"] for s in drafting.target_sections(INFO, "1.1 절 작성해 줘")] == ["1.1. 교육여건 분석"]
    assert [s["heading"] for s in drafting.target_sections(INFO, "1.2 절을 다시 써 줘")] == ["1.2. 특성화 방향"]     # 번호를 말하면 찬 절도
    assert [s["heading"] for s in drafting.target_sections(INFO, "다음 절 작성해 줘")] == ["1.1. 교육여건 분석"]       # 첫 빈 절
    assert [s["heading"] for s in drafting.target_sections(INFO, "전체 채워 줘")] == ["1.1. 교육여건 분석", "2.1. 추진목표"]
    assert drafting.target_sections(INFO, "그냥 검토") == []


def test_section_text_and_materials_render():
    sec = INFO["sections"][2]
    txt = drafting.section_text(INFO, sec)
    assert txt.startswith("1.1. 교육여건 분석") and "지역 동향" in txt and "1.2." not in txt
    assert drafting.instruction_keywords(txt)[:2] == ["교육여건", "분석"]
    out = drafting.render_materials({"instructions": txt, "criteria": [{"reg_title": "평가편람", "content": "1.1 배점 10"}],
                                     "past": [{"title": "지난 계획서", "how": "같은 절", "text": "작년 여건"}]},
                                    {"대학명": "영남이공대학교", "총장": ""})
    assert "[이 절의 양식 안내·작성방법]" in out and "평가편람" in out and "《지난 계획서》 (같은 절)" in out
    assert "대학명: 영남이공대학교" in out and "총장" not in out              # 모르는 값은 asks 로 묻는다(재료에 적지 않음)


def test_materials_prefer_aligned_section_then_keywords():
    class DB:
        def list_documents(self, sector, project_id=None):
            return [{"id": 9, "filename": "지난 계획서.pdf", "status": "reviewed", "kind": "plan"},
                    {"id": 3, "filename": "서식.hwpx", "status": "reviewed", "kind": "form"},
                    {"id": 8, "filename": "현황표.xlsx", "status": "reviewed", "kind": "table"}]

        def list_doc_chunks(self, did):
            if did == 9:
                return [{"page_no": 1, "seq": 1, "kind": "text", "content": "1.1. 교육여건 분석\n지역 산업 수요가 는다"},
                        {"page_no": 2, "seq": 2, "kind": "text", "content": "1.2. 특성화 방향\n비전"}]
            return [{"page_no": 1, "seq": 0, "kind": "heading", "content": "Ⅱ. 현황"},
                    {"page_no": 1, "seq": 1, "kind": "text", "content": "교육여건 분석 관련 현황 인력수요 표"}]

    nouns = lambda t: frozenset(w for w in t.replace("\n", " ").split() if len(w) >= 2)
    mats = drafting.Materials(DB(), {"id": 1, "sector": "grant"}, {3}, lambda *a, **k: [], nouns, [])
    m = mats.for_section(INFO, INFO["sections"][2], "1.1 절 작성해 줘", lambda f: f.rsplit(".", 1)[0])
    titles = {p["title"]: p for p in m["past"]}
    assert "지난 계획서" in titles and titles["지난 계획서"]["how"] == "같은 절" and "지역 산업 수요" in titles["지난 계획서"]["text"]
    assert "서식" not in titles                                     # 작업본의 원본 서식은 재료가 아니다
    assert titles["현황표"]["how"] == "낱말 겹침" and titles["현황표"]["text"].startswith("[Ⅱ. 현황] ")     # 제목 계층이 앞에


def test_unfilled_uses_body_chars_when_present():
    assert drafting.is_unfilled({"body_chars": 0, "chars": 300, "table_end": 0, "end": 10})       # 상자 글자만
    assert not drafting.is_unfilled({"body_chars": 120, "chars": 420, "table_end": 99, "end": 90})  # 모델이 넣은 표로 끝나도 본문 있음


def test_family_text_includes_form_subheadings():
    info = {"text": "", "sections": [
        {"index": 5, "level": 3, "heading": "1.1. 교육여건 분석", "start": 10, "end": 20, "chars": 0, "table_end": 30, "text": "1.1. 교육여건 분석\n【작성방법】 지역 동향"},
        {"index": 6, "level": 2, "heading": "1. 대외여건 분석", "start": 30, "end": 35, "chars": 0, "table_end": 0, "text": "1. 대외여건 분석"},
        {"index": 7, "level": 2, "heading": "1) 지역 동향", "start": 35, "end": 40, "chars": 0, "table_end": 0, "text": "1) 지역 동향"},
        {"index": 8, "level": 3, "heading": "1.2. 특성화 방향", "start": 40, "end": 50, "chars": 0, "table_end": 0, "text": "1.2. 특성화 방향"}]}
    subs = drafting.subsections(info, info["sections"][0])
    assert [s["index"] for s in subs] == [6, 7]
    fam = drafting.family_text(info, info["sections"][0])
    assert "[절 6] 1. 대외여건 분석" in fam and "[절 7] 1) 지역 동향" in fam and "1.2." not in fam


def test_score_against_reference_counts_numbers_and_terms():
    ref = "AI-X추진단을 신설하고 82개 교과목을 편성했다. NCSI 13년 연속 1위. VISION2030 수립. 사업비 240억원."
    draft = "총장 직속 AI-X추진단을 두고 82개 교과목을 편성하였다. VISION2030 과 연계한다."
    sc = drafting.score_against_reference(draft, ref)
    assert sc["total"] >= 5 and sc["covered"] >= 3 and 0 < sc["ratio"] < 1
    assert any("240억" in x for x in sc["missing"]) and not any("82개" in x for x in sc["missing"])
    assert drafting.score_against_reference("x", "")["ratio"] is None


def test_render_materials_shows_given_values():
    out = drafting.render_materials({"instructions": "x", "criteria": [], "past": []}, {"대학명": "영남이공대학교", "사업단명": "AI-X 사업단", "총장": ""})
    assert "[담당자가 알려 준 값·기관 정보]" in out and "사업단명: AI-X 사업단" in out and "총장" not in out


def test_score_ignores_bare_small_numbers():
    sc = drafting.score_against_reference("본문", "표 17 18 19 000 2026년 240억원 16건")
    assert not any(x in sc["missing"] for x in ("17", "18", "000")) and "240억" in sc["missing"] and "16건" in sc["missing"]


def test_section_with_only_empty_form_table_counts_as_unfilled():
    from zzaimy.app import drafting
    assert drafting.is_unfilled({"body_chars": 40, "para_chars": 0, "tbl_cells": 12, "tbl_empty": 8})        # 머리 칸만 있는 총괄표
    assert not drafting.is_unfilled({"body_chars": 40, "para_chars": 0, "tbl_cells": 12, "tbl_empty": 2})    # 값이 찬 표
    assert not drafting.is_unfilled({"body_chars": 40, "para_chars": 30, "tbl_cells": 12, "tbl_empty": 8})   # 글 문단이 있으면 쓴 절


def test_search_project_falls_back_to_the_project_documents_own_chunks(monkeypatch):
    # 공고·기본계획 같은 기준 문서는 사업 문서 색인에 없을 수 있다 — 색인이 비면 그 문서 조각에서 찾는다(11-09: 「찾지 못함」 되풀이)
    from zzaimy.app import grant_search

    class DB:
        def list_documents(self, sector, project_id=None):
            return [{"id": 7, "filename": "2026 가상 육성사업 공고.hwpx", "status": "reviewed", "kind": "notice"}]

        def get_document(self, did):
            return {"id": did, "filename": "2026 가상 육성사업 공고.hwpx", "status": "reviewed", "kind": "notice"}

        def list_doc_chunks(self, did):
            return [{"id": 70, "page_no": 1, "seq": 1, "kind": "text",
                     "content": "사업계획서 평가 항목은 특성화 계획의 정합성과 추진 체계의 실현 가능성을 본다. 배점과 세부 지표는 붙임에 따르며, 정성 평가는 대학 강점과의 연계, 정원 조정 계획, 지역 산업과의 협력 체계를 함께 살펴 종합 점수로 매긴다."}]

    monkeypatch.setattr(grant_search, "search", lambda *a, **k: {"hits": [], "steps": []})
    nouns = lambda t: frozenset(w for w in t.replace("\n", " ").split() if len(w) >= 2)
    mats = drafting.Materials(DB(), {"id": 1, "sector": "grant"}, set(), lambda *a, **k: [], nouns, [])
    out = mats.search_project("평가 항목")
    assert out and out[0]["doc_id"] == 7 and "평가 항목" in out[0]["text"]


def test_search_project_puts_the_document_the_query_names_first(monkeypatch):
    # 「메모_표지 표지·신청서」처럼 올린 문서 제목을 짚은 검색은 그 문서 조각을 먼저 — 본문 색인이 짧은 자료 표를 놓쳐
    # 찾기만 되풀이하다 멈췄다(12-01 특성화 15차). 번호가 다른 같은 꼴 문서(2.3 과 2.3.2)·동점은 고르지 않는다
    from zzaimy.app import grant_search

    docs = {1: "자료_표지 표지·신청서.xlsx", 2: "메모_표지 표지·신청서.docx", 3: "메모_Ⅰ 2.3. 특성화 목표 달성을 위한 단계별 추진 로드맵.docx",
            4: "메모_Ⅲ 2.3.2. 성과 공유·확산 계획.docx", 5: "공고문.hwpx"}

    class DB:
        def list_documents(self, sector, project_id=None):
            return [{"id": k, "filename": v, "status": "reviewed", "kind": "material"} for k, v in docs.items()]

        def get_document(self, did):
            return {"id": did, "filename": docs[did], "status": "reviewed"}

        def list_doc_chunks(self, did):
            return [{"id": did * 10, "kind": "text", "content": f"문서{did} 첫 조각"}]

    other = {"doc_id": 5, "chunk_id": 50, "id": 50, "filename": "공고문.hwpx",
             "content": "공고 본문은 신청 자격과 제출 서류, 평가 기준을 차례로 적는다. " * 3}
    monkeypatch.setattr(grant_search, "search", lambda *a, **k: {"hits": [other], "steps": []})
    nouns = lambda t: frozenset(w for w in t.replace("_", " ").replace("·", " ").replace(".", " ").split() if len(w) >= 2)
    mats = drafting.Materials(DB(), {"id": 1, "sector": "grant"}, set(), lambda *a, **k: [], nouns, [])
    assert [h["doc_id"] for h in mats.search_project("표지 신청서 자료")] == [1, 5]
    assert mats.search_project("메모 표지 신청서")[0]["doc_id"] == 2
    assert mats.search_project("메모 Ⅰ 2.3. 특성화 목표 단계별 추진 로드맵")[0]["doc_id"] == 3
    assert [h["doc_id"] for h in mats.search_project("표지 신청서")] == [1, 2, 5]    # 자료·메모 동점(갈래 표시만 다른 같은 제목) — 둘 다 앞에
    assert [h["doc_id"] for h in mats.search_project("평가 기준")] == [5]


def test_form_kind_material_named_by_title_and_figure_text_inlined(monkeypatch):
    # 이름의 「신청서」로 양식 갈래가 된 자료 엑셀도 제목으로 짚으면 찾고, 메모의 [그림 image_001.png] 자리에는
    # 따로 올린 그 그림의 글을 붙인다(12-01 특성화 15차: 표지·신청서, 사업계획 요약본)
    from zzaimy.app import grant_search

    docs = {1: ("자료_표지 표지·신청서.xlsx", "form"), 2: ("메모_표지 사업계획 요약본.docx", "plan"), 3: ("image_001.png", None),
            4: ("공고문.hwpx", "notice")}
    chunks = {1: "표1 권역 | 대구·경북", 2: "[그림 image\\_001.png]\n대학 주요 현황", 3: "사업추진목표 채용직결형 인재 1,200명", 4: "공고 본문"}

    class DB:
        def list_documents(self, sector, project_id=None):
            return [{"id": k, "filename": v[0], "status": "reviewed", "kind": v[1]} for k, v in docs.items()]

        def get_document(self, did):
            return {"id": did, "filename": docs[did][0], "status": "reviewed", "kind": docs[did][1]}

        def list_doc_chunks(self, did):
            return [{"id": did * 10, "kind": "text", "content": chunks[did]}]

    monkeypatch.setattr(grant_search, "search", lambda *a, **k: {"hits": [], "steps": []})
    nouns = lambda t: frozenset(w for w in t.replace("_", " ").replace("·", " ").replace(".", " ").split() if len(w) >= 2)
    mats = drafting.Materials(DB(), {"id": 1, "sector": "grant"}, set(), lambda *a, **k: [], nouns, [])
    # 표 계산 파일은 양식 갈래여도 근거(12-26 v4 1226 요청 3: 「표지 쪽 자료 엑셀」 로는 제목을 짚지 못해 빠졌다)
    assert 1 in {int(d["id"]) for d in mats.past_docs()}
    assert 4 in {int(d["id"]) for d in mats.past_docs()} and len(mats.past_docs()) == 4
    assert mats.search_project("표지 신청서 자료")[0]["doc_id"] == 1
    memo = mats.search_project("메모 표지 사업계획 요약본")[0]
    assert memo["doc_id"] == 2 and "채용직결형 인재 1,200명" in memo["text"]
    assert mats.with_figures("글만 있다") == "글만 있다"


def test_materials_include_this_chats_attachments_without_project(monkeypatch):
    # 프로젝트 없는 대화의 첨부 메모도 재료 — 「예산 집행 내역을 찾지 못함」(12-02 시나리오 D)
    from zzaimy.app import grant_search

    class DB:
        def list_documents(self, sector, project_id=None):
            return []

        def list_files(self, kind=None, session_id=None, limit=200):
            return [{"id": 1, "doc_id": 9, "name": "캠프메모.docx"}] if session_id == 5 and kind == "attachment" else []

        def get_document(self, did):
            return {"id": did, "filename": "캠프메모.docx", "status": "reviewed", "kind": "material"}

        def list_doc_chunks(self, did):
            return [{"id": 90, "kind": "text", "content": "예산: 집행 4,200,000원(강사비 2,400,000원, 다과·재료비 1,800,000원) 캠프 운영 결과 정리 메모 " * 2}]

    monkeypatch.setattr(grant_search, "search", lambda *a, **k: {"hits": [], "steps": []})
    nouns = lambda t: frozenset(w for w in t.replace("\n", " ").split() if len(w) >= 2)
    mats = drafting.Materials(DB(), None, set(), lambda *a, **k: [], nouns, [], session_id=5)
    assert [d["id"] for d in mats.past_docs()] == [9]
    assert mats.search_project("예산: 집행")[0]["doc_id"] == 9
    assert drafting.Materials(DB(), None, set(), lambda *a, **k: [], nouns, []).past_docs() == []


def test_search_project_puts_both_material_and_memo_of_the_named_title_first(monkeypatch):
    # 12-06 913 특성화: 「사업추진 계획 총괄표」 검색이 자료·메모 동점이라 둘 다 빠져 그림 OCR 문서가 첫머리였고, 찾기만 12번 했다.
    # 같은 낱말로 맞고 갈래 표시만 다른 동점은 둘 다 앞에, 다르게 맞은 동점·과제 문서는 고르지 않는다(실제 형태소 분석으로)
    from zzaimy.app import grant_search
    from zzaimy.app.regulations import extract_nouns

    docs = {1: "자료 Ⅱ 사업추진 계획 총괄표", 2: "메모_Ⅱ 사업추진 계획 총괄표.docx", 3: "image 056.png",
            4: "자료 Ⅱ 2.1. [과제 1] 반도체+피지컬AI 채용직결형 교육모델 혁신", 5: "자료 Ⅱ 1. 정원 감축 및 학과구조 개편 계획(정원 감축 계획 총괄표)",
            6: "자료 Ⅳ 2. 프로그램별 총 사업비"}

    class DB:
        def list_documents(self, sector, project_id=None):
            return [{"id": k, "filename": v, "status": "reviewed", "kind": "material"} for k, v in docs.items()]

        def get_document(self, did):
            return {"id": did, "filename": docs[did], "status": "reviewed"}

        def list_doc_chunks(self, did):
            return [{"id": did * 10 + i, "kind": "text", "content": f"문서{did} 조각{i} 과제 프로그램"} for i in range(3)]

    ocr = {"doc_id": 3, "chunk_id": 30, "id": 30, "filename": "image 056.png",
           "content": "추진체계·운영주체별 역할 총괄 의사결정(계획/심의) 특성화사업단 프로그램 운영 실적관리 " * 2}
    monkeypatch.setattr(grant_search, "search", lambda *a, **k: {"hits": [ocr], "steps": []})
    mats = drafting.Materials(DB(), {"id": 1, "sector": "grant"}, set(), lambda *a, **k: [], extract_nouns, [])
    ids = [h["doc_id"] for h in mats.search_project("사업추진 계획 총괄표")]
    assert ids[:2] == [1, 2] and 3 in ids                                              # 자료·메모 둘 다 앞에, 본문 검색 자리도 남는다
    assert [h["doc_id"] for h in mats.search_project("사업추진 계획 총괄표 과제")][:2] == [1, 2]
    assert mats.search_project("메모 사업추진 계획 총괄표")[0]["doc_id"] == 2                # 갈래를 짚으면 그 문서만
    assert {h["doc_id"] for h in mats.search_project("메모 사업추진 계획 총괄표")} == {2, 3}
    assert [h["doc_id"] for h in mats.search_project("계획 총괄표")] == [3]               # 다르게 맞은 동점(2/5·2/…)은 고르지 않는다


def test_section_docs_gives_whole_title_matched_material(monkeypatch):
    # 쓰려는 절과 제목이 맞는 자료는 조각이 아니라 글 전체를 — 12-01 특성화 판은 검색 조각만 보고 써 자료 표 수치가
    # 압축에서 빠졌다(정답 수치 재현 40%→18%, 12-06 원인 분석). 번호가 다른 절(2.2)·제목이 안 맞는 절은 고르지 않는다
    docs = {1: "자료_Ⅲ 2.1. 핵심성과지표.xlsx", 2: "메모_Ⅲ 2.1. 핵심성과지표.docx", 3: "자료_Ⅲ 2.2. 자율성과지표.xlsx", 4: "공고문.hwpx"}
    chunks = {1: ["표1 지표명 | 기준값 | 1차년도", "특성화분야 집중도 | 23.7 | 25.3", "중도탈락률 | 7.1 | 6.8"],
              2: ["산출식은 비율×0.3 + 입학정원 비율×0.7"], 3: ["자율 지표"], 4: ["공고 본문"]}

    class DB:
        def list_documents(self, sector, project_id=None):
            return [{"id": k, "filename": v, "status": "reviewed", "kind": "material"} for k, v in docs.items()]

        def get_document(self, did):
            return {"id": did, "filename": docs[did], "status": "reviewed"}

        def list_doc_chunks(self, did):
            return [{"id": did * 10 + i, "kind": "text", "content": c} for i, c in enumerate(chunks[did])]

    nouns = lambda t: frozenset(w for w in t.replace("_", " ").replace("·", " ").replace(".", " ").split() if len(w) >= 2)
    mats = drafting.Materials(DB(), {"id": 1, "sector": "grant"}, set(), lambda *a, **k: [], nouns, [])
    got = mats.section_docs("2.1. 핵심성과지표")
    assert sorted(d["doc_id"] for d in got) == [1, 2]
    whole = next(d for d in got if d["doc_id"] == 1)["text"]
    assert "23.7" in whole and "7.1" in whole                     # 앞 조각만이 아니라 끝 행까지
    assert mats.section_docs("1.4. 대외 협력 체계") == []
    cut = mats.section_docs("2.1. 핵심성과지표", max_chars=20)
    assert all(len(d["text"]) <= 20 for d in cut) and any(d["cut"] for d in cut)


def test_past_docs_keeps_form_kind_spreadsheets_but_drops_form_documents():
    """양식 갈래라도 표 계산 파일(값이 든 자료)은 근거, 한글·워드 양식은 그대로 뺀다."""
    docs = {1: ("자료_표지 표지·신청서.xlsx", "form"), 2: ("참가 신청서.hwpx", "form"), 3: ("메모.docx", "plan")}

    class DB:
        def list_documents(self, sector, project_id=None):
            return [{"id": k, "filename": v[0], "status": "reviewed", "kind": v[1]} for k, v in docs.items()]

        def get_document(self, did):
            return {"id": did, "filename": docs[did][0], "status": "reviewed", "kind": docs[did][1]}

    mats = drafting.Materials(DB(), {"id": 1, "sector": "grant"}, set(), lambda *a, **k: [], lambda t: frozenset(), [])
    assert sorted(int(d["id"]) for d in mats.past_docs()) == [1, 3]
    assert sorted(int(d["id"]) for d in mats.past_docs(forms=True)) == [1, 2, 3]


def test_figure_mentions_lists_materials_naming_each_picture():
    """자료가 그림 이름으로 자리를 짚은 곳 — 「4-4 사진: 선포식 image_004·image_005」(12-26 v4 1226 요청 2: 그림 속 글로 엉뚱한 절에 넣음)."""
    docs = {1: "메모_현황 4. 교육 여건.docx", 2: "자료_현황 4-4. 기타.xlsx", 3: "image_004.png", 4: "메모_Ⅰ 1.1.docx"}
    chunks = {1: "4-4 사진: 선포식 image_004·image_005", 2: "선포식 [그림 image_005.png]", 3: "이재용 총장 image_004", 4: "image_0040 아님"}

    class DB:
        def list_documents(self, sector, project_id=None):
            return [{"id": k, "filename": v, "status": "reviewed", "kind": "material"} for k, v in docs.items()]

        def get_document(self, did):
            return {"id": did, "filename": docs[did], "status": "reviewed", "kind": "material"}

        def list_doc_chunks(self, did):
            return [{"id": did * 10, "kind": "text", "content": chunks[did]}]

    mats = drafting.Materials(DB(), {"id": 1, "sector": "grant"}, set(), lambda *a, **k: [], lambda t: frozenset(), [])
    got = mats.figure_mentions(["image_004.png", "image_005.png", "image_006.jpg"])
    assert len(got["image_004.png"]) == 1 and "4. 교육 여건" in got["image_004.png"][0]
    assert len(got["image_005.png"]) == 2 and "image_006.jpg" not in got
