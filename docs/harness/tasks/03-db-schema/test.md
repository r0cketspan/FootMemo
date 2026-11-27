# 03-db-schema — 테스트 설계

프레임워크: pytest. 모든 DB는 `tmp_path`의 SQLite 파일(`sqlite:///{tmp_path}/t.db`). 실제 `data/app/app.db` 접근 금지(conftest 격리 루트 + 명시 URL).

공용 fixture(테스트 파일 내):
- `alembic_cfg(db_url)`: `Config(str(repo_root/"alembic.ini"))`, `cfg.set_main_option("script_location", str(repo_root/"migrations"))`, `cfg.attributes["db_url"] = db_url`.
- `engine`: `make_engine(db_url)` 후 `command.upgrade(cfg, "head")`.
- `session`: `make_session_factory(engine)()`.

## ① 단위테스트 (tests/test_db.py)

### 마이그레이션
| # | 케이스 | 절차 | 기대 |
|---|---|---|---|
| G1 | upgrade head | `command.upgrade(cfg,"head")` | `inspect(engine).get_table_names()` ⊇ 7개 테이블 + `alembic_version`, 버전 `0001` |
| G2 | 모델 일치 | upgrade 후 `compare_metadata(MigrationContext.configure(conn), Base.metadata)` | `[]` |
| G3 | downgrade base | upgrade → `command.downgrade(cfg,"base")` | 테이블 목록에 7개 테이블 없음 |
| G4 | 왕복 | upgrade → downgrade → upgrade | 성공, G2 다시 `[]` |
| G5 | 멱등 | upgrade 두 번 | 예외 없음 |
| G6 | URL 우선순위 | `cfg.attributes["db_url"]` 지정 시 격리 루트의 기본 `data/app/app.db`가 생성되지 않음 | 파일 미존재 |

### 제약·타입
| # | 케이스 | 입력 | 기대 |
|---|---|---|---|
| U1 | verifications unique | ChatLog 1개 + Verification 2개(같은 chat_log_id) commit | `IntegrityError` |
| U2 | feedback unique | Feedback 2개 같은 chat_log_id | IntegrityError |
| U3 | admin username unique | `"admin"` 두 번 | IntegrityError |
| U4 | token_hash unique | 같은 token_hash 세션 2개 | IntegrityError |
| U5 | trace (chat_log_id, step_no) unique | 같은 step_no 2개 | IntegrityError |
| U6 | FK 강제 | ChatTraceStep(chat_log_id=999) | IntegrityError |
| U7 | cascade | ChatLog + trace 2 + verification + feedback → `session.delete(chat_log)` commit | 4개 테이블 해당 행 0 |
| U8 | SET NULL | AdminUser + Verification(admin_user_id=그 id) → admin 삭제 | verification 존재, admin_user_id None; admin_sessions 연쇄 삭제 |
| J1 | JSON 왕복 | payload `{"entities":[{"name":"Lionel Messi","matched":false}],"메모":"한글","n":1.5}` | 새 세션에서 읽은 값 == 입력 |
| J2 | evidence null | Verification(evidence=None) | None 그대로 |
| T1 | UTC 변환 | `created_at = datetime(2026,11,28,9,0,tzinfo=ZoneInfo("Asia/Seoul"))` 저장 → 새 세션 로드 | `== datetime(2026,11,28,0,0,tzinfo=timezone.utc)`, `tzinfo is not None` |
| T2 | naive 거부 | `created_at = datetime(2026,1,1)` | flush 시 `ValueError`(SQLAlchemy가 감싼 `StatementError`의 `orig`가 ValueError — 둘 중 하나로 assert) |
| T3 | 기본값 | ChatLog(question="q", status="answered")만 지정 | created_at aware UTC, answer `""`, 수치 0 |
| T4 | updated_at 갱신 | Feedback rating up → 시간 경과(monkeypatch utcnow) 후 down 수정 | updated_at 증가, created_at 불변 |

