"""채팅 화면과 기존 API의 연동을 합성 대화로 검증한다."""
from fastapi.testclient import TestClient

from tests.test_app import FakeDrafter, FakeProcessor, FakeResponder
from zzaimy.app import main


def candidate_client(tmp_path, monkeypatch):
    app = main.create_app(
        db_path=tmp_path / 'chat.db', inbox_dir=tmp_path / 'inbox',
        processor=FakeProcessor(), drafter=FakeDrafter(), responder=FakeResponder(),
    )
    return TestClient(app)


def test_question_modes_survive_reload_and_regeneration(tmp_path, monkeypatch):
    from zzaimy.app import web_search
    calls = []
    def model(q, **kw):
        calls.append('model')
        return {'answer': '기본 답변'}
    def web(q, **kw):
        calls.append('web')
        return {'answer': '웹 답변', 'sources': [{'n': 1, 'title': '공식 자료', 'url': 'https://example.com/'}]}
    monkeypatch.setattr(web_search, 'answer_from_model', model)
    monkeypatch.setattr(web_search, 'answer_with_web', web)
    client = candidate_client(tmp_path, monkeypatch)
    for value, expected, label in [('', 'document', '문서 근거'), ('model', 'model', '일반'), ('1', 'web', '인터넷 검색')]:
        client.post('/chat/send', data={'question': '모드 질문', 'web': value})
        sid = {'document': 1, 'model': 2, 'web': 3}[expected]
        rows = client.app.state.db.list_chats(sid)
        assert rows[0]['mode'] == expected
        assert f'class="chat-message-mode"><span class="sr-only">, </span>{label}</span>' in client.get(f'/chat/{sid}').text
        if value:
            response = client.post(f'/chat/{sid}/messages/{rows[0]["id"]}/edit', data={
                'question': '수정 질문', 'expected_content': rows[0]['content'], 'expected_tail_id': rows[-1]['id']})
            assert response.status_code == 200
            assert calls[-1] == expected
            assert client.post(f'/chat/{sid}/retry').json()['ok'] is True
            assert calls[-1] == expected
        assert client.get(f'/chat/{sid}/messages').json()['messages'][0]['mode'] == expected
    assert 'target="_blank"' in client.get('/chat/3').text


def test_regenerate_same_question_keeps_id_and_archives_followups(tmp_path, monkeypatch):
    client = candidate_client(tmp_path, monkeypatch)
    client.post('/chat/send', data={'question': '첫 질문'})
    client.post('/chat/send', data={'session_id': 1, 'question': '후속 질문'})
    db = client.app.state.db
    before = db.list_chats(1)
    message_id = before[0]['id']
    payload = {'question': before[0]['content'], 'expected_content': before[0]['content'], 'expected_tail_id': before[-1]['id']}
    url = f'/chat/1/messages/{message_id}/edit'
    assert client.post(url, data=payload).status_code == 200
    after = db.list_chats(1)
    assert len(after) == 2 and after[0]['id'] == message_id
    assert after[0]['content'] == '첫 질문'
    assert client.get('/chat/1/revisions').json()['revisions'][0]['messages'] == before
    assert client.post(url, data=payload).status_code == 409
    assert f'data-resend-id="{message_id}"' in client.get('/chat/1').text


def test_edit_resend_preserves_original_history_and_project(tmp_path, monkeypatch):
    client = candidate_client(tmp_path, monkeypatch)
    client.post('/projects', data={'sector': 'grant', 'name': '합성 사업'})
    first = client.post('/chat/send', data={'question': '처음 질문', 'project_id': 1})
    assert first.status_code == 200
    assert 'data-edit-question="처음 질문"' in first.text
    assert '<a href="/project/1">합성 사업</a>' in first.text
    assert '최근 요청' not in first.text            # 머리에는 프로젝트·대화 이름만(바로 아래 질문을 되풀이하지 않는다)
    second = client.post('/chat/send', data={'question': '수정한 질문', 'session_id': 1})
    assert second.status_code == 200
    rows = client.app.state.db.list_chats(1)
    assert [row['content'] for row in rows if row['role'] == 'user'] == ['처음 질문', '수정한 질문']
    assert client.app.state.db.get_chat_session(1)['project_id'] == 1


def test_question_attributes_are_escaped(tmp_path, monkeypatch):
    client = candidate_client(tmp_path, monkeypatch)
    payload = '\"><script>alert(1)</script>'
    page = client.post('/chat/send', data={'question': payload}).text
    assert '<script>alert(1)</script>' not in page
    assert 'data-edit-question="&#34;&gt;&lt;script&gt;' in page


