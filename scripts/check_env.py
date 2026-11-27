"""개발 환경 점검 스크립트 (01-env-setup, U-2/U-5/U-8).

표준 라이브러리만 사용한다. GPU 관련 항목은 자식 프로세스(sys.executable -c)에서 실행한다.
실행: .venv/bin/python scripts/check_env.py  (하나라도 실패하면 종료코드 1)
"""
from __future__ import annotations

import importlib.metadata
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GPU_TIMEOUT_S = 300
UNSLOTH_TIMEOUT_S = 600


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str          # 측정값(장치명, 버전 등) 또는 실패 사유
    hint: str = ""       # 실패 시 조치


def run_python_snippet(code: str, timeout_s: int) -> tuple[bool, str]:
    """sys.executable -c code 실행. returncode==0 이면 (True, stdout 마지막 줄), 아니면 (False, stderr 마지막 20줄).
    timeout 초과 시 (False, f"timeout {timeout_s}s")."""
    # 임시 cwd: import unsloth 가 cwd 에 만드는 unsloth_compiled_cache/ 가 저장소에 남지 않도록
    with tempfile.TemporaryDirectory() as cwd:
        try:
            proc = subprocess.run(
                [sys.executable, "-c", code],
                capture_output=True, text=True, timeout=timeout_s, cwd=cwd,
            )
        except subprocess.TimeoutExpired:
            return False, f"timeout {timeout_s}s"
    if proc.returncode == 0:
        lines = proc.stdout.strip().splitlines()
        return True, lines[-1] if lines else ""
    return False, "\n".join(proc.stderr.strip().splitlines()[-20:])


def check_python() -> CheckResult:
    ver = ".".join(map(str, sys.version_info[:3]))
    venv = REPO / ".venv"
    in_venv = Path(sys.prefix).resolve() == venv.resolve()
    ok = sys.version_info[:2] == (3, 12) and in_venv
    return CheckResult("python", ok, f"{ver}, prefix={sys.prefix}",
                       "" if ok else ".venv/bin/python 으로 실행(scripts/setup_venv.sh 참고)")


def check_stdlib() -> CheckResult:
    try:
        import bz2  # noqa: F401
        import lzma  # noqa: F401
        import sqlite3
    except ImportError as e:
        return CheckResult("stdlib", False, str(e), "python3.12 빌드의 sqlite3/lzma/bz2 확인(spec 2장)")
    return CheckResult("stdlib", True, f"sqlite {sqlite3.sqlite_version}")


