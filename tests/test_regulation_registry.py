from zzaimy.app import regulation_registry as rr


def test_groups_versions_and_picks_latest_revision_as_current():
    rows = [
        {"id": 1, "filename": "영남이공대학교 근로장학제도 운영 규정 · 2012년 2월 23일.hwp", "text": "근로장학제도 운영 규정 학과장회 통과일자 : 2012년 2월 23일 제1조", "trusted": 1},
        {"id": 2, "filename": "4-01 영남이공대학교 근로장학제도 운영 규정.hwp", "text": "학과장회 통과일자 : 2016년 3월 17일 제1조(목적) <개정 2020.3.1>", "trusted": 1},
        {"id": 3, "filename": "취업책임교원제 운영 규정(2013-11-28).hwp", "text": "통과일자 : 2013년 11월 28일"},
    ]
    regs = rr.build(rows)
    g = next(x for x in regs if "근로장학" in x["name"])
    assert len(g["versions"]) == 2 and g["current"]["id"] == 2 and g["current"]["latest"] == "2020-03-01" and g["code"] == "4-01"
    assert [v["status"] for v in g["versions"]] == ["현행", "구판"]
    assert next(x for x in regs if "취업책임" in x["name"])["current"]["passed"] == "2013-11-28"


def test_dates_from_compact_header():
    d = rr.dates_of("5-24-1 학생등록 규정 학과장회 통과일자 년월일 : 2025 10 30 제 장 총칙")
    assert d["passed"] == "2025-10-30"


def test_regulations_page_renders(tmp_path):
    from fastapi.testclient import TestClient
    from zzaimy.app.main import create_app
    from test_app import FakeDrafter, FakeProcessor
    app = create_app(db_path=tmp_path / "r.db", inbox_dir=tmp_path / "inbox", processor=FakeProcessor(), drafter=FakeDrafter(), password="test-only-password")
    c = TestClient(app)
    c.post("/login", data={"username": "zzaimy", "pw": "test-only-password"}, follow_redirects=False)
    r = c.get("/regulations")
    assert r.status_code == 200 and "규정 목록" in r.text


def test_prefer_current_drops_or_labels_old_versions(monkeypatch):
    from zzaimy.app import responder, regulation_registry as rr
    cur = {"id": 2, "latest": "2020-03-01", "trusted": True}
    monkeypatch.setattr(rr, "superseded", lambda db, i: cur if i == 1 else None)
    both = responder.prefer_current(None, [{"doc_id": 1, "reg_title": "근로장학"}, {"doc_id": 2, "reg_title": "근로장학"}])
    assert [h["doc_id"] for h in both] == [2]
    only_old = responder.prefer_current(None, [{"doc_id": 1, "reg_title": "근로장학"}])
    assert "구판" in only_old[0]["reg_title"] and "2020-03-01" in only_old[0]["reg_title"]


def test_future_dates_ignored():
    assert rr.dates_of("학과장회 통과일자 : 2099년 1월 1일 <개정 2020.3.1>")["latest"] == "2020-03-01"


def test_only_admin_shared_rules_decide_versions(tmp_path):
    import json
    from zzaimy.app.db import Database
    db = Database(tmp_path / "p.db")
    (tmp_path / "accounts.json").write_text(json.dumps({"boss": {"role": "dev"}, "kim": {"role": "staff"}}))
    with db._conn() as c:
        for i, (own, txt) in enumerate([("boss", "통과일자 : 2016년 3월 17일"), ("kim", "통과일자 : 2025년 1월 1일")], 1):
            c.execute("INSERT INTO documents (id, filename, stored_path, created_at, owner, doc_type, masked_text, status) VALUES (?, ?, 'x', '2026-01-01', ?, 'regulation', ?, 'done')",
                      (i, "근로장학 규정.hwp", own, txt))
    assert rr.superseded(db, 1) is None          # 담당자가 올린 늦은 날짜 판은 현행을 차지하지 못한다


def test_bundle_role_needs_head_word():
    import re, textwrap
    src = open("src/zzaimy/app/main.py", encoding="utf-8").read()
    i, j = src.index("    def _bundle_role("), src.index("    def _intake_bundle(")
    from zzaimy.app.project_documents import CRITERIA_KINDS
    ns = {"re": re, "_CRITERIA_KINDS": CRITERIA_KINDS, "_BASE_PLAN": re.compile(r"기본\s*계획|추진\s*계획|시행\s*계획|운영\s*계획")}
    exec(textwrap.dedent(src[i:j]), ns)
    role = ns["_bundle_role"]
    assert role("메모_학생 모집·충원 및 학습지속 지원체계.docx") == "intake"
    assert role("자료_사업추진 계획 총괄표.xlsx") == "intake"
    assert role("2026 지원사업 공고문.pdf") == "criteria"
    assert role("부트캠프 사업 공고(교육부 공고 제2025-247호).hwpx") == "criteria"
    assert role("지표정의서 및 평가편람(ver5).hwpx") == "criteria"


