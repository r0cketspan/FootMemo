# -*- coding: utf-8 -*-
"""arch 2장 의존 규칙 1~3 을 AST 로 검사한다(제품 코드 아님) — 02 spec 4장, test.md A1~A11.

원칙: 함수 내부 지연 import 까지 검사하되 `if TYPE_CHECKING:` 블록은 제외한다.
R1(GPU 스택 금지)·R2(Canonical 금지)는 footmemo 내부 import 를 따라가는 전이 검사, R3(openai 는 llm 만)는 직접 검사.
"""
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


# ─────────────────────────────────────────────
# 패키지 포함 판정
# ─────────────────────────────────────────────
def _in_package(name: str, prefix: str) -> bool:
    """name 이 prefix 패키지 자신이거나 그 하위 모듈인지 판정한다."""
    return name == prefix or name.startswith(prefix + ".")


# ─────────────────────────────────────────────
# TYPE_CHECKING 조건 판별
# - `TYPE_CHECKING` 과 `typing.TYPE_CHECKING` 둘 다
# ─────────────────────────────────────────────
def _is_type_checking(test: ast.expr) -> bool:
    """if 조건이 TYPE_CHECKING 인지 판별한다."""
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")


# ─────────────────────────────────────────────
# TYPE_CHECKING 블록 제외 AST 순회
# - else 절은 실행되므로 검사 대상 (test A6)
# ─────────────────────────────────────────────
def _walk_skipping_type_checking(node: ast.AST):
    """TYPE_CHECKING if 본문을 건너뛰며 AST 노드를 순회한다."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.If) and _is_type_checking(child.test):
            for orelse in child.orelse:  # else 절은 실행되므로 검사
                yield orelse
                yield from _walk_skipping_type_checking(orelse)
            continue
        yield child
        yield from _walk_skipping_type_checking(child)


# ─────────────────────────────────────────────
# 모듈이 import 하는 이름 수집
# - `from a.b import c` 는 a.b 와 a.b.c 모두 기록 (c 가 서브모듈일 수 있음)
# - 상대 import 는 모듈 위치 기준으로 절대화 (test A7)
# ─────────────────────────────────────────────
def module_imports(py_file: Path, module_name: str, is_package: bool) -> set[str]:
    """파일의 모든 import 대상(지연 import 포함)을 절대 모듈 이름 집합으로 반환한다."""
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


# ─────────────────────────────────────────────
# 파일 경로 → 모듈 이름
# - __init__.py 는 패키지 이름
# ─────────────────────────────────────────────
def _module_name(src_root: Path, py_file: Path) -> tuple[str, bool]:
    """src 기준 파일 경로를 (모듈 이름, 패키지 여부)로 바꾼다."""
    parts = list(py_file.relative_to(src_root).with_suffix("").parts)
    is_package = parts[-1] == "__init__"
    if is_package:
        parts = parts[:-1]
    return ".".join(parts), is_package


# ─────────────────────────────────────────────
# import 그래프 구성
# ─────────────────────────────────────────────
def build_graph(src_root: Path) -> dict[str, set[str]]:
    """src/footmemo 아래 모든 모듈의 import 그래프를 만든다."""
    graph: dict[str, set[str]] = {}
    for py_file in sorted((src_root / "footmemo").rglob("*.py")):
        name, is_package = _module_name(src_root, py_file)
        graph[name] = module_imports(py_file, name, is_package)
    return graph


# ─────────────────────────────────────────────
# 모듈 + 상위 패키지
# - 상위 패키지 __init__ 도 import 시 실행되므로 포함 (test A4)
# ─────────────────────────────────────────────
def _with_parents(name: str, graph: dict[str, set[str]]) -> list[str]:
    """모듈과 그 상위 패키지(__init__) 중 그래프에 있는 것. 상위 패키지 먼저."""
    parts = name.split(".")
    return [m for m in (".".join(parts[:i]) for i in range(1, len(parts) + 1)) if m in graph]


# ─────────────────────────────────────────────
# 금지 대상 판정
# - 외부 패키지는 최상위 이름, 내부 금지 대상은 패키지 접두사로 판정
# ─────────────────────────────────────────────
def _forbidden(imported: str, banned: set[str]) -> bool:
    """imported 가 금지 집합에 해당하는지 판정한다."""
    if imported.split(".")[0] in banned:
        return True
    return any(_in_package(imported, b) for b in banned if "." in b)


# ─────────────────────────────────────────────
# 규칙 위반 탐색
# - BFS 로 import 경로(chain)를 함께 보관해 메시지에 표시 (test A3)
# - 같은 금지 대상은 대상 모듈당 한 번만 보고
# ─────────────────────────────────────────────
def find_violations(src_root: Path) -> list[str]:
    """RULES 를 적용해 위반 메시지 목록을 반환한다. 위반이 없으면 빈 리스트."""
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

# ─────────────────────────────────────────────
# 가짜 src 트리 생성
# - 중간 패키지 __init__.py 자동 생성
# ─────────────────────────────────────────────
def make_src(tmp_path: Path, files: dict[str, str]) -> Path:
    """tmp 경로에 주어진 파일들로 src 트리를 만든다."""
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


# ─────────────────────────────────────────────
# 실제 소스 무위반
# - 02 test.md A1
# ─────────────────────────────────────────────
def test_a1_real_source_clean(repo_root):
    """현재 src 가 의존 규칙을 위반하지 않는다."""
    assert find_violations(repo_root / "src") == []


# ─────────────────────────────────────────────
# R1 직접 위반
# - 02 test.md A2
# ─────────────────────────────────────────────
def test_a2_r1_direct(tmp_path):
    """api 의 torch 직접 import 를 R1 위반으로 잡는다."""
    v = find_violations(make_src(tmp_path, {"footmemo/api/x.py": "import torch\n"}))
    assert len(v) == 1 and v[0].startswith("R1-no-gpu")


# ─────────────────────────────────────────────
# R1 전이 위반
# - 02 test.md A3
# ─────────────────────────────────────────────
def test_a3_r1_transitive(tmp_path):
    """다른 모듈을 거친 transformers import 를 경로와 함께 잡는다."""
    src = make_src(tmp_path, {
        "footmemo/api/x.py": "from footmemo.memory import model\n",
        "footmemo/memory/model.py": "import transformers\n",
    })
    v = [x for x in find_violations(src) if x.startswith("R1-no-gpu")]
    assert v and "footmemo.memory.model" in v[0]


# ─────────────────────────────────────────────
# R1 패키지 __init__ 전이
# - 02 test.md A4
# ─────────────────────────────────────────────
def test_a4_r1_package_init(tmp_path):
    """상위 패키지 __init__ 의 torch import 도 잡는다."""
    src = make_src(tmp_path, {
        "footmemo/api/x.py": "from footmemo.memory.schemas import X\n",
        "footmemo/memory/schemas.py": "X = 1\n",
        "footmemo/memory/__init__.py": "import torch\n",
    })
    assert any(x.startswith("R1-no-gpu: footmemo.api.x") for x in find_violations(src))


# ─────────────────────────────────────────────
# 지연 import 탐지
# - 02 test.md A5
# ─────────────────────────────────────────────
def test_a5_lazy_import(tmp_path):
    """함수 안의 import 도 잡는다."""
    src = make_src(tmp_path, {"footmemo/executive/y.py": "def f():\n    import torch\n"})
    assert any(x.startswith("R1-no-gpu") for x in find_violations(src))


# ─────────────────────────────────────────────
# TYPE_CHECKING 제외
# - 02 test.md A6
# ─────────────────────────────────────────────
def test_a6_type_checking_excluded(tmp_path):
    """TYPE_CHECKING 블록 안 import 는 위반이 아니다."""
    src = make_src(tmp_path, {"footmemo/api/x.py":
                              "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import torch\n"})
    assert find_violations(src) == []


# ─────────────────────────────────────────────
# R2 상대 import 위반
# - 02 test.md A7
# ─────────────────────────────────────────────
def test_a7_r2_relative(tmp_path):
    """executive 의 상대 import canonical 을 잡는다."""
    src = make_src(tmp_path, {
        "footmemo/executive/z.py": "from ..canonical import queries\n",
        "footmemo/canonical/queries.py": "",
    })
    assert any(x.startswith("R2-no-canonical") for x in find_violations(src))


# ─────────────────────────────────────────────
# R2 entities 위반
# - 02 test.md A8
# ─────────────────────────────────────────────
def test_a8_r2_entities(tmp_path):
    """entities 의 canonical import 를 잡는다."""
    src = make_src(tmp_path, {
        "footmemo/entities/snap.py": "import footmemo.canonical.db\n",
        "footmemo/canonical/db.py": "",
    })
    assert any(x.startswith("R2-no-canonical") for x in find_violations(src))


# ─────────────────────────────────────────────
# R3 위반
# - 02 test.md A9
# ─────────────────────────────────────────────
def test_a9_r3(tmp_path):
    """llm 밖의 openai import 를 잡는다."""
    src = make_src(tmp_path, {"footmemo/synthesis/g.py": "from openai import OpenAI\n"})
    assert any(x.startswith("R3-openai-only-llm") for x in find_violations(src))


# ─────────────────────────────────────────────
# R3 예외
# - 02 test.md A10
# ─────────────────────────────────────────────
def test_a10_r3_llm_exempt(tmp_path):
    """footmemo.llm 의 openai import 는 허용한다."""
    src = make_src(tmp_path, {"footmemo/llm/client.py": "import openai\n"})
    assert find_violations(src) == []


# ─────────────────────────────────────────────
# 허용 경로
# - 02 test.md A11
# ─────────────────────────────────────────────
def test_a11_allowed(tmp_path):
    """fastapi·sqlalchemy import 는 위반이 아니다."""
    src = make_src(tmp_path, {"footmemo/api/x.py": "import fastapi, sqlalchemy\n"})
    assert find_violations(src) == []
