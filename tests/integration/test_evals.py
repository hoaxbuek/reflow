import json

from evals.run import ROOT, evaluate
from lol_agent.features.review.service import Service
from lol_agent.config.settings import Settings
from lol_agent.rag.data_paths import knowledge_json_path
from lol_agent.rag.retrieval import load_notes, search


def test_regression_baseline(tmp_path):
    metrics, _ = evaluate(Service(Settings(tmp_path)), json.loads((ROOT/"evals/cases.json").read_text("utf-8")))
    baseline = json.loads((ROOT/"evals/baseline.json").read_text("utf-8"))
    for name, minimum in baseline["minimums"].items():
        assert metrics[name] >= minimum, name


def test_all_role_knowledge_is_retrievable():
    notes = load_notes(knowledge_json_path())
    role_notes = [note for note in notes if note.id.startswith("role/")]
    assert len([note for note in role_notes if note.source == "项目位置复盘方法库（通用原则）"]) == 30
    queries = {
        "role/top/teleport-tempo": "上单传送和边线节奏怎么判断",
        "role/jungle/invade": "打野入侵怎么评估线权和撤退",
        "role/mid/roam": "中单游走前为什么先处理兵线",
        "role/bottom/damage": "射手总伤害和分均伤害怎么看",
        "role/utility/control": "辅助控制时长怎么分析",
    }
    for expected, query in queries.items():
        assert expected in [note.id for note in search(notes, query, "general", None)]


def test_position_filter_excludes_other_roles():
    notes = load_notes(knowledge_json_path())
    hits = search(notes, "辅助团战站位", "general", None, position="UTILITY")
    assert hits[0].id == "role/utility/teamfight"
    # ref/ 与 review/ 一样是位置无关的通用层，允许出现在任意位置的检索结果里。
    assert all(note.id.startswith(("role/utility/", "review/", "ref/")) for note in hits)
