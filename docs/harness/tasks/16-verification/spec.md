# 16-verification — 근거 검색·AI 1차 검증 (스펙)

- 트랙: W · 의존: 15(채팅 저장·라우트), 06(Canonical 조회), 07(지식 문서), 04(llm 래퍼), 09(사실 해석기·이름 탐지 — `synthesis.verify`)
- 관련 ID: FR-27, D8, D19, NFR-10, A6
- 브랜치: `task/16-verification`
- 생성 파일: `src/footmemo/retrieval/__init__.py`, `retrieval/evidence.py`, `src/footmemo/verification/__init__.py`, `verification/verifier.py`, `verification/runner.py`, `configs/prompts/verifier/v1.md`, `tests/test_verification.py`
- 수정 파일: `src/footmemo/api/routes/chat.py`(저장 직후 검증 등록 — 추가만), `src/footmemo/cli.py`(`verify` 등록)
- import 규칙: `retrieval`·`verification`은 torch/transformers/openai import 금지(02). `canonical`·`synthesis.verify` import는 허용(arch 2장 규칙 2는 executive·memory만 금지).
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
채팅 응답이 나간 뒤 BackgroundTasks로, 질문·답변·trace에서 엔티티를 찾아 **지식 문서 + Canonical 사실**을 근거로 모으고, gpt-4o-mini(purpose `verify`)가 라벨 4종(정답/오답/근거없음/부분정답, D19)과 근거를 낸다. 결과는 `verifications`에 기록(pending→done/failed). 검증 실패는 채팅 응답에 영향이 없고, `footmemo verify --pending`으로 다시 돌린다. AI 라벨은 관리자 라벨과 분리 보존.

## 2. 의존 인터페이스
| ID | 시그니처 | 상태 |
|---|---|---|
| C1·C2 | `load_prompt("verifier", version)`; `get_paths()` → `.canonical_db`, `.documents`, `.entity_names` | 확정(02) |
| C8 | CLI 모듈 계약 `register`/`run`, 명령 `verify`는 16 소유, `COMMAND_MODULES`에 `"footmemo.verification.runner"` 추가 | 확정(02) |
| D1 | `footmemo.db.models`: `Verification`(chat_log_id unique, created_at, status, ai_label, ai_rationale, evidence JSON, ai_prompt_version, ai_verified_at, admin_label, admin_note, admin_user_id, reviewed_at, error), `ChatLog`, `ChatTraceStep`, 상수 `VERIFICATION_STATUSES`, `VERIFICATION_LABELS`(`correct, incorrect, unsupported, partial`), `VERIFICATION_LABELS_KO`, `utcnow()`; `db.session.get_sessionmaker()` | 확정(03) |
| L1·L2 | `LLMClient.chat_json(*, purpose, messages, json_schema, schema_name, max_tokens, temperature, ref_type, ref_id) -> LLMResult(data…)`, `LLMCallError`, `LLMResponseFormatError`, `CostCapExceeded`, `get_llm_client()` | 확정(04) |
| K1 | `canonical.db.connect_ro()`, `queries.list_tournaments`, `queries.document_id(kind, *keys)` | 확정(06) |
| S1 | 09 `synthesis.verify`: `resolve_relation, ResolvedRelation, RelationNotFound, NameIndex, load_name_index, find_entity_mentions, extract_years` | 09 spec |
| W1 | 07 `wiki.render.parse_document(text) -> (front_matter, body)`, `data/documents/index.json` `{documents:[{document_id, entity_type, title, path}]}` | 확정(07) |
| K3 | `entity_names.json` `{"entities":[{"id","type","name"}]}` (type에 award 포함) | 확정(06) |
| 15 | `api/routes/chat.py`의 `chat()`에 `background_tasks: BackgroundTasks` 인자, `save_chat`가 chat_id 반환, `deps.get_session_factory_dep()` | 15 spec |

