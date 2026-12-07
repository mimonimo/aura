"""12-07 좁은 채팅 칸 — 반영 카드 표·바꾼 글, 답 본문 표, 입력창 도구줄 한 줄."""

import re
from pathlib import Path

import jinja2

from tests.test_app import FakeDrafter, FakeProcessor
from zzaimy.app import chat_preview as cp
from zzaimy.app.main import create_app

ROOT = Path(__file__).resolve().parents[1] / "src/zzaimy/app"
CSS = (ROOT / "static/chat-workspace.css").read_text(encoding="utf-8")


def test_each_replaced_text_keeps_its_own_preview():
    """같은 이름(「바꾼 글」)이라고 앞에 지운 줄이 뒤에 지운 「>」 한 글자에 덮이지 않는다(대화 947)."""
    steps = [
        {"action": "hwp_replace", "args": {"items": [{"find": "<표 2> 참여학생 인적사항", "replace": ""},
                                                     {"find": "※ 반드시 작품 완성 사진 첨부", "replace": ""}]}, "observation": "2곳을 바꿨다."},
        {"action": "hwp_replace", "args": {"find": ">", "replace": ""}, "observation": "「>」 → 「」 1곳을 바꿨다."},
        {"action": "hwp_replace", "args": {"find": ">", "replace": ""}, "observation": "「>」 → 「」 1곳을 바꿨다."},
    ]
    befores = [x["preview"]["before"] for x in cp.from_steps(steps)]
    assert befores == ["<표 2> 참여학생 인적사항", "※ 반드시 작품 완성 사진 첨부", ">"]   # 같은 글을 두 번 바꾼 것은 하나


def test_short_table_cells_do_not_wrap(tmp_path):
    app = create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "in", processor=FakeProcessor(), drafter=FakeDrafter())
    md = app.state.templates.env.filters["md_view"]
    out = str(md("| 학번 | 업무수행명 |\n|---|---|\n| 2437030 | 프로젝트 총괄 플랫폼 구축과 문서 데이터화 전체 관리 |\n"))
    assert '<td class="nw">2437030</td>' in out and '<th class="nw">학번</th>' in out
    assert "<td>프로젝트 총괄 플랫폼 구축과 문서 데이터화 전체 관리</td>" in out          # 긴 칸은 낱말 단위로 접힌다


def test_preview_table_marks_short_cells():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / "templates")), autoescape=True)
    m = env.get_template("_chat_card.html").module
    pv = cp.norm_preview({"type": "table", "rows": [["사이버보안전공", "프로젝트 총괄 플랫폼 구축과 문서 데이터화 관리"]]})
    out = str(m.done_list([{"what": "표7 칸", "preview": pv}]))
    assert 'class="al-왼쪽 nw">사이버보안전공<' in out and 'class="al-왼쪽">프로젝트 총괄' in out


def test_table_css_wraps_by_word_and_scrolls():
    cell = re.search(r"#chatScroll \.pv-table th, #chatScroll \.pv-table td \{[^}]*\}", CSS).group(0)
    assert "word-break:keep-all" in cell and "overflow-wrap:normal" in cell and "anywhere" not in cell
    assert "#chatScroll .msg.assistant :is(td, th) { word-break:keep-all; overflow-wrap:normal;" in CSS
    assert ":is(td, th).nw, #chatScroll .pv-table :is(td, th).nw { white-space:nowrap;" in CSS
    assert "#chatScroll .pv-table-wrap { overflow-x:auto; }" in CSS
    # 상자는 내용 폭대로 감싸 흐르고(고정 칸 수·고정 폭 없음) 표 상자는 앞에·더 넓게, 나란히 둘 폭이 안 되면 위아래
    assert "#chatScroll .cc-done-list { display:flex; flex-wrap:wrap;" in CSS
    item = re.search(r"#chatScroll \.cc-done-item \{[^}]*\}", CSS).group(0)
    assert "flex:1 1 auto" in item and "min-width:min(100%, 14em)" in item
    assert "#chatScroll .cc-done-item:has(.pv-table-wrap) { order:-1; flex-grow:3; }" in CSS
    assert "grid-template-columns" not in CSS.split("/* 반영 미리 보기", 1)[1].split("/* 미리 보기(pv)", 1)[0]


def test_composer_tools_stay_on_one_line():
    assert "body #chatForm .chat-answer-mode { position:static; display:flex; flex:1 1 auto; flex-wrap:nowrap;" in CSS
    narrow = CSS.split("@container (max-width:620px) {", 1)[1].split("\n}", 1)[0]
    assert ".chat-chip-key { display:none; }" in narrow                       # 「RAG 범위:」 → 아이콘+「프로젝트」
    assert ".chat-effort-btn .chat-chip-val { position:absolute;" in narrow   # 「빠르게」 → 아이콘만(화면 읽기엔 남김)
    assert "@container (max-width:440px)" in CSS and "body #sendBtn { display:inline-flex; align-items:center; justify-content:center; width:32px; margin-left:auto;" in CSS
    html = (ROOT / "templates/chat_workspace.html").read_text(encoding="utf-8")
    assert 'title="답변 깊이: {% for lv, nm, hint in am.effort_levels if lv == eff %}{{ nm }}{% endfor %}"' in html
    assert 'document.getElementById("effortBtn").title = "답변 깊이: "' in html
