"""캡스톤 5절(12-07): 붙을 표 없는 표 제목 줄·양식 안내 베끼기·겹 번호."""
from zzaimy.app import webhwp_dress as wd
from zzaimy.app import webhwp_write as ww
from zzaimy.app.webhwp_agent import drop_guide_echo

GUIDE = "※ 반드시 작품 완성 사진 및 실제 운영 사진(제작하는 모습 등) 첨부해주시기 바랍니다."


def test_guide_echo_lines_removed():
    t = "<표> 참여학생 인적사항\n\n> ※ 반드시 작품 완성 사진 및 실제 운영 사진(제작하는 모습 등) 첨부해주시기 바랍니다."
    assert "반드시" not in drop_guide_echo(t, GUIDE)
    assert drop_guide_echo("가) 사진 2장을 붙임", GUIDE) == "가) 사진 2장을 붙임"


def test_orphan_caption_dropped_and_double_number_stripped():
    items, look = wd.dress_items(ww.parse_body("<표> 참여학생 인적사항\n가) 본문 한 줄"))
    txt = "\n".join(str(v) for k, v in items if k == "text")
    assert "참여학생 인적사항" not in txt and "본문 한 줄" in txt
    items, look = wd.dress_items(ww.parse_body("설명\n<표> 표 1. 국고사업 현황\n| 구분 | 수치 |\n|---|---|\n| 규모 | 19조 |"))
    caps = [str(v) for k, v in items if k == "text" and str(v).startswith("<표")]
    assert caps and caps[0].endswith("국고사업 현황") and "표 1." not in caps[0]
    items, _ = wd.dress_items(ww.parse_body("<표 3>에서 보듯 늘었다"))
    assert "보듯" in "\n".join(str(v) for k, v in items)


def test_year_mismatch_hint():
    from zzaimy.app.webhwp_agent import year_mismatch
    t = "가) 운영기간은 2025. 09. 01. ~ 2025. 12. 15.(3개월)이며"
    assert "2025" in year_mismatch(t, "[2조] 2026 캡스톤디자인 결과보고서 (2).hwpx")
    assert year_mismatch(t, "2025 캡스톤디자인 결과보고서") == ""
    assert year_mismatch("2023 회계연도 재정지원 19조", "2026 결과보고서") == ""          # 일자 꼴이 아니면 묻지 않는다
    assert year_mismatch("2026. 03. 02. 시작, 2025. 12. 준비", "2026 결과보고서") == ""   # 올해 일자가 함께 있으면 묻지 않는다