def test_waiting_chat_allows_composing_next_question(tmp_path, monkeypatch):
    client = candidate_client(tmp_path, monkeypatch)
    db = client.app.state.db
    session = db.create_chat_session('합성 대화')
    db.add_chat(session, 'user', '대기 질문')
    page = client.get(f'/chat/{session}').text
    assert 'data-waiting="true"' in page
    assert '<h1>합성 대화</h1>' in page
    input_tag = page.split('id="chatInput"', 1)[1].split('>', 1)[0]
    assert 'disabled' not in input_tag
    assert 'id="sendBtn" disabled' in page
    assert 'id="attachButton"' in page
    assert page.index('id="chatEditNote"') > page.index('id="chatForm"')


def test_direct_edit_keeps_id_and_archives_following_conversation(tmp_path, monkeypatch):
    client = candidate_client(tmp_path, monkeypatch)
    client.post('/chat/send', data={'question': '처음 질문'})
    client.post('/chat/send', data={'question': '후속 질문', 'session_id': 1})
    db = client.app.state.db
    before = db.list_chats(1)
    response = client.post(f'/chat/1/messages/{before[0]["id"]}/edit', data={
        'question': '바로 고친 질문', 'expected_content': before[0]['content'],
        'expected_tail_id': before[-1]['id'],
    })
    assert response.status_code == 200, response.text
    after = db.list_chats(1)
    assert len(after) == 2
    assert after[0]['id'] == before[0]['id']
    assert after[0]['content'] == '바로 고친 질문'
    assert after[1]['role'] == 'assistant'
    assert db.get_chat_session(1)['title'] == '바로 고친 질문'
    history = client.get('/chat/1/revisions').json()['revisions']
    assert history[0]['messages'] == before


def test_direct_edit_rejects_stale_waiting_and_foreign_session(tmp_path, monkeypatch):
    client = candidate_client(tmp_path, monkeypatch)
    client.post('/chat/send', data={'question': '원문'})
    db = client.app.state.db
    rows = db.list_chats(1)
    url = f'/chat/1/messages/{rows[0]["id"]}/edit'
    payload = {'question': '수정', 'expected_content': '다른 원문', 'expected_tail_id': rows[-1]['id']}
    assert client.post(url, data=payload).status_code == 409
    payload['expected_content'] = '원문'
    payload['question'] = ' '
    assert client.post(url, data=payload).status_code == 400
    assert db.list_chats(1) == rows
    other = db.create_chat_session('다른 계정', owner='other')
    assert client.get(f'/chat/{other}/revisions').status_code == 404
    assert client.post(f'/chat/{other}/messages/1/edit', data=payload).status_code == 404
    db.add_chat(1, 'user', '작성 중')
    payload['question'] = '수정'
    assert client.post(url, data=payload).status_code == 409
    assert client.get('/chat/1/revisions').json() == {'revisions': []}


def test_chat_topic_comes_from_cited_documents(tmp_path):
    """대화 주제는 답변이 근거로 쓴 문서에서 정한다 — 약한 근거보다 강한 근거가 이긴다."""
    import json

    from zzaimy.app.chat_topics import ChatTopics
    from zzaimy.app.db import Database

    db = Database(tmp_path / "t.db")
    d1 = db.add_document(filename="law03.pdf", stored_path="", doc_type="regulation")
    db.update_document(d1, masked_text="영남이공대학교 산학협력단 사무분장 규정\n제 1 조(목적)")
    d2 = db.add_document(filename="공고.hwp", stored_path="", doc_type="regulation")
    db.set_doc_identity(d2, {"program": "2026 지방대학 특성화 선도대학 육성사업"})
    t = ChatTopics(tmp_path / "t.db")
    t.record(1, [{"doc_id": d1, "title": "law03.pdf", "weak": True},
                 {"doc_id": d2, "title": "공고.hwp"}])
    t.record(1, [{"doc_id": d2, "title": "공고.hwp"}])
    t.record(2, [{"doc_id": d1, "title": "law03.pdf"}])
    names = t.topics([1, 2, 3])
    assert names[1] == "2026 지방대학 특성화 선도대학 육성사업"
    assert names[2] == "영남이공대학교 산학협력단 사무분장 규정"
    assert 3 not in names
    t.record(4, [{"doc_id": d2, "title": "공고.hwp", "weak": True}])
    assert 4 not in t.topics([4])              # 약한 근거만 있으면 주제를 붙이지 않는다
    assert [s["title"] for s in t.latest(1)] == ["공고.hwp"]
    assert json.dumps(t.latest(2), ensure_ascii=False)


