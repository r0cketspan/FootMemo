# 10-generator-qa — Generator QA(표현 다양화·관계형) (스펙)

- 트랙: D · 의존: 09(SQL QA·verify 계약), 04(llm 래퍼), 07(지식 문서), 08(테스트 보호)
- 관련 ID: FR-09, FR-07, FR-12, FR-13, NFR-07, D1, D22
- 브랜치: `task/10-generator-qa`
- 생성 파일: `src/footmemo/synthesis/generator.py`, `configs/prompts/generator/v1.md`, `tests/test_generator.py`
- 수정 파일: `src/footmemo/cli.py`(`COMMAND_MODULES`에 `"footmemo.synthesis.generator"` 한 줄 추가 — `gen-qa` 명령 등록), `configs/qa_generation.yaml`(`generator:` 절 추가만)
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
09의 검증된 SQL QA를 입력으로 gpt-4o-mini(purpose `qa_gen`)에게 **질문 표현 변형**과 **관계형 QA**(Consolidation·Entity Surfacing·Cross-document)를 만들게 하고, 결과를 09 `verify_qa`로 **SQL 재검증**해 통과분만 남긴다. 중단 후 재실행 시 이미 끝난 작업은 다시 호출하지 않는다.

WMP 5단계와의 대응(지어내지 않기 위해 명시):
| WMP 단계 | 이 프로젝트 구현 |
|---|---|
| Fact Extraction | 09 SQL 템플릿 |
| Consolidation | `consolidation` 작업 |
| Verification ("독립 질문으로 수정 + 정답 검증") | (a) 모든 생성 프롬프트에 "맥락 없이 이해되는 독립 질문" 규칙, (b) 지시어 패턴(`그 대회`, `그 선수`, `이 팀` 등) 탐지 시 폐기, (c) 09 `verify_qa` SQL 재검증. **별도 LLM 작업 종류를 두지 않음** |
| Entity Surfacing | `entity_surfacing` 작업 |
| Cross-document Synthesis | `cross_document` 작업 |

## 2. 의존 인터페이스
| ID | 모듈 | 시그니처 | 상태 |
|---|---|---|---|
| C1·C2·C3·C6 | common | 09 spec 2절과 동일. 추가: `append_jsonl(path, rows: Iterable[dict]) -> int`(flush+fsync, 꼬리 복구), `load_prompt(kind, version) -> str` | 확정(02) |
| C8 | `footmemo.cli` | 모듈 계약 `register(subparsers)` + `run(args) -> int`, `COMMAND_MODULES`에 `"footmemo.synthesis.generator"` 추가. 명령 `gen-qa`는 10 소유 | 확정(02) |
| L1 | `footmemo.llm.client` | `get_llm_client() -> LLMClient`(캐시 없음); `LLMClient.chat_json(*, purpose, messages, json_schema, schema_name, model=None, max_tokens=512, temperature=0.0, seed=None, ref_type=None, ref_id=None, deadline=None) -> LLMResult` | 확정(04) |
| L2 | `footmemo.llm.client` | `LLMResult(text, data, input_tokens, output_tokens, cost_usd, usage_id, model, latency_ms, attempts)`; `LLMCallError`(재시도 후 최종 실패), `LLMResponseFormatError(result)`(JSON 불가 — 비용은 committed) | 확정(04) |
| L3 | `footmemo.llm.cost` | `CostCapExceeded`(exit_code 4), `estimate_input_tokens(messages) -> int`, `load_pricing() -> Pricing`, `Pricing.price(model)`, `cost_usd(price, in, out)` | 확정(04) |
| W1 | `footmemo.wiki.render` | `parse_document(text) -> (front_matter, body)`; `data/documents/index.json` `{documents:[{document_id, entity_type, title, path}]}` | 07 3.3·4장 |
| S1 | 09 `synthesis.verify` | `resolve_relation, ResolvedRelation, RelationNotFound, verify_qa, NameIndex, load_name_index, find_entity_mentions, norm_text, REFUSAL_TEXT` | 09 spec |
| S2 | 09 `synthesis.sql_qa.run_sql_stage(*, scale)` | | 09 spec |
| T1 | 08 `synthesis.test_set`: `make_group_id(relation_key, subject)`, `load_test_groups(scale) -> TestGroups`, `is_blocked(groups, group_id, hop_group_ids)`, `load_qa_config()` | | 08 4·7장 |
| D1 | `data/reflection_qa/sql_qa.jsonl` | 09 레코드 형식 | 09 spec |

