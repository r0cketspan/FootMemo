# 03-db-schema — 앱 DB 모델·마이그레이션 (spec)

- 트랙 0 / 의존: 02 / 브랜치: `task/03-db-schema`
- 관련 ID: FR-37, NFR-15, FR-25, FR-27, FR-34, NFR-07, D18, D19, A9 / arch 6장 / stack 5-A
- 범위: 7개 테이블 ORM + 초기 마이그레이션 + 세션 팩토리 + 백업 스크립트. **실제 `data/app/app.db`에 대한 `alembic upgrade`는 매번 사용자 승인 후**(CLAUDE.md §5 "schema migrations"). 이 작업의 테스트는 임시 DB만 사용한다.
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 파일
| 파일 | 역할 |
|---|---|
| `src/footmemo/db/__init__.py` | **추가(목록 외)**: 패키지 초기화. 빈 파일 |
| `src/footmemo/db/models.py` | Base, UTCDateTime, 7개 모델, 값 상수 |
| `src/footmemo/db/session.py` | 엔진·세션 팩토리 |
| `alembic.ini` | Alembic 설정(`script_location = migrations`, `sqlalchemy.url` 비움) |
| `migrations/env.py` | URL 해석, `target_metadata`, `render_as_batch=True` |
| `migrations/script.py.mako` | **추가(목록 외)**: Alembic 기본 템플릿(향후 `alembic revision`용). `alembic init` 기본 내용 그대로 |
| `migrations/versions/0001_initial.py` | 초기 스키마 |
| `scripts/backup_app_db.sh` | 마이그레이션 전 백업 |
| `tests/test_db.py` | 테스트 |

## 2. `footmemo.db.models`

### 2.1 공통
```python
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}
class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

def utcnow() -> datetime: ...          # datetime.now(timezone.utc)

class UTCDateTime(TypeDecorator):      # impl = DateTime(timezone=True), cache_ok = True
    # bind: None 통과 / tzinfo 없음 → ValueError("naive datetime 금지") / aware → astimezone(UTC) 후 tzinfo 제거해 저장
    # result: None 통과 / naive 값 → replace(tzinfo=UTC)
```
- SQLite·MariaDB 모두 tz 없는 DATETIME으로 저장되므로 "저장값 = UTC"를 TypeDecorator로 강제(NFR-15).

### 2.2 값 상수 (다른 작업이 import해서 사용 — 값 변경 금지, 추가만)
```python
CHAT_STATUSES = ("answered", "uncertain")
UNCERTAIN_REASONS = ("memory_unavailable", "timeout", "iteration_limit", "cost_cap",
                     "openai_error", "executive_parse_error")          # arch 3.2, FR-21
TRACE_KINDS = ("entity_plan", "entity_snap", "sub_query", "memory_answer", "judge", "final", "error")
VERIFICATION_STATUSES = ("pending", "done", "failed")
VERIFICATION_LABELS = ("correct", "incorrect", "unsupported", "partial")   # D19 저장 코드
VERIFICATION_LABELS_KO = {"correct": "정답", "incorrect": "오답", "unsupported": "근거없음", "partial": "부분정답"}
FEEDBACK_RATINGS = ("up", "down")
USAGE_PURPOSES = ("qa_gen", "verify", "eval", "executive")
USAGE_STATUSES = ("reserved", "committed", "failed")
```
- DB에는 CHECK 제약을 두지 않는다(값 집합 확장 시 마이그레이션 불필요). 값 검증은 쓰는 쪽 서비스(04·15·16·17)가 이 상수로 한다.
- 라벨은 영문 코드로 저장, 화면 표시는 `VERIFICATION_LABELS_KO`(19·20). **결정 사항: D19 한국어 라벨 ↔ 저장 코드 매핑을 여기서 고정.**

