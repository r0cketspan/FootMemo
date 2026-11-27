# 01-env-setup — 개발 환경 구성 (spec)

- 트랙 0 / 의존: 없음 / 브랜치: `task/01-env-setup` (단, 첫 커밋은 `main`)
- 관련 ID: NFR-16, NFR-04, NFR-05, NFR-03, D13, A13, U-2, U-5, U-8, P-1, P-5a/b, P-6
- 근거: program_list.md:49, :80-81, :125-136 / architecture.md 1장 / stack_candidates.md E-1~E-5

## 1. 목표
1. Python 3.12 venv(`.venv`)에 arch 1.2 고정 버전 + `python-dotenv`(P-1)를 설치하고 `footmemo` 패키지를 editable로 설치할 수 있게 한다.
2. Git 저장소를 `main` 기본 브랜치로 만들고 `.env`·`.claude/settings.local.json`이 추적되지 않음을 확인한 뒤 첫 커밋(P-5a 범위)을 만든다.
3. Node 24를 nvm v0.41.0으로 설치한다(P-6: 에이전트 실행, `~/.bashrc` 수정 포함).
4. `scripts/check_env.py`로 U-2/U-8/U-5를 실측해 전 항목 PASS를 확인한다.

## 2. 사전 조건 (사용자 수동, sudo)
에이전트는 sudo 비밀번호를 입력할 수 없다(stack_candidates.md E-5). 사용자가 아래를 순서대로 실행한다. Ubuntu 22.04 기본 이미지에 `add-apt-repository`가 없으므로 `software-properties-common`을 먼저 설치한다.
```bash
sudo apt update && sudo apt install -y software-properties-common
sudo add-apt-repository -y ppa:deadsnakes/ppa && sudo apt update
sudo apt install -y python3.12 python3.12-venv python3.12-dev build-essential graphviz
python3.12 -c "import sqlite3, lzma, bz2; print(sqlite3.sqlite_version)"   # U-8
```
- 마지막 명령 실패 시(`_sqlite3` 등 누락) 작업 중단 → 사용자에게 보고(`libsqlite3-0` 설치 여부 확인). 에이전트가 우회책(pysqlite3 등)을 임의 적용하지 않는다.
- 기존 `/usr/local/bin/python3.11`, `/usr/bin/python3` alternatives는 변경하지 않는다(A13, NFR-16).

## 3. 산출 파일

### 3.1 `.gitignore`
아래 항목을 정확히 포함한다(순서 무관).
```
*:Zone.Identifier
.env
.env.*
!.env.example
.venv/
__pycache__/
*.pyc
*.egg-info/
.pytest_cache/
data/
models/
run/
experiments/
reports/
web/node_modules/
web/.next/
.claude/settings.local.json
```
- `docs/diagrams/__pycache__/`가 현재 존재하므로(`ls docs/diagrams` 실측) `__pycache__/` 규칙이 첫 커밋 전에 있어야 한다.

### 3.2 `.env.example`
키 이름만, 값 비움. 선택 항목은 주석으로 기본값 표기(02 config의 키 이름과 동일해야 함 — 02 spec 3.1 표).
```
OPENAI_API_KEY=
# 선택(기본값): 아래는 필요할 때만 주석 해제
# FOOTMEMO_API_HOST=127.0.0.1
# FOOTMEMO_API_PORT=8000
# FOOTMEMO_MEMORY_HOST=127.0.0.1
# FOOTMEMO_MEMORY_PORT=8001
# FOOTMEMO_MEMORY_URL=http://127.0.0.1:8001
# FOOTMEMO_WEB_PORT=3000
# FOOTMEMO_TENSORBOARD_PORT=6006
# FOOTMEMO_APP_DB_URL=sqlite:///<프로젝트 루트>/data/app/app.db
# FOOTMEMO_CORS_ORIGINS=
# MEMORY_ADAPTER_PATH=
# FOOTMEMO_MEMORY_MAX_NEW_TOKENS=128
```
- 에이전트는 `.env`를 생성·읽기·수정하지 않는다(NFR-04, CLAUDE.md §5). 기존 `.env`(존재 확인만, 내용 미열람)는 그대로 둔다.

