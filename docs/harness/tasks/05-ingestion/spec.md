# 05-ingestion — Fjelstul 원본 취득 (spec)

- 트랙 D / 의존: 02 / 브랜치: `task/05-ingestion`
- 관련 ID: FR-01, NFR-06, NFR-03, P-2(지정 커밋 git clone)
- 사전 실측(에이전트, 2026-11-28, scratchpad에서만 수행):
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.
  - `git ls-remote https://github.com/jfjelstul/worldcup` → `HEAD = refs/heads/master = 35a8667f518b07469182ae16d35574dd0e7a00fb`(커밋일 2026-06-11), 태그 `v1.1.0 = 186f47118d3c3910deb6bcc43193e44b93db72fc`.
  - `git init` + `git fetch --depth 1 origin 35a8667…` + `git checkout --detach FETCH_HEAD` 성공, 작업 트리+.git 약 168MB, `data-csv/`에 CSV 27개.
  - 이 커밋 README "## The license" 절: **"CC-BY-SA 4.0 license"** 로 기재. WMP:44·requirements NFR-06은 "GitHub README CC BY-NC-SA 4.0" 으로 기록 → **불일치 발견(사용자 확인 필요)**. 코드는 판단하지 않고 README 원문을 SOURCE.json에 저장한다.

## 1. 목표
지정 커밋의 Fjelstul 저장소를 `data/raw/worldcup/`에 체크아웃하고, `data/raw/SOURCE.json`에 커밋 해시·취득일·URL·CSV 해시·라이선스 원문을 기록한다. 같은 커밋이 이미 있으면 건너뛴다.

## 2. 파일
| 파일 | 역할 |
|---|---|
| `src/footmemo/ingestion/__init__.py` | **추가(목록 외)**: 빈 패키지 파일 |
| `src/footmemo/ingestion/fetch.py` | 취득·검증·메타 기록·CLI `fetch-data` |
| `src/footmemo/cli.py` (수정) | `COMMAND_MODULES`에 `"footmemo.ingestion.fetch"` 추가 |
| `tests/test_ingestion.py` | 로컬 git fixture 테스트 |

## 3. 인터페이스 (`footmemo.ingestion.fetch`)
```python
FJELSTUL_REPO_URL = "https://github.com/jfjelstul/worldcup.git"
DEFAULT_COMMIT = "35a8667f518b07469182ae16d35574dd0e7a00fb"   # 2026-11-28 master HEAD (위 실측)
CSV_SUBDIR = "data-csv"
REQUIRED_CSV_FILES = (
    "tournaments.csv", "teams.csv", "players.csv", "managers.csv", "matches.csv", "goals.csv",
    "penalty_kicks.csv", "squads.csv", "player_appearances.csv", "awards.csv", "award_winners.csv",
    "manager_appointments.csv", "qualified_teams.csv", "tournament_standings.csv",
)  # 06 schema_map.REQUIRED_COLUMNS 의 키 집합과 같아야 한다(06 테스트에서 검증)
LICENSE_NOTE = ("WMP:44 기록: GitHub README CC BY-NC-SA 4.0 vs WorldCups.ai CC BY-SA 4.0 불일치. "
                "실제 조건은 readme_license_section 원문 참조. 비상업적 개인 연구로 사용 제한(NFR-06), "
                "데이터셋·모델 공개 전 별도 검토.")

class FetchError(Exception):
    exit_code = 1

@dataclass(frozen=True)
class FetchResult:
    repo_dir: Path
    commit: str
    skipped: bool            # 이미 같은 커밋이 있어 아무것도 하지 않음(SOURCE.json 보완 기록은 skipped=True 유지)
    source_json: Path
    previous_dir: Path | None  # --force 로 이동된 이전 체크아웃 경로

GitRunner = Callable[[Sequence[str], Path | None], str]   # (args, cwd) -> stdout(strip). 실패 시 FetchError

def run_git(args: Sequence[str], cwd: Path | None) -> str: ...
    # subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=600)
    # returncode != 0 → FetchError(f"git {' '.join(args)} 실패: {stderr 마지막 줄}")

def fetch_fjelstul(*, commit: str = DEFAULT_COMMIT, repo_url: str = FJELSTUL_REPO_URL,
                   paths: ProjectPaths | None = None, force: bool = False,
                   git: GitRunner = run_git, now: Callable[[], datetime] = …) -> FetchResult: ...
def checkout_commit(repo_url: str, commit: str, dest: Path, git: GitRunner) -> None: ...
def current_commit(repo_dir: Path, git: GitRunner) -> str | None: ...       # .git 없거나 실패 → None
def is_clean(repo_dir: Path, git: GitRunner) -> bool: ...                    # status --porcelain 빈 출력
def check_required_csv(repo_dir: Path) -> list[str]: ...                     # 누락 파일명 목록
def read_license_section(readme: Path) -> str | None: ...
def build_source_meta(repo_dir: Path, *, commit: str, repo_url: str, fetched_at: datetime,
                      root: Path, git: GitRunner) -> dict: ...
def register(subparsers) -> None: ...   # fetch-data [--commit SHA] [--force]
def run(args) -> int: ...
```