## 3. 라벨 저장값 (계약 — 18·20과 공유)
| DB `ai_label`/`admin_label` 값 | 화면 표시(D19) |
|---|---|
| `correct` | 정답 |
| `incorrect` | 오답 |
| `unsupported` | 근거없음 |
| `partial` | 부분정답 |
`verifications.status` ∈ `pending`·`done`·`failed`(arch 6장). 저장 코드·한국어 표시는 **03 spec 2.2에서 확정**(`VERIFICATION_LABELS`, `VERIFICATION_LABELS_KO`) — 16은 상수를 import해 사용하고 새로 정의하지 않는다. 18의 `PUT …/verification {label}`도 같은 코드를 받아야 함.

검증 대상: `chat_logs.status == "answered"` 또는 `uncertain_reason == "iteration_limit"`(실제 종합 답이 있는 경우). 나머지 uncertain(고정 안내 문구)은 **검증하지 않고 verification 행도 만들지 않는다** — 고정 문구를 검증하면 비용만 들고 라벨 분포를 오염시킴. FR-27 "모든 채팅 답변"의 해석 — **사용자 결정 D25로 확정**(requirements.md). 관리자 화면은 이런 채팅을 verify_status `not_applicable`, "불확실(사유)"로 표시(18·20).

## 4. 파일별 시그니처

### 4.1 `retrieval/evidence.py`
```python
@dataclass(frozen=True)
class EvidenceDoc: document_id: str; entity_type: str; excerpt: str     # 본문 앞 max_chars
@dataclass(frozen=True)
class EvidenceFact: relation_key: str; subject: dict; group_id: str; answers: tuple[str, ...]; source_ids: tuple[str, ...]
@dataclass
class Evidence:
    entities: list[str]; years: list[int]
    documents: list[EvidenceDoc]; facts: list[EvidenceFact]
    def to_json(self) -> dict      # verifications.evidence 저장 형식(5절)
    def is_empty(self) -> bool

class EvidenceIndex:
    def __init__(self, names: NameIndex, entities: list[dict], doc_index: dict): ...
        # name → entity ids(동명이인 복수), entity id → type, document_id → index.json 항목(path)
    @classmethod
    def load(cls) -> "EvidenceIndex"     # get_paths().entity_names·documents/index.json 로드(파일 없음 → FileNotFoundError)

def collect_evidence(index: EvidenceIndex, conn, *, question: str, answer: str, trace: list[dict],
                     max_docs: int = 5, max_chars: int = 3000, max_facts: int = 20) -> Evidence
```
규칙(결정적):
1. 엔티티 = `entity_snap` trace의 matched `canonical_name` ∪ `find_entity_mentions(question + answer + 모든 memory_answer.answer)`. 등장 순, 중복 제거.
2. 연도 = `extract_years(같은 텍스트)` ∩ Canonical 대회 연도.
3. 사실 후보(08 relation 어휘, `resolve_relation`, 순서대로 `max_facts`까지): 연도 y마다 `tournament.winner`, `tournament.runner_up`, `tournament.host`, `tournament.top_scorer`(09); 팀 t × 연도 y마다 `team.result`, `team.manager`; 선수 p × 연도 y마다 `player.goals_in_tournament`, `player.team_in_tournament`. 연도가 없으면 팀·선수 사실은 모든 대회 연도로 확장하되 `max_facts`로 절단. `RelationNotFound`는 건너뜀.
4. 문서: 후보 document_id = 사실들의 `source_ids` ∪ 엔티티로 만든 06 `document_id`(tournament:WC-{y}, team:WC-{y}:{team_id}, player:{id}, manager:{id}, award:WC-{y}) 중 index.json에 있는 것. 등장 빈도 내림차순 → document_id 사전순, `max_docs`개, 본문은 `parse_document`로 읽어 `max_chars` 절단.
5. 엔티티 0·연도 0 → 빈 Evidence(검증은 진행 — LLM이 대개 `근거없음`).

