# 19-web-chat 스펙 — Next.js 골격·채팅 화면

- 트랙: W / 브랜치: `task/19-web-chat` / 의존: 15(채팅 API 계약), 01(Node 24 via nvm, `.nvmrc`)
- 관련 ID: FR-22~24, FR-34, D5, D14, A8, U-7
- GPU / API / 수동: — / — / — (브라우저 수동 확인)
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
1. `web/` Next.js 16 App Router + TypeScript 골격(이후 20이 관리자 화면을 얹음).
2. `/` 공개 채팅 화면: 질문 입력 → 답변·상태(불확실 사유)·trace(엔티티 스냅/미매칭 포함) 표시 → 👍/👎 + 코멘트 피드백(재제출 시 갱신).
3. `/api/*` → `http://127.0.0.1:8000` rewrites 프록시(동일 출처). **프록시 타임아웃이 Executive 상한 60초보다 길어야 한다(U-7 확인).**
4. 표시 전용. 비즈니스 로직·검증은 FastAPI(A8). Next API Routes·Server Actions 미사용(stack 3-C).

범위 밖: 대화 저장/히스토리(새로고침 시 사라짐), 스트리밍, 모드 선택 UI(D14), 다국어, 테스트 러너(Playwright/Vitest — stack 9-B).

## 2. 의존 인터페이스 (14·15 spec 대조 완료)
| 출처 | 인터페이스 |
|---|---|
| 15 `POST /api/v1/chat` | 요청 `{question: string}`(strip 후 1~1000자, 위반 422 — 15 3장. 클라이언트도 1000자 제한) → 응답 `{chat_id: number, status: "answered"\|"uncertain", uncertain_reason?: string\|null, answer: string, trace: TraceStep[], latency_ms: number, memory_calls: number}` (arch 7.1) |
| 15 trace 항목 | `{step_no: number, kind: "entity_plan"\|"entity_snap"\|"sub_query"\|"memory_answer"\|"judge"\|"final"\|"error", payload: object, latency_ms: number\|null}` (arch 6장 chat_trace_steps) |
| 14 `entity_snap` payload | `{results: [{input: string, matched: boolean, canonical_name: string\|null, score: number, entity_ids: string[]}], unmatched: string[]}` 또는 스냅 미사용 시 `{skipped: true}` (14 4.3 2단계). 기타 payload: `entity_plan{entities, sub_queries, raw_retry}`, `sub_query{round, query}`, `memory_answer{round, query, answer, model_version}`, `judge{round, sufficient, next_sub_queries}`, `final{answer}`, `error{stage, reason?, message?}`. 알 수 없는 kind/형태는 JSON 원문 접기 표시 |
| 15 `POST /api/v1/chat/{id}/feedback` | `{rating: "up"\|"down", comment?: string}` → `{ok: true}`, 재제출은 갱신 |
| 15 `GET /api/v1/health` | `{status, memory_reachable: boolean}` |
| uncertain_reason 코드 | `memory_unavailable, timeout, iteration_limit, cost_cap, openai_error, executive_parse_error` (arch 3.2) |
| 01 | Node 24(`.nvmrc`), `which node npm`이 `~/.nvm/...` |

## 3. 파일별 시그니처

### 설정
| 파일 | 내용 |
|---|---|
| `web/package.json` | `"private": true`, scripts: `dev`=`next dev`, `build`=`next build`, `start`=`next start`, `lint`=`eslint .`, `typecheck`=`tsc --noEmit`. 의존 버전은 **정확 버전 고정(^·~ 금지)**: `next` 16.4.x(stack_candidates:85 기준 16.4.6, 설치 시 `npm view` 재확인), `react`/`react-dom` 19.x(next peer 범위 내 최신), `tailwindcss`·`@tailwindcss/postcss` 4.3.x, `recharts` 3.11.x(20에서 사용하지만 버전 고정은 여기서), `typescript` 5.x, `eslint` + `eslint-config-next`(next와 같은 버전). `engines.node: ">=24 <25"`. `package-lock.json` 커밋 |
| `web/next.config.ts` | `rewrites()`: `{ source: "/api/:path*", destination: `${process.env.API_ORIGIN ?? "http://127.0.0.1:8000"}/api/:path*` }`. 프록시 타임아웃 설정 = **U-7 확인 후 결정**(후보: `experimental.proxyTimeout: 90_000`). 값은 90초(Executive 60초 + DB 저장·여유) |
| `web/tsconfig.json` | `strict: true`, `paths: {"@/*": ["./*"]}` |
| `web/eslint.config.mjs` | `eslint-config-next` flat config(core-web-vitals + typescript). Next 16에서 `next lint` 제거 여부 **미확인** → `eslint .` 직접 실행 |
| `web/postcss.config.mjs`, `web/app/globals.css` | Tailwind 4 (`@import "tailwindcss";`) |
| `web/components.json` + `web/components/ui/{button,textarea,badge,card}.tsx` | shadcn/ui 필요분만 복사(program_list 미기재 — 추가) |
| `scripts/run_web.sh` | `set -euo pipefail; cd "$(dirname "$0")/../web"; MODE=${1:-dev}`; dev → `npx next dev -H ${WEB_HOST:-127.0.0.1} -p ${WEB_PORT:-3000}`, start → `npx next start -H ... -p ...`(사전 `npm run build` 필요 안내). `node` 경로가 `~/.nvm`이 아니면 경고 출력 후 계속 |

