"""12-07 v4 7회차 요청 8 — 소제목 하나만 부탁한 절 맡기기, 도식 앞 문장 차례, 절 제목 아래 번호 꼴, 한자 섞임, 바꾸기 뒤 붙은 낱말.
모두 합성 글로 시험한다(실물 자료 없음)."""
from __future__ import annotations

from pathlib import Path

from tests.test_delegate import FakeClient, _work
from zzaimy.app import delegate, webhwp
from zzaimy.app import webhwp_agent as wa
from zzaimy.app import webhwp_edit_ops as eo
from zzaimy.app import webhwp_write as ww


def test_plain_fence_diagram_keeps_lead_sentence_before_it():
    """이름표 없는 ``` 도식 — 「아래 도식과 같음」 문장이 도식 앞에 남는다(도식이 앞 글보다 먼저 들어가던 것)."""
    body = ("3) 표 해설\n4) 일정은 아래와 같음\n```\n절차\n가 → 나\n```\n"
            "5) 전체 흐름은 아래 도식과 같음\n```\n다 → 라\n```\n6) 끝")
    kinds = [(k, str(v).split("\n")[-1]) for k, v in ww.parse_body(body)]
    assert kinds == [("text", "4) 일정은 아래와 같음"), ("diagram", "가 → 나"),
                     ("text", "5) 전체 흐름은 아래 도식과 같음"), ("diagram", "다 → 라"), ("text", "6) 끝")]
    # 화살표 없는 덩이는 여전히 글로
    assert ww.parse_body("1) 앞\n```\n그냥 글\n```\n2) 뒤") == [("text", "1) 앞\n그냥 글\n2) 뒤")]
    # 글 끝에서 닫히지 않은 덩이도 같은 차례
    assert [k for k, _ in ww.parse_body("1) 앞\n```\n가 → 나")] == ["text", "diagram"]


def test_body_markers_start_below_section_heading_level():
    """「1. …」 절 본문은 문서 꼴의 다음 단계부터 — 위 절 번호와 같은 「1.」「2.」 를 다시 쓰지 않는다."""
    assert ww.below_heading([0, 2, 3], "절:1. 대내·외 여건") == [2, 3]
    assert ww.below_heading([0, 2], "절:1.1.1. 추진배경") == [2]             # 점 번호 제목 아래는 「1.」 단계를 쓰지 않는다(12-10)
    assert ww.below_heading([0, 1, 2], "절:2.3 성과관리 체계") == [1, 2]
    assert ww.below_heading([1, 2], "절:□ 추진배경") == [1, 2]                # 제목 부호가 꼴에 없으면 그대로
    assert ww.below_heading([0, 2], "절:1) 규정 정비") == [3, 4, 5, 6]        # 제목이 마지막 단계 — 기본 차례에서 아래 단계
    assert ww.below_heading([0, 1, 2], "절:(1) 5개년 추진계획") == [5, 6]      # 꼴에 없는 제목 부호 — 「1.」 로 올라가지 않게(12-12)
    assert ww.below_heading([], "절:(1) 5개년 추진계획") == []                 # 꼴이 아직 없으면 첫 절이 정한다
    txt, _ = ww.unify_markers("1) 프로그램 개요\n가) 대상 학과", ww.below_heading([0, 1, 2], "절:(1) 5개년 추진계획"))
    assert txt.startswith("(가) 프로그램 개요") and "\n① 대상 학과" in txt
    text = "1.1. 소제목\n1. 국가\n1) 정부\n2. 지역\n1) 대구\n가) 세부"
    got, _ = ww.unify_markers(text, [2, 3])
    assert got.split("\n") == ["1.1. 소제목", "1) 국가", "가) 정부", "2) 지역", "가) 대구", "(1) 세부"]


