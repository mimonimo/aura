"""같은 내용 파일을 이름만 바꿔 둘 올리면 두 이름이 다 남는다(12-07 v4: image_006·image_022)."""
from zzaimy.app import read_failure as rf


class _DB:
    def __init__(self):
        self.docs = {
            10: {"id": 10, "filename": "image 006", "status": "reviewed"},
            21: {"id": 21, "filename": "image_006.jpg", "status": "failed", "error": "같은 내용의 문서가 이미 있습니다 — #10 image 006"},
            22: {"id": 22, "filename": "image_022.jpg", "status": "failed", "error": "같은 내용의 문서가 이미 있습니다 — #10 image 006"},
        }

    def get_document(self, i):
        return self.docs.get(int(i))


def test_second_upload_name_is_kept():
    db = _DB()
    out = rf.resolve_linked(db, [db.docs[21], db.docs[22]])
    assert len(out) == 1 and out[0]["id"] == 10
    assert out[0]["uploaded_as"] == "image_006.jpg" and out[0]["same_files"] == ["image_022.jpg"]
