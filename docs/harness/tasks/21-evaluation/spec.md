# 21-evaluation 스펙 — 오프라인 평가·리포트

- 트랙: E / 브랜치: `task/21-evaluation` / 의존: 08(테스트 셋), 13(모델 로드·생성 함수), 14(Executive·스냅·MemoryClient), 07(지식 문서), 04(llm 래퍼), 02(락·io·runmeta)
- 관련 ID: FR-18, FR-31~33, FR-36, FR-04(A 이름 목록 미사용), D3, D23, A11, NFR-13, NFR-02, NFR-03
- GPU / API / 수동: **GPU**(Qwen 계열 그룹) / **API**(A·H·E·F·채점, 실행 시) / — (단위테스트는 가짜만)
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
격리된 test 셋으로 6개 실험군을 같은 조건에서 실행하고 FR-31 지표를 계산해 `reports/eval/<run_id>/`에 **완료 시에만 원자적으로** 기록한다. 18·20이 이 형식을 읽는다(FR-36).

| 그룹 | 정의 | Memory | 이름 목록(스냅) | 측정 모드 |
|---|---|---|---|---|
| `A` | gpt-4o-mini 단독 답변 | — | **미사용**(FR-04) | `api` |
| `QWEN_BASE` | 베이스 Qwen 단독(`generate(question)`) | 어댑터 없음 | 미사용 | `in-process` |
| `QWEN_FT` | 학습본 Qwen 단독 | 어댑터 | 미사용 | `in-process` |
| `E` | Executive 단일 질의 모드 | 어댑터, in-process `MemoryClient` | 사용 | `in-process-memory+api` |
| `F` | Executive 반복 모드(≤3회, 60초 = 웹 서비스 설정) | 어댑터, in-process | 사용 | `in-process-memory+api` |
| `H` | gpt-4o-mini + 정답 근거 지식 문서 제공(Oracle) | — | 미사용 | `api` |

범위 밖: B·C·D·G(D3), Update Cost(FR-31 제외), 평가 재개(resume) 기능, 웹 HTTP 경로 latency 측정(D23).

## 2. 의존 인터페이스 (상위 spec 대조 완료)
| 출처 | 가정 |
|---|---|
| 08 테스트 셋 | `data/splits/test_{scale}.jsonl`(08 5장): `id, group_id, relation_key, subject, template_id, test_type(single·obscure·multi_hop·out_of_scope), qa_type(single·multi_hop·out_of_scope; obscure→single), question, answer, answers(list), answerable(bool), oos_kind, source_ids(document_id 목록), hops, dataset_version`. 답변 불가 = `answerable == false`. 덜 알려진 문항 = `test_type == "obscure"`. 범위 밖 정의(이 데이터셋 2002~2022 남자 대회 밖)를 리포트에 명시 |
| 07 지식 문서 | `data/documents/index.json`(`document_id → path`) + `wiki.render.parse_document`. H는 테스트 항목 `source_ids`(06 `document_id` 형식 = 07 문서 ID)를 index.json에서 직접 찾음 |
| 13 `footmemo.memory.model` | `MemoryModel.load(base_model, adapter_path, gen: GenerationConfig)`, `.generate(question) -> str`, `.version`(property). 베이스 모델 ID = `load_config("training")["model_name"]`, `GenerationConfig(max_new_tokens=get_settings().memory_max_new_tokens)` |
| 14 `footmemo.executive` | `MemoryClient.query(question, *, timeout) -> MemoryQueryResponse(answer, model_version)`, 실패 `MemoryUnavailable(reason)`. `load_executive_config(path=None) -> ExecutiveConfig`(`mode`, `max_iterations`, `timeout_sec`, `max_sub_queries_per_round`, `single_mode_max_sub_queries`, `snap.threshold`), `Executive(llm, memory, config, *, snapper, prompts=None, clock=…).run(question) -> ExecutiveResult(status, uncertain_reason, answer, trace, memory_calls, iterations, input_tokens, output_tokens, cost_usd, latency_ms, …)`. 스냅 = `EntitySnapper(load_entity_names(path), threshold, limit)` |
| 04 `footmemo.llm` | `LLMClient.chat(*, purpose, messages, max_tokens, ref_type, ref_id, deadline, …) -> LLMResult(text, data, input_tokens, output_tokens, cost_usd, usage_id, model, latency_ms, attempts)`, `chat_json(*, …, json_schema, schema_name) -> LLMResult`, 예외 `LLMError`(기반) · `LLMCallError` · `LLMResponseFormatError`, `CostCapExceeded`(llm.cost). `usage_summary(session_factory, pricing, since=None, until=None)` |
| 02 | `acquire_gpu_lock(owner) -> GpuLock`(`release()`) 또는 `gpu_lock(owner)` 컨텍스트, 실패 `GpuLockError`(exit 3). `atomic_write_json`, `collect_run_meta` + `write_run_meta(out_dir, meta)`, `set_seed(42)`(torch가 이미 import된 경우만 torch 시드 — 모델 로드 후 호출), `get_paths()`(`.eval_reports`, `.splits`, `.documents`, `.memory_models`, `.experiments`, `.entity_names`), CLI `register`+`run` |
| 12 | `experiments/<train_run_id>/summary.json`의 `train_runtime_sec`, `peak_vram_mib` → 21 리포트의 `build_cost.train_time_sec`, `peak_vram_mb.train`에 옮겨 적음(값은 MiB) |
| 08 설정 | `load_qa_config()["scale"]`(smoke·full) → 테스트 파일 `test_{scale}.jsonl`, 리포트 `test_set.scale` |

