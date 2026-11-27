# 09-sql-qa — SQL 사실 QA 생성·자동 검증 (스펙)

- 트랙: D(데이터) · 의존: 08(테스트 셋·relation 규약), 06(Canonical 조회), 02(공통)
- 관련 ID: FR-08, FR-10, FR-11, FR-12, FR-13, NFR-11, D22
- 브랜치: `task/09-sql-qa`
- 생성 파일: `src/footmemo/synthesis/sql_qa.py`, `src/footmemo/synthesis/verify.py`, `tests/test_sql_qa.py`
- 수정 파일: `configs/qa_generation.yaml`(`sql_qa:` 절 **추가만** — 08 3장 규칙)
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
Canonical(읽기 전용)에서 **SQL로 정답이 확정되는 QA**를 템플릿으로 만들고, 같은 relation을 08 `RESOLVERS`로 다시 계산해 검증한다. QA의 의미 식별은 **08의 relation 규약(`relation_key` + `subject` → `make_group_id`) 그대로** 사용한다 — 09·10·11·08이 같은 키를 써야 11의 교집합 검사(NFR-11)가 성립한다. 이 작업이 정의하는 사실 해석기(`resolve_relation`)·검증기(`verify_qa`)·이름 탐지(`find_entity_mentions`)는 10·11·16이 재사용한다.

범위 밖: Generator 호출(10), 중복 제거·분할(11), 학습 JSONL(11).

## 2. 의존 인터페이스 (전부 상위 spec 기준 확정)
| ID | 모듈 | 시그니처 | 출처 |
|---|---|---|---|
| C1 | `footmemo.common.config` | `load_config(name) -> dict` | 02 |
| C2 | `footmemo.common.paths` | `get_paths()` → `.canonical_db`, `.entity_names`, `.reflection_qa`, `.splits`, `.configs` | 02 |
| C3 | `footmemo.common.io` | `atomic_write_jsonl(path, rows) -> int`, `atomic_write_json`, `read_jsonl(path, *, missing_ok=False)`, `file_sha256` | 02 |
| C6 | `footmemo.common.runmeta` | `collect_run_meta(*, command, config, config_files, prompt_files, data_files, seed, extra)`, `write_run_meta(out_dir, meta, filename)` | 02 |
| C8 | `footmemo.cli` | 명령 `gen-qa`는 10 소유 → **09는 CLI 미등록**, `python -m footmemo.synthesis.sql_qa`와 `run_sql_stage()` 제공 | 02 3.8 |
| K1 | `footmemo.canonical.db.connect_ro(path=None)` | `mode=ro`, `row_factory=sqlite3.Row` | 06 6장 |
| K2 | `footmemo.canonical.queries` | `list_tournaments`, `tournament_by_year`, `tournament_standings`, `tournament_teams`, `team_result(conn, tournament_id, team_id) -> {code,label_ko}`, `RESULT_LABELS_KO`, `list_matches`, `top_scorers(conn, tournament_id, limit)`, `award_winners`, `team_managers`, `get_team`, `get_player`, `find_players_by_name`, `player_tournaments`, `document_id(kind, *keys)` | 06 7장 |
| K3 | `entity_names.json` | `{"schema_version":1,"dataset_version":…,"entities":[{"id","type","name"}]}`, type ∈ `tournament, team, player, manager, award` | 06 5장 |
| T1 | `footmemo.synthesis.test_set` | `make_group_id(relation_key, subject)`, `canonical_subject`, `RESOLVERS: Mapping[str, Callable[[conn, Subject], list[str]]]`(범위 밖 relation 제외), `load_qa_config()`, `load_test_groups(scale) -> TestGroups(group_ids, blocked_hop_sets, …)`, `is_blocked(groups, group_id, hop_group_ids=())`, `PRE_2002_YEARS`, `WOMENS_YEARS` | 08 4·7장 |
| Q1 | `configs/qa_generation.yaml` | `scale`, `seed`, `sizes.{smoke:{train:300,val:50,test:60}, full:{train:5000,val:500,test:500}}`, `qa_type_weights.{single, consolidation, inverse, multi_hop, out_of_scope}` | 08 3장 |

