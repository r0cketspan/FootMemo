# 17-admin-auth 스펙 — 관리자 인증·계정 CLI

- 트랙: W / 브랜치: `task/17-admin-auth` / 의존: 15(앱 팩토리·deps), 03(admin_users·admin_sessions), 02(config·cli)
- 관련 ID: FR-30, NFR-18, NFR-04, D6, D20, A7, P-3(G4 승인: `admin set-password` 포함)
- GPU / API / 수동: — / — / **수동: 관리자 비밀번호 입력(getpass)**
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
관리자 API 전체가 의존할 인증 계층을 만든다.
1. argon2id 비밀번호 해시, DB 세션(랜덤 토큰의 SHA-256 해시만 저장)·만료·폐기, HttpOnly 쿠키.
2. `POST /api/v1/admin/login`, `POST /api/v1/admin/logout`, `GET /api/v1/admin/me`.
3. FastAPI 의존성 `get_current_admin` — 유효 세션 없으면 401. 18의 모든 라우터가 이것을 쓴다.
4. CLI `footmemo admin create <username>`, `footmemo admin set-password <username>`(P-3). 비밀번호는 `getpass`로만 받는다(인자·환경변수 금지).

범위 밖: 웹 가입, 최초 접속 설정, 비밀번호 정책 UI, 로그인 rate limit(D7 메모), 세션 정리 배치, CSRF 토큰(SameSite=Lax + JSON 본문 + 동일 출처 rewrites로 대체 — 7절 참고).

## 2. 의존 인터페이스 (02/03/15 spec 대조 완료)

| 출처 | 가정한 인터페이스 |
|---|---|
| 03 `footmemo.db.models` | `AdminUser(id:int PK, username:str unique, password_hash:str, created_at:datetime, last_login_at:datetime\|None)`, `AdminSession(id:int PK, token_hash:str unique, admin_user_id:int FK, created_at, expires_at, revoked_at:datetime\|None)` (arch 6장) |
| 03 `footmemo.db.session` | `get_sessionmaker()`(lru_cache, `settings.app_db_url`), `session_scope(factory=None)`; 03 `footmemo.db.models.utcnow()` 존재(아래 `utcnow`는 테스트 monkeypatch 지점으로 17이 별도로 둠) |
| 15 `footmemo.api.deps` | `get_db() -> Iterator[Session]` (요청 단위 세션, 테스트는 `app.dependency_overrides`로 교체) |
| 15 `footmemo.api.main` | `create_app() -> FastAPI` 앱 팩토리. 17은 여기에 `admin_auth.router` 를 `include_router` 한 줄 추가 |
| 02 `footmemo.common.config` | `get_settings()` → `Settings`(frozen dataclass). 02에는 관리자 키가 **없으므로 17이 `Settings`에 두 필드를 추가**한다(02 `config.py` 수정, 기존 키 의미 불변): `admin_session_ttl_hours: int`(env `FOOTMEMO_ADMIN_SESSION_TTL_HOURS`, 기본 12, 양의 정수 아니면 `ConfigError`), `admin_cookie_secure: bool`(env `FOOTMEMO_ADMIN_COOKIE_SECURE`, 기본 false, `true/false/1/0`만). `.env.example`(01)에 주석 두 줄 추가 |
| 02 `footmemo.cli` | 모듈 계약 `register(subparsers)` + `run(args)`, `COMMAND_MODULES`에 `"footmemo.api.auth"` 한 줄 추가(모듈 최상위 무거운 import 금지). `admin`은 `add_subparsers(dest="admin_command", required=True)`로 `create`/`set-password` |
| 03 시간 규칙 | UTC 저장. SQLite가 tzinfo를 버리므로 읽은 값이 naive면 UTC로 간주 |

program_list 미기재 수정 파일(위 가정상 필요): `src/footmemo/api/main.py`(라우터 등록 1줄), `src/footmemo/cli.py`(명령 등록 1줄), `src/footmemo/common/config.py`(Settings 필드 2개 추가), `.env.example`(주석 2줄).

