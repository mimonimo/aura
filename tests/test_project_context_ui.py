from tests.test_dev_pages import client


def test_project_context_and_unified_intake(client):
    client.post('/projects', data={'sector': 'grant', 'name': '화면 검수'})
    client.post('/project/1/notes', data={'content': '첫 줄\n두 번째 줄'})
    page = client.get('/project/1?bundle=2+3').text
    assert 'class="pn-add" id="noteForm" hidden' in page and 'aria-label="원칙 추가"' in page   # 작성 원칙은 대화에서 저장, 손 입력은 「직접 추가」 를 누를 때만
    assert 'id="noteOpen"' in page and '직접 추가' in page
    assert '첫 줄\n두 번째 줄' in page
    assert page.index('id="projectDocuments"') < page.index('id="projectContext"') < page.index('id="noteInput"')
    assert 'id="intakeFile" multiple' in page
    assert 'id="bundleForm"' not in page
    assert '묶음 접수' not in page
    assert '그래프에서 보기' not in page
    assert '한글 문서 연결' not in page
    assert 'id="hwpTargetModal"' not in page
    assert '기준 문서 2건, 첨부 문서 3건' in page
    assert 'id="paneCriteria"' in page                  # 기준 문서는 프로젝트 문서의 기준 묶음이 맡는다
    assert 'id="intakeConfirm"' in page                 # 고른 파일은 줄마다 확인한 뒤 올린다
    assert 'id="noteSave" disabled' in page             # 빈 원칙은 저장하지 않는다
    assert 'data-doc-group="attached"' in page and 'data-doc-group="reference"' in page and 'data-doc-group="rules"' in page
    assert 'class="project-overview-grid"' in page
    assert 'id="projectTabDocs"' not in page
    assert page.count('name="question"') >= 1


def test_linked_criteria_has_readable_title_and_separate_actions(client):
    client.post('/projects', data={'sector': 'grant', 'name': '기준 검수'})
    client.post('/criteria/upload', data={'sector': 'grant'},
                files={'file': ('긴 사업 공고문.pdf', b'%PDF', 'application/pdf')})
    client.post('/project/1/criteria', data={'criteria': ['1']})
    page = client.get('/project/1').text
    rules = page.split('id="paneCriteria"')[1].split('</section>')[0]
    assert 'href="/doc/1"' in rules and 'class="project-criterion-open' not in page   # 제목 링크 하나로 문서를 연다
    assert '기준에서 빼기' in rules and '원본 문서는 유지됩니다.' in rules
    assert 'class="criteria-picker-item"' in page
    assert 'class="criteria-picker-name"' in page
    assert 'id="criteriaEmpty"' in page


def test_criteria_picker_uses_saved_classification_and_retains_hidden_selection(client):
    client.post('/projects', data={'sector': 'grant', 'name': '분류 검수'})
    db = client.app.state.db
    ids = []
    for kind in ('announcement', 'criteria', None, 'unknown-kind'):
        ident = db.add_document('같은 문서 이름.pdf', '/tmp/fixture.pdf', doc_type='regulation')
        db.update_document(ident, status='reviewed')
        db.set_document_sector(ident, 'grant')
        db.set_document_kind(ident, kind)
        ids.append(ident)
    client.post('/project/1/criteria', data={'criteria': [str(ids[0]), str(ids[2])]})
    page = client.get('/project/1').text
    assert 'data-criteria-kind="announcement"' in page
    assert 'data-criteria-kind="criteria"' in page
    assert 'data-criteria-kind="" aria-pressed="false">분류 전 <span>2</span>' in page
    assert '심사·평가 기준' in page
    assert 'id="criteriaSelectedOnly"' in page
    assert '제목·접수번호 검색' in page
    assert set(db.get_project_criteria_ids(1)) == {ids[0], ids[2]}
