"""문서 묶음 접수 — 공고·기본계획·지침은 프로젝트 기준 문서로, 계획서·양식은 접수 문서로, 이름은 묶음에서 뽑는다."""
import re

from fastapi.testclient import TestClient

from tests.test_app import FakeDrafter, FakeProcessor, FakeResponder
from zzaimy.app.main import create_app
from zzaimy.ingest import gdrive_files


def _client(tmp_path):
    app = create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "inbox",
                     processor=FakeProcessor(), drafter=FakeDrafter(), responder=FakeResponder())
    return app, TestClient(app)


def _files():
    return [
        ("file", ("2026학년도 AID 전환 중점 전문대학 지원사업 기본계획.hwp", b"hwp-bytes", "application/octet-stream")),
        ("file", ("[붙임2] 사업계획서 양식.hwp", b"hwp-form", "application/octet-stream")),
        ("file", ("붙임3. 사업비 집행 지침.pdf", b"%PDF-1.4", "application/pdf")),
        ("file", ("예산 편성표.xlsx", b"xlsx", "application/octet-stream")),
        ("file", ("발표자료.pptx", b"pptx", "application/octet-stream")),
    ]


def test_bundle_creates_project_and_splits_criteria_from_intake(tmp_path):
    app, c = _client(tmp_path)
    db = app.state.db
    r = c.post("/projects/bundle", data={"sector": "grant"}, files=_files(), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/project/")
    pid = int(r.headers["location"].split("/project/")[1].split("?")[0])
    project = db.get_project(pid)
    assert project["name"] == "2026학년도 AID 전환 중점 전문대학 지원사업"
    crit = {db.get_document(i)["filename"] for i in db.get_project_criteria_ids(pid)}
    assert crit == {"2026학년도 AID 전환 중점 전문대학 지원사업 기본계획.hwp", "붙임3. 사업비 집행 지침.pdf"}
    intake = {d["filename"] for d in db.list_documents("grant", project_id=pid)}
    assert intake == {"[붙임2] 사업계획서 양식.hwp", "예산 편성표.xlsx", "발표자료.pptx"}
    for d in db.list_documents("grant", project_id=pid):
        assert "반입" in d["stored_path"] and str(pid) in d["stored_path"] or "반입" in d["stored_path"]
    page = c.get(f"/project/{pid}?bundle=2+3").text
    assert "문서를 추가했습니다" in page and "예산 편성표" in page  # 화면은 확장자 없는 문서 제목


def test_bundle_with_explicit_name_and_added_to_existing_project(tmp_path):
    app, c = _client(tmp_path)
    db = app.state.db
    r = c.post("/projects/bundle", data={"sector": "grant", "name": "AID 전환"},
               files=_files()[:1], follow_redirects=False)
    pid = int(r.headers["location"].split("/project/")[1].split("?")[0])
    assert db.get_project(pid)["name"] == "AID 전환"
    r2 = c.post(f"/project/{pid}/bundle", files=_files()[3:], follow_redirects=False)
    assert r2.status_code == 303
    assert len(db.list_documents("grant", project_id=pid)) == 2
    assert c.post("/projects/bundle", data={"sector": "grant"}, follow_redirects=False).status_code == 400


def test_doc_view_falls_back_to_platform_page_without_google(tmp_path, monkeypatch):
    monkeypatch.setattr(gdrive_files, "account_for", lambda db, user, dept=None: "")
    app, c = _client(tmp_path)
    db = app.state.db
    did = db.add_document(filename="a.xlsx", stored_path=str(tmp_path / "a.xlsx"), doc_type="grant")
    r = c.get(f"/doc/{did}/view", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/doc/{did}?view=local"


def test_bytes_for_view_converts_office_and_restored_hwp(tmp_path):
    app, _ = _client(tmp_path)
    db = app.state.db
    x = tmp_path / "b.xlsx"; x.write_bytes(b"x")
    did = db.add_document(filename="b.xlsx", stored_path=str(x), doc_type="grant")
    data, name, mime, target = gdrive_files.bytes_for_view(db, db.get_document(did))
    assert name == "b.xlsx" and target.endswith("spreadsheet")
    h = tmp_path / "c.hwp"; h.write_bytes(b"h")
    hid = db.add_document(filename="c.hwp", stored_path=str(h), doc_type="grant")
    assert gdrive_files.bytes_for_view(db, db.get_document(hid))[3] == ""          # 추출 전 — 원본 그대로
    db.replace_doc_chunks(hid, [{"kind": "heading", "content": "제목", "page_no": 1},
                               {"kind": "text", "content": "본문 한 줄", "page_no": 1}])
    data, name, mime, target = gdrive_files.bytes_for_view(db, db.get_document(hid))
    assert name == "c.docx" and target.endswith("document") and data[:2] == b"PK"
    assert gdrive_files.view_url("X", "application/vnd.google-apps.spreadsheet").startswith("https://docs.google.com/spreadsheets/")


def test_chat_documents_api_lists_attachments_criteria_and_intake(tmp_path):
    app, c = _client(tmp_path)
    db = app.state.db
    r = c.post("/projects/bundle", data={"sector": "grant"}, files=_files()[:2], follow_redirects=False)
    pid = int(r.headers["location"].split("/project/")[1].split("?")[0])
    r2 = c.post("/chat/send", data={"question": "검토해 줘", "project_id": str(pid)},
                files={"attachment": ("메모.pdf", b"%PDF-1.4 memo", "application/pdf")}, follow_redirects=False)
    sid = int(r2.headers["location"].rsplit("/", 1)[-1])
    data = c.get(f"/api/chat/{sid}/documents").json()
    assert data["project"] == "2026학년도 AID 전환 중점 전문대학 지원사업"
    groups = {(d["group"], d["name"]) for d in data["documents"]}
    assert ("첨부 문서", "메모") in groups
    assert ("기준 문서", "2026학년도 AID 전환 중점 전문대학 지원사업 기본계획") in groups
    assert ("첨부 문서", "[붙임2] 사업계획서 양식") in groups          # 프로젝트에 올린 양식도 사용자 첨부
    assert [g["key"] for g in data["groups"]] == ["attached", "reference", "rules"]
    assert all(d["url"].endswith("/view") for d in data["documents"])
    assert c.get("/api/chat/9999/documents").status_code == 404


def test_doc_google_api_without_account_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(gdrive_files, "account_for", lambda db, user, dept=None: "")   # 운영 VM 의 실제 토큰과 무관하게
    app, c = _client(tmp_path)
    did = app.state.db.add_document(filename="a.xlsx", stored_path=str(tmp_path / "a.xlsx"), doc_type="grant")
    r = c.get(f"/api/doc/{did}/google")
    assert r.status_code == 400 and "구글 계정에서" in r.json()["detail"]        # 각자 학교 계정을 연결하라는 안내
    assert gdrive_files.embed_url("X", "application/vnd.google-apps.presentation") == "https://docs.google.com/presentation/d/X/edit?rm=minimal"
    assert gdrive_files.embed_url("X", "application/pdf") == "https://drive.google.com/file/d/X/preview"


def test_duplicate_hwp_view_uses_original_chunks(tmp_path):
    app, _ = _client(tmp_path)
    db = app.state.db
    o = tmp_path / "o.hwp"; o.write_bytes(b"h")
    orig = db.add_document(filename="o.hwp", stored_path=str(o), doc_type="grant")
    db.replace_doc_chunks(orig, [{"kind": "text", "content": "원본 본문", "page_no": 1}])
    d = tmp_path / "d.hwp"; d.write_bytes(b"h")
    dup = db.add_document(filename="d.hwp", stored_path=str(d), doc_type="grant")
    db.set_document_family(dup, "x", version_of=orig)
    data, name, mime, target = gdrive_files.bytes_for_view(db, db.get_document(dup))
    assert name == "d.docx" and data[:2] == b"PK" and target.endswith("document")


def test_titles_from_web_downloads_get_spaces_back():
    from zzaimy.app import storage

    assert storage.title_of("2026학년도+AID+전환+중점+전문대학+지원사업+공고문.pdf") == "2026학년도 AID 전환 중점 전문대학 지원사업 공고문"
    assert storage.title_of("2._2026-1학기_개설과목_관리_중_AI관련_교과목(01.27).xlsx") == "2. 2026-1학기 개설과목 관리 중 AI관련 교과목(01.27)"
    assert storage.title_of("2026년 AID 사업계획서 Ver.3.3 260401_2330.hwp") == "2026년 AID 사업계획서 Ver.3.3 260401_2330"


def test_bundle_name_from_web_download_names(tmp_path):
    app, c = _client(tmp_path)
    files = [("file", ("2026학년도+AID+전환+중점+전문대학+지원사업+공고문.pdf", b"%PDF-1.4", "application/pdf")),
             ("file", ("2026년 AID 전환 중점 전문대학 지원사업 사업계획서 Ver.3.3 260401_2330.hwp", b"h", "application/octet-stream"))]
    r = c.post("/projects/bundle", data={"sector": "grant"}, files=files, follow_redirects=False)
    pid = int(r.headers["location"].split("/project/")[1].split("?")[0])
    assert app.state.db.get_project(pid)["name"] == "2026학년도 AID 전환 중점 전문대학 지원사업"


def test_rightmost_title_cue_decides_kind():
    from zzaimy.app.doc_routing import guess_kind

    assert guess_kind("AID선정평가 지표정의서 및 평가편람(ver5).hwpx", "")[0] == "guideline"
    assert guess_kind("AID선정평가사업계획서 작성서식(ver5).hwpx", "")[0] == "form"
    assert guess_kind("규정 개정 신청서.hwp", "")[0] == "form"
    assert guess_kind("2026학년도 지원사업 기본계획.pdf", "")[0] == "basic_plan"      # 기본계획은 기준 문서 갈래


def test_project_doc_named_matches_title_words(tmp_path):
    app, c = _client(tmp_path)
    db = app.state.db
    r = c.post("/projects/bundle", data={"sector": "grant"}, files=_files()[:2], follow_redirects=False)
    pid = int(r.headers["location"].split("/project/")[1].split("?")[0])
    project = db.get_project(pid)
    f = app.state.project_doc_named
    assert f(project, 0, "사업계획서 양식으로 작성 시작하자")["filename"].endswith("사업계획서 양식.hwp")
    assert f(project, 0, "AID 전환 중점 전문대학 지원사업 기본계획을 독스로 열어 줘")["filename"].endswith("기본계획.hwp")
    assert f(project, 0, "기본계획을 독스로 열어 줘")["filename"].endswith("기본계획.hwp")   # 한 문서에만 있는 낱말이면 지목
    assert f(project, 0, "예산이 얼마야") is None


def test_working_on_a_project_document_links_its_docs_copy(tmp_path, monkeypatch):
    """"작성서식으로 작업하자" → 한글 양식을 독스로 바꿔 대화에 잇고, 이후 명령은 그 문서를 고친다."""
    from zzaimy.ingest import gdrive, gdrive_files

    app, c = _client(tmp_path)
    db = app.state.db
    r = c.post("/projects/bundle", data={"sector": "grant"}, files=_files()[:2], follow_redirects=False)
    pid = int(r.headers["location"].split("/project/")[1].split("?")[0])
    monkeypatch.setattr(gdrive, "list_accounts", lambda: ["staff@example.ac.kr"])
    monkeypatch.setattr(gdrive_files, "account_for", lambda db, user, dept=None: "staff@example.ac.kr")
    monkeypatch.setattr(gdrive_files, "has_file_scope", lambda email: True)
    monkeypatch.setattr(gdrive_files, "project_folder_for", lambda *a, **k: "folderX")
    made = {}
    def fake_copy(db_, doc, email, folder, http=None):
        made["doc"] = doc["filename"]
        return {"id": "gdoc1", "mime": "application/vnd.google-apps.document", "url": "https://docs.google.com/document/d/gdoc1/edit"}
    monkeypatch.setattr(gdrive_files, "google_copy", fake_copy)
    monkeypatch.setattr(gdrive_files, "copy_document", lambda email, fid, title, folder=None, http=None:
                        {"id": "work1", "name": title, "mime": "application/vnd.google-apps.document", "url": "https://docs.google.com/document/d/work1/edit"})
    r = c.post("/chat/send", data={"question": "사업계획서 양식으로 작업하자", "project_id": str(pid)}, follow_redirects=False)
    sid = int(r.headers["location"].rsplit("/", 1)[-1])
    assert made["doc"].endswith("사업계획서 양식.hwp")
    import json
    assert json.loads(db.get_setting(f"chat_google_doc:{sid}", ""))["doc"] == "work1"      # 원본 변환본(gdoc1)이 아니라 복제본
    page = c.get(r.headers["location"]).text
    assert "복제본" in page and "원본 서식은 그대로" in page
    assert db.list_files(kind="google", session_id=sid)[0]["name"].startswith("[붙임2] 사업계획서 양식 작업본")


def test_project_doc_named_ignores_dates_and_versions(tmp_path):
    app, _ = _client(tmp_path)
    db = app.state.db
    pid = db.create_project("grant", "AID")
    db.add_document(filename="20260219-AID선정평가사업계획서 작성서식(ver5).hwpx", stored_path=str(tmp_path / "a.hwpx"), doc_type="grant", project_id=pid)
    db.add_document(filename="20260219-AID선정평가 지표정의서 및 평가편람(ver5).hwpx", stored_path=str(tmp_path / "b.hwpx"), doc_type="grant", project_id=pid)
    f = app.state.project_doc_named
    assert f(db.get_project(pid), 0, "AID선정평가사업계획서 작성서식으로 작업하자")["filename"].endswith("작성서식(ver5).hwpx")
    assert f(db.get_project(pid), 0, "지표정의서 및 평가편람을 독스로 열어 줘")["filename"].endswith("평가편람(ver5).hwpx")
    db.add_document(filename="2026년 AID 전환 중점 전문대학 지원사업 합본 20260403 0900.pdf", stored_path=str(tmp_path / "c.pdf"), doc_type="grant", project_id=pid)
    db.add_document(filename="2026년 AID 전환 중점 전문대학 지원사업 사업계획서 Ver.3.3 260401_2330.hwp", stored_path=str(tmp_path / "d.hwp"), doc_type="grant", project_id=pid)
    assert f(db.get_project(pid), 0, "사업계획서 합본 그림 쪽 판독해 줘")["filename"].endswith("합본 20260403 0900.pdf")   # 짧게 불러도, '사업계획서'는 흔한 낱말
    assert f(db.get_project(pid), 0, "작성서식으로 작업하자")["filename"].endswith("작성서식(ver5).hwpx")


def test_ambiguous_document_reference_asks_instead_of_guessing(tmp_path, monkeypatch):
    from zzaimy.ingest import gdrive, gdrive_files

    app, c = _client(tmp_path)
    db = app.state.db
    pid = db.create_project("grant", "AID")
    db.add_document(filename="사업계획서 작성서식 2025.hwpx", stored_path=str(tmp_path / "a.hwpx"), doc_type="grant", project_id=pid)
    db.add_document(filename="사업계획서 작성서식 2026.hwpx", stored_path=str(tmp_path / "b.hwpx"), doc_type="grant", project_id=pid)
    monkeypatch.setattr(gdrive, "list_accounts", lambda: ["staff@example.ac.kr"])
    r = c.post("/chat/send", data={"question": "사업계획서 작성서식으로 작업하자", "project_id": str(pid)}, follow_redirects=False)
    page = c.get(r.headers["location"]).text
    assert "어느 문서로 작업할지 분명하지 않습니다" in page and "작성서식 2025" in page and "작성서식 2026" in page
    assert not db.get_setting(f"chat_google_doc:{int(r.headers['location'].rsplit('/', 1)[-1])}", "")


def test_project_evidence_uses_intake_documents(tmp_path, monkeypatch):
    """절 작성 지시면 재료는 프로젝트의 접수 문서(합본·지난 계획서)에서 온다 — 같은 절이 없으면 낱말이 겹치는 조각이 재료로 붙고,
    27B 는 그 재료와 대상 절 본문을 받아 쓴다(절 작성 에이전트)."""
    from zzaimy.app import gdocs_agent
    from zzaimy.ingest import gdocs, gdrive
    import json

    app, c = _client(tmp_path)
    db = app.state.db
    pid = db.create_project("grant", "AID")
    did = db.add_document(filename="사업계획서 합본.pdf", stored_path=str(tmp_path / "h.pdf"), doc_type="grant", project_id=pid)
    db.update_document(did, status="reviewed")
    db.replace_doc_chunks(did, [{"kind": "text", "content": "대학의 AI·DX 교육여건 분석: 재학생 3,200명 가운데 AI 관련 교과목 이수자는 41%이며 산업체 수요 조사 결과 데이터 분석 인력이 부족하다.", "page_no": 12},
                               {"kind": "text", "content": "예산 편성은 인건비와 운영비로 나눈다.", "page_no": 80}])
    sid = db.create_chat_session("작성", project_id=pid, owner="zzaimy")
    db.set_setting(f"chat_google_doc:{sid}", json.dumps({"doc": "docA", "account": "staff@example.ac.kr"}))
    seen = {}
    from zzaimy.app import chat_documents
    monkeypatch.setattr(chat_documents, "material", lambda db_, sid_, owner_: "[연결 문서] 사업계획서 작성서식 작업본")
    monkeypatch.setattr(gdrive, "list_accounts", lambda: ["staff@example.ac.kr"])
    info = {"title": "작업본", "end": 200, "text": "1. 대학의 여건\n1.1. 대학의 AI·DX 교육여건 분석\n【작성방법】 지역 동향·인력수요 | 표\n1.2. 특성화 방향\n【작성방법】 비전",
            "sections": [{"index": 1, "level": 2, "heading": "1. 대학의 여건", "start": 1, "end": 10, "chars": 0, "table_end": 0},
                         {"index": 2, "level": 3, "heading": "1.1. 대학의 AI·DX 교육여건 분석", "start": 10, "end": 30, "chars": 0, "table_end": 60},
                         {"index": 3, "level": 3, "heading": "1.2. 특성화 방향", "start": 60, "end": 90, "chars": 0, "table_end": 120}]}
    monkeypatch.setattr(gdocs, "get", lambda email, doc, http=None: info)
    def fake_run(db_, session_id, owner, command, link, *, client, data_dir, scrub=None, evidence=None, confirm=False, http=None, **kw):
        seen["command"] = command; seen["materials"] = kw.get("materials", ""); seen["focus"] = kw.get("focus"); seen["refs"] = kw.get("references")
        return "「1.1」 아래에 300자 추가", [{"op": "insert", "section": 2, "text": "…"}]
    monkeypatch.setattr(gdocs_agent, "run", fake_run)
    from zzaimy.generate import client as _gc
    monkeypatch.setattr(_gc, "VllmClient", lambda *a, **k: object())
    r = c.post("/chat/send", data={"question": "합본의 대학 AI·DX 교육여건 분석 내용으로 1.1 절을 채워 줘", "session_id": str(sid)}, follow_redirects=False)
    assert seen["focus"]["heading"].startswith("1.1.") and "1.1." in seen["command"]
    assert "《사업계획서 합본》 (낱말 겹침)" in seen["materials"] and "교육여건 분석" in seen["materials"] and "작성방법" in seen["materials"]
    last = db.list_chats(sid)[-1]
    assert last["role"] == "assistant", last
    assert "300자 추가" in last["content"], last["content"]
    assert "다음 절 쓰기 · 「" in c.get(r.headers["location"]).text          # 남은 빈 절(1.2)이 있어 이어가기 선택지


def test_text_layer_cleans_bad_glyphs():
    from zzaimy.app.pipeline import _clean_glyphs

    assert _clean_glyphs("사업추진￾ 목표\r\n 항목") == "사업추진 목표\r\n· 항목"


def test_project_evidence_targets_named_document_and_skips_form_source(tmp_path, monkeypatch):
    from zzaimy.app import chat_documents, gdocs_agent
    from zzaimy.ingest import gdrive
    import json

    app, c = _client(tmp_path)
    db = app.state.db
    pid = db.create_project("grant", "AID")
    form = db.add_document(filename="사업계획서 작성서식.hwpx", stored_path=str(tmp_path / "f.hwpx"), doc_type="grant", project_id=pid)
    merged = db.add_document(filename="사업계획서 합본.pdf", stored_path=str(tmp_path / "h.pdf"), doc_type="grant", project_id=pid)
    for d in (form, merged):
        db.update_document(d, status="reviewed")
    db.replace_doc_chunks(form, [{"kind": "text", "content": "【작성방법】 대학의 AI·DX 교육여건 분석 결과를 기술하고 지역 산업 여건과 인력수요를 분석하라.", "page_no": 2}])
    db.replace_doc_chunks(merged, [{"kind": "text", "content": "대학의 AI·DX 교육여건 분석: 재학생 3,200명 가운데 AI 교과목 이수자 41%, 지역 산업 여건은 제조업 중심이며 인력수요 조사 결과 데이터 인력이 부족하다.", "page_no": 12}])
    sid = db.create_chat_session("작성", project_id=pid, owner="zzaimy")
    db.set_setting(f"chat_google_doc:{sid}", json.dumps({"doc": "work1", "account": "staff@example.ac.kr"}))
    db.add_file("google", "https://docs.google.com/document/d/work1/edit", name="작업본", session_id=sid, doc_id=form)
    seen = {}
    monkeypatch.setattr(chat_documents, "material", lambda db_, sid_, owner_: "[연결 문서] 작업본")
    monkeypatch.setattr(gdrive, "list_accounts", lambda: ["staff@example.ac.kr"])
    def fake_run(db_, session_id, owner, command, link, *, client, data_dir, scrub=None, evidence=None, confirm=False, http=None):
        seen["evidence"] = evidence or []
        return "적용됨: 1곳", []
    monkeypatch.setattr(gdocs_agent, "run", fake_run)
    from zzaimy.generate import client as _gc
    monkeypatch.setattr(_gc, "VllmClient", lambda *a, **k: object())
    c.post("/chat/send", data={"question": "대학의 AI·DX 교육여건 분석 절을 채워 줘", "session_id": str(sid)}, follow_redirects=False)
    assert all(e["doc_id"] != form for e in seen["evidence"]) and any(e["doc_id"] == merged for e in seen["evidence"])
    c.post("/chat/send", data={"question": "사업계획서 합본의 교육여건 분석 내용으로 절을 채워 줘", "session_id": str(sid)}, follow_redirects=False)
    assert [e["doc_id"] for e in seen["evidence"]] == [merged]


def test_project_suggestions_and_read_command(tmp_path, monkeypatch):
    """무조건 돌리지 않고 제안한다: 양식이 있으면 '작성 시작', 그림 쪽이 있으면 '판독'. 판독 명령은 지목한 문서를 읽어 조각을 더한다."""
    from zzaimy.ingest import gdrive

    app, c = _client(tmp_path)
    db = app.state.db
    pid = db.create_project("grant", "AID", owner="zzaimy")
    form = db.add_document(filename="사업계획서 작성서식.hwpx", stored_path=str(tmp_path / "f.hwpx"), doc_type="grant", project_id=pid)
    merged = db.add_document(filename="사업계획서 합본.pdf", stored_path=str(tmp_path / "사업계획서 합본.pdf"), doc_type="grant", project_id=pid)
    db.update_document(form, status="reviewed"); db.set_document_kind(form, "form")
    db.update_document(merged, status="reviewed")
    page = c.get(f"/project/{pid}").text
    assert "다음 작업 제안" not in page
    assert 'value="사업계획서 작성서식으로 작업하자"' not in page
    monkeypatch.setattr(gdrive, "list_accounts", lambda: [])
    r = c.post("/chat/send", data={"question": "사업계획서 합본 그림 쪽 판독해 줘", "project_id": str(pid)}, follow_redirects=False)
    page = c.get(r.headers["location"]).text
    assert "그림 쪽 1쪽" in page and "조각 1개" in page
    assert any("판독: 대외여건" in ch["content"] for ch in db.list_doc_chunks(merged))
    assert c.post(f"/doc/{merged}/read-pages", follow_redirects=False).status_code == 303


def test_vision_pages_are_not_reread(tmp_path):
    app, _ = _client(tmp_path)
    db = app.state.db
    did = db.add_document(filename="x.pdf", stored_path=str(tmp_path / "x.pdf"), doc_type="grant")
    db.append_doc_chunks(did, [{"kind": "text", "content": "판독 글", "page_no": 3}], replace_pages=[3])
    db.append_doc_chunks(did, [{"kind": "text", "content": "판독 글 다시", "page_no": 3}], replace_pages=[3])
    assert db.vision_pages(did) == [3] and len(db.list_doc_chunks(did)) == 1


def test_new_chat_with_a_document_set_creates_project_and_links_past_materials(tmp_path, monkeypatch):
    """새 채팅에 문서 세트를 던지면 프로젝트가 생기고(기준/접수 분리), 같은 사업의 지난 기준 문서가 이어진다."""
    from zzaimy.ingest import gdrive

    app, c = _client(tmp_path)
    db = app.state.db
    old = db.add_document(filename="2025학년도 AID 전환 중점 전문대학 지원사업 공고문.pdf", stored_path=str(tmp_path / "old.pdf"),
                          doc_type="regulation", owner="zzaimy")
    db.update_document(old, status="reviewed")
    monkeypatch.setattr(gdrive, "list_accounts", lambda: [])
    r = c.post("/chat/send", data={"question": "이 사업 계획서 작성을 준비하자"}, files=[("attachment", f[1]) for f in _files()[:3]], follow_redirects=False)
    assert r.status_code == 303
    sid = int(r.headers["location"].rsplit("/", 1)[-1])
    session = db.get_chat_session(sid)
    pid = int(session["project_id"])
    project = db.get_project(pid)
    assert project["name"] == "2026학년도 AID 전환 중점 전문대학 지원사업"
    crit = set(db.get_project_criteria_ids(pid))
    assert old in crit and len(crit) == 3                      # 기본계획·지침 + 지난 공고
    assert len(db.list_documents("grant", project_id=pid)) == 1  # 양식
    msgs = db.list_chats(sid)
    assert msgs[0]["content"].count("[첨부#") == 3 and msgs[0]["content"].endswith("이 사업 계획서 작성을 준비하자")
    assert "프로젝트 「2026학년도 AID 전환 중점 전문대학 지원사업」을 만들었습니다" in msgs[1]["content"]
    assert "지난 자료 「2025학년도 AID 전환 중점 전문대학 지원사업 공고문」" in msgs[1]["content"]
    page = c.get(f"/chat/{sid}").text
    assert page.count('class="chat-attach"') == 3


def test_existing_chat_accepts_several_attachments(tmp_path):
    app, c = _client(tmp_path)
    db = app.state.db
    r = c.post("/chat/send", data={"question": "자료 올립니다"},
               files=[("attachment", ("a.pdf", b"%PDF-1.4 a", "application/pdf")), ("attachment", ("b.pdf", b"%PDF-1.4 b", "application/pdf"))],
               follow_redirects=False)
    sid = int(r.headers["location"].rsplit("/", 1)[-1])
    # 첨부가 두 건 이상이면 문서 세트로 보고 프로젝트를 만든다. 한 건이면 첨부만 남긴다.
    assert db.get_chat_session(sid)["project_id"] is not None
    r2 = c.post("/chat/send", data={"question": "하나만"}, files=[("attachment", ("c.pdf", b"%PDF-1.4 c", "application/pdf"))], follow_redirects=False)
    sid2 = int(r2.headers["location"].rsplit("/", 1)[-1])
    assert db.get_chat_session(sid2)["project_id"] is None
    assert db.list_chats(sid2)[0]["content"].startswith("[첨부#")


def test_startup_unlocks_chats_left_without_an_answer(tmp_path):
    from tests.test_app import FakeDrafter, FakeProcessor, FakeResponder
    from zzaimy.app.db import Database
    from zzaimy.app.main import create_app

    db = Database(tmp_path / "t.db")
    sid = db.create_chat_session("끊긴 대화", owner="zzaimy")
    db.add_chat(sid, "user", "합본 그림 쪽 판독해 줘")
    app = create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "inbox", processor=FakeProcessor(), drafter=FakeDrafter(), responder=FakeResponder())
    with TestClient(app) as c:
        msgs = app.state.db.list_chats(sid)
        assert msgs[-1]["role"] == "assistant" and "다시 시작" in msgs[-1]["content"]
        r = c.post("/chat/send", data={"question": "다시 보냄", "session_id": str(sid)}, follow_redirects=False)
        assert r.status_code == 303 and app.state.db.list_chats(sid)[-1]["content"] != "합본 그림 쪽 판독해 줘"


def test_vision_off_latch_expires(monkeypatch):
    from zzaimy.app import pipeline as p

    p._vision_state.update({"fails": 0, "off": False, "off_at": 0.0})
    p._vision_switch_off()
    assert p._vision_off() is True
    p._vision_state["off_at"] -= p.VISION_OFF_S + 1
    assert p._vision_off() is False and p._vision_state["fails"] == 0


def test_chat_delete_removes_session_but_keeps_documents(tmp_path):
    app, c = _client(tmp_path)
    db = app.state.db
    r = c.post("/chat/send", data={"question": "검토해 줘"}, files={"attachment": ("메모.pdf", b"%PDF-1.4 m", "application/pdf")}, follow_redirects=False)
    sid = int(r.headers["location"].rsplit("/", 1)[-1])
    db.set_setting(f"chat_google_doc:{sid}", "{}")
    doc_id = db.list_files(kind="attachment", session_id=sid)[0]["doc_id"]
    r2 = c.post(f"/chat/{sid}/delete", follow_redirects=False)
    assert r2.status_code == 303 and db.get_chat_session(sid) is None and db.list_chats(sid) == []
    assert db.get_document(doc_id) is not None and not db.get_setting(f"chat_google_doc:{sid}", "")
    assert c.post("/chat/99999/delete", follow_redirects=False).status_code in (403, 404)


def test_upload_file_reuses_same_name_in_folder(monkeypatch):
    import httpx
    from zzaimy.ingest import gdrive, gdrive_files

    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((req.method, req.url.path, dict(req.url.params)))
        if req.url.path == "/drive/v3/files" and req.method == "GET":
            return httpx.Response(200, json={"files": [{"id": "old1", "name": "예산 편성표", "mimeType": "application/vnd.google-apps.spreadsheet"}]})
        return httpx.Response(500)
    monkeypatch.setattr(gdrive, "access_token", lambda email, http: "AT")
    http = httpx.Client(transport=httpx.MockTransport(handler))
    out = gdrive_files.upload_file("a@b", b"x", "예산 편성표.xlsx", gdrive_files.CONVERT[".xlsx"][0], "folder1",
                                   convert_to=gdrive_files.CONVERT[".xlsx"][1], http=http)
    assert out["id"] == "old1" and out.get("reused") and all(m == "GET" for m, _p, _q in calls)   # 업로드(POST)를 하지 않았다


def test_chat_shows_only_the_answers_own_chips(tmp_path):
    """선택지는 답변이 낸 것만 — 프로젝트·연결 문서 상태로 만든 고정 제안은 없다."""
    app, c = _client(tmp_path)
    db = app.state.db
    pid = db.create_project("grant", "AID", owner="zzaimy")
    form = db.add_document(filename="사업계획서 작성서식.hwpx", stored_path=str(tmp_path / "f.hwpx"), doc_type="grant", project_id=pid)
    db.update_document(form, status="reviewed"); db.set_document_kind(form, "form")
    sid = db.create_chat_session("작성", project_id=pid, owner="zzaimy")
    db.add_chat(sid, "user", "안녕"); db.add_chat(sid, "assistant", "네")
    page = c.get(f"/chat/{sid}").text
    assert 'class="chat-suggestions"' not in page and "작성을 시작할까요" not in page
    assert c.get(f"/chat/{sid}/messages").json()["suggestions"] == []
    db.set_setting(f"chat_google_doc:{sid}", '{"doc": "d1", "account": "a@b"}')
    assert 'class="chat-suggestions"' not in c.get(f"/chat/{sid}").text                     # 연결만으로는 안 띄운다
    db.set_setting(f"chat_options:{sid}", '[{"kind": "continue", "text": "이어서 다음 절 채우기", "question": "다음 절 채워 줘"}]')
    page = c.get(f"/chat/{sid}").text
    assert 'class="chat-suggestions"' in page and "이어서 다음 절 채우기" in page
    assert [s["kind"] for s in c.get(f"/chat/{sid}/messages").json()["suggestions"]] == ["continue"]


def test_context_options_take_precedence_and_clear_on_next_question(tmp_path, monkeypatch):
    from zzaimy.ingest import gdrive

    app, c = _client(tmp_path)
    db = app.state.db
    pid = db.create_project("grant", "AID", owner="zzaimy")
    for n in ("사업계획서 작성서식 2025.hwpx", "사업계획서 작성서식 2026.hwpx"):
        d = db.add_document(filename=n, stored_path=str(tmp_path / n), doc_type="grant", project_id=pid); db.update_document(d, status="reviewed")
    monkeypatch.setattr(gdrive, "list_accounts", lambda: ["staff@example.ac.kr"])
    r = c.post("/chat/send", data={"question": "사업계획서 작성서식으로 작업하자", "project_id": str(pid)}, follow_redirects=False)
    sid = int(r.headers["location"].rsplit("/", 1)[-1])
    page = c.get(r.headers["location"]).text
    # 후보 둘이 선택지로 — 조사는 받침대로(2025 → 로, 2026 → 으로)
    assert "아래에서 골라 주세요" in page and len(re.findall(r"」(?:으로|로) 작업</button>", page)) == 2
    assert "2025」로 작업</button>" in page and "2026」으로 작업</button>" in page
    data = c.get(f"/chat/{sid}/messages").json()
    assert [o["kind"] for o in data["suggestions"]] == ["pick", "pick"]
    c.post("/chat/send", data={"question": "다른 질문", "session_id": str(sid)}, follow_redirects=False)
    assert not db.get_setting(f"chat_options:{sid}", "")                                  # 다음 질문이 오면 지워진다



def test_document_store_page_lists_intake_documents_and_basic_plan_kind(tmp_path):
    """접수·첨부 문서는 라이브러리 목록에 갈래와 함께 보인다(문서함의 같은 목록은 라이브러리로 합쳤다). '기본계획'은 기준 갈래다."""
    from zzaimy.app.doc_routing import guess_kind

    assert guess_kind("2026학년도 AID 전환 중점 전문대학 지원사업 기본계획.pdf", "")[0] == "basic_plan"
    assert guess_kind("2026년 AID 사업계획서 Ver.3.3.hwp", "")[0] == "plan"
    app, c = _client(tmp_path)
    db = app.state.db
    pid = db.create_project("grant", "AID", owner="zzaimy")
    d = db.add_document(filename="사업계획서 합본.pdf", stored_path=str(tmp_path / "h.pdf"), doc_type="grant", project_id=pid)
    db.update_document(d, status="reviewed"); db.set_document_kind(d, "plan")
    page = c.get("/?type=all").text
    assert "사업계획서 합본" in page and f'href="/doc/{d}"' in page and "AID" in page and "계획서" in page
    assert "접수·첨부 문서" not in c.get("/?type=all&use=criteria").text


def test_finishing_command_asks_before_removing_boxes(tmp_path, monkeypatch):
    from zzaimy.app import chat_documents
    from zzaimy.ingest import gdocs, gdrive
    import json

    app, c = _client(tmp_path)
    db = app.state.db
    sid = db.create_chat_session("작성", owner="zzaimy")
    db.set_setting(f"chat_google_doc:{sid}", json.dumps({"doc": "docA", "account": "staff@example.ac.kr"}))
    monkeypatch.setattr(chat_documents, "material", lambda db_, sid_, owner_: "[연결 문서] 작업본")
    monkeypatch.setattr(gdrive, "list_accounts", lambda: ["staff@example.ac.kr"])
    calls = []
    monkeypatch.setattr(gdocs, "remove_instruction_boxes", lambda email, doc, *, user, data_dir, http=None, dry_run=False: (calls.append(dry_run) or {"ok": True, "count": 7}))
    from zzaimy.generate import client as _gc
    monkeypatch.setattr(_gc, "VllmClient", lambda *a, **k: object())
    c.post("/chat/send", data={"question": "작성방법 상자 지워 줘", "session_id": str(sid)}, follow_redirects=False)
    assert calls == [True] and "7개" in db.list_chats(sid)[-1]["content"] and db.get_setting(f"chat_pending_boxes:{sid}", "") == "1"
    c.post("/chat/send", data={"question": "안내 상자 삭제 확인, 지워 줘", "session_id": str(sid)}, follow_redirects=False)
    assert calls == [True, False] and "7개를 지웠습니다" in db.list_chats(sid)[-1]["content"]


def test_receipt_number_can_be_changed_and_institution_saved(tmp_path):
    app, c = _client(tmp_path)
    db = app.state.db
    d1 = db.add_document(filename="a.pdf", stored_path=str(tmp_path / "a.pdf"), doc_type="grant")
    d2 = db.add_document(filename="b.pdf", stored_path=str(tmp_path / "b.pdf"), doc_type="grant")
    r = c.post(f"/doc/{d1}/receipt", data={"receipt_no": "2026-국고-0099"}, follow_redirects=False)
    assert r.status_code == 303 and db.get_document(d1)["receipt_no"] == "2026-국고-0099"
    r = c.post(f"/doc/{d2}/receipt", data={"receipt_no": "2026-국고-0099"}, follow_redirects=False)
    assert r.headers["location"].endswith("err=receipt_dup")
    r = c.post(f"/doc/{d2}/receipt", data={"receipt_no": "이상한번호"}, follow_redirects=False)
    assert r.headers["location"].endswith("err=receipt")
    page = c.get(f"/doc/{d1}").text
    assert 'name="receipt_no"' in page and 'value="2026-국고-0099"' in page          # 접수번호 수정 창(관리 모달)
    from zzaimy.app import institution
    for k, v in (("대학명", "영남이공대학교"), ("총장", "홍길동")):
        institution.set_fact(db, k, v)
    f = institution.facts(db)
    assert f["대학명"] == "영남이공대학교" and f["총장"] == "홍길동"
    page = c.get("/?type=all&use=criteria").text
    assert 'id="institution"' not in page
    assert 'action="/institution"' not in page
    assert "없음 — 문서에 ○○○ 로 남습니다" not in page


def test_agent_asks_for_missing_values_with_a_form_and_remembers_the_answer(tmp_path, monkeypatch):
    """절을 쓰다 모델이 asks 를 내면 답 아래 입력 양식(kind=form)이 뜨고, 담당자의 답은 프로젝트 값으로 기억돼 다음 재료에 들어간다."""
    from zzaimy.app import asks, chat_documents, gdocs_agent
    from zzaimy.ingest import gdocs, gdrive
    import json

    app, c = _client(tmp_path)
    db = app.state.db
    pid = db.create_project("grant", "AID", owner="zzaimy")
    sid = db.create_chat_session("작성", project_id=pid, owner="zzaimy")
    db.set_setting(f"chat_google_doc:{sid}", json.dumps({"doc": "docA", "account": "staff@example.ac.kr"}))
    monkeypatch.setattr(chat_documents, "material", lambda db_, sid_, owner_: "[연결 문서] 작업본")
    monkeypatch.setattr(gdrive, "list_accounts", lambda: ["staff@example.ac.kr"])
    info = {"title": "작업본", "end": 100, "text": "1.1. 요약\n【작성방법】 사업단명을 쓴다",
            "sections": [{"index": 1, "level": 3, "heading": "1.1. 요약", "start": 1, "end": 20, "chars": 0, "table_end": 40, "body_chars": 0, "text": "1.1. 요약\n【작성방법】 사업단명을 쓴다"}]}
    monkeypatch.setattr(gdocs, "get", lambda email, doc, http=None: info)
    seen = {}
    def fake_run(db_, session_id, owner, command, link, *, client, data_dir, scrub=None, evidence=None, confirm=False, http=None, **kw):
        seen["materials"] = kw.get("materials", "")
        asks.add_pending(db_, session_id, [{"name": "사업단명", "hint": "요약서 표"}])       # 모델이 물어야 한다고 낸 값
        return "「1.1」 아래에 120자 추가", [{"op": "insert", "section": 1, "text": "…"}]
    monkeypatch.setattr(gdocs_agent, "run", fake_run)
    from zzaimy.generate import client as _gc
    monkeypatch.setattr(_gc, "VllmClient", lambda *a, **k: object())
    c.post("/chat/send", data={"question": "1.1 절 작성해 줘", "session_id": str(sid)}, follow_redirects=False)
    last = db.list_chats(sid)[-1]["content"]
    opts = json.loads(db.get_setting(f"chat_options:{sid}", ""))
    assert "사업단명" in last and opts[0]["kind"] == "form" and opts[0]["fields"][0]["name"] == "사업단명"
    # 입력 양식 제출(field_<이름> + template) → 서버가 문장으로 합쳐 기억한다
    c.post("/chat/send", data={"question": opts[0]["question"], "template": opts[0]["template"], "field_사업단명": "AI-X 사업단", "session_id": str(sid)}, follow_redirects=False)
    last = db.list_chats(sid)[-1]["content"]
    assert "기억했습니다" in last and "AI-X 사업단" in last and asks.pending(db, sid) == []
    assert asks.facts(db, {"id": sid, "project_id": pid})["사업단명"] == "AI-X 사업단"
    c.post("/chat/send", data={"question": "1.1 절을 다시 써 줘", "session_id": str(sid)}, follow_redirects=False)
    assert "사업단명: AI-X 사업단" in seen["materials"]                       # 다음 작성 재료에 들어간다


def test_bundle_drop_only_when_message_sets_up_not_when_it_asks_a_task():
    # 「첨부한 양식에 메모 내용으로 보고서 써 줘」 + 파일 둘은 프로젝트를 만들지 않고 그 요청을 처리한다(12-02 실사용 시험)
    from zzaimy.app.chat_routes import bundle_drop
    assert bundle_drop("이 사업 계획서 작성을 준비하자") and bundle_drop("자료 올립니다") and bundle_drop("특성화 프로젝트로 만들어 줘")
    assert not bundle_drop("첨부한 양식에 참가 메모 내용으로 바이브톤 참가 보고서 써 줘. 한 페이지 넘게")


def test_short_task_with_files_is_not_a_bundle():
    # 「요약해 줘」 가 12자 이하라 프로젝트가 되던 것(12-02 점검) — 할 일이 있으면 처리한다
    from zzaimy.app.chat_routes import bundle_drop
    assert not bundle_drop("요약해 줘") and not bundle_drop("비교해 줘") and not bundle_drop("자료 올립니다. 이걸로 계획서 써 주세요")
    assert bundle_drop("자료 올립니다") and bundle_drop("이 사업 계획서 작성을 준비하자")