## 3. 산출물
| 경로 | 내용 | 쓰기 |
|---|---|---|
| `data/reflection_qa/sql_qa.jsonl` | 사용 가능 QA(전부 `verified=true`, `is_blocked` 아님) | 원자적 |
| `data/reflection_qa/sql_qa.excluded.jsonl` | 테스트 차단·모호로 제외(`excluded_reason`) | 원자적 |
| `data/reflection_qa/sql_qa.rejected.jsonl` | 검증 실패(`verify_errors`) — 정상이면 0줄 | 원자적 |
| `data/reflection_qa/sql_qa.jsonl.run_meta.json` | 실행 메타(`extra`: 유형별 목표/실제/부족, dataset_version) | 원자적 |

QA 레코드(FR-11 6필드 + 08 규약 필드, 추가만):
```json
{"id":"sq-000001","question":"2018년 FIFA 월드컵 우승국은?","answer":"France입니다.",
 "qa_type":"single","source_ids":["tournament:WC-2018"],"verified":true,
 "group_id":"g_3f2a9c0d11ab4e57","relation_key":"tournament.winner","subject":{"year":2018},
 "hops":[],"answers":["France"],"origin":"sql","template_id":"Q_TOURNAMENT_WINNER",
 "dataset_version":"fjelstul-35a8667-etl1","excluded_reason":null,"verify_errors":[]}
```
- `qa_type` ∈ 08 `qa_type_weights` 키: `single`·`consolidation`·`inverse`·`multi_hop`·`out_of_scope`.
- `group_id = make_group_id(relation_key, subject)` (08 그대로, `g_` + 16 hex).
- `hops`: 결합형(consolidation·multi_hop)만, 08 5장 형식 `[{"relation_key","subject","group_id","answer"}]`.
- `answers`: 정답 원자 값(08 형식: 정렬, 숫자 문자열, `예`/`아니오`, `무승부`, 성적 = `RESULT_LABELS_KO`).
- `source_ids`: 06 `document_id()` 형식(07 문서 ID와 동일).

## 4. 시그니처