### 3.3 `.nvmrc`
내용 한 줄: `24`

### 3.4 `pyproject.toml`
```toml
[build-system]
requires = ["setuptools>=69"]
build-backend = "setuptools.build_meta"

[project]
name = "footmemo"
version = "0.0.0"
requires-python = ">=3.12,<3.13"
dependencies = []          # 버전은 requirements.txt에서 == 고정(arch 8장)

[project.scripts]
footmemo = "footmemo.cli:main"

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-m 'not gpu and not network'"
markers = [
  "gpu: 로컬 GPU 필요(기본 제외, -m gpu 로 실행)",
  "network: 네트워크 필요(기본 제외, -m network 로 실행)",
]
```
- `footmemo.cli:main`은 02에서 생성된다. 01 시점에 `footmemo` 명령을 실행하면 ImportError가 나는 것은 정상(01 DoD에 포함하지 않음).

### 3.5 `requirements.txt` (전부 `==`)
arch 1.2 표 그대로 + P-1의 `python-dotenv`. 각 줄 `패키지==버전`, 영역별 주석.
```
# 학습/추론 (torch: PyPI 기본 wheel = CUDA 13.0 번들. GPU 점검 실패 시 아래 대안 참고)
# 대안(U-2 실패 시, 사용자 승인 후): pip install --index-url https://download.pytorch.org/whl/cu126 torch==2.14.1+cu126 torchvision==0.29.2+cu126
torch==2.14.1
torchvision==0.29.2
triton==3.8.0
unsloth==2026.11.12
unsloth_zoo==2026.11.12
transformers==5.17.0
trl==1.15.0
peft==0.22.0
bitsandbytes==0.50.2
accelerate==1.16.0
datasets==4.8.5
xformers==0.0.36
torchao==0.18.0
cut-cross-entropy==25.1.1
# 로깅
tensorboard==2.21.0
# 웹/DB
fastapi==0.165.0
uvicorn==0.54.0
sqlalchemy==2.1.9
alembic==1.20.1
httpx==0.29.0
argon2-cffi==25.1.0
# LLM
openai==3.60.0
tiktoken==0.14.0
# 데이터/매칭/설정
pandas==3.1.1
pyyaml==6.0.4
rapidfuzz==3.14.6
python-dotenv==1.2.4
# 테스트/문서
pytest==9.2.0
diagrams==0.25.1
```
- `python-dotenv==1.2.4`: 2026-11-28 PyPI JSON 최신, `requires_python >=3.10` (에이전트 조회). 다른 버전은 arch 1.2 근거.
- `torchvision+cu126` 버전 문자열은 미확인 — 대안 주석은 실패 시 사용자 승인 후 검증.
- 전이 의존(pydantic, numpy 등)은 고정하지 않는다. 실제 설치 버전은 02 `runmeta`가 기록(NFR-03).

### 3.6 `src/footmemo/__init__.py`
```python
"""FootMemo: MeMo 기반 월드컵 지식 Memory 프로젝트."""
__version__ = ""
```
- torch 등 무거운 import 금지(02 의존 규칙 1의 전제).

### 3.7 `scripts/setup_venv.sh`
- `#!/usr/bin/env bash`, `set -euo pipefail`, 저장소 루트 = 스크립트 디렉터리의 상위(`cd "$(dirname "$0")/.."`).
- 동작 순서:
  1. `command -v python3.12` 없으면 `"python3.12 없음: spec 2장 apt 명령을 먼저 실행하세요"` 출력 후 exit 1.
  2. `.venv`가 없으면 `python3.12 -m venv .venv`. **있으면 재사용**(삭제·재생성 금지). 기존 `.venv`의 `python --version`이 3.12가 아니면 메시지 출력 후 exit 1(사용자가 직접 처리).
  3. `.venv/bin/python -m pip install --upgrade pip`
  4. `.venv/bin/python -m pip install -r requirements.txt -e .`
  5. 끝에 `"다음: .venv/bin/python scripts/check_env.py"` 안내.
- torch 인덱스 전환은 스크립트에 넣지 않고 requirements.txt 주석으로만 남긴다(실패 시 사용자 결정).

