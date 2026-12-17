import ast
from pathlib import Path


def test_lower_layers_have_no_upward_imports():
    source = Path(__file__).parents[2] / "src" / "lol_agent"
    forbidden = {
        "core": {"app", "domain", "nodes", "graph", "tools", "llm", "memory", "rag", "data_sources", "state"},
        "domain": {"app", "nodes", "graph", "tools", "llm", "memory", "rag", "data_sources", "state"},
        "rag": {"app", "graph", "nodes", "tools"},
        "tools": {"app", "graph", "nodes"},
        "memory": {"app", "graph", "nodes", "tools"},
        "nodes": {"app", "graph"},
        "graph": {"app"},
        "protocols": {"app", "graph", "nodes"},
    }
    for layer, blocked in forbidden.items():
        for file in (source / layer).rglob("*.py"):
            tree = ast.parse(file.read_text("utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                elif isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                else:
                    continue
                for name in names:
                    parts = name.split(".")
                    if parts[0] == "lol_agent" and len(parts) > 1:
                        assert parts[1] not in blocked, f"{file.name} imports {name}"
