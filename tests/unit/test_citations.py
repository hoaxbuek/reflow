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
    ("对线期每两分钟暂停核对补刀进度。", True),
    ("每隔 3 分钟检查回城时机。", True),
    ("下一次打龙前先核对入场信息。", True),
    ("先补一个河道眼再推进。", True),
    ("再核对一次回城时机。", True),
    ("他在这局被单杀两次。", False),
    ("这波团战我们打了三次。", False),
])
def test_quantities_match_metric_and_direction(answer, grounded):
    text = "15 分钟你的累计经济是 4500 金币，对位经济差 -300 金币，线上补刀 90。"
    assert grounded_quantities(answer, {"match": text}, ["match"]) is grounded
