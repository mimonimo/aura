from zzaimy.app.citations import linkify


def test_clause_link_reaches_item_number():
    src = [{"doc_id": 7, "doc_name": "사업비 집행 및 관리 지침", "title": "사업비 집행 및 관리 지침"}]
    html = linkify("《사업비 집행 및 관리 지침》 제18조 제6항 제3호에 따라", src)
    assert ">제18조 제6항 제3호</a>" in html