## 3. 파일별 시그니처

### 3.1 `src/footmemo/api/auth.py`
```python
SESSION_COOKIE_NAME = "footmemo_admin_session"
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
MIN_PASSWORD_LEN = 8

class AuthError(Exception): ...            # CLI용 사용자 오류(메시지 그대로 출력, exit 1)

def hash_password(password: str) -> str
    # argon2.PasswordHasher() (argon2-cffi 25.1.0 기본 = Argon2id) .hash()
def verify_password(password_hash: str, password: str) -> bool
    # VerifyMismatchError / VerificationError / InvalidHashError -> False. 예외 전파 없음
def new_session_token() -> str            # secrets.token_urlsafe(32)
def hash_token(token: str) -> str         # hashlib.sha256(token.encode()).hexdigest()
def utcnow() -> datetime                  # datetime.now(timezone.utc) (테스트에서 monkeypatch 지점)
def as_utc(dt: datetime) -> datetime      # naive면 tzinfo=UTC 부여

def authenticate(db: Session, username: str, password: str) -> AdminUser | None
    # 사용자 없음이면 고정 더미 해시로 verify_password 1회 수행(응답 시간 차이 축소) 후 None
def create_session(db: Session, user: AdminUser, *, ttl: timedelta, now: datetime | None = None) -> str
    # 평문 토큰 반환, DB에는 hash_token(token)만 저장. user.last_login_at = now. commit
def resolve_session(db: Session, token: str | None, *, now: datetime | None = None) -> AdminUser | None
    # token None/빈값 → None. 행 없음 / revoked_at not None / as_utc(expires_at) <= now → None
def revoke_session(db: Session, token: str | None) -> bool   # 유효 행을 revoked_at=now로. 없으면 False
def revoke_all_sessions(db: Session, user_id: int) -> int    # set-password 시 사용, 폐기 건수 반환

def get_current_admin(request: Request, db: Session = Depends(get_db)) -> AdminUser
    # 쿠키 SESSION_COOKIE_NAME → resolve_session. None이면 HTTPException(401, detail="not_authenticated")

# CLI 핸들러 (getpass 주입 가능하게)
def create_admin(db: Session, username: str, password: str) -> AdminUser
    # USERNAME_RE 불일치 / len(password) < MIN_PASSWORD_LEN / 중복 username → AuthError
def set_admin_password(db: Session, username: str, password: str) -> int
    # 사용자 없음 / 짧은 비밀번호 → AuthError. 해시 교체 + revoke_all_sessions, 폐기 건수 반환
def prompt_new_password(getpass_fn: Callable[[str], str] = getpass.getpass) -> str
    # "비밀번호: " / "비밀번호 확인: " 2회, 불일치 → AuthError("비밀번호가 일치하지 않습니다")
def cmd_admin_create(args: argparse.Namespace) -> int
def cmd_admin_set_password(args: argparse.Namespace) -> int
def register(subparsers) -> None
    # 02 3.8 모듈 계약. admin create <username> / admin set-password <username>, 각 set_defaults(func=cmd_admin_…)
```
- 비밀번호·토큰 평문은 로그·예외 메시지·DB 어디에도 남기지 않는다.
- CLI는 03의 세션 팩토리로 DB 연결. 테이블이 없으면(`OperationalError`/`ProgrammingError`) "앱 DB 마이그레이션이 필요합니다: scripts/backup_app_db.sh 후 alembic upgrade head" 출력, exit 1. CLI가 마이그레이션을 직접 실행하지 않는다.
- 성공 출력: `관리자 '<username>' 생성 완료` / `관리자 '<username>' 비밀번호 변경 완료 (세션 N개 폐기)`. exit 0.

