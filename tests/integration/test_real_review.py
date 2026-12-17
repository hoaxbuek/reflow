import json

from evals.real_review import SAMPLE, evaluate_conversation
from lol_agent.features.review.service import Service
from lol_agent.config.settings import Settings
from lol_agent.data_sources.cn.local import load_match


def test_real_timeline_import_and_three_turn_review(tmp_path):
    assert load_match(SAMPLE).lane_gold(15) is None
    turns = evaluate_conversation(Service(Settings(tmp_path)))
    assert all(row["complete"] for row in turns), turns



def test_web_export_can_be_imported(tmp_path):
    match = load_match(SAMPLE, opponent_id=6)
    exported = tmp_path / "reflow-export.json"
    exported.write_text(json.dumps({
        "exported_at": "2026-11-18T12:00:00Z",
        "selected_minute": 15,
        "selected_frame": next(frame.model_dump() for frame in match.frames if frame.minute == 15),
        "note": "本机 League Client 返回的真实对局数据。",
        "match": match.model_dump(),
    }), encoding="utf-8")
    restored = load_match(exported)
    assert restored == match
    assert restored.lane_gold(15) == -1_287
