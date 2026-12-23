from academy.fixtures import DAY,PRICES
from academy.gateway import LIMITS, INPUT_BOUND, TOTAL


def test_scenarios():
    assert DAY.year==2026
    assert len(PRICES)==3 and min(row[2] for row in PRICES)==980
    assert sum(t.count*t.cost(INPUT_BOUND,t.output) for t in LIMITS.values())<=TOTAL
