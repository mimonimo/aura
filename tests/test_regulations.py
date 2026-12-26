"""규정 저장소 테스트 (외부/내부 관리 규정 근거 검토).

에이전트가 규정을 근거로 검토 의견을 내기 위한 계층. 데이터는 전부 합성.
"""

from zzaimy.app.db import Database
from zzaimy.app.regulations import compose_review_context, find_relevant, split_regulation

ARTICLE_STYLE = """제1조(목적) 이 규정은 합성사업의 운영 기준을 정함을 목적으로 한다.
제2조(정의) 이 규정에서 평가위원이란 선정평가를 수행하는 자를 말한다.
제3조(회피) 평가위원은 이해관계가 있는 대학의 평가를 회피하여야 한다."""

MANUAL_STYLE = (
    "목적\n교육부 재정지원사업의 기본 절차를 제시한다.\n\n"
    "평가위원 선정 및 관리\n평가위원은 외부 전문가로 구성하며 보안서약서를 제출한다.\n\n"
    "사업운영 및 사후관리\n사업비 집행은 정산 기준을 따르고 현장점검을 실시한다."
)


def test_split_article_style_by_article():
    chunks = split_regulation(ARTICLE_STYLE)
    assert len(chunks) == 3
    assert chunks[0].heading.startswith("제1조")
    assert "평가위원" in chunks[1].content


def test_split_manual_style_by_paragraph():
    chunks = split_regulation(MANUAL_STYLE)
    assert len(chunks) >= 3
    assert all(c.content.strip() for c in chunks)


def test_find_relevant_matches_topic(tmp_path):
    db = Database(tmp_path / "t.db")
    doc_id = db.add_document(filename="합성규정.pdf", stored_path="/tmp/x", doc_type="regulation")
    db.add_regulation_chunks(doc_id, "합성규정", split_regulation(ARTICLE_STYLE))

    hits = find_relevant(db, "평가위원 회피 의무가 있는지 검토")
    assert hits
    assert any("회피" in h["content"] for h in hits)


def test_find_relevant_returns_empty_for_unrelated(tmp_path):
    db = Database(tmp_path / "t.db")
    doc_id = db.add_document(filename="합성규정.pdf", stored_path="/tmp/x", doc_type="regulation")
    db.add_regulation_chunks(doc_id, "합성규정", split_regulation(ARTICLE_STYLE))
    assert find_relevant(db, "김치찌개 끓이는 순서") == []


def test_compose_review_context_cites_regulation(tmp_path):
    db = Database(tmp_path / "t.db")
    doc_id = db.add_document(filename="합성규정.pdf", stored_path="/tmp/x", doc_type="regulation")
    db.add_regulation_chunks(doc_id, "합성규정", split_regulation(ARTICLE_STYLE))

    ctx = compose_review_context(db, "평가위원 위촉 계획과 이해관계 회피 기준을 다루는 문서")
    assert "합성규정" in ctx
    assert "회피" in ctx or "평가위원" in ctx


def test_compose_review_context_empty_when_no_regulations(tmp_path):
    db = Database(tmp_path / "t.db")
    assert compose_review_context(db, "아무 문서") == ""


def test_find_relevant_respects_sector(tmp_path):
    db = Database(tmp_path / "t.db")
    d1 = db.add_document(filename="채용규정.pdf", stored_path="/x", doc_type="regulation")
    db.add_regulation_chunks(d1, "채용규정", split_regulation(ARTICLE_STYLE), sector="recruit")
    d2 = db.add_document(filename="공통규정.pdf", stored_path="/y", doc_type="regulation")
    db.add_regulation_chunks(
        d2, "공통규정",
        split_regulation("제1조(공통) 평가위원 회피 의무는 모든 업무에 공통 적용된다."),
        sector="common",
    )
    # 입학 섹터 검토 → 채용 전용 규정은 빠지고 공통만 잡힌다
    hits = find_relevant(db, "평가위원 회피 의무 검토", sector="admission")
    assert hits
    assert all(h["sector"] == "common" for h in hits)
    # 채용 섹터 검토 → 채용 + 공통 둘 다 후보
    hits2 = find_relevant(db, "평가위원 회피 의무 검토", sector="recruit")
    assert {h["sector"] for h in hits2} <= {"recruit", "common"}
    assert any(h["sector"] == "recruit" for h in hits2)


def test_user_dictionary_keeps_domain_terms_whole():
    from zzaimy.app.regulations import extract_nouns

    nouns = extract_nouns("산학협력단 전공심화과정과 일학습병행 공동훈련센터 운영")
    assert "산학협력단" in nouns
    assert "전공심화과정" in nouns
    assert "일학습병행" in nouns
    assert "공동훈련센터" in nouns


