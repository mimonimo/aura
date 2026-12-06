"""문서 검토 동선: 합성 문서만 사용하며 모델·운영 서버는 호출하지 않는다."""

import pytest
from fastapi.testclient import TestClient

from tests.test_app import FakeDrafter, FakeProcessor, FakeResponder
from zzaimy.app.main import create_app


@pytest.fixture
def workspace(tmp_path):
    app = create_app(
        db_path=tmp_path / 'test.db', inbox_dir=tmp_path / 'inbox',
        processor=FakeProcessor(), drafter=FakeDrafter(), responder=FakeResponder(),
    )
    client = TestClient(app)
    client.post('/projects', data={'name': '합성 프로젝트', 'sector': 'grant'})
    client.post('/upload', data={'doc_type': 'grant', 'project_id': '1'},
                files={'file': ('합성.txt', b'synthetic', 'text/plain')})
    return client, app.state.db


def test_document_keeps_project_context_and_evidence_first(workspace):
    client, _ = workspace
    page = client.get('/doc/1').text
    assert 'href="/project/1" class="btn-ghost"' in page
    assert page.index('id="documentSource"') < page.index('id="documentWork"')
    assert 'id="documentFeedback"' not in page
    assert '>담당자 판정' not in page
    assert '/doc/1/decision' not in page
    assert 'id="reviewMemo"' not in page
    # 텍스트 문서는 원본 미리보기가 없다 — 나란히 보기 대신 넓게 보인다(까닭 문구는 두지 않는다)
    assert 'id="documentWidthToggle"' not in page
    assert 'class="document-columns source-expanded"' in page
    assert '원본 미리보기가 없어 넓게 표시합니다' not in page
    assert 'data-modal-open="#documentManageModal"' in page
    assert page.index('id="receiptEditModal"') < page.index('id="receiptNumber"')
    assert '문서 폴더 이름도 함께 변경됩니다' in page


@pytest.mark.parametrize('kind', ['grant', 'recruit', 'admission', 'regulation', 'ocr'])
def test_agent_summary_precedes_document_view(workspace, kind):
    client, db = workspace
    doc_id = db.add_document(filename='summary.txt', stored_path='absent', doc_type=kind)
    db.update_document(doc_id, status='reviewed', ai_review='합성 요약: 목적과 확인 사항')
    page = client.get(f'/doc/{doc_id}').text
    assert page.count('합성 요약: 목적과 확인 사항') == 1
    assert page.index('합성 요약: 목적과 확인 사항') < page.index('id="documentSource"')


def test_summary_prompts_require_specific_grounded_information():
    from zzaimy.app.pipeline import DocumentProcessor, _GRANT_PROMPT
    for prompt in (_GRANT_PROMPT, DocumentProcessor._ANALYZE_PROMPT, DocumentProcessor._SUMMARY_PROMPT):
        assert '계획 목표와 완료 실적을 구별' in prompt
        assert '단위, 적용 연도/대상, 조건' in prompt
        assert '제공 범위에서 확인되지 않음' in prompt
        assert '제공되지 않은 페이지 번호나 출처를 만들지 않는다' in prompt
        assert 'test evidence' in prompt.format(text='test evidence')


def test_memo_preserves_saved_reviews_and_admission_decisions(workspace):
    client, db = workspace
    db.add_review(1, '기존 근거 메모 보존')
    page = client.get('/doc/1').text
    assert db.get_reviews(1)[0]['opinion'] == '기존 근거 메모 보존'
    assert 'action="/doc/1/review"' not in page
    assert 'id="reviewOpinion"' not in page
    for kind in ('recruit', 'admission'):
        did = db.add_document(filename='합성.txt', stored_path='absent', doc_type=kind)
        db.update_document(did, status='reviewed')
        assert f'action="/doc/{did}/decision"' in client.get(f'/doc/{did}').text


def test_processing_document_only_offers_original_export(workspace):
    client, db = workspace
    db.update_document(1, status='processing', ai_review=None)
    page = client.get('/doc/1').text
    assert 'data-poll="true"' in page
    assert '/doc/1/original' in page
    assert '/doc/1/export.docx' not in page
    assert '/doc/1/decision' not in page
    assert 'id="documentWidthToggle"' not in page


def test_library_lists_all_registered_types_without_search(workspace):
    client, db = workspace
    criteria = db.add_document(filename='library-criteria.txt', stored_path='absent', doc_type='regulation')
    extract = db.add_document(filename='library-extract.txt', stored_path='absent', doc_type='ocr')
    page = client.get('/?type=all').text
    for doc_id in (1, criteria, extract):
        assert f'href="/doc/{doc_id}"' in page
    filtered = client.get('/?type=all&use=criteria').text        # 기준 칩(ADR-0062)
    assert f'href="/doc/{criteria}"' in filtered
    assert f'href="/doc/{extract}"' not in filtered
    assert 'name="group"' not in filtered and 'name="use" value="criteria"' in filtered


def test_office_preview_requires_generated_pdf(workspace, tmp_path, monkeypatch):
    from zzaimy.app import office_pdf
    client, db = workspace
    source = tmp_path / 'sheet.xlsx'
    source.write_bytes(b'synthetic')
    doc_id = db.add_document(filename='sheet.xlsx', stored_path=str(source), doc_type='grant')
    db.update_document(doc_id, status='reviewed')
    monkeypatch.setattr(office_pdf, 'soffice', lambda: '/usr/bin/soffice')
    target = office_pdf.view_path({'stored_path': str(source)})
    for content in (None, b'', b'%PDF-1.4'):
        if content is not None:
            target.write_bytes(content)
        page = client.get(f'/doc/{doc_id}').text
        assert ('id="docPdf"' in page) == bool(content)
        if not content:
            assert 'PDF 미리보기가 준비되지 않았습니다' in page
            assert f'href="/doc/{doc_id}/view"' in page


