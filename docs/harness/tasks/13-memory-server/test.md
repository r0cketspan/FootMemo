# 13-memory-server — 테스트 설계

## ① 단위테스트 (pytest, `tests/test_memory_server.py`)
- 기본 실행: `create_app(loader=fake_loader, lock=nullcontext)`. `FakeMemoryModel`(테스트 파일 안)은 `generate(q)`가 `f"echo:{q}"`, `version="fake-v1"`. FastAPI `TestClient`를 `with` 블록으로 써서 lifespan 실행.
- `@pytest.mark.gpu @pytest.mark.network`: 실제 베이스 Qwen 로드.

| # | 대상 | 입력 | 기대 |
|---|---|---|---|
| 1 | query 계약 | `POST /api/v1/memory/query {"question":"2022년 우승국은?"}` | 200, body 키 정확히 `{answer, model_version}`, `MemoryQueryResponse.model_validate` 통과, answer `echo:2022년 우승국은?` |
| 2 | health 계약 | `GET /api/v1/memory/health` | 200 `{"status":"ok","model_version":"fake-v1"}` |
| 3 | 입력 검증(02 스키마) | `{}` / `{"question":""}` / `{"question":"   "}` / 2001자 / `{"question":"q","x":1}` | 422 |
| 4 | OOM | fake generate가 `torch.OutOfMemoryError` raise (torch 없으면 skip — 대신 모듈의 OOM 판별 함수 `is_cuda_oom(exc)`를 클래스명 기반으로 구현해 가짜 예외 클래스 `OutOfMemoryError`로 테스트) | 500 `{"detail":"cuda_oom"}` |
| 5 | 일반 예외 | generate가 `RuntimeError` | 500 `{"detail":"generation_error"}` |
| 6 | 1회 로드 | loader 호출 카운터, 요청 3회 | loader 1회 |
| 7 | 락 실패 시 기동 실패 | lock이 `GpuLockError` raise | `with TestClient(app)` 진입 시 예외, loader 호출 0회 |
| 8 | 락 → 로드 순서 | lock·loader 호출 순서 기록 | `["lock","load"]` |
| 9 | `validate_adapter_path` | 없는 경로 / 빈 디렉터리 / `adapter_config.json` 있는 tmp 디렉터리 | `AdapterLoadError` / `AdapterLoadError` / 통과 |
| 10 | **어댑터 경로 오류 시 기동 실패** | 기본 loader 경로에서 env `MEMORY_ADAPTER_PATH`=없는 경로(monkeypatch.setenv + `get_settings.cache_clear()`), lock은 nullcontext 주입, `configs_copy`(repo_root/configs를 격리 루트로 복사)로 `training.yaml` 제공, `MemoryModel.load`의 GPU 부분은 호출되기 전에 실패해야 함 | lifespan 예외 `AdapterLoadError`, unsloth 미import |
| 11 | `model_version_for` | (`B`, None) / (`B`, `models/memory/20261128-153000-smoke/adapter`) | `B` / `B+20261128-153000-smoke` |
| 12 | `build_prompt` | 가짜 tokenizer(apply_chat_template 인자 기록) | messages == `[{"role":"user","content":q}]`, `add_generation_prompt=True`, `tokenize=False` (12와 같은 계약) |
| 13 | 직렬화 | 생성 중 sleep 0.2초인 fake, 스레드 2개 동시 요청 | 동시 실행 카운터 최대 1 |
| 14 | 경량 import | 서브프로세스 `import footmemo.memory.server, sys; print('torch' in sys.modules)` | `False` |
| 15 | run 스크립트 | `scripts/run_memory.sh` 내용 | `--workers 1`, host·port를 `python -m footmemo.common.config memory_host/memory_port`로 조회 |

GPU 케이스:
| # | 대상 | 기대 |
|---|---|---|
| G1 | `MemoryModel.load(base, None, GenerationConfig(32))` 후 `generate("2022년 FIFA 남자 월드컵 우승국은?")` | 비어있지 않은 문자열(정답 여부는 단언하지 않음 — NFR-13), version base |
| G2 | 12 GPU 테스트가 만든 어댑터(있으면) 로드 | version에 run_id 포함, 생성 성공 |

## ② HITL
전제: 학습 프로세스 없음.

| 단계 | 명령/행동 | 확인 포인트 | 기대 |
|---|---|---|---|
| 1 | `scripts/run_memory.sh` (어댑터 미설정) | 기동 로그 | 모델 로드 후 `Uvicorn running on http://127.0.0.1:8011` |
| 2 | `curl -s 127.0.0.1:8011/api/v1/memory/health` | 계약 | `{"status":"ok","model_version":"unsloth/Qwen2.5-1.5B-Instruct-unsloth-bnb-4bit"}` |
| 3 | `curl -s -X POST 127.0.0.1:8011/api/v1/memory/query -H 'Content-Type: application/json' -d '{"question":"2022년 FIFA 남자 월드컵 우승국은?"}'` | 응답·지연 | `{"answer":"…","model_version":"<베이스 모델 ID>"}` — 답 내용은 베이스 모델 그대로(정확성 기대하지 않음) |
| 4 | `nvidia-smi` | VRAM | 서버 1개 프로세스, 사용량 메모 |
| 5 | 서버 기동 중 `footmemo train --train tests/fixtures/tiny_train.jsonl --tag x --max-steps 1` | 락 | 즉시 종료 코드 3, `GPU 사용 중: memory-server` |
| 6 | 서버 중지 → `MEMORY_ADAPTER_PATH=/nonexistent scripts/run_memory.sh` (env가 `.env`보다 우선 — 02) | 어댑터 오류 | 기동 실패, 경로 포함 메시지 |
| 7 | (12 이후) `MEMORY_ADAPTER_PATH=models/memory/<run_id>/adapter scripts/run_memory.sh` → health | 어댑터 반영 | `model_version`에 run_id |
| 8 | `ss -ltnp \| grep 8011` | 바인드 | `127.0.0.1:8011`만(0.0.0.0 아님) |