def test_foreign_han_gate_and_allowed_when_in_evidence():
    assert wa.foreign_han("1) 58년의办学 역사를 보유함", ["자료"]) == [("办学", "1) 58년의办学 역사를 보유함")]
    assert "한자·중국어" in wa.check_body("1) 58년의办学 역사를 보유함", ["자료"], 32000)
    assert wa.foreign_han("1) 人 중심 교육", ["교육 철학 「人 중심」"]) == []      # 자료에 그대로 있는 표기는 둔다
    assert wa.foreign_han("1) 人 중심", None) == []                              # 근거를 모르면 두 글자 이상만
    assert wa.check_body("1) 한국어 본문임", ["자료"], 32000) is None


def test_glued_spots_after_replace():
    spots = eo._glued_spots(["영남이공대는 58년의办学 역사를 보유함"], "办学", "학내")
    assert spots == ["영남이공대는 58년의학내 역사를 보유함"]
    assert eo._glued_spots(["58년의 办学 역사"], "办学", "학내") == []            # 띄어 있던 자리
    assert eo._glued_spots(["옛이름 사업"], "옛이름", "새이름") == []             # 한글 → 한글 바꾸기는 보지 않는다


def test_asked_part_and_merge_part():
    sec = "절:1. 대내·외 여건 분석 및 특성화분야 선정"
    assert delegate.asked_part("Ⅰ장 1.1 대외 여건 분석 써 줘. 자료 참고해서.", sec, []) == "1.1 대외 여건 분석"
    assert delegate.asked_part("1.2 써 줘", sec, ["절:1.2. 대내 여건"]) == ""          # 제 필드가 있는 소제목
    assert delegate.asked_part("1.1~1.3 다 써 줘", sec, []) == ""                       # 소제목 여럿
    assert delegate.asked_part("2.1 써 줘", sec, []) == ""                              # 다른 절 번호
    assert delegate.asked_part("이 절 써 줘", sec, []) == ""
    prev = "1.1. 대외\n1) 가\n1.2. 대내\n1) 옛 글"
    assert delegate.merge_part(prev, "1.2 대내", "1.2. 대내 여건\n1) 새 글") == "1.1. 대외\n1) 가\n1.2. 대내 여건\n1) 새 글"
    assert delegate.merge_part(prev, "1.1 대외", "1.1. 대외 새\n1) 새") == "1.1. 대외 새\n1) 새\n\n1.2. 대내\n1) 옛 글"
    assert delegate.merge_part("1.1. 대외\n1) 가", "1.3 선정", "1) 새") == "1.1. 대외\n1) 가\n\n1.3 선정\n1) 새"
    assert delegate.merge_part("", "1.1 대외", "1.1. 대외\n1) 가") == "1.1. 대외\n1) 가"


def test_delegate_part_scope_reaches_brief_and_appends_to_section(tmp_path, monkeypatch):
    """part 를 주면 지시서에 범위 줄이 들어가고, 절에 이미 있던 글(다른 소제목)은 두고 그 뒤에 잇는다. 한자 섞인 줄은 쓰기 전에 고친다."""
    monkeypatch.delenv("ZZAIMY_RERANK_URL", raising=False)
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=97)
    assert hw.write({"field": secs[0], "text": "1.1. 대외 여건\n1) 국가 정책을 분석함"}).startswith("「")
    client = FakeClient(["[본문]\n1.2. 대내 여건\n1) 대학은 오랜办学 경험을 보유함\n[확인 필요]\n- 없음",
                         '{"办学": "학교 운영"}'])                     # 한자 고치기는 낱말 대응(짧은 JSON)으로 그 자리만 바꾼다(12-19)
    hw.client, hw.evidence, hw.delegating = client, (lambda: ["자료"]), True
    dlg = delegate.Delegator(client, db, hw.sid, hw, "1.2 대내 여건 써 줘", quality=False)
    out = dlg.run({"section": secs[0], "gist": "대내 여건", "part": "1.2. 대내 여건"})
    sub_user = client.sent[0][1]["content"]
    assert "[이번 요청 범위]" in sub_user and "「1.2. 대내 여건」 만" in sub_user
    assert "범위: 소제목" in out and "이었다" in out
    text = {x["name"]: x["text"] for x in ww.fields(Path(webhwp.get(db, hw.fid())["path"]).read_bytes())}[secs[0]]
    assert "국가 정책을 분석함" in text and "학교 운영 경험" in text and "办学" not in text
    assert text.index("국가 정책") < text.index("1.2. 대내 여건")
    rec = delegate.load_log(db, hw.sid)[-1]
    assert rec["part"] == "1.2. 대내 여건" and rec["han"] == ["办学"] and rec["han_left"] == []


