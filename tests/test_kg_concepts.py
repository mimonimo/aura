"""같은 뜻 묶기(graph/concepts, 12-12) — 표기만 다른 지표·단위과제는 개념 하나로, 아주 비슷한 개념끼리는 비슷한 말."""
from zzaimy.graph import concepts


def test_same_meaning_grouped_and_similar_linked():
    rows = [("ind:a:1", "indicator", "재학생 충원율"), ("ind:b:2", "indicator", "재학생충원율"), ("ind:c:3", "indicator", "재학생 충원율(%)"),
            ("ind:d:4", "indicator", "(예시)재학생 충원율"), ("ind:e:5", "indicator", "취업률"), ("ind:f:6", "indicator", "취업률(%)"),
            ("ind:g:7", "indicator", "신입생 충원율"), ("unit:1", "unit", "【작성방법】 OOO 작성"), ("ind:h:8", "indicator", "외국인 유학생 수"),
            ("ind:i:9", "indicator", "특성화 분야 재학생 충원율"), ("ind:j:10", "indicator", "특성화분야 재학생 충원율")]
    nodes, edges = concepts.plan(rows)
    by = {n[0]: n for n in nodes}
    same = [(e[0], e[1]) for e in edges if e[2] == "same_as"]
    c_re = {c for s, c in same if s in ("ind:a:1", "ind:b:2", "ind:c:3", "ind:d:4")}
    assert len(c_re) == 1 and by[c_re.pop()][3]["n_members"] == 3          # 표기만 다른 셋은 개념 하나
    assert not any(s == "ind:d:4" for s, _ in same)                        # (예시) 양식 견본은 묶지 않는다
    assert not any(s == "unit:1" for s, _ in same)                         # 양식 안내 글은 묶지 않는다
    assert not any(s == "ind:h:8" for s, _ in same)                        # 홀로인 이름은 개념을 만들지 않는다
    assert all(e[3] in ("식별자 일치", "유사도") and e[4] for e in edges)    # 관계마다 기준·근거


def test_parenthesized_qualifier_kept_and_units_respected():
    rows = [("u1", "unit", "국비 실집행내역(글로컬대학)"), ("u2", "unit", "국비 실집행내역(대학 창업교육체제 구축)"),
            ("u3", "unit", "[과제1-3] 성과지표 달성 실적"), ("u4", "unit", "성과지표 달성 실적"),
            ("i1", "indicator", "협약기업 취업률(%)"), ("i2", "indicator", "협약기업 취업률[%]"),
            ("i3", "indicator", "참여학생의 만족도(%)"), ("i4", "indicator", "참여학생의 만족도[점]")]
    nodes, edges = concepts.plan(rows)
    con = {e[0]: e[1] for e in edges if e[2] == "same_as"}
    assert con.get("u1") is None or con.get("u1") != con.get("u2")         # 괄호 안이 다르면 다른 것
    assert con["u3"] == con["u4"] and con["i1"] == con["i2"]                 # 앞 꼬리표·괄호 모양만 다르면 같은 것
    assert con.get("i3") != con.get("i4") or con.get("i3") is None
    assert not [e for e in edges if e[2] == "similar_to" and {"i3", "i4"} & {e[0], e[1]}]


def test_meaningful_brackets_kept_and_digit_variants_not_similar():
    rows = [("u1", "unit", "[가솔린 엔진 코스 ]교육일정"), ("u2", "unit", "[새시진단 코스 ]교육일정"), ("u2b", "unit", "[새시진단 코스] 교육일정"),
            ("u3", "unit", "[서식 1] 사회맞춤형 LINC+ 육성사업"), ("u4", "unit", "사회맞춤형 LINC+ 육성사업"),
            ("u5", "unit", "2025년 10월 과제추진 이행점검 체크리스트"), ("u5b", "unit", "2025년 10월 과제추진 이행점검 체크리스트"),
            ("u6", "unit", "2025년 12월 과제추진 이행점검 체크리스트"), ("u6b", "unit", "2025년 12월 과제추진 이행점검 체크리스트")]
    nodes, edges = concepts.plan(rows)
    con = {e[0]: e[1] for e in edges if e[2] == "same_as"}
    assert con.get("u1") != con["u2"] and con["u2"] == con["u2b"] and con["u3"] == con["u4"]
    assert not [e for e in edges if e[2] == "similar_to"]


def test_question_expands_to_other_spellings(monkeypatch):
    import time
    from zzaimy.graph import retrieve
    cs = {"c1": {"key": "신입생충원율", "names": ["신입생 충원율", "신입생충원율(%)"]}, "c2": {"key": "신입생충원율지수", "names": ["신입생 충원율 지수"]},
          "c3": {"key": "취업률", "names": ["취업률"]}}
    monkeypatch.setitem(retrieve._CONCEPT_CACHE, "rows", (cs, {"c1": {"c2"}, "c2": {"c1"}}))
    monkeypatch.setitem(retrieve._CONCEPT_CACHE, "at", time.time())
    got = retrieve.concept_words(None, "2025년 신입생 충원율 실적 알려 줘")
    assert {"신입생충원율", "신입생", "충원율", "지수"} <= got
    assert not retrieve.concept_words(None, "취업률 알려 줘")                 # 네 글자 안 되는 열쇠는 넓히지 않는다
