"""문서함 드라이브 「열어 보기」 — 구글 문서는 PDF 로 내보내고, 그림은 그대로, 같은 판은 캐시를 다시 쓴다(12-15)."""
from types import SimpleNamespace

import pytest

from zzaimy.app import webhwp_drive


class _Http:
    def __init__(self, meta, body=b"%PDF-1.4 x"):
        self.meta, self.body, self.calls = meta, body, []

    def get(self, url, headers=None, params=None):
        self.calls.append((url, dict(params or {})))
        if (params or {}).get("fields"):
            return SimpleNamespace(status_code=200, json=lambda: self.meta)
        return SimpleNamespace(status_code=200, content=self.body)


@pytest.fixture(autouse=True)
def _no_token(monkeypatch):
    from zzaimy.ingest import gdrive_files
    monkeypatch.setattr(gdrive_files, "_headers", lambda email, http: {})


def test_google_doc_is_exported_as_pdf_and_cached(tmp_path):
    h = _Http({"id": "A" * 12, "name": "양식", "mimeType": "application/vnd.google-apps.document", "modifiedTime": "t1"})
    p, mime = webhwp_drive.view_file(tmp_path, "a@ync.ac.kr", "A" * 12, http=h)
    assert mime == "application/pdf" and p.read_bytes().startswith(b"%PDF")
    assert any(u.endswith("/export") for u, _ in h.calls)
    n = len(h.calls)
    webhwp_drive.view_file(tmp_path, "a@ync.ac.kr", "A" * 12, http=h)
    assert len(h.calls) == n + 1                       # 같은 판 — 정보만 묻고 다시 받지 않는다


def test_image_passes_through_and_bad_id_rejected(tmp_path):
    h = _Http({"id": "B" * 12, "name": "사진.png", "mimeType": "image/png", "modifiedTime": "t1"}, body=b"\x89PNG")
    p, mime = webhwp_drive.view_file(tmp_path, "a@ync.ac.kr", "B" * 12, http=h)
    assert mime == "image/png" and p.read_bytes() == b"\x89PNG"
    with pytest.raises(ValueError):
        webhwp_drive.view_file(tmp_path, "a@ync.ac.kr", "../etc", http=h)
