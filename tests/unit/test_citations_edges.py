import pytest

from lol_agent.features.review.citations import grounded_quantities, unsupported_quantity_facts


@pytest.mark.parametrize(("answer", "source", "ok"), [
    # #4 主语归属：对手领先 vs 我方领先必拦，同义折算后放行
    ("对手领先 500 金币。", "我方领先 500 金币。", False),
    ("我方领先 500 金币。", "对手领先 500 金币。", False),
    ("敌方领先 500 金币。", "本方领先 500 金币。", False),
    ("对手落后 500 金币。", "我方领先 500 金币。", True),
    ("本方领先 500 金币。", "对手落后 500 金币。", True),
    ("对手领先 500 金币。", "我方落后 500 金币。", True),
    # 无主语时原有口径不回归
    ("我方领先 300 金币。", "对位经济差 -300 金币。", False),
    ("对位落后 300 金币。", "对位经济差 -300 金币。", True),
])
def test_subject_direction_grounding(answer, source, ok):
    assert grounded_quantities(answer, {"s": source}, ["s"]) is ok


@pytest.mark.parametrize(("answer", "source", "ok"), [
    # #5 中文概数不拼成 12/23/34，不误拦
    ("回城晚了一两分钟。", "回城晚了 2 分钟。", True),
    ("回城前后差了两三分钟。", "回城前后相隔 3 分钟。", True),
    ("大概补了三四个兵，曲线平稳。", "本段补刀 34 刀。", True),
    # #5 方向同义词：缩小不误拦，符号错误仍拦
    ("两队经济差缩小了 500 金币。", "相邻快照变化 -500 金币。", True),
    ("两队经济差减少了 300 金币。", "相邻快照变化 -300 金币。", True),
    ("两队经济差缩小了 500 金币。", "相邻快照变化 -300 金币。", False),
    ("本局亏损 500 金币。", "我方落后 500 金币。", True),
    # #7 高频量词与单位：错值必拦
    ("漏了 8 个补刀。", "补刀共 20 刀。", False),
    ("多拿了 7 个人头。", "全队击杀 2 次。", False),
    ("这波伤害高了 3800。", "英雄伤害 12000 点伤害。", False),
    # #7 正向：正确值不应误拦
    ("漏了 8 个补刀。", "漏刀 8 个补刀。", True),
    ("多拿了 7 个人头。", "击杀 7 次。", True),
])
def test_quantity_units_and_approximation(answer, source, ok):
    assert grounded_quantities(answer, {"s": source}, ["s"]) is ok


def test_unsupported_labels_report_concrete_number():
    bad = unsupported_quantity_facts("漏了 8 个补刀。", {"s": "补刀共 20 刀。"}, ["s"])
    assert bad and "8" in bad[0]


@pytest.mark.parametrize(("answer", "source", "ok"), [
    # 冷却秒数与通用时间差分桶：同属冷却放行，跨指标秒数碰撞拦截
    ("大招冷却还差 5 秒。", "大招冷却剩余 5 秒。", True),
    ("大招差五秒转好。", "双方上次回城时间相差 5 秒。", False),
    ("闪现还有 20 秒。", "对手阵亡后 20 秒复活。", False),
    # 口语单位：块/成/波兵，同时不误伤「一块去」
    ("10 分钟经济快三千块。", "10 分钟累计经济 1800 金币。", False),
    ("这波对位落后 500 块。", "10 分钟对位经济差 -500 金币。", True),
    ("该强化胜率五成。", "海克斯强化版本胜率 50%。", True),
    ("该对位只有三成胜率。", "版本对位胜率 53%。", False),
    ("回城亏了一大波兵。", "10 分钟补刀 80 刀。", False),
    ("跟打野一块去控河蟹。", "8 分钟控下河道视野。", True),
])
def test_colloquial_units_and_cooldown_bucketing(answer, source, ok):
    assert grounded_quantities(answer, {"s": source}, ["s"]) is ok