### 2.3 테이블 (arch 6장 컬럼 + 표시된 추가 컬럼)
모든 PK `id: Mapped[int] = mapped_column(Integer, primary_key=True)` (autoincrement 기본). 문자열은 전부 길이 지정(MariaDB VARCHAR 요건), 긴 텍스트는 `Text`. 금액은 `Float`(USD, 배정밀도). JSON은 `sqlalchemy.JSON`.

**chat_logs** (`ChatLog`)
| 컬럼 | 타입 | null | 기본 |
|---|---|---|---|
| created_at | UTCDateTime | N | utcnow, index |
| question | Text | N | |
| answer | Text | N | `""` |
| status | String(16) | N | index |
| uncertain_reason | String(32) | Y | |
| latency_ms | Integer | N | 0 |
| memory_calls | Integer | N | 0 |
| iterations | Integer | N | 0 |
| memory_model_version | String(128) | Y | |
| executive_model | String(64) | Y | |
| prompt_version | String(32) | Y | |
| input_tokens | Integer | N | 0 |
| output_tokens | Integer | N | 0 |
| cost_usd | Float | N | 0.0 |
관계: `trace_steps`(order_by step_no, cascade `all, delete-orphan`), `verification`(uselist=False), `feedback`(uselist=False).

**chat_trace_steps** (`ChatTraceStep`)
| 컬럼 | 타입 | null | 비고 |
|---|---|---|---|
| chat_log_id | Integer FK→chat_logs.id ondelete CASCADE | N | index |
| step_no | Integer | N | 1부터 |
| kind | String(32) | N | TRACE_KINDS |
| payload | JSON | N | `{}` |
| latency_ms | Integer | Y | |
UniqueConstraint(chat_log_id, step_no).

**verifications** (`Verification`)
| 컬럼 | 타입 | null | 비고 |
|---|---|---|---|
| chat_log_id | Integer FK→chat_logs.id CASCADE, **unique** | N | |
| created_at | UTCDateTime | N | **추가 컬럼**: utcnow, pending 처리 순서용 |
| status | String(16) | N | `pending` |
| ai_label | String(16) | Y | VERIFICATION_LABELS |
| ai_rationale | Text | Y | |
| evidence | JSON | Y | document_id·사실 쿼리 결과 |
| ai_prompt_version | String(32) | Y | |
| ai_verified_at | UTCDateTime | Y | |
| admin_label | String(16) | Y | 최종 = admin_label 우선 |
| admin_note | Text | Y | |
| admin_user_id | Integer FK→admin_users.id ondelete SET NULL | Y | |
| reviewed_at | UTCDateTime | Y | |
| error | Text | Y | |

**feedback** (`Feedback`)
| 컬럼 | 타입 | null | 비고 |
|---|---|---|---|
| chat_log_id | Integer FK→chat_logs.id CASCADE, **unique** | N | 재제출 = 갱신 |
| rating | String(8) | N | FEEDBACK_RATINGS |
| comment | Text | Y | |
| created_at | UTCDateTime | N | utcnow |
| updated_at | UTCDateTime | N | utcnow, onupdate utcnow |

**api_usage** (`ApiUsage`)
| 컬럼 | 타입 | null | 비고 |
|---|---|---|---|
| created_at | UTCDateTime | N | utcnow, index |
| purpose | String(16) | N | index, USAGE_PURPOSES |
| model | String(64) | N | |
| status | String(16) | N | index, USAGE_STATUSES |
| estimated_cost_usd | Float | N | |
| input_tokens | Integer | Y | committed 시 실측 |
| output_tokens | Integer | Y | |
| cost_usd | Float | N | 0.0 (failed 는 0) |
| ref_type | String(32) | Y | 예: `chat_log` |
| ref_id | String(64) | Y | |

**admin_users** (`AdminUser`)
| 컬럼 | 타입 | null | 비고 |
|---|---|---|---|
| username | String(64) | N | **unique** |
| password_hash | String(255) | N | argon2id 문자열(17) |
| created_at | UTCDateTime | N | utcnow |
| last_login_at | UTCDateTime | Y | |
관계: `sessions`.

