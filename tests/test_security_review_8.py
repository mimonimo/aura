"""보안 검토 8차(12-28).

- 수치 관문: 숫자가 아주 많은 긴 줄에서 숫자마다 그 줄을 다시 훑지 않는다 — 시간이 줄 길이에 대략 비례해야 한다.
- 규정 바꿔 끼우기: 기준 판이 묶음 문서 조각이면 그 규정 글 안의 조각으로만, 겹침 하한(PART_MATCH_MIN) 이상일 때만 바꾼다.
  못 찾으면 옛 조각을 그대로 두고 표시만 단다.
- 폐지된 규정: 묶음 문서 조각(old_parts)·사업 문서 속 사본(rule_copy)도 「폐지」 와 폐지한 규정을 밝히고, 현행 판으로 바꾸지 않는다.
"""
from __future__ import annotations

import random
import time
from types import SimpleNamespace

from zzaimy.app import regulation_registry as rr
from zzaimy.verify import numbers as N


# ── 1. 수치 관문 시간 ──────────────────────────────────────────────────────────

def _best(fn, text, k=3):
    out = None
    for _ in range(k):
        a = time.perf_counter()
        fn(text)
        t = time.perf_counter() - a
        out = t if out is None else min(out, t)
    return out


def _row(n):
    return "| 항목 | " + " | ".join(str(1000 + i) for i in range(n)) + " |"


def _plain(n):
    return "값 " + ", ".join(f"{1000 + i}명" for i in range(n))


def test_long_line_cost_grows_linearly():
    """숫자 n 개 → 4n 개로 늘 때 시간이 4배 남짓이어야 한다(줄 길이 × 숫자 수였으면 16배 가까이). 벽시계는 넉넉하게."""
    funcs = [
        ("scaled", N.scaled_values),
        ("verify", lambda t: N.verify_numbers(t, [t])),
        ("mask", lambda t: N.mask_unsupported(t, [t[:50]], context=True)),
    ]
    for name, fn in funcs:
        for make in (_row, _plain):
            # 병렬 시험·높은 부하에서 한 번 잰 값이 튀어 자주 흔들렸다 — 세 번까지 다시 재어 한 번이라도 선형이면 통과
            # (제곱이면 매번 16배 가까이 나오므로 다시 재도 걸린다)
            for _try in range(3):
                small, big = _best(fn, make(2000)), _best(fn, make(8000))
                if big <= 8 * small + 0.1:
                    break
            assert big < 20, (name, make.__name__, big)
            assert big <= 8 * small + 0.1, (name, make.__name__, small, big)


def test_piped_before_matches_slice_rule():
    """줄 모양 기억으로 본 「숫자 앞이 「|」 로 시작하는 표 줄인가」 가 예전 자르기 판정과 같다."""
    rnd = random.Random(8)
    for _ in range(200):
        text = "".join(rnd.choice(" |\n\t1a") for _ in range(rnd.randint(0, 40)))
        for pos in range(len(text) + 1):
            ls = text.rfind("\n", 0, pos) + 1
            assert N._piped_before(text, pos) == text[ls:pos].lstrip().startswith("|"), (text, pos)
            le = text.find("\n", pos)
            line = text[ls:len(text) if le < 0 else le]
            shape = N._line_shape(text, pos)
            assert (shape[3], shape[4]) == (line.lstrip().startswith("|"), line.count(" | ") >= 2)


def test_scaled_values_unchanged_for_tables():
    ev = "(단위: 천원)\n| 구분 | 금액(천원) |\n| --- | --- |\n| 홍보비 | 9,800 |\n\n총 사업비 1,200 은 별도."
    assert "9800000" in N.scaled_values(ev)


# ── 2·3. 규정 바꿔 끼우기·폐지 ────────────────────────────────────────────────

_A_BODY = ("제1조(목적) 이 규정은 사업단의 조직과 운영에 필요한 사항을 정함을 목적으로 한다. "
           "제5조(단장) 단장은 부교수 이상의 교원 중에서 총장이 임명하며 임기는 2년으로 하되 연임할 수 있다. "
           "제8조(사업추진위원회) 위원회는 위원장을 포함한 20인 이내의 위원으로 구성한다. ") * 3
