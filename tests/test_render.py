

def test_row_texts_keep_interior_blank_cells_in_place():
    """행 가운데 빈 칸은 빈 자리로 — 빼면 뒤 값이 앞 열로 당겨진다(12-26 v4 1226 요청 16 정원 감축 총괄표)."""
    from zzaimy.app import render as rd
    d = {"n_rows": 2, "n_cols": 6, "cells": [[0, 0, 1, 1, 0, "감축"], [0, 1, 1, 1, 0, "감축"], [0, 2, 1, 1, 0, ""], [0, 3, 1, 1, 0, "70명"],
                                            [0, 4, 1, 1, 0, "0명"], [0, 5, 1, 1, 0, "0명"], [1, 0, 1, 3, 0, "합계"], [1, 3, 1, 1, 0, "5"],
                                            [1, 4, 1, 1, 0, ""], [1, 5, 1, 1, 0, ""]],
         "text": "감축 | 감축 | 70명 | 0명 | 0명"}
    assert rd.render_table_text(d, keep_blanks=True).split("\n") == ["감축 | 감축 |  | 70명 | 0명 | 0명", "합계 | 5"]
    assert rd.render_table_text(d).split("\n")[0] == "감축 | 감축 | 70명 | 0명 | 0명"      # 넣을 때 글(가리기 대상)은 옛 꼴
    import json
    d["text"] = rd.render_table_text(d)
    assert rd.table_text(json.dumps(d), keep_blanks=True).split("\n")[0] == "감축 | 감축 |  | 70명 | 0명 | 0명"   # 읽을 때는 빈 자리 살림
    assert rd.table_text(json.dumps(d)) == d["text"]                 # 넣는 길(가리기 전)은 옛 꼴
    # 저장 글만 가려진 조각(칸과 내용이 다름)은 저장 글 그대로 — 칸에서 다시 그리면 가린 것이 풀린다
    d2 = {"n_rows": 1, "n_cols": 3, "cells": [[0, 0, 1, 1, 0, "성명"], [0, 1, 1, 1, 0, ""], [0, 2, 1, 1, 0, "홍길동"]], "text": "성명 | [KR_NAME]"}
    assert rd.table_text(json.dumps(d2), keep_blanks=True) == "성명 | [KR_NAME]"
    # 큰 병합 칸이 겹쳐도 일이 표 크기에 비례
    big = {"n_rows": 3, "n_cols": 3, "cells": [[0, 0, 10 ** 6, 10 ** 6, 0, "x"]] * 500}
    assert rd.render_table_text(big, keep_blanks=True).startswith("x")


def test_ingest_md_path_keeps_flat_rows_for_masking():
    """넣는 길(가리기 전 글)은 빈 칸을 뺀 꼴 — 「성명 |  | 홍길동」 이면 라벨 뒤 이름 가리기가 놓친다(보안 점검 12-26)."""
    from zzaimy.app.pipeline import DocumentProcessor as P
    assert P._md_to_text("| 성명 | | 홍길동 |\n|---|---|---|\n| 학번 | | 2437030 |") == "성명 | 홍길동\n학번 | 2437030"


def test_blank_slots_skip_rows_with_person_labels():
    """사람 정보 라벨이 든 행은 빈 자리 없이 — 밖으로 보낼 때 라벨 뒤 가리기가 놓치지 않게(보안 점검 12-26)."""
    import json
    from zzaimy.app import render as rd
    from zzaimy.ingest import pii
    d = {"n_rows": 2, "n_cols": 3, "cells": [[0, 0, 1, 1, 0, "성명"], [0, 1, 1, 1, 0, ""], [0, 2, 1, 1, 0, "홍길동"],
                                            [1, 0, 1, 1, 0, "감축"], [1, 1, 1, 1, 0, ""], [1, 2, 1, 1, 0, "70명"]]}
    d["text"] = rd.render_table_text(d)
    assert rd.table_text(json.dumps(d), keep_blanks=True).split("\n") == ["성명 | 홍길동", "감축 | 70명"]   # 사람 라벨 든 표는 통째로
    for w in (*pii._NAME_LABELS, *pii._TITLES):
        assert rd._PII_ROW.search(w) and rd._pii_label_cell(w) and rd._pii_label_cell(" ".join(w)), w


def test_masker_collapses_blank_cells_and_table_gate():
    """밖으로 보낼 때 가리기는 빈 칸 자리를 접은 뒤 탐지 — 「성명 |  | 홍길동」·머리 행 다음 값 행(보안 점검 12-26)."""
    import json
    from zzaimy.app import render as rd
    from zzaimy.ingest import pii
    assert pii.collapse_blank_cells("성명 |  |  | 홍길동") == "성명 | 홍길동"
    m = pii.PiiMasker()
    out, _ = m.mask(pii.RawDocument(doc_id="t", text="성명 |  | 홍길동"))
    assert "홍길동" not in out.text
    tok, vault = m.tokenize("담당자 |  | 김철수")
    assert "김철수" not in tok
    # 머리 행에 사람 라벨이 있으면 표 전체를 빈 자리 없이
    d = {"n_rows": 2, "n_cols": 3, "cells": [[0, 0, 1, 1, 0, "구분"], [0, 1, 1, 1, 0, ""], [0, 2, 1, 1, 0, "성명"],
                                            [1, 0, 1, 1, 0, "1"], [1, 1, 1, 1, 0, ""], [1, 2, 1, 1, 0, "홍길동"]]}
    d["text"] = rd.render_table_text(d)
    assert "|  |" not in rd.table_text(json.dumps(d), keep_blanks=True)


def test_outbound_vault_collapses_blank_cells():
    """밖으로 보내는 가림(Vault.mask)도 빈 칸 자리를 접은 뒤 탐지(보안 점검 12-26)."""
    from zzaimy.generate import outbound
    v = outbound.Vault()
    out = v.mask("성명 |  | 홍길동")
    assert "홍길동" not in out


def test_table_keeps_blanks_when_label_is_only_inside_a_name():
    """표 전체 빈 자리 빼기는 사람 라벨 칸일 때만 — 「·교수학습지원센터」 의 「교수」 로 사업 표 전체를 접어 예산 값이 앞 열로
    당겨졌다(12-28 v4 1229 요청 24). 라벨 칸·띄어 쓴 라벨 낱말은 지금처럼 통째로 접는다."""
    import json
    from zzaimy.app import render as rd
    d = {"n_rows": 2, "n_cols": 4, "cells": [[0, 0, 1, 1, 0, "세부프로그램"], [0, 1, 1, 1, 0, "주관부서"], [0, 2, 1, 1, 0, "추진 내용 및 방법"], [0, 3, 1, 1, 0, "소요예산 (천원)"],
                                            [1, 0, 1, 1, 0, "AI 역량강화 특강"], [1, 1, 1, 1, 0, "·교수학습지원센터"], [1, 2, 1, 1, 0, ""], [1, 3, 1, 1, 0, "65,000"]]}
    d["text"] = rd.render_table_text(d)
    assert rd.table_text(json.dumps(d), keep_blanks=True).split("\n")[1] == "AI 역량강화 특강 | ·교수학습지원센터 |  | 65,000"
    for head in ("담당 교수", "지도교수", "연락처(휴대폰)", "전화번호", "성명: 홍길동"):
        d2 = json.loads(json.dumps(d))
        d2["cells"][2][5] = head
        d2["text"] = rd.render_table_text(d2)
        assert "|  |" not in rd.table_text(json.dumps(d2), keep_blanks=True), head