## 3. 산출물
| 경로 | 내용 | 쓰기 |
|---|---|---|
| `data/reflection_qa/generator_results.jsonl` | **작업(job) 1개 = 1줄**. 재개 기준 파일 | 작업 완료마다 `append_jsonl(path, [line])` |
| `data/reflection_qa/generator_qa.jsonl` | results에서 `kept` 항목만 펼친 QA(09 형식) | 실행 끝에 원자적 전체 쓰기 |
| `data/reflection_qa/generator_qa.jsonl.run_meta.json` | 실행 메타 + 프롬프트 경로·sha256, 작업 수, 호출·토큰·비용 합계, 폐기 사유별 개수 | 원자적 |

results 한 줄:
```json
{"job_id":"para:g_3f2a9c0d11ab4e57","kind":"paraphrase","status":"ok","prompt_version":"v1",
 "input_tokens":412,"output_tokens":96,"cost_usd":0.00012,"error":null,
 "items":[{"qa":{...09 형식...},"kept":true,"reasons":[]},
          {"qa":{...},"kept":false,"reasons":["missing_name:Lionel Messi"]}]}
```
- `status`: `ok`(파싱 성공) | `invalid`(`LLMResponseFormatError` 또는 `validate_items` 위반; 재호출 안 함, `--retry-invalid`로만 재실행). **API 오류(`LLMCallError`)는 기록하지 않음** → 다음 실행이 자동 재시도.
- 같은 `job_id`가 여러 줄이면 **마지막 줄**이 유효(`--retry-invalid` 결과가 덮음).

생성 QA 레코드(09 형식 + 추가):
- `id`: `gq-` + sha1(`job_id#i`)[:10] (결정적)
- `origin: "generator"`, `gen_kind`, `parent_ids: [sq-...]`, `prompt_version`
- paraphrase: 부모의 `relation_key`·`subject`·`group_id`·`hops`·`answers`를 **그대로 상속**(08 4장 규약)
- 관계형: `hops` = 작업의 구성 relation 목록(08 5장 형식 `{relation_key, subject, group_id, answer}`), `relation_key = f"compose.{kind}"`, `subject = {}`, `group_id = make_group_id(f"compose.{kind}:" + "+".join(sorted(hop group_ids)), {})` — hop 집합마다 유일·결정적. 테스트 차단은 `is_blocked(groups, group_id, hop_group_ids)`(08 `blocked_hop_sets` 포함)
- `qa_type`: paraphrase=부모, consolidation→`consolidation`, entity_surfacing→`inverse`, cross_document→`multi_hop` (08 `qa_type_weights` 키)
- `answer`: paraphrase는 **부모 answer 그대로**(질문만 변형 — 정답 오염 방지), 관계형은 모델 출력
- `verified`: `verify_qa` 결과

