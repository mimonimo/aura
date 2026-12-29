"""같은 규정의 판 가운데 현행은 시행일·개정일·훈령 호수로 정한다(12-30 규정 QA r5 옛판본 8건 원인 분석).

- 믿을 판(학교 원본·관리자 등록)의 개정 이력을 모두 품고 더 늦은 판(이어받음)은 「확인 전 판」 으로 믿을 판 곁에 함께 건넨다. 예전에는
  그 판을 「확인되지 않은 판 — 관리자 등록 판이 아님」 이라 적어 답이 「효력 없음」 으로 읽고 2012 판만 현행이라 했다(b5-7032-1·b4-47358-1).
  기준 판은 서버가 정한 trusted 로만 정한다(fail-closed, 12-30 보안 검토) — 확인 안 된 늦은 판이 확인된 판을 밀어내지 못한다.
- 두 판 모두 훈령 호수가 있으면 호수가 큰 판이 새 판이다 — 날짜를 못 읽은 제381호보다 날짜가 적힌 옛 제366호가 현행이 됐다(b5-6313-6).
- 법령 누리집 PDF 의 쪽 머리(「법제처 1 국가법령정보센터」)가 제목 앞에 붙어도 같은 규정의 판으로 묶는다.
- 답 쓰기 지시: 여러 판이 걸리면 시행일 가장 늦은 판이 현행, 받은 곳·위임 문구로 판을 가리지 않고, 옛 판 수치는 쓰지 않거나 옛 판이라 밝힌다.
"""
from __future__ import annotations

import json

from zzaimy.app import regulation_registry as rr
from zzaimy.app.db import Database

_ART = ("제1조(목적) 이 규정은 학칙에 의하여 학사학위 전공심화과정 운영에 필요한 사항을 정함을 목적으로 한다. "
        "제2조(과정명칭) 본 과정은 학사학위 전공심화과정이라 한다. 제3조(설치) 전공심화과정은 총장이 정하는 학과에 둔다. "
        "제20조(교과과정) 교과과정은 이론과 실습을 병행하여 편성하며 세부 사항은 총장이 따로 정한다. ")
_OLD = ("학과장회 통과일자 : 2012년 2월 23일\n" + _ART * 3
        + "제11조(입학자격) 동일계열 졸업 후 관련분야 산업체 근무경력이 1년 이상인 자로 한다.<개정 2012.2.23>\n부 칙(2011.9.29)\n부 칙(2012.2.23)")
_NEW = ("학과장회 통과일자 : 2025년 월 일\n" + _ART * 3
        + "제11조(입학자격) 동일계열 졸업 후 관련분야 산업체 근무경력이 9개월 이상인 자로 한다.<개정 2012.2.23, 2024.9.26>\n"
        + "부 칙(2011.9.29)\n부 칙(2012.2.23)\n부 칙(2024. 9. 26.)\n부 칙 (2025. 1 1 . 27.)")


def _setup(tmp_path):
    """관리자(boss)가 올린 2012 판과, 관리자가 아닌 계정이 기준 문서로 올린 2025 판 — 둘 다 공통 공개 규정 장부에 든다."""
    db = Database(tmp_path / "p.db")
    (tmp_path / "accounts.json").write_text(json.dumps({"boss": {"role": "dev"}, "kim": {"role": "staff"}}))
    rows = [(1, "영남이공대학교 학사학위 전공심화과정 운영 규정 · 2012년 2월 23일", "boss", "x/1.hwp", _OLD),
            (2, "영남이공대학교 학사학위 전공심화과정 운영 규정", "kim", "documents/반입/2025/기준/문서-2/원본.pdf", _NEW)]
    with db._conn() as c:
        for i, fn, owner, sp, txt in rows:
            c.execute("INSERT INTO documents (id, filename, stored_path, created_at, owner, doc_type, masked_text, status) "
                      "VALUES (?, ?, ?, '2026-01-01', ?, 'regulation', ?, 'done')", (i, fn, sp, owner, txt))
    chunks = [{"id": 11, "doc_id": 1, "reg_title": "전공심화과정 운영 규정", "heading": "제11조(입학자격)",
               "content": "제11조(입학자격) 동일계열 졸업 후 관련분야 산업체 근무경력이 1년 이상인 자로 한다."},
              {"id": 21, "doc_id": 2, "reg_title": "전공심화과정 운영 규정", "heading": "제11조(입학자격)",
               "content": "제11조(입학자격) 동일계열 졸업 후 관련분야 산업체 근무경력이 9개월 이상인 자로 한다."}]
    db.list_regulation_chunks = lambda **kw: chunks
    rr._CACHE.clear()
    return db, chunks


