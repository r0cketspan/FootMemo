# 20-web-admin 테스트 설계

## ① 정적 검증 (tsc·ESLint·next build)
`web/`에서 Node 24.

| # | 명령 | 기대 |
|---|---|---|
| 1 | `npm ci` | 성공 (19 lock 기준, 신규 의존 추가 없음 — 추가 시 정확 버전 고정 + 보고) |
| 2 | `npm run typecheck` | 오류 0 |
| 3 | `npm run lint` | 오류 0 |
| 4 | `npm run build` | 성공. 빌드 출력에 `/admin`, `/admin/login`, `/admin/chats`, `/admin/chats/[id]`, `/admin/feedback`, `/admin/experiments`, `/admin/training` 존재 |
| 5 | `grep -rnE "(train|eval|verify)\\(|/run|/start" web/app/admin web/components/admin` | 실행 엔드포인트 호출 없음(검토 후 0건) |
| 6 | 19의 버전 고정 검사 스크립트 재실행 | exit 0 |
| 7 | `pytest -q` | 전체 재통과(백엔드 무변경 확인) |

`usePolling`의 겹침 방지·숨김 정지는 자동 테스트 러너가 없으므로(stack 9-B) ②-6에서 수동 확인.

## ② HITL — fixture 데이터로 6개 화면 확인

### 준비 (실제 app.db·reports·experiments를 오염시키지 않음)
1. 임시 앱 DB: 02 설정의 DB URL 키(가정 `DATABASE_URL`)를 scratch 경로로 지정해 API 기동. 예) `DATABASE_URL=sqlite:////<scratch>/admin_fixture.db`. 임시 DB에 `alembic upgrade head`(임시 파일이므로 실제 DB 승인 대상 아님 — 단 명령 실행 전 대상 URL을 화면에 출력해 확인).
2. scratch 시드 스크립트(커밋하지 않음, 03 모델 사용): 채팅 30건(answered 22 / uncertain 8, 사유 혼합, trace 3~7단계, entity_snap 미매칭 1건 포함), verifications(done 20: 4라벨 고루 / pending 5 / failed 3 / 없음 2, admin_label 3건), feedback(up 10 / down 5, 코멘트 일부), api_usage(4개 purpose committed).
3. 파일 fixture: 02 `FOOTMEMO_ROOT`(get_paths 루트 전환, 02 3.2)로 임시 루트를 지정해 API를 기동하고, 그 루트의 `reports/eval/fixture-r1/`, `experiments/fixture-t1/`에 fixture를 둔다(실제 저장소 경로 오염 없음). 임시 루트에는 `configs/`·`data/app/app.db`(마이그레이션된 사본)도 복사.
4. 학습 진행 시뮬레이션: scratch 스크립트가 `experiments/fixture-live/metrics.jsonl`에 2초마다 1줄 append — 12 4.2 형식(`schema_version:1, run_id, type:"train", step, max_steps:200, progress, eta_sec, train_loss, peak_vram_mib, ts`), 시작 시 `type:"status", status:"running"` 1줄. 중지 후 10분 지나면 stale 표시 확인(또는 ts를 과거로 쓴 줄로 즉시 확인).
5. 관리자 계정: 임시 DB에 `footmemo admin create admin`(DATABASE_URL 동일 지정).
6. `scripts/run_web.sh`.

### 확인 체크리스트
| # | 화면 | 행동 | 기대 결과 |
|---|---|---|---|
| 1 | 가드 | 로그아웃 상태로 `/admin/training` 접근 | `/admin/login?next=%2Fadmin%2Ftraining` 이동, 로그인 후 원래 화면 |
| 1b | 로그인 | 틀린 비밀번호 / `next=https://evil.example` | 오류 문구 / 로그인 후 `/admin`으로 이동 |
| 2 | 통계 | 기간 없음 → 기간 지정 | 질문 30, uncertain 8, 평균/P95 지연, 사용처별 비용 막대 4개, 👍10/👎5(66.7%), 라벨 분포 7항목, 하드캡 잔액. 데이터셋 표(fixture). 기간 변경 시 수치 변화 |
| 2b | 통계 | dataset_stats 파일 제거(이동) 후 새로고침 | "데이터셋 통계 파일 없음" 안내, 다른 블록 정상 |
| 3 | 검증 목록 | 필터 조합(오답 + done), 페이지 2, 새로고침 | 건수 일치, URL 쿼리 유지 |
| 3b | 검증 상세 | 미매칭 trace가 있는 채팅 열기 → 라벨 "부분정답"+메모 저장 | trace "엔티티 미매칭" 표시, 저장 후 관리자 라벨·검수자·시각 갱신, **AI 라벨 표시값 불변**, 목록의 최종 라벨 반영 |
| 3c | 검증 상세 | pending 채팅 | "검증 대기 중 — footmemo verify --pending" 안내 |
| 4 | 피드백 | 👎 필터 → 행 클릭 | 5건, 해당 채팅 상세로 이동 |
| 5 | 실험 | fixture run 선택, 지표 드롭다운 변경 | 그룹×지표 표, 없는 값 N/A, 막대 차트 변경, 측정 모드·엔티티 정규화·반복 예산·Build Cost·Peak VRAM 표시, smoke 문구 |
| 6 | 학습 현황 | fixture-live 선택, DevTools Network | metrics 요청 약 5초 간격, `since_step`이 증가, 그래프 점 증가, 진행률·ETA 갱신. runs 목록 요청 약 30초 간격 |
| 6b | 학습 현황 | 다른 탭으로 1분 이동 후 복귀 | 숨김 동안 요청 없음, 복귀 즉시 1회 요청 |
| 6c | 학습 현황 | 시뮬레이터에 `summary.json{status:"completed"}` 작성 | 다음 응답 후 폴링 중지, 배지 completed |
| 6d | 학습 현황 | 시뮬레이터 중지 후 10분 경과(또는 mtime을 과거로 `touch -d`) | unknown 배지 + 중단 가능성 문구 |
| 6e | TensorBoard 링크 | 클릭 | 새 탭 `http://127.0.0.1:6006` |
| 7 | 로그아웃 | 내비 로그아웃 → 뒤로가기 | 로그인 화면으로 다시 이동(401) |
| 8 | API 중지 | 통계 화면 새로고침 | 오류 배너, 화면 깨지지 않음 |

정리: scratch DB·시드·시뮬레이터 파일과 fixture 복사본은 사용자가 확인 후 삭제(에이전트의 `rm -rf`는 승인 필요).
