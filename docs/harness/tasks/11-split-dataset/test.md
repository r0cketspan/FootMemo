# 11-split-dataset — 테스트 설계

## ① 단위테스트 (pytest, `tests/test_split.py`)
- 입력 QA는 테스트 안에서 dict로 직접 만든다(09 형식). GPU·네트워크·LLM 없음.
- `cmd_split` 테스트는 02 conftest 격리 루트에 `configs/qa_generation.yaml`(08 3장 키 `scale·seed·sizes·qa_type_weights·test_set` + `split` 절)과 입력 jsonl·`entity_names.json`·08 형식 `test_smoke.jsonl`/`test_groups_smoke.json`을 직접 써서 실행.
- 헬퍼 `qa(id, q, a, group, type="single", origin="sql", verified=True, hops=())`. TestGroups는 08 dataclass를 직접 생성.

| # | 대상 | 입력 | 기대 |
|---|---|---|---|
| 1 | `question_key` | `"2022년 우승국은?"` vs `" 2022년  우승국은 "` | 같음 |
| 2 | `dedup` unverified | verified False 1건 | dropped `unverified` |
| 3 | `dedup` exact | 같은 질문·답 2건(다른 group) | 1건 보관(sql 우선), 1건 `exact_duplicate` |
| 4 | `dedup` 모호 충돌 | 같은 질문, 답 `Argentina`/`France` | 둘 다 `ambiguous_conflict` |
| 5 | `dedup` 근사(같은 그룹) | 같은 group, `2022년 Argentina 성적은?` vs `2022년 Argentina의 성적은?` | 뒤 행 `near_duplicate` |
| 6 | `dedup` 근사(다른 그룹) | `2014년 우승국은?`(g1) vs `2018년 우승국은?`(g2) | 둘 다 보관 |
| 7 | `dedup` 지시어 | `그 대회 우승국은?` | `ambiguous_pattern` |
| 8 | `dedup` 테스트 중복 | test 질문과 공백만 다른 학습 질문 | `test_duplicate` |
| 9 | `dedup` 테스트 차단 | (a) group_id ∈ groups.group_ids (b) hop gid 집합 ∈ blocked_hop_sets | 각 `test_blocked` |
| 10 | `split_groups` **그룹 분리 보장** | 그룹 20개(각 3~5행) | 모든 그룹이 한쪽에만, 각 group_id의 행 split 일치 |
| 11 | `split_groups` 비율 | 100행, val_fraction 0.1 | val 행 수 10±(최대 그룹 크기) |
| 12 | `split_groups` 결정성 | 같은 seed 2회 | 동일 매핑 |
| 13 | `split_groups` 그룹 1개 유형 | out_of_scope 그룹 1개 | train |
| 14 | `val_fraction_from` | `{train:5000, val:500}` | 0.0909… |
| 15 | `check_isolation` **교집합 >0** | 학습 그룹 id = 테스트 그룹 id | `IsolationError`, report.group_overlap에 id |
| 16 | `check_isolation` 정상 | 겹침 없음 | `{0,0,0}` |
| 17 | `cmd_split` **교집합 시 미생성**(안전망) | `dedup`을 no-op으로 monkeypatch하고 test group_id와 같은 학습 QA 주입 | 반환 1, `train.jsonl`·`val.jsonl`·`dataset_stats.json` 미존재; 기존 파일이 있었으면 내용 불변 |
| 18 | `to_messages` | qa 1건 | `{"messages":[{"role":"user",...},{"role":"assistant",...}]}`, 다른 키 없음, `source_ids`·문서 미포함 |
| 19 | `export_split` | train 3/val 1 | 파일 줄 수 3/1, 각 줄 `json.loads` 가능 |
| 20 | `entity_coverage` | 팀 4개 중 train이 2개 언급 | `{"covered":2,"total":4,"ratio":0.5}` |
| 21 | `build_stats` **합계 일치** | 임의 배정 | `counts.train == sum(by_type.train.values())`, `by_type`에 5개 키 모두, `dropped` 키 7개 |
| 22 | `build_stats` 스키마 | — | `schema_version == 1`, `test_isolation` 값 0, `generated_at` UTC `Z` 접미 |
| 23 | `cmd_split` 정상 | tmp 경로 전체 | 반환 0, 5개 파일 생성, 결정성(2회 sha256 동일, `generated_at` 제외 비교) |
| 24 | generator 입력 없음 | sql만 | 반환 0, `by_origin.train.generator == 0` |

## ② HITL
전제: 10까지 완료(smoke 규모).

| 단계 | 명령 | 확인 포인트 | 기대 |
|---|---|---|---|
| 1 | `footmemo split --scale smoke` | 출력의 isolation 줄 | `group_overlap=0 question_overlap=0 hop_set_overlap=0` |
| 2 | `wc -l data/splits/train.jsonl data/splits/val.jsonl` | 규모 | train 200~500(D11), val ≈ 목표 |
| 3 | `python -m json.tool reports/dataset_stats.json \| head -60` | 유형 비중·dropped·coverage | by_type 비율이 목표(35/25/15/20/5)와 크게 다르면 원인(후보 부족) 확인 |
| 4 | `head -2 data/splits/train.jsonl` | 형식 | `messages`만, 근거 문서 없음 |
| 5 | 의도적 위반 실험: `T=$(mktemp -d)`에 `data/`·`configs/`를 복사하고 사본 `data/splits/test_groups_smoke.json`의 `group_ids`에 train 그룹 id 하나를 추가한 뒤 `FOOTMEMO_ROOT=$T footmemo split --scale smoke`(원본 수정 금지) | 차단 위치 | 종료 0, 그 그룹의 QA가 `dropped_qa.jsonl`에 `test_blocked`로 기록, stats `dropped.test_blocked` 증가, isolation 0 (안전망 `check_isolation` 자체는 단위테스트 17에서 확인) |
| 6 | (18 이후) 관리자 `/admin` 데이터셋 통계 | stats 표시 | 파일 값과 일치 |
