# 11-split-dataset — 중복 제거·그룹 분할·학습 JSONL·통계 (스펙)

- 트랙: D · 의존: 10(generator_qa), 09(sql_qa·verify 계약), 08(test 셋), 06(entity_names)
- 관련 ID: FR-11, FR-12, FR-13, FR-26, NFR-11, NFR-03
- 브랜치: `task/11-split-dataset`
- 생성 파일: `src/footmemo/synthesis/dedup.py`, `split.py`, `export.py`, `stats.py`, `tests/test_split.py`
- 수정 파일: `src/footmemo/cli.py`(`COMMAND_MODULES`에 `"footmemo.synthesis.split"` 추가), `configs/qa_generation.yaml`(`split:` 절 추가만)
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
검증된 QA(SQL + Generator)를 정리(중복·모호·테스트 중복 제거) → **그룹 단위** train/val 분할 → test와의 격리를 코드로 검사(위반 시 파일 미생성, NFR-11) → 학습 JSONL(`messages`, 근거 문서 없음)과 `reports/dataset_stats.json`(관리자 통계 FR-26)을 원자적으로 쓴다.

## 2. 의존 인터페이스
| ID | 가정/확정 |
|---|---|
| C1~C3·C6 | 확정(02): `load_config("qa_generation")`, `get_paths()`(`.reflection_qa`, `.splits`, `.reports`, `.dataset_stats`, `.entity_names`), `atomic_write_jsonl`, `atomic_write_json`, `read_jsonl`, `file_sha256`, `collect_run_meta`/`write_run_meta` |
| C8 | 확정(02): `split` 명령은 11 소유. `footmemo.synthesis.split`이 `register`/`run` 제공, `COMMAND_MODULES`에 추가 |
| S1 | 09 spec: `synthesis.verify.norm_text` |
| T1 | 확정(08): `data/splits/test_{scale}.jsonl`(행 `id, group_id, relation_key, subject, test_type, qa_type, question, answer, answers, answerable, source_ids, hops`), `load_test_groups(scale) -> TestGroups(group_ids, blocked_hop_sets)`, `is_blocked(groups, group_id, hop_group_ids)`, `load_qa_config()` |
| K3 | 확정(06): `entity_names.json` `{"entities":[{"id","type","name"}]}`, type ∈ tournament·team·player·manager·award |
| Q1 | 확정(08): `scale`, `seed`, `sizes.{smoke:{train:300,val:50,test:60}, full:{train:5000,val:500,test:500}}`, `qa_type_weights.{single,consolidation,inverse,multi_hop,out_of_scope}` |
| 입력 | `data/reflection_qa/sql_qa.jsonl`(09), `data/reflection_qa/generator_qa.jsonl`(10, 없으면 SQL만으로 진행 + 경고) |

## 3. 산출물
| 경로 | 내용 |
|---|---|
| `data/splits/train.jsonl` | `{"messages":[{"role":"user","content":Q},{"role":"assistant","content":A}]}` 한 줄당 1개. 다른 키 없음(FR-11, 근거 문서 미포함) |
| `data/splits/val.jsonl` | 동일 형식 |
| `data/reflection_qa/final_qa.jsonl` | 채택 QA(09 형식) + `split: "train"\|"val"` — 추적·학습 val 정확도 원천 |
| `data/reflection_qa/dropped_qa.jsonl` | 제거 QA + `drop_reason` |
| `reports/dataset_stats.json` | 아래 스키마(18 관리자 API가 읽음) |
| `data/splits/train.jsonl.run_meta.json` | 실행 메타(입력 sha256, seed, 설정 — train·val 공통, 02 3.6 위치 규약) |
모두 `atomic_write_*`. **쓰기 순서**: 검사 전부 통과 후 final/dropped → train → val → stats → run_meta. 격리 검사 실패 시 하나도 쓰지 않는다.