**purpose 태깅·호출 수 집계**: E/F의 Executive 호출이 `executive`가 아닌 `eval`로 기록되도록, 21은 `LLMClient`를 감싸는 `EvalLLM` 프록시를 Executive에 주입한다(14 수정 불필요). 전제: 14가 `chat`/`chat_json` 메서드만 쓴다(가정).

program_list 미기재 수정 파일: `src/footmemo/cli.py`(`eval` 명령 등록 1줄).

## 3. 파일별 시그니처

### `src/footmemo/evaluation/groups.py`
```python
GROUPS = ("A", "QWEN_BASE", "QWEN_FT", "E", "F", "H")
GPU_GROUPS = {"QWEN_BASE", "QWEN_FT", "E", "F"}
ADAPTER_GROUPS = {"QWEN_FT", "E", "F"}

@dataclass(frozen=True)
class TestItem: id: str; group_id: str; question: str; gold: list[str]; qa_type: str; test_type: str; source_ids: list[str]; answerable: bool   # gold = answers (answerable=False면 [])
@dataclass
class Prediction: text: str; status: str = "answered"; uncertain_reason: str | None = None
    memory_calls: int = 0; iterations: int = 0; error: str | None = None

def parse_groups(arg: str) -> list[str]           # "A,E" → 정해진 실행 순서(A,H,QWEN_BASE,QWEN_FT,E,F)로 정렬, 미지원/중복 → ValueError
def load_test_items(glob_pattern: str, limit: int | None) -> list[TestItem]   # 파일명·줄 순서 고정, limit은 앞에서 N개
def build_oracle_index(documents_dir: Path) -> dict[str, Path]          # index.json: document_id → 문서 경로(07)
def oracle_context(item: TestItem, index, *, max_docs: int, max_chars: int) -> str  # 근거 없음 → "" (H는 그대로 진행, 리포트 oracle_missing 카운트)

class EvalLLM:                                     # 04 LLMClient 프록시
    def __init__(self, inner, *, ref_id: str): ...
    def chat(self, *, purpose, messages, **kw)        # 04 키워드 전용. purpose를 "eval"로 바꾸고 ref_type="eval_run", ref_id 지정해 위임, 카운터 누적
    def chat_json(self, *, purpose, messages, json_schema, schema_name, **kw)   # 동일
    counters: dict  # {"calls", "input_tokens", "output_tokens", "cost_usd"}
    def reset(self) -> dict                        # 현재 카운터 반환 후 0으로

def answer_direct(llm: EvalLLM, item, cfg) -> Prediction        # A: 질문만 전달, 이름 목록·문서 없음
def answer_oracle(llm: EvalLLM, item, context: str, cfg) -> Prediction   # H
def answer_qwen(model, item) -> Prediction                       # QWEN_BASE / QWEN_FT
def answer_executive(executive, item) -> Prediction              # E / F (ExecutiveResult → Prediction)
```

### `src/footmemo/evaluation/inprocess_client.py`
```python
class InProcessMemoryClient:                       # 14 MemoryClient 프로토콜 구현
    def __init__(self, generate_fn: Callable[[str], str], model_version: str): ...
    def query(self, question: str, *, timeout: float) -> MemoryQueryResponse
    def health(self, *, timeout: float = 2.0) -> bool   # 항상 True
        # generate_fn 예외(CUDA OOM 등) → MemoryUnavailable로 변환. timeout은 선점 불가하므로 무시(Executive 전체 예산이 상한)
    calls: int
```
torch를 import하지 않는다(테스트에서 가짜 generate_fn 주입).

