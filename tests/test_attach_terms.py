from zzaimy.app.attach_terms import attachment_terms


def test_attachment_terms_strip_particle_from_item_value():
    # 12-05 58차 A: 「느낀 점: AI로 코드를…」 의 「AI로」 를 본문(「AI를 이용하면」)에 없는 낱말로 짚었다
    t = attachment_terms("느낀 점: AI로 코드를 빨리 만들었음\n주제: 빌림판 서비스\n팀: 새벽코더")
    assert "AI로" not in t and "빌림판" in t and "새벽코더" in t