_B5 = "제5조(위원장) 위원장은 부교수 이상의 교원 중에서 총장이 임명하며 임기는 1년으로 하되 연임할 수 있다."
_B_BODY = ("제1조(목적) 이 지침은 교육과정 편성에 필요한 사항을 정한다. " + _B5 + " " + "교육과정은 학기 단위로 편성한다. " * 20)
_BUNDLE = (f"영남이공대학교 사업단 규정\n학과장회 통과일자 : 2024년 3월 1일\n{_A_BODY}\n\n"
           f"영남이공대학교 교육과정 운영 지침\n교무위원회 통과일자 : 2024년 3월 1일\n{_B_BODY}")


class _Conn:
    def __init__(self, texts):
        self.texts = texts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=()):
        i = int(args[0])
        return SimpleNamespace(fetchone=lambda: (self.texts[i],) if i in self.texts else None)


def _db(texts, chunks):
    return SimpleNamespace(_conn=lambda: _Conn(texts), list_regulation_chunks=lambda **kw: chunks)


def test_part_chunks_keeps_only_that_rules_chunks():
    a5 = {"id": 51, "doc_id": 7, "heading": "제5조(단장)", "content": "단장은 부교수 이상의 교원 중에서 총장이 임명하며 임기는 2년으로 하되 연임할 수 있다."}
    b5 = {"id": 52, "doc_id": 7, "heading": "제5조(위원장)", "content": _B5}
    db = _db({7: _BUNDLE}, [])
    assert rr.part_chunks(db, 7, "영남이공대학교 사업단 규정", [a5, b5]) == [a5]
    assert rr.part_chunks(db, 7, "영남이공대학교 교육과정 운영 지침", [a5, b5]) == [b5]
    assert rr.part_chunks(db, 7, "없는 규정", [a5, b5]) == []                      # 모르면 비운다(바꾸지 않음)
    assert rr.part_chunks(SimpleNamespace(), 7, "영남이공대학교 사업단 규정", [a5]) == []   # 글을 못 읽어도


def test_prefer_current_part_ref_does_not_swap_to_other_rule(monkeypatch):
    """기준 판이 묶음 문서(7)의 「사업단 규정」 조각 — 그 파일에 다른 규정의 같은 「제5조」 만 있으면 바꾸지 않고 표시만."""
    from zzaimy.app import responder
    cur = {"id": 7, "latest": "2024-03-01", "why": "구판", "of": "2012-02-23", "trusted": True, "part": "영남이공대학교 사업단 규정"}
    monkeypatch.setattr(rr, "superseded", lambda db, i: cur if i == 1 else None)
    monkeypatch.setattr(rr, "old_parts", lambda db, i: [])
    hit = {"id": 5, "doc_id": 1, "reg_title": "사업단 규정", "heading": "제5조(단장)",
           "content": "단장은 부교수 이상의 교원 중에서 총장이 임명하며 임기는 1년으로 하되 연임할 수 있다."}
    b5 = {"id": 52, "doc_id": 7, "reg_title": "규정 모음", "heading": "제5조(위원장)", "content": _B5}
    assert rr.counterpart(hit, [b5]) is b5                                       # 문턱 없이 고르면 다른 규정 조항이 짝이 된다
    out = responder.prefer_current(_db({7: _BUNDLE}, [b5]), [hit], scope_kw={"levels": ("public",)})
    assert [h["id"] for h in out] == [5] and "구판" in out[0]["reg_title"]
    a5 = {"id": 51, "doc_id": 7, "reg_title": "규정 모음", "heading": "제5조(단장)",
          "content": "단장은 부교수 이상의 교원 중에서 총장이 임명하며 임기는 2년으로 하되 연임할 수 있다."}
    out = responder.prefer_current(_db({7: _BUNDLE}, [b5, a5]), [hit], scope_kw={"levels": ("public",)})
    assert [h["id"] for h in out] == [51] and "현행 판" in out[0]["reg_title"]   # 그 규정 글 안의 같은 조항이면 바꾼다


