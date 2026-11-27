# 07-wiki-docs — 지식 문서 생성 (spec)

- 트랙 D / 의존: 06 / 브랜치: `task/07-wiki-docs`
- 관련 ID: FR-05, FR-06, FR-07, D22 (+ WMP:107-132)
- 소비자: 10 Generator 입력, 16 AI 검증 근거(`document_id`로 조회), 21 Oracle H(정답 근거 문서 제공).
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
Canonical(06)에서 tournaments/teams/players/matches/managers/awards 6개 유형의 Markdown 지식 문서를 결정적으로 생성한다. 본문 한국어, 고유명사(선수·팀·국가·감독·대회명·상 이름·경기장·도시) 영문 원표기 그대로(D22, 번역·음역 금지). 문서마다 front matter에 `document_id`, `source_table`, `source_record_ids`, `dataset_version`(FR-06).

## 2. 파일
| 파일 | 역할 |
|---|---|
| `src/footmemo/wiki/__init__.py` | **추가(목록 외)**: 빈 패키지 파일 |
| `src/footmemo/wiki/render.py` | 순수 렌더 함수(입력 dict → Markdown 문자열), 한국어 라벨, 파일명 규칙, front matter 파서 |
| `src/footmemo/wiki/build.py` | Canonical 조회 → 렌더 → 디렉터리 교체, 인덱스, CLI `build-docs` |
| `src/footmemo/cli.py` (수정) | `"footmemo.wiki.build"` 추가 |
| `tests/test_wiki.py` | 06 fixture Canonical 대상 테스트 |

`wiki`는 `footmemo.canonical`(06 queries)만 사용한다. SQL을 직접 쓰지 않는다(필요한 조회가 없으면 06 queries에 함수 추가 — 06 spec 7장 규칙).

## 3. 출력 구조
```text
data/documents/
├── index.json                         # 문서 목록(아래 3.3)
├── run_meta.json
├── tournaments/2022.md
├── teams/2022_argentina_t-03.md
├── players/lionel_messi_p-xxxxx.md
├── matches/m-2022-64_argentina_vs_france.md
├── managers/lionel_scaloni_m-xxx.md
└── awards/2022.md
```
파일명 규칙(`render.document_filename(kind, record) -> str`, 상대경로 반환):
- `slug(s)`: NFKD 정규화 → 결합 문자 제거(ASCII화) → 소문자 → `[^a-z0-9]+` → `_` → 앞뒤 `_` 제거. 빈 결과면 `x`. 예: `Kylian Mbappé` → `kylian_mbappe`.
- tournament `tournaments/{year}.md` / team `teams/{year}_{slug(team_name)}_{team_id.lower()}.md` / player `players/{slug(full_name)}_{player_id.lower()}.md` / match `matches/{match_id.lower()}_{slug(home)}_vs_{slug(away)}.md` / manager `managers/{slug(full_name)}_{manager_id.lower()}.md` / award `awards/{year}.md`.
- ID를 파일명에 넣어 동명이인 충돌을 없앤다(WMP 예시 `players/lionel_messi.md`와 다름 — 충돌 방지 목적의 의도적 변경).

### 3.1 front matter (YAML, 키 순서 고정)
```markdown
---
document_id: player:P-xxxxx
entity_type: player
title: Lionel Messi
source_table: players
source_record_ids:
- players:P-xxxxx
- squads:WC-2022:T-03:P-xxxxx
- goals:G-xxxx
dataset_version: fjelstul-35a8667-etl1
---
```
- `document_id` = 06 `queries.document_id(kind, …)` 결과(규약 단일 출처). team 문서는 `team:<tournament_id>:<team_id>`(대회별 팀 문서).
- `entity_type` ∈ {tournament, team, player, match, manager, award}.
- `source_table` = 주 테이블(tournament→`tournaments`, team→`tournament_teams`, player→`players`, match→`matches`, manager→`managers`, award→`award_winners`).
- `source_record_ids` = 본문에 쓰인 모든 레코드의 `"<canonical 테이블>:<키>"` 문자열 목록(복합키는 `:` 연결), **중복 제거 후 정렬**. 키 형식: tournaments `tournament_id`, tournament_teams/manager_appointments/squads `tournament_id:team_id[:player_id|manager_id]`, tournament_standings `tournament_id:position`, matches `match_id`, goals `goal_id`, shootout_kicks `kick_id`, player_appearances `match_id:player_id`, award_winners `tournament_id:award_id:player_id`, players/managers/teams/awards 각 id.
- `dataset_version` = 06 `dataset_meta["dataset_version"]`.
- YAML 직렬화: `yaml.safe_dump(…, allow_unicode=True, sort_keys=False, default_flow_style=False)`.

