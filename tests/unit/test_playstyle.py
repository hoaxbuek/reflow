import json
from pathlib import Path

from lol_agent.data_sources.cn.lcu import review_match
from lol_agent.domain.playstyle import (classify_archetype, classify_stage, extract_stage_part, hero_assignment)
from lol_agent.domain.situation import build_situation
from lol_agent.features.review.citations import CITATION, grounded_quantities, valid_inline_citations
from lol_agent.rag.data_paths import knowledge_json_path
from lol_agent.rag.retrieval import load_notes

ROOT = Path(__file__).resolve().parents[2]


def test_all_173_champions_have_explicit_playstyle_and_profile_notes():
    champs = json.loads((ROOT / "src/lol_agent/rag/champion_names.json").read_text("utf-8"))["champions"]
    cfg = json.loads((ROOT / "src/lol_agent/rag/playstyle_archetypes.json").read_text("utf-8"))
    all_ids = {int(k) for k in champs}
    covered = {int(cid) for m in cfg["assignments"].values() for cid in m}
    assert covered == all_ids and len(covered) == 173
    total_pairs = sum(len(m) for m in cfg["assignments"].values())
    assert total_pairs == 196

    # 全部 196 篇专属画像笔记真实存在于 knowledge.json 且位置标签准确、单段可被单块读取
    notes = {n.id: n for n in load_notes(knowledge_json_path())}
    macro_ids = [n for n in notes if n.startswith("ref/macro/")]
    assert len(macro_ids) == 226  # 226 个 ref/macro 条目（含分块兼容检查：均为单段原 ID）
    for pos, m in cfg["assignments"].items():
        for cid_str, entry in m.items():
            assert entry["note_id"] in notes, f"缺专属画像笔记 {entry['note_id']}"
            note = notes[entry["note_id"]]
            assert note.positions == [pos] and note.modes == ["ranked", "normal"]
            assert "[" not in entry["trait"] and "]" not in entry["trait"]
            assert entry["trait"] in note.text and entry["tier"] in ("A", "B")


def test_user_examples_strictly_preserved_including_special_buckets():
    # 慎/潘森虽偏坦/近战，但用户明确放在“远程消耗/半图型”，必须按用户示例不擅改
    assert classify_archetype("TOP", 98)[0] == "ranged_global"
    assert classify_archetype("TOP", 80)[0] == "ranged_global"
    assert classify_archetype("TOP", 68)[0] == "ranged_global"
    assert classify_archetype("JUNGLE", 57)[0] == "tank"
    assert classify_archetype("MIDDLE", 163)[0] == "utility_roam"
    key, basis = classify_archetype("TOP", 114)
    assert key == "duelist" and "A级" in basis


def test_non_example_heroes_have_web_researched_explicit_assignment():
    # 科加斯不在用户示例中，但网上攻略归功能/坦克型 -> 显式归 坦克开团型（B级）并有自己的专属特点
    key, basis = classify_archetype("TOP", 31)
    assert key == "tank" and "B级" in basis and "公开攻略" in basis
    entry = hero_assignment("TOP", 31)
    assert "盛宴" in entry["trait"] and entry["ref_urls"], "B 级归类必须附参考来源 URL"
    # 新英雄：芸阿娜持续普攻大核、洛克 AP 法师刺客、亚恒持续作战上单
    assert classify_archetype("BOTTOM", 804)[0] == "hypercarry"
    assert classify_archetype("MIDDLE", 805)[0] == "assassin"
    assert classify_archetype("TOP", 904)[0] == "duelist"


def test_question_override_only_for_explicit_self_type_phrasing():
    key, basis = classify_archetype("TOP", 31, question="15分钟如果按单带型来打怎么打？")
    assert key == "duelist" and "主动指定" in basis
    # “对面是单带刺客/坦克”不是指定自身类型，不应覆盖玩家自己的归类
    key2, _ = classify_archetype("TOP", 31, question="15分钟对面是刺客怎么打")
    assert key2 == "tank"