**admin_sessions** (`AdminSession`)
| 컬럼 | 타입 | null | 비고 |
|---|---|---|---|
| token_hash | String(64) | N | **unique** (sha256 hex, 17) |
| admin_user_id | Integer FK→admin_users.id CASCADE | N | index |
| created_at | UTCDateTime | N | utcnow |
| expires_at | UTCDateTime | N | |
| revoked_at | UTCDateTime | Y | |

## 3. `footmemo.db.session`
```python
def make_engine(url: str | None = None, *, echo: bool = False,
                sqlite_immediate: bool = False, sqlite_busy_timeout_s: float = 30.0) -> Engine: ...
def make_session_factory(engine: Engine) -> sessionmaker[Session]: ...   # expire_on_commit=False
def get_engine() -> Engine: ...                    # lru_cache: make_engine(get_settings().app_db_url)
def get_sessionmaker() -> sessionmaker[Session]: ...  # lru_cache: make_session_factory(get_engine())
@contextmanager
def session_scope(factory: sessionmaker[Session] | None = None) -> Iterator[Session]: ...
    # 정상 종료 commit, 예외 rollback 후 재발생, 항상 close. factory 기본 get_sessionmaker()
```
`make_engine` (url 기본 `get_settings().app_db_url`):
- SQLite URL이고 파일 경로면 부모 디렉터리 생성(`data/app/`).
- SQLite일 때만 적용(엔진 설정이며 스키마/SQL에는 SQLite 전용 구문 없음):
  - `connect_args={"check_same_thread": False, "timeout": sqlite_busy_timeout_s}` (FastAPI 스레드풀, stack 8-E).
  - `connect` 이벤트: `PRAGMA foreign_keys=ON`; `dbapi_conn.isolation_level = None`(pysqlite 자동 BEGIN 비활성).
  - `begin` 이벤트: `sqlite_immediate`면 `conn.exec_driver_sql("BEGIN IMMEDIATE")`, 아니면 `"BEGIN"`. (SQLAlchemy 문서의 pysqlite 트랜잭션 레시피. 04 비용 원장이 `sqlite_immediate=True` 엔진으로 "확인+예약"을 직렬화 — stack 6-D)
- 그 외 방언은 옵션 무시(향후 MariaDB에서 04는 별도 잠금 필요 — 범위 밖, 기록만).

## 4. Alembic
`alembic.ini`: `script_location = %(here)s/migrations`, `prepend_sys_path = .`, `sqlalchemy.url =`(빈 값), 로깅 섹션은 `alembic init` 기본.

`migrations/env.py` URL 해석 우선순위:
1. `config.attributes.get("db_url")` (테스트·프로그램 호출)
2. `context.get_x_argument(as_dictionary=True).get("db_url")` (`alembic -x db_url=... upgrade head`)
3. `footmemo.common.config.get_settings().app_db_url`
- `target_metadata = footmemo.db.models.Base.metadata`
- online: `make_engine(url)`(02 설정 반영 엔진) 연결로 `context.configure(connection=..., target_metadata=..., render_as_batch=True, compare_type=True)`.
- offline: `context.configure(url=url, target_metadata=..., literal_binds=True, render_as_batch=True)`.
- 실행 위치: 저장소 루트(`alembic upgrade head`).

`0001_initial.py`: `revision = "0001"`, `down_revision = None`.
- `upgrade()`: 2장 7개 테이블을 `op.create_table`로 명시 작성(자동 생성 후 검토 가능). 생성 순서: admin_users → admin_sessions → chat_logs → chat_trace_steps → verifications → feedback → api_usage. 인덱스·unique·FK 이름은 NAMING_CONVENTION 결과와 동일하게.
- 날짜 컬럼 타입은 `sa.DateTime(timezone=True)` (UTCDateTime의 impl. 마이그레이션 파일은 footmemo 모듈을 import하지 않음 — 이후 모델 변경에 영향받지 않게).
- `downgrade()`: 역순 `op.drop_table`(+ 명시 인덱스 drop).
- 금지: `op.execute` 원시 SQL, `sqlite_*` 옵션, `sqlalchemy.dialects.sqlite` import, `AUTOINCREMENT`, `PRAGMA`.