### 3.1 `checkout_commit` (P-2 "지정 커밋 git clone"의 구현 방식)
```text
git init -q <dest>
git -C <dest> remote add origin <repo_url>
git -C <dest> fetch --depth 1 origin <commit>
git -C <dest> checkout -q --detach FETCH_HEAD
git -C <dest> rev-parse HEAD  == commit  (아니면 FetchError)
```
- 전체 이력 clone 대신 지정 커밋 1개만 얕게 가져온다(결과 = 지정 커밋 체크아웃, 위 실측으로 동작 확인). `commit`은 40자 소문자 hex만 허용(아니면 FetchError — 브랜치 이름 등 가변 참조 금지, 재현성 NFR-03).

### 3.2 `fetch_fjelstul` 흐름
`dest = paths.raw_repo`(`data/raw/worldcup`), `src_json = paths.source_json`.
1. `dest` 존재 & `current_commit(dest) == commit` & `is_clean(dest)`:
   - `check_required_csv(dest)` 누락 있으면 FetchError(손상 — 사용자 확인 필요).
   - `SOURCE.json`이 있고 그 `commit`이 같으면 → **아무것도 쓰지 않고** `skipped=True` 반환(로그 `이미 취득됨: <commit>`).
   - SOURCE.json이 없거나 commit이 다르면 → `fetched_at`은 `null`이 아닌 현재 시각으로 새로 작성(로그 `SOURCE.json 재작성`), `skipped=True`.
2. `dest` 존재 & (다른 커밋 또는 dirty 또는 git 저장소 아님):
   - `force=False` → FetchError(`"data/raw/worldcup 이 다른 상태입니다(commit=<x>, clean=<bool>). 재취득하려면 --force (이전 디렉터리는 worldcup.prev-<ts>로 보존)"`). **dest를 건드리지 않음.**
   - `force=True` → 아래 3을 수행한 뒤, 성공 시에만 `dest`를 `data/raw/worldcup.prev-<UTC ts>`로 rename하고 새 체크아웃을 `dest`로 rename. 이전 디렉터리는 삭제하지 않는다.
3. 새 취득: `tmp = data/raw/.worldcup.tmp-<pid>`(있으면 FetchError — 이전 실패 잔해, 사용자가 확인 후 삭제) → `checkout_commit(…, tmp)` → `check_required_csv(tmp)` 누락 시 FetchError → `tmp` → `dest` rename → `SOURCE.json` 원자적 기록(02 `atomic_write_json`).
   - 3 도중 예외: `tmp`를 `shutil.rmtree`로 제거(이번 실행이 만든 디렉터리만) 후 재발생. `dest`·`SOURCE.json`은 변경되지 않음.
