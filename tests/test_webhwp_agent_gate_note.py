from zzaimy.app import webhwp_agent as wa


def test_body_with_writer_note_in_tbd_is_sent_back():
    """빈 값 표시에 까닭을 붙인 작성자 메모는 본문에 남기지 않는다 — 「[확인 필요]」 만 두고 까닭은 끝맺음에서(12-28 회차 1228 요청 23)."""
    bad = "· 전공적응 지원: 주관부서는 교수학습센터임. [확인 필요 — 구체적 추진내용이 자료에 명시되지 않음]. 소요예산은 확인 필요."
    msg = wa._TBD_NOTE.search(bad)
    assert msg
    assert not wa._TBD_NOTE.search("· 전공적응 지원: 주관부서는 교수학습센터이며 추진내용은 [확인 필요].")
    assert not wa._TBD_NOTE.search("소요예산(확인 필요)")


def test_check_body_returns_note_message():
    out = wa.check_body("가) 추진내용: [확인 필요 — 구체적 추진내용이 자료에 명시되지 않음]", None, 32000, numbers=False)
    assert out and "작성자 메모" in out
    assert wa.check_body("가) 추진내용: [확인 필요]", None, 32000, numbers=False) is None
