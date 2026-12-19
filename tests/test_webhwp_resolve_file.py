"""문서함 경로 풀기 — 폴더만 한 번 풀고 이름을 붙여도 Path.resolve 와 같은 값(바로가기 폴더·바로가기 파일·없는 파일, 12-20)."""
import os
from pathlib import Path

from zzaimy.app import webhwp


def test_resolve_file_matches_path_resolve(tmp_path):
    real = tmp_path / "real" / "부서" / "작업"
    real.mkdir(parents=True)
    (real / "a.hwpx").write_bytes(b"x")
    os.symlink(tmp_path / "real", tmp_path / "alias")                 # 바로가기 폴더
    os.symlink(real / "a.hwpx", tmp_path / "real" / "link.hwpx")     # 바로가기 파일
    webhwp._DIRS.clear()
    for p in (tmp_path / "alias" / "부서" / "작업" / "a.hwpx", tmp_path / "alias" / "부서" / "작업" / "없음.hwpx",
              tmp_path / "alias" / "link.hwpx", tmp_path / "alias" / "없는폴더" / "b.hwpx", real / "a.hwpx"):
        for _ in range(2):                                             # 두 번째는 풀어 둔 폴더로
            assert webhwp._resolve_file(str(p)) == Path(p).resolve(), p