### 3.2 `src/footmemo/api/routes/admin_auth.py`
```python
router = APIRouter(prefix="/api/v1/admin", tags=["admin-auth"])

class LoginRequest(BaseModel):  username: str; password: str
class AdminMe(BaseModel):       id: int; username: str
class OkResponse(BaseModel):    ok: bool = True

@router.post("/login", response_model=AdminMe)
def login(body: LoginRequest, response: Response, db = Depends(get_db)) -> AdminMe
@router.post("/logout", response_model=OkResponse)
def logout(request: Request, response: Response, db = Depends(get_db)) -> OkResponse
@router.get("/me", response_model=AdminMe)
def me(admin: AdminUser = Depends(get_current_admin)) -> AdminMe
```
| 엔드포인트 | 성공 | 실패 |
|---|---|---|
| login | 200 `{id, username}` + `Set-Cookie: footmemo_admin_session=<token>; HttpOnly; SameSite=Lax; Path=/; Max-Age=<ttl초>` (+`Secure` if `admin_cookie_secure`) | 사용자 없음·비밀번호 불일치 모두 401 `{"detail":"invalid_credentials"}`(구분 불가). 본문 검증 실패 422 |
| logout | 200 `{ok:true}`, 쿠키 삭제(`Max-Age=0`). 세션 없거나 이미 폐기여도 200(멱등) | — |
| me | 200 `{id, username}` | 401 `{"detail":"not_authenticated"}` |

## 4. 엣지케이스
- 만료 경계: `expires_at == now` → 무효(401).
- 같은 사용자 다중 로그인 → 세션 여러 개 허용, logout은 해당 쿠키 세션만 폐기.
- 폐기된 토큰으로 logout 재호출 → 200, DB 변화 없음.
- 쿠키 값이 임의 문자열/빈 문자열 → 401(500 아님).
- username 대소문자: 그대로 저장·비교(정규화 없음). `Admin`과 `admin`은 다른 계정.
- getpass에 빈 문자열 → 길이 미달 AuthError.
- set-password 후 기존 세션 전부 401.
- 비 TTY에서 getpass 경고 → 동작은 유지(사용자 터미널에서 실행 전제).

## 5. 실패 모드와 복구 (CLAUDE.md §5 "Plan for failure", arch 9장)
| 실패 | 감지 | 보이는 동작 | 복구/롤백 |
|---|---|---|---|
| 세션 만료·폐기 | resolve_session None | 401 → 웹이 로그인 화면으로(20) | 재로그인 |
| 비밀번호 분실 | — | 로그인 401 | `footmemo admin set-password <username>`(P-3) |
| 앱 DB 미마이그레이션 | SQLAlchemy 오류 | CLI 안내 메시지 exit 1 / API는 500 | 사용자 승인 하에 백업 후 `alembic upgrade head` |
| argon2 해시 손상 | InvalidHashError | 로그인 401 | set-password로 재설정 |
| 변경 롤백 | — | — | 신규 파일 + main.py/cli.py 등록 1줄씩이므로 해당 커밋 revert로 원복. DB 스키마 변경 없음(03 소유) |
kill-switch는 두지 않는다(arch A12, CLAUDE.md §5 개정본).

## 6. 완료 기준 (DoD)
- [ ] test.md ①의 테스트 전부 통과, 기존 `pytest` 전체 재통과(기본 마커).
- [ ] 02의 import 규칙 테스트 통과(`api`에 torch/openai import 없음).
- [ ] login → me(200) → logout → me(401) 흐름 TestClient로 확인.
- [ ] DB에 평문 비밀번호·평문 토큰이 없음을 테스트로 확인.
- [ ] HITL ②의 CLI 생성·재설정 절차를 사용자가 1회 수행.
- [ ] 변경 요약(`git diff --stat` 기반) 기록.

## 7. 설계 메모
- CSRF: 관리자 쓰기 엔드포인트(17 login/logout, 18 PUT)는 JSON 본문만 받고, 쿠키는 SameSite=Lax, 프론트는 Next rewrites로 동일 출처(A8). 교차 사이트 form POST로는 JSON 본문을 만들 수 없으므로 별도 CSRF 토큰은 두지 않는다. 향후 공개 배포 시 재검토(NFR-09 메모).
- `Secure` 쿠키 기본 off: 로컬 http(127.0.0.1) 전용이라 Secure면 쿠키가 전송되지 않는다.
