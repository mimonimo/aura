"""PDF 안 그림 줄이기 — 사용 매뉴얼(docs/guides/AURA-사용-매뉴얼.pdf)의 2880px 화면 캡처 27장이 7.5MB 라
VPN 너머에서 여는 데 13~15초 걸렸다(12-10). 폭 1440px·JPEG 품질 78 이면 A4 폭에서 약 200dpi 로 글자가 또렷하고 3.6MB.
매뉴얼 PDF 를 다시 만들면 이것으로 한 번 줄인다.

    python scripts/239_shrink_pdf_images.py 입력.pdf [출력.pdf] [--width 1440] [--quality 78]
"""
from __future__ import annotations

import argparse
from pathlib import Path


def shrink(src: Path, dst: Path, width: int = 1440, quality: int = 78) -> tuple[int, int]:
    from PIL import Image
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(clone_from=PdfReader(str(src)))
    for page in w.pages:
        for im in page.images:
            pil = im.image
            if pil.width > width:
                pil = pil.resize((width, round(pil.height * width / pil.width)), Image.LANCZOS)
            if pil.mode not in ("RGB", "L"):
                pil = pil.convert("RGB")
            im.replace(pil, quality=quality)
    w.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
    w.write(str(dst))
    return src.stat().st_size, dst.stat().st_size


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("src", type=Path)
    ap.add_argument("dst", type=Path, nargs="?")
    ap.add_argument("--width", type=int, default=1440)
    ap.add_argument("--quality", type=int, default=78)
    a = ap.parse_args()
    dst = a.dst or a.src.with_name(a.src.stem + ".small.pdf")
    before, after = shrink(a.src, dst, a.width, a.quality)
    print(f"{before / 1e6:.1f}MB → {after / 1e6:.1f}MB: {dst}")
