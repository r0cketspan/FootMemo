# 14-executive — 엔티티 스냅·Executive 루프 (스펙)

- 트랙: W · 의존: 04(llm 래퍼), 06(`entity_names.json` 형식), 02(Memory API 계약·설정)
- 관련 ID: FR-20, FR-21, FR-23, FR-04, D15, D22, A4, A5, U-11
- 브랜치: `task/14-executive`
- 생성 파일: `src/footmemo/entities/__init__.py`, `src/footmemo/entities/snap.py`, `src/footmemo/executive/__init__.py`, `src/footmemo/executive/memory_client.py`, `src/footmemo/executive/loop.py`, `configs/executive.yaml`, `configs/prompts/executive/v1.md`, `tests/test_executive.py`
- import 규칙(02 AST 테스트 대상): `entities`·`executive`는 `torch`/`transformers`/`footmemo.canonical`/`openai`를 import하지 않는다. (`footmemo.db.models` 상수 import는 허용 — SQLAlchemy만 끌어옴)
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
질문 → (LLM) 엔티티 식별 JSON + 하위 질의 → rapidfuzz 스냅 → Memory 호출 → (LLM) 추가 질의 판단 → 최대 3라운드·60초 → (LLM) 한국어 종합. 모든 실패는 예외가 아니라 `status="uncertain"` + 사유 6종 중 하나로 반환(FR-21, NFR-10). 단계마다 trace를 남긴다(FR-23). 웹(15)과 평가(21 E/F)가 같은 코드를 쓰며 `MemoryClient` 구현만 다르다.

## 2. 의존 인터페이스
| ID | 시그니처 | 상태 |
|---|---|---|
| C1 | `load_config("executive") -> dict`, `load_prompt("executive", version) -> str`; `get_settings().memory_url`(기본 `http://127.0.0.1:8001`) | 확정(02) |
| C2 | `get_paths().entity_names` | 확정(02) |
| C7 | `footmemo.memory.schemas`: `MEMORY_QUERY_PATH`, `MEMORY_HEALTH_PATH`, `MemoryQueryRequest`, `MemoryQueryResponse(answer, model_version)`, `MemoryHealthResponse(status, model_version)` (torch 없이 import) | 확정(02) |
| D0 | `footmemo.db.models.UNCERTAIN_REASONS`, `TRACE_KINDS` — 값 고정 상수(03 2.2). 14는 이를 import해 사용(중복 정의 금지) | 확정(03) |
| L1 | `LLMClient.chat(*, purpose, messages, model=None, max_tokens=512, temperature=0.0, seed=None, ref_type=None, ref_id=None, deadline=None) -> LLMResult`, `chat_json(*, …, json_schema, schema_name, …, deadline=None) -> LLMResult`(`data` 채움). `deadline`은 `time.monotonic()` 기준 절대 시각 | 확정(04) |
| L2 | `LLMResult(text, data, input_tokens, output_tokens, cost_usd, usage_id, model, latency_ms, attempts)`; `LLMCallError`(재시도 후 최종 실패 — timeout 여부 속성 없음), `LLMResponseFormatError(result)`; `CostCapExceeded`(`footmemo.llm.cost`) | 확정(04) |
| K3 | `entity_names.json` = `{"schema_version":1, "dataset_version", "entities":[{"id","type","name"}]}`, type ∈ `tournament, team, player, manager, award`, 동명이인 포함 | 확정(06 5장) |

## 3. 설정 `configs/executive.yaml`
```yaml
model: gpt-4o-mini
prompt_version: v1
mode: iterative            # iterative = 실험군 F(웹 서비스 모드) / single = 실험군 E
max_iterations: 3          # 라운드 수 상한 (D15)
timeout_sec: 60            # 전체 마감 (D15)
max_sub_queries_per_round: 3
single_mode_max_sub_queries: 1   # E = Memory 호출 1회(코디네이터 확정)
memory_timeout_sec: 20     # Memory 1회 호출 상한(남은 시간과 min)
llm_timeout_sec: 20        # LLM 1회 호출 상한(남은 시간과 min)
min_call_budget_sec: 2     # 남은 시간이 이보다 작으면 다음 호출을 시작하지 않고 timeout
temperature: 0.0
max_tokens: {plan: 500, judge: 400, synthesize: 600}
snap:
  threshold: 88            # rapidfuzz WRatio 0~100. 초기값 — U-11 실측(06 이름 목록) 후 조정
  limit: 3
```

