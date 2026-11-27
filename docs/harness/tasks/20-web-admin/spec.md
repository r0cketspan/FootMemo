# 20-web-admin 스펙 — 관리자 화면 6종

- 트랙: W / 브랜치: `task/20-web-admin` / 의존: 19(웹 골격·`lib/api.ts`·`TraceView`), 18(관리자 API), 17(login/logout/me)
- 관련 ID: FR-26~30, FR-35, D10, D17, NFR-18, A8
- GPU / API / 수동: — / — / — (브라우저 수동 확인)
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
`/admin/*` 6개 화면(로그인·통계·검증 목록/상세·피드백·실험·학습 현황). **조회·검수 전용** — 학습·평가 실행 버튼 없음(D9). 접근 강제는 API(401)이고, 화면 가드는 편의(`/admin/me` 401 → 로그인 이동).

## 2. 의존 인터페이스(가정)
- 18 spec 4절 응답 형식 그대로(`UsageStats`, `ChatListItem`, `ChatDetail`, `VerificationOut`, `FeedbackItem`, `TrainingRunItem`, metrics `{run_id,status,max_steps,last_step,records}`). records는 12 4.2 형식(`type` ∈ status/train/eval/checkpoint, `peak_vram_mib`) — 차트는 `type=="train"`·`"eval"` 줄만 사용.
- 17: `POST /api/v1/admin/login {username,password}` → 200/401 `invalid_credentials`, `POST /logout`, `GET /me` → `{id, username}` / 401.
- 21 `summary.json`(21 spec 4절): `groups.<GROUP>.<metric>`, `measurement_mode`, `entity_normalization`, `iteration_budget`, `build_cost`, `peak_vram_mb`, `test_set`.
- 11 `dataset_stats.json`(v1): `counts`(`{train,val,test}`), `by_type`(`{split: {qa_type: n}}`, qa_type = single/consolidation/inverse/multi_hop/out_of_scope), `dropped`, `entity_coverage`(`{type: {covered,total,ratio}}`), `test_isolation` — **키가 없거나 형태가 다르면 해당 블록은 JSON 원문 `<pre>` 표시**(화면 오류 없음).
- 16 라벨 코드 `correct|incorrect|unsupported|partial` ↔ 표기 정답/오답/근거없음/부분정답.
- 19: `apiFetch`, `ApiError`, `TraceView`, shadcn `components/ui/*`, Recharts 버전 고정.
- TensorBoard URL: `process.env.NEXT_PUBLIC_TENSORBOARD_URL ?? "http://127.0.0.1:6006"`(빌드 시 주입).

## 3. 공통 파일
| 파일 | 시그니처/역할 |
|---|---|
| `web/app/admin/layout.tsx` (program_list 미기재, 추가) | `"use client"`. `<AdminGuard>`로 감싸고 상단 내비(통계·검증·피드백·실험·학습 + 로그인 사용자명 + 로그아웃). `pathname === "/admin/login"`이면 가드·내비 없이 children |
| `web/components/admin/AdminGuard.tsx` | `AdminGuard({children})`: 마운트 시 `getMe()`. 401 → `router.replace("/admin/login?next=" + encodeURIComponent(pathname))`. 확인 전 "확인 중…" 표시. 성공 시 `AdminContext`(`{username}`) 제공 |
| `web/components/admin/DataTable.tsx` | `DataTable<T>({columns: {key, header, render?(row)}[], rows: T[], onRowClick?, empty?: string})` |
| `web/components/admin/Pagination.tsx` | `Pagination({page, pageSize, total, onChange})` |
| `web/components/admin/PeriodFilter.tsx` | `PeriodFilter({from, to, onChange})` — `<input type="date">` 2개, 값은 `YYYY-MM-DD` 문자열 그대로 API 전달 |
| `web/components/admin/LabelBadge.tsx` | `LabelBadge({label})` 코드→한국어·색. null → "미라벨" |
| `web/components/admin/StatCard.tsx` | `StatCard({title, value, hint?})` — null/undefined는 "N/A" |
| `web/components/admin/charts.tsx` | Recharts 래퍼: `CountBarChart({data: {name,value}[]})`, `LossLineChart({records})`, `GroupMetricBarChart({groups, metric})`. 모두 `ResponsiveContainer` |
| `web/lib/usePolling.ts` | `usePolling(fn: () => Promise<void>, intervalMs: number, enabled: boolean): void` — `enabled`일 때 즉시 1회 + `setTimeout` 재귀(이전 호출 완료 후 다음 예약, 겹침 없음). `document.visibilityState === "hidden"`이면 건너뛰고 visible 복귀 시 즉시 1회. 언마운트 시 정리. 오류는 fn 내부 처리(훅은 삼키고 계속) |
| `web/lib/api.ts` (19 파일에 추가) | `login(u,p)`, `logout()`, `getMe()`, `getUsageStats(q)`, `getDatasetStats()`, `listChats(q)`, `getChat(id)`, `putVerification(id, label, note)`, `listFeedback(q)`, `listExperiments()`, `getExperiment(runId)`, `listTrainingRuns()`, `getTrainingMetrics(runId, sinceStep)` + 위 응답 타입. 관리자 함수에서 ApiError 401 → `window.location.assign("/admin/login?next=…")`(공통 처리 `adminFetch`) |
| `web/lib/labels.ts` | `LABELS = ["correct","incorrect","unsupported","partial"] as const`, `LABEL_KO`, `STATUS_KO`, `VERIFY_STATUS_KO`(pending 미검증 / done 검증완료 / failed 검증실패 / missing 검증없음 / not_applicable → 목록·상세에서 "불확실(<사유 한국어>)"로 표시 — D25: 고정 안내 문구 uncertain은 검증 대상 아님) |

