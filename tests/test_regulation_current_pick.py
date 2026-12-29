"""규정 현행 판 고르기의 일반 규칙(12-28 규정 QA 3회차 옛판본 원인 분석).

- 판의 날짜는 본문의 통과·개정·부칙 날짜로 — PDF 글자층이 「201 1 .09.29」 처럼 숫자를 갈라도 읽는다.
- 「(안)」·빈 통과일자처럼 확정 전 판은 확정 판보다 현행이 될 수 없다.
- 이름의 사업 세대 표시(LINC / LINC+)가 다르면 이름이 비슷해도 한 규정으로 합치지 않는다.
- 한 파일에 여러 규정이 든 묶음 문서는 규정마다 조각으로 나눠 이름이 같은 규정의 판으로 따진다.
- 구판 조각은 믿을 판으로만 바꿔 건넨다. 믿을 판의 이력을 이은 더 늦은 판(이어받음)은 기준 판이 되지 않고 「확인 전 판」 으로
  믿을 판 곁에 함께 보인다(12-30 보안 검토, fail-closed). 이력을 잇지 못한 판은 「개정 이력 확인 필요」 표시만.
- 사업 문서 색인에 든 옛 규정 사본에는 「구판 사본」 을 밝힌다.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from zzaimy.app import regulation_registry as rr

_BODY = ("제1조(목적) 이 규정은 사업단의 조직과 운영에 필요한 사항을 정함을 목적으로 한다. 제5조(단장) 단장은 부교수 이상의 교원 중에서 "
         "총장이 임명하며 임기는 2년으로 하되 연임할 수 있다. 제8조(사업추진위원회) 위원회는 위원장을 포함한 20인 이내의 위원으로 구성한다. ")


def test_dates_survive_split_digits():
    d = rr.dates_of("부 칙(201 1 .09.29.) 부 칙 (2025. 1 1 . 27.) <개정 2013.01 .17> 부 칙(2024. 9. 26.)")
    assert d["revisions"] == ["2011-09-29", "2013-01-17", "2024-09-26", "2025-11-27"] and d["latest"] == "2025-11-27"


def test_draft_never_beats_confirmed_version():
    rows = [
        # 확정 판보다 날짜가 늦은 개정안 — 그래도 현행이 아니다
        {"id": 1, "filename": "사업단 운영 규정(안).hwp", "text": "사업단 운영 규정(안)\n교무위원회 통과일자 : 0000년 00월 00일\n" + _BODY
         + " <개정 2026.3.1>", "trusted": 1},
        {"id": 2, "filename": "사업단 운영 규정.hwp", "text": "학과장회 통과일자 : 2021년 4월 28일 " + _BODY, "trusted": 1},
    ]
    g = rr.build(rows)[0]
    assert g["current"]["id"] == 2
    assert {v["id"]: v["status"] for v in g["versions"]} == {2: "현행", 1: "확정 전"}
    assert rr.is_draft("규정.hwp", "운영 규정\n통과일자 : 년 월 일\n제1조", "") and not rr.is_draft("규정.hwp", "통과일자 년 월 일 : 2022 04 29", "")


def test_generation_marks_keep_programs_apart():
    assert rr.gen_marks("LINC(plus)사업단 운영규정") == rr.gen_marks("4-88 사회맞춤형 LINC＋사업단 규정") == frozenset({"plus"})
    assert rr.gen_marks("4-73 LINC사업단 운영 규정") == frozenset()
    assert rr.gen_marks("산학협력 선도전문대학(LINC+) 육성사업 사업비 관리 운영 지침") == frozenset()   # 한글 이름 뒤 약칭 괄호는 표시가 아니다
    assert rr.gen_marks("LINC 3.0 사업단 운영규정") == frozenset({"v3.0"})
    rows = [
        {"id": 1, "filename": "4-73 LINC사업단 운영 규정.hwp", "text": "통과일자 : 2016년 4월 6일 " + _BODY * 3, "trusted": 1},
        {"id": 2, "filename": "4-88 LINC＋사업단 운영 규정.hwp", "text": "통과일자 : 2021년 4월 28일 " + _BODY * 3, "trusted": 1},
        {"id": 3, "filename": "LINC(plus)사업단 운영규정.hwp", "text": "통과일자 : 2018년 6월 21일 " + _BODY * 3, "trusted": 1},
    ]
    by = {v["id"]: g for g in rr.build(rows) for v in g["versions"]}
    assert by[2] is by[3] and by[1] is not by[2] and len(by[1]["versions"]) == 1


def _bundle(rule_a: str, date_a: str, rule_b: str, date_b: str) -> str:
    return (f"{rule_a}\n학과장회 통과일자 : {date_a}\n{_BODY * 3}\n\n"
            f"{rule_b}\n교무위원회 통과일자 : {date_b}\n제1조(목적) 이 지침은 교육과정 편성에 필요한 사항을 정한다. " + "교육과정은 학기 단위로 편성한다. " * 20)


def test_bundle_parts_join_same_named_rule():
    text = _bundle("영남이공대학교 사업단 규정", "2018년 6월 21일", "영남이공대학교 교육과정 운영 지침", "2019년 1월 28일")
    assert [p["title"] for p in rr.parts_of(text)] == ["영남이공대학교 사업단 규정", "영남이공대학교 교육과정 운영 지침"]
    assert rr.parts_of("사업단 규정\n통과일자 : 2018년 6월 21일\n" + _BODY * 3) == []          # 규정 하나뿐이면 나누지 않는다
    rows = [
        {"id": 1, "filename": "사업단 규정.hwp", "text": "학과장회 통과일자 : 2021년 4월 28일 " + _BODY * 3, "trusted": 1},
        {"id": 2, "filename": "학사운영 관련 개정 규정.hwp", "text": text, "trusted": 1},
        {"id": 3, "filename": "교육과정 운영 지침.hwp", "text": "통과일자 : 2019년 1월 28일 " + "교육과정은 학기 단위로 편성한다. " * 20, "trusted": 1},
    ]
    regs = rr.build(rows)
    g = next(x for x in regs if x["current"]["id"] == 1)
    part = next(v for v in g["versions"] if v.get("part"))
    assert part["id"] == 2 and part["status"] == "구판" and part["latest"] == "2018-06-21"
    cur = next(x for x in regs if any(v["id"] == 3 for v in x["versions"]))
    assert cur["current"]["id"] == 3 and next(v for v in cur["versions"] if v["id"] == 2)["status"] == "같은 판"
    own = next(x for x in regs if any(v["id"] == 2 and not v.get("part") for v in x["versions"]))
    assert own["current"]["id"] == 2                                     # 묶음 문서 자체는 구판이 아니다(다른 조각은 현행일 수 있다)


def test_basis_marks_inherited_versions():
    old_txt = "학과장회 통과일자 : 2012년 2월 23일 " + _BODY * 3 + " 부 칙(2011.9.29) 부 칙(2012.2.23)"
    rows = [{"id": 1, "filename": "전공심화과정 운영 규정 · 2012년 2월 23일.hwp", "text": old_txt, "trusted": 1},
            {"id": 2, "filename": "전공심화과정 운영 규정.pdf", "text": old_txt + " 부 칙(2024. 9. 26.) 부 칙 (2025. 1 1 . 27.)", "trusted": 0}]
    g = rr.build(rows)[0]
    assert g["current"]["id"] == 2 and g["current"]["basis"] == "이어받음" and g["current"]["latest"] == "2025-11-27"
    alone = rr.build([{"id": 3, "filename": "아무 규정.hwp", "text": "통과일자 : 2020년 1월 1일", "trusted": 0}])[0]
    assert alone["current"]["basis"] == "단독"


def _db(chunks):
    return SimpleNamespace(list_regulation_chunks=lambda **kw: chunks)


def test_prefer_current_swaps_only_trusted(monkeypatch):
    """믿을 판으로만 바꿔 건넨다 — 본문에서 읽은 이력 「이어받음」 은 꾸밀 수 있어 바꾸지 않는다(보안 검토 12-28·12-30)."""
    from zzaimy.app import responder
    cur = {"id": 2, "latest": "2025-11-27", "why": "구판", "of": "2012-02-23", "trusted": False, "basis": "이어받음"}
    monkeypatch.setattr(rr, "superseded", lambda db, i: cur if i == 1 else None)
    monkeypatch.setattr(rr, "old_parts", lambda db, i: [])
    db = _db([{"id": 21, "doc_id": 2, "reg_title": "전공심화", "heading": "제30조(졸업)", "content": "졸업에 필요한 최저 이수학점은 2년제 과정은 60학점 이상으로 한다."}])
    old = {"id": 5, "doc_id": 1, "reg_title": "전공심화", "heading": "제30조(졸업)", "content": "졸업에 필요한 최저 이수학점은 140학점 이상으로 한다."}
    out = responder.prefer_current(db, [old], scope_kw={"levels": ("public",)})
    assert out[0]["doc_id"] == 1 and "개정 이력 확인 필요" in out[0]["reg_title"] and "현행" not in out[0]["reg_title"]   # 믿지 못할 판으로는 바꾸지도 단정하지도 않는다
    cur_hit = {"id": 21, "doc_id": 2, "reg_title": "전공심화", "heading": "제11조(입학자격)", "content": "근무경력이 9개월 이상인 자"}
    out = responder.prefer_current(db, [cur_hit, old], scope_kw={"levels": ("public",)})
    assert [h["id"] for h in out] == [21, 5]                            # 믿지 못할 판이 함께 잡혀도 믿을 판 조각을 빼지 않는다
    cur["trusted"] = True
    out = responder.prefer_current(db, [old], scope_kw={"levels": ("public",)})
    assert out[0]["doc_id"] == 2 and "60학점" in out[0]["content"]


def test_prefer_current_adds_twin_even_when_current_doc_present(monkeypatch):
    """현행 판의 다른 조항이 함께 잡혔어도 구판 조항의 현행 짝을 넣는다 — 예전에는 구판 조각만 빠지고 그 조항이 사라졌다."""
    from zzaimy.app import responder
    cur = {"id": 2, "latest": "2025-11-27", "why": "구판", "of": "2012-02-23", "trusted": True}
    monkeypatch.setattr(rr, "superseded", lambda db, i: cur if i == 1 else None)
    monkeypatch.setattr(rr, "old_parts", lambda db, i: [])
    c11 = {"id": 21, "doc_id": 2, "reg_title": "전공심화", "heading": "제11조(입학자격)", "content": "관련분야 산업체 근무경력이 9개월 이상인 자로 한다."}
    c30 = {"id": 22, "doc_id": 2, "reg_title": "전공심화", "heading": "제30조(졸업)", "content": "졸업에 필요한 최저 이수학점은 60학점 이상으로 한다."}
    old11 = {"id": 5, "doc_id": 1, "reg_title": "전공심화", "heading": "제11조(입학자격)", "content": "관련분야 산업체 근무경력이 1년 이상인 자로 한다."}
    out = responder.prefer_current(_db([c11, c30]), [c30, old11], scope_kw={"levels": ("public",)})
    assert [h["id"] for h in out] == [22, 21]
    out = responder.prefer_current(_db([c11, c30]), [c11, old11], scope_kw={"levels": ("public",)})
    assert [h["id"] for h in out] == [21]                                # 같은 조항이 이미 있으면 구판 조각만 뺀다


def test_prefer_current_swaps_bundle_part_only_when_text_matches(monkeypatch):
    from zzaimy.app import responder
    monkeypatch.setattr(rr, "superseded", lambda db, i: None)
    monkeypatch.setattr(rr, "old_parts", lambda db, i: [{"id": 2, "latest": "2021-04-28", "why": "확정 전", "of": "2017-03-01",
                                                         "trusted": True, "part": "사업단 운영 규정(안)"}] if i == 9 else [])
    cur = [{"id": 21, "doc_id": 2, "reg_title": "사업단 규정", "heading": "제5조(단장)",
            "content": "단장은 부교수 이상의 교원 중에서 총장이 임명하고, 임기는 2년으로 하며 연임할 수 있다."}]
    hit = {"id": 90, "doc_id": 9, "reg_title": "규정 및 지침", "heading": "제5조(단장)",
           "content": "단장은 부교수 이상의 교원 중에서 총장이 임명하고, 임기는 1년으로 하며 연임할 수 있다."}
    other = {"id": 91, "doc_id": 9, "reg_title": "규정 및 지침", "heading": "제5조(지원)", "content": "현장실습 학생지원비는 1일 1만원으로 한다."}
    out = responder.prefer_current(_db(cur), [hit, other], scope_kw={"levels": ("public",)})
    assert [h["id"] for h in out] == [21, 91] and "확정 전" in out[0]["reg_title"]


def test_rule_copy_in_grant_index_is_labeled(tmp_path):
    from zzaimy.app.db import Database
    from zzaimy.app.responder import label_rule_copies
    db = Database(tmp_path / "p.db")
    (tmp_path / "accounts.json").write_text(json.dumps({"boss": {"role": "dev"}}))
    docs = [(1, "regulation", "지역사회봉사센터 운영 규정", "학과장회 통과일자 : 2012년 7월 12일 제1조(목적)"),
            (2, "grant", "영남이공대학교 지역사회봉사센터 운영 규정 · 2012년 2월 23일", "제1조(목적) 부 칙(2010. 7. 8)"),
            (3, "regulation", "교육부훈령 제 553 호 지역혁신중심 대학지원체계 운영규정", "제1조(목적)"),
            (4, "grant", "지역혁신중심 대학지원체계(RISE) 운영규정(교육부훈령 제511호)", "제1조(목적)"),
            (5, "grant", "2026 사업계획서", "계획")]
    with db._conn() as c:
        for i, t, fn, txt in docs:
            c.execute("INSERT INTO documents (id, filename, stored_path, created_at, owner, doc_type, masked_text, status) "
                      "VALUES (?, ?, 'x', '2026-01-01', 'boss', ?, ?, 'done')", (i, fn, t, txt))
    out = label_rule_copies(db, [{"doc_id": i, "path": ["p"], "content": "c"} for i in (2, 4, 5)])
    assert "구판 사본" in out[0]["path"][-1] and "2012-07-12" in out[0]["path"][-1]
    assert "구판 사본" in out[1]["path"][-1]                               # 날짜가 없으면 훈령 번호로(511 < 553)
    assert out[2]["path"] == ["p"]


def test_untrusted_bundle_cannot_add_versions():
    """믿지 못할 묶음 문서의 조각은 다른 규정 묶음의 판이 되지 않는다(보안 검토 12-28)."""
    text = _bundle("영남이공대학교 사업단 규정", "2030년 6월 21일", "영남이공대학교 교육과정 운영 지침", "2030년 1월 28일")
    rows = [
        {"id": 1, "filename": "사업단 규정.hwp", "text": "학과장회 통과일자 : 2021년 4월 28일 " + _BODY * 3, "trusted": 1},
        {"id": 2, "filename": "학사운영 관련 개정 규정.hwp", "text": text, "trusted": 0},
    ]
    g = next(x for x in rr.build(rows) if any(v["id"] == 1 for v in x["versions"]))
    assert g["current"]["id"] == 1 and not any(v.get("part") for v in g["versions"])


def test_rule_copy_not_labeled_from_untrusted_current(monkeypatch):
    """사업 문서 사본의 「구판 사본」 표시는 믿을 현행 판에 대해서만(보안 검토 12-28)."""
    g = {"name": "사업단 규정", "keys": (rr._group_key("사업단 규정 · 2012년 2월 23일", "사업단 규정"),),
         "current": {"id": 9, "latest": "2030-01-01", "trusted": False, "filename": "사업단 규정"}}
    monkeypatch.setattr(rr, "registry", lambda db, w, a: [g])
    monkeypatch.setattr(rr, "shared_where", lambda db: ("", ()))
    assert rr.rule_copy(None, "사업단 규정 · 2012년 2월 23일", "제1조") is None
    g["current"]["trusted"] = True
    assert rr.rule_copy(None, "사업단 규정 · 2012년 2월 23일", "제1조")["why"] == "구판"


# --- 현행 판이 믿지 못할 판일 때: 믿을 판의 이력을 이은 판(이어받음)이면 그 판이 기준(12-30), 아니면 가장 새 믿을 판(보안 검토 12-28 2차) ---


def _untrusted_newest_rows():
    old_txt = "학과장회 통과일자 : 2012년 2월 23일 " + _BODY * 3 + " 부 칙(2011.9.29) 부 칙(2012.2.23)"
    mid_txt = old_txt + " 부 칙(2020.1.22)"
    return [{"id": 1, "filename": "전공심화과정 운영 규정 · 2012년 2월 23일.hwp", "text": old_txt, "trusted": 1},
            {"id": 2, "filename": "전공심화과정 운영 규정 · 2020년 1월 22일.hwp", "text": mid_txt, "trusted": 1},
            {"id": 3, "filename": "전공심화과정 운영 규정.pdf", "text": mid_txt + " 부 칙(2025. 1 1 . 27.)", "trusted": 0}]


def test_superseded_uses_newest_trusted_when_current_untrusted(monkeypatch):
    regs = rr.build(_untrusted_newest_rows())
    g = regs[0]
    # 믿을 판(2)의 이력을 이은 더 늦은 판(3)은 장부의 현행이지만 기준 판은 믿을 판(2)이다(fail-closed, 12-30 보안 검토)
    assert g["current"]["id"] == 3 and g["current"]["basis"] == "이어받음" and rr.trusted_ref(g)["id"] == 2
    monkeypatch.setattr(rr, "registry", lambda db, w, a: regs)
    monkeypatch.setattr(rr, "shared_where", lambda db: ("", []))
    s2 = rr.superseded(None, 2)                                          # 기준 판 — 더 늦은 확인 전 판을 함께 돌려준다(효력은 깎지 않음)
    assert s2["id"] == 3 and s2["why"] == "늦은 판 확인 전" and s2["of"] == "2020-01-22"
    s1 = rr.superseded(None, 1)
    assert s1["id"] == 2 and s1["why"] == "구판" and s1["of"] == "2012-02-23"
    s3 = rr.superseded(None, 3)
    assert s3["why"] == "확인 전" and s3["id"] == 2                       # 확인 전 판 자신(「확인되지 않은 판」 이 아니다)
    # 이력을 잇지 못한 믿지 못할 새 판은 현행이 못 되고 「미확인」 이 아니라 「확인 필요」(기준 판은 믿을 판)
    fake = _untrusted_newest_rows()[:2] + [{"id": 4, "filename": "전공심화과정 운영 규정.pdf", "trusted": 0,
                                            "text": "통과일자 : 2025년 11월 27일 " + "전혀 다른 글 " * 80}]
    regs2 = rr.build(fake)
    monkeypatch.setattr(rr, "registry", lambda db, w, a: regs2)
    assert regs2[0]["current"]["id"] == 2 and rr.superseded(None, 2) is None
    s4 = rr.superseded(None, 4)
    assert s4["id"] == 2 and s4["why"] == "확인 필요"
    alone = rr.build([{"id": 9, "filename": "아무 규정.hwp", "text": "통과일자 : 2020년 1월 1일", "trusted": 0}])
    monkeypatch.setattr(rr, "registry", lambda db, w, a: alone)
    assert rr.superseded(None, 9) is None                                # 믿을 판이 없는 묶음은 예전처럼


def test_prefer_current_untrusted_newest_does_not_block_trusted_swap(monkeypatch):
    from zzaimy.app import responder
    regs = rr.build(_untrusted_newest_rows())
    monkeypatch.setattr(rr, "registry", lambda db, w, a: regs)
    monkeypatch.setattr(rr, "shared_where", lambda db: ("", []))
    c2 = {"id": 21, "doc_id": 2, "reg_title": "전공심화", "heading": "제30조(졸업)", "content": "졸업에 필요한 최저 이수학점은 2년제 과정은 60학점 이상으로 한다."}
    c3 = {"id": 31, "doc_id": 3, "reg_title": "전공심화", "heading": "제30조(졸업)", "content": "졸업에 필요한 최저 이수학점은 2년제 과정은 10학점 이상으로 한다."}
    old = {"id": 11, "doc_id": 1, "reg_title": "전공심화", "heading": "제30조(졸업)", "content": "졸업에 필요한 최저 이수학점은 140학점 이상으로 한다."}
    out = responder.prefer_current(_db([c2, c3]), [old], scope_kw={"levels": ("public",)})
    assert [h["id"] for h in out] == [21] and "현행 판" in out[0]["reg_title"]       # 옛 믿을 판 → 가장 새 믿을 판 조항
    out = responder.prefer_current(_db([c2, c3]), [c3, c2], scope_kw={"levels": ("public",)})
    assert [h["id"] for h in out] == [31, 21]                            # 확인 전 판 조각도 믿을 판 조각도 빼지 않는다
    assert "확인 전 판" in out[0]["reg_title"] and "확인된 판" in out[1]["reg_title"] and "확인 필요" in out[1]["reg_title"]


def test_rule_copy_compares_with_newest_trusted(monkeypatch):
    regs = rr.build(_untrusted_newest_rows())
    monkeypatch.setattr(rr, "registry", lambda db, w, a: regs)
    monkeypatch.setattr(rr, "shared_where", lambda db: ("", []))
    c = rr.rule_copy(None, "전공심화과정 운영 규정 · 2012년 2월 23일", "제1조")
    assert c and c["why"] == "구판" and c["id"] == 2                       # 믿지 못할 새 판(3)으로 표시를 막지 못한다
    assert rr.rule_copy(None, "전공심화과정 운영 규정 · 2020년 1월 22일", "제1조") is None
    # 이력을 잇지 못한 믿지 못할 새 판은 표시를 막지도 바꾸지도 못한다 — 가장 새 믿을 판과 견준다
    fake = _untrusted_newest_rows()[:2] + [{"id": 4, "filename": "전공심화과정 운영 규정.pdf", "trusted": 0,
                                            "text": "통과일자 : 2025년 11월 27일 " + "전혀 다른 글 " * 80}]
    regs2 = rr.build(fake)
    monkeypatch.setattr(rr, "registry", lambda db, w, a: regs2)
    c = rr.rule_copy(None, "전공심화과정 운영 규정 · 2012년 2월 23일", "제1조")
    assert c and c["why"] == "구판" and c["id"] == 2