## 4. 파일별 시그니처

### 4.1 `entities/snap.py`
```python
ENTITY_TYPES = ("tournament", "team", "player", "manager", "award")   # = 06 export_names.ENTITY_TYPES (import해 사용)
@dataclass(frozen=True)
class EntityName: id: str; type: str; name: str
def load_entity_names(path: Path | None = None) -> list[EntityName]     # 기본 get_paths().entity_names, doc["entities"] 사용. 형식 위반(entities 없음·키 누락) → ValueError
@dataclass(frozen=True)
class SnapResult:
    input: str; type_hint: str | None
    matched: bool
    canonical_name: str | None
    entity_ids: tuple[str, ...]      # 동명이인이면 2개 이상(U-11) — 이름은 하나라 질의에는 영향 없음
    score: float
    candidates: tuple[tuple[str, float], ...]   # 상위 limit개 (name, score)
class EntitySnapper:
    def __init__(self, names: list[EntityName], threshold: float, limit: int = 3): ...
    def snap(self, name: str, type_hint: str | None = None) -> SnapResult
        # 1) casefold+NFKD 악센트 제거 정확 일치 → score 100
        # 2) 아니면 rapidfuzz.process.extract(name, choices, scorer=fuzz.WRatio, processor=utils.default_process, limit)
        #    choices = type_hint ∈ ENTITY_TYPES 면 그 타입 이름, 아니면 전체(중복 이름은 1개로 합침)
        # 3) top score ≥ threshold → matched. 동점이면 이름 사전순 첫째(결정적)
        # 4) 빈 문자열 → matched=False, score 0
```

### 4.2 `executive/memory_client.py`
```python
class MemoryUnavailable(Exception):
    def __init__(self, reason: str): ...   # reason: "connect_error" | "timeout" | "http_<status>" | "bad_response"
class MemoryClient(Protocol):
    def query(self, question: str, *, timeout: float) -> MemoryQueryResponse: ...
    def health(self, *, timeout: float = 2.0) -> bool: ...
class HttpMemoryClient:
    def __init__(self, base_url: str, *, client: httpx.Client | None = None): ...
    # query: POST {base}/api/v1/memory/query json={"question": q}, timeout=timeout
    #   httpx.ConnectError→connect_error, httpx.TimeoutException→timeout, 비2xx→http_<code>(500 cuda_oom 포함), 스키마 불일치→bad_response
    # health: GET …/health 200 & status=="ok" → True, 그 외/예외 → False (예외 전파 안 함)
class FakeMemoryClient:
    def __init__(self, answers: dict[str, str] | Callable[[str], str] | None = None, *,
                 model_version: str = "fake-memory", fail: str | None = None, delay: float = 0.0,
                 sleep: Callable[[float], None] = time.sleep): ...
    calls: list[str]
    # fail 지정 시 MemoryUnavailable(fail). dict에 없는 질문 → "모르겠습니다."
```
21의 in-process 클라이언트는 이 `MemoryClient` 프로토콜을 구현한다(전달 사항).