### 3.8 `scripts/check_env.py`
단독 실행 스크립트(패키지 import 없음, 표준 라이브러리만으로 동작 — 각 GPU 항목은 자식 프로세스에서 실행).

```python
@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str          # 측정값(장치명, 버전 등) 또는 실패 사유
    hint: str = ""       # 실패 시 조치

def run_python_snippet(code: str, timeout_s: int) -> tuple[bool, str]:
    """sys.executable -c code 실행. returncode==0 이면 (True, stdout 마지막 줄), 아니면 (False, stderr 마지막 20줄).
    timeout 초과 시 (False, f"timeout {timeout_s}s")."""

def check_python() -> CheckResult          # sys.version_info[:2]==(3,12) 이고 sys.prefix 가 <repo>/.venv
def check_stdlib() -> CheckResult          # import sqlite3, lzma, bz2 성공 → detail=f"sqlite {sqlite3.sqlite_version}"
def check_pins() -> CheckResult            # requirements.txt 의 각 'name==ver' 를 importlib.metadata.version(name)과 비교, 불일치 목록
def check_torch_cuda() -> CheckResult      # 자식: torch.cuda.is_available(), get_device_name(0), get_device_capability(0)==(8,9), torch.version.cuda
def check_bf16() -> CheckResult            # 자식: torch.cuda.is_bf16_supported()
def check_bnb_4bit() -> CheckResult        # 자식: 아래 코드
def check_unsloth() -> CheckResult         # 자식: import unsloth (timeout 600)
def check_triton_jit() -> CheckResult      # 자식: 아래 코드 (U-8: gcc 필요 여부)
def check_node() -> CheckResult            # which node/npm 둘 다 ~/.nvm/ 하위, `node --version` 메이저 == .nvmrc
def check_git() -> CheckResult             # git --version 성공
def main() -> int                          # 전 항목 실행(앞 항목 실패해도 계속), 출력, 하나라도 실패면 1
```
- bnb 4bit 코드(자식 프로세스):
```python
import torch, bitsandbytes as bnb
lin = bnb.nn.Linear4bit(64, 64, bias=False, compute_dtype=torch.bfloat16, quant_type="nf4").cuda()
x = torch.randn(2, 64, device="cuda", dtype=torch.bfloat16)
y = lin(x); torch.cuda.synchronize()
assert y.shape == (2, 64) and torch.isfinite(y).all()
print("ok", bnb.__version__)
```
- triton JIT 코드(자식 프로세스): `@triton.jit` 벡터 덧셈 커널(BLOCK=128)로 길이 1000 텐서 `x+y` 계산 후 `torch.allclose` 검증, `print("ok", triton.__version__)`.
- 출력 형식(한 항목 한 줄): `[PASS] torch_cuda — NVIDIA GeForce RTX 4060, sm_89, cuda 13.0` / `[FAIL] node — which npm=/mnt/d/... (hint: 새 셸에서 nvm use 24)`. 마지막 줄 `요약: N PASS / M FAIL`.
- timeout: torch/bf16/bnb/triton 300초, unsloth 600초.
- 항목 이름(고정, 테스트·보고에서 참조): `python`, `stdlib`, `pins`, `torch_cuda`, `bf16`, `bnb_4bit`, `unsloth`, `triton_jit`, `node`, `git`.
- 이 스크립트는 `.env`를 읽지 않는다.

## 4. 실행 절차 (에이전트, 사용자 사전 조건 완료 후)
1. `.gitignore` 작성(3.1). → 확인: 파일 존재.
2. `git init -b main` (`init.defaultBranch` 전역 설정 없음 — 실측). → `git status --porcelain --ignored`에서 `.env`, `.claude/settings.local.json`, `docs/diagrams/__pycache__/`가 `!!`(ignored)로만 나오고 `??`로 나오지 않음을 확인. 하나라도 `??`면 중단·보고.
3. 첫 커밋(P-5a): **명시 경로만** `git add docs/harness CLAUDE.md worldcup-memory-project.md README.md docs/assets docs/diagrams` → `git diff --cached --name-only`에 `.env`가 없음을 재확인 → 커밋.
   - 메시지(CLAUDE.md §6): `[Docs] : 📝 하네스 문서·README·다이어그램 초기 커밋` + 빈 줄 + 본문 + `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`. Claude Co-Authored-By 줄은 넣지 않는다(CLAUDE.md §6).
   - 커밋 전 **저장소 로컬** 설정(사용자 결정): `git config --local user.name "최재영"`, `git config --local user.email "choi.debugs.y@gmail.com"`. 전역(`--global`) 설정은 건드리지 않는다. 확인: `git config --local --get user.name`/`user.email` 값 일치, `git log -1 --format='%an <%ae>'` = `최재영 <choi.debugs.y@gmail.com>`.
