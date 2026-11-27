# 01-env-setup — 테스트 설계

## ① 단위테스트 (pytest)
이 작업은 환경 구성 작업이라 pytest 대상 코드가 없다(program_list.md:49 "check_env.py 자체가 점검 스크립트"). `tests/` 디렉터리는 02에서 생성된다.
대신 아래 정적 확인을 에이전트가 수행하고 결과를 보고한다(결정적, GPU·네트워크 불필요).

| # | 대상 | 확인 방법 | 기대 |
|---|---|---|---|
| S1 | requirements.txt | 주석·빈 줄 제외 모든 줄이 정규식 `^[A-Za-z0-9_.\-]+==[^=\s]+$` | 전 줄 일치, 29개 패키지 |
| S2 | requirements.txt | arch 1.2 표의 패키지 집합 + `python-dotenv` 와 동일 | 누락·추가 없음 |
| S3 | .gitignore | 3.1 목록의 각 줄 포함 | 전부 포함 |
| S4 | .env.example | `=` 뒤 값이 비어 있음(주석 줄 제외) | `OPENAI_API_KEY=` 한 줄만 활성 |
| S5 | pyproject.toml | `python -c "import tomllib;..."`로 파싱, `project.scripts.footmemo == "footmemo.cli:main"`, `requires-python == ">=3.12,<3.13"`, pytest markers에 gpu·network | 전부 참 |
| S6 | check_env.py | `python -m py_compile scripts/check_env.py` | 성공 |
| S7 | src/footmemo/__init__.py | `.venv/bin/python -c "import footmemo, sys; assert 'torch' not in sys.modules"` | 성공 |

## ② HITL (사용자 직접 실행)

### H1. Python 3.12 설치 (sudo)
1. spec 2장 명령 4줄 실행.
2. 확인: 마지막 명령이 SQLite 버전 문자열(예: `3.37.2`)을 출력.
3. 실패 시: 출력 전문을 에이전트에 전달. 작업 중단.

### H2. Git 상태 확인 (에이전트 실행 후 사용자 확인)
```bash
cd ~/workspaces/FootMemo
git log --oneline --all
git status --porcelain --ignored | grep -E '\.env|settings\.local'
git ls-files | grep -E '^\.env$|settings\.local' ; echo "exit=$?"
```
- 기대: 커밋 2개(main 1, task/01-env-setup 1). grep 결과는 `!! .env`, `!! .claude/settings.local.json` 형태(ignored)만. 마지막 명령 `exit=1`(추적 파일 없음).

### H3. venv·패키지
```bash
bash scripts/setup_venv.sh
.venv/bin/python -c "import torch, sqlite3; print(torch.__version__, sqlite3.sqlite_version)"
```
- 기대: `2.14.1...` 와 SQLite 버전 출력.

### H4. Node (새 터미널 창을 열고)
```bash
which node npm
node --version
cat .nvmrc
```
- 기대: 두 경로 모두 `/home/<user>/.nvm/versions/node/v24.x.x/bin/...`, `node --version`이 `v24.`로 시작. `/mnt/d/...`가 나오면 FAIL.

### H5. 환경 점검 (새 터미널에서)
```bash
.venv/bin/python scripts/check_env.py
```
- 기대: 10줄 모두 `[PASS]`, 마지막 `요약: 10 PASS / 0 FAIL`, `echo $?` → 0.
- 확인 포인트: `torch_cuda` 줄에 `RTX 4060`, `sm_89`; `bnb_4bit`·`unsloth`·`triton_jit` PASS(U-2, U-8 실측 결과). 실패 항목이 있으면 hint와 함께 에이전트에 전달.

### H6. 기존 인터프리터 비변경
```bash
/usr/local/bin/python3.11 --version; readlink -f /usr/bin/python3
```
- 기대: 작업 전과 동일(에이전트가 작업 전 값을 보고서에 기록).

### H7. 저장소 로컬 git 사용자·기본 브랜치
```bash
git branch --show-current; git config --local --get user.name; git config --local --get user.email
git log main -1 --format='%an <%ae>'; git config --global --get user.name
```
- 기대: `main`(첫 커밋 직후), `최재영`, `choi.debugs.y@gmail.com`, `최재영 <choi.debugs.y@gmail.com>`. 전역 user.name은 작업 전 값과 동일(에이전트가 작업 전 값을 기록).