## 4. 파일별 시그니처 — `src/footmemo/synthesis/generator.py`
```python
GEN_KINDS = ("paraphrase", "consolidation", "entity_surfacing", "cross_document")
REFERENTIAL_PATTERNS: tuple[str, ...] = ("그 대회", "그 선수", "그 팀", "이 팀", "이 대회", "이 선수", "해당 대회", "해당 선수", "위 경기")

@dataclass(frozen=True)
class GenJob:
    job_id: str                 # "para:<부모 group_id>" | "cons:<group_id>" | "surf:<group_id>" | "xdoc:<group_id>"
                                # 의미 기반(순번 sq-id 아님) → smoke→full 확대(23) 시 같은 의미의 완료 작업만 재사용
    kind: str
    hops: tuple[tuple[str, dict], ...]   # (relation_key, subject). paraphrase는 부모 relation 1개
    parents: tuple[dict, ...]   # 부모 SQL QA(관계형은 사실별 대표 QA, 없으면 빈 튜플)
    n_items: int                # 요청 문항 수

def plan_jobs(sql_qa: list[dict], conn, cfg: dict, *, seed: int,
              groups: TestGroups) -> list[GenJob]
    # 결정적. paraphrase: 모든 SQL QA(out_of_scope 포함) × 1작업, n_items=cfg.paraphrases_per_qa
    # 관계형: 아래 조합 규칙으로 후보 → 정렬 → Random(seed) shuffle → kind별 cfg.relational[scale][kind]개
    # is_blocked(groups, group_id, hop_group_ids)인 후보는 계획 단계에서 제외
def load_done_job_ids(results_path: Path, *, retry_invalid: bool) -> set[str]
    # read_jsonl(깨진 마지막 줄 무시) → 마지막 줄 기준 status ok(+invalid, retry_invalid=False일 때)
ITEMS_SCHEMA: dict   # {"type":"object","properties":{"items":{"type":"array","items":{"type":"object","properties":{"question":{"type":"string"},"answer":{"type":"string"}},"required":["question","answer"],"additionalProperties":false}}},"required":["items"],"additionalProperties":false}  (04 chat_json strict)
def load_prompts(version: str) -> dict[str, str]
    # load_prompt("generator", version) 텍스트를 "## <name>" 헤더로 분할: system, paraphrase, consolidation, entity_surfacing, cross_document
    # 누락 섹션 → ValueError
def render_messages(job: GenJob, rels: list[ResolvedRelation], docs: DocIndex, prompts: dict) -> list[dict]
    # string.Template.substitute 사용(JSON 중괄호 충돌 방지). 변수: $n_items, $facts_json, $parent_question, $parent_answer, $doc_excerpts
    # doc_excerpts: rels의 source_ids(= 07 document_id)를 index.json에서 찾아 parse_document 본문 최대 2개, 각 1500자 절단(근거 제공용, 정답 판정은 SQL)
class DocIndex:   # index.json 로드 + document_id → 본문(지연 읽기). 파일 없으면 빈 인덱스 + 경고
def validate_items(data: dict, n_items: int) -> list[dict]
    # result.data["items"] — 1개 이상, 각 question·answer strip 후 비어있지 않음, n_items 초과분은 앞에서 n개만. 위반 → GenOutputError
def check_item(job: GenJob, item: dict, *, rels: list[ResolvedRelation], conn, names: NameIndex,
               groups: TestGroups) -> tuple[dict, list[str]]
    # QA 레코드 구성 후 폐기 사유 리스트 반환(빈 리스트 = 보관). 순서대로 모두 검사:
    #  "referential"            질문에 REFERENTIAL_PATTERNS 포함
    #  "missing_name:<n>"       고유명사 영문 유지 검사(5절)
    #  "same_as_parent"         paraphrase에서 norm_text(question) == norm_text(부모 question)
    #  "test_blocked"           is_blocked(groups, group_id, hop_group_ids)
    #  verify_qa 오류 코드들    (missing_atom/foreign_year/foreign_name/not_refusal/empty)
def run_jobs(jobs, *, llm, conn, names, docs, prompts, groups, results_path: Path,
             max_consecutive_errors: int, max_tokens: int) -> RunStats
    # 순차 실행. 작업마다: render → llm.chat_json(purpose="qa_gen", messages, json_schema=ITEMS_SCHEMA, schema_name="qa_items",
    #  max_tokens, ref_type="gen_job", ref_id=job_id) → validate_items(LLMResponseFormatError·GenOutputError → status invalid) → check_item → append_jsonl(results_path, line)
    # CostCapExceeded → 즉시 중단(StopReason.cost_cap), 이미 append된 작업은 보존
    # LLMCallError → 기록 없이 다음 작업, 연속 max_consecutive_errors회면 중단(StopReason.api_errors)
def flatten_kept(results_path: Path, planned_job_ids: set[str]) -> list[dict]   # **이번 계획에 있는** job_id만, job_id별 마지막 줄의 kept 항목, id 정렬(이전 규모의 계획 밖 작업 제외)
def register(subparsers) -> None   # footmemo gen-qa [--stage sql|generator|all (기본 all)] [--scale smoke|full] [--dry-run] [--retry-invalid] [--max-jobs N]
def run(args) -> int
    # all = 09 run_sql_stage(rejected>0이면 중단) → generator. sql = 09만. generator = sql_qa.jsonl 필요
    # 종료 코드: 0 정상, 1 API 연속 오류 중단, 2 입력 누락, 4 비용 하드캡(02 EXIT_COST_CAP)
```