`reports/dataset_stats.json` 스키마(v1):
```json
{
  "schema_version": 1,
  "generated_at": "2026-11-28T06:30:00Z",
  "scale": "smoke", "seed": 42,
  "counts": {"train": 312, "val": 48, "test": 50},
  "groups": {"train": 140, "val": 22, "test": 50},
  "by_type": {"train": {"single": 0, "consolidation": 0, "inverse": 0, "multi_hop": 0, "out_of_scope": 0},
              "val": {...}, "test": {...}},
  "by_origin": {"train": {"sql": 0, "generator": 0}, "val": {...}},
  "by_gen_kind": {"train": {"paraphrase": 0, "consolidation": 0, "entity_surfacing": 0, "cross_document": 0}, "val": {...}},
  "type_ratio_target": {"single": 0.35, "consolidation": 0.25, "inverse": 0.15, "multi_hop": 0.20, "out_of_scope": 0.05},   // = qa_type_weights
  "dropped": {"unverified": 0, "exact_duplicate": 0, "near_duplicate": 0, "ambiguous_conflict": 0,
              "ambiguous_pattern": 0, "test_duplicate": 0, "test_blocked": 0},
  "entity_coverage": {"team": {"covered": 0, "total": 0, "ratio": 0.0}, "player": {...}, "manager": {...}, "tournament": {...}},
  "test_isolation": {"group_overlap": 0, "question_overlap": 0, "hop_set_overlap": 0},
  "inputs": {"sql_qa.jsonl": "<sha256>", "generator_qa.jsonl": "<sha256>", "test_files": {"test_single.jsonl": "<sha256>"}}
}
```
- `by_type`의 키는 5개 유형 고정(0 포함). `ratio`는 소수 4자리 반올림, total 0이면 0.0.

## 4. 파일별 시그니처

### `dedup.py`
```python
DROP_REASONS = ("unverified","exact_duplicate","near_duplicate","ambiguous_conflict",
                "ambiguous_pattern","test_duplicate","test_blocked")
def question_key(q: str) -> str
    # norm_text(q)에서 공백·구두점(유니코드 범주 P*)·"?" 제거
def dedup(qas: list[dict], *, tests: list[dict], groups: TestGroups,
          ambiguous_patterns: list[str], near_dup_threshold: float) -> tuple[list[dict], list[dict]]
    # 반환 (kept, dropped[각 행에 drop_reason]). 입력 정렬: origin(sql 먼저) → id. 규칙 순서:
    # 1 unverified: verified != True
    # 2 test_blocked: is_blocked(groups, group_id, [h["group_id"] for h in hops]) — 같은 relation+subject 또는 차단 hop 집합(08 4장)
    # 3 test_duplicate: question_key ∈ {question_key(t.question) for t in tests}
    # 4 ambiguous_pattern: 질문에 ambiguous_patterns 부분 문자열(기본 = 10의 REFERENTIAL_PATTERNS와 동일 목록)
    # 5 ambiguous_conflict: 같은 question_key인데 norm_text(answer)가 다른 행이 2개 이상 → 그 key의 행 전부
    # 6 exact_duplicate: 같은 question_key·같은 answer → 첫 행만 보관
    # 7 near_duplicate: **같은 group_id 안에서만** rapidfuzz fuzz.ratio(question_key)≥threshold 인 뒤 행 제거
    #   (그룹 간 근사 비교는 하지 않음 — "2014년 우승국"/"2018년 우승국"처럼 연도만 다른 질문이 지워지는 것을 방지)
```

### `split.py`
```python
def register(subparsers) -> None
def run(args) -> int     # 아래 stats.py의 cmd_split 위임
class IsolationError(Exception):
    def __init__(self, report: dict): ...   # report = {"group_overlap":[...], "question_overlap":[...], "hop_set_overlap":[...]}
def split_groups(qas: list[dict], *, val_fraction: float, seed: int) -> dict[str, str]
    # group_id -> "train"|"val". qa_type별(그룹 대표 qa_type = 그룹 첫 행)로:
    # 그룹 id 정렬 → Random(seed).shuffle → 누적 QA 수가 round(유형 QA 수 × val_fraction)에 도달할 때까지 val에 배정, 나머지 train.
    # 그룹은 절대 쪼개지 않음. 유형의 그룹이 1개면 train.
def val_fraction_from(sizes_cfg: dict) -> float   # val / (train + val)
def check_isolation(assigned: list[dict], tests: list[dict], groups: TestGroups) -> dict
    # {"group_overlap": n(group_id ∈ groups.group_ids), "question_overlap": n, "hop_set_overlap": n(frozenset(hop gids) ∈ blocked_hop_sets)}; 하나라도 >0 이면 IsolationError(상위 20개 id 포함)
```

