# 24-readme-start 테스트 설계

## ① 자동 검증 (단위테스트 대상 없음 — 범위 검사·링크 검사만, scratch 스크립트로 수행·커밋 안 함)

| # | 검사 | 방법 | 기대 |
|---|---|---|---|
| 1 | 범위 | `git show HEAD:README.md`와 작업본을 `## 7. 시작하기` / `## 8. 데이터 · 라이선스` 경계로 3분할해 비교(scratch Python) | 앞부분·뒷부분 바이트 동일 |
| 2 | 그림 재생성 블록 보존 | HEAD의 "**아키텍처 그림 재생성**"부터 코드블록 끝까지 문자열이 작업본에 그대로 포함 | True |
| 3 | 목차 앵커 | 작업본에 `## 7. 시작하기` 정확히 1회, 목차 `(#7-시작하기)` 유지 | True |
| 4 | 명령 존재 | 7절의 `scripts/*.sh` 경로·`configs/*` 경로를 정규식으로 추출해 `test -e` | 전부 존재 |
| 5 | CLI 존재 | 7절의 `footmemo <cmd>`를 추출해 `footmemo <cmd> --help` exit 0 | 전부 0 |
| 6 | 비밀값 | 7절에 `sk-` 뒤 20자 이상 문자열 없음, `.env` 내용 인용 없음 | 없음 |
| 7 | `git diff --stat` | README.md 1개 파일만 | True |
| 8 | Mermaid/렌더 | 변경 없음(7절에 Mermaid 미사용) | — |

## ② HITL — 새 셸 재현

| 단계 | 행동 | 확인 포인트 | 기대 결과 |
|---|---|---|---|
| 1 | 새 WSL 터미널을 열고 README 7.1·7.2의 **확인 명령**만 실행(이미 설치된 환경) | `python3.12 -c "import sqlite3, lzma, bz2"`, `which node npm` | 성공, `~/.nvm/...` |
| 2 | 7.3 (기존 `.venv` 유지 시 활성화 + `python scripts/check_env.py`) | 출력 | 전 항목 PASS |
| 3 | 7.4 | `.env.example` 키 이름과 README 문구 일치 | 일치 (사용자가 `.env` 존재만 확인) |
| 4 | 7.5 (사용자 승인 후) | 백업 파일 생성, `alembic current`가 head | 성공 |
| 5 | 7.6 `admin set-password <기존 계정>` 또는 새 계정 | 메시지 | 성공 |
| 6 | 7.7 명령 목록을 `--help`로 하나씩 확인(실행 생략 — 비용 발생) | 인자 이름 | README와 일치 |
| 7 | 7.8 터미널 4개 기동 | 각 URL | 3000 채팅, 8000/api/v1/health memory_reachable true, 6006 TensorBoard |
| 8 | 브라우저 채팅 1회, `/admin` 로그인 | 동작 | 답변 표시, 관리자 통계 표시 |
| 9 | 7.10 표의 한 항목 재현(예: Memory 서버 중지 → uncertain) | 문서 설명과 실제 동작 | 일치 |

문서와 실제가 다른 줄은 목록으로 기록 → 수정 → 해당 단계 재확인.