def test_newer_version_continuing_history_is_shown_as_pending(tmp_path):
    db, _ = _setup(tmp_path)
    g = rr.registry(db, *rr.shared_where(db))[0]
    assert g["current"]["id"] == 2 and g["current"]["basis"] == "이어받음"
    assert rr.trusted_ref(g)["id"] == 1                                  # 기준 판은 확인된 판(fail-closed)
    s2 = rr.superseded(db, 2)
    assert s2["why"] == "확인 전" and s2["id"] == 1 and s2["of"] == "2025-11-27"
    s1 = rr.superseded(db, 1)
    assert s1["id"] == 2 and s1["why"] == "늦은 판 확인 전" and s1["latest"] == "2025-11-27"


def test_prefer_current_puts_newest_article_and_labels_old(tmp_path):
    from zzaimy.app import responder
    db, chunks = _setup(tmp_path)
    old, new = chunks
    out = responder.prefer_current(db, [dict(old)], scope_kw={"levels": ("public",)})
    assert [h["id"] for h in out] == [11]                                # 확인 안 된 판의 글은 근거로 끌어오지 않는다(보안 검토 12-30) — 알림만
    assert "확인된 판" in out[0]["reg_title"] and "2025-11-27" in out[0]["reg_title"] and "확인 필요" in out[0]["reg_title"]
    assert "구판" not in out[0]["reg_title"] and "효력" not in out[0]["reg_title"]       # 확인된 판을 깎지 않는다
    out = responder.prefer_current(db, [dict(new), dict(old)], scope_kw={"levels": ("public",)})
    assert [h["id"] for h in out] == [21, 11]
    assert "확인 전 판" in out[0]["reg_title"] and "관리자 등록 판이 아님" not in out[0]["reg_title"] and "확인되지 않은 판" not in out[0]["reg_title"]
    assert "확인된 판" in out[1]["reg_title"]


def test_unconfirmed_later_version_cannot_displace_confirmed_one(tmp_path):
    """확인 안 된 늦은 판(날짜만 늦추고 이력은 이은 꾸민 판)이 확인된 판을 밀어내지 못한다 — 기준 판·바꿔 끼우기·「구판」 표시는 확인된 판 기준."""
    from zzaimy.app import responder
    db, chunks = _setup(tmp_path)
    g = rr.registry(db, *rr.shared_where(db))[0]
    assert rr.trusted_ref(g)["id"] == 1
    out = responder.prefer_current(db, [dict(chunks[0])], scope_kw={"levels": ("public",)})
    assert out[0]["id"] == 11                                            # 확인된 판 조각은 그대로 첫째, 빼거나 바꿔 끼우지 않는다
    assert all("현행 판" not in h["reg_title"] and "구판" not in h["reg_title"] for h in out)
    # 사업 문서 색인의 같은 규정 사본도 확인된 판과 견준다(확인 안 된 판을 「현행 판」 이라 부르지 않는다)
    assert rr.rule_copy(db, "영남이공대학교 학사학위 전공심화과정 운영 규정 · 2012년 2월 23일", "제1조") is None


