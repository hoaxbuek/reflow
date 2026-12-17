import pytest
from pydantic import ValidationError

from lol_agent.domain.review import Match
from lol_agent.rag.retrieval import Note, search
from lol_agent.security.identity import thread_key


def test_duplicate_frames_fail():
    frame = {"minute": 15, "player_gold": 500, "opponent_gold": 510}
    with pytest.raises(ValidationError):
        Match(match_id="cn1", server="一区", patch="demo", frames=[frame, frame])


def test_wrong_patch_is_excluded():
    note = Note(id="x", patch="old", title="金克丝", text="更新", source="测试")
    assert search([note], "金克丝", "new", None) == []


def test_session_is_scoped():
    assert thread_key("A", "one") != thread_key("B", "one")
    with pytest.raises(ValueError):
        thread_key("A", "../one")
