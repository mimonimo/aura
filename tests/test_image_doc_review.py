"""그림 문서 검토·그래프(12-06) — 그림 원본은 형식 점검 대신 그림 설명으로 검토하고, 판독 글의 HTML 표 태그는 표로 풀며,
그래프는 그림 속 칸 제목들을 절로 잇는다. 운영 DB·설정은 쓰지 않는다(가짜 객체·tmp 파일)."""

import json
from types import SimpleNamespace

from zzaimy.app.pipeline import DocumentProcessor, _split_chunks, doc_is_image, pick_review_prompt
from zzaimy.doc_formats import is_image_doc, is_image_source
from zzaimy.graph import sections
from zzaimy.ingest.parsers.html_table import TABLE_TAG, flatten_html_tables, parse_html_table

# 판독 모델이 도식(칸 셋, 칸 안 순환 표)을 옮긴 꼴 — 표를 글 뒤에 이어 쓰고, 칸 안에 표를 또 넣고, 표 밖에 <tr> 조각을 남긴다
FIGURE_MD = """## 추진전략 도식
비전 문구 <table><tr><td>추진체계·운영주체별 역할
- 총괄 추진단
- 학과 운영위원회</td><td>실행·관리 프로세스
<table><tr><td>Plan</td><td>Do</td></tr><tr><td>Check</td><td>Act</td></tr></table></td></tr>
<tr><th colspan="2px">성과기반 관리 및 환류</th></tr></table> 끝 문구
<tr><td>표 밖 행</td><td>값</td></tr>
"""


# ---- 그림 판별 ----------------------------------------------------------------------

def test_is_image_source_uses_extension_mime_and_magic(tmp_path):
    assert is_image_source("a/b/도식.PNG")
    assert is_image_source("", mime="image/jpeg")
    assert not is_image_source("계획서.hwpx", "x.pdf")
    noext = tmp_path / "upload"
    noext.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 16)
    assert is_image_source("제목만 남은 이름", path=noext)
    pdf = tmp_path / "doc"
    pdf.write_bytes(b"%PDF-1.7\n")
    assert not is_image_source("제목", path=pdf)


def test_is_image_doc_sees_original_name_and_kind():
    # 문서함 이름이 본문 제목으로 바뀌어도 올린 이름·저장 경로로 안다
    assert is_image_doc({"filename": "추진전략", "identity": json.dumps({"original_filename": "그림 1.jpg"})}, sniff=False)
    assert is_image_doc({"filename": "추진전략", "stored_path": "/x/y/z.webp"}, sniff=False)
    assert is_image_doc({"filename": "배치도", "kind": "drawing", "stored_path": "/x/a.pdf"}, sniff=False)
    assert not is_image_doc({"filename": "사업계획서", "stored_path": "/x/a.hwpx", "identity": "{}"}, sniff=False)
    assert not is_image_doc({"filename": "결과 보고 2024.12", "stored_path": "dgx://a/b.pdf"})
    assert doc_is_image({"filename": "x"}, "/tmp/upload.jpeg")


# ---- 검토 프롬프트 ---------------------------------------------------------------------

def test_image_prompt_replaces_format_check():
    img = pick_review_prompt("auto", image=True)
    assert "형식 점검:" not in img and "그림 갈래" in img and "칸별 내용" in img and "{text}" in img
    assert "형식 점검:" in pick_review_prompt("auto")
    # 채용·입학 서류는 사진으로 내도 제출 서류다 — 그 갈래 프롬프트 그대로
    assert pick_review_prompt("recruit", image=True) == pick_review_prompt("recruit")


class _FakeClient:
    sent: list = []

    def __init__(self, role=None):
        self.model = "m"
        self._extra = {}
        self.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=self._create)))

    def _create(self, **kw):
        _FakeClient.sent.append(kw["messages"][0]["content"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="그림 갈래: 순환도"),
                                                        finish_reason="stop")])