### `web/lib/api.ts`
```ts
export type ChatStatus = "answered" | "uncertain";
export interface TraceStep { step_no: number; kind: string; payload: unknown; latency_ms: number | null }
export interface ChatResponse { chat_id: number; status: ChatStatus; uncertain_reason?: string | null;
  answer: string; trace: TraceStep[]; latency_ms: number; memory_calls: number }
export class ApiError extends Error { constructor(public status: number, public detail: unknown) }
export async function apiFetch<T>(path: string, init?: RequestInit & { timeoutMs?: number }): Promise<T>
  // fetch(path, {credentials: "same-origin", headers: {"content-type": "application/json"}, ...})
  // AbortController 타임아웃(기본 15s), !ok → ApiError(status, body.detail ?? text)
  // 네트워크 오류/abort → ApiError(0, "network" | "timeout")
export function postChat(question: string): Promise<ChatResponse>          // timeoutMs 95_000
export function postFeedback(chatId: number, rating: "up" | "down", comment?: string): Promise<{ ok: boolean }>
export function getHealth(): Promise<{ status: string; memory_reachable: boolean }>
export const UNCERTAIN_REASON_KO: Record<string, string>
  // memory_unavailable "Memory 모델에 연결할 수 없음(학습 중이거나 서버 중지)", timeout "60초 시간 초과",
  // iteration_limit "최대 질의 횟수(3회) 도달", cost_cap "API 비용 한도 도달", openai_error "OpenAI 호출 실패",
  // executive_parse_error "Executive 응답 해석 실패". 알 수 없는 코드는 코드 그대로
```
관리자 API 함수는 20이 같은 파일에 추가한다.

### `web/app/layout.tsx` — 공통 레이아웃(제목 "FootMemo", `lang="ko"`, globals.css). 상단에 `/` 링크만(관리자 링크 노출하지 않음).
### `web/app/page.tsx` — `"use client"`. 상태 `turns: Turn[]`(`{id, question, response?: ChatResponse, error?: string, pending: boolean}`). 최신이 아래. 전송 중 입력 비활성 + 경과 초 표시.
### `web/components/chat/`
```ts
ChatInput({ disabled, onSubmit }: { disabled: boolean; onSubmit(q: string): void })
  // textarea, Enter 전송 / Shift+Enter 줄바꿈, trim 후 빈 값 전송 불가, 1000자 초과 전송 불가(카운터 표시)
AnswerCard({ response }: { response: ChatResponse })
  // 답변 본문(whitespace-pre-wrap), status 배지: answered=기본 / uncertain=경고색 + UNCERTAIN_REASON_KO
  // 메타: latency_ms(초), memory_calls
TraceView({ steps }: { steps: TraceStep[] })   // export하여 20 상세 화면에서 재사용
  // 기본 접힘 "과정 보기 (N단계, Memory 호출 M회)". kind별 렌더:
  // entity_snap: results별 "input → canonical_name (score)" / matched=false(= unmatched)는 "엔티티 미매칭: input" 경고 배지 / skipped는 "스냅 미사용"
  // sub_query: 질의 문자열, memory_answer: 응답 문자열, error: 빨간색, 그 외: <pre> JSON
  // 각 단계 latency_ms
FeedbackBar({ chatId }: { chatId: number })
  // 👍/👎 토글 + 선택 코멘트(≤1000자) + 저장. 저장 후 "저장됨", 다시 누르면 갱신 요청
  // 실패 시 인라인 오류, 재시도 가능
```
요청 실패 표시: ApiError status 0/timeout → "서버에 연결할 수 없습니다", 5xx·504 → "요청 처리 실패(HTTP n)". 실패해도 다음 질문 가능.

## 4. 엣지케이스
- uncertain이어도 answer가 있으면 답변 + 경고 함께 표시(빈 답이면 사유만).
- trace 빈 배열 → "과정 기록 없음".
- 긴 영문 고유명사·URL 줄바꿈(`break-words`).
- 연속 전송 방지(pending 중 버튼 비활성).
- payload가 문자열/null인 단계 → `<pre>`로 안전 표시(`dangerouslySetInnerHTML` 금지).
- API가 HTML 오류 페이지 반환(프록시 오류) → JSON 파싱 실패를 ApiError로 감싸 표시.

## 5. 실패 모드와 복구
| 실패 | 감지 | 보이는 동작 | 복구 |
|---|---|---|---|
| 메인 API 다운 | fetch 실패/502 | 연결 불가 메시지 | `scripts/run_api.sh` 재기동 |
| 프록시 타임아웃 < 60초(U-7) | 60초 근처 504 | 요청 실패 | next.config 타임아웃 설정. **설정 수단이 없으면 구현 중단·보고**(대안 4-H 직접 호출+CORS는 사용자 결정 필요) |
| Memory 다운 | API가 uncertain 응답 | 경고 배지 + 사유 | Memory 서버 재기동 |
| 빌드 실패(버전 충돌) | `next build` | — | package-lock 기준 재설치. 버전 변경은 보고 후 |
| 배포 롤백 | — | — | `web/` 신규 디렉터리 → 커밋 revert. 백엔드 영향 없음 |

## 6. 완료 기준 (DoD)
- [ ] `npm ci && npm run typecheck && npm run lint && npm run build` 모두 성공(경고 0을 목표, 경고는 목록 보고).
- [ ] U-7 결과 기록: 사용한 설정 키, 근거(설치된 next 패키지 소스/문서 위치 `path:line`), 70초 지연 요청 통과 실측.
- [ ] 브라우저에서 베이스 Qwen Memory(또는 Memory 중지 상태의 uncertain) 대상 채팅 1회 + 피드백 저장 확인.
- [ ] `package.json`에 범위 지정자(^, ~) 없음.
