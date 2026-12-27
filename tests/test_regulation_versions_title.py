"""규정 질의응답의 세 가지 일반 장치(12-27 규정 QA 전수조사 2회차 원인 분석).

- 어휘 축이 규정 이름도 본다: 「혁신융합대학 사업 회의비」 처럼 사업·규정 이름을 든 질문이 다른 사업의 같은 「회의비」 조각과 갈리게.
- 이름이 조금 다른 같은 규정의 판을 장부에서 한 묶음으로(오타·「운영규정」/「규정」·영문 약칭 괄호), 자매 규정·사업이 바뀐 지침은 따로.
- 구판 조각만 잡히면 현행 판의 같은 조항 조각으로 바꿔 건넨다.
"""
from __future__ import annotations

from types import SimpleNamespace

from zzaimy.app import regulation_registry as rr
from zzaimy.app.db import Database
from zzaimy.app.regulations import lexical_rank


def _chunk(heading: str, content: str) -> SimpleNamespace:
    return SimpleNamespace(heading=heading, content=content)


# --- 어휘 축: 규정 이름 ---


def test_lexical_axis_uses_regulation_title(tmp_path):
    """본문이 같은 꼴인 두 사업 지침 — 질문에 든 사업 이름(제목에만 있음)으로 그 사업 조각이 먼저 나온다."""
    db = Database(tmp_path / "r.db")
    a = db.add_document("a.pdf", "/x", doc_type="regulation")
    b = db.add_document("b.pdf", "/x", doc_type="regulation")
    db.add_regulation_chunks(a, "지역혁신 사업비 집행 지침", [_chunk("제18조(회의비)", "회의비는 1인당 3만원 이내로 집행한다. 심야 집행은 인정하지 않는다.")])
    db.add_regulation_chunks(b, "혁신융합대학 사업비 집행 지침", [_chunk("제18조(회의비)", "회의비는 1인당 5만원 이내로 집행한다. 심야 집행은 인정하지 않는다.")])
    ids = lexical_rank(db, "혁신융합대학 회의비 1인당 한도")
    by_id = {c["id"]: c for c in db.list_regulation_chunks()}
    assert ids and by_id[ids[0]]["doc_id"] == b


def test_title_only_match_is_not_a_candidate(tmp_path):
    """제목만 맞고 본문은 질문과 하나도 겹치지 않는 조각은 후보가 아니다 — 그 규정의 아무 조각이나 끌려오지 않게."""
    db = Database(tmp_path / "r.db")
    a = db.add_document("a.pdf", "/x", doc_type="regulation")
    db.add_regulation_chunks(a, "혁신융합대학 사업비 집행 지침", [
        _chunk("제1조(목적)", "이 지침은 사업의 원활한 운영에 필요한 사항을 정한다."),
        _chunk("제18조(회의비)", "회의비는 1인당 5만원 이내로 집행한다."),
    ])
    ids = lexical_rank(db, "혁신융합대학 회의비", min_overlap=1)
    contents = [c["content"] for c in db.list_regulation_chunks() if c["id"] in ids]
    assert contents == ["회의비는 1인당 5만원 이내로 집행한다."]


# --- 장부: 이름이 조금 다른 같은 규정 ---


_BODY = ("제1조(목적) 이 규정은 사업단의 조직과 운영에 필요한 사항을 정함을 목적으로 한다. 제5조(단장) 단장은 부교수 이상의 교원 중에서 "
         "총장이 임명하며 임기는 2년으로 하되 연임할 수 있다. 제8조(사업추진위원회) 위원회는 위원장을 포함한 20인 이내의 위원으로 구성한다. ")


def test_renamed_versions_are_grouped():
    rows = [
        {"id": 1, "filename": "사회맞춤형 LINC(plus)사업단 운영규정.hwp", "text": "통과일자 : 2017년 3월 1일 " + _BODY * 3, "trusted": 1},
        {"id": 2, "filename": "4-88 사회맞춤형 LINC＋사업단 규정.hwp", "text": "통과일자 : 2021년 4월 28일 " + _BODY * 3 + " <개정 2021.4.28>", "trusted": 1},
    ]
    g = next(x for x in rr.build(rows) if len(x["versions"]) == 2)
    assert g["current"]["id"] == 2 and [v["status"] for v in g["versions"]] == ["현행", "구판"]


def test_sibling_rules_of_same_date_and_renamed_programs_stay_apart():
    sib = [
        {"id": 1, "filename": "기계기술전문학사학위과정 운영지침.hwp", "text": "통과일자 : 2012년 2월 23일 " + _BODY * 3, "trusted": 1},
        {"id": 2, "filename": "전기기술전문학사학위과정 운영지침.hwp", "text": "통과일자 : 2012년 2월 23일 " + _BODY * 3, "trusted": 1},
    ]
    assert all(len(g["versions"]) == 1 for g in rr.build(sib))            # 같은 날 함께 만든 자매 규정
    prog = [
        {"id": 3, "filename": "특성화전문대학육성사업 현장실습 학생지원비 지원 지침.hwp", "text": "통과일자 : 2016년 8월 9일 " + _BODY * 3, "trusted": 1},
        {"id": 4, "filename": "사회맞춤형 산학협력선도전문대학 육성사업 현장실습 학생지원비 지원 지침.hwp",
         "text": "통과일자 : 2017년 3월 1일 " + _BODY * 3, "trusted": 1},
    ]
    assert all(len(g["versions"]) == 1 for g in rr.build(prog))           # 사업이 바뀐 지침 — 둘 다 그 사업에는 유효
    far = [
        {"id": 5, "filename": "근로장학 규정.hwp", "text": "통과일자 : 2012년 2월 23일 근로장학생의 선발과 근무에 관한 사항", "trusted": 1},
        {"id": 6, "filename": "근로장학 운영 규정.hwp", "text": "통과일자 : 2020년 3월 1일 " + _BODY * 3, "trusted": 1},
    ]
    assert all(len(g["versions"]) == 1 for g in rr.build(far))            # 이름은 비슷해도 본문이 다르면 다른 규정


