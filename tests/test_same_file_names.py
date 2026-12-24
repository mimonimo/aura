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


def test_twin_names_open_the_linked_document_and_show_beyond_list():
    """올린 이름(image_022.jpg)으로 고르면 이은 문서를 연다, 목록 16개 밖이어도 같은 내용 파일을 한 줄로 알린다(12-24 1224b 요청 2)."""
    from pathlib import Path
    main = (Path(__file__).resolve().parents[1] / "src/zzaimy/app/main.py").read_text(encoding="utf-8")
    pick = main[main.index("def pick_document(title: str)"):]
    pick = pick[:pick.index("\n        def ", 10)]
    assert 'd.get("uploaded_as"), *(d.get("same_files") or [])' in pick
    assert "같은 내용이라 한 문서로 이은 파일" in main and "for d in docs[16:] for x in (d.get(\"same_files\")" in main
