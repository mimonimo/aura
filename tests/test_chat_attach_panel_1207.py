"""12-07 채팅 화면 — 첨부 카드는 옆 창에서 열고, 「이 대화에 맞는 기준」 은 주제 낱말이 맞을 때만."""

import re
from pathlib import Path

from fastapi.testclient import TestClient

from tests.test_app import FakeDrafter, FakeProcessor, FakeResponder
from zzaimy.app import criteria_match as cm
from zzaimy.app.main import create_app

STATIC = Path(__file__).resolve().parents[1] / "src/zzaimy/app/static"


def _app(tmp_path):
    return create_app(db_path=tmp_path / "t.db", inbox_dir=tmp_path / "inbox",
                      processor=FakeProcessor(), drafter=FakeDrafter(), responder=FakeResponder())


# ---- 첨부 카드: 옆 창 ----

def test_attach_card_carries_doc_id_and_format_for_side_panel(tmp_path):
    f = _app(tmp_path).state.attach_view
    out = str(f("[첨부#7] 2조-캡스톤디자인_운영계획서_완.hwp\n[첨부#8] 발표.pdf\n질문"))
    assert 'href="/doc/7"' in out and 'data-attach-doc="7"' in out and 'data-format="hwp"' in out   # href 는 새 탭 열기용으로 남긴다
    assert 'data-attach-doc="8"' in out and 'data-format="pdf"' in out
    assert '<div class="chat-attach-row is-multi">' in out                                        # 여럿이면 말풍선 폭 격자
    one = str(f("[첨부#9] 계획서.hwpx\n질문"))
    assert '<div class="chat-attach-row">' in one and "is-multi" not in one


def test_attach_card_click_opens_side_panel_not_new_page():
    js = (STATIC / "chat-documents.js").read_text(encoding="utf-8")
    handler = js.split("a.chat-attach[data-attach-doc]", 1)[1].split("});", 1)[0]
    # 가운데 클릭·cmd/ctrl·shift 클릭은 브라우저대로(새 탭) — 손대지 않는다
    assert "event.button!==0" in handler and "event.metaKey" in handler and "event.ctrlKey" in handler
    assert "event.preventDefault()" in handler and "openPlatformDoc(" in handler
    # 문서 목록 카드와 같은 길(새 창을 따로 만들지 않는다)
    assert js.count("openPlatformDoc(") >= 3 and "async function openPlatformDoc" in js
    body = js.split("async function openPlatformDoc", 1)[1].split("\n }\n", 1)[0]
    assert "hwpx?" in body and "showViewer(" in body          # 한글은 우리 원본 미리보기(PDF)
    assert "catch(_){if(stillHere())ownView();}" in body       # PDF 등 구글 열람본을 못 열면 우리 원본 보기로


def test_attach_cards_flow_by_content_css():
    """카드는 이름 길이대로 감싸 흐르고 줄마다 남는 폭을 나눠 채운다 — 고정 칸 수·고정 폭 격자가 아니다(12-07 「반응형」)."""
    css = (STATIC / "chat-workspace.css").read_text(encoding="utf-8")
    card = re.search(r"\.msg \.chat-attach \{[^}]*\}", css).group(0)
    assert "width:auto" in card and "224px" not in card
    assert ".msg .chat-attach-row { display:flex; flex-wrap:wrap;" in css
    assert ".msg .chat-attach-row.is-multi > .chat-attach { flex:1 1 auto; max-width:100%; }" in css
    assert "chat-attach-row.is-multi { display:grid" not in css


# ---- 적용 기준 추천 ----

_REGS = [
    "영남이공대학교 학과(계열) 폐지 규정 · 2012년 2월 23일",
    "4-39 영남이공대학교 학과(계열)정원조정 규정",
    "영남이공대학교 학과(계열)평가위원회 규정 · 2012년 2월 23일",
    "RISE 2-3) 특성화고 연계 및 졸업자 지원 운영 지침(안)",
    "자료 Ⅱ 2.4. [과제 4] 특성화학과 학생 모집·충원 및 학습지속 지원체계",
    "영남이공대학교 전공 창업·창작동아리 운영 지침 · 2012년 5월 23일",
    "영남이공대학교 캡스톤디자인 교과목 운영 지침 · 2018년 09월 06일",
    "영남이공대학교 현장실습 운영 규정",
    "영남이공대학교 교원 임용 규정",
    "영남이공대학교 등록금 규정",
    "영남이공대학교 장학금 지급 규정",
    "영남이공대학교 학칙 시행세칙",
    # 「규정」·「지침」·「운영」 이 흔한 낱말이 되도록 실제 기준 목록처럼 여러 건(운영 목록은 354건)
    "영남이공대학교 도서관 운영 지침",
    "영남이공대학교 기숙사 운영 지침",
    "영남이공대학교 연구윤리 지침",
    "영남이공대학교 시설물 관리 지침",
    "영남이공대학교 학위수여 규정",
    "영남이공대학교 위원회 운영 규정",
]
_DOCS = [{"id": i + 1, "filename": n} for i, n in enumerate(_REGS)]
_CAPSTONE_CHAT = ("2026 캡스톤디자인 결과보고서를 써 주세요. 참여학생 학번·성명, 소속 학과(계열), 사이버보안전공, "
                  "RISE 과제와 연계한 운영 성과, 작품 설계내용과 향후 계획을 넣어 주세요.")


def test_one_shared_common_word_is_not_a_match():
    """학과·계열·운영·학생·RISE 같은 낱말이 겹친다고 그 문서의 주제(폐지·정원조정·특성화고…)가 대화에 있는 것은 아니다."""
    names = [d["filename"] for _, _, d in cm.match(_CAPSTONE_CHAT, _DOCS)]
    assert names == ["영남이공대학교 캡스톤디자인 교과목 운영 지침 · 2018년 09월 06일"]


def test_no_match_gives_empty_list():
    assert cm.match("회의실 예약 방법 알려 줘", _DOCS) == []
    assert cm.match("학과 계열 학생 운영 영남이공대학교 규정 지침", _DOCS) == []   # 흔한 낱말만으로는 0개


def test_particles_and_focus_rank():
    hits = cm.match("현장실습의 학점 인정과 장학금을 묻습니다", _DOCS, focus="현장실습 결과보고서")
    names = [d["filename"] for _, _, d in hits]
    assert names[0] == "영남이공대학교 현장실습 운영 규정"          # 대화 제목의 낱말과 맞은 문서가 먼저
    assert "영남이공대학교 장학금 지급 규정" in names                  # 「장학금을」 → 장학금


def test_chat_page_recommends_only_topic_matches(tmp_path):
    app = _app(tmp_path)
    db = app.state.db
    ids = {}
    for n in _REGS:
        i = db.add_document(n, "x", doc_type="regulation")
        db.update_document(i, status="reviewed")
        ids[n] = i
    sid = db.create_chat_session("2026 캡스톤디자인 결과보고서 작성")
    db.add_chat(sid, "user", _CAPSTONE_CHAT)
    page = TestClient(app).get(f"/chat/{sid}").text
    rec = re.search(r"var RECOMMENDED = (\[[^\]]*\]);", page).group(1)
    assert rec == f"[{ids['영남이공대학교 캡스톤디자인 교과목 운영 지침 · 2018년 09월 06일']}]"
    assert "답변 때 함께 따져 볼 규정·지침" in page and "—" not in page.split("적용 기준", 1)[1].split("</div>", 2)[0]
