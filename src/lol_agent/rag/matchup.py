"""按本局双方英雄匹配知识库里带 champions 标签的对位资料。"""
import re

from lol_agent.rag.retrieval import Note

MAX_LIMIT = 5


def _patch_line(version: str | None) -> str | None:
    match = re.fullmatch(r"(\d+\.\d+)(?:\.\d+)*", (version or "").strip())
    return match[1] if match else None


def matchup_entries(notes: list[Note], player_champion_id: int | None,
                    opponent_champion_id: int | None, limit: int = 3, *,
                    patch: str | None = None) -> list[dict]:
    wanted = {int(champion) for champion in (player_champion_id, opponent_champion_id) if champion}
    if not wanted:
        return []
    limit = max(1, min(int(limit), MAX_LIMIT))
    current_patch = _patch_line(patch)
    hits = [
        note for note in notes
        if note.champions and wanted.issuperset(note.champions)
        and (note.patch == "general" or (current_patch and _patch_line(note.patch) == current_patch))
    ]
    hits.sort(key=lambda note: (-len(set(note.champions)), note.patch == "general", note.id))
    return [{"id": note.id, "title": note.title, "source": note.source, "text": note.text,
             "patch": note.patch, "champions": list(note.champions)} for note in hits[:limit]]
