"""양식이 일부 단계 본문 견본을 둔 절에서 기관 프로필은 크기를 바꾸지 않는다(12-07 캡스톤: 「(1)」 만 13pt)."""
import io
import re
import zipfile

from zzaimy.app import house_profile as hp

HDR = ('<hh:head xmlns:hh="h"><hh:refList><hh:charProperties itemCnt="1">'
       '<hh:charPr id="7" height="1000" textColor="#000000"><hh:fontRef hangul="0"/></hh:charPr>'
       '</hh:charProperties></hh:refList></hh:head>')
SEC = ('<hs:sec xmlns:hs="s" xmlns:hp="p"><hp:p id="11" paraPrIDRef="0"><hp:run charPrIDRef="7"><hp:t>(1) 본문 한 줄은 길게 이어지는 문장임</hp:t></hp:run></hp:p></hs:sec>')


def _zip():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("Contents/header.xml", HDR)
        z.writestr("Contents/section0.xml", SEC)
    return b.getvalue()


def _sizes(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    h, x = z.read("Contents/header.xml").decode(), z.read("Contents/section0.xml").decode()
    cp = re.search(r'charPrIDRef="(\d+)"', x).group(1)
    return int(re.search(rf'<hh:charPr\b[^>]*\bid="{cp}"[^>]*\bheight="(\d+)"', h).group(1))


def test_keep_form_size_when_form_set_other_levels(monkeypatch):
    prof = {"roles": {"body": {"font": "가상체", "pt": 13.0}, "item": {"font": "가상체", "pt": 13.0}}}
    monkeypatch.setattr(hp, "role_of", lambda t: "body")
    monkeypatch.setattr(hp, "style", lambda p, r: p["roles"].get(r))
    out = hp.apply_to(_zip(), ["11"], prof=prof, skip_marks={"1)"})
    assert _sizes(out) == 1000
    out2 = hp.apply_to(_zip(), ["11"], prof=prof, skip_marks=set())
    assert _sizes(out2) == 1000                                       # 글 꼴 역할은 늘 크기 그대로(같은 단계 줄이 길이로 갈리지 않게)