### `src/footmemo/evaluation/metrics.py` (순수 함수, 결정적)
```python
def normalize_answer(s: str) -> str   # NFKC → lower → 유니코드 구두점(P*) 공백 치환 → 공백 축약 → strip
def exact_match(pred: str, golds: list[str]) -> float          # any(normalize(pred) == normalize(g)) → 1.0/0.0
def token_f1(pred: str, golds: list[str]) -> float             # 공백 토큰 기준 SQuAD식 F1, golds 중 최대
SET_SPLIT_RE = r"[,;/\n]|\s및\s|\sand\s"
def set_f1(pred: str, golds: list[str]) -> float | None        # len(golds) < 2 → None. pred를 SET_SPLIT_RE로 분할·정규화한 집합 vs golds 정규화 집합의 F1
def mean_or_none(xs: Iterable[float | None]) -> float | None   # None 제외 평균, 빈 경우 None
def p95(xs: Sequence[float]) -> float | None                   # nearest-rank: sorted, idx=ceil(0.95n)-1 (18과 동일)
def aggregate_group(rows: list[dict]) -> dict                  # 4절 groups.<G> 필드 계산
```
지표 정의:
- `em`, `token_f1`: 전 문항 평균(답변 불가 문항 포함 — 정답 문자열이 "답변 불가" 류로 정의된 경우 08 정의를 따름).
- `set_f1`: gold 2개 이상 문항만, `set_f1_n` 함께 기록.
- `multihop_acc`: `qa_type == "multi_hop"` 문항의 `judge_correct` 평균, `multihop_n`.
- `unsupported_claim_rate`: 답변 가능 문항의 `Σclaims_unsupported / Σclaims_total`(0이면 None).
- `abstention_acc`: 답변 불가 문항의 `judge_abstained` 평균, `abstention_n`.
- `latency_ms_mean`, `latency_ms_p95`: 그룹 답변 함수 호출 전후 `time.perf_counter()` 벽시계(채점 시간 제외).
- `api_calls`, `input_tokens`, `output_tokens`, `cost_usd`: 그룹 답변 단계의 EvalLLM 카운터(채점 제외). 채점 비용은 `judge_cost_usd`로 별도.
- `errors`(예외로 답 없는 문항 수), `judge_failures`.

### `src/footmemo/evaluation/judge.py`
```python
JUDGE_SCHEMA = {"correct": bool, "abstained": bool, "claims_total": int, "claims_unsupported": int, "rationale": str}
@dataclass
class JudgeResult: correct: bool | None; abstained: bool | None; claims_total: int | None; claims_unsupported: int | None; rationale: str | None; failed: bool
def load_judge_prompt(path: Path) -> tuple[str, str]           # (prompt_version, 본문) — 파일명 v1 → "judge/v1"
def judge(llm: EvalLLM, item: TestItem, prediction: str, evidence: str, prompt: str, *, max_tokens: int) -> JudgeResult
    # prediction.strip() == "" → LLM 호출 없이 correct=False, abstained=True, claims 0
    # chat_json 결과 스키마 불일치 → 1회 재요청 → 실패 시 failed=True(필드 None). LLMError도 failed=True
    # CostCapExceeded는 잡지 않고 전파(평가 중단)
```
`evidence` = gold 답 목록 + H와 같은 oracle_context(근거 문서). `configs/prompts/judge/v1.md`: 질문·정답·근거·예측을 받아 위 JSON만 출력, 판정 기준(의미상 정답 일치, 고유명사 영문/한국어 표기 차이는 동일로 간주, 근거에 없는 사실 주장 수 세기, "모른다/정보 부족" = abstained) 명시.

### `src/footmemo/evaluation/report.py`
```python
PER_QUESTION_FIELDS = ["run_id","group","question_id","group_id","qa_type","answerable","question","gold","prediction",
  "status","uncertain_reason","latency_ms","em","token_f1","set_f1","judge_correct","judge_abstained",
  "claims_total","claims_unsupported","judge_failed","api_calls","input_tokens","output_tokens","cost_usd",
  "memory_calls","iterations","error"]
def tmp_dir_for(reports_eval_dir: Path, run_id: str) -> Path     # reports/eval/.<run_id>.tmp
def write_report(reports_eval_dir: Path, run_id: str, summary: dict, rows: list[dict], run_meta: dict) -> Path
    # 최종 디렉터리가 이미 있으면 FileExistsError(덮어쓰기 금지)
    # tmp에 summary.json·per_question.csv(utf-8, 헤더 PER_QUESTION_FIELDS)·run_meta.json 작성 → os.rename(tmp, final)
```

