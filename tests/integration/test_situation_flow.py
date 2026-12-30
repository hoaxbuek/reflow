import json

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.lcu import review_match
from lol_agent.domain.review import Review
from lol_agent.features.replay.models import ReplayInput
from lol_agent.features.replay.service import analyze_clip
from lol_agent.features.review.nodes import nodes
from lol_agent.features.review.service import Service


def _match():
    game = {
        "gameId": 990002, "platformId": "BGP2", "gameVersion": "16.23.840.6595",
        "queueId": 420, "gameMode": "CLASSIC", "mapId": 11,
        "participants": [
            {"participantId": 1, "teamId": 100, "championId": 31, "teamPosition": "TOP", "spell1Id": 12, "spell2Id": 4,
             "stats": {"goldEarned": 9000}},
            {"participantId": 2, "teamId": 100, "championId": 126, "teamPosition": "JUNGLE",
             "spell1Id": 11, "spell2Id": 4, "stats": {"goldEarned": 9000}},
            {"participantId": 6, "teamId": 200, "championId": 2, "teamPosition": "TOP",
             "spell1Id": 4, "spell2Id": 6, "stats": {"goldEarned": 10000}},
            {"participantId": 7, "teamId": 200, "championId": 9, "teamPosition": "JUNGLE",
             "spell1Id": 11, "spell2Id": 4, "stats": {"goldEarned": 9500}},
        ],
    }
    player = game["participants"][0]
    frames = [{
        "timestamp": 900_200,
        "participantFrames": {
            "1": {"position": {"x": 1358, "y": 11989}, "totalGold": 5375, "currentGold": 300, "level": 12,
                  "minionsKilled": 107, "jungleMinionsKilled": 0},
            "2": {"position": {"x": 7732, "y": 5299}, "totalGold": 7150, "currentGold": 500, "level": 10,
                  "minionsKilled": 11, "jungleMinionsKilled": 96},
            "6": {"position": {"x": 2595, "y": 12586}, "totalGold": 6699, "currentGold": 100, "level": 12,
                  "minionsKilled": 122, "jungleMinionsKilled": 0},
            "7": {"position": {"x": 8186, "y": 5671}, "totalGold": 5773, "currentGold": 200, "level": 10,
                  "minionsKilled": 5, "jungleMinionsKilled": 109},
        },
        "events": [],
    }]
    return review_match(game, player, frames, opponent_id=6, allow_solo=True)


class ScriptedSituationChat:
    """模拟非流式 interpret：只输出 sources 中已有的数字并带合法引用，记录 system prompt 与 messages。"""

    def __init__(self, bad_first=False):
        self.seen_messages = []
        self.bad_first = bad_first

    def with_structured_output(self, schema, **kwargs):
        def build(messages):
            self.seen_messages.append(messages)
            human = messages[-1].content if isinstance(messages[-1].content, str) else ""
            payload = json.loads(human) if human.strip().startswith("{") else {}
            sources = payload.get("sources", {})
            skeys = [k for k in sources if "@situation-" in k or "@objectives-" in k or "@visual-" in k]
            main_k = skeys[0] if skeys else next(iter(sources))
            obj_k = next((k for k in skeys if "@objectives-" in k), main_k)
            if self.bad_first and len(self.seen_messages) == 1:
                # 首次故意编造剩余冷却秒数，触发数值门禁重试
                return schema.model_validate({"text": f"传送只剩 45 秒冷却好 [{main_k}]", "citations": [main_k]})
            text = (
                f"15 分钟时双方打野都在中路河道交汇段附近，你的传送只是技能配置不能确认剩余冷却 [{main_k}]。"
                f"按规则推算下次小龙刷新窗口仅供参考；上路外塔状态以资源账本为准 [{obj_k}]。"
                f"建议先处理兵线，确认敌方打野位置后再决定是否支援。"
            )
            return schema.model_validate({"text": text[:420], "citations": list(dict.fromkeys([main_k, obj_k]))[:4]})

        return RunnableLambda(build)


def test_situation_plan_steps_and_macro_collection(tmp_path):
    svc = Service(Settings(tmp_path))
    try:
        m = _match()
        chat = ScriptedSituationChat()
        node_fns = nodes(svc.memory, svc.notes, chat, None, svc.settings)
        req = Review(question="15分钟我该不该TP支援？", match=m).model_dump()
        out = node_fns["plan"]({"request": req, "trace": "t"})
        assert out["plan"] == ["situation_at_minute", "search_notes"]
        assert out["direct"] is True and out["request"]["plan"] is None

        fact_req = Review(question="15分钟双方打野在哪？", match=m).model_dump()
        out_fact = node_fns["plan"]({"request": fact_req, "trace": "t"})
        assert out_fact["plan"] == ["situation_at_minute"]

        svc.chat = chat
        r = svc.run("u", "s-macro", Review(question="15分钟我该不该TP支援下路？", match=m))
        assert r["steps"] == 2
        assert [e["tool"] for e in r["evidence"]] == ["situation_at_minute", "search_notes"]
        second = r["evidence"][1]
        assert second["retrieval"]["collection"] == "macro"
        assert second["hits"] and all(h["id"].startswith("ref/macro/") for h in second["hits"])
        # 通过 interpret 产出的答案包含引用且通过数值门禁；若第一稿编造 45 秒，应被拦截后第二稿通过
        assert r["citations"] and "42" not in r["answer"]
        cp = r.get("context_packet")
        if cp:
            dropped_refs = [d["ref"] for s in cp["report"]["sections"].values() for d in s["dropped"]]
            sit_keys = list(r["evidence"][0]["situation_sections"])
            assert all(k not in dropped_refs for k in sit_keys)
    finally:
        svc.close()