def test_untrusted_newer_version_needs_continuity():
    old_txt = "학과장회 통과일자 : 2016년 3월 17일 제1조(목적) 이 규정은 근로장학 운영에 필요한 사항을 정한다 <개정 2020.3.1> " * 5
    rows = [
        {"id": 1, "filename": "근로장학 규정.hwp", "text": old_txt, "trusted": 1},
        {"id": 2, "filename": "근로장학 규정 · 2025년 2월 28일.hwp", "text": old_txt + " <개정 2025.2.28>", "trusted": 0},   # 이력을 이은 새 판
    ]
    g = rr.build(rows)[0]
    assert g["current"]["id"] == 2
    fake = [rows[0], {"id": 3, "filename": "근로장학 규정.hwp", "text": "통과일자 : 2026년 1월 1일 전혀 다른 내용", "trusted": 0}]
    g = rr.build(fake)[0]
    assert g["current"]["id"] == 1 and next(v for v in g["versions"] if v["id"] == 3)["status"] == "확인 필요"


def test_repealed_by_another_regulation_is_marked():
    """다른 규정 부칙의 「…은 폐지한다」 를 읽어 폐지된 규정에 표시한다(12-27 규정 QA: 폐지 지침을 유효하다고 답함).
    폐지한 쪽이 더 늦은 판일 때만 — 옛 폐지 문장이 뒤에 새로 만든 같은 이름 규정을 덮지 않게."""
    from zzaimy.app.regulation_registry import build, repeals_of
    assert repeals_of("제3조(다른 규정의 폐지) 이 규정의 시행과 동시에 우리대학교 사이버강좌 운영 규정 및 사이버강좌 운영 지침은 폐지한다.") \
        == ["사이버강좌 운영 규정", "사이버강좌 운영 지침"]
    assert repeals_of("제 1 조(폐지일) 이 내규는 2018년 02월 22일자로 폐지한다.") == []
    assert repeals_of("이 개정 학칙 시행일부터 학부는 폐지하고") == []
    rows = [
        {"id": 1, "filename": "4-1 사이버강좌 운영 지침.hwp", "text": "사이버강좌 운영 지침\n부칙 (2012. 3. 1.)"},
        {"id": 2, "filename": "4-2 원격수업 운영 규정.hwp", "trusted": 1,
         "text": "원격수업 운영 규정\n부칙 (2021. 3. 1.)\n제3조 이 규정의 시행과 동시에 사이버강좌 운영 지침은 폐지한다."},
        {"id": 3, "filename": "4-3 학점 규정.hwp", "text": "학점 규정\n부칙 (2024. 3. 1.)"},
        {"id": 4, "filename": "4-4 옛 규정.hwp", "trusted": 1, "text": "옛 규정\n부칙 (2010. 3. 1.)\n이 규정 시행과 동시에 학점 규정은 폐지한다."},
        {"id": 5, "filename": "4-5 올린 규정.hwp", "text": "올린 규정\n부칙 (2026. 3. 1.)\n이 규정 시행과 동시에 원격수업 운영 규정은 폐지한다."},
    ]
    regs = {g["name"]: g for g in build(rows)}
    assert regs["사이버강좌 운영 지침"]["repealed_by"]["id"] == 2
    assert "repealed_by" not in regs["학점 규정"] and "repealed_by" not in regs["원격수업 운영 규정"]   # 믿지 않는 판(5)의 폐지 문장은 무시


def test_repeals_of_reads_enumerated_repeal_list():
    """「다음 각호의 훈령은 폐지한다. 1. … 7. …(제314호)」 처럼 목록으로 폐지한 이름도 읽는다(12-27 규정 QA b5-6313-7)."""
    from zzaimy.app.regulation_registry import repeals_of
    t = ("## 제8장 보칙\n제3조(훈령의 폐지) 다음 각호의 훈령은 폐지한다. 1. 대학혁신지원사업 관리운영규정(교육부훈령)(제306호)\n"
         "## 제8장 보칙\n2. 사회맞춤형 산학협력 선도전문대학 육성사업(LINC+) 운영 규정(교육부훈령)(제314호)\n"
         "부칙\n이 훈령은 공포한 날부터 시행한다.")
    got = repeals_of(t)
    assert got == ["대학혁신지원사업 관리운영규정", "사회맞춤형 산학협력 선도전문대학 육성사업(LINC+) 운영 규정"]