def test_unrelated_untrusted_upload_still_cannot_take_over(tmp_path):
    """이력을 잇지 못한 믿지 못할 새 판(날짜만 늦은 다른 글)은 현행이 되지 못한다 — 올린 곳을 판 순서에 쓰지 않더라도 이 관문은 남는다."""
    db, _ = _setup(tmp_path)
    with db._conn() as c:
        c.execute("UPDATE documents SET masked_text = ? WHERE id = 2", ("학과장회 통과일자 : 2025년 11월 27일\n" + "전혀 다른 글이다. " * 200,))
    rr._CACHE.clear()
    g = rr.registry(db, *rr.shared_where(db))[0]
    assert g["current"]["id"] == 1
    assert rr.superseded(db, 1) is None and rr.superseded(db, 2)["why"] == "확인 필요"


def test_order_number_decides_when_dates_missing():
    assert rr.order_of("대학 재정지원사업 관리운영에 관한 규정(교육부 훈령 제381호)") == 381
    assert rr.order_of("대학 재정지원사업 관리운영에 관한 규정", "[시행 2021. 2. 1.] [교육부훈령 제366호, 2021. 2. 1., 제정]") == 366
    assert rr.order_of("학칙", "제3조 다음 각 호의 1. 제2호에 해당") == 0            # 훈령·고시가 아닌 「제N호」 는 호수가 아니다
    body = ("제1장 총 칙 제1조(목적) 이 규정은 교육부가 대학에 재정을 지원하는 사업을 효율적으로 수행하기 위해 필요한 세부사항을 규정한다. "
            "제2조(정의) 대학 재정지원사업이라 함은 교육부가 대학에 지원하는 사업을 말한다. ") * 4
    rows = [
        {"id": 1, "filename": "법제처 1 국가법령정보센터 대학 재정지원사업 관리운영에 관한 규정", "trusted": 1,
         "text": "법제처 1 국가법령정보센터\n[시행 2021. 2. 1.] [교육부훈령 제366호, 2021. 2. 1., 제정]\n" + body
         + "제20조(협약 해지) 협약 해지 최종 확정 통보일로부터 30일 이내에 정산보고서를 제출한다."},
        {"id": 2, "filename": "대학 재정지원사업 관리운영에 관한 규정(교육부 훈령 제381호)", "trusted": 1,
         "text": "교육부 훈령 제381호 대학 재정지원사업 관리운영에 관한 규정\n" + body
         + "제20조(협약 해지) 협약 해지 최종 확정 통보일로부터 3개월 이내에 정산보고서를 제출한다."},
    ]
    regs = rr.build(rows)
    assert len(regs) == 1                                                # 쪽 머리가 붙은 이름도 같은 규정
    g = regs[0]
    assert g["current"]["id"] == 2 and {v["id"]: v["status"] for v in g["versions"]} == {2: "현행", 1: "구판"}


def test_prefer_current_swaps_by_order_number(monkeypatch):
    from types import SimpleNamespace
    from zzaimy.app import responder
    cur = {"id": 2, "latest": "", "order": 381, "why": "구판", "of": "2021-02-01", "of_order": 366, "trusted": True}
    monkeypatch.setattr(rr, "superseded", lambda db, i: cur if i == 1 else None)
    monkeypatch.setattr(rr, "old_parts", lambda db, i: [])
    twin = {"id": 21, "doc_id": 2, "reg_title": "재정지원사업 규정", "heading": "제20조(협약 해지)",
            "content": "협약 해지 최종 확정 통보일로부터 3개월 이내에 정산보고서를 제출한다."}
    old = {"id": 11, "doc_id": 1, "reg_title": "재정지원사업 규정", "heading": "제20조(협약 해지)",
           "content": "협약 해지 최종 확정 통보일로부터 30일 이내에 정산보고서를 제출한다."}
    db = SimpleNamespace(list_regulation_chunks=lambda **kw: [twin])
    out = responder.prefer_current(db, [old], scope_kw={"levels": ("public",)})
    assert [h["id"] for h in out] == [21] and "제381호" in out[0]["reg_title"]


def test_portal_page_header_dropped_from_rule_key():
    from zzaimy.app.regulation_register import rule_key
    assert rule_key("법제처 1 국가법령정보센터 대학 재정지원사업 관리운영에 관한 규정") == rule_key(
        "대학 재정지원사업 관리운영에 관한 규정(교육부 훈령 제381호)")


