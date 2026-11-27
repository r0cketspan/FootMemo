# 19-web-chat 테스트 설계

## ① 정적 검증 (프론트 테스트 범위 = stack 9-B: tsc·ESLint·next build)
모두 `web/`에서, nvm Node 24(`node -v` → v24.x, `which node` → `~/.nvm/...`).

| # | 명령 | 기대 |
|---|---|---|
| 1 | `npm ci` | lock 기준 설치 성공, 네이티브 빌드 오류 없음 |
| 2 | `npm run typecheck` (`tsc --noEmit`) | 오류 0 |
| 3 | `npm run lint` (`eslint .`) | 오류 0 (경고는 목록화해 보고) |
| 4 | `npm run build` (`next build`) | 성공, `/` 페이지 빌드 |
| 5 | `node -e "const p=require('./package.json');const d={...p.dependencies,...p.devDependencies};const bad=Object.entries(d).filter(([,v])=>/^[~^]/.test(v));if(bad.length){console.error(bad);process.exit(1)}"` | exit 0 (버전 고정 확인) |
| 6 | `grep -rn "dangerouslySetInnerHTML" web/app web/components` | 결과 없음 |

백엔드 회귀: 이 작업은 Python 파일을 바꾸지 않으므로 `pytest -q` 전체 재통과만 확인.

## ② HITL

### A. U-7 프록시 타임아웃 실측 (필수, 구현 중 수행)
가짜 지연 서버를 **scratch 스크립트**(커밋하지 않음)로 8000에 띄운다. 실제 API가 8000을 쓰고 있으면 먼저 중지.
```bash
# scratch: slow_api.py  (FastAPI: POST /api/v1/chat 에서 time.sleep(int(os.environ.get("DELAY","70"))) 후 고정 JSON 응답)
uvicorn slow_api:app --host 127.0.0.1 --port 8000
scripts/run_web.sh            # 다른 터미널
time curl -s -X POST -H 'content-type: application/json' -d '{"question":"x"}' http://127.0.0.1:3000/api/v1/chat
```
| 확인 | 기대 |
|---|---|
| DELAY=70 | 약 70초 후 200 + 고정 JSON (504/ECONNRESET 아님) |
| DELAY=100 (설정 90초 초과) | 프록시 타임아웃 오류 — 설정이 실제로 적용되고 있음을 확인 |
| `next start` 모드(빌드 후)에서도 70초 통과 | 동일 |
결과(설정 키·근거·실측 시간)를 작업 보고에 기록. 실패 시 구현 중단 후 보고.

### B. 채팅 화면
사전: Memory 서버(베이스 Qwen, 어댑터 없음) + 메인 API + `.env` 키(사용자 기입) + 마이그레이션된 app.db. OpenAI 호출 1~2회 비용 발생(executive + verify) — 사용자 인지.

| 단계 | 행동 | 확인 포인트 | 기대 |
|---|---|---|---|
| 1 | `scripts/run_web.sh` → http://127.0.0.1:3000 | 화면 | 입력창, 관리자 링크 없음 |
| 2 | "2022 월드컵 우승국은?" 전송 | 전송 중 | 버튼 비활성, 경과 초 증가 |
| 3 | 응답 | 답변·배지·메타 | 한국어 답변, latency·Memory 호출 수 표시 |
| 4 | "과정 보기" | trace | entity_snap(스냅 결과), sub_query, memory_answer 순서, 단계별 ms |
| 5 | 존재하지 않는 선수 이름 포함 질문 | 미매칭 | "엔티티 미매칭" 배지 |
| 6 | 👍 + 코멘트 저장 → 👎로 변경 저장 | DB | `sqlite3 data/app/app.db "select rating, comment from feedback order by id desc limit 1"` → down(갱신, 행 1개) |
| 7 | Memory 서버 중지 후 질문 | uncertain | 경고 배지 "Memory 모델에 연결할 수 없음…" |
| 8 | 메인 API 중지 후 질문 | 오류 표시 | "서버에 연결할 수 없습니다"/HTTP 오류, 화면 깨지지 않음, 다음 질문 가능 |
| 9 | 빈 입력 / 1001자 | 전송 | 불가 |
