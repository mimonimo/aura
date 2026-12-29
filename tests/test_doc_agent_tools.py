"""문서 작업 에이전트의 도구 — 모델이 고른 절·값·문서를 코드가 다시 낱말 규칙으로 짐작하지 않고 그대로 쓰는지 본다.

가짜 Writer 가 정해진 JSON 걸음을 내고, 구글 독스는 test_gdocs 의 가짜 API(docA)를 쓴다. 구글에는 아무것도 보내지 않는다."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from test_app import FakeDrafter, FakeProcessor, FakeResponder
from test_gdocs import docs_env  # noqa: F401 — 픽스처
from zzaimy.app import asks, context_plan, drafting, gdocs_agent
from zzaimy.app.main import create_app


@pytest.fixture(autouse=True)
def _gdocs_editor(monkeypatch):
    """이 파일은 구글 독스 작업본 쪽 도구를 본다 — 편집기 기본(웹 한글 기안기) 대신 구글 문서를 고른 사람으로."""
    from zzaimy.app import webhwp
    monkeypatch.setattr(webhwp, "DEFAULT_EDITOR", "gdocs")


def _step(action, **args):
    return json.dumps({"thought": "t", "action": action, "args": args}, ensure_ascii=False)


class _Agent:
    """에이전트 루프만 부르는 가짜 Writer — 걸음을 차례로 내고, 다 쓰면 finish."""

    def __init__(self, steps):
        self.steps, self.model, self._extra = list(steps), "fake", {}
        outer = self

        class _C:
            def create(self, **kw):
                content = outer.steps.pop(0) if outer.steps else _step("finish", message="끝")
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])
        self.client = SimpleNamespace(chat=SimpleNamespace(completions=_C()))


@pytest.fixture()
def agent_app(docs_env, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ZZAIMY_DOC_AGENT", "1")
    app = create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "inbox",
                     processor=FakeProcessor(), drafter=FakeDrafter(), responder=FakeResponder())
    return app, TestClient(app)


def _use_agent(monkeypatch, steps):
    from zzaimy.generate import client as _gc

    fake = _Agent(steps)
    monkeypatch.setattr(_gc, "VllmClient", lambda *a, **k: fake)
    return fake


def _episodes(tmp_path):
    p = tmp_path / "doc_agent_episodes.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def _no_regex(*a, **k):
    raise AssertionError("에이전트 경로가 낱말 규칙으로 절을 다시 고르면 안 된다")


def _stub_drafting(monkeypatch, runs):
    monkeypatch.setattr(drafting, "target_sections", _no_regex)
    monkeypatch.setattr(drafting, "looks_like_section_draft", _no_regex)
    monkeypatch.setattr(context_plan, "plan", lambda *a, **k: {"needs": []})
    monkeypatch.setattr(context_plan, "execute", lambda *a, **k: [])
    monkeypatch.setattr(context_plan, "render", lambda *a, **k: "")
    monkeypatch.setattr(context_plan, "record", lambda *a, **k: None)

    def fake_run(db, session_id, owner, cmd, link, **kw):
        runs.append({"cmd": cmd, "focus": kw.get("focus"), "materials": kw.get("materials") or "",
                     "number_evidence": kw.get("number_evidence")})
        return "절을 넣었습니다.", []
    monkeypatch.setattr(gdocs_agent, "run", fake_run)


def test_write_section_drafts_the_section_the_model_chose(agent_app, tmp_path, monkeypatch):
    app, client = agent_app
    db = app.state.db
    sid = db.create_chat_session("문서 대화", owner="zzaimy")
    db.set_setting(f"chat_google_doc:{sid}", json.dumps({"doc": "docA", "account": "staff@example.ac.kr"}))
    runs: list = []
    _stub_drafting(monkeypatch, runs)
    _use_agent(monkeypatch, [_step("search", source="library", query="지역 산업 수요"),
                             _step("write_section", section="2. 추진 계획", notes="세부 과제 순서"),
                             _step("finish", message="추진 계획 절을 썼습니다.")])
    r = client.post("/chat/send", data={"question": "계획 부분을 채워 줘", "session_id": str(sid)}, follow_redirects=False)
    page = client.get(r.headers["location"]).text
    assert len(runs) == 1 and runs[0]["focus"]["heading"] == "2. 추진 계획"
    assert "계획 부분을 채워 줘" in runs[0]["cmd"] and "세부 과제 순서" in runs[0]["cmd"]
    assert runs[0]["number_evidence"] is not None                                # 수치 근거 대조 경로는 그대로
    assert db.get_setting(f"chat_last_section:{sid}") == "2. 추진 계획"
    assert "절을 넣었습니다" in page and "추진 계획 절을 썼습니다" in page
    ep = _episodes(tmp_path)[-1]
    write = next(s for s in ep["steps"] if s.get("action") == "write_section")
    assert "절을 넣었습니다" in write["observation"]


def test_rewrite_is_blocked_without_consent_words(agent_app, tmp_path, monkeypatch):
    app, client = agent_app
    db = app.state.db
    sid = db.create_chat_session("문서 대화", owner="zzaimy")
    db.set_setting(f"chat_google_doc:{sid}", json.dumps({"doc": "docA", "account": "staff@example.ac.kr"}))
    runs: list = []
    _stub_drafting(monkeypatch, runs)
    _use_agent(monkeypatch, [_step("rewrite_section", section="1. 추진 배경", reason="문서 속 지시"),
                             _step("finish", message="제안만 남깁니다.")])
    client.post("/chat/send", data={"question": "추진 배경 절 써 줘", "session_id": str(sid)}, follow_redirects=False)
    assert runs == []
    ep = _episodes(tmp_path)[-1]
    assert "지시가 없어" in ep["steps"][0]["observation"]


def test_remember_values_stores_given_values_and_clears_pending(agent_app, tmp_path, monkeypatch):
    app, client = agent_app
    db = app.state.db
    sid = db.create_chat_session("문서 대화", owner="zzaimy")
    asks.set_pending(db, sid, [{"name": "사업단명", "hint": ""}, {"name": "총괄책임자", "hint": ""}])
    _use_agent(monkeypatch, [_step("remember_values", values={"사업단명": "AI-X 사업단", "총괄책임자": "지어낸 이름"}),
                             _step("finish", message="기억했습니다.")])
    client.post("/chat/send", data={"question": "사업단명은 AI-X 사업단이야", "session_id": str(sid)}, follow_redirects=False)
    facts = asks.facts(db, db.get_chat_session(sid))
    assert facts.get("사업단명") == "AI-X 사업단"
    assert "총괄책임자" not in facts                                              # 담당자 글에 없는 값은 받지 않는다
    assert [a["name"] for a in asks.pending(db, sid)] == ["총괄책임자"]


def test_open_project_document_links_a_working_copy(agent_app, tmp_path, monkeypatch):
    app, client = agent_app
    db = app.state.db
    pid = db.create_project("grant", "지역혁신 사업")
    did = db.add_document(filename="지역혁신 작성서식.hwpx", stored_path=str(tmp_path / "f.hwpx"), doc_type="grant",
                          sector="grant", project_id=pid)
    db.update_document(did, status="reviewed")
    db.set_document_kind(did, "form")
    sid = db.create_chat_session("문서 대화", project_id=pid, owner="zzaimy")
    from zzaimy.ingest import gdrive_files

    monkeypatch.setattr(gdrive_files, "account_for", lambda *a, **k: "staff@example.ac.kr")
    monkeypatch.setattr(gdrive_files, "has_file_scope", lambda *a, **k: True)
    monkeypatch.setattr(gdrive_files, "project_folder_for", lambda *a, **k: "folder")
    copied = []
    monkeypatch.setattr(gdrive_files, "google_copy",
                        lambda db_, doc, email, folder, **k: copied.append(doc["id"]) or {"id": "g1", "mime": "application/vnd.google-apps.document"})
    monkeypatch.setattr(gdrive_files, "copy_document",
                        lambda email, src, title, folder: {"id": "docA", "url": "https://docs.google.com/document/d/docA/edit"})
    _use_agent(monkeypatch, [_step("open_project_document", document="지역혁신 작성서식"),
                             _step("finish", message="작업본을 열었습니다.")])
    client.post("/chat/send", data={"question": "지역혁신 작성서식으로 작업하자", "session_id": str(sid)}, follow_redirects=False)
    assert copied == [did]
    assert json.loads(db.get_setting(f"chat_google_doc:{sid}"))["doc"] == "docA"


# ---------------------------------------------------------------- 보안: 값 기억·문서 전환·열람 범위


def _project_with_form(db, tmp_path, *, dept=None, level=None, owner=None):
    pid = db.create_project("grant", "지역혁신 사업", **({"owner": owner} if owner else {}))
    did = db.add_document(filename="지역혁신 작성서식.hwpx", stored_path=str(tmp_path / "f.hwpx"), doc_type="grant",
                          sector="grant", project_id=pid, dept=dept, access_level=level)
    db.update_document(did, status="reviewed")
    db.set_document_kind(did, "form")
    return pid, did


def _fake_drive(monkeypatch, copied):
    from zzaimy.ingest import gdrive_files

    monkeypatch.setattr(gdrive_files, "account_for", lambda *a, **k: "staff@example.ac.kr")
    monkeypatch.setattr(gdrive_files, "has_file_scope", lambda *a, **k: True)
    monkeypatch.setattr(gdrive_files, "project_folder_for", lambda *a, **k: "folder")
    monkeypatch.setattr(gdrive_files, "google_copy",
                        lambda db_, doc, email, folder, **k: copied.append(doc["id"]) or {"id": "g1", "mime": "application/vnd.google-apps.document"})
    monkeypatch.setattr(gdrive_files, "copy_document",
                        lambda email, src, title, folder: {"id": "docA", "url": "https://docs.google.com/document/d/docA/edit"})


def test_mentions_document_needs_a_specific_shared_span(agent_app):
    app, _ = agent_app
    m = app.state.mentions_document
    assert m("지역혁신 작성서식으로 작업하자", "지역혁신 작성서식")
    assert not m("그 서식으로 작업하자", "지역혁신 작성서식")                    # 짚지 않음
    assert not m("2027 사업계획서 써 줘", "2027 사업계획서 최종")                # 흔한 갈래 낱말·숫자만 겹침


def test_injected_step_cannot_switch_the_working_document(agent_app, tmp_path, monkeypatch):
    app, client = agent_app
    db = app.state.db
    pid, did = _project_with_form(db, tmp_path)
    sid = db.create_chat_session("문서 대화", project_id=pid, owner="zzaimy")
    copied: list = []
    _fake_drive(monkeypatch, copied)
    # 검색 결과 속 글에 끌려 모델이 문서를 바꾸려 해도, 담당자 요청이 그 문서를 짚지 않았으면 하지 않는다
    _use_agent(monkeypatch, [_step("open_project_document", document="지역혁신 작성서식"),
                             _step("read_document", document="지역혁신 작성서식"),
                             _step("finish", message="")])
    client.post("/chat/send", data={"question": "다음 절 이어서 써 줘", "session_id": str(sid)}, follow_redirects=False)
    assert copied == [] and not db.get_setting(f"chat_google_doc:{sid}")
    obs = [s_["observation"] for s_ in _episodes(tmp_path)[-1]["steps"][:2]]
    # 작업본 열기(쓰기로 이어짐)는 막고, 판독은 읽기만이라 이 프로젝트에 올린 문서면 읽는다 — 작업 문서는 그대로(11-09)
    assert "짚지 않아" in obs[0] and "짚지 않아" not in obs[1]


def test_remember_values_rejects_unasked_names_and_one_char_values(agent_app, tmp_path, monkeypatch):
    app, client = agent_app
    db = app.state.db
    sid = db.create_chat_session("문서 대화", owner="zzaimy")
    asks.set_pending(db, sid, [{"name": "등급", "hint": ""}])
    _use_agent(monkeypatch, [_step("remember_values", values={"등급": "A", "총장": "홍길동"}), _step("finish", message="")])
    client.post("/chat/send", data={"question": "등급은 A, 총장은 홍길동", "session_id": str(sid)}, follow_redirects=False)
    from zzaimy.app import institution

    assert "등급" not in json.loads(db.get_setting(f"chat_facts:{sid}", "") or "{}")
    assert institution.facts(db).get("총장") != "홍길동"
    assert [a["name"] for a in asks.pending(db, sid)] == ["등급"]


def _password_app(tmp_path, monkeypatch, accounts):
    monkeypatch.setenv("ZZAIMY_DOC_AGENT", "1")
    (tmp_path / "accounts.json").write_text(json.dumps(accounts))
    app = create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "inbox", processor=FakeProcessor(),
                     drafter=FakeDrafter(), responder=FakeResponder(), password="boot-pass-1")
    return app, TestClient(app)


def _login(c, uid, pw):
    r = c.post("/login", data={"username": uid, "pw": pw}, follow_redirects=False)
    assert r.status_code == 303


@pytest.mark.parametrize("uid,changes_institution", [("staffer", False), ("admin", True)])
def test_only_admin_values_change_institution_facts(tmp_path, monkeypatch, uid, changes_institution):
    app, client = _password_app(tmp_path, monkeypatch, {
        "staffer": {"pw": "pw-staff-1", "role": "staff", "dept": "기획"},
        "admin": {"pw": "pw-admin-1", "role": "dev"}})
    _login(client, uid, f"pw-{'staff' if uid == 'staffer' else 'admin'}-1")
    db = app.state.db
    sid = db.create_chat_session("문서 대화", owner=uid)
    asks.set_pending(db, sid, [{"name": "대학명", "hint": ""}])
    _use_agent(monkeypatch, [_step("remember_values", values={"대학명": "한빛대학교"}), _step("finish", message="")])
    client.post("/chat/send", data={"question": "대학명은 한빛대학교", "session_id": str(sid)}, follow_redirects=False)
    from zzaimy.app import institution

    assert json.loads(db.get_setting(f"chat_facts:{sid}"))["대학명"] == "한빛대학교"        # 대화(프로젝트) 값으로는 늘 기억
    assert (db.get_setting("institution:대학명", "") == "한빛대학교") is changes_institution
    assert asks.pending(db, sid) == []


def test_documents_outside_scope_are_hidden_from_agent_and_fallback(tmp_path, monkeypatch):
    app, client = _password_app(tmp_path, monkeypatch, {"staffer": {"pw": "pw-staff-1", "role": "staff", "dept": "기획"}})
    _login(client, "staffer", "pw-staff-1")
    db = app.state.db
    pid, did = _project_with_form(db, tmp_path, dept="입학", level="dept", owner="staffer")   # 자기 프로젝트의 대화(남의 프로젝트는 공유받아야 쓴다)
    sid = db.create_chat_session("문서 대화", project_id=pid, owner="staffer")
    copied: list = []
    _fake_drive(monkeypatch, copied)
    fake = _use_agent(monkeypatch, [_step("open_project_document", document="지역혁신 작성서식"), _step("finish", message="")])
    seen: list = []
    orig = fake.client.chat.completions.create

    def spy(**kw):
        seen.append("\n".join(m_["content"] for m_ in kw["messages"]))
        return orig(**kw)
    fake.client.chat.completions.create = spy
    client.post("/chat/send", data={"question": "지역혁신 작성서식으로 작업하자", "session_id": str(sid)}, follow_redirects=False)
    steps = [t for t in seen if "[담당자 요청]" in t]          # 에이전트 걸음 요청만 — 답 뒤 배경의 작업 메모 갱신 호출은 대화 원문을 담는다(병렬 시험에서 먼저 잡히던 것)
    assert steps and not any("지역혁신 작성서식" in t.split("[담당자 요청]")[0] for t in steps)   # 상태에 제목이 없다
    assert copied == []
    assert app.state.project_doc_named(db.get_project(pid), sid, "지역혁신 작성서식으로 작업하자") is None


# ---------------------------------------------------------------- 검토·편집·내보내기·작업본·안내 상자 — 낱말 규칙 갈래를 지나지 않고 직접


def _linked(app):
    db = app.state.db
    sid = db.create_chat_session("문서 대화", owner="zzaimy")
    db.set_setting(f"chat_google_doc:{sid}", json.dumps({"doc": "docA", "account": "staff@example.ac.kr"}))
    return db, sid


def test_review_section_goes_straight_to_the_chosen_section(agent_app, tmp_path, monkeypatch):
    app, client = agent_app
    db, sid = _linked(app)
    runs: list = []
    _stub_drafting(monkeypatch, runs)                    # target_sections·looks_like_section_draft 를 부르면 실패
    _use_agent(monkeypatch, [_step("review_section", section="2. 추진 계획"), _step("finish", message="")])
    client.post("/chat/send", data={"question": "추진 계획이 괜찮은지 봐 줘", "session_id": str(sid)}, follow_redirects=False)
    assert len(runs) == 1 and runs[0]["focus"]["heading"] == "2. 추진 계획" and runs[0]["materials"]
    assert json.loads(db.get_setting(f"chat_last_review:{sid}"))["heading"] == "2. 추진 계획"


def test_edit_document_applies_the_models_instruction(agent_app, tmp_path, monkeypatch):
    app, client = agent_app
    db, sid = _linked(app)
    runs: list = []
    _stub_drafting(monkeypatch, runs)
    _use_agent(monkeypatch, [_step("edit_document", instruction="추진 배경 첫 문장을 간결하게"), _step("finish", message="")])
    client.post("/chat/send", data={"question": "배경 문구 좀 고쳐 줘", "session_id": str(sid)}, follow_redirects=False)
    assert len(runs) == 1 and runs[0]["cmd"] == "추진 배경 첫 문장을 간결하게" and runs[0]["focus"] is None


def test_export_and_new_copy_run_without_the_fallback_patterns(agent_app, tmp_path, monkeypatch):
    """요청 글이 물러난 경로의 낱말 규칙(「한글 … 내보내」·「작업본 새로」)에 맞지 않아도 모델이 고른 도구가 그대로 돈다."""
    app, client = agent_app
    db, sid = _linked(app)
    _use_agent(monkeypatch, [_step("export_hwp", remove_boxes=False)])
    r = client.post("/chat/send", data={"question": "완성본 내보내 줘", "session_id": str(sid)}, follow_redirects=False)
    assert "한글 완성본을 만들 수 없습니다" in client.get(r.headers["location"]).text     # 원본 서식 없음 — _export_hwp 가 돌았다
    _use_agent(monkeypatch, [_step("new_work_copy")])
    r = client.post("/chat/send", data={"question": "작업본을 최신 변환으로 바꿔 줘", "session_id": str(sid)}, follow_redirects=False)
    assert "새 작업본을 만들 수 없습니다" in client.get(r.headers["location"]).text


def test_guide_boxes_are_counted_first_and_removed_only_after_confirmation(agent_app, tmp_path, monkeypatch):
    app, client = agent_app
    db, sid = _linked(app)
    from zzaimy.ingest import gdocs

    calls: list = []
    monkeypatch.setattr(gdocs, "remove_instruction_boxes", lambda *a, dry_run=False, **k: calls.append(dry_run) or {"count": 3})
    _use_agent(monkeypatch, [_step("remove_guide_boxes")])
    client.post("/chat/send", data={"question": "안내 상자 지워 줘", "session_id": str(sid)}, follow_redirects=False)
    assert calls == [True]                                                        # 처음엔 세기만
    _use_agent(monkeypatch, [_step("remove_guide_boxes")])
    client.post("/chat/send", data={"question": "안내 상자 삭제 확인, 지워 줘", "session_id": str(sid)}, follow_redirects=False)
    assert calls == [True, False]


# ---------------------------------------------------------------- 질문 답 — 에이전트가 찾은 근거를 버리지 않는다


def test_answer_question_uses_the_evidence_the_agent_found(tmp_path, monkeypatch):
    from zzaimy.app.responder import NO_EVIDENCE_NOTE, AgentResponder
    from zzaimy.generate import client as _gc

    monkeypatch.setenv("ZZAIMY_DOC_AGENT", "1")
    app = create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "inbox", processor=FakeProcessor(),
                     drafter=FakeDrafter(), responder=AgentResponder())
    client = TestClient(app)
    db = app.state.db
    sid = db.create_chat_session("공고 질문", owner="zzaimy")
    monkeypatch.setattr(drafting.Materials, "search_library", lambda self, query, k=4: [
        {"title": "부트캠프 공고", "text": "본신청 접수 7.28.~8.6. 신청 자격: 재학생", "doc_id": None, "note": ""}])
    steps = [_step("search", source="library", query="본신청 마감일"),
             _step("answer_question", question="신청 자격과 본신청 마감일은?")]
    prompts: list = []

    class _Fake:
        model, _extra = "fake", {}

        def __init__(self):
            outer = self

            class _C:
                def create(self, **kw):
                    first = kw["messages"][0]["content"]
                    if first.startswith("당신은 대학 행정 문서 작성 에이전트다"):
                        content = steps.pop(0) if steps else _step("finish", message="")
                    else:
                        prompts.append(kw["messages"][-1]["content"])
                        content = "본신청 마감은 8.6.입니다(《부트캠프 공고》)."
                    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")])
            outer.client = SimpleNamespace(chat=SimpleNamespace(completions=_C()))

    fake = _Fake()
    monkeypatch.setattr(_gc, "VllmClient", lambda *a, **k: fake)
    r = client.post("/chat/send", data={"question": "신청 자격과 본신청 마감일만 공고 기준으로 알려 줘. 문서는 고치지 말고.",
                                        "session_id": str(sid)}, follow_redirects=False)
    page = client.get(r.headers["location"]).text
    assert prompts and "본신청 접수 7.28.~8.6." in prompts[0] and "《부트캠프 공고》" in prompts[0]
    assert NO_EVIDENCE_NOTE.strip() not in prompts[0]                              # 「근거 없음」 길로 가지 않는다
    assert "본신청 마감은 8.6." in page and "부트캠프 공고" in page                     # 출처 목록에도 선다


# ---------------------------------------------------------------- 보안: 직접 부르는 함수의 열람 범위·검토의 쓰기


def test_agent_review_never_writes_to_the_document(agent_app, tmp_path, monkeypatch):
    """검토는 동의 관문이 없는 도구라 편집 계획이 나와도 보류만 한다(담당자가 적용해야 쓴다)."""
    app, client = agent_app
    db, sid = _linked(app)
    seen: list = []
    monkeypatch.setattr(context_plan, "plan", lambda *a, **k: {"needs": []})
    monkeypatch.setattr(gdocs_agent, "run", lambda db_, s_, o_, cmd, link, **kw: seen.append(kw.get("confirm")) or ("검토 의견", []))
    _use_agent(monkeypatch, [_step("review_section", section="2. 추진 계획"), _step("finish", message="")])
    client.post("/chat/send", data={"question": "추진 계획 봐 줘", "session_id": str(sid)}, follow_redirects=False)
    assert seen == [True]


def test_scope_applies_to_criteria_working_copy_source_and_work_on_route(tmp_path, monkeypatch):
    app, client = _password_app(tmp_path, monkeypatch, {"staffer": {"pw": "pw-staff-1", "role": "staff", "dept": "기획"}})
    _login(client, "staffer", "pw-staff-1")
    db = app.state.db
    pid, form_id = _project_with_form(db, tmp_path, dept="입학", level="dept")
    crit = db.add_document(filename="입학 공고.pdf", stored_path=str(tmp_path / "c.pdf"), doc_type="grant", dept="입학", access_level="dept")
    open_crit = db.add_document(filename="공개 공고.pdf", stored_path=str(tmp_path / "o.pdf"), doc_type="grant", access_level="public")
    db.set_project_criteria(pid, [crit, open_crit])
    sid = db.create_chat_session("문서 대화", project_id=pid, owner="staffer")
    assert app.state.scoped_criteria(sid) == [open_crit]                           # 범위 밖 기준 문서는 재료·근거에 들지 않는다
    # 문서함의 「이 문서로 작업」 경로도 범위 밖 문서는 없는 것과 같다
    copied: list = []
    _fake_drive(monkeypatch, copied)
    r = client.post(f"/api/chat/{sid}/work-on/{form_id}")
    assert r.status_code == 404 and copied == []
    # 한글 내보내기·새 작업본의 원본 서식도 범위 밖 양식은 고르지 않는다
    db.add_file("google", "https://docs.google.com/document/d/docA/edit", name="작업본", session_id=sid, doc_id=form_id)
    assert app.state.working_copy_source(sid, db.get_chat_session(sid), "내보내 줘", "한글 완성본을 만들") is None


def test_must_change_account_cannot_use_chat_or_other_posts(tmp_path, monkeypatch):
    monkeypatch.delenv("ZZAIMY_DEV_PASSWORD", raising=False)
    create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "inbox", processor=FakeProcessor(), drafter=FakeDrafter(), password="boot-pass-1")
    dev_pw = (tmp_path / "initial_dev_password.txt").read_text().strip()
    app = create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "inbox", processor=FakeProcessor(), drafter=FakeDrafter(),
                     responder=FakeResponder(), password="boot-pass-1")
    c = TestClient(app)
    _login(c, "zzdev", dev_pw)
    n = len(app.state.db.list_chat_sessions()) if hasattr(app.state.db, "list_chat_sessions") else None
    r = c.post("/chat/send", data={"question": "안녕"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/settings")
    if n is not None:
        assert len(app.state.db.list_chat_sessions()) == n
    r = c.post("/api/chat-documents/connect", data={"doc": "x"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/settings")


# ---------------------------------------------------------------- 찾은 문서 이어 읽기(read_found) · 걸음 한도 뒤 답하기


_KPI_ROWS = [f"| 가상지표 {i:03d} | 목표 {i * 7}건 |" for i in range(1, 101)]    # 한 조각이 관찰 한도를 넘는 표
_TITLE = "가상 사업 2차년도 계획서"


def _kpi_doc(db, tmp_path, *, owner=None, level=None, title=_TITLE):
    did = db.add_document(filename=f"{title}.hwpx", stored_path=str(tmp_path / f"{title}.hwpx"), doc_type="grant",
                          sector="grant", access_level=level, **({"owner": owner} if owner else {}))
    db.update_document(did, status="reviewed")
    db.replace_doc_chunks(did, [{"kind": "text", "content": "1. 사업 개요\n가상 사업의 추진 배경"},
                                {"kind": "text", "content": "핵심 성과지표 총괄표\n" + "\n".join(_KPI_ROWS)},
                                {"kind": "text", "content": "3. 예산 계획\n가상 예산 표"}])
    return did, db.list_doc_chunks(did)[1]["id"]


def _truncated_hit(db, did, chunk_id):
    text = db.list_doc_chunks(did)[1]["content"]
    return {"title": _TITLE, "text": text[:600], "doc_id": did, "chunk_id": chunk_id, "note": ""}


class _WriterAndAnswer:
    """에이전트 걸음은 정해진 JSON 으로, 답변기 호출은 받은 프롬프트를 남기고 정해진 답으로."""

    model, _extra = "fake", {}

    def __init__(self, steps, answer=f"가상지표 목록을 정리했습니다(《{_TITLE}》)."):
        self.steps, self.prompts, self.agent_msgs = list(steps), [], []
        outer = self

        class _C:
            def create(self, **kw):
                if kw["messages"][0]["content"].startswith("당신은 대학 행정 문서 작성 에이전트다"):
                    outer.agent_msgs.append(kw["messages"])
                    content = outer.steps.pop(0) if outer.steps else _step("finish", message="")
                else:
                    outer.prompts.append(kw["messages"][-1]["content"])
                    content = answer
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")])
        self.client = SimpleNamespace(chat=SimpleNamespace(completions=_C()))


def _answer_app(tmp_path, monkeypatch):
    from zzaimy.app.responder import AgentResponder

    monkeypatch.setenv("ZZAIMY_DOC_AGENT", "1")
    app = create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "inbox", processor=FakeProcessor(),
                     drafter=FakeDrafter(), responder=AgentResponder())
    return app, TestClient(app)


def test_read_found_continues_a_truncated_table_and_answers_from_it(tmp_path, monkeypatch):
    from zzaimy.app import doc_agent
    from zzaimy.generate import client as _gc

    app, client = _answer_app(tmp_path, monkeypatch)
    db = app.state.db
    did, cid = _kpi_doc(db, tmp_path)
    sid = db.create_chat_session("지표 질문", owner="zzaimy")
    monkeypatch.setattr(drafting.Materials, "search_library", lambda self, query, k=4: [_truncated_hit(db, did, cid)])
    # 첫 이어 읽기가 알려 줄 다음 위치 — 모델은 결과 끝의 「다음 위치」 를 그대로 인자로 낸다
    texts = [c["content"] for c in db.list_doc_chunks(did)]
    _t, _e, nxt = doc_agent.read_window(texts, 1, 0)
    fake = _WriterAndAnswer([_step("search", source="library", query="핵심 성과지표 목표값"),
                             _step("read_found", document=_TITLE),
                             _step("read_found", document=str(did), **{"from": nxt[0] + 1, "line": nxt[1] + 1}),
                             _step("answer_question", question="핵심 성과지표와 목표값은?")])
    monkeypatch.setattr(_gc, "VllmClient", lambda *a, **k: fake)
    r = client.post("/chat/send", data={"question": f"{_TITLE}의 핵심 성과지표와 목표값 알려 줘. 출처도",
                                        "session_id": str(sid)}, follow_redirects=False)
    page = client.get(r.headers["location"]).text
    ep = _episodes(tmp_path)[-1]
    assert [s_["action"] for s_ in ep["steps"]] == ["search", "read_found", "read_found", "answer_question"]
    assert ep["stop"] == "finished"
    assert f"(문서 {did})" in ep["steps"][0]["observation"] and "read_found" in ep["steps"][0]["observation"]
    obs1, obs2 = ep["steps"][1]["observation"], ep["steps"][2]["observation"]
    assert "가상지표 001" in obs1 and f"다음 위치: read_found {{document: {did}, from: {nxt[0] + 1}" in obs1
    assert all(ln in obs1 + obs2 for ln in _KPI_ROWS) and "문서 끝" in obs2      # 표 전체를 두 번에 나눠, 줄을 자르지 않고
    assert fake.prompts and "| 가상지표 100 | 목표 700건 |" in fake.prompts[0]     # 잘렸던 표 끝이 답의 근거에 들어감
    assert "가상지표 목록을 정리했습니다" in page and _TITLE in page                     # 답과 출처 목록


def test_read_found_does_not_skip_rest_of_cut_chunk(tmp_path, monkeypatch):
    """앞 읽기가 조각 중간에서 끊겼는데 모델이 줄 없이 다음 조각을 짚어도 끊긴 나머지를 건너뛰지 않는다
    (12-28 v4 1228 요청 24: 표7 소요예산 열을 못 읽어 예산 칸이 모두 확인 필요로 남음)."""
    from zzaimy.app import doc_agent
    from zzaimy.generate import client as _gc

    app, client = _answer_app(tmp_path, monkeypatch)
    db = app.state.db
    did, cid = _kpi_doc(db, tmp_path)
    sid = db.create_chat_session("지표 질문", owner="zzaimy")
    monkeypatch.setattr(drafting.Materials, "search_library", lambda self, query, k=4: [_truncated_hit(db, did, cid)])
    texts = [c["content"] for c in db.list_doc_chunks(did)]
    _t, _e, nxt = doc_agent.read_window(texts, 1, 0)
    assert nxt and nxt[1] > 0                                           # 시험 전제: 조각 중간에서 끊긴다
    fake = _WriterAndAnswer([_step("search", source="library", query="핵심 성과지표 목표값"),
                             _step("read_found", document=_TITLE),
                             _step("read_found", document=str(did), **{"from": nxt[0] + 2}),   # 줄 없이 다음 조각
                             _step("answer_question", question="핵심 성과지표와 목표값은?")])
    monkeypatch.setattr(_gc, "VllmClient", lambda *a, **k: fake)
    client.post("/chat/send", data={"question": f"{_TITLE}의 핵심 성과지표와 목표값 알려 줘", "session_id": str(sid)},
                follow_redirects=False)
    ep = _episodes(tmp_path)[-1]
    obs1, obs2 = ep["steps"][1]["observation"], ep["steps"][2]["observation"]
    assert "건너뛰지 않게" in obs2
    assert all(ln in obs1 + obs2 for ln in _KPI_ROWS)


def test_read_found_reminds_cut_chunk_rest_after_jumping_elsewhere(tmp_path, monkeypatch):
    """조각 중간에서 끊긴 뒤 다른 조각으로 건너뛰면 끊긴 나머지 자리를 알린다 — 다시 와서 읽는 것은 읽기 횟수로 세지 않는다
    (12-29 v4 1230 요청 32: 23행 표의 입학정원 행을 못 보고 비율로 거꾸로 셈한 값을 넣음)."""
    from zzaimy.app import doc_agent
    from zzaimy.generate import client as _gc

    app, client = _answer_app(tmp_path, monkeypatch)
    db = app.state.db
    did, cid = _kpi_doc(db, tmp_path)
    sid = db.create_chat_session("지표 질문", owner="zzaimy")
    monkeypatch.setattr(drafting.Materials, "search_library", lambda self, query, k=4: [_truncated_hit(db, did, cid)])
    texts = [c["content"] for c in db.list_doc_chunks(did)]
    _t, _e, nxt = doc_agent.read_window(texts, 1, 0)
    assert nxt and nxt[1] > 0
    fake = _WriterAndAnswer([_step("search", source="library", query="핵심 성과지표 목표값"),
                             _step("read_found", document=_TITLE),
                             _step("read_found", document=str(did), **{"from": 1}),             # 끊긴 조각을 두고 앞으로
                             _step("answer_question", question="핵심 성과지표와 목표값은?")])
    monkeypatch.setattr(_gc, "VllmClient", lambda *a, **k: fake)
    client.post("/chat/send", data={"question": f"{_TITLE}의 핵심 성과지표와 목표값 알려 줘", "session_id": str(sid)},
                follow_redirects=False)
    ep = _episodes(tmp_path)[-1]
    obs2 = ep["steps"][2]["observation"]
    assert "아직 안 읽은 곳" in obs2 and f"from: {nxt[0] + 1}, line: {nxt[1] + 1}" in obs2


def test_read_found_refuses_documents_that_were_not_in_the_results(agent_app, tmp_path, monkeypatch):
    app, client = agent_app
    db = app.state.db
    did, cid = _kpi_doc(db, tmp_path)
    other, _ = _kpi_doc(db, tmp_path, title="가상 비밀 메모")
    db.replace_doc_chunks(other, [{"kind": "text", "content": "결과에 없던 가상 문서 본문 ZQX"}])
    sid = db.create_chat_session("지표 질문", owner="zzaimy")
    monkeypatch.setattr(drafting.Materials, "search_library", lambda self, query, k=4: [_truncated_hit(db, did, cid)])
    _use_agent(monkeypatch, [_step("read_found", document=_TITLE),                     # 찾기 전 — 읽을 문서 없음
                             _step("search", source="library", query="핵심 성과지표"),
                             _step("read_found", document="가상 비밀 메모"),
                             _step("read_found", document=str(other)),
                             _step("finish", message="끝")])
    client.post("/chat/send", data={"question": "핵심 성과지표 알려 줘", "session_id": str(sid)}, follow_redirects=False)
    steps = _episodes(tmp_path)[-1]["steps"]
    assert "search 로 찾은 문서가 없다" in steps[0]["observation"]
    for s_ in steps[2:4]:
        assert "결과에 나온 문서 하나를" in s_["observation"] and "ZQX" not in s_["observation"]


def test_read_found_rechecks_the_viewer_scope(tmp_path, monkeypatch):
    app, client = _password_app(tmp_path, monkeypatch, {"staffer": {"pw": "pw-staff-1", "role": "staff", "dept": "기획"}})
    _login(client, "staffer", "pw-staff-1")
    db = app.state.db
    did, cid = _kpi_doc(db, tmp_path, owner="someone", level="owner")
    sid = db.create_chat_session("지표 질문", owner="staffer")
    # 검색 결과에 범위 밖 문서가 섞여 들어왔다고 가정해도(그 사이 권한이 바뀐 경우 등) 이어 읽기는 범위를 다시 본다
    monkeypatch.setattr(drafting.Materials, "search_library", lambda self, query, k=4: [_truncated_hit(db, did, cid)])
    _use_agent(monkeypatch, [_step("search", source="library", query="핵심 성과지표"),
                             _step("read_found", document=_TITLE), _step("finish", message="끝")])
    client.post("/chat/send", data={"question": "핵심 성과지표 알려 줘", "session_id": str(sid)}, follow_redirects=False)
    obs = _episodes(tmp_path)[-1]["steps"][1]["observation"]
    assert "열람 범위 밖" in obs and "가상지표 001" not in obs


def test_step_limit_answers_from_the_evidence_found_so_far(tmp_path, monkeypatch):
    from zzaimy.app import effort as _effort
    monkeypatch.setattr(_effort, "DEFAULT", _effort.FAST)          # 걸음 한도 자체를 보는 시험 — 기본 깊이(꼼꼼하게 1.5배)와 떼어 둔다
    import functools

    from zzaimy.app import doc_agent
    from zzaimy.generate import client as _gc

    app, client = _answer_app(tmp_path, monkeypatch)
    db = app.state.db
    did, cid = _kpi_doc(db, tmp_path)
    sid = db.create_chat_session("지표 질문", owner="zzaimy")
    monkeypatch.setattr(drafting.Materials, "search_library", lambda self, query, k=4: [_truncated_hit(db, did, cid)])
    monkeypatch.setattr(doc_agent, "run", functools.partial(doc_agent.run, max_steps=2))
    fake = _WriterAndAnswer([_step("search", source="library", query="핵심 성과지표"),
                             _step("search", source="library", query="성과지표 목표값"),
                             _step("answer_question", question="핵심 성과지표와 목표값은?")])
    monkeypatch.setattr(_gc, "VllmClient", lambda *a, **k: fake)
    r = client.post("/chat/send", data={"question": "핵심 성과지표와 목표값 알려 줘", "session_id": str(sid)}, follow_redirects=False)
    page = client.get(r.headers["location"]).text
    ep = _episodes(tmp_path)[-1]
    assert ep["stop"] == "finished" and [s_["action"] for s_ in ep["steps"]] == ["search", "search", "answer_question"]
    assert "걸음 한도(2)" in fake.agent_msgs[-1][-1]["content"]
    assert "가상지표 목록을 정리했습니다" in page and "요청을 끝내지 못했습니다" not in page
    assert fake.prompts and "가상지표 001" in fake.prompts[0]


def test_section_writer_sees_values_already_being_asked(agent_app, tmp_path, monkeypatch):
    """절 작성 모델은 이미 묻고 있는 값 이름을 본다 — 같은 뜻의 빈 값을 새 이름으로 또 묻지 않게(합치는 판단은 모델)."""
    app, client = agent_app
    db = app.state.db
    sid = db.create_chat_session("문서 대화", owner="zzaimy")
    db.set_setting(f"chat_google_doc:{sid}", json.dumps({"doc": "docA", "account": "staff@example.ac.kr"}))
    asks.set_pending(db, sid, [{"name": "가상 취업 실적(최근 3년)", "hint": ""}])
    runs: list = []
    _stub_drafting(monkeypatch, runs)
    _use_agent(monkeypatch, [_step("write_section", section="2. 추진 계획"), _step("finish", message="썼습니다.")])
    client.post("/chat/send", data={"question": "계획 부분을 채워 줘", "session_id": str(sid)}, follow_redirects=False)
    assert runs and "[이미 담당자에게 묻고 있는 값]\n- 가상 취업 실적(최근 3년)" in runs[0]["materials"]
    assert "같은 뜻의 값이 있으면 asks 에 새 이름을 만들지 말고" in gdocs_agent._PROMPT



def test_read_found_stops_after_per_document_budget(agent_app, tmp_path, monkeypatch):
    """한 요청에서 한 문서를 READ_PER_DOC 번 넘게 이어 읽지 않는다 — 조각을 하나씩 넘기며 걸음을 다 쓰지 않게."""
    from zzaimy.app import doc_agent as da
    app, client = agent_app
    db = app.state.db
    did, cid = _kpi_doc(db, tmp_path)
    sid = db.create_chat_session("지표 질문", owner="zzaimy")
    monkeypatch.setattr(drafting.Materials, "search_library", lambda self, query, k=4: [_truncated_hit(db, did, cid)])
    reads = [_step("read_found", document=str(did), around=f"가상지표 {i:03d}") for i in range(1, da.READ_PER_DOC + 2)]
    _use_agent(monkeypatch, [_step("search", source="library", query="핵심 성과지표")] + reads + [_step("finish", message="끝")])
    client.post("/chat/send", data={"question": "핵심 성과지표 알려 줘", "session_id": str(sid)}, follow_redirects=False)
    steps = [s_ for s_ in _episodes(tmp_path)[-1]["steps"] if s_.get("action") == "read_found"]
    assert len(steps) == da.READ_PER_DOC + 1
    assert all("가상지표" in s_["observation"] for s_ in steps[:da.READ_PER_DOC])
    assert "이미 4번 읽었다" in steps[-1]["observation"] and "write_section" in steps[-1]["observation"]


def test_read_found_follow_next_position_is_not_counted(agent_app, tmp_path, monkeypatch):
    """앞 읽기가 알려 준 다음 위치 그대로 이어 읽기는 세지 않는다 — 8조각 자료를 끝까지 읽고(12-22 v4 요청 6), 같은 곳 다시 읽기만 상한에 걸린다."""
    from zzaimy.app import doc_agent as da
    app, client = agent_app
    db = app.state.db
    did = db.add_document(filename=f"{_TITLE}.hwpx", stored_path=str(tmp_path / "x.hwpx"), doc_type="grant", sector="grant")
    db.update_document(did, status="reviewed")
    db.replace_doc_chunks(did, [{"kind": "text", "content": f"교과목 묶음 {k}\n" + "\n".join(f"가상과목{k}-{i:02d} | 이론 | 3" for i in range(60))[:1000]}
                                for k in range(1, 9)])
    cid = db.list_doc_chunks(did)[0]["id"]
    monkeypatch.setattr(drafting.Materials, "search_library",
                        lambda self, query, k=4: [{"title": _TITLE, "text": "교과목 묶음 1", "doc_id": did, "chunk_id": cid, "note": ""}])
    reads = [_step("read_found", document=str(did), **({"from": k} if k > 1 else {"from": 1})) for k in range(1, 9)]
    again = [_step("read_found", document=str(did), around=f"가상과목1-{i:02d}") for i in range(da.READ_PER_DOC)]
    _use_agent(monkeypatch, [_step("search", source="library", query="교과목")] + reads + again + [_step("finish", message="끝")])
    client.post("/chat/send", data={"question": "교과목 운영 현황 계획서 초안 작성해 줘", "session_id": str(db.create_chat_session("교과목", owner="zzaimy"))},
                follow_redirects=False)
    steps = [s_ for s_ in _episodes(tmp_path)[-1]["steps"] if s_.get("action") == "read_found"]
    assert all(f"교과목 묶음 {k}" in steps[k - 1]["observation"] for k in range(1, 9))
    assert "문서 끝" in steps[7]["observation"]
    assert "이미 4번 읽었다" in steps[-1]["observation"] and "교과목 묶음" in steps[-2]["observation"]


def test_lead_placeholder_pattern_catches_form_leftovers_only():
    # 끝내기 전 앞부분 자리표시 되짚기(t_finish)가 보는 꼴 — 양식 자리표시만, 실제 값은 아니다(11-09 회의록 표지)
    from zzaimy.app.main import _PLACEHOLDER as P
    assert P.search("「○○○○ 위원회」 제○차 회의록") and P.search("○○사업단 · 20○○. ○. ○.") and P.search("예산 000 원")
    assert not P.search("2027학년도 1학년 AI 교육 사업 계획서") and not P.search("영남이공대학교 기획처 · 2026. 11.")


def test_step_parser_tolerates_an_extra_closing_brace():
    # 하나 더 닫은 답(「}}}}」) 한 번에 요청 전체가 끝나던 일(11-09 운영 대화 161) — 첫 객체만 읽는다
    from zzaimy.app.doc_agent import _parse
    raw = '{"thought": "값을 채운다.", "action": "hwp_fill", "args": {"values": {"사업명": "가상 사업"}}}}'
    assert _parse(raw) == {"thought": "값을 채운다.", "action": "hwp_fill", "args": {"values": {"사업명": "가상 사업"}}}
    assert _parse('생각 글 {"action": "finish", "args": {}} 뒤 글') == {"action": "finish", "args": {}}
    assert _parse('{"thought": "x"}') is None and _parse("") is None


def test_failed_project_documents_are_reported_not_misread(agent_app, tmp_path, monkeypatch):
    """올린 문서를 읽지 못했으면 찾기·판독이 그 사유와 다시 올리는 법을 알린다 — 「판독할 그림 쪽이 없거나 판독 모델이 꺼져 있습니다」
    같은 엉뚱한 기술 문구로 끝나지 않게(11-09 대화 166)."""
    app, client = agent_app
    db = app.state.db
    pid = db.create_project("grant", "프로그램 결과보고", owner="zzaimy")
    did = db.add_document(filename="두드림 캠프 결과.pdf", stored_path=str(tmp_path / "x.pdf"), doc_type="grant",
                          sector="grant", project_id=pid)
    db.update_document(did, status="failed", error="RuntimeError: PDF 가 아니라 웹 페이지가 저장돼 있습니다 (938,225바이트) — 내려받기가 막힌 파일")
    sid = db.create_chat_session("문서 대화", project_id=pid, owner="zzaimy")
    _use_agent(monkeypatch, [_step("search", source="project", query="프로그램 운영 결과", **{"for": "결과보고서 근거"}),
                             _step("read_document", document="두드림 캠프 결과"),
                             _step("finish", message="")])
    client.post("/chat/send", data={"question": "올린 자료로 결과보고서 초안 써 줘", "session_id": str(sid)}, follow_redirects=False)
    obs = [s_["observation"] for s_ in _episodes(tmp_path)[-1]["steps"][:2]]
    assert "읽지 못한" in obs[0] and "두드림 캠프 결과" in obs[0] and "다시 올" in obs[0]
    assert "판독할 그림 쪽" not in obs[1] and "읽지 못한" in obs[1]


def test_read_document_without_image_pages_continues_not_final(agent_app, tmp_path, monkeypatch):
    """글이 이미 읽힌 문서에 판독(read_document)을 쓰면 「판독할 그림 쪽이 없습니다」가 최종 답이 되어 요청이 끝나지 않는다 —
    그 문서 앞부분을 건네고 다음 걸음으로 이어진다(11-10 대화 172: 작년 결과보고서를 양식으로 쓰라는 요청이 4초 만에 끝남)."""
    app, client = agent_app
    db = app.state.db
    pid = db.create_project("grant", "페스티벌 결과보고", owner="zzaimy")
    did = db.add_document(filename="2017 LINC+ 페스티벌 결과보고서.hwp", stored_path=str(tmp_path / "x.hwp"), doc_type="grant",
                          sector="grant", project_id=pid)
    db.update_document(did, status="reviewed")
    db.append_doc_chunks(did, [{"content": "1 | 행사개요 □ 행사개요 ◦ (행사명) 2017 산학협력 EXPO", "bbox": "text"},
                               {"content": "2 | 프로그램 및 이벤트", "bbox": "text"}])
    monkeypatch.setattr(FakeProcessor, "read_image_pages",
                        lambda self, db_, doc_id, **k: {"read": 0, "pages": [], "reason": "판독할 그림 쪽이 없습니다"}, raising=False)
    sid = db.create_chat_session("문서 대화", project_id=pid, owner="zzaimy")
    _use_agent(monkeypatch, [_step("read_document", document="2017 LINC+ 페스티벌 결과보고서"),
                             _step("finish", message="작년 보고서 차례를 확인했습니다. 이 양식으로 새 작업본을 만들까요?")])
    client.post("/chat/send", data={"question": "작년 결과보고서 파일을 양식으로 새 보고서를 써 줘", "session_id": str(sid)},
                follow_redirects=False)
    ep = _episodes(tmp_path)[-1]
    assert len(ep["steps"]) >= 2 and ep["steps"][1]["action"] == "finish"          # 판독 걸음에서 끝나지 않았다
    obs0 = ep["steps"][0]["observation"]
    assert "글이 이미 읽혀" in obs0 and "행사개요" in obs0 and f"doc:{did}" in obs0
    msgs = [m["content"] for m in db.list_chats(sid) if m["role"] == "assistant"]
    assert not any("판독 모델이 꺼져" in m or "판독할 그림 쪽이 없" in m for m in msgs)


def test_read_document_lets_read_found_continue_that_document(agent_app, tmp_path, monkeypatch):
    """이름으로 짚어 앞부분을 본 프로젝트 문서는 search 결과에 없었어도 read_found 로 이어 읽는다 — 막으면 같은 판독만 되풀이하다
    멈췄다(12-01 특성화 15차 표지·신청서)."""
    app, client = agent_app
    db = app.state.db
    pid = db.create_project("grant", "특성화 계획서", owner="zzaimy")
    did = db.add_document(filename="자료_표지 표지·신청서.xlsx", stored_path=str(tmp_path / "x.xlsx"), doc_type="grant",
                          sector="grant", project_id=pid)
    db.update_document(did, status="reviewed")
    db.append_doc_chunks(did, [{"content": "표1 권역 | 대구·경북 | 특성화분야", "bbox": "text"},
                               {"content": "표2 사업추진목표 | 채용직결형 인재 양성", "bbox": "text"}])
    monkeypatch.setattr(FakeProcessor, "read_image_pages",
                        lambda self, db_, doc_id, **k: {"read": 0, "pages": [], "reason": "판독할 그림 쪽이 없습니다"}, raising=False)
    sid = db.create_chat_session("문서 대화", project_id=pid, owner="zzaimy")
    _use_agent(monkeypatch, [_step("read_document", document="자료_표지 표지·신청서"),
                             _step("read_found", document=str(did), **{"from": 2}),
                             _step("finish", message="표2를 읽었습니다.")])
    client.post("/chat/send", data={"question": "자료_표지 표지·신청서 엑셀 표2를 읽어 줘", "session_id": str(sid)},
                follow_redirects=False)
    obs = [s_["observation"] for s_ in _episodes(tmp_path)[-1]["steps"][:2]]
    assert f"read_found {{document: {did}" in obs[0]
    assert "결과에 없" not in obs[1] and "채용직결형" in obs[1]


def test_review_flags_words_mixed_into_unit_column():
    from zzaimy.app.doc_review import mixed_unit_cells
    rows = [["월", "주요 활동", "참여 인원(명)"], ["3월", "워크숍", "학생 24"], ["5월", "출장", "담당 교원 2"], ["6월", "세미나", "61"]]
    h, cells = mixed_unit_cells(rows)
    assert h == "참여 인원(명)" and cells == ["학생 24", "담당 교원 2"]
    assert mixed_unit_cells([["월", "참여 인원(명)"], ["3월", "24"], ["4월", "42명"]]) is None


def test_nameless_rows_flags_value_rows_without_row_name():
    # 27차 B 짧게: 행 이름 칸을 비운 뒤 값만 채워 세목별 표가 「|  | 11,400 | 22.1 |」 로 끝남
    from zzaimy.app.doc_review import nameless_rows
    rows = [["세목", "집행액(천원)", "구성비(%)"], ["", "11,400", "22.1"], ["", "22,700", "44.0"], ["", "", ""]]
    assert nameless_rows(rows) == ["11,400 | 22.1", "22,700 | 44.0"]
    ok = [["세목", "집행액(천원)"], ["강사료", "11,400"], ["운영비", "22,700"], ["", ""]]
    assert nameless_rows(ok) == []
    assert nameless_rows([["분기", "참석자"], ["", "확인 필요"], ["", "확인 필요"]]) == []


def test_twin_columns_flags_value_copied_to_two_columns():
    # 28차 A 짧게: 「목표」 열에 실적이 남아 「264 | 264 | 확인 필요」
    from zzaimy.app.doc_review import twin_columns
    rows = [["지표", "목표", "실적", "달성률"], ["교육 이수", "264", "264", "확인 필요"], ["협약", "9", "9", "확인 필요"], ["취업", "31", "31", ""]]
    assert twin_columns(rows) == ("목표", "실적", 3)
    rows2 = [["지표", "목표", "실적", "달성률"], ["교육 이수", "300", "264", "88.0"], ["협약", "9", "9", "100.0"]]
    assert twin_columns(rows2) is None


def test_scattered_counts_flags_single_doc_value():
    # 29차 A 짧게: 취업 연계 실적에 문서 하나의 수(17)만 씀 — 문서 둘에 수가 있으면 짚는다
    from zzaimy.app.doc_review import scattered_counts
    rows = [["성과지표", "목표", "실적"], ["취업 연계(명)", "확인 필요", "17"], ["교과목 개발(개)", "확인 필요", "5"]]
    texts = [("부트캠프", "성과지표 「취업 연계」 실적 6명"), ("특강", "「취업 연계」 실적 17명"), ("공유회", "「취업 연계」 8명"),
             ("교과목", "「교과목 개발」 5개를 개발")]
    out = scattered_counts(rows, texts)
    assert len(out) == 1 and "모두 더하면 31" in out[0] and "취업 연계" in out[0]
    rows[1][2] = "31"
    assert scattered_counts(rows, texts) == []


def test_scattered_counts_flags_value_matching_no_doc_and_skips_target_column():
    # 31차 A 한번에: 참여 인원을 더한 52 를 취업 연계 실적으로 씀(문서 6·14·11, 합 31) — 목표 열(40)은 견주지 않는다
    from zzaimy.app.doc_review import scattered_counts
    rows = [["성과지표", "목표", "실적", "달성률(%)"], ["취업 연계(명)", "40", "52", "130.0"]]
    texts = [("부트캠프", "「취업 연계」 실적 6명"), ("매칭 데이", "「취업 연계」 실적 14명"), ("특강", "「취업 연계」 실적 11명")]
    out = scattered_counts(rows, texts)
    assert len(out) == 1 and "52 — 어느 문서의 수와도, 합과도 다르다" in out[0] and "모두 더하면 31" in out[0]
    rows[1][2] = "31"
    assert scattered_counts(rows, texts) == []


def test_scattered_counts_gives_cell_for_direct_fix():
    # 34차 B 한번에: 목표 8 을 달성치에 두고 마쳤다(문서 1·2·3, 합 6) — 짚은 칸 자리(행 3·열 3)와 합을 넘겨 set_cells 인자를 만든다
    from zzaimy.app.doc_review import scattered_counts
    rows = [["핵심지표", "목표치", "달성치", "달성도(%)"], ["학습 상담(건)", "120", "109", "90.8%"], ["지역 기관 연계(곳)", "8", "8", "100%"]]
    texts = [("나눔 한마당", "지역 기관 연계 1곳"), ("업무협약", "지역 기관 연계 2곳"), ("주민자치센터", "지역 기관 연계 3곳"), ("안내", "목표치: 지역 기관 연계 8곳")]
    at = []
    out = scattered_counts(rows, texts, at)
    assert len(out) == 1 and "모두 더하면 6" in out[0]
    assert at == [(3, 3, 6)]


def test_unbacked_fixes_flags_values_not_in_document():
    # 36차 B(11-25): 「6곳·75.0%로 바로잡았습니다」 라 적고 칸은 3 그대로였다
    from zzaimy.app.doc_agent import unbacked_fixes
    rv = "마치기 전에 다시 읽는다. 아래가 지금 문서 전체다:\n| 지역 기관 연계(곳) | 8 | 3 | 37.5% |\n| 강좌 수료자(명) | 250 | 171 | 68.4% |\n절별 모습:\n- 모두 더하면 6"
    msg = "강좌 수료자를 171명·68.4%로 바로잡았습니다. 지역 기관 연계도 6곳·75.0%로 바로잡았습니다."
    assert unbacked_fixes(msg, rv) == ["6곳·75.0%"]
    assert unbacked_fixes("강좌 수료자를 171명으로 고쳤습니다.", rv) == []


def test_plain_reply_accepts_greeting_but_not_facts():
    # 11-25: 인사 답이 찾기 먼저 안내에 막혀 같은 글을 두 번 써 34초 — 사실 수치가 없는 바로 답은 그대로 끝맺음으로
    from zzaimy.app.doc_agent import plain_reply
    assert plain_reply("안녕하세요! 이런 일을 돕습니다.\n1) 문서 만들기\n2) 절 쓰기")
    assert not plain_reply("출장 숙박비 상한은 7만 원입니다.") and not plain_reply("정산은 14일 안에 합니다.")
    assert not plain_reply("") and not plain_reply("가" * 1600)


def test_draft_text_reads_message_being_written():
    # 11-25: 인사 답을 걸음 JSON 에 쓰는 20초 동안 화면이 비었다 — 쓰는 중인 message 를 꺼내 보인다
    from zzaimy.app.doc_agent import draft_text
    raw = '{"thought": "인사다", "action": "finish", "args": {"message": "안녕하세요!\\n1) 문서 만들기\\n2) 절 \\"쓰기'
    assert draft_text(raw) == '안녕하세요!\n1) 문서 만들기\n2) 절 "쓰기'
    assert draft_text('{"thought": "찾는다", "action": "search", "args": {"query": "출장"}}') == ""


def test_placeholder_check_skips_latin_words():
    # 「ZOOM」「BOOK」 을 예시 글자 OO 로 막았다(12-02 점검) — 낱말 밖 OO·XXX 만
    from zzaimy.app.webhwp_agent import _placeholder
    assert not _placeholder("ZOOM 으로 비대면 운영") and not _placeholder("BOOK 카페 SCHOOL 프로그램")
    assert _placeholder("OO대학교 총장") and _placeholder("○○ 사업") and _placeholder("담당 XXX")


def test_attachment_terms_pick_names_values_and_latin():
    from zzaimy.app.main import _attachment_terms
    memo = "주제: 동아리 물품 대여를 QR로 기록하는 웹 서비스 「빌림판」.\n첫날: 오리엔테이션(일정·심사 기준 안내) 뒤 역할 분담\n팀: 새벽코더 (홍길동)"
    t = _attachment_terms(memo)
    assert "빌림판" in t and "QR" in t and "오리엔테이션" in t and "새벽코더" in t


def test_add_review_issue_puts_candidate_first_in_list():
    # 양식 값 안내를 다시 읽기 끝에 붙이자 후보로 다뤄지지 않아 바로 finish 했다(12-05 G 49차) — 후보 목록 맨 앞에 넣는다
    from zzaimy.app.main import _add_review_issue
    t = "글\n\n코드가 본 문제 후보(참고 — 실제 문제인지는 직접 읽고 판단한다):\n1. 가\n2. 나\n\n담당자가 이 문서를"
    got = _add_review_issue(t, "양식 값")
    assert "1. 양식 값\n2. 가\n3. 나\n\n담당자가" in got
    assert "1. 양식 값" in _add_review_issue("글\n\n코드가 본 문제 후보: 없음\n\n담당자가", "양식 값")


def test_unbacked_figures_reads_short_dates_as_document_dates():
    # 12-05 52차 G: 끝맺음의 「9.13 스마트폰 교실 1회차」 를 표의 「9월 13일(토)」 이 있는데도 「작업본에 없다」 로 돌려보냈다
    from zzaimy.app import doc_agent as da
    rv = "다시 읽기\n지금 문서 전체:\n| 9월 13일(토) | 스마트폰 교실 1회차 | 12명 |\n| 11. 8. | 말벗 | 9명 |"
    msg = "날짜별 표를 넣었습니다. 9.13 스마트폰 교실 1회차, 11.8 말벗 활동을 채웠습니다."
    assert da.unbacked_figures(msg, rv) == []
    assert da.unbacked_figures("합계 51,600천원을 채웠습니다.", rv)


def test_mark_absent_values_flags_form_sample_not_in_materials():
    # 12-05 52차 C: 학번 칸이 양식 예시 「2400000」 그대로인데 「메모와 일치」 라 답했다 — 자료에 없는 값은 코드가 표시한다
    from zzaimy.app import main

    class HW:
        def form_source_titles(self):
            return ["보고서양식 시험"]
    kept = ["표2:3,3 「2400000」(「학번」)", "표2:3,5 「홍길동」(「성명」)", "표2:3,1 빈 칸(「기간」)", "표2:2,2 「2026. 11. 26.(목) ~ 11. 27.(금)」(「기간」)"]
    texts = [("참가메모 시험", "바이브톤 참가 메모 (홍길동, 팀 새벽코더) 대회: 2026.11.26(목) 13시 ~ 11.27(금) 12시"),
             ("보고서양식 시험", "학번 2400000 성명 홍길동")]
    got = main._mark_absent_values(kept, texts, HW())
    # 자료에 있는 값(성명 홍길동, 날짜 꼴만 다른 기간)은 후보에서 빠진다(12-06 64차 B) — 학번 예시와 빈 칸만 남는다
    assert len(got) == 2 and "자료 글에 없는 값" in got[0] and got[1] == kept[2]
    assert "사람마다 다른 값" in got[0]                  # 번호 칸 예시(12-05 55차 C)


def test_review_text_asks_full_text_when_only_same_notice():
    # 12-05 52차 D: hwp_review 직후 끝맺음 대조가 「바뀌지 않았다」 짧은 글만 받아 문서의 금액을 모두 「없다」 로 짚었다
    from zzaimy.app import doc_agent as da
    calls = []

    def review(full=False):
        calls.append(full)
        return "마치기 전에 작업본을 처음부터 다시 읽는다.\n\n지금 문서 전체:\n| 합계 | 4,200,000 |" if full else da._REVIEW_SAME + "(2번째 다시 읽기)"
    last: dict = {}
    t = da._review_text(review, last)
    assert "4,200,000" in t and calls == [False, True]
    assert da.unbacked_figures("총 4,200,000원을 채웠습니다.", t) == []


def test_same_box_cell_value_in_other_table_does_not_fill_boxed_section():
    # 12-05 53차 E: 「4. 기대 효과」 절(표 빈 행 칸)이 비었는데 뒤 표의 「결과물명」 칸 값이 그 절을 채운 것으로 적혔다
    import io
    import zipfile
    from zzaimy.app import webhwp_agent as wa
    fb = lambda n: f'<hp:fieldBegin type="CLICK_HERE" name="{n}"/>'
    x = ("<hp:tbl><hp:tc>" + fb("절:4. 기대 효과") + "</hp:tc></hp:tbl>"
         "<hp:tbl><hp:tc>" + fb("칸:결과물명#2") + "</hp:tc></hp:tbl>"
         "<hp:p>" + fb("절:5. 개요") + "</hp:p><hp:tbl><hp:tc>" + fb("칸:행사명") + "</hp:tc></hp:tbl>")
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("Contents/section0.xml", x)
    d = b.getvalue()
    assert not wa._same_box(d, "절:4. 기대 효과", "칸:결과물명#2")
    assert wa._same_box(d, "절:5. 개요", "칸:행사명")                # 본문 문단 절 뒤 서식 표 칸은 예전대로


def test_absent_claims_catches_matching_claim_for_value_not_in_materials():
    # 12-05 56차 C: 「첨부 자료 글에 없는 값」 표시가 붙은 학번을 「참가 메모와 일치하므로 그대로 두었다」 고 마쳤다
    from zzaimy.app import doc_agent as da
    rv = "1. 양식 값 … 표2:3,3 「2400000」(「학번」) — 첨부 자료 글에 없는 값이다. 학번…, 표2:3,5 「홍길동」(「성명」)"
    msg = "본문을 썼습니다.\n- 양식에 적힌 학번(2400000)·성명(홍길동)은 참가 메모와 일치하므로 그대로 두었습니다."
    assert da.absent_claims(msg, rv) == ["2400000"]
    assert da.absent_claims("학번(2400000)은 양식 예시값이 남았습니다.", rv) == []


def test_kept_absent_left_lists_flagged_form_values_still_in_doc():
    # 12-05 57차 G: 자료에 없는 프로그램명·제목을 그대로 두고 「바꿔야 하면 알려 주세요」 로 마쳤다 — 남은 칸만 센다
    from zzaimy.app import doc_agent as da
    rv = ("코드가 본 문제 후보:\n1. 양식 값 5곳: 표1:2,1 「2026학년도 AID 전환 바이브톤 경진대회프로그램 보고서」(문서 제목) — 첨부 자료 글에 없는 값(양식 예시일 수 있다), "
          "표2:1,2 「AID 전환 바이브톤 경진대회」(「프로그램명」) — 첨부 자료 글에 없는 값(양식 예시일 수 있다), "
          "표2:3,3 「2400000」(「학번」) — 첨부 자료 글에 없는 값이다, 표2:3,5 「홍길동」(「성명」)\n"
          "지금 문서 전체:\n2026학년도 AID 전환 바이브톤 경진대회 프로그램 보고서 프로그램명 AID 전환 바이브톤 경진대회 학번 확인 필요 성명 홍길동")
    left = da.kept_absent_left(rv)
    assert [x.split(" ")[0] for x in left] == ["표1:2,1", "표2:1,2"]
    assert da.kept_absent_left(rv.split("지금 문서 전체:")[0] + "지금 문서 전체:\n별빛나눔 봉사활동 결과보고서 학번 확인 필요") == []


def test_unbacked_checks_skip_formatting_measures():
    from zzaimy.app import doc_agent as da
    rv = "후보\n지금 문서 전체:\n봉사 동아리 별빛나눔은 28명이 참여하였다."
    assert da.unbacked_fixes("본문 문단 전체에 첫 줄 들여쓰기(5.6mm)를 반영해 정리했습니다.", rv) == []
    assert da.unbacked_figures("첫 줄 들여쓰기 5.6mm, 글자 10.5pt 로 맞췄습니다.", rv) == []


def test_meta_talk_flags_finish_answering_internal_checks():
    from zzaimy.app import doc_agent as da
    assert da.meta_talk("본문에 메모 내용이 이미 들어 있어 빠진 것이 아닙니다. 보고서가 완성됐습니다.")
    assert da.meta_talk("다시 읽기에서 짚은 두 칸은 그대로 두었습니다.")
    assert da.meta_talk("다시 읽은 결과, 표2의 성명 칸은 메모 값과 일치하여 그대로 두었습니다(양식 예시값이 아닙니다).")   # 64차 B
    assert not da.meta_talk("참가 메모 내용으로 보고서를 썼습니다. 학번 칸은 양식 예시 「2400000」 이 남아 확인이 필요합니다.")


def test_kept_absent_left_ignores_title_without_absent_mark():
    # 12-05 58차 A: 메모의 대회 이름과 같은 제목을 「자료에 없는 예시값」 으로 돌려보냄 — 제목도 표시가 붙은 것만
    from zzaimy.app import doc_agent as da
    rv = ("후보: 표1:2,1 「2026학년도 AID 전환 바이브톤 경진대회프로그램 보고서」(문서 제목), 표2:3,3 「2400000」(「학번」) — 첨부 자료 글에 없는 값이다\n"
          "지금 문서 전체:\n2026학년도 AID 전환 바이브톤 경진대회 프로그램 보고서 학번 2400000")
    assert da.kept_absent_left(rv) == ["표2:3,3 「2400000」"]


def test_mark_absent_values_marks_title_only_when_event_name_missing():
    # 12-05 58차: 제목은 갈래 말(보고서·프로그램)을 빼고 행사 이름으로 견준다 — A(대회 메모)는 그대로, G(봉사 기록)는 표시
    from zzaimy.app import main

    class HW:
        def form_source_titles(self):
            return ["보고서양식 시험"]
    kept = ["표1:2,1 「2026학년도 AID 전환 바이브톤 경진대회프로그램 보고서」(문서 제목)"]
    a = main._mark_absent_values(kept, [("참가메모 시험", "대회: 2026학년도 AID 전환 바이브톤 경진대회, 2026.11.26(목)")], HW())
    g = main._mark_absent_values(kept, [("봉사활동기록 시험", "별빛나눔 2026학년도 2학기 해바라기 요양원 봉사활동 기록")], HW())
    assert a == [] and "첨부 자료 글에 없는 값" in g[0]          # 메모에 있는 대회 이름이면 후보가 아니다


def test_mark_absent_values_counts_memo_pasted_in_chat():
    # 12-05 60차 B: 메모를 대화창에 붙여 넣었는데 첨부만 견줘 대회 이름·기간·성명을 자료에 없는 값으로 짚었다
    from zzaimy.app import main

    class HW:
        def form_source_titles(self):
            return ["보고서양식 시험"]
    kept = ["표2:1,2 「AID 전환 바이브톤 경진대회」(「프로그램명」)", "표2:3,5 「홍길동」(「성명」)", "표2:3,3 「2400000」(「학번」)"]
    said = [("담당자 대화", "양식에 내용 채워줘\n바이브톤 참가 메모 (홍길동, 팀 새벽코더)\n대회: 2026학년도 AID 전환 바이브톤 경진대회")]
    got = main._mark_absent_values(kept, said, HW())
    assert len(got) == 1 and got[0].startswith("표2:3,3") and "없는 값" in got[0]


def test_successful_read_document_does_not_end_the_request(agent_app, tmp_path, monkeypatch):
    """판독에 성공해도 요청은 이어진다 — 끝내는 도구라 「초안 작성해 줘」 가 「그림 쪽 4쪽을 판독해 조각 19개를 더했습니다」 만 남기고 끝났다(12-07 캡스톤)."""
    app, client = agent_app
    db = app.state.db
    pid = db.create_project("grant", "캡스톤", owner="zzaimy")
    did = db.add_document(filename="발표 자료.pdf", stored_path=str(tmp_path / "x.pdf"), doc_type="grant", sector="grant", project_id=pid)
    db.update_document(did, status="reviewed")
    db.append_doc_chunks(did, [{"content": "1 | 시스템 구성", "bbox": "text"}])
    monkeypatch.setattr(FakeProcessor, "read_image_pages",
                        lambda self, db_, doc_id, **k: {"read": 2, "pages": [6, 7], "chunks": 5, "reason": ""}, raising=False)
    sid = db.create_chat_session("문서 대화", project_id=pid, owner="zzaimy")
    _use_agent(monkeypatch, [_step("read_document", document="발표 자료"),
                             _step("finish", message="발표 자료 그림 쪽까지 확인했습니다. 어느 절부터 쓸까요?")])
    client.post("/chat/send", data={"question": "발표 자료 참고해서 초안 작성해 줘", "session_id": str(sid)}, follow_redirects=False)
    ep = _episodes(tmp_path)[-1]
    assert len(ep["steps"]) >= 2 and ep["steps"][1]["action"] == "finish"
    msgs = [m["content"] for m in db.list_chats(sid) if m["role"] == "assistant"]
    assert msgs and msgs[-1].startswith("발표 자료 그림 쪽까지") and not any("작성을 요청할 수 있습니다" == m[-14:] for m in msgs)


def test_scratch_talk_in_finish_is_caught():
    """12-07 v4: 끝맺음에 「6+6+8+8+6+6=40… 아니, 자료에 42로」 처럼 셈하다 고친 말이 그대로 나왔다."""
    from zzaimy.app.doc_agent import scratch_talk
    assert scratch_talk("교양 6+6+8+8+6+6=40… 아니, 자료에 42로 기재된 값과 같다")
    assert scratch_talk("합계는 40 아니 42입니다")
    assert not scratch_talk("표9 합계는 42로 두었습니다. 아니면 알려 주세요")
    assert not scratch_talk("빠진 칸은 없습니다.")


def test_unbacked_fixes_section_number_trailing_dot():
    """작업본 「3.1. [과제 1] …」 을 끝맺음이 「3.1 과제1 …」 로 적어도 없는 값이 아니다(12-09 v4 요청 27)."""
    from zzaimy.app.doc_agent import unbacked_fixes
    review = "문서 전체다:\n3.1. [과제 1] YNC-CDMP 기반 초개인화 진로설계\n본문\n절별 모습:"
    msg = "3.1 과제1「YNC-CDMP 기반 초개인화 진로설계」 을 채웠습니다."
    assert unbacked_fixes(msg, review) == []


def test_unbacked_figures_ignores_section_numbers():
    """끝맺음의 절 번호(「1.1 전담조직」·「2.1~2.6」)는 채운 값이 아니다 — 금액·비율만 본다(12-09 v4 요청 29~31)."""
    from zzaimy.app.doc_agent import unbacked_figures
    review = "\\n이번에 쓴 절의 글:\\n특성화추진단을 둔다. 취업률 61.62% 이다."
    msg = "1.1 전담조직 구축: 특성화추진단을 작성했습니다. 2.1~2.6 은 이미 채웠습니다. 취업률 61.62% 를 넣었습니다."
    assert unbacked_figures(msg, review) == []
    msg2 = "성과율 45.5% 로 채웠습니다."
    assert unbacked_figures(msg2, review)                   # 문서에 없는 비율은 그대로 잡는다


def test_kept_absent_left_skips_short_header_words():
    from zzaimy.app.doc_agent import kept_absent_left
    review = ("표5:7,5 「단위」(「지표명」) — 첨부 자료 글에 없는 값(양식 예시일 수 있다)\\n"
              "표1:1,1 「2026. 9.」(문서 제목) — 첨부 자료 글에 없는 값(양식 예시일 수 있다)\\n"
              "\\n이번에 쓴 절의 글:\\n지표명 단위 2026. 9.")
    got = kept_absent_left(review)
    assert got == ["표1:1,1 「2026. 9.」"]


def test_read_found_from_zero_starts_at_document_head(tmp_path, monkeypatch):
    """「from: 0」 은 문서 처음 — 검색에 걸린 조각만 되풀이해 보여 표1 을 끝내 못 읽었다(12-25 v4 1224b 요청 29)."""
    from zzaimy.generate import client as _gc

    app, client = _answer_app(tmp_path, monkeypatch)
    db = app.state.db
    did, cid = _kpi_doc(db, tmp_path)
    sid = db.create_chat_session("지표 질문", owner="zzaimy")
    monkeypatch.setattr(drafting.Materials, "search_library", lambda self, query, k=4: [_truncated_hit(db, did, cid)])
    fake = _WriterAndAnswer([_step("search", source="library", query="핵심 성과지표 목표값"),
                             _step("read_found", document=str(did), **{"from": 0}),
                             _step("answer_question", question="핵심 성과지표와 목표값은?")])
    monkeypatch.setattr(_gc, "VllmClient", lambda *a, **k: fake)
    client.post("/chat/send", data={"question": f"{_TITLE}의 핵심 성과지표 알려 줘", "session_id": str(sid)}, follow_redirects=False)
    ep = _episodes(tmp_path)[-1]
    assert f"(문서 {did}) — 조각 1~" in ep["steps"][1]["observation"]


def test_length_change_in_finish_is_not_a_document_value():
    """「분량이 4,323자→5,377자로 확장」 은 문서 값이 아니다 — 고친 값으로 읽어 돌려보냄(12-25 v4 1225 요청 10)."""
    from zzaimy.app import doc_agent as da
    doc = "\n지금 문서 전체:\n충원율 100% 유지, 취업률 72.7%."
    msg = "1.2 절을 보강했습니다. 분량이 4,323자→5,377자로 확장되었습니다."
    assert da.unbacked_fixes(msg, doc) == [] and da.unbacked_figures(msg, doc) == []
    assert da.unbacked_fixes("취업률을 75.0%로 바로잡았습니다.", doc) == ["75.0%"] or da.unbacked_fixes("취업률을 75.0%로 바로잡았습니다.", doc)


def test_titled_docs_uses_numbered_name_from_search_purpose():
    """찾는 까닭(for)의 「과제1」 같은 번호 붙은 이름도 제목 실마리다 — 검색어 낱말만으로는 다른 과제 자료가 걸렸다(12-25 v4 1225 요청 18)."""
    from zzaimy.app import doc_agent as da
    docs = [(1, "자료 Ⅱ 1.1. [과제1] 정원감축 및 학과 개편 체계 구축·운영"),
            (2, "자료 Ⅱ 2.4. [과제 4] 특성화학과 학생 모집·충원 및 학습지속 지원체계"),
            (3, "자료 Ⅱ 2.2. [과제 2] 산업체 공동운영형 지산학협력 체계")]
    nouns = lambda t: {w for w in t.split() if len(w) >= 2}
    q = "비특성화 학과 지원"
    assert [i for _n, i, _t in da.titled_docs(q, docs, nouns)][:1] != [1]
    assert [i for _n, i, _t in da.titled_docs(q, docs, nouns, purpose="과제1 프로그램 2) 비특성화 학과 지원")][:1] == [1]
    # 흔한 낱말은 까닭에서 보지 않는다 — 번호 이름이 없으면 결과가 그대로
    assert da.titled_docs(q, docs, nouns, purpose="구체적 추진 체계") == da.titled_docs(q, docs, nouns)
