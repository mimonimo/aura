"""hwp → hwpx 변환이 잃은 그림 되살리기(12-09 캡스톤).

기안기 서버 변환(webhwp_convert.to_hwpx)은 그림 칸(hp:pic)은 옮기면서 그림 연결(hc:img binaryItemIDRef)을 비워 두는 일이 있다.
캡스톤 결과보고서 표지의 학교 휘장(원본 BinData/BIN0001.bmp, 233×212)이 처음부터 보이지 않았다. 그림 칸에는 원본 그림의
픽셀 크기(imgDim, HWPUNIT = 픽셀×75)가 남아 있으므로, 연결이 빈 칸마다 원본 hwp 의 BinData 가운데 크기가 맞는 그림을 짝지어
매니페스트에 넣고 연결을 채운다. 크기가 맞는 그림이 하나뿐일 때만 붙인다(애매하면 그대로 둔다).
"""
from __future__ import annotations

import io
import re
import zipfile
import zlib

HU_PER_PX = 75                  # 96dpi 기준 1픽셀 = 75 HWPUNIT
TOL = 0.02
MAX_BIN = 32 * 1024 * 1024      # 그림 하나 상한(압축 폭탄 막기)
MAX_PIXELS = 20_000_000         # 픽셀 수 상한 — 작은 파일이 거대한 그림으로 풀리는 것 막기
MAX_ENTRIES = 64                # 원본 그림 수 상한

_IMG_EMPTY = re.compile(r'<hc:img binaryItemIDRef=""')
_PIC = re.compile(r"<hp:pic\b.*?</hp:pic>", re.S)
_DIM = re.compile(r'<hp:imgDim dimwidth="(\d+)" dimheight="(\d+)"')
_MEDIA = {"bmp": "image/bmp", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
          "tif": "image/tiff", "tiff": "image/tiff", "wmf": "image/x-wmf", "emf": "image/x-emf"}


def _inflate(raw: bytes) -> bytes:
    d = zlib.decompressobj(-15)
    try:
        out = d.decompress(raw, MAX_BIN)
        if d.unconsumed_tail:
            return b""
        return out
    except zlib.error:
        return raw                  # 압축하지 않은 그림


def hwp_bins(data: bytes) -> list[tuple[str, bytes]]:
    """원본 hwp 의 BinData 그림들 — (확장자, 바이트)."""
    import olefile
    if not olefile.isOleFile(io.BytesIO(data)):
        return []
    out = []
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        for e in sorted(ole.listdir()):
            if len(out) >= MAX_ENTRIES:
                break
            if len(e) == 2 and e[0] == "BinData":
                if ole.get_size(e) > MAX_BIN:
                    continue
                ext = e[1].rsplit(".", 1)[-1].lower()
                if ext not in _MEDIA:
                    continue
                body = _inflate(ole.openstream(e).read())
                if body:
                    out.append((ext, body))
    return out


def pixel_size(body: bytes) -> tuple[int, int] | None:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(body)) as im:      # 머리만 읽는다(풀지 않음)
            w, h = im.size
            return (w, h) if 0 < w * h <= MAX_PIXELS else None
    except Exception:
        return None


def _to_png(body: bytes) -> bytes:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(body)) as im:
            if im.size[0] * im.size[1] > MAX_PIXELS:
                return b""
            buf = io.BytesIO()
            im.save(buf, "PNG")
            return buf.getvalue()
    except Exception:
        return b""


def _fits(px: tuple[int, int], dim: tuple[int, int]) -> bool:
    return all(d > 0 and abs(p * HU_PER_PX - d) <= TOL * d for p, d in zip(px, dim))


def relink(hwp: bytes, hwpx: bytes, report: dict | None = None) -> tuple[bytes, int]:
    """연결이 빈 그림 칸에 원본 그림을 붙인다 — (새 hwpx, 붙인 수)."""
    if not _has_empty(hwpx):
        return hwpx, 0
    bins = [(ext, b, pixel_size(b)) for ext, b in hwp_bins(hwp)]
    bins = [x for x in bins if x[2]]
    if not bins:
        return hwpx, 0
    zin = zipfile.ZipFile(io.BytesIO(hwpx))
    names = zin.namelist()
    hpf_name = next((n for n in names if n.endswith("content.hpf")), None)
    if not hpf_name:
        return hwpx, 0
    hpf = zin.read(hpf_name).decode("utf-8")
    secs = {n: zin.read(n).decode("utf-8") for n in names if re.search(r"Contents/section\d+\.xml$", n)}
    added: dict[str, bytes] = {}
    used: set[int] = set()
    n_fixed = 0
    for sn, xml in secs.items():
        def fix(m: re.Match) -> str:
            nonlocal hpf, n_fixed
            pic = m.group(0)
            dm = _DIM.search(pic)
            if not _IMG_EMPTY.search(pic) or not dm:
                return pic
            dim = (int(dm.group(1)), int(dm.group(2)))
            cand = [i for i, (_, _, px) in enumerate(bins) if i not in used and _fits(px, dim)]
            if len(cand) != 1:
                return pic
            i = cand[0]
            used.add(i)
            ext, body, _ = bins[i]
            if ext in ("bmp", "tif", "tiff"):          # 웹 기안기·브라우저가 못 그리는 꼴은 png 로
                png = _to_png(body)
                if png:
                    ext, body = "png", png
            k = 1                                       # 한글이 쓰는 이름 꼴(image숫자) — diagram._new_bin 과 같게
            while (f'id="image{k}"' in hpf or any(n.startswith(f"BinData/image{k}.") for n in names)
                   or any(n.startswith(f"BinData/image{k}.") for n in added)):
                k += 1
            bid = f"image{k}"
            added[f"BinData/{bid}.{ext}"] = body
            hpf = hpf.replace("</opf:manifest>", f'<opf:item id="{bid}" href="BinData/{bid}.{ext}" '
                                                 f'media-type="{_MEDIA[ext]}" isEmbeded="1"/></opf:manifest>', 1)
            n_fixed += 1
            return _IMG_EMPTY.sub(f'<hc:img binaryItemIDRef="{bid}"', pic, count=1)
        secs[sn] = _PIC.sub(fix, xml)
    if not n_fixed:
        return hwpx, 0
    repl = {n: x.encode("utf-8") for n, x in secs.items()}
    repl[hpf_name] = hpf.encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for info in zin.infolist():
            body = repl.get(info.filename)
            z.writestr(info, body if body is not None else zin.read(info.filename),
                       compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
        for name, body in added.items():
            z.writestr(name, body, compress_type=zipfile.ZIP_DEFLATED)
    if report is not None:
        report["images"] = n_fixed
    return buf.getvalue(), n_fixed


def _has_empty(hwpx: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(hwpx)) as z:
            return any(b'binaryItemIDRef=""' in z.read(n) for n in z.namelist()
                       if re.search(r"Contents/section\d+\.xml$", n))
    except zipfile.BadZipFile:
        return False
