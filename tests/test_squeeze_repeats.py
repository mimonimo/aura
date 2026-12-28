"""칸마다 되풀이된 긴 글은 모델에게 한 번만 보인다(12-28 v4 1229 요청 33: 되풀이가 읽기 한도를 다 써 산출식을 못 읽음)."""
from zzaimy.app.doc_agent import squeeze_repeats


def test_trailing_long_repeats_fold_once():
    f = "•성과율(%) = (A × 0.5) + (B × 0.5)"
    line = "산출식 | 산출식 | " + " | ".join([f] * 8)
    out = squeeze_repeats(line)
    assert out.count(f) == 1 and "(같은 글 8칸)" in out
    assert out.startswith("산출식 | 산출식 | ")


def test_short_numbers_and_middle_repeats_kept():
    nums = "목표 | 27.8 | 27.8 | 27.8 | 27.8"            # 짧은 수 칸은 열 자리라 접지 않는다
    assert squeeze_repeats(nums) == nums
    mid = "구분 | 같은 긴 설명 글이 이어집니다 | 같은 긴 설명 글이 이어집니다 | 120"   # 줄 끝이 아니면 뒤 열이 당겨지므로 그대로
    assert squeeze_repeats(mid) == mid
    assert squeeze_repeats("한 줄 글\n둘째 줄") == "한 줄 글\n둘째 줄"