목록 화면의 필터·페이지 상태는 URL 쿼리(`useSearchParams`)에 반영해 새로고침·뒤로가기에 유지. `useSearchParams` 사용 페이지는 `<Suspense>`로 감싼다(빌드 요구사항 — Next 16 동작은 빌드로 확인).

## 4. 화면별 명세

| # | 경로 | 표시 항목 | 호출 API | 폴링 |
|---|---|---|---|---|
| 1 | `/admin/login` | 아이디·비밀번호 입력, 로그인 버튼, 오류 "아이디 또는 비밀번호가 올바르지 않습니다"(401) / "서버 오류"(기타) | `POST /admin/login` → 성공 시 `next` 쿼리(‘/admin’으로 시작하는 값만 허용, 아니면 `/admin`)로 이동 | 없음 |
| 2 | `/admin` 통계 | **사용 통계**(기간 필터): StatCard — 질문 수, answered/uncertain 수, 평균·P95 지연(초), 질문당 Memory 호출, 채팅 토큰(in/out), 총 비용 / 하드캡($ x.xx / $20.00, 잔액). 차트 — 사용처별 비용 막대(qa_gen/verify/eval/executive), 피드백 👍/👎 막대 + 👍 비율, 검증 라벨 분포 막대(정답·오답·근거없음·부분정답·미검증·검증실패·검증없음; `not_applicable`은 분포에서 빼고 "검증 비대상(불확실) n건" 별도 표기 — D25), uncertain 사유별 막대. **데이터셋 통계**: counts 표, by_type 표(분할×유형), entity_coverage 표(유형·covered/total·%) / 파일 없음 → "데이터셋 통계 파일 없음(footmemo split 실행 후 생성)" | `GET /admin/stats/usage?from&to`, `GET /admin/stats/dataset` | 없음 — "새로고침" 버튼 |
| 3a | `/admin/chats` 검증 목록 | 필터: 최종 라벨(전체·4종·미라벨), 응답 상태(answered/uncertain), 검증 상태(pending/done/failed/missing/not_applicable=불확실), 기간. 표 열: 시각(로컬 표시), 질문(200자), 상태 배지(+사유), 지연, Memory 호출, 검증 상태, AI 라벨, 관리자 라벨, 최종 라벨, 👍/👎. 행 클릭 → 상세. 페이지네이션(20개) | `GET /admin/chats?label&status&verify_status&from&to&page&page_size=20` | 없음 — "새로고침" 버튼 |
| 3b | `/admin/chats/[id]` 검증 상세 | 질문·답변 전문, 상태·사유, 지연·Memory 호출·반복 수·모델 버전·프롬프트 버전·토큰·비용, `TraceView`(19 재사용, 기본 펼침). AI 검증: 상태, AI 라벨, 근거 설명, evidence(document_id 목록 + 사실 쿼리 결과 `<pre>`), 검증 시각, 오류. 관리자 검수: 라벨 선택(4종) + 메모(≤2000자) + 저장 → 성공 시 재조회, 마지막 검수자·시각 표시. 피드백(평가·코멘트) | `GET /admin/chats/{id}`, `PUT /admin/chats/{id}/verification` | 없음. 단 verification.status가 `pending`이면 "검증 대기 중 — `footmemo verify --pending`" 안내 + 수동 새로고침. 검증 비대상(not_applicable, D25)이면 AI 검증·관리자 검수 블록 대신 "불확실(<사유>) — 검증 대상 아님" 표시(PUT 409) |
| 4 | `/admin/feedback` | 필터: 👍/👎/전체, 기간. 표 열: 시각, 평가, 코멘트, 질문, 답변(요약), 응답 상태, 검증 상태, 최종 라벨. 행 클릭 → `/admin/chats/[id]`(trace·검증 함께 보기, FR-35). 페이지네이션 | `GET /admin/feedback?rating&from&to&page&page_size=20` | 없음 |
| 5 | `/admin/experiments` | 좌: 평가 run 목록(run_id, 생성 시각, 그룹, 문항 수, 규모). 우(선택 run): 실험군×지표 표 — 행=그룹(A, QWEN_BASE, QWEN_FT, E, F, H 중 존재하는 것), 열=EM, Token F1, Set F1, Multi-hop Acc, Unsupported Claim Rate, Abstention Acc, Latency 평균/P95(ms), API 호출, 토큰, 비용($); null → "N/A". 지표 선택 드롭다운 + 그룹별 막대 차트. 하단 메타: 측정 모드(그룹별 `in-process`/`api` 등), 엔티티 표기 정규화 사용 여부(E/F), 반복 예산(E/F max_iterations·라운드당 하위 질의 상한·timeout), Build Cost(QA 생성 비용·학습 시간), Peak VRAM(학습/추론), 테스트 셋 정보. "소규모(smoke) 결과는 통계적으로 유의하지 않을 수 있음" 문구를 `test_set.scale == "smoke"`일 때 표시 | `GET /admin/experiments`, `GET /admin/experiments/{run_id}` | 없음 |
| 6 | `/admin/training` | run 선택(목록: run_id, 시작 시각, 상태 배지 running/completed/failed/interrupted/stale/unknown, 진행률). 선택 run: 진행률 바(last_step/max_steps, %), ETA(시:분:초, running일 때만), 최근 tokens/sec, learning rate, peak VRAM(MiB `peak_vram_mib`, 8188MiB 대비 %), failed면 `error_kind`·`suggestion`(예: OOM 다음 설정) 표시, 최근 train/eval loss, 경과 시간. `LossLineChart`: x=step, train_loss·eval_loss 두 선(eval은 있는 점만). TensorBoard 링크(새 탭). stale 상태 문구: "종료 기록 없이 10분 이상 기록 없음 — 강제 종료되었을 수 있음"(18 run_status: 종료 status 줄 없음 + 마지막 ts 기준) | `GET /admin/training/runs`, `GET /admin/training/runs/{run_id}/metrics?since_step=<마지막 step>` | **runs 목록 30초**, **선택 run metrics 5초**(상태 running일 때만. completed/failed/interrupted/stale/unknown이면 1회 전체 조회 후 중지). 증분 records를 기존 배열에 append(step 기준 중복 제거) |

