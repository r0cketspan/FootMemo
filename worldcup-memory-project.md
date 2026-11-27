# World Cup Memory AI

> MeMo(Memory as a Model) 기반 FIFA 월드컵 전문 지식 AI 및 Graph RAG 비교 프로젝트

- 개발 환경: RTX 4060 8GB VRAM, Windows + WSL2 Ubuntu(권장)
- Memory Model: Qwen2.5-1.5B-Instruct
- 학습 방식: QLoRA 기반 SFT
- 초기 범위: 2002~2022년 FIFA 남자 월드컵 6개 대회
- 프로젝트 상태: 기획 / 학습 및 성능 검증 전

## 1. 프로젝트 개요

월드컵의 경기 결과, 선수, 국가대표팀, 감독, 득점 및 수상 정보를 학습한 소형 LLM을 구축하고, 범용 LLM이 해당 모델을 지식 저장소처럼 활용하도록 구현한다.

기존 LLM Wiki + Graph RAG는 문서를 사전에 구조화하여 외부 저장소에서 검색한다. MeMo는 문서의 사실 및 관계를 QA 데이터로 합성하고 별도의 Memory Model에 학습시킨 다음, Executive Model이 필요한 지식을 질의하는 방식이다.

본 프로젝트에서는 동일한 월드컵 데이터를 이용해 두 접근법의 정확도, 응답 시간, 구축 비용 및 지식 갱신 비용을 비교한다. 최종적으로 두 방식을 결합한 하이브리드 구조의 효과도 검증한다.

## 2. 프로젝트 목표

- 공개 월드컵 데이터 수집 및 정규화
- 선수·감독·국가·대회·경기 사이의 지식 관계 구축
- MeMo의 Reflection QA 데이터 생성 파이프라인 구현
- RTX 4060에서 Qwen2.5-1.5B-Instruct 파인튜닝
- Memory Model의 로컬 추론 API 구축
- Executive Model의 반복 질의 및 답변 종합 구현
- 기존 LLM Wiki + Graph RAG와 동일 조건에서 비교 평가
- 학습 데이터, 체크포인트, 실험 결과의 재현성 확보

### MVP 범위

2002, 2006, 2010, 2014, 2018, 2022년 남자 월드컵을 대상으로 한다. 실시간 경기 결과, 2026년 대회, 여자 월드컵, 승부 예측 및 전술 영상 분석은 첫 버전에서 제외한다.

## 3. 데이터 수집