### `src/footmemo/evaluation/runner.py`(신규, program_list에는 CLI 진입이 명시 안 됨 — 실행 조립용으로 추가)
```python
def run_evaluation(*, groups: list[str], cfg: EvalConfig, run_id: str, adapter_path: str | None,
                   train_run_id: str | None, llm, model_loader: Callable[[str | None], Any],
                   executive_factory: Callable[[str, EvalLLM, Any], Any], snapper, oracle_index,
                   reports_eval_dir: Path, vram_probe: Callable[[], float | None] | None = None,
                   release_model: Callable[[Any], None] | None = None) -> Path
def cmd_eval(args) -> int
def register_cli(subparsers) -> None
```
- 실행 순서: A → H → QWEN_BASE(베이스 로드 → 실행 → 해제) → QWEN_FT·E·F(어댑터 로드 1회 공유) — 8GB에서 모델 동시 2개 적재 금지.
- 문항마다 답변 직후 채점(같은 EvalLLM, 카운터를 judge 구간에서 분리).
- `vram_probe`: 실제 실행 시 `torch.cuda.reset_peak_memory_stats()` → 그룹 종료 후 `torch.cuda.max_memory_allocated()/2**20`(runner 내부 지연 import; 단위테스트는 None 주입 → null 기록).
- `set_seed(42)`. Executive·채점 temperature는 04/14 설정을 따름(평가용 별도 값 없음 — FR-33 동일 생성 설정).
- `cmd_eval` 인자: `--groups`(필수, 콤마), `--adapter PATH`, `--train-run-id ID`(어댑터 미지정 시 `models/memory/<id>/adapter` 사용 + Build Cost·학습 VRAM 연결), `--run-id`(기본 `eval-<UTC %Y%m%d-%H%M%S>`), `--limit N`, `--config configs/evaluation.yaml`.
- 시작 시 검사(실패 시 exit 2, API 호출 전): 어댑터 필요 그룹인데 어댑터 경로 없음, 테스트 파일 0개, 최종 리포트 디렉터리 이미 존재, `.tmp` 디렉터리 이미 존재(이전 실패 잔존 — 사용자에게 확인·정리 요청).
- GPU 그룹 포함 시 **API 호출 전에** `acquire_gpu_lock("eval")` 획득(실패 시 즉시 종료 — Memory 서버 중지 안내).
- 콘솔 진행 표시: `[group] i/N` + 누적 비용.

### `configs/evaluation.yaml`
```yaml
test_glob: data/splits/test_{scale}.jsonl   # {scale} = 08 load_qa_config()["scale"]
documents_dir: data/documents
executive_config: configs/executive.yaml
entity_names: data/processed/entity_names.json
answer_max_tokens: 512
prompt_version: v1
prompts:
  direct_system: "월드컵(2002~2022) 질문에 한국어로 짧게 답하라. 모르면 모른다고 답하라."
  oracle_system: "아래 근거 문서만 사용해 한국어로 짧게 답하라. 근거에 없으면 모른다고 답하라.\n\n{context}"
oracle: {max_docs: 5, max_chars_per_doc: 4000}
judge: {prompt_path: configs/prompts/judge/v1.md, max_tokens: 300}
groups:
  E: {mode: single}
  F: {mode: iterative}      # 나머지(max_iterations 3, timeout 60)는 executive.yaml 값 그대로
```

