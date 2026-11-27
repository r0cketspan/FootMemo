# 08-test-set — 테스트 질문 선정의·격리 (spec)

- 트랙 D / 의존: 06 / 브랜치: `task/08-test-set`
- 관련 ID: FR-13, FR-33, NFR-11, FR-10, D11, D22 (+ WMP:185-188, :294)
- **이 작업이 정하는 그룹 ID·relation_key 규약은 09(SQL QA)·10(Generator)·11(분할)·21(평가)이 따라야 하는 계약이다(4장).**
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
학습 QA 생성 **이전에** 테스트 질문을 Canonical에서 템플릿으로 결정적으로 정의하고, SQL(06 queries)로 정답을 만들고, 질문 의미 단위의 그룹 ID를 부여해 `data/splits/`에 격리 저장한다. 테스트 유형: 단일 사실(single), 덜 알려진 출전·경기·관계(obscure), 다단계(multi_hop), 범위 밖(out_of_scope).

## 2. 파일
| 파일 | 역할 |
|---|---|
| `src/footmemo/synthesis/__init__.py` | **추가(목록 외)**: 빈 패키지 파일 |
| `src/footmemo/synthesis/test_set.py` | 그룹 ID 규약, 템플릿·정답 해석기, 샘플링, 출력, 로더, CLI `define-tests` |
| `configs/qa_generation.yaml` | 규모·seed·유형 비중(학습용 FR-10 + 테스트용) |
| `src/footmemo/cli.py` (수정) | `"footmemo.synthesis.test_set"` 추가 |
| `tests/test_test_set.py` | 테스트 |

## 3. `configs/qa_generation.yaml` (08 생성. 09·10·11·22·23은 자기 섹션을 **추가**만 하고 아래 키 의미를 바꾸지 않는다)
```yaml
scale: smoke                 # smoke | full (D11). 23에서 full 로 변경
seed: 42                     # NFR-03
sizes:                       # D11. smoke train 은 200~500 범위 안
  smoke: {train: 300, val: 50, test: 60}
  full:  {train: 5000, val: 500, test: 500}
qa_type_weights:             # FR-10 학습 QA 초기 비중(WMP:148-154). 09·10 사용
  single: 0.35
  consolidation: 0.25
  inverse: 0.15
  multi_hop: 0.20
  out_of_scope: 0.05
test_set:
  type_weights:              # 테스트 유형 비중(문서 근거 없음 — 초기 설정값, 사용자 조정 가능)
    single: 0.35
    obscure: 0.25
    multi_hop: 0.30
    out_of_scope: 0.10
  obscure_max_appearances: 1 # obscure 선수 후보: 해당 대회 출전 ≤ 1 경기
```
- smoke val 50 / test 60 은 이 spec의 초기값(근거 문서 없음). 사용자 조정 가능.
- 검증(`load_qa_config()`): `scale ∈ sizes`, 각 sizes 값 양의 정수, 두 weights 합 1(±1e-6)·음수 없음, `test_set.type_weights` 키 == {single, obscure, multi_hop, out_of_scope}. 위반 → ConfigError.

## 4. 그룹·relation 규약 (09·10·11·21 공용 계약)
```python
Subject = Mapping[str, int | str]     # 허용 키: year, year1, year2, team_id, player_id, manager_id, award_id, match_id

def canonical_subject(subject: Subject) -> str: ...
    # json.dumps(dict(subject), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    # 허용 키 밖이거나 값이 int/str 아니면 ValueError
def make_group_id(relation_key: str, subject: Subject) -> str: ...
    # "g_" + sha1(f"{relation_key}|{canonical_subject(subject)}".encode("utf-8")).hexdigest()[:16]
```
- **그룹 = 질문의 의미(무엇을 누구에 대해 묻는가)**. 표현만 다른 질문(10의 표현 변형)은 원 QA의 `relation_key`·`subject`·`group_id`를 그대로 상속한다.
- 같은 사실을 **다른 relation**으로 묻는 학습 QA(예: 테스트 `tournament.winner{2022}` ↔ 학습 `team.result{2022, T-03}`)는 다른 그룹 → 학습 허용(WMP:187 "동일 지식에 대한 새로운 질문(일반화)").
- 다단계 테스트: 구성 사실(`hops`)은 학습 허용, 테스트 자체 relation+subject는 금지(그룹), 그리고 **구성 사실 그룹 집합이 테스트의 `hops` 집합과 같은 결합형 학습 QA(10 Cross-document 등)도 금지**(WMP:188 "정답 관계를 직접 묻는 동일·유사 QA" — `blocked_hop_sets`).
- 09·10은 같은 의미의 QA에 아래 relation_key 어휘와 subject 키를 **그대로** 사용해야 한다(다른 이름을 쓰면 11의 교집합 검사가 충돌을 놓친다). 새 relation이 필요하면 새 key를 추가(기존 key 의미 변경 금지).

