"""자료 표보다 행이 크게 모자란 작업본 표 짚기 (v4 1230 요청 5: 교원 현황 37행 → 3행)."""
from zzaimy.app import doc_review as dr

HEAD = "연번 | 구분 | 성명<br>(연구자번호) | 소속학부(과) | 직위 | 전공 | 주요경력"


def _src(n, start=1):
    return "\n".join(f"{i} | 참여교수 | 김○{i} | 기계과 | 교수 | 기계 | 회사{i}" for i in range(start, start + n))


def _work(n):
    head = ["연번", "구분", "성명 (연구자번호)", "소속학부(과)", "직위", "전공", "주요경력"]
    return [head] + [[str(i), "참여교수", f"김○{i}", "기계과", "교수", "기계", f"회사{i}"] for i in range(1, n + 1)]


def test_flags_table_with_few_rows_and_sums_split_source():
    texts = [("자료 교원", f"표3\n{HEAD}\n{_src(18)}\n\n표4\n{HEAD}\n{_src(19, 19)}")]
    out = dr.short_source_tables([("3-2. 교원 현황", 10, _work(3))], texts)
    assert out and "37행" in out[0] and "표10" in out[0]


def test_full_table_passes():
    texts = [("자료 교원", f"표3\n{HEAD}\n{_src(37)}")]
    assert dr.short_source_tables([("3-2. 교원 현황", 10, _work(36))], texts) == []


def test_unrelated_header_and_small_source_pass():
    texts = [("자료", f"표1\n가 | 나 | 다 | 라 | 마\n" + "\n".join("a | b | c | d | e" for _ in range(20)))]
    assert dr.short_source_tables([("x", 1, _work(2))], texts) == []
    texts = [("자료 교원", f"표3\n{HEAD}\n{_src(4)}")]
    assert dr.short_source_tables([("x", 1, _work(1))], texts) == []


def test_unit_only_cells_are_flagged_as_empty():
    rows = [["학생 수", "교직원 수", "편제정원", "재학생"], ["명", "명", "명", "명"]]
    out = dr.unit_slot_tables([("1. 대학 현황", 7, rows)])
    assert out and "4곳" in out[0] and "표7" in out[0]
    assert dr.unit_slot_tables([("1. 대학 현황", 7, [rows[0], ["4,971명", "명", "1,660명", "150명"]])]) == []