def test_answer_rules_pick_latest_version_not_source():
    from zzaimy.app import responder
    for p in (responder._SYSTEM, responder._SYSTEM_STUDENT):
        assert "시행일" in p and "호수" in p and "옛 판" in p
    assert "법제처" in responder._SYSTEM and "위임 문구" in responder._SYSTEM


def test_version_order_is_transitive_when_orders_mixed():
    """호수 있는 판·없는 판이 섞인 묶음은 날짜로만 — 어떤 차례로 넣어도 같은 순서(보안 검토 12-30: 비교가 엇갈리면 올림 하나로 현행이 흔들린다)."""
    import itertools
    from functools import cmp_to_key
    from zzaimy.app import regulation_registry as rr
    vs = [{"id": 1, "order": 381, "latest": "2020-01-01", "draft": False}, {"id": 2, "order": 366, "latest": "2023-01-01", "draft": False},
          {"id": 3, "order": 0, "latest": "2021-06-01", "draft": False}]
    rr.orders_or_dates(vs)
    outs = {tuple(v["id"] for v in sorted(p, key=cmp_to_key(rr.newer), reverse=True)) for p in itertools.permutations(vs)}
    assert outs == {(2, 3, 1)}


def test_untrusted_upload_cannot_change_trusted_order():
    """믿을 판 381호(날짜 없음)·366호(날짜 있음) 사이 순서는 호수 없는 믿지 못할 판을 올려도 그대로 — 381호가 앞(보안 검토 12-30)."""
    from zzaimy.app import regulation_registry as rr
    def cmp(a, b):
        return rr.newer(a, b) or (a["id"] > b["id"]) - (a["id"] < b["id"])
    t381 = {"id": 1, "order": 381, "latest": "", "draft": False, "trusted": True}
    t366 = {"id": 2, "order": 366, "latest": "2021-03-01", "draft": False, "trusted": True}
    u = {"id": 3, "order": 0, "latest": "2026-01-01", "draft": False, "trusted": False}
    big = {"id": 4, "order": 99999, "latest": "", "draft": False, "trusted": False}
    for extra in ([], [u], [big], [u, big]):
        vs = rr.orders_or_dates([dict(x) for x in (t366, t381, *extra)])
        ids = [v["id"] for v in rr.ranked(vs, cmp) if v["trusted"]]
        assert ids == [1, 2]
    assert rr.newer(big, t381) == 0 and rr._order_vs(big, t381) == 0       # 무리가 다르면 호수로 앞서지 못한다(날짜 없음 → 가릴 수 없음)


def test_dated_untrusted_cannot_pass_undated_trusted_head():
    """믿을 판 381호(날짜 없음)가 앞일 때 날짜 적힌 믿지 못할 판이 그 앞에 서지 못한다 — 장부 현행도 381호(보안 검토 12-30)."""
    from zzaimy.app import regulation_registry as rr
    def cmp(a, b):
        return ((not a["draft"]) - (not b["draft"])) or rr.newer(a, b) or (a["id"] > b["id"]) - (a["id"] < b["id"])
    t381 = {"id": 1, "order": 381, "latest": "", "draft": False, "trusted": True, "_dates": set(), "_grams": set()}
    t366 = {"id": 2, "order": 366, "latest": "2021-03-01", "draft": False, "trusted": True, "_dates": {"2021-03-01"}, "_grams": set()}
    for d in ("2019-01-01", "2026-01-01"):
        u = {"id": 3, "order": 0, "latest": d, "draft": False, "trusted": False, "_dates": {d}, "_grams": set()}
        vs = rr.ranked(rr.orders_or_dates([dict(t366), dict(t381), u]), cmp)
        assert vs[0]["id"] == 1
        assert vs[rr._pick_current(vs)]["id"] == 1
    assert rr._follows({"latest": "2026-01-01", "_dates": {"2026-01-01"}, "_grams": set()}, {"latest": "", "_dates": set(), "_grams": set()}) is False