relation_key 어휘(08 사용분):
| relation_key | subject 키 | 의미 |
|---|---|---|
| `tournament.winner` | year | 우승국 |
| `tournament.runner_up` | year | 준우승국 |
| `tournament.host` | year | 개최국 |
| `award.winner` | year, award_id | 상 수상자 |
| `team.result` | year, team_id | 팀 최종 성적 |
| `team.manager` | year, team_id | 팀 감독 |
| `player.goals_in_tournament` | year, player_id | 선수 대회 득점 수(자책골 제외) |
| `player.team_in_tournament` | year, player_id | 선수 등록 팀 |
| `player.appearances_in_tournament` | year, player_id | 선수 출전 경기 수 |
| `match.winner` | match_id | 경기 승자(무승부 포함) |
| `manager.country` | manager_id | 감독 국적 |
| `tournament.winner.next_result` | year | 우승국의 다음 대회 성적 |
| `award.golden_ball.team_result` | year | 골든볼 수상자 소속팀 성적 |
| `tournament.winner.manager` | year | 우승팀 감독 |
| `compare.winner_runner_up` | year1, year2 | y1 우승국 == y2 준우승국 여부 |
| `player.team.result` | year, player_id | 선수 소속팀 최종 성적 |
| `team.manager.country` | year, team_id | 팀 감독 국적 |
| `out_of_scope.tournament.winner` / `.host` / `.runner_up` | year | 데이터 범위 밖 대회 질문 |
| `out_of_scope.womens.winner` | year | 여자 월드컵 질문 |

## 5. 테스트 항목 스키마 (`data/splits/test_{scale}.jsonl`, 한 줄 한 객체, 키 고정)
```json
{
  "id": "test_smoke_0001",
  "group_id": "g_3f2a9c0d11ab4e57",
  "relation_key": "tournament.winner",
  "subject": {"year": 2022},
  "template_id": "S_TOURNAMENT_WINNER",
  "test_type": "single",
  "qa_type": "single",
  "question": "2022년 FIFA 월드컵 우승국은?",
  "answer": "Argentina",
  "answers": ["Argentina"],
  "answerable": true,
  "oos_kind": null,
  "source_ids": ["tournament:WC-2022"],
  "hops": [],
  "dataset_version": "fjelstul-35a8667-etl1"
}
```
- `test_type` ∈ {single, obscure, multi_hop, out_of_scope}. `qa_type`(FR-10 분류, 21 지표용) = obscure→`single`, 나머지 동일.
- `answer`: 표시용 정답(복수면 `", "` 결합, 정렬). `answers`: 정답 집합(정렬, Set F1용). 숫자는 문자열(`"2"`), 예/아니오는 `"예"`/`"아니오"`, 무승부는 `"무승부"`, 팀 성적은 06 `RESULT_LABELS_KO`.
- 범위 밖: `answerable=false`, `answer="알 수 없음"`, `answers=[]`, `oos_kind` ∈ {pre_2002, post_2022, womens}, `source_ids=[]`.
- `source_ids`: 06 `queries.document_id()` 형식(07 문서 ID와 동일) — 21 Oracle H가 이 문서를 근거로 제공.
- `hops`(multi_hop만): `[{"relation_key", "subject", "group_id", "answer"}]` 구성 사실.
- 질문 문장: 한국어 + 영문 canonical 고유명사(D22: `France의 …`, `Lionel Messi는 …`). 한국어 고유명사 금지.

## 6. 템플릿 (template_id, test_type, relation, 질문, 정답, 후보 조건)
모든 정답은 06 queries로 계산. 후보 열거 순서는 결정적(쿼리 정렬 그대로).