공통: 모든 수치 포맷 `Intl.NumberFormat("ko-KR")`, 비용 소수 4자리, 비율 %. 시간은 브라우저 로컬 시각 표시 + title 속성에 UTC.

## 5. 엣지케이스
- 로그인 상태에서 `/admin/login` 접근 → 그대로 표시(재로그인 허용). 로그아웃 → `/admin/login`.
- 오픈 리다이렉트 방지: `next`가 `/admin`으로 시작하지 않으면 무시.
- metrics records 수천 개: 차트에 전부 전달(수천 step 규모는 Recharts로 충분 — stack 3-H 예상, 미측정). 5,000개 초과 시 균등 간격 샘플링(마지막 점 포함)해 표시.
- since_step 증분 중 run이 completed로 바뀜 → 다음 응답의 status로 폴링 중지.
- 학습 run이 0개 / 평가 run이 0개 → 안내 문구(“footmemo train/eval 실행 후 표시”).
- 실험 summary에 일부 그룹·지표 없음 → N/A.
- 탭 숨김 중 폴링 정지(불필요한 요청 방지).

## 6. 실패 모드와 복구
| 실패 | 감지 | 보이는 동작 | 복구 |
|---|---|---|---|
| 세션 만료 | 401 | 로그인 화면 이동(next 보존) | 재로그인 |
| API 다운 | fetch 실패 | 화면 상단 오류 배너, 폴링은 계속 시도 | API 재기동 |
| 파일 형식 불일치(11·21) | 키 없음 | 해당 블록 JSON 원문 표시 | 형식 맞춤(쓰는 쪽 수정) |
| 배포 롤백 | — | — | `web/app/admin/`, `web/components/admin/`, `web/lib/{usePolling,labels}.ts` 신규 + `lib/api.ts` 추가분 → 커밋 revert. 채팅 화면 무영향 |

## 7. 완료 기준 (DoD)
- [ ] `npm run typecheck`, `npm run lint`, `npm run build` 성공(19 검증 명령 재실행).
- [ ] 6개 화면을 fixture 데이터로 HITL 확인(test.md ②), 체크리스트 결과 기록.
- [ ] 학습 화면 폴링 주기 5초/30초, 숨김 탭 정지를 브라우저 Network 탭으로 확인.
- [ ] 실행(학습·평가·검증) 버튼이 화면 어디에도 없음.