관계형 후보 조합 규칙(SQL 사실에서만 만든다):
| kind | 사실 조합 | 고유성 조건 |
|---|---|---|
| consolidation | `{tournament.winner{y}, tournament.host{y}}`, `{tournament.runner_up{y}, tournament.host{y}}` / `{team.result{y,t}, team.manager{y,t}}`는 09 Q_TEAM_MANAGER_RESULT와 같은 hop 집합이므로 **제외** | — |
| entity_surfacing | `{player.goals_in_tournament{y,p}, player.team_in_tournament{y,p}}` — "y년 n골을 넣은 <team> 선수"처럼 특징으로 묻고 답은 선수 | (year, team, goals)가 유일한 선수만 |
| cross_document | `{tournament.winner{y1}, tournament.runner_up{y2}}` (y1≠y2 — 08 `compare.winner_runner_up` 테스트의 hop 집합이면 `is_blocked`로 제외) / `{team.result{y1,t}, team.result{y2,t}}` (같은 팀 다른 대회) | — |

`configs/qa_generation.yaml` 추가 절(기본값):
```yaml
generator:
  model: gpt-4o-mini
  prompt_version: v1
  paraphrases_per_qa: 2
  max_tokens: 600
  max_consecutive_errors: 5
  relational:
    smoke: {consolidation: 30, entity_surfacing: 20, cross_document: 30}
    full:  {consolidation: 600, entity_surfacing: 300, cross_document: 500}
```
(규모값은 초기 제안. smoke 예상: SQL 150 + 변형 ≤300 + 관계형 ≤80 → 11의 중복 제거 후 train 200~500 목표. 실측은 22.)

`--dry-run`: 계획된 미완료 작업 수(kind별), 예상 입력 토큰(`estimate_input_tokens(render 결과)` 합)·출력 상한(`max_tokens × 작업 수`)·예상 비용(`cost_usd(load_pricing().price(model), …)`)만 출력, 호출 0회, 파일 미변경. 22·23에서 비용 승인용.

## 5. 고유명사 영문 유지 검사 (FR-07, D22)
- 기준 이름 집합 `required`:
  - paraphrase: `find_entity_mentions(부모 question)` — 부모 질문에 나온 영문 이름은 변형 질문에도 **원표기 그대로** 있어야 함.
  - 관계형: 각 `ResolvedRelation`의 subject 엔티티 이름(질문 대상), 그리고 답이 엔티티인 경우 정답 이름은 answer에.
- 판정: `norm_text(name)`이 `norm_text(question+answer)`의 부분 문자열인지. 없으면 `missing_name:<name>`(한글 음차 "메시" 등으로 바뀐 경우 탐지).
- 한글 음차 자체는 별도 사전 없이 위 규칙으로만 잡는다(한국어 고유명사 매핑은 범위 밖 — requirements 4장).