def test_review_uses_image_prompt_and_flattens_tags(monkeypatch):
    import zzaimy.generate.client as client_mod

    monkeypatch.setattr(client_mod, "VllmClient", _FakeClient)
    _FakeClient.sent = []
    proc = DocumentProcessor.__new__(DocumentProcessor)
    out = proc._review_with_retry(1, "도식\n<table><tr><td>계획</td><td>실행</td></tr></table>", "auto", image=True)
    assert out == "그림 갈래: 순환도"
    sent = _FakeClient.sent[-1]
    assert "그림 갈래" in sent and "형식 점검:" not in sent
    assert "계획 | 실행" in sent and not TABLE_TAG.search(sent.split("판독 글:", 1)[1])


class _FakeDb:
    def __init__(self, doc):
        self.doc, self.updated = doc, {}

    def get_document(self, _id):
        return self.doc

    def get_reviews(self, _id):
        return []

    def get_setting(self, _k):
        return ""

    def update_document(self, _id, **kw):
        self.updated.update(kw)


def test_reprocess_reviews_image_doc_as_figure(monkeypatch):
    """재검토도 원본이 그림이면 그림 설명으로 — 이름이 본문 제목으로 바뀌어도 올린 이름으로 안다."""
    got = {}
    proc = DocumentProcessor.__new__(DocumentProcessor)
    def fake_review(text, doc_type, image=False):
        got["image"] = image
        return "의견"

    monkeypatch.setattr(proc, "_review", fake_review, raising=False)
    img = _FakeDb({"id": 1, "masked_text": "도식 글", "filename": "추진전략",
                   "identity": json.dumps({"original_filename": "도식.png"}), "stored_path": "dgx://a/도식.png"})
    proc.reprocess(img, 1)
    assert got["image"] is True and img.updated["ai_review"] == "의견"
    got.clear()
    plan = _FakeDb({"id": 2, "masked_text": "계획 글", "filename": "계획서", "stored_path": "dgx://a/계획서.hwpx"})
    proc.reprocess(plan, 2)
    assert got["image"] is False


# ---- HTML 표 태그 ---------------------------------------------------------------------

def test_nested_table_and_br_and_bad_span():
    html = ("<table><tr><td>칸 제목<br>- 항목</td><td><table><tr><td>A</td><td>B</td></tr></table></td></tr>"
            "<tr><th colspan='2px'>머리</th></tr></table>")
    t = parse_html_table(html, page_no=1)
    by = {(c.row, c.col): c for c in t.cells}
    assert by[(0, 0)].text == "칸 제목\n- 항목"
    assert by[(0, 1)].text == "A / B"                    # 칸 안 표는 칸 글로 — 따로 칸·행을 만들지 않는다
    assert by[(1, 0)].col_span == 2 and by[(1, 0)].is_header
    assert t.n_rows == 2 and t.n_cols == 2


def test_orphan_rows_parse_without_table_tag():
    t = parse_html_table("<td>a</td><td>b</td>", page_no=1)
    assert [(c.row, c.col, c.text) for c in t.cells] == [(0, 0, "a"), (0, 1, "b")]


def test_flatten_html_tables_rows_and_leftovers():
    assert flatten_html_tables("태그 없는 글 a | b") == "태그 없는 글 a | b"
    out = flatten_html_tables("앞 <table><tr><td>가</td><td>나</td></tr></table> 뒤 </td></tr>")
    assert "가 | 나" in out and "앞" in out and "뒤" in out and not TABLE_TAG.search(out)


def test_md_chunks_turn_inline_nested_and_orphan_tables_into_tables():
    chunks = DocumentProcessor._md_to_chunks(FIGURE_MD, lambda s: s)
    kinds = [c["kind"] for c in chunks]
    assert kinds.count("table") == 2 and "heading" in kinds
    for c in chunks:
        if c["kind"] != "table":
            assert not TABLE_TAG.search(c["content"]), c
    big = json.loads(next(c for c in chunks if c["kind"] == "table")["content"])
    texts = [x[5] for x in big["cells"]]
    assert "추진체계·운영주체별 역할\n- 총괄 추진단\n- 학과 운영위원회" in texts
    assert any("Plan / Do" in x for x in texts)
    body = DocumentProcessor._md_to_text(FIGURE_MD)
    assert not TABLE_TAG.search(body) and "비전 문구" in body and "끝 문구" in body and "표 밖 행 | 값" in body