def test_merge_part_drops_echoed_request_heading():
    from zzaimy.app import delegate as d
    body = "1.3 특성화 분야랑 특성화 학과 선정 타당성\n1.3 특성화 분야 및 특성화 학과 선정의 타당성\n가) 근거"
    out = d.merge_part("1.2 대내 여건\n가) 글", "1.3 특성화 분야랑 특성화 학과 선정 타당성", body)
    assert "분야랑" not in out and out.count("1.3 ") == 1 and out.startswith("1.2 대내 여건")
    one = d.merge_part("", "1.3 특성화 분야랑 특성화 학과 선정 타당성", "1.3 특성화 분야랑 특성화 학과 선정 타당성\n가) 근거")
    assert one.startswith("1.3 특성화 분야랑")                       # 한 줄뿐이면 그대로


def test_part_title_taken_from_same_chapter_material():
    """소제목 이름은 같은 장·같은 번호 자료 제목으로(「2.4 사업수행 의지」 → 「2.4. 대학 및 학과의 사업수행 의지」, 12-12 회차 12 요청 14)."""
    from zzaimy.app import delegate as d
    class HW:
        def _paths(self):
            return {"절:2. 특성화 계획 및 사업수행 의지": ["Ⅰ. 사업추진 목표"]}
    dl = d.Delegator.__new__(d.Delegator)
    dl.hw = HW()
    dl.whole = lambda q, n: [{"title": "메모_Ⅱ 2.4. [과제 4] 특성화학과 학생 모집·충원 및 학습지속 지원체계"},
                             {"title": "메모_Ⅰ 2.4. 대학 및 학과의 사업수행 의지"}]
    assert dl._canonical_part("2.4 사업수행 의지", "절:2. 특성화 계획 및 사업수행 의지") == "2.4. 대학 및 학과의 사업수행 의지"
    assert dl._canonical_part("2.4 전혀 다른 말", "절:2. 특성화 계획 및 사업수행 의지") == "2.4 전혀 다른 말"   # 낱말이 안 맞으면 그대로
    dl.whole = lambda q, n: []
    assert dl._canonical_part("2.4 사업수행 의지", "절:2. 특성화 계획 및 사업수행 의지") == "2.4 사업수행 의지"


def test_bare_number_part_gets_title_from_gist_and_wrong_head_number_is_fixed():
    """번호만 준 소제목(「1.2」)도 요지 낱말로 자료 제목을 찾고, 서브가 다른 번호 머리(「2.1. …」)를 지으면 맡긴 번호로(12-24 v4 회차 요청 39)."""
    from zzaimy.app import delegate as d
    class HW:
        def _paths(self):
            return {"절:1. 5개년 재정집행 계획": ["Ⅳ. 재정집행 계획"]}
    dl = d.Delegator.__new__(d.Delegator)
    dl.hw = HW()
    asked = []
    dl.whole = lambda q, n: asked.append(q) or [{"title": "메모_Ⅲ 1.2. 전담 조직 구성 및 역할"},
                                                {"title": "메모_Ⅳ 1.2. 사업비 집행 가이드라인 및 사업비 집행 계획"}]
    got = dl._canonical_part("1.2", "절:1. 5개년 재정집행 계획", "사업비 집행 가이드라인과 집행 계획")
    assert got == "1.2. 사업비 집행 가이드라인 및 사업비 집행 계획" and "사업비" in asked[-1]
    out = d.merge_part("1.1. 예산 규모\n1) 가", "1.2", "2.1. 사업비 집행 계획\n1) 기본 방향")
    assert "2.1." not in out and "1.2. 사업비 집행 계획" in out
    assert d.merge_part("", "1.2. 사업비 집행", "1.2.1. 세부\n1) 가").startswith("1.2. 사업비 집행\n1.2.1. 세부")   # 아래 깊이 머리는 그대로