def test_chat_history_search_matches_topic(tmp_path):
    """대화 제목에 없어도 근거 문서의 사업 이름으로 기록을 찾는다."""
    from fastapi.testclient import TestClient

    from tests.test_app import FakeDrafter, FakeProcessor, FakeResponder
    from zzaimy.app.main import create_app

    app = create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "in", processor=FakeProcessor(),
                     drafter=FakeDrafter(), responder=FakeResponder())
    c = TestClient(app)
    db = app.state.db
    sid = db.create_chat_session("신청 자격 알려줘")
    d = db.add_document(filename="공고.hwp", stored_path="", doc_type="regulation")
    db.set_doc_identity(d, {"program": "2026 지방대학 특성화 선도대학 육성사업"})
    from zzaimy.app.chat_topics import ChatTopics
    ChatTopics(tmp_path / "t.db").record(sid, [{"doc_id": d, "title": "공고.hwp"}])
    got = c.get("/api/chat/sessions", params={"q": "특성화"}).json()["sessions"]
    assert [s["id"] for s in got] == [sid]
    assert got[0]["topic"] == "2026 지방대학 특성화 선도대학 육성사업"


def _history_client(tmp_path):
    from fastapi.testclient import TestClient

    from tests.test_app import FakeDrafter, FakeProcessor, FakeResponder
    from zzaimy.app.main import create_app

    app = create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "in", processor=FakeProcessor(),
                     drafter=FakeDrafter(), responder=FakeResponder())
    return TestClient(app), app.state.db


def test_topic_search_pages_through_all_matches(tmp_path):
    """주제 검색도 한 결과집합에서 걸러야 다음 쪽이 빠지지 않는다."""
    from zzaimy.app.chat_topics import ChatTopics

    c, db = _history_client(tmp_path)
    topics = ChatTopics(tmp_path / "t.db")
    for i in range(35):
        sid = db.create_chat_session(f"대화 {i}")
        db.add_chat(sid, "assistant", "답변")
        topics.record(sid, [{"doc_id": None, "title": "합성주제검수 규정"}])
    first = c.get("/api/chat/sessions", params={"q": "합성주제검수"}).json()
    assert len(first["sessions"]) == 30 and first["has_more"] is True
    second = c.get("/api/chat/sessions", params={"q": "합성주제검수", "offset": 30}).json()
    assert len(second["sessions"]) == 5 and second["has_more"] is False
    ids = {s["id"] for s in first["sessions"]} | {s["id"] for s in second["sessions"]}
    assert len(ids) == 35


def test_deleting_a_chat_removes_its_evidence_rows(tmp_path):
    """대화를 지우면 근거 기록도 같이 지운다."""
    import sqlite3

    from zzaimy.app.chat_topics import ChatTopics

    c, db = _history_client(tmp_path)
    sid = db.create_chat_session("지울 대화")
    db.add_chat(sid, "assistant", "답변")
    ChatTopics(tmp_path / "t.db").record(sid, [{"doc_id": None, "title": "근거 규정"}])
    assert c.delete(f"/api/chat/sessions/{sid}").status_code == 200
    with sqlite3.connect(tmp_path / "t.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM chat_sources WHERE session_id=?", (sid,)).fetchone()[0] == 0


def test_search_page_finds_documents_chats_and_chunks(tmp_path):
    """상단 검색창 — 문서 본문, 대화(주고받은 글), 규정 조각을 한 화면에서 찾는다."""
    c, db = _history_client(tmp_path)
    did = db.add_document(filename="학칙.pdf", stored_path="", doc_type="regulation")
    db.update_document(did, status="reviewed", masked_text="제19조(휴학) 질병 휴학은 전문의 진단서를 첨부한다.")
    chunk = type("C", (), {"heading": "제19조(휴학)", "content": "질병 휴학은 전문의 진단서를 첨부한다."})()
    db.add_regulation_chunks(did, "영남이공대학교 학칙", [chunk], sector="common")
    sid = db.create_chat_session("휴학 문의")
    db.add_chat(sid, "user", "질병 휴학 진단서 필요해?")
    db.add_chat(sid, "assistant", "진단서가 필요합니다.")

    page = c.get("/search", params={"q": "진단서"}).text
    assert f'href="/doc/{did}"' in page                 # 문서(본문에서 찾음)
    assert f'href="/chat/{sid}"' in page                # 대화(주고받은 글에서 찾음)
    assert "제19조(휴학)" in page                        # 근거 조각
    assert 'href="/search" data-quick-search' in c.get("/chat").text     # 사이드바 검색(빠른 찾기)이 이 화면으로 이어진다


def test_chat_history_search_can_look_inside_messages(tmp_path):
    """대화 기록 검색 — 이름·사업만이 아니라 '대화 내용까지' 범위를 고를 수 있다."""
    c, db = _history_client(tmp_path)
    sid = db.create_chat_session("무관한 제목")
    db.add_chat(sid, "user", "출장비 정산 기준이 궁금합니다")
    db.add_chat(sid, "assistant", "규정에 따르면…")
    assert c.get("/api/chat/sessions", params={"q": "출장비"}).json()["sessions"] == []
    got = c.get("/api/chat/sessions", params={"q": "출장비", "scope": "all"}).json()["sessions"]
    assert [s["id"] for s in got] == [sid]


