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