def test_stage_boundaries_and_stage_part_extraction():
    assert classify_stage(5)["key"] == "early"
    assert classify_stage(13)["key"] == "early"
    assert classify_stage(14)["key"] == "mid"
    assert classify_stage(24)["key"] == "mid"
    assert classify_stage(25)["key"] == "late"
    note = "前期：前句内容。 中期：中句内容。 后期：后句内容。"
    assert extract_stage_part(note, "early") == "前句内容。"
    assert extract_stage_part(note, "mid") == "中句内容。"
    assert extract_stage_part(note, "late") == "后句内容。"


def _match_for(cid, pos, lane_xy):
    game = {
        "gameId": 991001, "platformId": "BGP2", "gameVersion": "16.23.840.6595",
        "queueId": 420, "gameMode": "CLASSIC", "mapId": 11,
        "participants": [
            {"participantId": 1, "teamId": 100, "championId": cid, "teamPosition": pos, "spell1Id": 12, "spell2Id": 4,
             "stats": {"goldEarned": 9000}},
            {"participantId": 6, "teamId": 200, "championId": 2, "teamPosition": "TOP", "spell1Id": 4, "spell2Id": 6,
             "stats": {"goldEarned": 10000}},
        ],
    }
    player = game["participants"][0]
    frames = [{
        "timestamp": minute * 60000,
        "participantFrames": {
            "1": {"position": {"x": lane_xy[0], "y": lane_xy[1]}, "totalGold": 5000, "currentGold": 500, "level": 11,
                  "minionsKilled": 100, "jungleMinionsKilled": 0},
            "6": {"position": {"x": 2600, "y": 12500}, "totalGold": 5500, "currentGold": 100, "level": 11,
                  "minionsKilled": 110, "jungleMinionsKilled": 0},
        },
        "events": [],
    } for minute in (12, 16)]
    return review_match(game, player, frames, opponent_id=None, allow_solo=True)


def test_method_frame_block_exact_hero_stage_and_quantity_grounding():
    notes = load_notes(knowledge_json_path())
    m = _match_for(31, "TOP", (1358, 11989))
    out = build_situation(m, 16, notes=notes)
    fkey = f"{m.match_id}@method-frame-16m"
    assert fkey in out["situation_sections"]
    ftext = out["situation_sections"][fkey]
    # 科加斯专属画像 + 坦克开团型 + 16 分钟属中期（只放中期段，不整段塞前中后期）
    assert "科加斯" in ftext and "坦克开团型" in ftext and "盛宴" in ftext
    assert "中期（转线期）" in ftext and "分水岭" in ftext
    assert "【本英雄专属画像】" in ftext
    # 阶段边界分钟数引用 method-frame 能通过数值门禁；方括号标签全部使用【】
    sample = f"16 分钟属于中期（规则区间 14 分钟至 25 分钟，分界点 14 分钟） [{fkey}]"
    refs = set(CITATION.findall(sample))
    assert valid_inline_citations(sample, set(out["situation_sections"]), required=True)
    assert grounded_quantities(sample, out["situation_sections"], refs)


def test_cross_position_bottom_adc_and_aram_no_playstyle_leak():
    notes = load_notes(knowledge_json_path())
    m_adc = _match_for(236, "BOTTOM", (13167, 3228))  # 卢锡安（用户示例 对线/压制型）
    out_adc = build_situation(m_adc, 12, notes=notes)
    f_adc = out_adc["situation_sections"][f"{m_adc.match_id}@method-frame-12m"]
    assert "卢锡安" in f_adc and "对线/压制型" in f_adc and "前期（对线期）" in f_adc

    # ARAM 等非分路模式不挂峡谷位置×类型画像框架，防跨模式误导
    out_aram = build_situation(m_adc, 12, notes=notes, mode_info={"lane_based": False})
    assert f"{m_adc.match_id}@method-frame-12m" not in out_aram["situation_sections"]
