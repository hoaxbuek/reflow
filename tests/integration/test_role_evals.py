import pytest

from evals.role_eval import load_role_cases, run_role_case
from lol_agent.features.review.service import Service
from lol_agent.config.settings import Settings


@pytest.mark.parametrize("case", load_role_cases(), ids=lambda case: case["id"])
def test_role_knowledge_and_evidence_fusion(tmp_path, case):
    outcome = run_role_case(Service(Settings(tmp_path)), case)
    assert outcome["passed"], outcome["checks"]
