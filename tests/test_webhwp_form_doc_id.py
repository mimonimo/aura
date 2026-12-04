"""hwp_start 의 form 을 대화 문서 id 로 맞추기 — 다시 올린 첨부는 이어진 기존 문서로, 제목은 하나로 맞으면 그 문서로(12-04 C 39차)."""
from types import SimpleNamespace

from zzaimy.app import webhwp_agent as wa


def _hw(docs, extra):
    hw = wa.HwpTools.__new__(wa.HwpTools)
    hw.project_docs = lambda: docs
    hw.db = SimpleNamespace(get_document=lambda n: extra.get(n))
    return hw


def test_reuploaded_attachment_maps_to_linked_doc_and_title_resolves():
    docs = [{"id": 53698, "filename": "보고서양식_시험.hwpx"}, {"id": 53699, "filename": "참가메모_시험.docx"}]
    extra = {54161: {"id": 54161, "status": "failed", "version_of": "53698"},
             54170: {"id": 54170, "status": "failed", "error": "같은 내용의 문서가 이미 있습니다 — #53699 참가메모 시험"},
             54999: {"id": 54999, "status": "done"}}
    hw = _hw(docs, extra)
    assert hw._form_doc_id("doc:54161") == "doc:53698"
    assert hw._form_doc_id("doc:54170") == "doc:53699"
    assert hw._form_doc_id("doc:54999") == "doc:54999"            # 이어진 문서가 없으면 그대로(관문이 막는다)
    assert hw._form_doc_id("보고서양식 시험") == "doc:53698"
    assert hw._form_doc_id("보고서양식_시험.hwpx") == "doc:53698"
    assert hw._form_doc_id("tpl:12") == "tpl:12"
    assert hw._form_doc_id("없는 양식") == "없는 양식"


def test_missing_section_note_points_cell_address_to_set_cells():
    note = wa.missing_section_note("표2:4,1", [])
    assert "set_cells" in note and "start: [4, 1]" in note and "table: 2" in note
    assert "절 필드: 1. 개요" in wa.missing_section_note("2. 없는 절", ["1. 개요"])


def test_request_gate_keeps_existing_work_doc_on_edit_requests(monkeypatch):
    """글이 든 작업본이 있고 담당자가 새 문서·양식을 말하지 않았으면 새 작업본을 만들지 않는다(12-04 G 44차)."""
    hw = wa.HwpTools.__new__(wa.HwpTools)
    hw.db = None
    hw.fid = lambda: 14556
    hw._empty_doc = lambda fid: False
    monkeypatch.setattr(wa.webhwp, "get", lambda db, fid: {"id": fid, "name": "2026학년도 보고서 (54).hwpx"})
    hw.request = "날짜별 활동을 표로 정리해서 넣어 줘. 합계 행도."
    g = hw.edit_request_gate()
    assert g and "새 작업본을 만들지 않았다" in g and "#14556" in g
    for req in ("다른 양식으로 새 문서 만들어 줘", "첨부한 양식에 참가 메모로 보고서 써 줘", "처음부터 다시 써 줘", "회의록도 써 줘"):
        hw.request = req
        g2 = hw.edit_request_gate()
        assert not (g2 and "새 작업본을 만들지 않았다" in g2), req