def test_rerank_chunks_reorders_and_survives_failure(monkeypatch):
    """리랭커는 점수순 재정렬하되, 어떤 실패에도 검색을 죽이지 않는다."""
    from zzaimy.app import rerank

    chunks = [
        {"heading": "가", "content": "덜 관련"},
        {"heading": "나", "content": "가장 관련"},
        {"heading": "다", "content": "중간"},
    ]

    class FakeCE:
        def predict(self, pairs, show_progress_bar=False):
            return [0.1, 0.9, 0.5]

    monkeypatch.setattr(rerank, "_encoder", lambda: FakeCE())
    out = rerank.rerank_chunks("질문", list(chunks))
    assert [c["heading"] for c in out] == ["나", "다", "가"]

    class BoomCE:
        def predict(self, *a, **k):
            raise RuntimeError("boom")

    monkeypatch.setattr(rerank, "_encoder", lambda: BoomCE())
    out2 = rerank.rerank_chunks("질문", list(chunks))
    assert [c["heading"] for c in out2] == ["가", "나", "다"]


def test_restore_spacing_joins_letter_spaced_ocr_output():
    """tesseract 사진 OCR 에서 나오는 '영 남 이 공 학교'처럼 글자마다 띄운 줄을 어절로 되돌린다."""
    from zzaimy.app.regulations import restore_spacing

    out = restore_spacing("위 사 람 은 영 남 이 공 대 학교 사 이 버 보 안 과 에서 우 수 한 성 적 으로 입 상 하였 기에 상 장 을 수 여 함")
    assert "영남이공대학교" in out.replace(" ", "")     # 글자 사이 공백이 사라지고
    assert " " in out and "위 사 람" not in out            # 어절 단위로 다시 띄어진다
    normal = "이 규정은 산학협력단의 운영 기준을 정함을 목적으로 한다."
    assert restore_spacing(normal) == normal             # 정상 문장은 그대로


def test_table_only_chunk_gets_heading_from_the_table_itself():
    """표가 본문인 조각(편성표·서식)은 표 머리에서 표제를 만든다 — 문서별 예외 없이."""
    from zzaimy.app.regulations import _heading_of

    plan = ("학과(계열) | 소프트웨어융합과\n연계편입 학과(전공) | 컴퓨터공학과\n"
            "학년 | 학기 | 연계교과목\n1 | 1 | IT와소프트웨어 | 컴퓨팅사고")
    assert _heading_of(plan) == "소프트웨어융합과 · 컴퓨터공학과"
    # 제목 줄이 앞에 붙어 있어도 표 행만 본다
    assert _heading_of("2025학년도 입학자\n\n연계교육과정 편성표\n\n" + plan).startswith("소프트웨어융합과")
    # 값 칸이 여럿인 서식 행은 이름 칸이 표제가 된다
    form = ("사업명 | 창업교육 혁신 선도대학(SCOUT) - SCOUT(STARTUP Co-Op University) -\n"
            "컨소시엄 주관대학 | 대학명 | 대학교 | 대학교")
    assert _heading_of(form) == "사업명 · 컨소시엄 주관대학"


def test_table_heading_never_promotes_prose_or_data_rows():
    """거짓 표제를 만들지 않는다 — 자료 행·서술문·표 한 줄에는 표제를 붙이지 않는다."""
    from zzaimy.app.regulations import _heading_of

    assert _heading_of("1 | 1 | IT와소프트웨어 | 컴퓨팅사고\n1 | 2 | 데이터베이스 | C기초") == ""
    assert _heading_of("이 규정은 2022년 5월 26일부터 시행한다. 다만 부칙은 예외로 한다.") == ""
    assert _heading_of("신청 자격은 다음과 같다. 재학생 수 기준을 충족해야 한다.\n구분 | 기준") == ""