### `export.py`
```python
def to_messages(qa: dict) -> dict   # {"messages":[user=question, assistant=answer]} 만
def export_split(assigned: list[dict], splits_dir: Path) -> dict[str, int]  # train/val jsonl 원자적 쓰기, 개수 반환
```

### `stats.py`
```python
def entity_coverage(train_qas: list[dict], entities: list[dict]) -> dict
    # 타입별 total = entity_names의 타입별 id 수, covered = train QA의 subject·hops[].subject 값(team_id, player_id, manager_id, award_id, year→`WC-{y}`)에 나타난 id 수
def build_stats(*, assigned, dropped, tests, entities, cfg, inputs: dict[str, Path], isolation: dict) -> dict  # 3장 스키마
def cmd_split(args) -> int
    # footmemo split [--scale smoke|full]  — 경로는 get_paths()만 사용(사본 실험은 FOOTMEMO_ROOT, 02 3.2)
    # 종료 코드: 0 정상, 1 IsolationError(파일 미생성, 위반 목록 출력), 2 입력 누락 (02 EXIT 코드 규약; 3은 GPU 락 전용)
```

`configs/qa_generation.yaml` 추가 절:
```yaml
split:
  near_dup_threshold: 95
  ambiguous_patterns: ["그 대회", "그 선수", "그 팀", "이 팀", "이 대회", "이 선수", "해당 대회", "해당 선수", "위 경기"]
```

## 5. 엣지케이스
- `generator_qa.jsonl` 없음 → SQL만으로 진행(경고), `by_origin.generator=0`.
- 결과 train 수가 목표(scale)와 다름 → 경고만(데이터를 늘리지 않음). 차이는 stats에 counts로 드러남.
- 그룹 크기 편차로 val이 목표보다 커질 수 있음(그룹 비분할 우선).
- 테스트 셋 파일·`test_groups_{scale}.json` 없음 → 종료 2(08 선행 강제).
- 같은 입력·seed → train/val 파일 바이트 동일.
- `dedup` 3번(test_duplicate)으로 이미 제거하므로 `check_isolation.question_overlap`은 정상 경로에서 0 — 0이 아니면 코드 버그 신호로 중단.
- 09·10이 08 규약(`make_group_id`)을 쓰므로 같은 의미의 QA는 같은 group_id → dedup 2번에서 제거된다. `check_isolation`은 그 뒤의 안전망이며 0이 아니면 중단(NFR-11).

## 6. 실패 모드와 복구
| 실패 | 감지 | 동작 | 복구 |
|---|---|---|---|
| test 교집합 > 0 | `check_isolation` | 종료 코드 1, **학습 파일·stats 미생성**, 이전 파일 유지 | QA/테스트 정의 수정 후 재실행(arch 9장) |
| 입력 누락 | 존재 검사 | 종료 코드 2 | 09/10 실행 |
| 쓰기 중 중단 | — | 파일별 원자적 쓰기. 일부 파일만 새것일 수 있음 → run_meta가 마지막이므로 run_meta 입력 해시와 불일치로 탐지 | 재실행(결정적) |

## 7. 완료 기준 (DoD)
1. `pytest tests/test_split.py` 통과.
2. 실데이터 smoke: `footmemo split --scale smoke` → 로그에 `test isolation: group_overlap=0 question_overlap=0 hop_set_overlap=0`, `train.jsonl`/`val.jsonl`/`reports/dataset_stats.json` 생성.
3. stats `counts.train` == `train.jsonl` 줄 수, `by_type.train` 합 == `counts.train`.
4. `train.jsonl` 각 줄 키가 `messages` 하나, 역할 순서 user→assistant.