### 3.2 본문 템플릿 (한국어 문장 + 영문 고유명사)
공통: 첫 줄 `# {title}`. 이후 `- 라벨: 값` 목록과 소제목(`## …`) 표. 날짜는 `YYYY-MM-DD` 그대로. 수치는 아라비아 숫자. 값이 없으면 해당 줄 생략(“없음”을 지어내지 않음).

| 유형 | 필수 내용(06 queries 출처) |
|---|---|
| tournament | 대회명, 연도, 기간, 개최국(`host_country` 원문), 참가 팀 수, 우승·준우승·3위·4위(standings), 결승 결과(스코어, 연장 여부, 승부차기 스코어), 수상자 목록(award_winners), 경기 수·경기 중 득점 수(tournament_counts), 참가 팀 목록(tournament_teams + 성적 라벨) |
| team(대회별) | `{team_name}의 {year} FIFA 월드컵` 제목, 최종 성적(`team_result.label_ko`), 감독(team_managers), 경기 목록 표(날짜·단계·상대·스코어·승부차기·결과 승/무/패), 득점자 목록(자책골은 "자책골(상대 선수명)"으로 별도 표기), 선수단 표(등번호·이름·포지션) |
| player | 이름, 생년월일, 출전 대회별 소속 팀·등번호·포지션(player_tournaments), 대회별 출전 경기 수(선발/교체)와 등록만 된 대회는 "출전 기록 없음(선수단 등록)" 명시, 경기 중 득점(대회별 수, PK 득점 수 별도), 자책골(있으면 별도 줄), 승부차기 기록(성공/실패), 수상 |
| match | 대회, 단계(한국어 라벨)·조, 날짜, 경기장·도시, 홈 vs 원정, 스코어, 연장 여부, 승부차기 스코어, 승자(무승부면 "무승부"), 득점 기록(분·선수·팀·PK/자책골 표기), 승부차기 키커 목록(순서·성공 여부), 양 팀 감독 |
| manager | 이름, 국적, 지도 대회·팀 목록과 각 대회 성적 라벨 |
| award(연도별) | 상 이름별 수상자(선수·팀), 공동 수상 표기 |

한국어 라벨(render.py 상수, 고정):
```python
STAGE_LABELS_KO = {"group stage": "조별리그", "round of 16": "16강", "quarter-finals": "8강",
                   "semi-finals": "4강", "third-place match": "3위 결정전", "final": "결승"}
POSITION_LABELS_KO = {"goal keeper": "골키퍼", "defender": "수비수", "midfielder": "미드필더", "forward": "공격수"}
```
- 매핑에 없는 원문 값 → 원문 그대로 출력 + `logging.warning` 1회(빌드 실패 아님).
- 팀 성적은 06 `RESULT_LABELS_KO`(단일 출처)를 사용.

### 3.3 `index.json`
```json
{"schema_version": 1, "dataset_version": "…", "documents": [
  {"document_id": "tournament:WC-2022", "entity_type": "tournament", "title": "2022 FIFA Men's World Cup", "path": "tournaments/2022.md"}
]}
```
- `document_id` 오름차순. 16·21이 `document_id → path` 조회에 사용.

