"""arch 2장 의존 규칙 1~3 을 AST 로 검사한다(제품 코드 아님)."""
from __future__ import annotations

import ast
from pathlib import Path

GPU_STACK = {"torch", "transformers", "peft", "trl", "unsloth", "unsloth_zoo", "bitsandbytes",
             "accelerate", "xformers", "triton", "torchao"}
RULES = [
    # (규칙명, 검사 대상 패키지 접두사, 금지 대상, 전이 여부)
    ("R1-no-gpu", ("footmemo.api", "footmemo.executive", "footmemo.verification", "footmemo.retrieval"),
     GPU_STACK, True),
    ("R2-no-canonical", ("footmemo.executive", "footmemo.memory", "footmemo.entities"),
     {"footmemo.canonical"}, True),
    ("R3-openai-only-llm", ("footmemo",), {"openai"}, False),  # 단 footmemo.llm.* 은 예외
]
R3_EXEMPT = "footmemo.llm"


def _in_package(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")


def _is_type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")


def _walk_skipping_type_checking(node: ast.AST):
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.If) and _is_type_checking(child.test):
            for orelse in child.orelse:  # else 절은 실행되므로 검사
                yield orelse
                yield from _walk_skipping_type_checking(orelse)
            continue
        yield child
        yield from _walk_skipping_type_checking(child)


def module_imports(py_file: Path, module_name: str, is_package: bool) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    package_parts = module_name.split(".") if is_package else module_name.split(".")[:-1]
    found: set[str] = set()
    for node in _walk_skipping_type_checking(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = package_parts[: len(package_parts) - (node.level - 1)]
                base = ".".join(base_parts + ([node.module] if node.module else []))
            else:
                base = node.module or ""
            if base:
                found.add(base)
            for alias in node.names:
                if alias.name != "*":
                    found.add(f"{base}.{alias.name}" if base else alias.name)
    return found


def _module_name(src_root: Path, py_file: Path) -> tuple[str, bool]:
    parts = list(py_file.relative_to(src_root).with_suffix("").parts)
    is_package = parts[-1] == "__init__"
    if is_package:
        parts = parts[:-1]
    return ".".join(parts), is_package


def build_graph(src_root: Path) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {}
    for py_file in sorted((src_root / "footmemo").rglob("*.py")):
        name, is_package = _module_name(src_root, py_file)
        graph[name] = module_imports(py_file, name, is_package)
    return graph


def _with_parents(name: str, graph: dict[str, set[str]]) -> list[str]:
    """모듈과 그 상위 패키지(__init__) 중 그래프에 있는 것. 상위 패키지 먼저."""
    parts = name.split(".")
    return [m for m in (".".join(parts[:i]) for i in range(1, len(parts) + 1)) if m in graph]


def _forbidden(imported: str, banned: set[str]) -> bool:
    if imported.split(".")[0] in banned:
        return True
    return any(_in_package(imported, b) for b in banned if "." in b)


def find_violations(src_root: Path) -> list[str]:
    graph = build_graph(src_root)
    violations: list[str] = []
    for rule, prefixes, banned, transitive in RULES:
        targets = [m for m in graph if any(_in_package(m, p) for p in prefixes)]
        if rule == "R3-openai-only-llm":
            targets = [m for m in targets if not _in_package(m, R3_EXEMPT)]
        for target in sorted(targets):
            # BFS: 경로(chain)를 함께 보관
            start = _with_parents(target, graph) if transitive else [target]
            queue: list[list[str]] = [[target] if m == target else [target, m] for m in start]
            seen = set(start)
            reported: set[str] = set()
            while queue:
                chain = queue.pop(0)
                for imported in sorted(graph[chain[-1]]):
                    if _forbidden(imported, banned):
                        key = " -> ".join(chain + [imported])
                        if imported not in reported:
                            reported.add(imported)
                            violations.append(f"{rule}: {key}")
                        continue
                    if not transitive or not _in_package(imported, "footmemo"):
                        continue
                    for nxt in _with_parents(imported, graph):
                        if nxt not in seen:
                            seen.add(nxt)
                            queue.append(chain + [nxt])
    return violations


# ---------------------------------------------------------------- tests

def make_src(tmp_path: Path, files: dict[str, str]) -> Path:
    src = tmp_path / "src"
    for rel, content in files.items():
        path = src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        # 패키지 __init__ 보장
        for parent in path.relative_to(src).parents:
            if str(parent) != ".":
                init = src / parent / "__init__.py"
                if not init.exists():
                    init.write_text("")
    return src


def test_a1_real_source_clean(repo_root):
    assert find_violations(repo_root / "src") == []


def test_a2_r1_direct(tmp_path):
    v = find_violations(make_src(tmp_path, {"footmemo/api/x.py": "import torch\n"}))
    assert len(v) == 1 and v[0].startswith("R1-no-gpu")


def test_a3_r1_transitive(tmp_path):
    src = make_src(tmp_path, {
        "footmemo/api/x.py": "from footmemo.memory import model\n",
        "footmemo/memory/model.py": "import transformers\n",
    })
    v = [x for x in find_violations(src) if x.startswith("R1-no-gpu")]
    assert v and "footmemo.memory.model" in v[0]


def test_a4_r1_package_init(tmp_path):
    src = make_src(tmp_path, {
        "footmemo/api/x.py": "from footmemo.memory.schemas import X\n",
        "footmemo/memory/schemas.py": "X = 1\n",
        "footmemo/memory/__init__.py": "import torch\n",
    })
    assert any(x.startswith("R1-no-gpu: footmemo.api.x") for x in find_violations(src))


def test_a5_lazy_import(tmp_path):
    src = make_src(tmp_path, {"footmemo/executive/y.py": "def f():\n    import torch\n"})
    assert any(x.startswith("R1-no-gpu") for x in find_violations(src))


def test_a6_type_checking_excluded(tmp_path):
    src = make_src(tmp_path, {"footmemo/api/x.py":
                              "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import torch\n"})
    assert find_violations(src) == []


def test_a7_r2_relative(tmp_path):
    src = make_src(tmp_path, {
        "footmemo/executive/z.py": "from ..canonical import queries\n",
        "footmemo/canonical/queries.py": "",
    })
    assert any(x.startswith("R2-no-canonical") for x in find_violations(src))


def test_a8_r2_entities(tmp_path):
    src = make_src(tmp_path, {
        "footmemo/entities/snap.py": "import footmemo.canonical.db\n",
        "footmemo/canonical/db.py": "",
    })
    assert any(x.startswith("R2-no-canonical") for x in find_violations(src))


def test_a9_r3(tmp_path):
    src = make_src(tmp_path, {"footmemo/synthesis/g.py": "from openai import OpenAI\n"})
    assert any(x.startswith("R3-openai-only-llm") for x in find_violations(src))


def test_a10_r3_llm_exempt(tmp_path):
    src = make_src(tmp_path, {"footmemo/llm/client.py": "import openai\n"})
    assert find_violations(src) == []


def test_a11_allowed(tmp_path):
    src = make_src(tmp_path, {"footmemo/api/x.py": "import fastapi, sqlalchemy\n"})
    assert find_violations(src) == []
