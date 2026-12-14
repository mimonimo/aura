"""대화 입력줄의 답변 방식 — 「일반」(모델 지식, 모델이 인터넷 확인이 필요하다고 표시하면 「인터넷에서 찾아보기」 선택지)과
「RAG」(계정의 RAG 범위, 고른 RAG 로 좁히기만). 계정마다 서버에 기억한다. 관리자 검색 실험은 입력줄에 없고 /dev/quality 쪽 도구로."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from tests.test_app import FakeDrafter, FakeProcessor
from zzaimy.app import answer_pref, grant_search, web_search
from zzaimy.app.main import create_app


class ScopeResponder:
    def __init__(self):
        self.seen = []

    def answer(self, db, question, scope=None, **kw):
        self.seen.append({"q": question, "scope": scope, "graph_mode": grant_search.GRAPH_MODE.get()})
        return "합성 답변"


def _wait(cond):
    for _ in range(60):
        if cond():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def staff(tmp_path, monkeypatch):
    monkeypatch.setenv("ZZAIMY_DOC_AGENT", "0")
    (tmp_path / "accounts.json").write_text(json.dumps({
        "kim": {"pw": "kim-pass", "role": "staff", "dept": "기획처"},
        "stu": {"pw": "stu-pass", "role": "student"},
        "zzdev": {"pw": "dev-pass", "role": "dev"},
    }))
    r = ScopeResponder()
    app = create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "inbox", processor=FakeProcessor(),
                     drafter=FakeDrafter(), responder=r, password="boot-pass-1")

    def login(uid, pw):
        c = TestClient(app)
        assert c.post("/login", data={"username": uid, "pw": pw}, follow_redirects=False).status_code == 303
        return c
    return app, r, login


def test_toggle_replaces_admin_selector_for_everyone(staff):
    app, r, login = staff
    for who in (("kim", "kim-pass"), ("zzdev", "dev-pass")):
        page = login(*who).get("/chat").text
        assert 'name="retrieval"' not in page and "검색: 온톨로지" not in page and "[실험" not in page
        seg = page.split('class="chat-mode-seg"', 1)[1].split("</div>", 1)[0]
        assert ">일반</button>" in seg and ">문서 근거</button>" in seg
        assert 'id="answerMode" data-mode="rag"' in page             # 처음은 RAG
    stu = login("stu", "stu-pass").get("/chat").text
    assert 'id="answerMode" data-mode="rag" hidden' in stu and 'id="ragPick"' not in stu   # 학생은 학사 RAG 하나 — 토글 없음


def test_mode_choice_is_remembered_per_account_on_server(staff):
    app, r, login = staff
    kim = login("kim", "kim-pass")
    assert kim.post("/api/chat/answer-mode", data={"mode": "model"}).json()["mode"] == "model"
    page = login("kim", "kim-pass").get("/chat").text                 # 새 로그인(다른 기기)에서도
    assert 'id="answerMode" data-mode="model"' in page and 'id="webField" value="model"' in page
    assert 'data-mode="rag"' in login("zzdev", "dev-pass").get("/chat").text     # 다른 계정은 그대로
    # 프로젝트 안 대화는 RAG 가 기본
    pid = app.state.db.create_project("grant", "합성 사업", owner="kim")
    assert 'id="answerMode" data-mode="rag"' in kim.get(f"/chat?project={pid}").text


def test_unsure_general_answer_goes_to_web_search_without_asking(staff, monkeypatch):
    """모델이 「확실하지 않다(인터넷 확인 필요)」 고 표시하면 되묻지 않고 바로 인터넷에서 찾아 답한다(11-28)."""
    app, r, login = staff
    calls = []
    monkeypatch.setattr(web_search, "answer_from_model",
                        lambda q, **kw: calls.append(("model", q)) or {"answer": "아는 만큼의 답", "offer_web": True})
    monkeypatch.setattr(web_search, "answer_with_web", lambda q, **kw: calls.append(("web", q)) or {
        "answer": "웹 답 [1]", "sources": [{"n": 1, "title": "공식 자료", "url": "https://example.com/"}]})
    kim = login("kim", "kim-pass")
    res = kim.post("/chat/send", data={"question": "올해 최저임금은?", "web": "model"}, follow_redirects=False)
    sid = int(res.headers["location"].rsplit("/", 1)[1])
    db = app.state.db
    assert _wait(lambda: db.list_chats(sid)[-1]["role"] == "assistant")
    assert r.seen == [] and calls == [("model", "올해 최저임금은?"), ("web", "올해 최저임금은?")]   # 문서 검색은 돌지 않는다
    last = db.list_chats(sid)[-1]["content"]
    assert last.startswith("웹 답 [1]") and "https://example.com/" in last and "찾아볼까요" not in last
    assert "인터넷에서 찾아보기" not in kim.get(f"/chat/{sid}").text


def test_unsure_general_answer_keeps_offer_chip_when_web_fails(staff, monkeypatch):
    app, r, login = staff
    calls = []
    monkeypatch.setattr(web_search, "answer_from_model",
                        lambda q, **kw: calls.append(("model", q)) or {"answer": "아는 만큼의 답", "offer_web": True})

    def blocked(q, **kw):
        calls.append(("web", q))
        raise web_search.Blocked("막힌 질문")
    monkeypatch.setattr(web_search, "answer_with_web", blocked)
    kim = login("kim", "kim-pass")
    res = kim.post("/chat/send", data={"question": "올해 최저임금은?", "web": "model"}, follow_redirects=False)
    sid = int(res.headers["location"].rsplit("/", 1)[1])
    db = app.state.db
    assert _wait(lambda: db.list_chats(sid)[-1]["role"] == "assistant")
    assert db.list_chats(sid)[-1]["content"].endswith("인터넷에서 찾아볼까요?")
    page = kim.get(f"/chat/{sid}").text
    chip = page.split('aria-label="다음 작업 제안"', 1)[1].split("</form>", 1)[0]
    assert 'name="web" value="1"' in chip and "인터넷에서 찾아보기" in chip and 'value="올해 최저임금은?"' in chip
    kim.post("/chat/send", data={"session_id": sid, "question": "올해 최저임금은?", "web": "1"})
    assert _wait(lambda: len(calls) == 3)
    assert calls[-1] == ("web", "올해 최저임금은?") and r.seen == []
    assert ">일반</span>" in kim.get(f"/chat/{sid}").text and ">인터넷 검색</span>" in kim.get(f"/chat/{sid}").text


def test_finished_answer_keeps_its_work_steps(staff, monkeypatch):
    """답이 끝나도 그 답을 만든 단계(걸린 초)를 「작업 내역」 으로 펼쳐 본다(11-28)."""
    app, r, login = staff
    monkeypatch.setattr(web_search, "answer_from_model", lambda q, **kw: {"answer": "구구단은 for 문 두 개", "offer_web": False})
    kim = login("kim", "kim-pass")
    sid = int(kim.post("/chat/send", data={"question": "구구단 짜 줘", "web": "model"}, follow_redirects=False)
              .headers["location"].rsplit("/", 1)[1])
    db = app.state.db
    assert _wait(lambda: db.list_chats(sid)[-1]["role"] == "assistant")
    mid = db.list_chats(sid)[-1]["id"]
    assert _wait(lambda: bool(db.get_setting(f"chat_steps:{mid}", "")))
    page = kim.get(f"/chat/{sid}").text
    assert "작업 내역" in page.split(f'data-message-id="{mid}"', 1)[1] and "답변 작성 중" in page


def test_general_answer_without_offer_has_no_chip(staff, monkeypatch):
    app, r, login = staff
    monkeypatch.setattr(web_search, "answer_from_model", lambda q, **kw: {"answer": "공문서 두문은 기관명·수신으로 시작합니다", "offer_web": False})
    kim = login("kim", "kim-pass")
    sid = int(kim.post("/chat/send", data={"question": "공문 두문 구성", "web": "model"}, follow_redirects=False)
              .headers["location"].rsplit("/", 1)[1])
    assert _wait(lambda: app.state.db.list_chats(sid)[-1]["role"] == "assistant")
    assert "인터넷에서 찾아보기" not in kim.get(f"/chat/{sid}").text


def test_rag_mode_uses_account_scope_and_narrows_only(staff):
    app, r, login = staff
    kim = login("kim", "kim-pass")
    page = kim.get("/chat").text
    menu = page.split('id="ragPickMenu"', 1)[1].split('id="effortPick"', 1)[0]     # 고르기 창(머리줄 + 항목들)
    assert 'value="공통" checked' in menu and 'value="기획처" checked' in menu    # 기본 = 고를 수 있는 것 전부
    kim.post("/chat/send", data={"question": "사업 목표 알려줘"})
    assert _wait(lambda: len(r.seen) == 1)
    assert set(r.seen[0]["scope"]["grant_depts"]) == {"기획처", "공통"} and r.seen[0]["graph_mode"] == ""
    # 공통만 고르기 — 범위 밖 부서를 섞어 보내도 넓어지지 않는다
    got = kim.post("/api/chat/answer-mode", data={"rags_pick": "1", "rags": ["공통", "산학협력단"]}).json()
    assert got["picked"] == ["공통"] and got["label"] == "공통"
    res = kim.post("/chat/send", data={"question": "공통 규정만", "rags_pick": "1", "rags": ["공통"]}, follow_redirects=False)
    assert _wait(lambda: len(r.seen) == 2)
    assert r.seen[1]["scope"]["grant_depts"] == ["공통"] and r.seen[1]["scope"]["dept"] == "공통"
    sid = int(res.headers["location"].rsplit("/", 1)[1])
    assert ">문서 근거 · 공통</span>" in kim.get(f"/chat/{sid}").text
    # 범위 밖 것만 보내면 저장은 기본(전부)으로 — 범위 밖이 저장되지 않는다
    got = kim.post("/api/chat/answer-mode", data={"rags_pick": "1", "rags": ["산학협력단"]}).json()
    assert got["label"] == "" and set(got["picked"]) == {answer_pref.OWN, "공통", "기획처"}
    assert json.loads(app.state.db.get_setting("chat_mode_pref:kim"))["rags"] == []


def test_narrow_is_intersection_and_fails_closed():
    scope = {"space": "dept:기획처", "role": "staff", "user": "kim", "dept": "기획처", "grant": True, "grant_depts": ["기획처", "공통"]}
    choices = answer_pref.rag_choices(scope)
    assert choices == [answer_pref.OWN, "공통", "기획처"]
    assert answer_pref.narrow(scope, [], choices) is scope                         # 기본 = 그대로
    assert answer_pref.narrow(scope, ["공통", "기획처"], choices) is scope
    one = answer_pref.narrow(scope, ["기획처", "산학협력단"], choices)
    assert one["grant_depts"] == ["기획처"] and one["dept"] == "기획처"           # 범위 밖은 버린다
    shut = answer_pref.narrow(scope, ["산학협력단"], choices)
    assert shut["grant"] is False and shut["grant_depts"] == [] and shut["dept"] == "공통"   # 넓히지 않고 닫는다
    dev = {"space": "dev", "role": "dev", "grant": True, "grant_depts": None}
    assert answer_pref.rag_choices(dev, ["기획처", "산학협력단"]) == [answer_pref.OWN, "공통", "기획처", "산학협력단"]
    assert answer_pref.narrow(dev, ["산학협력단"], answer_pref.rag_choices(dev, ["기획처", "산학협력단"]))["grant_depts"] == ["산학협력단"]
    assert answer_pref.rag_choices({"levels": ("student",), "grant": False, "grant_depts": []}) == []


def test_model_offer_flag_is_read_from_model_output():
    assert web_search._split_offer("답입니다.\n[인터넷 확인: 필요]") == ("답입니다.", True)
    assert web_search._split_offer("답입니다.\n**[인터넷 확인: 불필요]**") == ("답입니다.", False)
    assert web_search._split_offer("표시 없는 답") == ("표시 없는 답", False)


def test_retrieval_compare_runs_three_modes_for_dev_only(staff, monkeypatch):
    app, r, login = staff
    seen = []
    monkeypatch.setattr(grant_search, "search", lambda db, q, k=6, user=None, depts=None, **kw:
                        seen.append(grant_search.GRAPH_MODE.get()) or {"hits": [{"doc_id": 1, "filename": "a.pdf", "path": ["a.pdf"]}], "steps": ["s"]})
    out = login("zzdev", "dev-pass").post("/dev/quality/retrieval-compare", data={"question": "취업률 목표"}).json()
    assert [m["mode"] for m in out["modes"]] == ["fulltext", "graph", "graph_read"] == seen
    assert out["modes"][0]["hits"][0]["filename"] == "a.pdf"
    assert login("kim", "kim-pass").post("/dev/quality/retrieval-compare", data={"question": "x"},
                                         follow_redirects=False).status_code in (303, 403, 404)
    page = login("zzdev", "dev-pass").get("/dev/quality/grant-search").text   # 화면 — 「사업 문서 검색」 자세히 화면의 비교 폼(10-27 첫 화면에서 옮김)
    card = page.split('id="one-question"', 1)[1]
    assert 'id="rcForm"' not in login("zzdev", "dev-pass").get("/dev/quality").text
    assert 'id="rcForm"' in card and 'name="question"' in card and 'name="k"' in card and 'min="1" max="20"' in card
    assert "fetch('/dev/quality/retrieval-compare'" in page and 'href="/doc/${' in page
    assert login("zzdev", "dev-pass").post("/dev/quality/retrieval-compare", data={"question": "x", "k": "99"}).json()["k"] == 20


def test_answer_uses_the_senders_pick_stored_on_the_message(staff):
    """답은 이 질문을 보낸 사람이 그때 고른 RAG 로 — 계정의 저장값이 나중에 바뀌어도 그 질문의 선택이 남는다(chat_msg_rags:<메시지>)."""
    app, r, login = staff
    kim = login("kim", "kim-pass")
    res = kim.post("/chat/send", data={"question": "공통만", "rags_pick": "1", "rags": ["공통"]}, follow_redirects=False)
    sid = int(res.headers["location"].rsplit("/", 1)[1])
    assert _wait(lambda: len(r.seen) == 1)
    db = app.state.db
    mid = [m for m in db.list_chats(sid) if m["role"] == "user"][-1]["id"]
    assert answer_pref.message_pick(db, mid) == {"by": "kim", "rags": ["공통"]}
    assert r.seen[0]["scope"]["grant_depts"] == ["공통"]
    # 다른 사람(공유 프로젝트의 동료)이 보낸 질문으로 적혀 있으면 그 사람의 선택·범위로 — 주인의 저장값(전부)을 쓰지 않는다
    kim.post("/api/chat/answer-mode", data={"rags_pick": "1", "rags": ["공통", "기획처"]})
    db.set_setting(f"chat_msg_rags:{mid}", json.dumps({"by": "zzdev", "rags": ["기획처"]}))
    kim.post(f"/chat/{sid}/retry", follow_redirects=False)
    assert _wait(lambda: len(r.seen) == 2)
    assert r.seen[1]["scope"]["grant_depts"] == ["기획처"]


def test_shared_pick_is_within_both_owner_and_sender_scope():
    owner = {"space": "dept:기획처", "role": "staff", "user": "kim", "dept": "기획처", "grant": True, "grant_depts": ["기획처", "공통"]}
    sender = {"space": "dept:산학협력단", "role": "staff", "user": "park", "dept": "산학협력단", "grant": True, "grant_depts": ["산학협력단", "공통"]}
    both = answer_pref.narrow_shared(owner, sender, [])                       # 보낸 사람 기본(전부) — 주인 범위와 겹치는 공통만
    assert both["grant_depts"] == ["공통"] and both["grant"] is True
    shut = answer_pref.narrow_shared(owner, sender, ["산학협력단"])            # 주인 범위 밖 — 넓히지 않고 닫는다
    assert shut["grant"] is False and shut["grant_depts"] == []
    sneaky = answer_pref.narrow_shared(owner, sender, ["기획처"])              # 보낸 사람 범위 밖 값 — 닫는다
    assert sneaky["grant"] is False
    dev = {"space": "dev", "role": "dev", "grant": True, "grant_depts": None}
    assert answer_pref.narrow_shared(dev, sender, [], ["기획처", "산학협력단"])["grant_depts"] == ["공통", "산학협력단"]
    assert answer_pref.narrow_shared(owner, owner, []) is owner              # 같은 사람·기본 = 그대로
    assert answer_pref.narrow_shared(owner, None, [])["grant"] is False      # 보낸 사람 범위를 모르면 닫는다


def test_general_mode_hands_over_to_school_documents_when_model_marks_it(staff, monkeypatch):
    """「일반」 에서 「RAG 에서 찾아 줘」·교내 문서 근거 질문이면 모델 표시대로 문서 검색 길로 이어 간다 — 「RAG 를 쓸 수 없다」 사과로 끝내지 않는다(11-28)."""
    app, r, login = staff
    monkeypatch.setattr(web_search, "answer_from_model",
                        lambda q, **kw: {"answer": "RAG 를 쓸 수 없습니다", "offer_web": False, "route": "rag"})
    kim = login("kim", "kim-pass")
    sid = int(kim.post("/chat/send", data={"question": "학과 RAG에서 찾아줘봐", "web": "model"}, follow_redirects=False)
              .headers["location"].rsplit("/", 1)[1])
    db = app.state.db
    assert _wait(lambda: db.list_chats(sid)[-1]["role"] == "assistant")
    assert r.seen                                                      # 문서 검색을 돌았다
    assert "RAG 를 쓸 수 없습니다" not in db.list_chats(sid)[-1]["content"]


def test_route_mark_reads_school_documents():
    assert web_search._split_route("답.\n[인터넷 확인: 교내 문서]") == ("답.", "rag")
    assert web_search._split_route("답.\n[인터넷 확인: 필요]") == ("답.", "web")
    assert web_search._split_route("답.") == ("답.", "")


def test_rag_without_evidence_offers_web_with_users_own_question(staff):
    """RAG 에 근거가 없어 모델 지식으로 답했고 확인이 필요하다고 표시되면 — 바로 밖으로 보내지 않고, 사용자가 쓴 질문 그대로
    「인터넷에서 찾아보기」 를 권한다(11-28 보안 검토)."""
    app, r, login = staff
    r.last_offer_web = True
    kim = login("kim", "kim-pass")
    sid = int(kim.post("/chat/send", data={"question": "올해 전문대학 수는?"}, follow_redirects=False).headers["location"].rsplit("/", 1)[1])
    assert _wait(lambda: app.state.db.list_chats(sid)[-1]["role"] == "assistant")
    page = kim.get(f"/chat/{sid}").text
    chip = page.split('aria-label="다음 작업 제안"', 1)[1].split("</form>", 1)[0]
    assert 'name="web" value="1"' in chip and 'value="올해 전문대학 수는?"' in chip


def test_general_mode_with_attached_work_goes_to_document_path(staff, monkeypatch, tmp_path):
    """「일반」 이라도 대화에 첨부·한글 작업본이 있으면 문서 길(에이전트)이 받는다 — 일반 답은 도구가 없어 「.hwpx 를 고칠 수 없으니
    복사해 붙이세요」로 답했다(12-02 zzdev 대화 519). 근거 범위는 이 대화 것만(문서함 끔)."""
    app, r, login = staff
    calls = []
    monkeypatch.setattr(web_search, "answer_from_model", lambda q, **kw: calls.append(q) or {"answer": "고칠 수 없습니다", "offer_web": False})
    kim = login("kim", "kim-pass")
    sid = int(kim.post("/chat/send", data={"question": "안녕", "web": "model"}, follow_redirects=False)
              .headers["location"].rsplit("/", 1)[1])
    db = app.state.db
    assert _wait(lambda: db.list_chats(sid)[-1]["role"] == "assistant") and calls == ["안녕"]   # 첨부 없는 대화는 그대로 일반 답
    f = tmp_path / "보고서.hwpx"
    f.write_bytes(b"x")
    db.add_file("attachment", str(f), name="보고서.hwpx", session_id=sid)
    n = len(db.list_chats(sid))
    kim.post("/chat/send", data={"session_id": sid, "question": "띄어쓰기 맞춰서 수정 작업 해 줘", "web": "model"})
    assert _wait(lambda: len(db.list_chats(sid)) > n + 1 and db.list_chats(sid)[-1]["role"] == "assistant")
    assert calls == ["안녕"] and r.seen and (r.seen[-1]["scope"] or {}).get("own_only")


def test_general_mode_document_request_mark_goes_to_document_path(staff, monkeypatch):
    """「일반」 에서 문서를 쓰거나 고쳐 달라는 요청이면 모델이 첫 줄에 [인터넷 확인: 문서 작업] 을 달고 문서 길로 넘긴다 — 근거는 이 대화 것만(12-02)."""
    app, r, login = staff
    monkeypatch.setattr(web_search, "answer_from_model",
                        lambda q, **kw: {"answer": "", "offer_web": False, "route": "doc"})
    kim = login("kim", "kim-pass")
    sid = int(kim.post("/chat/send", data={"question": "결과보고서 써 줘", "web": "model"}, follow_redirects=False)
              .headers["location"].rsplit("/", 1)[1])
    db = app.state.db
    assert _wait(lambda: db.list_chats(sid)[-1]["role"] == "assistant")
    assert r.seen and (r.seen[-1]["scope"] or {}).get("own_only")


def test_document_work_mark_is_read_first_or_last():
    assert web_search._split_route("[인터넷 확인: 문서 작업]") == ("", "doc")
    assert web_search._split_route("[인터넷 확인: 문서 작업]\n보고서를 쓰겠습니다") == ("보고서를 쓰겠습니다", "doc")
    assert web_search._split_route("답.\n[인터넷 확인: 문서 작업]") == ("답.", "doc")


def test_own_materials_only_choice_turns_off_library():
    """RAG 범위에서 「이 대화·프로젝트 자료」 만 고르면 문서함 검색을 끄고 이 대화·프로젝트 문서만 쓴다(12-02). 부서를 다 고르면 전부."""
    scope = {"space": "dept:기획처", "role": "staff", "user": "kim", "dept": "기획처", "grant": True, "grant_depts": ["기획처", "공통"]}
    choices = answer_pref.rag_choices(scope)
    own = answer_pref.narrow(scope, [answer_pref.OWN], choices)
    assert own["own_only"] and own["grant"] is False and own["grant_depts"] == []
    assert answer_pref.narrow(scope, ["공통", "기획처"], choices) is scope
    assert answer_pref.narrow(scope, [answer_pref.OWN, "공통"], choices)["grant_depts"] == ["공통"]
    assert answer_pref.label([answer_pref.OWN], choices) == answer_pref.OWN and answer_pref.label(["공통", "기획처"], choices) == ""


def test_rag_pick_shows_short_names_and_bulk_buttons(staff):
    """RAG 범위 고르기는 짧은 이름(「프로젝트」·「프로젝트 외 1」)으로 보이고 전체 선택·선택 해제 줄이 있다. 저장·보내는 값은 원래 이름(12-07)."""
    choices = [answer_pref.OWN, "공통", "기획처"]
    assert answer_pref.short(answer_pref.OWN) == "프로젝트" and answer_pref.short("기획처") == "기획처"
    assert answer_pref.chip([], choices) == "전체" and answer_pref.chip(choices, choices) == "전체"
    assert answer_pref.chip([answer_pref.OWN], choices) == "프로젝트"
    assert answer_pref.chip([answer_pref.OWN, "기획처"], choices) == "프로젝트 외 1"
    app, r, login = staff
    kim = login("kim", "kim-pass")
    menu = kim.get("/chat").text.split('id="ragPickMenu"', 1)[1].split('id="effortPick"', 1)[0]
    assert f'data-short="프로젝트" value="{answer_pref.OWN}"' in menu and "<b>프로젝트</b>" in menu
    assert "data-rag-all>전체 선택" in menu and "data-rag-none>선택 해제" in menu
    got = kim.post("/api/chat/answer-mode", data={"rags_pick": "1", "rags": [answer_pref.OWN, "공통"]}).json()
    assert got["chip"] == "프로젝트 외 1" and got["picked"] == [answer_pref.OWN, "공통"]
    assert 'id="ragPickLabel">프로젝트 외 1<' in kim.get("/chat").text


def test_finished_answer_shows_folded_thoughts_with_counts(staff, monkeypatch):
    """끝난 답의 생각 과정: 되풀이는 하나로(×3), 도구 코드 이름은 우리말, 요지 한 줄 + 눌러서 전문, 0초 걸음은 시간 없이(12-07)."""
    import json as _json
    app, r, login = staff
    monkeypatch.setattr(web_search, "answer_from_model", lambda q, **kw: {"answer": "구구단은 for 문 두 개", "offer_web": False})
    kim = login("kim", "kim-pass")
    sid = int(kim.post("/chat/send", data={"question": "구구단 짜 줘", "web": "model"}, follow_redirects=False)
              .headers["location"].rsplit("/", 1)[1])
    db = app.state.db
    assert _wait(lambda: db.list_chats(sid)[-1]["role"] == "assistant")
    mid = db.list_chats(sid)[-1]["id"]
    assert _wait(lambda: bool(db.get_setting(f"chat_steps:{mid}", "")))
    same = "담당자가 자료를 차차 주겠다고 했으니 hwp_start 로 작업본만 만들어 두고 마무리한다."
    db.set_setting(f"chat_cot:{mid}", "\n".join(f"[{n}단계: 마무리] {same}" for n in (3, 4, 5)))
    db.set_setting(f"chat_steps:{mid}", _json.dumps({"steps": [["요청 확인 중", 0.0], ["답변 작성 중", 192.4]], "total": 1029}))
    part = kim.get(f"/chat/{sid}").text.split(f'data-message-id="{mid}"', 1)[1]
    assert "3~5단계 · 마무리" in part and "×3" in part and "hwp_start" not in part and "작업본 만들기" in part
    assert "작업 내역 · 17분 9초" in part and "3분 12초" in part and "0.0초" not in part
