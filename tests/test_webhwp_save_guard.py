"""깨진 XML 한글 파일은 저장하지 않는다(webhwp.broken_xml, 12-09)."""
import io
import zipfile

from zzaimy.app import webhwp


def _zip(sec: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", sec)
    return buf.getvalue()


def test_broken_xml_detects_mismatched_tag():
    assert webhwp.broken_xml(_zip("<a><b></a>")).startswith("Contents/section0.xml")
    assert webhwp.broken_xml(_zip("<a><b/></a>")) == ""
