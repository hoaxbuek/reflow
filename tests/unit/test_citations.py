import pytest

from lol_agent.features.review.citations import grounded_quantities


@pytest.mark.parametrize(("answer", "grounded"), [
    ("15 分钟，你累计获得 4,500 金币，对位落后 300 金币，补刀 90 刀。", True),
    ("落后三百金币。", True),
    ("经济差 -300 金币。", True),
    ("经济差为负 300 金币。", True),
    ("领先 300 金币。", False),
    ("补刀 300 刀。", False),
    ("补刀 90 金币。", False),
    ("落后 90 金币。", False),
    ("对位领先 4,500 金币。", False),
    ("累计经济 300 金币。", False),
    ("第 90 分钟。", False),
])
def test_quantities_match_metric_and_direction(answer, grounded):
    text = "15 分钟你的累计经济是 4500 金币，对位经济差 -300 金币，线上补刀 90。"
    assert grounded_quantities(answer, {"match": text}, ["match"]) is grounded
