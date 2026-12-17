import json
from pathlib import Path

from pydantic import BaseModel

from lol_agent.core.message import model_messages
from lol_agent.llm.provider import chat_provider


class Grade(BaseModel):
    faithful: bool
    citations_support_claims: bool
    reason: str


def grade(rows, model):
    judge = chat_provider(model, timeout=30).with_structured_output(Grade)
    rubric = Path(__file__).with_name("judge.v1.md").read_text("utf-8")
    for row in rows:
        payload = {"question": row["question"], "answer": row["result"]["answer"],
                   "evidence": row["result"]["evidence"]}
        row["judge"] = judge.invoke(model_messages(rubric, json.dumps(payload, ensure_ascii=False))).model_dump()