## 6. 프롬프트 `configs/prompts/generator/v1.md` (요지 — 본문은 구현 시 작성)
- `## system`: 월드컵 QA 작성자. 출력은 JSON `{"items":[{"question","answer"}]}`만. 규칙: 본문 한국어, 선수·팀·국가·감독 이름은 **주어진 영문 표기 그대로**(번역·음차 금지), 주어진 사실 밖 정보 추가 금지, 맥락 없이 이해되는 독립 질문(연도·대회 명시), 지시어 금지.
- `## paraphrase`: 부모 질문·답변을 주고 의미가 같은 질문 `$n_items`개(어순·어휘 다양화). answer는 부모 답 복사.
- `## consolidation` / `## entity_surfacing` / `## cross_document`: `$facts_json`(relation_key, subject, answers, 이름)과 `$doc_excerpts`를 주고 `$n_items`개(기본 1). 답변에 각 사실의 핵심 값(이름·숫자·라벨)을 모두 포함하라고 지시(09 `missing_atom` 규칙과 정합).
- 프롬프트 파일 sha256을 run_meta에 기록(NFR-03). 수정은 `v2.md` 새 파일로(기존 버전 불변).

## 7. 엣지케이스
- 재실행: `load_done_job_ids`로 완료 작업 건너뜀 → **같은 job_id로 두 번 호출하지 않음**.
- 마지막 줄 깨짐(전원 차단): 그 작업만 미완료로 보고 재호출.
- `n_items`보다 많은 항목 반환 → 앞에서 n개만 사용. 0개 → invalid.
- 부모 SQL QA가 out_of_scope → paraphrase 정답은 REFUSAL_TEXT 유지, verify의 `not_refusal` 규칙 적용.
- 문서 없음(07 미실행/불일치) → doc_excerpts 빈 문자열로 진행(경고 1회). 정답 판정은 SQL이므로 품질만 영향.
- sql_qa.jsonl 없음 & `--stage generator` → 종료 코드 2.
- 프롬프트 버전 변경 후 재실행: job_id는 같으므로 기존 완료분은 이전 버전으로 남는다. 새 버전 전체 재생성은 results 파일을 사용자가 옮긴 뒤 실행(에이전트가 삭제하지 않음).

## 8. 실패 모드와 복구
| 실패 | 감지 | 동작 | 복구 |
|---|---|---|---|
| OpenAI 장애/429 | `LLMCallError` | 해당 작업 미기록, 연속 5회면 중단(종료 코드 1) | 재실행(완료분 건너뜀) |
| 비용 하드캡 | `CostCapExceeded` | 즉시 중단, 메시지 + `footmemo cost report` 안내(종료 코드 4) | 사용자 캡 결정(D2) |
| 모델 JSON 불량 | `LLMResponseFormatError`·`GenOutputError` | `status=invalid` 기록(재호출 비용 방지) | `--retry-invalid` |
| 검증 실패 | `check_item` 사유 | 항목 `kept=false`로 보존(추적 가능) | 프롬프트 v2 |
| 중간 중단 | — | results는 작업 단위 append, generator_qa.jsonl은 이전 파일 유지 | 재실행 |
웹 경로와 무관한 오프라인 CLI. kill-switch 없음(architecture.md A12).

## 9. 완료 기준 (DoD)
1. `pytest tests/test_generator.py` 통과 — 가짜 llm으로 계획→호출→검증→append→재개→flatten 전체 흐름.
2. `footmemo gen-qa --stage generator --dry-run --scale smoke` 가 호출 없이 작업 수·예상 비용 출력(실데이터 전제, 실호출은 22).
3. 프롬프트 v1 파일 존재, 5개 섹션.
4. `generator_qa.jsonl` 모든 행 `verified=true`, 관계형 행 `group_id`가 4장 compose 규칙과 일치, 변형 행 `relation_key`·`subject`·`group_id` == 부모, 어떤 행도 `is_blocked` 아님.