# --- 구판 조각 → 현행 판 같은 조항 ---


def test_counterpart_prefers_same_article_then_overlap():
    cur = [
        {"id": 10, "heading": "제10조(입학시기)", "content": "입학을 허가하는 시기는 매학기 개시일로부터 수업일수 1/4 이내로 한다."},
        {"id": 11, "heading": "제11조(입학자격)", "content": "관련분야 산업체 근무경력이 9개월 이상인 자로 한다."},
        {"id": 12, "heading": "제20조(졸업)", "content": "졸업에 필요한 학점은 2년제 60학점 이상으로 한다."},
    ]
    old = {"heading": "제11조(입학자격)", "content": "관련분야 산업체 근무경력이 1년 이상인 자 또는 전년도 졸업자로서 9개월 이상인 자."}
    assert rr.counterpart(old, cur)["id"] == 11
    renumbered = {"heading": "제30조(졸업)", "content": "졸업에 필요한 학점은 140학점 이상으로 한다."}
    assert rr.counterpart(renumbered, cur)["id"] == 12                    # 번호가 바뀌어도 본문 겹침으로
    assert rr.counterpart({"heading": "제40조(기타)", "content": "전혀 다른 내용의 조항이다."}, cur) is None


def test_prefer_current_swaps_old_hit_for_current_article(monkeypatch):
    """구판만 잡히면 현행 판 같은 조항으로 — 묻는 사람 범위로 조회한 현행 판이고 믿을 판일 때만(커밋 보안 검토). 범위 밖·믿지 못할 판·범위 모름이면 구판 표시만."""
    from zzaimy.app import responder
    cur = {"id": 2, "latest": "2024-09-26", "why": "구판", "of": "2012-02-23", "trusted": True}
    monkeypatch.setattr(rr, "superseded", lambda db, i: cur if i == 1 else None)
    cur_chunks = [{"id": 21, "doc_id": 2, "reg_title": "전공심화과정 운영 규정", "heading": "제11조(입학자격)",
                   "content": "관련분야 산업체 근무경력이 9개월 이상인 자로 한다."}]
    seen = {}

    def scoped(**kw):
        seen.update(kw)
        return [] if kw.get("levels") == ("student",) else cur_chunks
    db = SimpleNamespace(list_regulation_chunks=scoped)
    old = {"id": 5, "doc_id": 1, "reg_title": "전공심화과정 운영 규정", "heading": "제11조(입학자격)",
           "content": "관련분야 산업체 근무경력이 1년 이상인 자 또는 9개월 이상인 자."}
    out = responder.prefer_current(db, [old, {"id": 7, "doc_id": 3, "reg_title": "학칙", "content": "다른 규정"}],
                                   scope_kw={"dept": "기획처", "user": "u1", "levels": ("public",)})
    assert [h["doc_id"] for h in out] == [2, 3] and seen == {"dept": "기획처", "user": "u1", "levels": ("public",)}
    assert "현행 판" in out[0]["reg_title"] and "2024-09-26" in out[0]["reg_title"] and "9개월" in out[0]["content"]
    for kw in ({"levels": ("student",)}, None):                        # 범위 밖이거나 범위를 모르면 바꾸지 않는다
        o = responder.prefer_current(db, [old], scope_kw=kw)
        assert o[0]["doc_id"] == 1 and "구판" in o[0]["reg_title"]
    cur["trusted"] = False                                             # 믿지 못할 판으로는 바꾸지 않는다
    o = responder.prefer_current(db, [old], scope_kw={"levels": ("public",)})
    assert o[0]["doc_id"] == 1 and "개정 이력 확인 필요" in o[0]["reg_title"]


def test_renamed_merge_needs_both_trusted():
    """이름이 비슷해도 한쪽이 믿지 못할 문서면 판으로 묶지 않는다(커밋 보안 검토)."""
    rows = [
        {"id": 1, "filename": "사회맞춤형 LINC(plus)사업단 운영규정.hwp", "text": "통과일자 : 2017년 3월 1일 " + _BODY * 3, "trusted": 1},
        {"id": 2, "filename": "4-88 사회맞춤형 LINC＋사업단 규정.hwp", "text": "통과일자 : 2021년 4월 28일 " + _BODY * 3, "trusted": 0},
    ]
    assert all(len(g["versions"]) == 1 for g in rr.build(rows))


def test_untrusted_newer_upload_does_not_block_trusted_merge():
    """믿지 못할 새 날짜 문서가 한 묶음에 끼어도 믿을 판끼리는 묶인다(커밋 보안 검토)."""
    rows = [
        {"id": 1, "filename": "사회맞춤형 LINC(plus)사업단 운영규정.hwp", "text": "통과일자 : 2017년 3월 1일 " + _BODY * 3, "trusted": 1},
        {"id": 2, "filename": "4-88 사회맞춤형 LINC＋사업단 규정.hwp", "text": "통과일자 : 2021년 4월 28일 " + _BODY * 3, "trusted": 1},
        {"id": 3, "filename": "사회맞춤형 LINC(plus)사업단 운영규정.hwp", "text": "통과일자 : 2025년 1월 1일 다른 글 " * 30, "trusted": 0},
    ]
    g = next(x for x in rr.build(rows) if any(v["id"] == 2 for v in x["versions"]))
    assert {v["id"] for v in g["versions"]} >= {1, 2}
