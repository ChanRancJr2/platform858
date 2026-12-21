"""Independent proof of a closed-interval continuous rectangular convolution."""

import pytest
from app.pulse_proof import verify_overlap

VALUE = (
    "平顶区间[2,5]，最高值2。短矩形宽2在平移量t∈[2,5]时其支撑[t-2,t]"
    "完全落入长矩形支撑[0,5]内，故交集长度恒为2达到最大〔练习甲〕"
)


def test_contained_interval():
    assert verify_overlap(VALUE, 2, 5, "练习甲")
    assert verify_overlap(VALUE, 5, 2, "练习甲")
    assert not verify_overlap(VALUE, 2, 4, "练习甲")
    assert not verify_overlap(VALUE, 2, 5, "练习乙")


@pytest.mark.parametrize(
    "a,b",
    [
        ("[2,5]", "(2,5]"),
        ("最高值2", "最高值3"),
        ("∈[2,5]", "∈[2,6]"),
        ("[t-2,t]", "[t-3,t]"),
        ("[0,5]", "[0,6]"),
        ("恒为2", "恒为3"),
        ("完全落入", "未完全落入"),
        ("完全落入", "部分覆盖"),
        ("完全落入", "完全覆盖"),
        ("〔练习甲〕", "〔练习甲〕仍需付费"),
        ("短矩形宽2", "短矩形宽3"),
        ("达到最大", "达到最小"),
        ("最高值2", "最高值02"),
        ("短矩形", "长矩形"),
    ],
)
def test_adversarial_or_wrong_claim(a, b):
    assert not verify_overlap(VALUE.replace(a, b), 2, 5, "练习甲")