### 이식성(NFR-15)
| # | 케이스 | 절차 | 기대 |
|---|---|---|---|
| D1 | MariaDB DDL 컴파일 | 모든 `Base.metadata.sorted_tables`에 대해 `str(CreateTable(t).compile(dialect=sqlalchemy.dialects.mysql.dialect()))` | 예외 없음(문자열 길이 누락 시 CompileError가 나므로 길이 지정 검증 겸함) |
| D2 | SQLite 전용 구문 미사용 | `src/footmemo/db/models.py`, `migrations/**/*.py` 텍스트 검사 | `PRAGMA`, `AUTOINCREMENT`, `sqlite_`, `INSERT OR`, `datetime('now')`, `dialects.sqlite`, `op.execute(` 모두 없음 (session.py는 대상 아님 — 엔진 설정) |
| D3 | 마이그레이션이 footmemo 미참조 | `migrations/versions/0001_initial.py` AST | `footmemo` import 없음 |
| D4 | 상수 | `VERIFICATION_LABELS == ("correct","incorrect","unsupported","partial")`, `set(VERIFICATION_LABELS_KO) == set(VERIFICATION_LABELS)`, `USAGE_PURPOSES`·`UNCERTAIN_REASONS` 값이 spec 2.2와 동일 | 참 |

### 세션
| # | 케이스 | 기대 |
|---|---|---|
| S1 | session_scope commit | 블록 내 add → 블록 밖 새 세션에서 조회됨 |
| S2 | session_scope rollback | 블록 내 add 후 RuntimeError | 예외 전파, 행 없음 |
| S3 | IMMEDIATE 직렬화 | 엔진 A(`sqlite_immediate=True`)에서 `conn = A.connect(); conn.begin()` 보유 → 엔진 B(`sqlite_immediate=True, sqlite_busy_timeout_s=0.2`)에서 `with B.begin(): ...` | B에서 `OperationalError`(`database is locked`) |
| S4 | 부모 디렉터리 생성 | `make_engine("sqlite:///" + str(tmp/"a/b/c.db"))` 후 connect | `tmp/"a/b"` 존재 |
| S5 | FK pragma | 연결에서 `PRAGMA foreign_keys` 조회(테스트 코드에서만) | 1 |

### 백업 스크립트
| # | 케이스 | 절차 | 기대 |
|---|---|---|---|
| B1 | 문법 | `bash -n scripts/backup_app_db.sh` | rc 0 |
| B2 | DB 없음 | env `FOOTMEMO_ROOT=격리루트` 로 스크립트 실행(스크립트는 저장소 루트에서 `.venv/bin/python` 사용) | rc 0, 출력에 `백업할 DB 없음` |
| B3 | 백업 생성 | 격리 루트 `data/app/app.db`를 upgrade로 생성 → 실행 | rc 0, `data/app/backups/app.*.db` 1개, 해당 파일 sqlite로 열어 테이블 7개 확인 |
| B4 | 비-sqlite | env `FOOTMEMO_APP_DB_URL=mysql+pymysql://u@h/d` | rc 1, `sqlite 전용` |
- B2~B4는 `.venv/bin/python` 존재 시에만 실행(`pytest.mark.skipif`).

## ② HITL (사용자 직접 실행)

### H1. 테스트
```bash
.venv/bin/pytest -q tests/test_db.py
```
- 기대: 전부 pass.

### H2. 임시 DB로 수동 마이그레이션 확인(실제 app.db 미사용)
```bash
TMPDB=$(mktemp -d)/t.db
.venv/bin/alembic -x db_url=sqlite:///$TMPDB upgrade head
.venv/bin/python -c "import sqlite3,sys; c=sqlite3.connect('$TMPDB'); print(sorted(r[0] for r in c.execute(\"select name from sqlite_master where type='table'\")))"
.venv/bin/alembic -x db_url=sqlite:///$TMPDB downgrade base
```
- 기대: 목록 `['admin_sessions','admin_users','alembic_version','api_usage','chat_logs','chat_trace_steps','feedback','verifications']`, downgrade 성공.

### H3. (승인 시에만) 실제 app.db 최초 생성 — 15 또는 22에서 수행
```bash
scripts/backup_app_db.sh      # 최초엔 "백업할 DB 없음"
.venv/bin/alembic upgrade head
```
- 확인: `data/app/app.db` 생성, `git status`에 미표시. 실행 여부는 사용자가 결정(매번 승인).
