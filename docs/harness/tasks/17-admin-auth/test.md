# 17-admin-auth 테스트 설계

## ① 단위테스트 — `tests/test_admin_auth.py` (pytest, 기본 실행, GPU·네트워크·OpenAI 없음)

공통 fixture
- `db_engine`: 임시 디렉터리 SQLite 파일 + `Base.metadata.create_all` (03 모델). 실제 `data/app/app.db` 사용 금지.
- `client`: `create_app()` + `dependency_overrides[get_db]` → 임시 DB 세션. `TestClient`.
- `admin_user`: `create_admin(db, "admin", "correct-horse-1")`.
- 시간 제어: `auth.utcnow` monkeypatch.

| # | 대상 | 입력 | 기대 |
|---|---|---|---|
| 1 | hash_password/verify_password | "pw-12345678" | 해시가 `$argon2id$`로 시작, 평문과 다름, verify True |
| 2 | verify_password | 틀린 비밀번호 | False |
| 3 | verify_password | 해시 자리에 "garbage" | False (예외 없음) |
| 4 | hash_token | 같은 토큰 2회 | 동일 64자 hex, 토큰 자체와 다름 |
| 5 | create_admin | 정상 | admin_users 1행, password_hash != 평문 |
| 6 | create_admin | username "ab", "a b", 33자 | AuthError |
| 7 | create_admin | 비밀번호 7자 | AuthError |
| 8 | create_admin | 중복 username | AuthError, 행 수 1 유지 |
| 9 | POST /login | 정답 자격 | 200 `{id, username}`, Set-Cookie에 `HttpOnly`, `SameSite=lax`(대소문자 무시), `Path=/`, `Max-Age` 존재 |
| 10 | POST /login | 비밀번호 틀림 | 401 `invalid_credentials`, 쿠키 없음 |
| 11 | POST /login | 없는 사용자 | 401 `invalid_credentials` (10과 본문 동일) |
| 12 | POST /login | `{}` | 422 |
| 13 | DB 평문 검사 | 로그인 후 admin_sessions 조회 | token_hash == sha256(쿠키 값), 쿠키 평문이 어떤 컬럼에도 없음 |
| 14 | 흐름 | login → GET /me → POST /logout → GET /me | 200 → 200 → 401 `not_authenticated` |
| 15 | GET /me | 쿠키 없음 / 쿠키 "xyz" / 쿠키 "" | 모두 401 |
| 16 | 만료 | login 후 utcnow를 ttl+1초 뒤로 | /me 401 |
| 17 | 만료 경계 | utcnow = expires_at 정확히 | 401 |
| 18 | 폐기 | revoke_session 직접 호출 후 /me | 401 |
| 19 | logout 멱등 | 쿠키 없이 /logout, 폐기 쿠키로 /logout | 둘 다 200 |
| 20 | 다중 세션 | 클라이언트 2개 로그인, 1번만 logout | 1번 401, 2번 200 |
| 21 | naive datetime | expires_at을 naive UTC로 저장한 행 | 만료 판정 정상 |
| 22 | set_admin_password | 기존 세션 2개 보유 상태 | 반환 2, 이전 쿠키 /me 401, 새 비밀번호 로그인 200, 옛 비밀번호 401 |
| 23 | set_admin_password | 없는 사용자 | AuthError |
| 24 | prompt_new_password | getpass_fn이 "a1234567","a1234568" | AuthError(불일치) |
| 25 | cmd_admin_create | getpass monkeypatch, argparse Namespace | exit 0, 출력에 "생성 완료", 출력·로그에 비밀번호 문자열 없음(capsys) |
| 26 | cmd_admin_create | 테이블 없는 빈 DB | exit 1, "마이그레이션" 안내 문구 |
| 27 | last_login_at | 로그인 성공 | 값 갱신, 실패 로그인은 미갱신 |

실행: `pytest tests/test_admin_auth.py -q` → 전부 PASS. 이후 `pytest -q` 전체 재통과.

## ② HITL (사용자 실행)

사전: 15까지 머지, 앱 DB 마이그레이션 완료(실제 `data/app/app.db`에 대한 `alembic upgrade head`는 **실행마다 사용자 승인**, 직전 `scripts/backup_app_db.sh`).

| 단계 | 명령/행동 | 확인 포인트 | 기대 결과 |
|---|---|---|---|
| 1 | `footmemo admin create admin` | 비밀번호 2회 입력 프롬프트, 입력 문자 미표시 | "관리자 'admin' 생성 완료" |
| 2 | 같은 명령 재실행 | — | 이미 존재 메시지, exit 1 |
| 3 | `sqlite3 data/app/app.db "select username, substr(password_hash,1,10) from admin_users"` | 해시 접두 | `$argon2id$` |
| 4 | `scripts/run_api.sh` 기동 후 `curl -i -c /tmp/cj -H 'content-type: application/json' -d '{"username":"admin","password":"<입력값>"}' http://127.0.0.1:8000/api/v1/admin/login` | Set-Cookie 속성 | 200, `HttpOnly; Path=/; SameSite=lax` |
| 5 | `curl -b /tmp/cj http://127.0.0.1:8000/api/v1/admin/me` | — | `{"id":1,"username":"admin"}` |
| 6 | `curl -X POST -b /tmp/cj .../admin/logout` 후 5 반복 | — | 401 |
| 7 | `footmemo admin set-password admin` 후 이전 비밀번호로 4 | — | 401, 새 비밀번호로 200 |
| 8 | 쿠키 파일 삭제 | `rm /tmp/cj` (사용자가 만든 임시 파일) | — |