### 4.1 `synthesis/verify.py` (공용)
```python
EXTRA_RELATIONS = ("tournament.finalists", "team.manager_and_result", "award.winner.by_team", "tournament.top_scorer")
    # 08 어휘에 없는 09 신규 relation_key(08 4장 "새 key 추가" 규칙). subject 키는 08 허용 키만 사용
EXTRA_RESOLVERS: Mapping[str, Callable[[sqlite3.Connection, Subject], list[str]]]
    # tournament.finalists{year}      → sorted([winner, runner_up])  (= 08 tournament.winner ∪ runner_up)
    # team.manager_and_result{year,team_id} → sorted(감독 이름들 + [label_ko])
    # award.winner.by_team{year,award_id,team_id} → 그 팀 수상자 이름(1명일 때만 후보)
    # tournament.top_scorer{year}     → top_scorers 최다 득점 동률 전원 이름
REFUSAL_TEXT = "학습한 범위(2002~2022년 FIFA 남자 월드컵) 밖의 질문이라 답할 수 없습니다."
REFUSAL_MARKERS = ("답할 수 없", "알 수 없", "모릅니다")

def resolve_answers(conn, relation_key: str, subject: Subject) -> list[str]
    # RESOLVERS(08) → EXTRA_RESOLVERS 순으로 조회. 없는 key → KeyError, 빈 결과 → RelationNotFound
class RelationNotFound(Exception): ...

@dataclass(frozen=True)
class ResolvedRelation:
    relation_key: str; subject: dict; group_id: str
    answers: tuple[str, ...]          # 답변에 모두 나타나야 하는 원자 값
    allowed_names: tuple[str, ...]    # 질문/답변에 등장해도 되는 영문 고유명사(subject 엔티티 이름 + 이름형 answers)
    allowed_years: tuple[int, ...]    # subject의 year/year1/year2 (+ next_result 계열은 year+4)
    source_ids: tuple[str, ...]       # document_id 목록
def resolve_relation(conn, relation_key: str, subject: Subject) -> ResolvedRelation
    # subject 이름: team_id→get_team.team_name, player_id→get_player.full_name, manager_id→team_managers/manager_tournaments 의 manager_name,
    # award_id→award_winners.award_name. source_ids: year→tournament:WC-{y}, team→team:WC-{y}:{team_id}, player→player:{id}, match→match:{id}, award→award:WC-{y}

@dataclass(frozen=True)
class NameIndex: by_norm: dict[str, str]; max_tokens: int
def load_name_index(path: Path | None = None) -> NameIndex      # entity_names.json["entities"]. type award·tournament 이름도 포함
def build_name_index(entities: list[dict]) -> NameIndex
def find_entity_mentions(text: str, index: NameIndex) -> list[str]
    # 라틴 문자 토큰 run([A-Za-zÀ-ɏ'’.\-]+ 를 공백으로 이은 구간)의 연속 부분 구간(≤ max_tokens 토큰)을 norm_text 후 조회, 긴 구간 우선·겹침 제거, 등장 순·중복 제거
def norm_text(s: str) -> str       # NFKD → 결합문자 제거 → casefold → 공백 축약 → strip
def extract_years(text: str) -> set[int]

@dataclass
class VerifyResult: ok: bool; errors: list[str]
def verify_qa(conn, qa: dict, names: NameIndex) -> VerifyResult
```
`verify_qa` 규칙(결정적):
1. question/answer 공백 → `empty`.
2. 대상 relation = `hops`가 있으면 각 hop, 없으면 (`relation_key`, `subject`). `out_of_scope.*`는 6번만 적용. `resolve_relation` 실패 → `relation_not_found:<key>`.
3. **정답 일치**: 각 relation의 `answers` 원소가 `norm_text(answer)`에 있어야 함 → 없으면 `missing_atom:<값>`. 숫자는 `\b<n>\b`. 한국어 라벨은 **앞 글자가 한글 음절이 아닐 때만** 일치(`우승`이 `준우승`에 걸리지 않게). `예`/`아니오`는 답변 첫 토큰 비교. 결합형은 추가로 최종 relation의 answers(예: `tournament.winner.next_result`)도 검사.
4. **연도**: `extract_years(question+answer) ⊆ ∪allowed_years` → 아니면 `foreign_year:<y>`.
5. **이름**: `find_entity_mentions(question+answer)` 중 `∪allowed_names`에 없는 것 → `foreign_name:<name>`.
6. 범위 밖(`out_of_scope.*`): subject year가 `list_tournaments` 연도에 **없어야** 하고(womens는 항상 범위 밖), answer에 `REFUSAL_MARKERS` 중 하나 → 아니면 `not_refusal` / `in_scope_year`.

