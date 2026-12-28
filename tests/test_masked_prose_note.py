"""수치 관문이 가린 자리가 본문 문장을 깨면 짚는다(12-29 v4 1230 요청 9·11)."""
from zzaimy.app.webhwp_agent import masked_prose_note


def test_points_broken_prose_sentences():
    body = ("특성화 학과 선정은 약 [확인 필요] 단계적 절차와 의견수렴을 통해 완료함\n"
            "| 계열 | 정원 비중 |\n|---|---|\n| 공학 | [확인 필요] |\n")
    note = masked_prose_note(body)
    assert "깨진 문장" in note and "1곳" in note and "약 [확인 필요] 단계적" in note


def test_table_cells_only_is_quiet():
    assert masked_prose_note("| 계열 | 정원 비중 |\n|---|---|\n| 공학 | [확인 필요] |\n") == ""
    assert masked_prose_note("확인할 것이 없는 문장") == ""
