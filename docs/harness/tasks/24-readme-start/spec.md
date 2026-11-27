# 24-readme-start 스펙 — README '시작하기' 갱신

- 트랙: I / 브랜치: `task/24-readme-start` / 의존: 23(최소 22)
- 관련 ID: D21, NFR-16, NFR-04
- GPU / API / 수동: — / — / 수동(새 셸 재현 확인)
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
`README.md`의 **`## 7. 시작하기` 절만**(현재 README.md:232-263) 실제 구현된 명령으로 교체해, 새 셸에서 문서 순서대로 따라 하면 설치 → 데이터 → 학습 → 평가 → 서비스 기동까지 재현되게 한다.

수정 범위 규칙
- 변경 허용: `## 7. 시작하기` 제목 다음 줄부터 `## 8. 데이터 · 라이선스` 직전 `---`까지.
- 단, 그 안의 **"아키텍처 그림 재생성" 하위 블록(README.md:258-263)은 내용 그대로 유지**(오케스트레이터 소관 — `docs/diagrams`, `docs/assets` 관련).
- 그 외 절, 배지, 상단 "현재 상태" 문구(README.md:18, 31), 목차 앵커는 변경 금지. 갱신이 필요해 보이면 보고만 한다(아래 6절).
- 목차 링크 `#7-시작하기`가 계속 동작하도록 제목 문자열 `## 7. 시작하기` 유지.

## 2. 의존 인터페이스(가정 → 작성 시점에 실물로 확인)
README에 쓰는 모든 명령·경로·env 이름은 작성 시점에 실제 파일로 확인하고, 변경 보고에 근거(`path:line` 또는 `--help` 출력)를 붙인다. 확인 못 한 항목은 README에 쓰지 않는다.

| 항목 | 확인 대상 |
|---|---|
| 시스템 패키지 | program_list 3장 명령, 01 `scripts/setup_venv.sh`, `scripts/check_env.py` |
| Node | `.nvmrc`, nvm v0.41.0 설치 명령(01에서 실제 사용한 명령) |
| Python 설치 | `scripts/setup_venv.sh` 내용 |
| `.env` | `.env.example`의 키 이름(에이전트는 `.env` 자체를 열지 않음) |
| DB | `scripts/backup_app_db.sh`, `alembic.ini` |
| CLI | `footmemo --help` 및 각 서브커맨드 `--help` 출력(fetch-data, build-canonical, build-docs, define-tests, gen-qa, split, train, eval, verify, admin create/set-password, cost report) |
| 스크립트 | `scripts/run_memory.sh`, `run_api.sh`, `run_web.sh`(dev/start), `run_tensorboard.sh`, `smoke_pipeline.sh`의 인자·env(`MEMORY_ADAPTER_PATH`, 포트 env) |
| 규모 전환 | `configs/qa_generation.yaml`의 scale 키(23에서 사용한 방식) |
| 포트·URL | 3000 / 8000 / 8011 / 6006, 127.0.0.1 |

## 3. 새 '시작하기' 절 구성 (하위 제목·순서 고정)
```text
## 7. 시작하기
> 검증 환경 한 줄(WSL2 Ubuntu 22.04, RTX 4060 8GB, Python 3.12, Node 24) + "명령은 저장소 루트 기준"
### 7.1 시스템 패키지 (sudo, 최초 1회)        — deadsnakes·python3.12·build-essential·graphviz, sqlite3/lzma/bz2 import 확인
### 7.2 Node.js 24 (nvm)                      — nvm 설치 → 새 셸 → nvm install → which node npm 이 ~/.nvm 인지 확인
### 7.3 Python 환경                            — scripts/setup_venv.sh(또는 동등 명령), python scripts/check_env.py
### 7.4 OpenAI 키                              — cp .env.example .env 후 사용자가 직접 기입, Git 제외 안내, 하드캡 $20
### 7.5 앱 DB 준비                             — scripts/backup_app_db.sh → alembic upgrade head (스키마 변경 시마다 백업 먼저)
### 7.6 관리자 계정                            — footmemo admin create <username> / 분실 시 admin set-password
### 7.7 데이터 · 학습 · 평가                   — GPU 규칙(Memory 서버 먼저 중지) → smoke: scripts/smoke_pipeline.sh / 단계별 CLI 목록 / full 전환(scale) / 비용 확인 footmemo cost report
### 7.8 서비스 기동                            — 터미널별: MEMORY_ADAPTER_PATH=… scripts/run_memory.sh, scripts/run_api.sh, scripts/run_web.sh, scripts/run_tensorboard.sh / 접속 URL 표
### 7.9 운영 명령                              — footmemo verify --pending, footmemo cost report, footmemo eval --groups …
### 7.10 문제 해결                             — 표: "GPU 사용 중" 종료 / 채팅 uncertain(memory_unavailable) / 관리자 401 / cost_cap / 마이그레이션 실패 시 백업 복원
(기존) **아키텍처 그림 재생성** 블록 — 원문 그대로
```
- 명령은 ```bash 블록, 사용자 수동 단계(sudo·키 기입·비밀번호 입력)는 각 블록 위 한 줄로 "(직접 실행)" 표시.
- 백그라운드 `&` 연결 대신 터미널별 실행으로 안내(로그 확인·Ctrl+C 종료가 쉬움).
- 실측 수치(학습 시간·VRAM·비용)는 쓰지 않는다(결과 보고는 다른 절 소관, NFR-13). 필요하면 "smoke 실행 시 OpenAI 비용이 발생" 정도의 정성 안내만.
- 비밀값 예시는 `OPENAI_API_KEY=sk-...` 형태의 자리표시자만.

## 4. 엣지케이스
- 23이 아직 안 끝난 상태(22까지만) → full 전환 방법은 "G-smoke 승인 후" 조건부로 기재, 검증되지 않은 명령은 제외.
- `scripts/setup_venv.sh`가 torch 인덱스 전환 분기를 가지면 기본 경로만 쓰고 전환은 주석으로 한 줄.
- 목차·앵커 문자열 변경 금지.

## 5. 실패 모드와 복구
| 실패 | 감지 | 복구 |
|---|---|---|
| 문서 명령 오류 | HITL 새 셸 재현 실패 | 해당 줄 수정 후 재확인 |
| 범위 밖 수정 | test.md ① 범위 검사 실패 | 해당 hunk 되돌림 |
| 롤백 | — | README 단일 파일 → 커밋 revert |

## 6. 보고만 하는 항목(수정 금지)
- README.md:18 상태 배지 "설계 완료 · 구현 전", README.md:31 "현재 상태: … 구현 전" 문구 — 구현 완료 후 갱신 필요 여부를 오케스트레이터에 보고.
- README.md:260 `pip install diagrams cairosvg` — `cairosvg`가 requirements.txt 고정 목록(arch 1.2)에 없음. 유지하되 보고.
- README 5.2의 버전 표가 01 실측(U-2) 결과와 다르면 보고.

## 7. 완료 기준 (DoD)
- [ ] test.md ① 범위 검사 통과(7절 외 바이트 동일, 그림 재생성 블록 동일).
- [ ] README의 모든 명령·경로에 근거(`path:line` 또는 `--help`) 매핑표를 변경 보고에 첨부.
- [ ] HITL: 새 셸에서 7.3~7.8을 순서대로 수행해 웹 채팅 1회·관리자 로그인까지 성공(7.1·7.2는 이미 설치된 환경이면 확인 명령만).
- [ ] 6절 보고 항목 전달.