4. 실행 메타: 새로 쓴 경우에만 `write_run_meta(paths.raw, collect_run_meta(command="fetch-data", extra={"commit": commit, "repo_url": repo_url}), filename="SOURCE.run_meta.json")`.

### 3.3 SOURCE.json 스키마 (키 고정)
```json
{
  "schema_version": 1,
  "source_name": "Fjelstul World Cup Database",
  "repo_url": "https://github.com/jfjelstul/worldcup.git",
  "commit": "35a8667f518b07469182ae16d35574dd0e7a00fb",
  "commit_date": "2026-06-11T11:13:34-05:00",
  "fetched_at": "2026-11-28T03:00:00Z",
  "local_path": "data/raw/worldcup",
  "csv_dir": "data/raw/worldcup/data-csv",
  "csv_files": [{"name": "award_winners.csv", "sha256": "…", "size_bytes": 12345}],
  "readme_license_section": "## The license\n\nThe Fjelstul World Cup Database … CC-BY-SA 4.0 …",
  "license_note": "<LICENSE_NOTE>",
  "usage_restriction": "non-commercial personal research (NFR-06)"
}
```
- `commit_date` = `git log -1 --format=%cI`.
- `csv_files` = `data-csv/*.csv` **전체**(27개, 이름순), `size_bytes` = 파일 크기. 06은 이 해시로 원본 변경을 감지할 수 있다.
- 경로는 루트 상대.
- `read_license_section`: README.md에서 `## The license` 줄(대소문자 무시, `^##\s+the license\s*$`)부터 다음 `## ` 헤더 직전까지 원문(앞뒤 공백 strip). 없으면 None(→ JSON null, 경고 로그).

## 4. CLI
```text
footmemo fetch-data [--commit <40자 sha>] [--force]
```
- 출력: 성공 시 `취득 완료: <commit> → data/raw/worldcup` 또는 `이미 취득됨: <commit>`; `SOURCE.json` 경로. 반환 0.
- 네트워크 필요(GitHub). 실패는 FetchError → `오류: …`, exit 1.

## 5. 엣지케이스
| 상황 | 기대 |
|---|---|
| 같은 커밋 재실행 | skipped, 파일·mtime 불변 |
| SOURCE.json만 삭제됨 | 체크아웃 유지, SOURCE.json 재작성 |
| 다른 커밋 + `--force` 없음 | FetchError, 디렉터리 불변 |
| 다른 커밋 + `--force` | 이전 → `worldcup.prev-<ts>`, 새 체크아웃 |
| 커밋 미존재/네트워크 실패 | FetchError, tmp 제거, dest 불변 |
| 필수 CSV 누락 | FetchError(누락 목록), dest 불변 |
| `--commit master` | FetchError(40자 hex 아님) |
| tmp 잔해 존재 | FetchError(경로 안내) |

## 6. 실패 모드와 복구
- 모든 쓰기는 tmp → rename 또는 원자적 JSON 쓰기 → 중단 시 이전 상태 유지.
- `--force`도 이전 체크아웃을 보존(`.prev-<ts>`) → 롤백 = 디렉터리 이름 되돌림(사용자).
- 원본 저장소가 사라지거나 커밋이 강제 삭제되면 재취득 불가 → 이미 받은 `data/raw/worldcup`이 유일한 사본(백업은 사용자 판단).

## 7. 완료 기준 (DoD)
- [ ] `pytest tests/test_ingestion.py` 통과(로컬 git fixture, 네트워크 0).
- [ ] (HITL) `footmemo fetch-data` 실행 후 `data/raw/SOURCE.json`의 `commit == DEFAULT_COMMIT`, `csv_files` 27개, `readme_license_section` 비어 있지 않음.
- [ ] 재실행 시 `이미 취득됨`.
- [ ] 보고서에 라이선스 불일치(README 원문 CC-BY-SA 4.0 vs WMP 기록 CC BY-NC-SA 4.0)를 명시.