## 4. 리포트 형식 (`reports/eval/<run_id>/summary.json`, schema_version 1) — 18·20 계약
```json
{
  "schema_version": 1, "run_id": "eval-20261201-101500",
  "created_at": "2026-12-01T10:15:00Z", "finished_at": "2026-12-01T11:02:13Z",
  "test_set": {"files": ["data/splits/test_single.jsonl"], "sha256": "<연결 해시>", "n_questions": 30,
               "n_answerable": 28, "n_multihop": 6, "scale": "smoke", "limit": null},
  "groups": {"A": {"n": 30, "em": 0.1, "token_f1": 0.3, "set_f1": null, "set_f1_n": 0,
                   "multihop_acc": 0.5, "multihop_n": 6, "unsupported_claim_rate": 0.2,
                   "abstention_acc": 1.0, "abstention_n": 2, "latency_ms_mean": 900.0, "latency_ms_p95": 1500.0,
                   "api_calls": 30, "input_tokens": 3000, "output_tokens": 900, "cost_usd": 0.001,
                   "errors": 0, "judge_failures": 0, "oracle_missing": null}},
  "measurement_mode": {"A": "api", "QWEN_BASE": "in-process", "QWEN_FT": "in-process",
                       "E": "in-process-memory+api", "F": "in-process-memory+api", "H": "api"},
  "entity_normalization": {"A": false, "QWEN_BASE": false, "QWEN_FT": false, "E": true, "F": true, "H": false},
  "iteration_budget": {"E": {"mode": "single", "max_iterations": 1, "max_sub_queries_per_round": 1, "timeout_sec": 60},
                       "F": {"mode": "iterative", "max_iterations": 3, "max_sub_queries_per_round": 3, "timeout_sec": 60}},
  "models": {"executive": "gpt-4o-mini", "judge": "gpt-4o-mini", "memory_base_version": "...", "memory_ft_version": "...",
             "adapter_path": "models/memory/<id>/adapter"},
  "build_cost": {"qa_gen_cost_usd_cumulative": 1.23, "train_run_id": "...", "train_time_sec": 1800.0, "data_gen_time_sec": null},
  "peak_vram_mb": {"train": 6100.0, "inference": {"QWEN_BASE": 1500.0, "QWEN_FT": 1600.0, "E": 1600.0, "F": 1650.0}},
  "judge_cost_usd": 0.01, "total_cost_usd": 0.05,
  "prompt_versions": {"judge": "judge/v1", "eval": "v1", "executive": "<14 프롬프트 버전>"},
  "notes": ["엔티티 표기 정규화 사용(E/F)", "Latency: Qwen·E·F는 in-process Memory 호출 기준(웹 HTTP 경로보다 낮을 수 있음)"]
}
```
(수치는 형식 예시이며 실측값이 아니다.) 값이 없으면 `null`. `per_question.csv`는 `PER_QUESTION_FIELDS` 순서. `run_meta.json`은 02 runmeta(데이터·프롬프트·설정·라이브러리 버전, git 해시, seed).

## 5. 엣지케이스
- 실행 그룹 일부만(`--groups A`) → summary.groups에 A만, GPU 락 미획득.
- Executive가 `uncertain` → prediction = answer(빈 문자열이면 abstained 처리), status·사유 기록.
- MemoryUnavailable(OOM) → E/F는 Executive가 uncertain 반환(14 동작). QWEN 단독 그룹에서 생성 예외 → 해당 문항 error 기록, 다음 문항 계속. 같은 그룹 연속 오류 5건 → 그룹 중단 + 리포트 미작성 + exit 1(GPU 상태 이상 신호).
- H에서 근거 문서 0개 → 빈 context로 답변, `oracle_missing` 증가.
- `--limit`이 문항 수보다 큼 → 전체.
- 답변 불가 문항이 0개 → abstention_acc null.

## 6. 실패 모드와 복구
| 실패 | 감지 | 동작 | 복구 |
|---|---|---|---|
| GPU 락 보유 중(Memory 서버 기동) | flock 실패 | 즉시 종료, 소유 PID 표시, API 비용 0 | Memory 서버 중지 후 재실행 |
| 비용 하드캡 | CostCapExceeded | 즉시 중단, 리포트 미작성, `.tmp` 디렉터리 남김(조회 대상 아님) | `footmemo cost report` 확인, 캡 상향은 사용자 결정, `.tmp`는 사용자 확인 후 삭제 |
| OpenAI 장애 | LLMError | 해당 문항 error / 채점 failed, 계속 | 재실행(새 run_id) |
| 중간 예외·Ctrl+C | — | 리포트 미작성(원자성), 관리자 화면 미표시 | 재실행 |
| 어댑터 로드 실패 | 13 예외 | 시작 단계 종료 | 경로 확인, 이전 run 어댑터 지정 |
| 롤백 | — | — | 신규 모듈 + cli 등록 1줄 → 커밋 revert. 기존 리포트 디렉터리는 run_id별로 보존 |

## 7. 완료 기준 (DoD)
- [ ] test.md ① 전부 PASS(가짜 llm·가짜 생성 함수·가짜 Executive로 6개 그룹 리포트 생성), 전체 `pytest` 재통과.
- [ ] import 규칙 테스트 통과: `evaluation`의 `openai` 직접 import 없음, `inprocess_client`/`metrics`/`judge`/`report`에 torch import 없음.
- [ ] A 그룹 요청 메시지에 이름 목록 항목·지식 문서 내용이 없음을 테스트로 확인.
- [ ] 리포트가 4절 키를 모두 포함, `.tmp`→최종 rename 확인, 기존 run 덮어쓰기 거부.
- [ ] (22에서) 실제 GPU·API로 smoke 평가 1회 — 이 작업의 DoD에는 포함하지 않음.
