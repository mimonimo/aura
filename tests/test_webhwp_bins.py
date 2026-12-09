"""변환이 잃은 그림 연결 되살리기(webhwp_bins.relink, 12-09 캡스톤 표지 휘장)."""
import io
import zipfile

from zzaimy.app import webhwp_bins as wb


def _png(w, h):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "blue").save(buf, "BMP")
    return buf.getvalue()


def _hwpx(dim):
    pic = (f'<hp:pic id="1"><hc:img binaryItemIDRef="" bright="0"/>'
           f'<hp:imgDim dimwidth="{dim[0]}" dimheight="{dim[1]}"/></hp:pic>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", f"<hs:sec><hp:p><hp:run>{pic}</hp:run></hp:p></hs:sec>")
        z.writestr("Contents/content.hpf", "<opf:package><opf:manifest></opf:manifest></opf:package>")
    return buf.getvalue()


def test_relink_matches_by_pixel_size(monkeypatch):
    monkeypatch.setattr(wb, "hwp_bins", lambda data: [("bmp", _png(233, 212)), ("bmp", _png(50, 50))])
    out, n = wb.relink(b"hwp", _hwpx((17460, 15900)))
    assert n == 1
    z = zipfile.ZipFile(io.BytesIO(out))
    sec = z.read("Contents/section0.xml").decode()
    assert 'binaryItemIDRef="image1"' in sec
    assert "BinData/image1.png" in z.namelist()
    assert 'href="BinData/image1.png"' in z.read("Contents/content.hpf").decode()


def test_relink_leaves_ambiguous_or_unmatched(monkeypatch):
    monkeypatch.setattr(wb, "hwp_bins", lambda data: [("bmp", _png(233, 212)), ("bmp", _png(233, 212))])
    x = _hwpx((17460, 15900))
    assert wb.relink(b"hwp", x) == (x, 0)                 # 같은 크기 둘 — 애매하면 그대로
    monkeypatch.setattr(wb, "hwp_bins", lambda data: [("bmp", _png(400, 300))])
    assert wb.relink(b"hwp", x) == (x, 0)                 # 크기가 안 맞으면 그대로