### 4.3 `executive/loop.py`
```python
from footmemo.db.models import UNCERTAIN_REASONS, TRACE_KINDS   # 03 상수
UNCERTAIN_MESSAGES: dict[str, str] = {
  "memory_unavailable": "지식 모델(Memory)에 연결할 수 없어 답변하지 못했습니다. 잠시 후 다시 시도해 주세요.",
  "timeout": "제한 시간(60초) 안에 답변을 완성하지 못했습니다.",
  "cost_cap": "외부 API 비용 한도에 도달해 답변할 수 없습니다.",
  "openai_error": "외부 언어 모델 호출에 실패해 답변하지 못했습니다.",
  "executive_parse_error": "질문 분석 결과를 해석하지 못해 답변하지 못했습니다."}
  # iteration_limit은 고정 문구 대신 종합 답변(불확실성 표시 포함)을 그대로 사용
PLAN_SCHEMA: dict    # {entities:[{name:str,type:str}], sub_queries:[str]} — strict(required 전부, additionalProperties false)
JUDGE_SCHEMA: dict   # {sufficient:bool, next_sub_queries:[str]}

@dataclass
class TraceStep: step_no: int; kind: str; payload: dict; latency_ms: int
@dataclass
class ExecutiveResult:
    status: str                      # "answered" | "uncertain"
    uncertain_reason: str | None
    answer: str
    trace: list[TraceStep]
    memory_calls: int
    iterations: int                  # 실행된 라운드 수
    input_tokens: int; output_tokens: int; cost_usd: float   # 이 질문의 LLM 합계
    latency_ms: int
    memory_model_version: str | None # 마지막 Memory 응답의 model_version
    executive_model: str
    prompt_version: str
    mode: str
    entities: list[dict]             # SnapResult 요약(검증 16의 근거 검색 입력)

@dataclass(frozen=True)
class ExecutiveConfig: ...           # 3장 yaml, from_dict(모르는/누락 키 → ValueError)
def load_executive_config(path: Path | None = None) -> ExecutiveConfig
def load_executive_prompts(version: str) -> dict[str, str]   # load_prompt("executive", version)를 "## system" "## plan" "## judge" "## synthesize"로 분할
def parse_plan(data: dict) -> Plan       # chat_json 결과 data 내용 검증: sub_queries strip 후 비어있지 않은 문자열 ≥1, entities 각 name 비어있지 않음 — 위반 → PlanParseError
def parse_judge(data: dict) -> Judge     # sufficient bool, next_sub_queries 문자열 리스트 — 위반 → PlanParseError
def apply_snaps(sub_queries: list[str], snaps: list[SnapResult]) -> list[str]
    # matched이고 input != canonical_name 인 경우 sub_query 안의 input 문자열(대소문자 무시)을 canonical_name으로 치환

class Executive:
    def __init__(self, llm: LLMClient, memory: MemoryClient, config: ExecutiveConfig, *,
                 snapper: EntitySnapper | None, prompts: dict[str, str] | None = None,
                 clock: Callable[[], float] = time.monotonic): ...
    def run(self, question: str) -> ExecutiveResult
```

`Executive.run` 절차(`deadline = clock() + timeout_sec`; 매 호출 전 `remaining = deadline - clock()`, `remaining < min_call_budget_sec` → timeout 종료):
1. **plan**: `llm.chat_json(purpose="executive", messages=[system, plan(question)], json_schema=PLAN_SCHEMA, schema_name="executive_plan", max_tokens=plan, temperature, deadline=time.monotonic() + min(llm_timeout_sec, remaining))` → `parse_plan(result.data)`. `LLMResponseFormatError` 또는 `PlanParseError`면 **1회 재요청**(같은 메시지 + assistant 원문(`exc.result.text` 또는 JSON) + user "위 형식의 JSON만 다시 출력") → 또 실패 → `executive_parse_error`. trace `entity_plan` {entities, sub_queries, raw_retry: bool}.
2. **snap**: snapper가 있으면 엔티티마다 `snap(name, type)`. trace `entity_snap` {results:[{input, matched, canonical_name, score, entity_ids}], unmatched:[input…]} — 미매칭은 원문 그대로 통과, payload `unmatched`에 남기고 웹이 "엔티티 미매칭"으로 표시(FR-23). snapper None → trace `entity_snap` {skipped:true}. `apply_snaps`로 하위 질의 치환.
3. **라운드 r = 1..R** (R = `max_iterations`, single 모드는 1):
   - 이번 라운드 질의 = (r=1: plan.sub_queries, r>1: judge.next_sub_queries) 중 이미 물은 질의 제외, 앞에서 `max_sub_queries_per_round`개(single 모드는 `single_mode_max_sub_queries`).
   - 각 질의: trace `sub_query` {round, query} → `memory.query(q, timeout=min(memory_timeout_sec, remaining))` → trace `memory_answer` {round, query, answer, model_version}. `MemoryUnavailable` → trace `error` {stage:"memory", reason} 후 `memory_unavailable` 종료.
   - single 모드: judge 없이 종합으로.
   - iterative: **judge** 호출(`chat_json`, `JUDGE_SCHEMA`, schema_name `"executive_judge"`, 1회 재요청 규칙 동일) → trace `judge` {round, sufficient, next_sub_queries}. sufficient → 종합. 아니고 r == R → `iteration_limit` 플래그 후 종합. `sufficient=false`인데 next가 비었으면 `iteration_limit` 플래그 후 종합(6절).