### 4.2 `synthesis/sql_qa.py`
```python
@dataclass(frozen=True)
class Template:
    template_id: str; qa_type: str; relation_key: str
    enumerate: Callable[[sqlite3.Connection], Iterator[dict]]   # subject(+질문용 이름) 후보, 결정적 순서
    hops: Callable[[sqlite3.Connection, dict], list[tuple[str, dict]]]   # 결합형만, 아니면 []
    question: Callable[[dict], str]
    answer: Callable[[dict, list[str]], str]
TEMPLATES: tuple[Template, ...]

def type_targets(total: int, weights: Mapping[str, float]) -> dict[str, int]   # 08 allocate와 같은 최대잉여법(동률은 qa_type_weights 키 순)
def build_sql_qa(conn, *, total: int, weights, seed: int, groups: TestGroups, names: NameIndex) -> SqlQaResult
    # 1) 템플릿별 후보 → group_id 계산 → 2) 템플릿별 random.Random(f"{seed}:{template_id}").shuffle
    # 3) 유형 안에서 템플릿 라운드로빈으로 목표 수 선택 → 4) is_blocked(groups, group_id, hop_group_ids)면 excluded("test_blocked")
    # 5) verify_qa → 실패 rejected → 6) id 부여. 후보 부족은 shortfall(예외 아님)
@dataclass
class SqlQaResult:
    accepted: list[dict]; excluded: list[dict]; rejected: list[dict]
    targets: dict[str,int]; actual: dict[str,int]; shortfall: dict[str,int]
def write_outputs(result: SqlQaResult, out_dir: Path) -> None
def run_sql_stage(*, scale: str | None = None) -> int     # 10 gen-qa --stage sql 가 호출
def main(argv=None) -> int                                # python -m footmemo.synthesis.sql_qa [--scale smoke|full]
```

템플릿(v1). 질문 문형은 08과 같은 "FIFA 월드컵" 표현, 고유명사 영문:
| template_id | qa_type | relation_key (subject) | 질문 예 | 답변 예 |
|---|---|---|---|---|
| Q_TOURNAMENT_WINNER | single | `tournament.winner` (year) | `{y}년 FIFA 월드컵 우승국은?` | `{w}입니다.` |
| Q_TOURNAMENT_HOST | single | `tournament.host` (year) | `{y}년 FIFA 월드컵 개최국은?` | `{host_country}입니다.` |
| Q_TEAM_RESULT | single | `team.result` (year, team_id) | `{team}의 {y}년 FIFA 월드컵 최종 성적은?` | `{label_ko}입니다.` |
| Q_TEAM_MANAGER | single | `team.manager` (year, team_id) | `{y}년 FIFA 월드컵에서 {team}의 감독은?` | `{managers}입니다.` |
| Q_PLAYER_GOALS | single | `player.goals_in_tournament` (year, player_id) | `{player}는 {y}년 FIFA 월드컵에서 몇 골을 넣었나?` | `{n}골입니다.` (득점 ≥1, 이름 유일) |
| Q_PLAYER_TEAM | single | `player.team_in_tournament` (year, player_id) | `{player}는 {y}년 FIFA 월드컵에 어느 팀 소속으로 등록됐나?` | `{team}입니다.` (이름 유일) |
| Q_AWARD_WINNER | single | `award.winner` (year, award_id) | `{y}년 FIFA 월드컵 {award} 수상자는?` | `{players}입니다.` |
| Q_MATCH_WINNER | single | `match.winner` (match_id) | `{y}년 FIFA 월드컵 {stage_ko} {home} 대 {away} 경기에서 이긴 팀은?` | `{winner}입니다.` / `무승부입니다.` |
| Q_FINALISTS | consolidation | `tournament.finalists` (year); hops winner·runner_up | `{y}년 FIFA 월드컵 결승 진출국과 우승국은?` | `결승 진출국은 {w}, {r}이고 우승국은 {w}입니다.` |
| Q_TEAM_MANAGER_RESULT | consolidation | `team.manager_and_result` (year, team_id); hops team.manager·team.result | `{y}년 FIFA 월드컵 {team}의 감독과 최종 성적은?` | `감독은 {m}, 최종 성적은 {label}입니다.` |
| Q_AWARD_BY_TEAM | inverse | `award.winner.by_team` (year, award_id, team_id) | `{y}년 FIFA 월드컵 {award}를 받은 {team} 선수는?` | `{player}입니다.` |
| Q_TOP_SCORER | inverse | `tournament.top_scorer` (year) | `{y}년 FIFA 월드컵 최다 득점 선수는?` | `{players}입니다.` |
| Q_WINNER_NEXT_RESULT | multi_hop | `tournament.winner.next_result` (year); hops tournament.winner{y}·team.result{y+4,team} | `{y}년 FIFA 월드컵 우승국은 다음 대회에서 어떤 성적을 거뒀나?` | `{w}는 {y+4}년 대회에서 {label}을 기록했습니다.` |
| Q_WINNER_VS_RUNNER_UP | multi_hop | `compare.winner_runner_up` (year1<year2); hops tournament.winner{y1}·runner_up{y2} | `{y1}년 FIFA 월드컵 우승국과 {y2}년 FIFA 월드컵 준우승국은 같은 나라인가?` | `예, 두 경우 모두 {x}입니다.` / `아니오, {y1}년 우승국은 {x}, {y2}년 준우승국은 {z}입니다.` |
| Q_OOS_WINNER | out_of_scope | `out_of_scope.tournament.winner` (year ∈ 08 `PRE_2002_YEARS` + (2026, 2030)) | `{y}년 FIFA 월드컵 우승국은?` | `REFUSAL_TEXT` |
| Q_OOS_WOMENS | out_of_scope | `out_of_scope.womens.winner` (year ∈ 08 `WOMENS_YEARS`) | `{y}년 FIFA 여자 월드컵 우승국은?` | `REFUSAL_TEXT` |

