from zzaimy.app.plain_math import plain_math


def test_block_math_to_plain():
    assert plain_math(r"$$7{,}000{,}000 \text{원} \times 75\% \times 60\text{개월}$$") == "7,000,000원 × 75% × 60개월"


def test_inline_frac_and_dollar_amount_kept():
    assert plain_math(r"비율은 $\frac{3}{4}$ 이다") == "비율은 3/4 이다"
    assert plain_math("가격은 $5 와 $10 사이") == "가격은 $5 와 $10 사이"
