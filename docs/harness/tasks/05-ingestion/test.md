# 05-ingestion — 테스트 설계

프레임워크: pytest. 네트워크 0 — 원격 대신 **로컬 git 저장소 fixture**를 `repo_url`로 사용(실제 `git` 바이너리 사용, 없으면 skip). 경로는 conftest 격리 루트(`get_paths()`).

fixture `upstream(tmp_path)`:
1. `tmp/upstream`에 `git init -q -b master`, `git -c user.name=t -c user.email=t@t commit` 용 설정은 `-c` 옵션으로만(전역 설정 변경 금지).
2. 파일: `data-csv/`에 `REQUIRED_CSV_FILES` 14개 + `stadiums.csv`(필수 아님) 각각 `key_id\n1\n`; `README.md`:
   ```
   # worldcup
   intro
   ## The license
   The Fjelstul World Cup Database ... CC-BY-SA 4.0 license ...
   ## Next
   other
   ```
3. 커밋 1개 → `tip = sha1 = rev-parse HEAD`. 헬퍼 `add_commit(upstream, change)`가 새 커밋을 만들고 새 tip을 반환한다. 얕은 fetch는 tip SHA가 확실히 허용되므로 각 테스트는 **요청 시점의 tip**만 요청한다(F10 제외).

## ① 단위테스트 (tests/test_ingestion.py)
| # | 케이스 | 절차 | 기대 |
|---|---|---|---|
| F1 | 최초 취득 | `fetch_fjelstul(commit=tip, repo_url=str(upstream))` | `skipped False`; `data/raw/worldcup/data-csv/matches.csv` 존재; `rev-parse HEAD == tip`; `data/raw/.worldcup.tmp-*` 없음 |
| F2 | SOURCE.json 필드 | F1 후 로드 | 키 집합 == spec 3.3 키 집합; `commit == tip`; `schema_version 1`; `local_path == "data/raw/worldcup"`; `csv_files` 15개 이름순, 각 sha256 == `file_sha256`; `fetched_at` 끝 `Z`; `usage_restriction` 값 일치 |
| F3 | 라이선스 절 | F1 후 | `readme_license_section` 이 `## The license`로 시작, `CC-BY-SA 4.0` 포함, `## Next`·`other` 미포함; `license_note == LICENSE_NOTE` |
| F4 | 재실행 건너뜀 | F1 → SOURCE.json mtime 기록 → 재호출 | `skipped True`, mtime·내용 불변, git 호출에 `fetch` 없음(기록 GitRunner로 래핑해 검증) |
| F5 | SOURCE.json 재작성 | F1 → SOURCE.json 삭제 → 재호출 | `skipped True`, SOURCE.json 재생성, commit 일치 |
| F6 | 다른 커밋 거부 | F1(sha1) → `sha2 = add_commit(upstream, README 한 줄 추가)` → `fetch_fjelstul(commit=sha2)` | FetchError(`--force`), worldcup HEAD 여전히 sha1, SOURCE.json 불변 |
| F7 | --force 교체 | F6 상태에서 `force=True` | HEAD sha2; `data/raw/worldcup.prev-*` 1개 존재하고 그 HEAD sha1; `result.previous_dir` 일치 |
| F8 | dirty 거부 | F1 → 작업 트리 파일 수정 → 같은 커밋 재호출 | FetchError(clean=False) |
| F9 | 필수 CSV 누락 | (F1 없이) `add_commit(upstream, goals.csv 삭제)` 후 그 tip 요청 | FetchError, 메시지에 `goals.csv`; `data/raw/worldcup` 미생성; tmp 없음 |
| F10 | 존재하지 않는 커밋 | `commit="0"*40` | FetchError; dest·tmp 없음 |
| F11 | 형식 오류 | `commit="master"` / 39자 | FetchError, git 미호출 |
| F12 | tmp 잔해 | `data/raw/.worldcup.tmp-<os.getpid()>` 미리 생성 | FetchError(경로 포함), 잔해 디렉터리 그대로 |
| F13 | read_license_section 없음 | 절 없는 README | None |
| F14 | read_license_section 대소문자 | `## THE LICENSE` | 추출됨 |
| F15 | CLI | `main(["fetch-data","--commit",tip])` 는 기본 repo_url(GitHub)을 쓰므로 실행하지 않고, `build_parser().parse_args(["fetch-data","--commit",tip,"--force"])` 결과 `args.commit == tip`, `args.force is True`, `args.func is fetch.run` |
| F16 | run_meta | F1 후 | `data/raw/SOURCE.run_meta.json` 존재, `command == "fetch-data"`, `extra.commit == tip` |
| F17 | REQUIRED_CSV 상수 | — | 14개, 중복 없음, 모두 `.csv` |

## ② HITL (사용자 직접 실행, GitHub 네트워크 필요)

### H1. 취득
```bash
.venv/bin/footmemo fetch-data
cat data/raw/SOURCE.json | head -40
ls data/raw/worldcup/data-csv | wc -l
git -C data/raw/worldcup rev-parse HEAD
```
- 기대: `취득 완료: 35a8667f…`, CSV 27개, HEAD `35a8667f518b07469182ae16d35574dd0e7a00fb`, SOURCE.json `readme_license_section`에 `CC-BY-SA 4.0`.
- 확인 포인트(사용자 판단): **라이선스 문구가 WMP 기록(CC BY-NC-SA 4.0)과 다름** → NFR-06/README 배지 표기 결정 필요.

### H2. 재실행
```bash
.venv/bin/footmemo fetch-data
```
- 기대: `이미 취득됨: 35a8667f…`, 수 초 내 종료.

### H3. Git 제외 확인
```bash
git status --porcelain | grep data/ ; echo "exit=$?"
```
- 기대: `exit=1`(data/ 미표시, NFR-05).