def test_reranker_asks_serving_box_first_and_falls_back(monkeypatch):
    """리랭커는 서빙 장비(GPU)에 먼저 묻고, 실패하면 VM 쪽 경로로 물러난다."""
    import json

    from zzaimy.app import rerank

    chunks = [{"id": 1, "reg_title": "산학협력단 사무분장 규정", "heading": "제3조(업무분장)", "content": "가"},
              {"id": 2, "reg_title": "학칙", "heading": "제9조", "content": "나"}]
    sent = {}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"scores": [-8.4, 3.1]}).encode()   # 서비스는 원시 로짓을 준다

    def fake_open(req, timeout=0):
        sent["url"] = req.full_url
        sent["body"] = json.loads(req.data.decode())
        return _Resp()

    monkeypatch.setenv("ZZAIMY_RERANK_URL", "http://thor:8013/score")
    monkeypatch.setattr("urllib.request.urlopen", fake_open)
    got = rerank.rerank_scored("업무분장", chunks)
    assert [c["id"] for c, _ in got] == [2, 1]              # 점수 순서대로
    # 눈금은 0~1 — 하한(RERANK_MIN)·꼬리 자르기가 이 눈금을 전제한다
    assert all(0.0 <= sc <= 1.0 for _, sc in got)
    kept, weak = rerank.prune_scored(got)
    assert len(kept) >= 1 and not weak
    assert sent["body"]["max_length"] == rerank.REMOTE_MAX_LEN
    assert "산학협력단 사무분장 규정" in sent["body"]["texts"][0]   # 문서 이름까지 보낸다

    def boom(req, timeout=0):
        raise OSError("연결 거부")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    monkeypatch.setattr(rerank, "_encoder", lambda: None)
    assert rerank.rerank_scored("업무분장", chunks) is None   # 물러날 곳도 없으면 원래 순서


def test_query_embedding_uses_serving_box_and_falls_back(monkeypatch, tmp_path):
    """질의 임베딩은 서빙 장비(GPU)에서 만들고, 서비스가 죽으면 VM 쪽으로 물러난다."""
    import json

    import numpy as np

    from zzaimy.app import embed_search

    calls = {"n": 0}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            calls["n"] += 1
            return json.dumps({"vectors": [[0.6, 0.8]], "model": "KURE-v1"}).encode()

    monkeypatch.setenv("ZZAIMY_EMBED_URL", "http://thor:8014/embed")
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=0: _Resp())
    got = embed_search.remote_vectors(["연구비 정산"])
    assert got is not None and calls["n"] == 1
    assert np.allclose(got[0], [0.6, 0.8])

    # 서비스가 죽으면 None — 호출부는 VM 모델이나 키위 검색으로 내려간다
    def boom(req, timeout=0):
        raise OSError("연결 거부")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    assert embed_search.remote_vectors(["연구비 정산"]) is None
    monkeypatch.delenv("ZZAIMY_EMBED_URL")
    assert embed_search.remote_vectors(["연구비 정산"]) is None      # 꺼져 있으면 묻지 않는다


def test_spacing_repair_needs_a_run_of_single_syllables():
    """글자 벌어짐은 '한 글자가 연달아' 나오는 것으로 판정한다 — 비율로 보면 정상 표현이 걸린다."""
    from zzaimy.app.regulations import _collapse_over_spacing, over_spacing_evidence

    spread = ("영 남 이 공 대 학교 산 학 협력단\n"
              "연 구 개 발 과 제 관리 규정\n"
              "ㅇ 계 좌 정보\n등 록 계좌")
    assert over_spacing_evidence(spread)
    fixed = _collapse_over_spacing(spread, short_too=True)
    assert "영남이공대학교" in fixed and "계좌정보" in fixed and "등록계좌" in fixed

    # 정상 문장은 건드리지 않는다 — '그 외 사항은'은 한 글자가 2연속뿐이다
    plain = "이 법은 시행한다\n그 외 사항은 따른다\n산학협력단의 업무는 다음과 같다"
    assert not over_spacing_evidence(plain)
    assert _collapse_over_spacing(plain, short_too=False) == plain


def test_cpu_fallback_reranks_only_the_head(monkeypatch):
    """CPU 폴백은 앞쪽 후보만 재정렬한다 — 후보 20개에서도 폴백이 대화를 멈추지 않게."""
    from zzaimy.app import rerank

    chunks = [{"id": i, "reg_title": "규정", "heading": f"제{i}조", "content": f"내용 {i}"}
              for i in range(1, 16)]
    seen = {}

    class _CE:
        def predict(self, pairs, show_progress_bar=False):
            seen["n"] = len(pairs)
            return [0.1 * i for i in range(len(pairs))][::-1]      # 앞쪽이 높게

    monkeypatch.delenv("ZZAIMY_RERANK_URL", raising=False)
    monkeypatch.setattr(rerank, "_encoder", lambda: _CE())
    got = rerank.rerank_scored("질의", chunks)
    assert seen["n"] == rerank.LOCAL_MAX_PAIRS            # 상한만 채점한다
    assert len(got) == len(chunks)                        # 뒤쪽도 순서를 지켜 남는다
    assert [c["id"] for c, _ in got][:3] == [1, 2, 3]
    assert all(s == 0.0 for _, s in got[rerank.LOCAL_MAX_PAIRS:])