## 4. 인터페이스
```python
# render.py
def slug(s: str) -> str: ...
def document_filename(kind: str, record: Mapping[str, Any]) -> str: ...
def render_front_matter(meta: Mapping[str, Any]) -> str: ...
def parse_document(text: str) -> tuple[dict, str]: ...      # (front matter dict, body). front matter 없으면 ValueError
def render_tournament(data: TournamentDoc) -> str: ...
def render_team(data: TeamDoc) -> str: ...
def render_player(data: PlayerDoc) -> str: ...
def render_match(data: MatchDoc) -> str: ...
def render_manager(data: ManagerDoc) -> str: ...
def render_award(data: AwardDoc) -> str: ...
# *Doc 는 TypedDict(또는 dataclass): 06 queries 반환 dict 들과 dataset_version, source_record_ids 를 묶은 입력.
# 렌더 함수는 I/O·DB·시간 의존이 없는 순수 함수다.

# build.py
@dataclass(frozen=True)
class DocsBuildResult:
    out_dir: Path
    counts: dict[str, int]        # entity_type → 문서 수
    dataset_version: str

def collect_documents(conn: sqlite3.Connection) -> Iterator[tuple[str, str]]: ...   # (상대경로, 문서 텍스트), 결정적 순서
def build_documents(conn: sqlite3.Connection, out_dir: Path) -> DocsBuildResult: ...
def register(subparsers) -> None: ...     # build-docs (옵션 없음)
def run(args) -> int: ...
```
`build_documents` 흐름(디렉터리 교체):
1. `tmp = out_dir.parent / f".{out_dir.name}.tmp-{pid}"` (있으면 오류: 이전 실패 잔해 경로 안내).
2. 모든 문서를 `tmp`에 작성 + `index.json` + `run_meta.json`(`collect_run_meta(command="build-docs", data_files=[canonical_db], extra={"dataset_version", "counts"})`).
3. 검증: 문서 파일 수 == index 항목 수, 모든 문서 `parse_document` 성공·front matter 4필드 존재, `document_id` 유일.
4. 교체: `out_dir` 존재 시 `out_dir.parent/f"{out_dir.name}.prev"`가 있으면 `shutil.rmtree`(이전 세대 1개만 보관 — 생성 산출물이며 Canonical에서 결정적으로 재생성 가능) → `out_dir` → `.prev` rename → `tmp` → `out_dir` rename.
5. 2~4 중 예외: `tmp` 제거(이번 실행이 만든 것만) 후 재발생, `out_dir` 불변.
- 문서 대상: tournament = 전 대회, team = `tournament_teams` 전 행, player = `players` 전 행, match = 전 경기, manager = 전 감독, award = 수상자가 있는 대회.

## 5. 엣지케이스
| 상황 | 기대 |
|---|---|
| 같은 Canonical 두 번 빌드 | 모든 문서 바이트 동일(타임스탬프 본문·front matter에 없음; run_meta.json만 다름) |
| 등록만 된 선수 | "출전 기록 없음(선수단 등록)" 문장 |
| 자책골 득점 | 경기·팀 문서에 `자책골` 표기, 선수 문서에서 득점 수에 미포함, 자책골 줄 별도 |
| 승부차기 경기 | 스코어와 승부차기 스코어 둘 다, 승자 = winner_team_id |
| 동명이인 | 파일명에 id 포함으로 별도 파일 |
| 비ASCII 이름(`Mandžukić`) | 본문·title은 원문 그대로, 파일명은 `mario_mandzukic_…` |
| canonical.sqlite 없음 | `오류: canonical.sqlite 없음: footmemo build-canonical`, exit 1 |

## 6. 실패 모드와 복구
- 생성 실패 → tmp 제거, 기존 `data/documents/` 그대로(16·21은 계속 이전 문서 사용).
- 잘못 생성된 문서가 교체된 경우 → `data/documents.prev/`에 직전 세대 보관(사용자가 rename으로 복원) 또는 Canonical에서 재생성.
- 이 작업은 신규 산출물. 롤백 = 브랜치 미병합.

## 7. 완료 기준 (DoD)
- [ ] `pytest tests/test_wiki.py` 통과.
- [ ] (HITL, 06 이후) `footmemo build-docs` → `data/documents/` 6개 유형 디렉터리 모두 문서 ≥1, `index.json` 건수 == 파일 수, 전 문서 front matter 4필드 존재(검증 스크립트 출력 보고).
- [ ] 샘플 문서 3개(2022 대회, 2022 결승, Lionel Messi) 내용 보고.