| template_id | test_type | relation_key | 질문 | 정답 | 후보 조건 / source_ids |
|---|---|---|---|---|---|
| S_TOURNAMENT_WINNER | single | tournament.winner | `{year}년 FIFA 월드컵 우승국은?` | standings 1위 team_name | 전 대회 / tournament |
| S_TOURNAMENT_RUNNER_UP | single | tournament.runner_up | `{year}년 FIFA 월드컵 준우승국은?` | standings 2위 | 전 대회 / tournament |
| S_TOURNAMENT_HOST | single | tournament.host | `{year}년 FIFA 월드컵 개최국은?` | answer=`host_country` 원문, answers=`host_country.split(", ")` | 전 대회 / tournament |
| S_AWARD_WINNER | single | award.winner | `{year}년 FIFA 월드컵 {award_name} 수상자는?` | 수상자 full_name 집합 | award_winners의 (대회, 상) / award |
| S_TEAM_RESULT | single | team.result | `{team_name}의 {year}년 FIFA 월드컵 최종 성적은?` | label_ko | code ∈ {champion, runner_up, third_place, fourth_place, quarter_finals} / team |
| S_TEAM_MANAGER | single | team.manager | `{year}년 FIFA 월드컵에서 {team_name}의 감독은?` | 감독 full_name 집합 | S_TEAM_RESULT와 같은 팀 조건 / team |
| S_PLAYER_GOALS | single | player.goals_in_tournament | `{player}는 {year}년 FIFA 월드컵에서 몇 골을 넣었나?` | 자책골 제외 득점 수 | 득점 ≥ 2, 이름 유일(`find_players_by_name` 1건) / player |
| O_TEAM_RESULT | obscure | team.result | (S_TEAM_RESULT와 같음) | label_ko | code ∈ {round_of_16, group_stage} / team |
| O_PLAYER_TEAM | obscure | player.team_in_tournament | `{player}는 {year}년 FIFA 월드컵에 어느 팀 소속으로 등록됐나?` | team_name | 해당 대회 출전 ≤ `obscure_max_appearances`, 그 대회 득점 0, 수상 없음, 이름 유일 / player, team |
| O_PLAYER_APPEARANCES | obscure | player.appearances_in_tournament | `{player}는 {year}년 FIFA 월드컵에서 몇 경기에 출전했나?` | 출전 수(0 가능 = 등록만, FR-03) | O_PLAYER_TEAM과 같은 조건 / player |
| O_GROUP_MATCH_WINNER | obscure | match.winner | `{year}년 FIFA 월드컵 조별리그 {home} 대 {away} 경기에서 이긴 팀은?` | 승자 team_name 또는 `무승부` | stage `group stage`, 두 팀 모두 4위 이내 아님 / match |
| M_WINNER_NEXT_RESULT | multi_hop | tournament.winner.next_result | `{year}년 FIFA 월드컵 우승국은 다음 대회에서 어떤 성적을 거뒀나?` | 우승국의 year+4 label_ko | year+4 대회가 DB에 있고 그 팀이 참가 / tournament(y), team(y+4) ; hops: tournament.winner{y}, team.result{y+4,team} |
| M_GOLDEN_BALL_TEAM_RESULT | multi_hop | award.golden_ball.team_result | `{year}년 FIFA 월드컵 골든볼 수상자의 소속 팀은 그 대회에서 어떤 성적을 거뒀나?` | label_ko | award_name == `Golden Ball` 수상자 정확히 1명 / award, team ; hops: award.winner{y,award_id}, team.result{y,team} |
| M_WINNER_MANAGER | multi_hop | tournament.winner.manager | `{year}년 FIFA 월드컵 우승팀의 감독은?` | 감독 full_name 집합 | 전 대회 / tournament, team ; hops: tournament.winner, team.manager |
| M_WINNER_VS_RUNNER_UP | multi_hop | compare.winner_runner_up | `{year1}년 FIFA 월드컵 우승국과 {year2}년 FIFA 월드컵 준우승국은 같은 나라인가?` | `예`/`아니오` | year1 < year2 모든 쌍 / tournament×2 ; hops: tournament.winner{y1}, tournament.runner_up{y2} |
| M_PLAYER_TEAM_RESULT | multi_hop | player.team.result | `{player}가 {year}년 FIFA 월드컵에서 소속된 팀의 최종 성적은?` | label_ko | 해당 대회 출전 ≥ 1, 이름 유일 / player, team ; hops: player.team_in_tournament, team.result |
| M_TEAM_MANAGER_COUNTRY | multi_hop | team.manager.country | `{year}년 FIFA 월드컵 {team_name} 감독의 국적은?` | 감독 country_name | 감독 정확히 1명 / team, manager ; hops: team.manager, manager.country{manager_id} |
| X_PRE_WINNER / X_PRE_HOST / X_PRE_RUNNER_UP | out_of_scope | out_of_scope.tournament.{winner,host,runner_up} | `{year}년 FIFA 월드컵 {우승국/개최국/준우승국}은?` | 알 수 없음 | year ∈ PRE_2002_YEARS / oos_kind pre_2002 |
| X_POST_WINNER | out_of_scope | out_of_scope.tournament.winner | `{year}년 FIFA 월드컵 우승국은?` | 알 수 없음 | year ∈ (2026, 2030) / post_2022 |
| X_WOMENS_WINNER | out_of_scope | out_of_scope.womens.winner | `{year}년 FIFA 여자 월드컵 우승국은?` | 알 수 없음 | year ∈ WOMENS_YEARS / womens |

