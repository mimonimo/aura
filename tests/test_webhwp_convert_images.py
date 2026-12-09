"""변환 저장에 그림을 함께 보낸다(webhwp_convert._images, 12-09) — 문서 데이터만 보내면 그림이 빠졌다."""
import json
from types import SimpleNamespace

from zzaimy.app import webhwp_convert as wc


class _Http:
    def __init__(self):
        self.urls = []

    def get(self, url, timeout=None):
        self.urls.append(url)
        return SimpleNamespace(status_code=200, content=b"PNGDATA")


def test_images_fetches_each_bin_item():
    j = {"id": "abc", "json": json.dumps({"bi": [{"ty": "image/png", "sr": "01AA.PNG"}, {"ty": "image/bmp", "sr": "../x"}]})}
    h = _Http()
    got = wc._images(h, "http://h", j)
    assert got == [("images", ("01AA.PNG", b"PNGDATA", "application/octet-stream"))]
    assert h.urls == ["http://h/webhwpctrl/jsonimage/abc/01AA.PNG"]          # 경로 바꾸는 이름(../x)은 받지 않는다


def test_images_without_bin_list():
    assert wc._images(_Http(), "http://h", {"id": "a", "json": "{}"}) == []