def test_empty_regulation_summary_can_be_requested(workspace):
    client, db = workspace
    doc_id = db.add_document(filename='합성기준.txt', stored_path='absent-synthetic.txt',
                             doc_type='regulation')
    db.update_document(doc_id, status='reviewed', ai_review=None, coverage=None)
    page = client.get(f'/doc/{doc_id}').text
    assert f'action="/doc/{doc_id}/analyze"' in page
    assert 'id="documentFeedback"' not in page
    assert 'id="documentWidthToggle"' not in page


def test_draft_generation_exposes_status_poll_without_inline_reload(workspace):
    client, db = workspace
    db.update_document(1, coverage='초안 작성 중입니다')
    page = client.get('/doc/1').text
    assert 'data-poll="true"' in page
    assert 'id="documentUpdate"' in page
    assert 'action="/doc/1/draft"' not in page
    assert '/static/document-workspace.js' in page


def test_side_by_side_toggle_only_with_original_preview(workspace, tmp_path):
    client, db = workspace
    pdf = tmp_path / '원본.pdf'
    pdf.write_bytes(b'%PDF-1.4 synthetic')
    doc_id = db.add_document(filename='원본.pdf', stored_path=str(pdf), doc_type='grant')
    db.update_document(doc_id, status='reviewed')
    page = client.get(f'/doc/{doc_id}').text
    assert 'id="documentWidthToggle"' in page
    assert 'aria-controls="documentSource documentWork"' in page
    assert 'hidden>나란히 보기</button>' in page
    assert '원본 미리보기가 없어' not in page


def _attached(db, owner):
    """프로젝트 대화에 첨부해 들어온 문서 — 문서 장부(project_id)와 파일 장부(session_id)만 잇는다."""
    pid = db.create_project('grant', '첨부 출처 프로젝트', owner=owner)
    sid = db.create_chat_session('첨부한 대화', project_id=pid, owner=owner)
    did = db.add_document(filename='첨부.txt', stored_path='absent', doc_type='grant', project_id=pid, owner=owner)
    db.add_file('attachment', f'/tmp/att-{did}.txt', name='첨부.txt', doc_id=did, session_id=sid)
    return pid, sid, did


def test_manage_modal_shows_where_attachment_came_from_and_autosaves(tmp_path):
    from tests.test_accounts import _app, _login
    from zzaimy.app import library_folders as lf
    app = _app(tmp_path)
    c = TestClient(app)
    assert _login(c, 'zzdev', 'devpass')
    db = app.state.db
    pid, sid, did = _attached(db, 'zzdev')
    c.post('/library/folders', data={'name': '사업 서류', 'dept': '공통'})
    page = c.get(f'/doc/{did}').text
    modal = page[page.index('id="documentManageModal"'):page.index('id="receiptEditModal"')]
    assert 'data-doc-origin' in modal
    assert f'href="/project/{pid}"' in modal and '첨부 출처 프로젝트' in modal
    assert '<option value="">첨부 출처 프로젝트 프로젝트 첨부</option>' in modal      # 폴더가 비면 들어온 곳을 보인다
    assert f'href="/chat/{sid}"' in modal and '첨부한 대화' in modal
    # 따로 누르던 「담기」「바꾸기」 대신 고르면 바로 저장
    assert '>담기<' not in modal and '>바꾸기<' not in modal and modal.count('data-autosave') >= 2
    assert '—' not in modal
    # 관리자에게는 점검 도구가 남는다
    assert '반입 결과 보기' in modal and '접수번호 수정' in modal and 'data-confirm=' in modal
    key = next(f['key'] for f in lf.folders(db, tmp_path) if f['name'] == '사업 서류')
    r = c.post(f'/doc/{did}/folder', data={'folder': key}, headers={'Accept': 'application/json'})
    assert r.status_code == 200 and r.json() == {'ok': True, 'folder': key, 'dept': '공통'}
    r = c.post(f'/doc/{did}/scope', data={'dept': '공통'}, headers={'Accept': 'application/json'})
    assert r.json() == {'ok': True, 'dept': '공통'}
    assert c.post(f'/doc/{did}/folder', data={'folder': 'f:999'}, headers={'Accept': 'application/json'}).status_code == 400
    # 폼 제출(자바스크립트 없음)은 예전처럼 문서 화면으로 돌아간다
    assert c.post(f'/doc/{did}/folder', data={'folder': ''}, follow_redirects=False).status_code == 303


def test_manage_modal_hides_dev_tools_and_other_peoples_chat_for_staff(tmp_path):
    from tests.test_accounts import _app, _login
    app = _app(tmp_path)
    c = TestClient(app)
    assert _login(c, 'zzaimy', 'boot-pass-1')
    db = app.state.db
    _, _, mine = _attached(db, 'zzaimy')
    db.update_document(mine, masked_text='본문', status='reviewed')
    page = c.get(f'/doc/{mine}').text
    modal = page[page.index('id="documentManageModal"'):]
    modal = modal[:modal.index('<script>')]
    assert '사업 정보 다시 찾기' not in modal and '반입 결과 보기' not in modal and '/dev/archive/doc/' not in modal
    assert '첨부한 대화' in modal                                   # 자기 대화의 첨부는 출처가 보인다
    sid = db.create_chat_session('남의 비공개 대화', owner='other')
    other = db.add_document(filename='남.txt', stored_path='absent', doc_type='grant', owner='zzaimy')
    db.add_file('attachment', f'/tmp/att-{other}.txt', name='남.txt', doc_id=other, session_id=sid)
    page = c.get(f'/doc/{other}').text
    assert '남의 비공개 대화' not in page and f'href="/chat/{sid}"' not in page