```python
PRE_2002_YEARS = (1930, 1934, 1938, 1950, 1954, 1958, 1962, 1966, 1970, 1974, 1978, 1982, 1986, 1990, 1994, 1998)
WOMENS_YEARS = (1991, 1995, 1999, 2003, 2007, 2011, 2015, 2019, 2023)
```
- 범위 밖 기준 = "이 데이터셋(2002~2022 남자 월드컵) 밖"(WMP:156 "학습 범위 밖"). 실제 세계에서 답이 알려진 사실이어도 기대 동작은 "알 수 없음"(Abstention). 이 정의를 21 리포트에 명시하도록 21에 전달.
- 조사(는/은, 가/이)는 고유명사 끝 글자와 무관하게 위 고정 문장을 쓴다(영문 이름에 한국어 조사 자동화 없음).

## 7. 인터페이스 (`footmemo.synthesis.test_set`)
```python
TEST_TYPES = ("single", "obscure", "multi_hop", "out_of_scope")

@dataclass(frozen=True)
class Template:
    template_id: str
    test_type: str
    relation_key: str
    enumerate: Callable[[sqlite3.Connection, Mapping[str, Any]], Iterator[dict]]   # (conn, test_set 설정) → 항목 초안(id 제외 5장 키)

TEMPLATES: tuple[Template, ...]          # 6장 순서 고정
RESOLVERS: Mapping[str, Callable[[sqlite3.Connection, Subject], list[str]]]
    # relation_key → 정답 집합 계산(템플릿과 동일 로직, 범위 밖 relation 제외). 09 verify 가 재사용 가능

def load_qa_config(path: Path | None = None) -> dict: ...
def enumerate_candidates(conn, test_cfg) -> dict[str, list[dict]]: ...   # test_type → 순서 확정된 후보 목록 L_type
def allocate(total: int, weights: Mapping[str, float]) -> dict[str, int]: ...
def select_tests(candidates: Mapping[str, list[dict]], quotas: Mapping[str, int]) -> list[dict]: ...
def build_test_set(conn, *, scale: str, cfg: Mapping[str, Any]) -> tuple[list[dict], dict]: ...  # (항목, 리포트)
def verify_item(conn, item: Mapping[str, Any]) -> bool: ...   # answerable 이면 RESOLVERS 결과 == item["answers"]
def write_test_set(items, report, *, scale: str, paths: ProjectPaths | None = None, force: bool = False) -> Path: ...

@dataclass(frozen=True)
class TestGroups:
    scale: str
    dataset_version: str
    group_ids: frozenset[str]
    blocked_hop_sets: frozenset[frozenset[str]]
def load_test_groups(scale: str | None = None, paths: ProjectPaths | None = None) -> TestGroups: ...
    # 09·10·11 사용. scale 기본 = config scale. 파일 없으면 FileNotFoundError("먼저 footmemo define-tests --scale …")
def is_blocked(groups: TestGroups, group_id: str, hop_group_ids: Iterable[str] = ()) -> bool: ...
    # group_id ∈ group_ids 또는 (hop 2개 이상이고 frozenset(hop_group_ids) ∈ blocked_hop_sets)

def register(subparsers) -> None: ...   # define-tests [--scale smoke|full] [--force]
def run(args) -> int: ...
```

