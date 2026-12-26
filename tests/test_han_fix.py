from types import SimpleNamespace as NS

from zzaimy.app import han_fix


class Fake:
    model = "m"; _extra = {}

    def __init__(self, reply):
        self.calls = []
        def create(**kw):
            self.calls.append(kw)
            return NS(choices=[NS(message=NS(content=reply))])
        self.client = NS(chat=NS(completions=NS(create=create)))


def test_replaces_stray_chinese_words_and_keeps_quotes():
    t = "양식에 본문을填入했습니다. 표40의错位 문제. 「規定」는 양식 제목이라 그대로. Ⅱ-1章에서 기재"
    f = Fake('{"填入": "입력"}\n{"错位": "어긋남", "章": "장"}')
    out = han_fix.fix(t, f)
    assert "본문을 입력했습니다" in out and "표40의 어긋남 문제" in out and "Ⅱ-1장에서" in out
    assert "「規定」" in out and len(f.calls) == 1


def test_no_call_without_chinese_and_keeps_text_on_bad_reply():
    f = Fake("{}")
    assert han_fix.fix("한글만 있는 답입니다.", f) == "한글만 있는 답입니다." and not f.calls
    assert han_fix.fix("부서填入", Fake('{"填入": "填入"}')) == "부서填入"   # 고친 말에 또 한자 — 원문 그대로


def test_drop_gloss_removes_hanja_in_parens_but_keeps_quotes():
    from zzaimy.app.han_fix import drop_gloss
    assert drop_gloss("학제(學制)에 따라 다릅니다") == "학제에 따라 다릅니다"
    assert drop_gloss("학제 (學制) 기준") == "학제 기준"
    assert drop_gloss("「학칙(學則)」 제3조") == "「학칙(學則)」 제3조"
    assert drop_gloss("140학점(2024)") == "140학점(2024)"


def test_reply_length_capped_by_word_count():
    """답은 낱말 수만큼의 짧은 JSON — 상한 없이 부르면 모델이 늘어놓는 동안 답 저장이 기다렸다(12-19 21초)."""
    f = Fake('{"填入": "입력"}')
    han_fix.fix("본문을填入했습니다", f)
    assert 0 < f.calls[0]["max_tokens"] <= 200


def test_keys_written_in_hangul_are_matched_by_order():
    """모델이 열쇠를 한글로 적어도({"분석": "분석"}) 낱말 수와 짝 수가 같으면 차례로 맞춘다."""
    assert han_fix._ask([("分析", "…결과를 分析하여…")], Fake('{"분석": "분석"}')) == {"分析": "분석"}
    assert han_fix._ask([("分析", "…"), ("整理", "…")], Fake('{"분석": "분석"}')) == {}       # 수가 다르면 짐작하지 않는다


def test_placeholder_reply_is_not_inserted_and_empty_drops_word():
    """지시문 자리 글 「한국어」 를 값으로 내면 넣지 않는다 — 「위원장이 되며,한국어 위원은」(12-27 규정 QA). 빈 글은 그 낱말을 뺀다."""
    t = "산학협력단장이 위원장이 되며,而 위원은 총장이 위촉한다."
    assert han_fix.fix(t, Fake('{"而": "한국어"}')) == t
    assert han_fix.fix(t, Fake('{"而": ""}')) == "산학협력단장이 위원장이 되며, 위원은 총장이 위촉한다."