### 4.2 `verification/verifier.py`
```python
LABELS_KO_TO_CODE = {ko: code for code, ko in VERIFICATION_LABELS_KO.items()}   # 03 상수에서 파생
VERDICT_SCHEMA: dict  # {label: enum[정답,오답,근거없음,부분정답], rationale: str, evidence_refs: [str]} strict
class VerifierParseError(ValueError): ...
@dataclass(frozen=True)
class VerifierOutput: label: str; rationale: str; evidence_refs: list[str]; input_tokens: int; output_tokens: int; cost_usd: float
def load_verifier_prompt(version: str = "v1") -> dict[str, str]     # load_prompt("verifier", version)를 "## system", "## user"로 분할
def parse_verdict(data: dict) -> tuple[str, str, list[str]]
    # result.data 검증: label = 한글 4종 또는 코드 4종(공백 제거 후 매핑), rationale 비어있지 않은 str, evidence_refs 문자열 리스트. 그 외 → VerifierParseError
def verify_answer(llm, *, question: str, answer: str, evidence: Evidence, prompt: dict,
                  chat_log_id: int, max_tokens: int = 500) -> VerifierOutput
    # llm.chat_json(purpose="verify", messages=[...], json_schema=VERDICT_SCHEMA, schema_name="verdict", max_tokens, temperature=0.0,
    #               ref_type="chat_log", ref_id=str(chat_log_id))  — LLMResponseFormatError는 VerifierParseError로 변환
    # evidence_refs 값은 "doc:<document_id>" | "fact:<group_id>" 형식만 남김(그 외 버림)
```

### 4.3 `verification/runner.py`
```python
PROMPT_VERSION = "v1"
def is_verifiable(chat: ChatLog) -> bool     # 3장 대상 규칙
def enqueue(session, chat_log_id: int) -> bool
    # 대상이면 Verification(status="pending") insert(이미 있으면 그대로) → True, 비대상 → False
def run_verification(chat_log_id: int, *, session_factory, llm=None, index: EvidenceIndex | None = None,
                     conn_factory=connect_ro) -> str
    # 반환 최종 status. **예외를 밖으로 던지지 않는다**(BackgroundTasks) — 모든 예외는 failed + error 기록 + logger.exception
    # session_factory 기본 = 03 get_sessionmaker()
    # 1) 새 세션. chat 없음 → "skipped". 비대상 → "skipped"(행 안 만듦). 행 없으면 pending으로 생성
    # 2) status == "done" → "done" 반환(중복 실행 방지, 재비용 없음)
    # 3) index None → EvidenceIndex.load (실패 → failed, error="evidence_index: <msg>")
    # 4) collect_evidence (예외 → failed, error="evidence: <msg>")
    # 5) verify_answer: CostCapExceeded → failed "cost_cap"; LLMCallError → failed "openai_error: <msg>"; VerifierParseError → failed "parse_error: <msg>"
    # 6) 성공: ai_label, ai_rationale, evidence=Evidence.to_json() + {"evidence_refs":…}, ai_prompt_version, ai_verified_at=UTC now, status="done", error=None
    # admin_label·admin_note·admin_user_id·reviewed_at은 **절대 수정하지 않음**
def select_pending(session, limit: int | None) -> list[int]
    # 대상 chat 중 (verification 행 없음) ∪ (status ∈ {pending, failed}), chat id 오름차순
def verify_pending(*, limit: int | None = None, session_factory=None, llm=None) -> dict[str, int]
    # 순차 run_verification, {"done":n,"failed":n,"skipped":n}; failed 중 error=="cost_cap"이면 즉시 중단
def register(subparsers) -> None
def run(args) -> int      # = cmd_verify
def cmd_verify(args) -> int
    # footmemo verify --pending [--limit N] | --chat-id ID
    # 종료 코드: 0(전부 done/skipped), 1(failed 존재), 4(cost_cap 중단)
```