def test_question_axis_joins_fusion_only_when_weighted(monkeypatch, tmp_path):
    """조각별 질문 축은 가중이 0 이면 쓰지 않고, 켜면 융합에 들어간다."""
    import numpy as np

    from zzaimy.app import embed_search as es

    # 질문 색인 흉내 — 조각 7 의 질문이 질의와 가깝다
    path = tmp_path / "q.npz"
    np.savez(path, ids=np.array([1, 2]), chunks=np.array([7, 9]),
             vectors=np.array([[1.0, 0.0], [0.0, 1.0]], dtype="float32"))
    monkeypatch.setenv("ZZAIMY_QUESTION_INDEX", str(path))
    es._questions = es.QuestionIndex()
    monkeypatch.setattr(es, "remote_vectors", lambda texts: np.array([[1.0, 0.0]], dtype="float32"))
    monkeypatch.setattr(es._index, "_load", lambda: False)
    got = es.question_search("연구비를 잘못 썼을 때", top_k=5)
    assert got and got[0][0] == 7 and got[0][1] > 0.9

    # 색인이 없으면 조용히 꺼진다
    monkeypatch.setenv("ZZAIMY_QUESTION_INDEX", str(tmp_path / "none.npz"))
    es._questions = es.QuestionIndex()
    assert es.question_search("무엇이든") == []


def test_chunk_headings_annex_supplementary_bundle_and_rev_notes():
    """조각 표제(12-26 규정 QA 전수조사): 별표는 앞 조(부칙 제1조(시행일))에서 떼고, 부칙 조는 「부칙」 을 붙이고,
    한 파일에 묶인 다음 규정은 따로, 「<개정 …>」 이 붙은 절 제목도 표제, 「Ⅲ | …」·사설 번호 글자 절 제목도 표제."""
    from zzaimy.app import regulations as rg
    arts = "".join(f"제{n}조(조항{n}) 이 조는 여비 지급의 {n}번째 기준을 정하며 교원과 직원 모두에게 같이 적용한다.\n" for n in range(1, 5))
    reg = (arts + "부 칙\n"
           "제1조(시행일) 이 규정은 2022년 9월 22일부터 시행한다. 다만 제3조는 2023년 3월 1일부터 시행하며 그 전 출장은 종전 규정을 따른다.\n"
           "제2조(경과조치) 이 규정 시행 전에 출발한 출장의 여비는 종전의 규정에 따라 지급하며 정산도 종전 규정에 따른다.\n"
           "[별표 1]\n여비 지급 구분표\n구분 | 일비 | 숙박비 | 식비\n교원 | 25,000원 | 70,000원 | 25,000원\n"
           "직원 | 25,000원 | 60,000원 | 25,000원\n조교 | 20,000원 | 50,000원 | 20,000원\n")
    ch = rg.chunk_document(reg)
    heads = [c.heading for c in ch]
    assert "부칙 제2조(경과조치)" in heads
    annex = [c for c in ch if "70,000원" in c.content]
    assert annex and annex[0].heading.startswith("[별표 1]")
    assert rg.strip_rev_note("1. 교과목 구성<개정 2012.11.15., 2013.12.17.>") == "1. 교과목 구성"
    assert rg.looks_like_heading("1. 교육과정의 구성<개정 2012.11.15., 2013.12.17., 2014.12.11., 2016.2.29.>")
    assert rg.looks_like_heading("Ⅲ | 사업비 편성·집행 및 변경")
    assert rg.looks_like_heading("\U000f02b1 사업비 편성·집행")
    lines = ["사업 지침 본문 첫 줄"] * 3 + ["영남이공대학교 캡스톤디자인 운영 지침", "교무위원회 통과일자 : 2019.01.28", "Ⅰ. 일반원칙"]
    assert rg._new_doc_cut(lines) == 3