def _repeal_rows():
    bundle = ("사이버강좌 운영 지침\n학과장회 통과일자 : 2012년 3월 1일\n제1조(목적) 이 지침은 사이버강좌 운영에 필요한 사항을 정한다. "
              + "사이버강좌는 학기마다 개설한다. " * 20 + "\n\n"
              "교육과정 운영 지침\n교무위원회 통과일자 : 2012년 3월 1일\n제1조(목적) 이 지침은 교육과정 편성에 필요한 사항을 정한다. "
              + "교육과정은 학기 단위로 편성한다. " * 20)
    return bundle, [
        {"id": 1, "filename": "4-1 사이버강좌 운영 지침.hwp", "trusted": 1,
         "text": "사이버강좌 운영 지침\n부칙 (2015. 3. 1.)\n제1조(목적) " + "사이버강좌는 학기마다 개설한다. " * 20},
        {"id": 2, "filename": "학사 지침 모음.hwp", "trusted": 1, "text": bundle},
        {"id": 3, "filename": "4-2 원격수업 운영 규정.hwp", "trusted": 1,
         "text": "원격수업 운영 규정\n부칙 (2021. 3. 1.)\n제3조 이 규정의 시행과 동시에 사이버강좌 운영 지침은 폐지한다."},
        {"id": 4, "filename": "4-3 교육과정 운영 지침.hwp", "trusted": 1,
         "text": "교육과정 운영 지침\n부칙 (2020. 3. 1.)\n제1조(목적) " + "교육과정은 학기 단위로 편성한다. " * 20},
    ]


def test_repealed_rule_is_marked_in_bundle_parts_and_copies(monkeypatch):
    bundle, rows = _repeal_rows()
    regs = rr.build(rows)
    assert next(g for g in regs if g["name"] == "사이버강좌 운영 지침")["repealed_by"]["id"] == 3
    monkeypatch.setattr(rr, "shared_where", lambda db: ("", []))
    monkeypatch.setattr(rr, "registry", lambda db, where="", args=None: regs)
    parts = rr.old_parts(None, 2)
    rep = [p for p in parts if p["part"] == "사이버강좌 운영 지침"]
    assert len(rep) == 1 and rep[0]["why"] == "폐지" and rep[0]["by"]["id"] == 3
    assert {p["why"] for p in parts if p["part"] == "교육과정 운영 지침"} == {"구판"}   # 폐지 아닌 규정은 예전대로
    c = rr.rule_copy(None, "사이버강좌 운영 지침 · 2012년 3월 1일.hwp", "제1조(목적)")
    assert c and c["why"] == "폐지" and c["by"]["id"] == 3


def test_prefer_current_marks_repealed_bundle_part(monkeypatch):
    from zzaimy.app import responder
    bundle, rows = _repeal_rows()
    regs = rr.build(rows)
    monkeypatch.setattr(rr, "shared_where", lambda db: ("", []))
    monkeypatch.setattr(rr, "registry", lambda db, where="", args=None: regs)
    monkeypatch.setattr(rr, "superseded", lambda db, i: None)
    cur1 = {"id": 11, "doc_id": 1, "reg_title": "사이버강좌 운영 지침", "heading": "제1조(목적)",
            "content": "사이버강좌는 학기마다 개설한다. " * 5}
    hit = {"id": 21, "doc_id": 2, "reg_title": "학사 지침 모음", "heading": "제1조(목적)",
           "content": "이 지침은 사이버강좌 운영에 필요한 사항을 정한다. " + "사이버강좌는 학기마다 개설한다. " * 4}
    out = responder.prefer_current(_db({2: bundle}, [cur1]), [hit], scope_kw={"levels": ("public",)})
    assert [h["id"] for h in out] == [21] and "폐지" in out[0]["reg_title"] and "원격수업 운영 규정" in out[0]["reg_title"]


def test_label_rule_copies_says_repealed(monkeypatch):
    from zzaimy.app import responder
    monkeypatch.setattr(rr, "rule_named", lambda f: True)
    monkeypatch.setattr(rr, "rule_copy", lambda db, f, t="": {"name": "사이버강좌 운영 지침", "why": "폐지",
                                                                "by": {"name": "원격수업 운영 규정", "id": 3, "date": "2021-03-01"}})
    rows = [(9, "사이버강좌 운영 지침.hwp")]
    db = SimpleNamespace(_conn=lambda: _ListConn(rows))
    out = responder.label_rule_copies(db, [{"doc_id": 9, "path": ["p"]}])
    assert "폐지" in out[0]["path"][-1] and "현행" not in out[0]["path"][-1]


class _ListConn:
    def __init__(self, rows):
        self.rows = rows

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=()):
        return SimpleNamespace(fetchall=lambda: self.rows)
