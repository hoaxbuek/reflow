from lol_agent.domain.review import Match, PlayerPerformance
from lol_agent.features.review.citations import grounded_quantities, unsupported_quantity_facts
from lol_agent.tools.registry import role_context


def _match(**over):
    base = {
        "match_id": "PRE-1", "server": "HN1", "patch": "26.24", "player_position": "BOTTOM",
        "frames": [{"minute": 10, "player_gold": 10000, "timestamp_ms": 600_000}],
        "player_performance": {
            "gold_earned": 10000, "damage_to_champions": 8000, "damage_taken": 15000,
            "minions_killed": 100,
        },
        "opponent_performance": {
            "gold_earned": 11500, "damage_to_champions": 12000, "damage_taken": 10000,
            "minions_killed": 110,
        },
    }
    base.update(over)
    if isinstance(base["player_performance"], dict):
        base["player_performance"] = PlayerPerformance(**base["player_performance"])
    if isinstance(base["opponent_performance"], dict):
        base["opponent_performance"] = PlayerPerformance(**base["opponent_performance"])
    return Match.model_validate(base)


def test_role_context_precomputes_direction_units_and_focus_summary():
    ctx = role_context(_match())
    text = ctx["text"]
    assert "本局经济 10000 金币（对位 11500 金币，本方落后 1500 金币）" in text
    assert "英雄伤害 8000 点伤害（对位 12000 点伤害，本方落后 4000 点伤害）" in text
    assert "当前最弱对比项为「英雄伤害」" in text
    assert "本方落后 4000 点伤害（相对对位少约 33%）" in text
    assert "补刀 100 刀（对位 110 刀，本方落后 10 刀）" in text
    # 承伤 compare=False 只在 TOP/JUNGLE 指标列表中出现，且只陈述客观多少不作优劣方向。
    top_text = role_context(_match(player_position="TOP"))["text"]
    assert "承受伤害 15000 点伤害（对位 10000 点伤害，比对手多 5000 点伤害）" in top_text
    # focus 与 metrics 结构不变。
    assert ctx["focus"]["key"] == "damage_to_champions"
    assert all("delta" in m and "compare" in m for m in ctx["metrics"])


def test_role_context_text_is_self_grounded_for_rephrasing():
    ctx = role_context(_match())
    src = ctx["source"]
    # 复述来源自身的预计算事实（含差值、百分比）必须能通过数值接地校验。
    assert grounded_quantities(ctx["text"], {src: ctx["text"]}, [src])
    short_claim = f"本局英雄伤害为 8000 点伤害，本方落后 4000 点伤害。[{src}]"
    assert unsupported_quantity_facts(short_claim, {src: ctx["text"]}, [src]) == []


def test_role_context_handles_leading_tie_and_missing_opponent():
    lead = role_context(_match(player_performance=PlayerPerformance(gold_earned=13000)))
    assert "本方领先 1500 金币" in lead["text"]

    tie_ctx = role_context(_match(
        player_performance=PlayerPerformance(gold_earned=10000, damage_to_champions=9000, minions_killed=100),
        opponent_performance=PlayerPerformance(gold_earned=10000, damage_to_champions=9000, minions_killed=100),
    ))
    assert "与对位持平" in tie_ctx["text"]
    assert "可对比指标均未落后对位" in tie_ctx["text"]

    solo = role_context(_match(opponent_performance=None))
    assert "无对位数据，不作方向对比" in solo["text"]
    assert "缺少对位可比数据，无法判断相对薄弱项" in solo["text"]


def test_special_mode_boundary_source_states_no_seconds_basis_and_is_self_grounded():
    from lol_agent.domain.game_mode import describe_mode, mode_review_context
    match = _match(player_position=None, queue_id=900, game_mode="URF", map_id=11)
    info = describe_mode(match.queue_id, match.game_mode, match.map_id, match.game_type)
    ctx = mode_review_context(match, info, None)
    text = ctx["text"]
    assert "不在排位、普通匹配或大乱斗专属知识库范围内" in text
    assert "未提供技能冷却、复活或行动间隔的秒数依据" in text
    assert "可观察条件" in text
    assert "\n" not in text
    src = ctx["source"]
    assert grounded_quantities(text, {src: text}, [src])