4. **synthesize**: `llm.chat(purpose="executive", messages=[system, synthesize(question, qa_pairs, iteration_limit_flag)], max_tokens=synthesize, deadline=…)` → 한국어 답변. iteration_limit이면 프롬프트에 "정보가 불충분하면 확실한 부분과 불확실한 부분을 구분해 표시" 지시. trace `final` {answer}.
5. status: iteration_limit 플래그면 `uncertain(iteration_limit)` + 종합 답변, 아니면 `answered`.

예외 → 사유 매핑(어느 단계든, 종료 시 trace `error` {stage, reason, message} 추가):
| 예외/조건 | 사유 | answer |
|---|---|---|
| `CostCapExceeded` | cost_cap | 고정 문구 |
| `LLMCallError` & 예외 시점 `deadline - clock() ≤ min_call_budget_sec` (04는 deadline 경과 시 남은 시도 없이 LLMCallError) | timeout | 고정 문구 |
| `LLMCallError` 그 밖 | openai_error | 고정 문구 |
| 마감 도달(호출 전 검사) | timeout | 고정 문구 |
| `PlanParseError`/`LLMResponseFormatError` 2회 | executive_parse_error | 고정 문구 |
| `MemoryUnavailable` | memory_unavailable | 고정 문구 |
| 그 외 예외 | **잡지 않음**(버그 — 15에서 500. 사유 집합 FR-21을 넓히지 않음) | — |
- LLM 토큰·비용은 실패 호출 포함 누적(래퍼가 failed는 0원 기록).
- `latency_ms` = 전체 경과, 각 TraceStep `latency_ms` = 그 단계 호출 시간(로컬 단계 0).

## 5. 프롬프트 `configs/prompts/executive/v1.md` (요지)
- `## system`: 월드컵 질의 조정자. 지식은 Memory 모델 답변만 근거로 사용, 스스로 아는 사실로 답을 보충하지 않는다(MeMo 조건).
- `## plan`: 입력 `$question`. 출력 JSON만: `entities`(선수·팀·국가·감독·대회를 **영문 canonical 표기**로, type), `sub_queries`(Memory에 보낼 짧은 한국어 질문, 고유명사는 영문, 각 질문이 한 사실만 묻고 독립적으로 이해되게 — 학습 QA 분포와 일치, D22).
- `## judge`: `$question`, `$qa_pairs` → JSON `sufficient`, `next_sub_queries`(이전 답을 이용한 후속 질의, 예: 2018 우승국=France → "France의 2022년 월드컵 최종 성적은?").
- `## synthesize`: `$question`, `$qa_pairs`, `$limit_note` → 자연스러운 한국어 최종 답변(고유명사는 영문 그대로 둬도 됨), Memory 답이 "모르겠다"·상충하면 불확실성 명시.
- 치환은 `string.Template.substitute`. 버전 변경은 새 파일.

## 6. 엣지케이스
- plan의 `sub_queries`가 빈 배열 → PlanParseError(재요청 대상).
- 하위 질의 중복(대소문자·공백만 다름) → 한 번만 호출.
- judge가 `sufficient=false`인데 `next_sub_queries`가 빈 배열(라운드가 남았는데 더 물을 것이 없음) → 그 시점에 종합하고 `iteration_limit` 플래그를 켠다(답은 있으나 불충분 = 6개 사유 중 가장 가까운 것). 사유 의미를 넓히는 해석이므로 결정 필요 항목으로 보고.
- 엔티티 0개 → 스냅 생략, trace `entity_snap` {results:[], unmatched:[]}.
- `FakeMemoryClient(delay)` + 가짜 clock으로 마감 초과 재현.
- Memory 답변 언어/형식은 그대로 전달(후처리 없음).

## 7. 실패 모드와 복구
4.3 매핑 표 = 사용자에게 보이는 동작. 복구: OpenAI 장애는 다음 요청부터 자동, cost_cap은 사용자 결정(D2), 파싱 오류는 프롬프트 v2, Memory는 `scripts/run_memory.sh` 재기동, 스냅 임계값은 `configs/executive.yaml`(U-11). kill-switch 없음(A12).

## 8. 완료 기준 (DoD)
1. `pytest tests/test_executive.py` 통과 — 가짜 llm + `FakeMemoryClient`로 **6개 uncertain 사유 전부 재현**, 스냅 매칭/미매칭 trace, E/F 모드 차이.
2. 02 import 규칙 테스트 통과(entities·executive에 torch/canonical/openai import 없음).
3. 프롬프트 v1 4개 섹션, 설정 파일 로드.