def test_hallucinated_cd_is_rejected_and_retried(tmp_path):
    svc = Service(Settings(tmp_path))
    try:
        chat = ScriptedSituationChat(bad_first=True)
        svc.chat = chat
        r = svc.run("u", "s-retry", Review(question="15分钟我该不该TP支援下路？", match=_match()))
        assert len(chat.seen_messages) == 2  # 第一稿因编造 45 秒被拦，第二稿通过
        assert "45 秒冷却好" not in r["answer"]
        assert r["citations"]
    finally:
        svc.close()


def test_offline_fallback_outputs_all_situation_sections(tmp_path):
    svc = Service(Settings(tmp_path))
    try:
        svc.chat = None
        r = svc.run("u", "s-offline", Review(question="15分钟双方打野在哪？", match=_match()))
        ev = r["evidence"][0]
        assert ev["tool"] == "situation_at_minute"
        for sec_text in ev["situation_sections"].values():
            assert sec_text.splitlines()[1][:20] in r["answer"] or sec_text[:20] in r["answer"]
    finally:
        svc.close()


class _FakeExtractor:
    def __init__(self):
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        content = messages[-1].content
        if self.calls == 1:
            # 第一调用是逐帧抽取（prompt 带“逐帧记录画面能确认的内容”），返回 2 帧观察
            imgs = [b for b in content if b["type"] == "image"]
            assert len(imgs) == 2
            return AIMessage(content=json.dumps({"frames": [
                {"frame_id": "frame-1", "observations": ["玩家传送图标显示剩余 45 秒", "敌方小兵在塔下被清"],
                 "limitations": "小地图边缘略模糊"},
                {"frame_id": "frame-2", "observations": ["玩家传送图标仍在冷却读数中"], "limitations": ""},
            ]}, ensure_ascii=False))
        # 第二调用是 reasoner 汇总
        return AIMessage(content=json.dumps({
            "observations": [{"text": "玩家处于兵线交战位", "frame_ids": ["frame-1"], "timeline_ids": []}],
            "suggestion": "先核对冷却。", "limitations": "只覆盖截图时刻",
        }, ensure_ascii=False))


def test_replay_clip_frame_observations_flow_into_situation(tmp_path):
    m = _match()
    payload = ReplayInput(
        match=m, question="15分钟兵线怎么样",
        start_ms=898_000, duration_ms=10_000,
        frames=[{"offset_ms": 1000, "jpeg_base64": "/9j/2Q=="}, {"offset_ms": 6000, "jpeg_base64": "/9j/2Q=="}],
    )
    extractor = _FakeExtractor()
    # reasoner 传另一个假模型触发 _attach_frame_readings 分支
    reasoner = RunnableLambda(lambda msgs: AIMessage(content=json.dumps({
        "observations": [{"text": "玩家处于兵线交战位", "frame_ids": ["frame-1"], "timeline_ids": []}],
        "suggestion": "先核对冷却。", "limitations": "只覆盖截图时刻",
    }, ensure_ascii=False)))
    clip_result = analyze_clip(payload, extractor, reasoner)
    assert clip_result["status"] == "analyzed"
    assert clip_result["frame_observations"], "逐帧观察必须保留下来"

    clip = {"start_ms": payload.start_ms, "end_ms": payload.start_ms + payload.duration_ms,
            "limitations": clip_result["assessment"]["limitations"],
            "observations": [{"text": o["text"], "times": [900_000]}
                             for o in clip_result["assessment"]["observations"]],
            "frame_observations": clip_result["frame_observations"]}

    svc = Service(Settings(tmp_path))
    try:
        svc.chat = None
        svc.remember_replay("u", m, "a" * 32, clip)
        # 显式携带 replay_refs 时融合同时段画面；不携带引用的普通问题不会被自动挂载的旧片段截胡
        r = svc.run("u", f"web-{m.match_id}", Review(question="15分钟我该不该TP支援？", match=m,
                                                    replay_refs=["a" * 32]))
        ev = r["evidence"][0]
        assert ev["tool"] == "situation_at_minute"
        vkey = f"{m.match_id}@visual-15m"
        assert vkey in ev["situation_sections"]
        assert "剩余 45 秒" in ev["situation_sections"][vkey]
        # 离线兜底答案里也要包含这段画面观察
        assert "剩余 45 秒" in r["answer"]
    finally:
        svc.close()