| 데이터 출처 | 데이터 종류 | 활용 계획 |
|---|---|---|
| [Fjelstul World Cup Database](https://github.com/jfjelstul/worldcup) | CSV, JSON, SQLite | 기본 데이터 및 평가 정답 생성 |
| [WorldCups.ai](https://www.worldcups.ai/data) | 월드컵 정형 데이터 | 데이터 보완 |
| [WorldCups.ai Codebook](https://www.worldcups.ai/docs) | 테이블 및 필드 정의 | 스키마 확인 |
| [Wikidata](https://query.wikidata.org/) | 엔티티 및 관계 | 선수·감독 식별자, 다국어 이름 보완(선택) |
| [StatsBomb Open Data](https://github.com/statsbomb/open-data) | 경기 이벤트 | 전술 및 플레이 스타일 분석(추후) |

초기 버전은 Fjelstul 데이터만 사용한다. 원본 파일, 버전, 취득일, 출처, 라이선스를 기록한다. GitHub README에는 CC BY-NC-SA 4.0, WorldCups.ai 다운로드 페이지에는 CC BY-SA 4.0으로 표시되어 있으므로 실제 취득 경로 및 버전의 적용 조건을 확인한다. 초기 용도는 비상업적 개인 연구로 제한하고, 데이터셋·모델 공개 및 상업화 전 이용 조건을 별도로 검토한다.

```bash
git clone https://github.com/jfjelstul/worldcup.git data/raw/worldcup
```

### 주요 데이터 엔티티

| 엔티티 | 주요 정보 |
|---|---|
| Tournament | 개최 연도, 개최국, 우승국 |
| Team | 국가대표팀, 대회별 성적 |
| Player | 선수 ID, 이름, 국적, 포지션 |
| Manager | 감독 ID, 이름, 지도 국가 |
| Match | 경기 ID, 대회, 단계, 참가 팀, 결과 |
| Goal | 경기 ID, 득점 선수, 득점 시각 |
| Squad / Appearance | 대회별 선수단, 실제 경기 출전 |
| Award | 수상 종류, 대회, 수상자 |

실제 테이블·필드명은 원본 스키마에 맞춰 매핑한다. 승부차기 득점과 경기 중 득점, 선수단 등록과 실제 출전, 자책골 등을 구분한다.

## 4. 전체 아키텍처

### 4.1 오프라인 학습 파이프라인

```mermaid
flowchart TD
    A[World Cup CSV / SQLite] --> B[Python ETL 및 정규화]
    B --> C[(Canonical SQLite)]
    C --> D[월드컵 지식 문서 생성]
    D --> E[LLM Wiki]
    D --> F[Generator LLM + SQL 검증]
    E --> G[Graph RAG 인덱싱]
    F --> H[Reflection QA JSONL]
    H --> I[Qwen 1.5B QLoRA SFT]
    I --> J[World Cup Memory Model]
```

Canonical SQLite는 원본 사실 검증 및 평가 정답 생성에 활용한다. 순수 MeMo 실험의 추론에는 제공하지 않는다. LLM Wiki를 MeMo 입력으로 사용하는 실험은 별도 실험군으로 구분한다.

### 4.2 온라인 추론 파이프라인

```mermaid
flowchart TD
    U[사용자 질문] --> A[FastAPI]
    A --> E[Executive LLM]
    E -->|하위 질의| M[World Cup Memory Model]
    M -->|지식 응답| E
    E -. 하이브리드 실험에서만 .-> G[Graph RAG]
    G -. 근거 문서 .-> E
    E --> R[최종 답변]
```

| 구성 요소 | 역할 |
|---|---|
| Generator | 원본 지식을 Reflection QA로 변환하는 범용 LLM |
| Memory | 월드컵 지식을 학습한 Qwen2.5-1.5B |
| Executive | 질문 분석, 하위 질의 생성, 응답 종합 및 종료 판단 |

Generator와 Executive는 외부 LLM API를 사용하고, 로컬 GPU는 Memory 학습 및 추론에 사용한다. MeMo는 별도의 신규 LLM 아키텍처가 아니라 이러한 지식 학습 및 활용 방법론이다.

## 5. 데이터 전처리 및 지식 문서 생성

CSV/SQLite 원본을 정규화한 후 ID를 기준으로 조인한다. 다음과 같은 단위로 문서를 생성한다.

```text
data/documents/
├── tournaments/2022.md
├── teams/argentina_2022.md
├── players/lionel_messi.md
├── matches/2022_final.md
├── managers/lionel_scaloni.md
└── awards/2022.md
```

문서 예시:

```markdown
# 2022 FIFA World Cup

- 개최국: 카타르
- 우승국: 아르헨티나
- 준우승국: 프랑스
- 결승전: 3-3 (연장 종료), 승부차기 4-2
- 골든볼: 리오넬 메시
- 골든부트: 킬리안 음바페
```

문서마다 `document_id`, `source_table`, `source_record_ids`, `dataset_version`을 메타데이터로 관리한다. 이름의 한국어/영어 표기는 동일한 엔티티 ID에 연결한다. LLM Wiki 요약본만 보존하지 않고 원본 근거도 유지한다.

## 6. Reflection QA 데이터 생성

MeMo의 5단계 데이터 합성 방식을 월드컵 정형 데이터에 적용한다. SQL로 검증 가능한 사실은 Python/SQL로 먼저 생성하고, Generator LLM은 질문 표현 다양화와 관계형 QA 생성에 활용한다. 이 SQL 기반 방식은 프로젝트 자체의 변형으로, 논문 원본 구현과 구분한다.

| 단계 | 설명 | 예시 |
|---|---|---|
| Fact Extraction | 개별 사실 추출 | 2022년 월드컵 우승국은? → 아르헨티나 |
| Consolidation | 관련 사실 통합 | 2022년 결승 참가국과 우승국은? → 아르헨티나, 프랑스 / 아르헨티나 |
| Verification | 독립적인 질문으로 수정하고 정답 검증 | '그 대회 우승국은?' → '2022년 FIFA 남자 월드컵 우승국은?' |
| Entity Surfacing | 특징으로부터 엔티티 역추론 | 2022년 골든볼을 받은 아르헨티나 선수는? → 리오넬 메시 |
| Cross-document Synthesis | 여러 문서의 사실 결합 | 2018년 우승국과 2022년 결승에서 패한 국가는 동일한가? → 예, 프랑스 |

### 학습 데이터 유형

| 유형 | 초기 목표 비중 |
|---|---:|
| 단일 사실 질의 | 35% |
| 사실 통합 및 비교 | 25% |
| 역방향 엔티티 질의 | 15% |
| 문서 간 다단계 추론 | 20% |
| 학습 범위 밖 / 답변 불가 질의 | 5% |

비중은 논문 설정이 아니라 초기 실험 제안이다. 학습 범위 밖 질의에는 모른다고 답하도록 학습하되, 실제 학습한 사실과 충돌하지 않는지 검사한다.

### QA 저장 형식 (검증 및 추적용)

```json
{
  "id": "qa_000001",
  "question": "2018년 월드컵 우승국과 2022년 월드컵 준우승국은 동일한가?",
  "answer": "예. 두 경우 모두 프랑스입니다.",
  "qa_type": "cross_document",
  "source_ids": ["tournament_2018", "tournament_2022"],
  "verified": true
}
```

### 최종 학습용 JSONL 형식

한 줄에 JSON 객체 하나를 저장한다.

```jsonl
{"messages":[{"role":"user","content":"2018년 월드컵 우승국과 2022년 월드컵 준우승국은 동일한가?"},{"role":"assistant","content":"예. 두 경우 모두 프랑스입니다."}]}
```

학습 시에는 Qwen의 chat template을 적용한다. 정답 근거 문서는 입력에 포함하지 않는다. 그래야 Memory Model이 추론 시 원본 문서 없이 응답하는 조건을 검증할 수 있다.

### 품질 검증 및 데이터 분할

- 모든 QA는 원본 레코드로 사실 확인
- 의미상 중복 질문, 잘못된 연도 및 이름, 모호한 질문 제거
- 테스트 질문은 학습용 질문 생성 전에 독립적으로 정의하고 격리
- 동일한 질문의 단순 표현 변형이 train/test에 나뉘지 않도록 그룹 단위 분할
- 동일 지식에 대한 새로운 질문(일반화)과 학습하지 않은 사실(범위 밖 대응)은 별도 평가
- 다단계 테스트에서는 구성 사실은 학습에 포함할 수 있으나 정답 관계를 직접 묻는 동일·유사 QA는 학습에서 제외

| 데이터 | 초기 목표 |
|---|---:|
| Train | 5,000 QA |
| Validation | 500 QA |
| Test | 500 QA |

처음에는 train 200~500 QA로 파이프라인을 검증한 뒤 확대한다. 숫자는 실제 확보량이 아닌 목표다.

## 7. Memory Model 파인튜닝

- Base: [Qwen2.5-1.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct)
- 4bit 모델: [Unsloth Qwen2.5-1.5B](https://huggingface.co/unsloth/Qwen2.5-1.5B-Instruct-unsloth-bnb-4bit)
- 학습: Unsloth + Transformers + TRL + PEFT
- 학습 방식: 4bit QLoRA 기반 SFT

| 하이퍼파라미터 | 초기값 |
|---|---|
| Quantization | 4bit NF4 |
| LoRA rank | 16 |
| LoRA alpha | 32 |
| LoRA target | Attention + MLP linear layers |
| Per-device batch size | 1 |
| Gradient accumulation | 8 |
| Max sequence length | 1024 |
| Epoch | 3 |
| Learning rate | 2e-4 |
| Precision | BF16(지원 환경 확인) |
| Optimizer | 8bit AdamW |
| Gradient checkpointing | 활성화 |
| Seed | 42 |

RTX 4060의 실제 가용 VRAM은 OS 및 다른 프로세스에 영향을 받는다. 소규모 smoke test에서 GPU peak memory 및 처리 속도를 확인한다. OOM 발생 시 sequence length를 512로 줄이고, 필요하면 LoRA rank를 8로 축소한다. 위 설정은 실측한 값이 아니다.

학습 로그: train/eval loss, learning rate, tokens/sec, peak VRAM, 학습 시간, 체크포인트별 QA 정확도. Loss 감소만으로 지식 습득을 판단하지 않는다.

논문에서는 Full SFT가 LoRA보다 좋은 결과를 보인 조건이 있으므로, QLoRA는 8GB GPU에 맞춘 실용적인 변형이며 논문 성능의 완전 재현을 목표로 하지 않는다.

## 8. 추론 서버 및 Executive 구현

### Memory API

MVP는 FastAPI + Transformers/PEFT로 모델을 한 번 로드한 뒤 요청을 처리한다. vLLM 또는 GGUF 기반 서빙은 추후 메모리와 성능을 측정해 선택한다.

```http
POST /api/v1/memory/query
Content-Type: application/json
```

```json
{"question":"2022년 월드컵 우승국은?"}
```

응답 예시(계약 설계, 실측값 아님):

```json
{"answer":"아르헨티나", "model_version":"worldcup-memory-v0.1"}
```

### Executive 질의 절차

1. 질문에서 대회 연도, 선수, 국가 등의 엔티티 식별
2. 필요한 하위 질의 생성 및 Memory API 호출
3. 응답을 바탕으로 누락된 정보 또는 추가 질의 판단
4. 최대 반복 횟수(초기 3회) 및 timeout 적용
5. 답변 종합, 정보 부족 시 불확실성 표시

질문 예시: `2018년 월드컵 우승국은 다음 월드컵에서 어떤 성적을 기록했는가?`

- Memory 질의 1: 2018년 월드컵 우승국은? → 프랑스
- Memory 질의 2: 프랑스의 2022년 월드컵 성적은? → 준우승
- Executive 답변: 프랑스는 2018년 우승했고 2022년에는 준우승했다.

순수 MeMo에서는 원본 검색을 사용하지 않는다. 하이브리드 모드에서는 Graph RAG 근거를 함께 조회해 Memory 응답을 검증하고 출처를 표시한다. 모델이 생성한 답변 자체는 출처로 취급하지 않는다.

## 9. 성능 평가 및 실험 설계

| ID | 실험군 | 목적 |
|---|---|---|
| A | Executive 단독 | 사전 학습된 지식의 기준점 |
| B | Vanilla Vector RAG | 일반 검색 기준점 |
| C | LLM Wiki + Graph RAG | 기존 프로젝트 성능 |
| D | 일반 QA + Qwen QLoRA + Executive | 단순 지식 파인튜닝 효과 |
| E | Reflection QA + Qwen QLoRA + Executive 단일 질의 | 학습 데이터 구성 효과 |
| F | Reflection QA + Qwen QLoRA + Executive 반복 질의 | MeMo 방식 검증 |
| G | LLM Wiki + Graph RAG + MeMo | 하이브리드 효과 |
| H | Oracle (정답 근거 문서 제공) | 이상적 검색 조건의 참고점 |

D와 E는 동일한 Executive 단일 질의 정책을 사용한다. D~F는 모델, 학습 예산, 질문 언어 등을 최대한 통제한다. 별도로 파인튜닝 전후 Qwen 단독 성능도 측정한다. LLM Wiki로 Reflection QA를 생성하는 변형은 F와 비교하는 추가 실험으로 둔다.

### 평가 지표

| 지표 | 측정 방법 |
|---|---|
| Exact Match | 정규화된 정답과 일치 여부 |
| Token/Set F1 | 복수 답변에 대한 부분 일치 |
| Multi-hop Accuracy | 여러 사실을 결합하는 질문의 정확도 |
| Unsupported Claim Rate | 원본 근거가 없는 사실 주장 비율 |
| Abstention Accuracy | 답변 불가 질문에서 올바른 거절 여부 |
| Latency | 평균 및 P95, end-to-end 기준 |
| LLM/API Cost | 질문당 호출 횟수, 토큰 및 비용 |
| Build Cost | 데이터 생성, 인덱싱, 학습 시간 및 비용 |
| Update Cost | 신규 대회 반영 비용 및 이전 지식 유지율 |
| Peak VRAM | 학습 및 추론 시 각각 측정 |

동일한 원본 데이터, 테스트 질문, Executive 모델 및 답변 생성 설정으로 비교한다. 검색/반복 질의 예산도 통제하거나 별도로 공개한다. 월드컵 유명 사실은 기존 LLM이 이미 알고 있을 수 있으므로 A와 파인튜닝 전 Qwen을 기준점으로 사용하고, 덜 알려진 출전·경기·관계 질문도 포함한다. 정확도 개선이 미리 보장되는 것은 아니다.

## 10. 기술 스택

| 영역 | 기술 |
|---|---|
| 개발 환경 | WSL2 Ubuntu, Python, CUDA, PyTorch |
| 데이터 처리 | pandas, SQLite, Python |
| Generator / Executive | GPT API 또는 동급 외부 LLM API |
| Memory Model | Qwen2.5-1.5B-Instruct |
| Fine-tuning | Unsloth, Transformers, TRL, PEFT, bitsandbytes |
| 모델 서빙 | FastAPI, Transformers/PEFT (MVP) |
| Graph RAG | 기존 LLM Wiki + Graph RAG 프로젝트 재사용 |
| 평가 | Python, pytest, CSV/JSON 리포트 |
| 서비스 백엔드 | Spring Boot (확장 단계) |
| 실험 관리 | 로컬 JSON/CSV, TensorBoard 또는 W&B(선택) |

API 비용, 외부 LLM 종류, 기존 그래프 및 벡터 저장소는 실제 구현 시 확정한다. MVP에서는 별도의 Spring Boot 서버나 프론트엔드 없이 Python으로 핵심 연구 가설부터 검증한다.

## 11. 프로젝트 디렉터리

```text
worldcup-memory/
├── README.md
├── configs/
│   ├── training.yaml
│   └── evaluation.yaml
├── data/
│   ├── raw/
│   ├── processed/
│   ├── documents/
│   ├── reflection_qa/
│   └── splits/
├── src/
│   ├── ingestion/
│   ├── preprocessing/
│   ├── wiki/
│   ├── synthesis/
│   ├── training/
│   ├── memory/
│   ├── executive/
│   ├── retrieval/
│   └── evaluation/
├── api/
├── tests/
├── models/
├── experiments/
├── reports/
├── requirements.txt
├── .env.example
└── .gitignore
```

API 키, 원본 데이터, 모델 체크포인트는 기본적으로 Git에 포함하지 않는다. 데이터 버전, 프롬프트 버전, 학습 설정, 라이브러리 버전, 평가 결과는 기록한다.

## 12. 개발 로드맵

| 단계 | 작업 | 완료 기준 |
|---|---|---|
| 1 | 데이터 다운로드, 스키마 분석, 정규화 | 6개 대회 데이터 조회 및 검증 |
| 2 | 지식 문서 및 SQL 기반 QA 생성 | 검증된 샘플 QA 200~500개 |
| 3 | QLoRA 환경 구축 및 smoke test | RTX 4060에서 학습 및 어댑터 저장 성공 |
| 4 | Reflection QA 전체 데이터셋 생성 | 목표 5,000/500/500 QA, 중복·오답 검증 |
| 5 | Memory Model 학습 및 단독 평가 | 베이스라인 대비 정확도 및 VRAM 측정 |
| 6 | Executive 연동 및 RAG 비교 | A~H 실험 결과표 작성 |
| 7 | 하이브리드 및 서비스 확장 | 답변 출처 및 성능 개선 여부 확인 |

### 첫 번째 구현 체크리스트

- [ ] WSL2에서 `nvidia-smi` 확인
- [ ] Python/CUDA/PyTorch 환경 구성
- [ ] Fjelstul 데이터 다운로드 및 버전·라이선스 기록
- [ ] 2022년 대회 데이터로 ETL 및 스키마 확인
- [ ] SQL로 검증 가능한 QA 200~500개 생성
- [ ] 별도 평가 질문 생성 및 격리
- [ ] Qwen2.5-1.5B 파인튜닝 전 정확도 측정
- [ ] QLoRA smoke test 및 VRAM 기록
- [ ] 파인튜닝 후 정확도 비교
- [ ] 2002~2022년 전체 범위로 확대

## 13. 향후 확장

- 1930~2022년 전체 남자 월드컵 및 여자 월드컵 확장
- 신규 대회 데이터에 대한 추가 학습 및 모델 병합 실험
- 선수 커리어, 클럽 축구, 전술 이벤트 데이터 확장
- SQL Tool Calling으로 정확한 숫자 집계 제공(순수 MeMo와 별도 모드)
- Spring Boot 기반 채팅 및 모델 버전 관리, 비교 대시보드 구축

## 14. 기대 결과 및 한계

본 프로젝트의 핵심은 월드컵 지식 챗봇 자체가 아니라 동일한 지식을 외부 데이터 구조와 모델 파라미터에 각각 저장했을 때 어떤 차이가 발생하는지 측정하는 데 있다.

1.5B 모델은 정확한 수치, 많은 엔티티 및 복합 관계 학습에 한계가 있을 수 있다. QLoRA가 Full SFT의 결과를 재현한다는 보장은 없으며, MeMo가 기존 Graph RAG보다 우수하다는 결론도 실험 전에는 내리지 않는다. 특히 정확한 집계, 최신 정보, 출처 추적에는 SQL이나 RAG가 더 적합할 수 있다.

## 15. 참고 자료

- MeMo 논문: https://arxiv.org/abs/2605.15156
- MeMo 공식 코드: https://github.com/arunv3rma/MeMo
- Fjelstul World Cup Database: https://github.com/jfjelstul/worldcup
- WorldCups.ai: https://www.worldcups.ai/data
- Qwen2.5-1.5B-Instruct: https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct
- Unsloth: https://github.com/unslothai/unsloth

---

**프로젝트 연구 질문:** Reflection QA를 통해 학습한 소형 파라메트릭 메모리는 월드컵의 단일 사실 및 복합 관계 질의에서 기존 LLM Wiki + Graph RAG와 비교해 어떤 정확도, 비용, 지식 갱신 특성을 보이는가?