def check_pins() -> CheckResult:
    mismatches = []
    count = 0
    for line in (REPO / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, want = line.split("==", 1)
        count += 1
        try:
            got = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            got = "미설치"
        if got != want:
            mismatches.append(f"{name}=={want}(설치 {got})")
    if mismatches:
        return CheckResult("pins", False, "불일치: " + ", ".join(mismatches),
                           "bash scripts/setup_venv.sh 재실행")
    return CheckResult("pins", True, f"{count}개 일치")


TORCH_CUDA_CODE = """
import torch
assert torch.cuda.is_available(), "torch.cuda.is_available() == False"
name = torch.cuda.get_device_name(0)
cap = torch.cuda.get_device_capability(0)
assert cap == (8, 9), f"capability {cap} != (8, 9)"
total = torch.cuda.get_device_properties(0).total_memory / 2**30
print(f"{name}, sm_{cap[0]}{cap[1]}, cuda {torch.version.cuda}, torch {torch.__version__}, vram {total:.1f}GiB")
"""

BF16_CODE = """
import torch
assert torch.cuda.is_bf16_supported(), "bf16 미지원"
print("bf16 supported")
"""

BNB_4BIT_CODE = """
import torch, bitsandbytes as bnb
lin = bnb.nn.Linear4bit(64, 64, bias=False, compute_dtype=torch.bfloat16, quant_type="nf4").cuda()
x = torch.randn(2, 64, device="cuda", dtype=torch.bfloat16)
y = lin(x); torch.cuda.synchronize()
assert y.shape == (2, 64) and torch.isfinite(y).all()
print("ok", bnb.__version__)
"""

UNSLOTH_CODE = """
import unsloth
print("ok", unsloth.__version__)
"""

TRITON_JIT_CODE = """
import torch, triton
import triton.language as tl

@triton.jit
def add_kernel(x_ptr, y_ptr, out_ptr, n, BLOCK: tl.constexpr):
    pid = tl.program_id(0)
    offs = pid * BLOCK + tl.arange(0, BLOCK)
    mask = offs < n
    x = tl.load(x_ptr + offs, mask=mask)
    y = tl.load(y_ptr + offs, mask=mask)
    tl.store(out_ptr + offs, x + y, mask=mask)

n = 1000
x = torch.randn(n, device="cuda")
y = torch.randn(n, device="cuda")
out = torch.empty_like(x)
add_kernel[(triton.cdiv(n, 128),)](x, y, out, n, BLOCK=128)
torch.cuda.synchronize()
assert torch.allclose(out, x + y)
print("ok", triton.__version__)
"""


def _snippet_check(name: str, code: str, timeout_s: int, hint: str) -> CheckResult:
    ok, out = run_python_snippet(code, timeout_s)
    return CheckResult(name, ok, out, "" if ok else hint)


def check_torch_cuda() -> CheckResult:
    return _snippet_check("torch_cuda", TORCH_CUDA_CODE, GPU_TIMEOUT_S,
                          "드라이버/torch wheel 확인. 실패 시 requirements.txt 주석의 cu126 대안(사용자 승인 후)")


def check_bf16() -> CheckResult:
    return _snippet_check("bf16", BF16_CODE, GPU_TIMEOUT_S, "GPU bf16 지원 확인")


def check_bnb_4bit() -> CheckResult:
    return _snippet_check("bnb_4bit", BNB_4BIT_CODE, GPU_TIMEOUT_S, "bitsandbytes CUDA 바이너리 확인")


def check_unsloth() -> CheckResult:
    return _snippet_check("unsloth", UNSLOTH_CODE, UNSLOTH_TIMEOUT_S, "unsloth/unsloth_zoo/xformers 버전 호환 확인")


def check_triton_jit() -> CheckResult:
    # @triton.jit 은 소스 파일이 필요해 -c 로는 실행 불가 → 임시 .py 파일을 자식 프로세스에서 runpy 로 실행
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "triton_add.py"
        path.write_text(TRITON_JIT_CODE, encoding="utf-8")
        return _snippet_check("triton_jit", f"import runpy; runpy.run_path({str(path)!r})", GPU_TIMEOUT_S,
                              "gcc(build-essential)와 python3.12-dev 설치 확인(U-8)")


def check_node() -> CheckResult:
    nvm_root = str(Path.home() / ".nvm") + os.sep
    node, npm = shutil.which("node"), shutil.which("npm")
    hint = "새 셸에서 nvm use 24"
    for label, path in (("node", node), ("npm", npm)):
        if not path or not path.startswith(nvm_root):
            return CheckResult("node", False, f"which {label}={path}", hint)
    want = (REPO / ".nvmrc").read_text(encoding="utf-8").strip()
    try:
        ver = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return CheckResult("node", False, f"node --version 실패: {e}", hint)
    m = re.match(r"v(\d+)\.", ver)
    if not m or m.group(1) != want:
        return CheckResult("node", False, f"node {ver} != .nvmrc {want}", hint)
    return CheckResult("node", True, f"node {ver}, {node}")


def check_git() -> CheckResult:
    try:
        proc = subprocess.run(["git", "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return CheckResult("git", False, str(e), "git 설치 확인")
    if proc.returncode != 0:
        return CheckResult("git", False, proc.stderr.strip(), "git 설치 확인")
    return CheckResult("git", True, proc.stdout.strip())


CHECKS = [
    check_python, check_stdlib, check_pins, check_torch_cuda, check_bf16,
    check_bnb_4bit, check_unsloth, check_triton_jit, check_node, check_git,
]


def main() -> int:
    results = []
    for check in CHECKS:
        try:
            r = check()
        except Exception as e:  # 한 항목 실패가 나머지 점검을 막지 않도록
            r = CheckResult(check.__name__.removeprefix("check_"), False, f"{type(e).__name__}: {e}")
        results.append(r)
        line = f"[{'PASS' if r.ok else 'FAIL'}] {r.name} — {r.detail}"
        if not r.ok and r.hint:
            line += f" (hint: {r.hint})"
        print(line, flush=True)
    n_pass = sum(r.ok for r in results)
    print(f"요약: {n_pass} PASS / {len(results) - n_pass} FAIL")
    return 0 if n_pass == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
