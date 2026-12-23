"""우리 글 체계 색(남색 안내 글 등)은 「서식 규격 밖 글자」 가 아니다(12-23 v4 재회차 요청 24)."""
import io
import zipfile

from zzaimy.app import webhwp_lint as wl


def _pkg(color: str, italic: bool = False) -> bytes:
    it = "<hh:italic/>" if italic else ""
    hdr = (f'<hh:head><hh:charPr id="7" height="1100" textColor="{color}">{it}</hh:charPr>'
           f'<hh:charPr id="8" height="1100" textColor="#0000FF"></hh:charPr></hh:head>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Contents/header.xml", hdr)
    return buf.getvalue()


def test_house_colors_are_not_off_style_but_sample_blue_is():
    assert wl._off_chars(_pkg("#1F3864")) == {"8"}
    assert wl._off_chars(_pkg("#1F3864", italic=True)) == {"7", "8"}