### 4.4 `api/routes/chat.py` 수정(추가만)
`save_chat` 직후:
```python
try:
    if enqueue(db, chat_id):
        background_tasks.add_task(run_verification, chat_id, session_factory=get_session_factory_dep())
except Exception:
    logger.exception("verification enqueue failed chat_id=%s", chat_id)   # 응답에 영향 없음
```
`enqueue`가 실패해 행이 없어도 `select_pending`이 "행 없음"을 포함하므로 CLI로 복구된다. 응답 본문·상태 코드는 변하지 않는다.

## 5. `verifications.evidence` JSON 형식
```json
{"entities":["France","Argentina"],"years":[2022],
 "documents":[{"document_id":"tournament:WC-2022","entity_type":"tournament","chars":3000}],
 "facts":[{"relation_key":"tournament.winner","subject":{"year":2022},"group_id":"g_…","answers":["Argentina"],"source_ids":["tournament:WC-2022"]}],
 "evidence_refs":["fact:g_…","doc:tournament:WC-2022"]}
```
문서 본문은 저장하지 않음(document_id로 재현). 18 상세 화면이 그대로 표시.

## 6. 프롬프트 `configs/prompts/verifier/v1.md` (요지)
- `## system`: 월드컵 답변 검증자. **주어진 근거만** 사용(자체 지식 금지). 라벨 정의: 정답=근거와 모든 핵심 사실 일치 / 오답=근거와 모순되는 사실 포함 / 근거없음=근거로 확인 불가 / 부분정답=일부 맞고 일부 틀리거나 누락. 고유명사는 영문, 본문은 한국어일 수 있음.
- `## user`: `$question`, `$answer`, `$facts`(`fact:<group_id>` · relation_key · subject · answers), `$documents`(id + 발췌). JSON만 출력 `{"label","rationale","evidence_refs"}`.
- `string.Template.substitute`. 버전 변경은 새 파일 + `PROMPT_VERSION` 변경.

## 7. 엣지케이스
- 같은 chat에 BackgroundTasks와 CLI가 동시 실행 → 둘 다 LLM 호출 가능(드묾, 단일 사용자). 먼저 끝난 결과가 done, 나중 것은 2단계 재확인 없이 덮어씀 → 덮어쓰기 전에 `status == "done"`이면 결과 버림(커밋 직전 재조회).
- 서버 재시작으로 BackgroundTasks 유실 → pending 잔존 → CLI.
- `--chat-id`가 done이면 재검증하지 않음(재검증 기능 없음 — 범위 밖).
- Canonical·문서 파일이 없으면 모든 검증이 failed("evidence_index") → 06/07 실행 후 CLI.
- 라벨 파싱에서 모델이 `"정답 "` 등 공백 → strip 처리.

## 8. 실패 모드와 복구 (arch 9장)
| 실패 | 감지 | 보이는 동작 | 복구 |
|---|---|---|---|
| OpenAI 실패·캡 | 예외 | 채팅 응답 영향 없음, 검증 `failed`(error 기록) | `footmemo verify --pending` |
| 근거 검색 예외 | 예외 | 동일 | 06/07 산출물 확인 후 CLI |
| 서버 재시작 | `pending` 잔존 | 관리자 "미검증" | CLI |
| enqueue 실패 | 로그 | 행 없음(미검증) | CLI가 "행 없음" 포함 |
kill-switch 없음(A12). 검증 비용은 하드캡 공유(D2) — 캡 근처에서는 웹 Executive와 경쟁하므로 cost_cap 시 CLI가 즉시 중단.

## 9. 완료 기준 (DoD)
1. `pytest tests/test_verification.py` 통과 — 가짜 llm으로 pending→done/failed, CLI 재실행, 라벨 4종 파싱, 채팅 무영향.
2. `pytest tests/test_api_chat.py`(15) 회귀 통과.
3. 수동: 채팅 1회 후 `verifications` 행이 done(또는 failed + error)으로 바뀜, `footmemo verify --pending` 재실행 시 failed가 done으로.