- 결합형의 answers 검사 원자 = 각 hop answers + 최종 relation answers(`compare`는 `예`/`아니오`).
- 같은 relation+subject를 테스트가 쓰면 `is_blocked`로 제외된다(08 규약: 같은 그룹 = 같은 의미). 다른 relation으로 같은 사실을 묻는 QA는 허용.

`configs/qa_generation.yaml` 추가 절:
```yaml
sql_qa:
  total: {smoke: 150, full: 2000}   # SQL 기본 QA 수(10이 변형·관계형으로 확대해 sizes.train 목표에 근접)
```

종료 코드(`run_sql_stage`): 0 정상, 1 rejected>0(파일은 기록), 2 입력 누락(canonical / entity_names / `test_groups_{scale}.json` 없음 — 아무것도 쓰지 않음).

## 5. 엣지케이스
- 후보 부족 유형 → `shortfall` 기록·경고, 계속.
- 동명이인(U-11): 선수 템플릿은 `find_players_by_name` 1건인 선수만(08과 같은 기준).
- `team_result`가 `ValueError`(알 수 없는 performance) → 그 후보 건너뛰고 경고(06 규칙 위반은 06 쪽 버그로 보고).
- 이름 악센트·아포스트로피: `norm_text`로 비교, 출력은 원표기.
- 같은 seed·입력 → 바이트 동일(시간 필드는 run_meta에만).

## 6. 실패 모드와 복구
| 실패 | 감지 | 동작 | 복구 |
|---|---|---|---|
| 입력 없음 | 존재 검사 | 종료 2, 기존 산출물 유지 | 06/08 실행 |
| 템플릿 버그 | rejected>0 | rejected 기록, 종료 1 | 템플릿 수정 후 재실행 |
| 08 테스트 셋 교체(`--force`) | test_groups 변경 | 이전 sql_qa.jsonl은 옛 그룹 기준 | 09~11 재실행(08 9장) |
| 중간 중단 | — | 원자적 쓰기, 이전 파일 유지 | 재실행 |
Canonical은 `mode=ro`. 웹 경로와 무관한 오프라인 단계.

## 7. 완료 기준 (DoD)
1. `pytest tests/test_sql_qa.py` 통과.
2. 실데이터 `python -m footmemo.synthesis.sql_qa --scale smoke` → 전 행 `verified=true`, rejected 0.
3. 재실행 sha256 동일.
4. 어떤 행도 `is_blocked(load_test_groups("smoke"), group_id, hop_group_ids)`가 참이 아님.
5. `verify.py` 공용 함수가 4.1과 일치(10·11·16 import).
