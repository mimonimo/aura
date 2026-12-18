"""생각 과정 보이는 꼴(app/cot_view): 되풀이 묶기·도구 이름 우리말·요지 한 줄(12-07 사용자 지적). 저장된 글은 건드리지 않는다."""
from __future__ import annotations

from pathlib import Path

from zzaimy.app import cot_view

_SAME = "담당자가 자료를 차차 주겠다고 했으니 지금은 hwp_start 로 작업본만 만들어 두고 마무리한다."


def test_near_repeats_fold_into_one_with_count_and_step_range():
    cot = "\n".join([
        "[1단계: 근거 찾기] 예산 근거를 search 로 찾는다.",
        f"[3단계: 마무리] {_SAME}",
        f"[4단계: 마무리] {_SAME[:-1]}고 끝낸다.",
        f"[5단계: 마무리] {_SAME}",
        "[6단계: 절 쓰기] 1. 개요 절을 쓴다.",
    ])
    got = cot_view.entries(cot, {"search": "근거 찾기", "hwp_start": "작업본 만들기"})
    assert [(e["steps"], e["label"], e["count"]) for e in got] == [
        ("1단계", "근거 찾기", 1), ("3~5단계", "마무리", 3), ("6단계", "절 쓰기", 1)]
    assert "hwp_start" not in got[1]["text"] and "작업본 만들기" in got[1]["text"]
    assert "search" not in got[0]["text"] and "근거 찾기" in got[0]["text"]


def test_different_thoughts_stay_apart_and_unknown_code_names_become_plain():
    cot = "[2단계: hwp_fields] 빈 자리를 본다.\n[3단계: hwp_fields] 전혀 다른 생각으로 표 칸 수를 센다. 둘째 문장."
    got = cot_view.entries(cot, {})
    assert len(got) == 2
    assert got[0]["label"] != "hwp_fields" and "_" not in got[0]["label"]
    assert got[1]["gist"] == "전혀 다른 생각으로 표 칸 수를 센다." and got[1]["text"].endswith("둘째 문장.")
    assert cot_view.plain_names("some_new_tool 을 부른다", {}) == "도구 을 부른다"


def test_plain_reasoning_without_step_marks_is_one_entry():
    got = cot_view.entries("그냥 생각한 글이다. 이어지는 글.\n둘째 줄", {})
    assert len(got) == 1 and got[0]["steps"] == "" and got[0]["gist"] == "그냥 생각한 글이다."
    assert cot_view.entries("", {}) == []


def test_chat_template_shows_gist_with_full_text_on_click_and_drops_zero_seconds():
    tpl = (Path(cot_view.__file__).parent / "templates" / "chat_workspace.html").read_text(encoding="utf-8")
    assert "cot_view(cot)" in tpl and "e.gist" in tpl and "×{{ e.count }}" in tpl
    assert 'class="chat-cot-text" hidden' in tpl and "chat-cot-more" in tpl                  # 전문은 눌러서
    assert '<div class="chat-cot-body" hidden>' in tpl                                       # 생각 과정은 기본 접힘
    assert "st[1] >= 0.1" in tpl                                                             # 「0.0초」 빼기


def test_plain_names_fits_josa_after_label():
    from zzaimy.app.cot_view import plain_names
    w = {"answer_question": "답하기", "search": "근거 찾기", "hwp_fill": "칸 채우기"}
    assert plain_names("answer_question으로 답한다", w) == "답하기로 답한다"
    assert plain_names("search를 먼저 한다", w) == "근거 찾기를 먼저 한다"
    assert plain_names("hwp_fill이 끝나면", w) == "칸 채우기가 끝나면"
    assert plain_names("unknown_tool을 부른다", w) == "도구를 부른다"
    assert plain_names("rules 폴더", w) == "rules 폴더"


def test_plain_names_turns_search_source_into_words():
    from zzaimy.app.cot_view import plain_names
    assert plain_names("rules 소스에서 먼저 검색한다", {}) == "규정에서 먼저 검색한다"
    assert plain_names("library source를 본다", {}) == "문서함을 본다"