4. `git switch -c task/01-env-setup` → 3.2~3.8 파일 작성 → 커밋.
5. `scripts/setup_venv.sh` 실행.
6. nvm(P-6):
   ```bash
   curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.41.0/install.sh | bash
   export NVM_DIR="$HOME/.nvm"; . "$NVM_DIR/nvm.sh"
   nvm install 24 && nvm alias default 24
   ```
   - 에이전트 셸은 비대화형이라 `~/.bashrc`가 적용되지 않을 수 있다. 에이전트가 node를 확인할 때는 `bash -ic '...'` 또는 위 `export/. nvm.sh` 후 실행.
7. `.venv/bin/python scripts/check_env.py` 실행(새 대화형 셸 기준 — `bash -ic`). 결과 전문을 보고에 첨부.

## 5. 엣지케이스
| 상황 | 동작 |
|---|---|
| `.venv`가 이미 있고 3.12 | 재사용, pip install만 다시 수행 |
| `.venv`가 3.12 아님 | setup_venv.sh 종료(1), 삭제하지 않음. 사용자에게 `rm -rf .venv` 여부 질의(파괴 명령 승인 필요) |
| torch 설치 실패/ `torch_cuda` FAIL | 작업 중단·보고. cu126 전환은 사용자 승인 후(requirements 주석 경로) |
| `which npm`이 `/mnt/d/...` | 새 대화형 셸에서 재확인. 여전히 Windows npm이면 FAIL로 보고(PATH 순서 문제, `~/.bashrc` 수동 확인 필요) |
| 이미 `.git` 존재 | `git init` 생략, 상태만 보고 |
| `git status`에 `.env`가 `??` | 즉시 중단, 커밋 금지 |

## 6. 실패 모드와 복구 (CLAUDE.md §5)
| 실패 | 감지 | 복구/롤백 |
|---|---|---|
| pip 해석/설치 실패 | setup_venv.sh 비정상 종료 | `.venv` 보존. 원인 보고 → 사용자 결정(버전/인덱스) |
| GPU 런타임 실패(U-2) | check_env FAIL 항목 | 해당 항목 stderr 보고. requirements.txt 변경은 별도 승인 |
| nvm 설치가 `~/.bashrc`를 수정 | — | 수정 내용은 nvm 설치 스크립트가 추가한 3줄 블록뿐. 되돌리기 = 해당 블록 삭제 + `~/.nvm` 삭제(사용자 승인) |
| 첫 커밋에 잘못된 파일 포함 | `git show --stat HEAD` | push 전이므로 `git reset --soft HEAD~1`로 되돌림(사용자 승인 후 — 파괴적 명령 규칙) |

## 7. 완료 기준 (DoD)
- [ ] `.venv/bin/python scripts/check_env.py` 전 항목 `[PASS]`, 종료코드 0 (출력 전문 보고).
- [ ] `git status --porcelain`에 `.env`, `.claude/settings.local.json` 미표시. `git ls-files | grep -E '^\.env$|settings\.local'` 결과 없음.
- [ ] `main`에 첫 커밋 1개(P-5a 범위만), `task/01-env-setup`에 3.2~3.8 파일 커밋.
- [ ] 기본 브랜치 `main`, 저장소 로컬 `user.name=최재영`·`user.email=choi.debugs.y@gmail.com`(전역 설정 불변 — 작업 전후 `git config --global --get user.name` 값 동일).
- [ ] `/usr/local/bin/python3.11 --version`, `readlink -f /usr/bin/python3` 결과가 작업 전과 동일(전후 출력 보고).