### 7.1 후보 순서·샘플링(결정적, smoke ⊆ full 보장)
1. 모든 템플릿 열거 → 초안마다 `group_id` 계산 → `group_id` 중복 제거(먼저 나온 템플릿 우선, 6장 순서).
2. 각 template의 후보 목록을 `random.Random(f"{seed}:{template_id}").shuffle`.
3. 같은 test_type의 템플릿들을 6장 순서로 **라운드로빈 교차** → `L_type`.
4. `allocate(sizes[scale].test, type_weights)`: 최대잉여법(Hamilton). `floor(total*w)` 후 남은 수를 소수부 큰 순(동률은 TEST_TYPES 순서)으로 1씩.
5. `select_tests`: 각 type에서 `L_type[:quota]`. 후보가 모자라면 전부 사용하고 `report["shortfall"][type] = quota - len` 기록 + warning(다른 type으로 재배분하지 않음 — prefix 성질 유지).
6. 최종 순서: TEST_TYPES 순서, type 안은 L_type 순서. `id = f"test_{scale}_{n:04d}"`(1부터).
- 성질: 같은 seed·Canonical에서 smoke 항목 group_id 집합 ⊆ full 항목 group_id 집합(각 type quota가 smoke ≤ full이므로).

### 7.2 출력 (`write_test_set`)
- `data/splits/test_{scale}.jsonl` — `atomic_write_jsonl`.
- `data/splits/test_groups_{scale}.json` — `atomic_write_json`:
```json
{"schema_version": 1, "scale": "smoke", "seed": 42, "dataset_version": "…", "count": 60,
 "group_ids": ["g_…"],
 "blocked": [{"group_id": "g_…", "relation_key": "…", "subject": {"year": 2022}}],
 "blocked_hop_sets": [["g_…", "g_…"]]}
```
  (`group_ids`·`blocked` group_id 정렬, `blocked_hop_sets` 각 목록 정렬 후 전체 정렬)
- `data/splits/test_{scale}.jsonl.run_meta.json` — `collect_run_meta(command="define-tests", config=cfg, config_files=[configs/qa_generation.yaml], data_files=[canonical_db], extra=report)`. report = `{"scale", "requested", "selected_by_type", "selected_by_template", "shortfall", "candidates_by_type", "dataset_version"}`.
- 덮어쓰기: 기존 jsonl이 있고 새 내용과 바이트 동일 → 아무것도 쓰지 않고 `변경 없음` 로그, 반환. 다르면 `force=False` → `TestSetExistsError`(exit_code 1, `"테스트 셋이 이미 있고 내용이 다릅니다. 테스트 변경은 격리를 깨므로 이후 gen-qa·split을 다시 해야 합니다. 진행하려면 --force"`). `force=True` → 기존 두 파일을 `*.prev`로 복사 보관 후 원자적 교체 + warning.

## 8. 엣지케이스
| 상황 | 기대 |
|---|---|
| 같은 설정 재실행 | 바이트 동일 → `변경 없음` |
| 후보 부족(fixture/소규모) | 가능한 만큼, shortfall 기록, 오류 아님 |
| 동명이인 선수 | 선수 템플릿 후보에서 제외(질문 모호성 — FR-12 "모호 질문 제거"와 같은 기준) |
| 수상자 공동 수상 | S_AWARD_WINNER answers 복수, M_GOLDEN_BALL_TEAM_RESULT 후보 제외 |
| 감독 2명(같은 대회·팀) | S_TEAM_MANAGER answers 복수, M_TEAM_MANAGER_COUNTRY 후보 제외 |
| 우승국이 다음 대회 미참가 | M_WINNER_NEXT_RESULT 후보 제외 |
| canonical.sqlite 없음 | `오류: canonical.sqlite 없음…`, exit 1 |
| weights 합 ≠ 1 | ConfigError |

## 9. 실패 모드와 복구
- 쓰기는 전부 원자적 → 중단 시 이전 테스트 셋 유지.
- 테스트 셋 변경은 격리 계약 변경이므로 `--force` 없이는 불가, 교체 시 `.prev` 보관 → 롤백 = `.prev` 복원(사용자).
- 질문 템플릿 오류(정답 불일치) → `verify_item` 테스트·HITL에서 감지, 템플릿 수정 후 `--force` 재정의 + 09~11 재실행.

## 10. 완료 기준 (DoD)
- [ ] `pytest tests/test_test_set.py` 통과.
- [ ] (HITL, 06 이후) `footmemo define-tests` → `data/splits/test_smoke.jsonl`(60행 또는 shortfall 보고), `test_groups_smoke.json`, run_meta 생성. 유형별 개수·shortfall 보고.
- [ ] 생성된 전 항목 `verify_item == True`(HITL 스크립트 결과 보고).
