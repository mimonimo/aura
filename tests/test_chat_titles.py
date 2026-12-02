"""대화 제목 짧게 짓기(chat_titles, 11-12)."""
from types import SimpleNamespace

from zzaimy.app import chat_titles as ct


class _DB:
    def __init__(self, title):
        self.s = {"title": title}

    def get_chat_session(self, sid):
        return dict(self.s)

    def rename_chat_session(self, sid, title):
        self.s["title"] = title


def _client(answer):
    def create(**kw):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=answer))])
    return SimpleNamespace(model="m", _extra={}, client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))


LONG = "[2026 전문대학 특성화] 올린 「03 사업계획서 작성 서식」으로 한글 작업본을 만들어 줘. 서식의 표지·현황"


def test_shorten_keeps_project_prefix():
    db = _DB(LONG[:60])
    assert ct.shorten(db, 1, LONG, LONG[:60], client=_client("제목: 「특성화 사업계획서 작업본 만들기」.")) == "[2026 전문대학 특성화] 특성화 사업계획서 작업본 만들기"
    assert db.s["title"].endswith("작업본 만들기")


def test_shorten_skips_short_renamed_or_bad():
    assert ct.shorten(_DB("정년 질문"), 1, "정년 질문", "정년 질문", client=_client("x")) == ""          # 이미 짧다
    db = _DB("담당자가 바꾼 제목")
    assert ct.shorten(db, 1, LONG, LONG[:60], client=_client("특성화 계획서")) == "" and db.s["title"] == "담당자가 바꾼 제목"
    # 너무 긴 답 — 못 쓰는 답이면 첫 줄을 낱말 경계에서 자른 제목(12-02: 앞 60자가 낱말 중간에서 잘린 채 남던 것)
    got = ct.shorten(_DB(LONG[:60]), 1, LONG, LONG[:60], client=_client("가" * 40))
    assert got.startswith("[2026 전문대학 특성화] 올린") and got.count("[2026") == 1 and got.endswith("…")
    assert ct.clean("") == "" and ct.clean("\n") == ""


def test_fallback_title_cuts_at_word_boundary():
    # 모델이 못 지으면 요청 앞 60자가 낱말 중간(「… 2일 · @yc」)에서 잘린 채 남았다(12-02 zzdev) — 첫 줄을 낱말 경계에서
    q = "[첨부#1] 양식.hwpx\n양식에 내용 채워줘\n2026 AID 전환 바이브톤 경진대회 참여 보고서\n2026년 12월 2일 · @ycdc_02"
    assert ct.fallback(q) == "양식에 내용 채워줘"
    long_ = "첨부한 양식에 참가 메모 내용으로 바이브톤 참가 보고서 써 줘"
    t = ct.fallback(long_)
    assert t.endswith("…") and len(t) <= 25 and long_.startswith(t[:-1]) and not t[:-1].endswith(" ")
