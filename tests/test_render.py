

def test_row_texts_keep_interior_blank_cells_in_place():
    """행 가운데 빈 칸은 빈 자리로 — 빼면 뒤 값이 앞 열로 당겨진다(12-26 v4 1226 요청 16 정원 감축 총괄표)."""
    from zzaimy.app import render as rd
    d = {"n_rows": 2, "n_cols": 6, "cells": [[0, 0, 1, 1, 0, "감축"], [0, 1, 1, 1, 0, "감축"], [0, 2, 1, 1, 0, ""], [0, 3, 1, 1, 0, "70명"],
                                            [0, 4, 1, 1, 0, "0명"], [0, 5, 1, 1, 0, "0명"], [1, 0, 1, 3, 0, "합계"], [1, 3, 1, 1, 0, "5"],
                                            [1, 4, 1, 1, 0, ""], [1, 5, 1, 1, 0, ""]],
         "text": "감축 | 감축 | 70명 | 0명 | 0명"}
    assert rd.render_table_text(d).split("\n") == ["감축 | 감축 |  | 70명 | 0명 | 0명", "합계 | 5"]
    import json
    assert rd.table_text(json.dumps(d)).split("\n")[0] == "감축 | 감축 |  | 70명 | 0명 | 0명"   # 저장된 옛 글보다 칸에서 다시