## 5. `scripts/backup_app_db.sh`
```text
사용법: scripts/backup_app_db.sh            (인자 없음)
```
- `set -euo pipefail`, 루트로 cd. 파이썬 = `.venv/bin/python`.
- `URL=$(.venv/bin/python -m footmemo.common.config app_db_url)`; `sqlite:///`로 시작하지 않으면 `"sqlite 전용 백업 스크립트입니다: <scheme>"` exit 1.
- DB 파일 경로 = URL에서 `sqlite:///` 제거. 파일이 없으면 `"백업할 DB 없음: <path> (최초 마이그레이션)"` exit 0.
- `TS=$(date -u +%Y%m%dT%H%M%SZ)`, 대상 `<DB 파일 디렉터리>/backups/app.${TS}.db`(기본 설정이면 `data/app/backups/…`, 디렉터리 `mkdir -p`). 저장소 루트 상대경로를 하드코딩하지 않는다(테스트가 `FOOTMEMO_ROOT`로 격리). **대상이 이미 있으면 exit 1(덮어쓰기 금지)**.
- 복사 방법: 파이썬 `sqlite3` 온라인 백업 API(`src = sqlite3.connect(f"file:{path}?mode=ro", uri=True); dst = sqlite3.connect(out); src.backup(dst)`) — API가 실행 중이어도 일관된 사본. 이후 `PRAGMA integrity_check` 결과 `ok` 확인, 아니면 exit 1.
- 성공 시 백업 경로 한 줄 출력, exit 0.
- 복원(수동, 사용자): 서비스 중지 → `cp data/app/backups/app.<ts>.db data/app/app.db`. 스크립트는 복원을 자동으로 하지 않는다.

## 6. 엣지케이스
| 상황 | 기대 |
|---|---|
| naive datetime 저장 | ValueError (flush 시) |
| verifications/feedback 같은 chat_log_id 두 번 | IntegrityError |
| 없는 chat_log_id로 trace 삽입 | IntegrityError(FK, SQLite는 PRAGMA로 활성) |
| chat_log 삭제 | trace·verification·feedback 연쇄 삭제 |
| admin_user 삭제 | sessions 삭제, verifications.admin_user_id NULL |
| `alembic upgrade head` 두 번 | 두 번째는 no-op |
| 백업 대상 이미 존재 | exit 1, 기존 백업 보존 |

## 7. 실패 모드와 복구
| 실패 | 감지 | 복구 |
|---|---|---|
| `alembic upgrade` 실패(실제 app.db) | 명령 오류, API 기동 전 | 실행 전 `scripts/backup_app_db.sh` 필수 → 실패 시 사용자가 백업 복사본으로 복원(arch 9장). 매 실행 사용자 승인 |
| 잘못된 마이그레이션 병합 | 테스트 `compare_metadata` 불일치 | 브랜치 머지 전 차단 |
| SQLite 잠금 경합(웹+CLI 동시) | `database is locked`(busy_timeout 30초 초과) | 재실행. 04 예약은 IMMEDIATE 트랜잭션이라 대기 후 직렬 처리 |
| 이 작업 자체는 신규 파일이며 기존 동작 없음 | — | 롤백 = 브랜치 미병합. 이미 업그레이드한 DB는 `alembic downgrade base`(파괴적: 사용자 승인) 또는 백업 복원 |

## 8. 완료 기준 (DoD)
- [ ] `pytest tests/test_db.py` 통과 (임시 DB에 `upgrade head`/`downgrade base`/재`upgrade` 성공, 메타데이터 비교 무차이).
- [ ] 실제 `data/app/app.db`는 생성·변경되지 않음(`ls data/app` 결과 보고).
- [ ] `bash -n scripts/backup_app_db.sh` 성공.