def test_answer_links_the_documents_it_cites():
    """답변에 나온 문서 이름은 그 문서로 가는 링크가 된다 — 근거 목록에 있는 이름만."""
    from zzaimy.app.citations import linkify

    sources = [{"doc_id": 12, "title": "영남이공대학교 산학협력단 운영 규정", "heading": "제4조(업무)"},
               {"doc_id": 13, "title": "짧음", "heading": ""}]
    html = "<p>영남이공대학교 산학협력단 운영 규정 제4조에 따르면 짧음 은 그대로다.</p>"
    out = linkify(html, sources)
    assert 'href="/doc/12#q=' in out and "제4조" in out
    assert out.count("<a ") == 2 and 'href="/doc/12#q=%EC%A0%9C4%EC%A1%B0"' in out   # 이름 뒤 「제4조」 는 조항 링크(11-10), 짧은 이름은 링크하지 않는다
    # 태그 속성 안의 글자는 건드리지 않는다
    safe = linkify('<a title="영남이공대학교 산학협력단 운영 규정">x</a>', sources)
    assert safe.count("<a ") == 1


def test_web_answer_inline_markers_render_as_source_links(tmp_path, monkeypatch):
    client = candidate_client(tmp_path, monkeypatch)
    db = client.app.state.db
    session = db.create_chat_session('웹 검색 대화')
    db.add_chat(session, 'user', '질문', mode='web')
    db.add_chat(session, 'assistant',
                '답은 이렇다[1][2]. 없는 번호[3].\n\n출처(외부 검색 · duckduckgo):\n'
                '[1] 첫 자료 — https://example.com/a\n[2] 둘째 자료 — https://example.org/b')
    page = client.get(f'/chat/{session}').text
    answer = page.split('class="msg assistant">', 1)[1].split('</div>', 1)[0]
    assert answer.count('class="cite-ref"') == 2
    assert 'href="https://example.com/a" target="_blank" rel="noopener noreferrer" title="출처 1 · 첫 자료"' in answer
    assert '없는 번호[3]' in answer


def test_document_panel_keeps_header_layout_when_open():
    """문서 패널을 열어도 대화 머리글 여백·정렬이 바뀌지 않고, 여닫기는 폭 전환으로 한다."""
    from pathlib import Path
    static = Path(main.__file__).parent / 'static'
    docs_css = (static / 'chat-documents.css').read_text()
    spaces_css = (static / 'platform-spaces.css').read_text()
    for css in (docs_css, spaces_css):
        for rule in css.replace('}', '}\n').splitlines():
            if '.chat-doc-open' in rule and ('chat-workspace-head' in rule or 'chat-head-actions' in rule):
                raise AssertionError(rule)
            if '.chat-doc-open' in rule and '#chatWorkspace{' in rule.replace(' ', '') and 'padding' in rule:
                raise AssertionError(rule)
    assert 'transition:flex-basis' in docs_css
    js = (static / 'chat-documents.js').read_text()
    assert "chat-doc-closing" in js


def test_document_panel_follows_agent_progress_and_docs_url_form():
    """편집기 위 작업 중 줄은 대화 쪽 진행 단계 사건을 받아 그리고, 위치 이동은 독스 주소 꼴
    (탭=질의, 제목=#)로 새로 불러온다. 실제 동작은 tests/chat_documents_browser.mjs 가 본다."""
    from pathlib import Path
    static = Path(main.__file__).parent / 'static'
    workspace_js = (static / 'chat-workspace.js').read_text()
    docs_js = (static / 'chat-documents.js').read_text()
    assert "new CustomEvent('chat-progress'" in workspace_js
    assert "addEventListener('chat-progress'" in docs_js
    assert "searchParams.set('tab'" in docs_js and "'heading='+section.heading_id" in docs_js
    # 문서함·열람·편집기 폭은 하나의 비율로 — 보기마다 고정 비율로 바꾸지 않는다
    assert 'setRatio(70' not in docs_js and 'setRatio(50' not in docs_js.replace('setRatio(50))', '')


def test_read_only_chat_shows_work_document_panel():
    """읽기 전용 대화 — 오른쪽에 작업 문서를 읽기 전용(view=1)으로(12-14 사용자)."""
    from pathlib import Path
    tpl = Path("src/zzaimy/app/templates/chat_read.html").read_text()
    route = Path("src/zzaimy/app/chat_routes.py").read_text()
    assert 'id="readDocFrame"' in tpl and "&embed=1&view=1" in route
    ed = Path("src/zzaimy/app/webhwp_routes.py").read_text()
    assert 'ctx["readonly"], ctx["readonly_why"] = True, "읽기 전용"' in ed