def test_split_chunks_flattens_leftover_html():
    text = "본문 첫 문단입니다. 길이를 맞추기 위한 문장을 조금 더 붙입니다.\n\n" \
           "<table><tr><td>항목 하나</td><td>값 하나</td></tr><tr><td>항목 둘</td><td>값 둘</td></tr>" \
           "<tr><td>항목 셋</td><td>값 셋</td></tr><tr><td>항목 넷</td><td>값 넷</td></tr></table>"
    chunks = _split_chunks(text)
    assert all(not TABLE_TAG.search(c["content"]) for c in chunks)
    assert any(c["kind"] == "table" and "항목 하나 | 값 하나" in c["content"] for c in chunks)


def test_hwpx_style_tables_unchanged():
    # MinerU·한글 쪽 홑 표는 예전과 같은 격자
    html = "<table><tr><th>사업명</th><th>연도</th></tr><tr><td rowspan='2'>가</td><td>2023</td></tr><tr><td>2024</td></tr></table>"
    t = parse_html_table(html, page_no=3)
    assert t.n_rows == 3 and t.n_cols == 2
    assert [(c.row, c.col) for c in t.cells if c.text == "2024"] == [(2, 1)]


def test_bold_line_after_table_is_not_a_note():
    chunks = DocumentProcessor._md_to_chunks("<table><tr><td>a</td></tr></table>\n**굵은 칸 제목**\n- 항목", lambda s: s)
    assert chunks[-1]["kind"] == "text" and chunks[-1]["content"].startswith("**굵은 칸 제목**")
    assert "note" not in json.loads(chunks[0]["content"])


# ---- 그래프 절 ----------------------------------------------------------------------

def _seq(chunks):
    return [dict(c, seq=i + 1) for i, c in enumerate(chunks)]


def test_figure_sections_from_box_titles():
    chunks = _seq(DocumentProcessor._md_to_chunks(FIGURE_MD + "**지역 연계 확산**\n- 협력\n", lambda s: s))
    assert [s.title for s in sections.build(chunks)] == ["추진전략 도식"]        # 그림 표시 없이는 예전과 같다
    tree = sections.build(chunks, figure=True)
    titles = [s.title for s in tree]
    assert titles[0] == "추진전략 도식"
    for want in ("추진체계·운영주체별 역할", "실행·관리 프로세스", "성과기반 관리 및 환류", "지역 연계 확산"):
        assert want in titles
    assert all(s.parent == "1" for s in tree[1:]) and len({s.path for s in tree}) == len(tree)
    owned = [q for s in tree for q in s.chunks]
    assert len(owned) == len(set(owned))                 # 조각은 한 절에만


def test_figure_sections_from_old_text_chunks_with_tags():
    # 예전에 저장된 판독 글(표가 태그째 글 조각) — 다시 반입하지 않아도 그래프가 칸 제목을 찾는다
    chunks = [{"seq": 1, "kind": "heading", "content": "추진전략 도식"},
              {"seq": 2, "kind": "text", "content": "<table><tr><td>운영 체계\n- 가</td><td>성과 관리\n- 나</td></tr></table>"}]
    assert [s.title for s in sections.build(chunks, figure=True)] == ["추진전략 도식", "운영 체계", "성과 관리"]


def test_figure_flag_keeps_outline_when_document_photo_has_numbered_headings():
    chunks = [{"seq": 1, "kind": "heading", "content": "Ⅰ. 사업 개요"}, {"seq": 2, "kind": "text", "content": "글"},
              {"seq": 3, "kind": "heading", "content": "Ⅱ. 추진 계획"}, {"seq": 4, "kind": "text", "content": "**칸**\n- 항목"}]
    assert [s.title for s in sections.build(chunks, figure=True)] == ["Ⅰ. 사업 개요", "Ⅱ. 추진 계획"]


def test_far_apart_stray_tags_do_not_swallow_body_text():
    body = "가" * 400
    out = flatten_html_tables(f"<td>칸</td> {body} </td>")
    assert body in out and not TABLE_TAG.search(out)
