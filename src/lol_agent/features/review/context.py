import json


RECENT_TURNS = 3
SUMMARY_CHAR_BUDGET = 2200


def comparison_key(match: dict) -> list:
    return [
        match.get(field)
        for field in ("match_id", "server", "comparison_id", "player_champion_id", "opponent_champion_id")
    ]


def evidence_refs(item: dict) -> dict[str, str]:
    refs = dict(item.get("sources", {}))
    for source in (item, item.get("context") or {}):
        if source.get("source"):
            refs[source["source"]] = source.get("text", "")
    for kind in ("hits", "focus_hits", "baseline_hits", "matchup_hits", "build_hits", "results"):
        for source in item.get(kind, []):
            if source.get("id"):
                refs[source["id"]] = source.get("text", "")
    if item.get("visual_source"):
        refs[item["visual_source"]] = item.get("text", "")
    return refs


def _excerpt(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _older_turns(state: dict, history: list[dict]) -> list[dict]:
    summary = list(state.get("history_summary", []))
    for older in history[:-RECENT_TURNS]:
        entry = {key: older[key] for key in ("trace_id", "match_id", "comparison") if key in older}
        entry["question"] = _excerpt(older["question"], 90)
        if older.get("facts"):
            entry["facts"] = older["facts"]
        else:
            entry["answer_excerpt"] = _excerpt(older["answer"], 140)
        summary.append(entry)
    while len(json.dumps(summary, ensure_ascii=False)) > SUMMARY_CHAR_BUDGET:
        summary.pop(0)
    return summary


def advance_history(state: dict, answer: str) -> dict:
    request = state["request"]
    facts = {}
    for item in state["evidence"]:
        facts.update((source, text) for source, text in evidence_refs(item).items() if text)
    turn = {"question": request["question"], "answer": answer, "trace_id": state["trace"],
            "tools": [item["tool"] for item in state.get("evidence", []) if isinstance(item, dict)],
            "facts": [{"source": source, "excerpt": _excerpt(text, 170)}
                      for source, text in list(facts.items())[:2]]}
    if request.get("match"):
        turn["match_id"] = request["match"]["match_id"]
        turn["comparison"] = comparison_key(request["match"])

    history = [*state.get("history", []), turn]
    return {"history": history[-RECENT_TURNS:], "history_summary": _older_turns(state, history)}


def prompt_context(state: dict) -> dict:
    history = state.get("history", [])
    earlier = _older_turns(state, history)
    if match := (state.get("request") or {}).get("match"):
        comparison = comparison_key(match)

        def relevant(turn):
            if "comparison" in turn:
                return turn["comparison"] == comparison
            return not turn.get("match_id") or (
                match.get("comparison_id") is None and turn["match_id"] == match["match_id"]
            )

        history = [turn for turn in history if relevant(turn)]
        earlier = [turn for turn in earlier if relevant(turn)]
    context = {"recent_turns": [{"question": _excerpt(turn["question"], 500), "answer": _excerpt(turn["answer"], 850)}
                                for turn in history[-RECENT_TURNS:]],
               "earlier_turns": earlier}
    if note := state.get("previous_task_note"):
        context["task_note"] = note
    return context
