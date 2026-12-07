"""12-07 화면 점검에서 고친 것 — 같은 꼴이 다시 들어오지 않게."""
from pathlib import Path

from tests.test_dev_pages import client  # noqa: F401  (fixture)

APP = Path(__file__).resolve().parents[1] / "src" / "zzaimy" / "app"


def test_empty_search_has_no_second_title_or_card(client):
    page = client.get("/search").text
    body = page.split('class="sr-box"', 1)[1]
    assert '<h1 class="sr-head">검색</h1>' not in body          # 화면 이름은 윗줄에 이미 있다
    assert "찾을 말을 입력하세요" not in body and "Ctrl+K" in body


def test_project_meta_dates_do_not_split():
    tpl = (APP / "templates" / "project.html").read_text()
    css = (APP / "static" / "project-workspace.css").read_text()
    assert "<time>{{ d.created_at[:10] }}</time>" in tpl and "<time>{{ w.created_at[:10] }}</time>" in tpl
    assert ".pw-meta time { white-space:nowrap; }" in css
    assert "overflow-wrap:anywhere" not in css.split(".pw-meta {", 1)[1].split("}", 1)[0]


def test_program_toolbar_end_group_wraps_together():
    tpl = (APP / "templates" / "programs_admin.html").read_text()
    ctl = tpl.split('<div class="pa-ctl" data-pa-ctl>', 1)[1].split('<div class="pa-applied"', 1)[0]
    assert '<div class="pa-ctl-end">' in ctl and '<span style="flex:1;"></span>' not in ctl
    assert "flex:1 1 320px" not in tpl                               # 고정 폭 대신 글자 폭 기준


def test_members_table_drops_empty_columns():
    js = (APP / "static" / "org-chart.js").read_text()
    assert "canPick ? h('th', {class: 'pick-cell'}" in js and "showPerms ? h('th'" in js


def test_editor_header_keeps_save_state_visible():
    tpl = (APP / "templates" / "hwp_edit.html").read_text()
    assert ".doc .where { flex:0 50 auto;" in tpl
