"""진행 현황 날짜별 막대 그림의 셈(static/project-activity.js 의 PA_CHART) — node 로 순수 함수만 부른다(12-07)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / "src/zzaimy/app/static/project-activity.js"


def _call(expr: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node 없음")
    out = subprocess.run([node, "-e", f"const c=require({json.dumps(str(JS))});process.stdout.write(JSON.stringify({expr}))"],
                         capture_output=True, text=True, timeout=30, check=True)
    return json.loads(out.stdout)


def test_axis_top_is_whole_and_covers_peak():
    assert _call("[c.niceMax(0), c.niceMax(3), c.niceMax(68), c.niceMax(82)]") == [4, 4, 80, 100]


def test_small_values_stay_visible_and_sparse_bars_are_wide():
    tiny = _call("c.barBox(30, 166, 1, 80, 3)")
    assert tiny["h"] >= 3                                          # 값이 있으면 최소 3px
    assert _call("c.barBox(30, 166, 0, 80, 3)")["h"] == 0
    sparse, dense = _call("c.barBox(30, 166, 5, 80, 3)"), _call("c.barBox(30, 166, 5, 80, 20)")
    assert sparse["w"] >= 30 * 0.8 - 0.01 and sparse["w"] > dense["w"]   # 값 있는 날이 적으면 칸 폭 비율을 키운다
    assert _call("c.barBox(30, 166, 80, 80, 3)")["h"] <= 166


def test_tooltip_sits_beside_the_column_inside_the_box():
    right = _call("c.tipPos(100, 30, 150, 60, 600, 200, 12)")
    assert right["left"] >= 130 and right["top"] == 12              # 칸 오른쪽 옆, 칸을 덮지 않음
    left = _call("c.tipPos(500, 30, 150, 60, 600, 200, 12)")
    assert left["left"] + 150 <= 500                                 # 오른쪽이 넘치면 왼쪽 옆
    edge = _call("c.tipPos(0, 600, 150, 300, 600, 200, 12)")
    assert 0 <= edge["left"] <= 450 and edge["top"] == 0             # 상자 밖으로 넘치지 않음