def test_cross_reference_is_not_an_article_head_and_annex_heads_prose():
    """「제42조(세부지침의 제정)에 의거 …」 는 참조 — 조문 머리가 아니다. 번호 절 지침은 서술형으로 절 표제를 붙이고,
    서술형 경로에서도 「[별표2]」 는 절 표제다(12-27 규정 QA: 세부지침 13567, 특강료 7397)."""
    from zzaimy.app.regulations import _ARTICLE, chunk_document, split_prose
    assert not _ARTICLE.search("제42조(세부지침의 제정)에 의거 사업을 관리한다")
    assert _ARTICLE.search("제2조(관련업무처리) 사무가 둘 이상의 부서에 관련되면")
    body = "\n".join(f"{i}. 절{i} 제목\n이 절은 사업 관리의 세부 기준을 정하며 담당 부서와 처리 기한을 함께 적는다. " * 3 for i in range(1, 8))
    text = "제42조(세부지침의 제정)에 의거 이 지침을 정함\n" + body + "\n제2조(사업의 수행) 수행한다.\n제9조(해석) 해석한다.\n제10조(기타) 기타."
    assert sum(1 for c in chunk_document(text) if not c.heading) * 4 <= len(chunk_document(text))
    prose = split_prose("가. 앞 절\n" + "앞 절 본문은 충분히 길게 적어 실질 글자 수를 넘긴다. 담당 부서가 처리한다.\n" * 20 + "[별표2]\n특강료 지급 기준\n" + "교수급 최초 1시간 500,000원, 초과 1시간당 150,000원, 30분 이상은 1시간으로 인정한다.\n" * 4)
    assert any(c.heading == "[별표2]" for c in prose)


def test_long_piece_without_article_heading_gets_section_headings():
    """조문 경로 안의 조 표제 없는 긴 덩이(번호 절 본문)는 서술형으로 나눠 절 표제를 붙인다(12-27 세부지침 13567)."""
    from zzaimy.app.regulations import chunk_document
    secs = "\n".join(f"{i}. 절{i} 제목\n" + "이 절은 사업 관리의 세부 기준을 정하며 담당 부서와 처리 기한을 함께 적는다. " * 6 for i in range(1, 7))
    text = "산학 공동기술개발 사업 세부지침 2007. 2 중소기업청 목차 목적 용어의 정의 추진체계\n" + secs + "\n제2조(사업의 수행) 사업을 수행한다. 본문.\n제9조(해석) 해석한다. 본문.\n제10조(기타) 기타 사항을 정한다."
    text += "".join(f"\n[별표{n}]\n" + "평가 항목과 배점, 제출 서류와 기한을 표로 정한다. " * 30 for n in range(1, 9))   # 표제 있는 별표 조각이 많아 전체 비율 대체에 안 걸리게
    cs = chunk_document(text)
    heads = [c.heading for c in cs]
    assert any(h.startswith("3. 절3") for h in heads) and sum(1 for h in heads if not h) <= 1


def test_bundled_regulations_are_labelled_with_name_version_and_draft():
    """한 파일에 묶인 규정은 규정마다 나눠 조각 첫 줄에 이름·판 날짜·안 여부·같은 문서의 더 늦은 판을 붙인다(12-27 LINC+ 단장 임기).
    쪽마다 되풀이되는 머리글 줄과 문장 줄, 부칙의 「제1조(시행일)」은 규정의 시작이 아니다."""
    from zzaimy.app.regulations import chunk_document, split_parts
    body = "사업단의 운영에 필요한 사항을 정한다. 세부 기준과 절차를 함께 적어 실질을 채운다. " * 4

    def reg(title, term, date, draft=False):
        head = f"{title}{'(안)' if draft else ''}\n학과장회 통과일자 : {'0000년 00월 00일' if draft else date}\n"
        return (head + f"제1조(목적) {body}\n제5조(단장) 단장의 임기는 {term}으로 하며 연임할 수 있다. {body}\n"
                f"제6조(하부조직) 팀을 둔다. {body}\n부칙\n제1조(시행일) 이 규정은 {date}부터 시행한다.\n")

    text = (reg("영남이공대학교 사업단 규정", "1년", "2017년 3월 1일", draft=True)
            + reg("영남이공대학교 사업단 규정", "2년", "2018년 6월 21일")
            + reg("영남이공대학교 현장실습 지침", "1년", "2018년 2월 22일"))
    assert [n for n, _ in split_parts(text)] == ["영남이공대학교 사업단 규정(안)", "영남이공대학교 사업단 규정", "영남이공대학교 현장실습 지침"]
    term1 = [c.content for c in chunk_document(text) if "임기는 1년" in c.content and "사업단 규정" in c.content.splitlines()[0]]
    assert term1 and "안(案)" in term1[0].splitlines()[0] and "더 늦은 판(2018-06-21)" in term1[0].splitlines()[0]
    # 한 규정 문서에서 쪽 머리글이 되풀이되고 부칙 제1조가 있어도 나누지 않는다
    one = reg("영남이공대학교 학칙", "2년", "2018년 4월 5일")
    paged = one.replace("제6조", "영남이공대학교 학칙\n제6조").replace("부칙", "영남이공대학교 학칙\n부칙") + "영남이공대학교 학칙\n제9조(해석) 정한다.\n"
    assert split_parts(paged) == []
