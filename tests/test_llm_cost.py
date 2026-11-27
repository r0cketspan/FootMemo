# -*- coding: utf-8 -*-
"""04-llm-wrapper 단위테스트: 단가·하드캡 원장·LLMClient·비용 리포트.

원칙: 가짜 Transport·임시 SQLite 만 사용 — 네트워크·실제 OpenAI 호출 0(비용 발생 금지, NFR-07).
tiktoken 실제 인코딩이 필요한 케이스만 network 마커(기본 deselect). 케이스 ID 는 04-llm-wrapper/test.md 기준.
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from footmemo import cli
from footmemo.db.models import ApiUsage, Base
from footmemo.db.session import make_engine, make_session_factory
from footmemo.llm.client import (
    ChatRequest,
    ChatResponse,
    LLMCallError,
    LLMClient,
    LLMResponseFormatError,
    TransportError,
    _map_openai_error,
)
from footmemo.llm.cost import (
    CostCapExceeded,
    CostLedger,
    ModelPrice,
    Pricing,
    PricingError,
    cost_usd,
    estimate_input_tokens,
    load_pricing,
)
from footmemo.llm.usage_report import usage_summary

MSG = [{"role": "user", "content": "hi"}]


# ─────────────────────────────────────────────
# 테스트 단가표
# - 단가를 크게 잡아 토큰 수 = 비용(USD) 계산이 단순해지게
# ─────────────────────────────────────────────
def make_pricing(cap: float = 1.0) -> Pricing:
    """모델 'm' 하나와 지정 캡을 가진 Pricing 을 만든다."""
    return Pricing(hard_cap_usd=cap, default_model="m", models={"m": ModelPrice(1_000_000.0, 2_000_000.0)})


# ─────────────────────────────────────────────
# 임시 원장 DB 세션 팩토리
# - sqlite_immediate=True — 실제 원장과 같은 엔진 설정
# ─────────────────────────────────────────────
@pytest.fixture
def factory(tmp_path):
    """tmp SQLite 에 테이블을 만들고 세션 팩토리를 반환한다."""
    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}", sqlite_immediate=True)
    Base.metadata.create_all(engine)
    yield make_session_factory(engine)
    engine.dispose()


# ─────────────────────────────────────────────
# 기본 테스트 단가표
# - 캡 1.0
# ─────────────────────────────────────────────
@pytest.fixture
def pricing() -> Pricing:
    """캡 1.0 단가표."""
    return make_pricing()


# ─────────────────────────────────────────────
# 테스트 원장
# ─────────────────────────────────────────────
@pytest.fixture
def ledger(factory, pricing) -> CostLedger:
    """factory·pricing 기반 CostLedger."""
    return CostLedger(factory, pricing)


# ─────────────────────────────────────────────
# api_usage 행 직접 추가
# - 누적·예약 상태를 미리 만들어 캡 판정 검증
# ─────────────────────────────────────────────
def add_row(factory, *, purpose="qa_gen", status="committed", estimated=0.0, cost=0.0,
            input_tokens=None, output_tokens=None, created_at=None) -> None:
    """지정 상태·비용의 api_usage 행을 넣는다."""
    with factory() as s, s.begin():
        row = ApiUsage(purpose=purpose, model="m", status=status, estimated_cost_usd=estimated,
                       cost_usd=cost, input_tokens=input_tokens, output_tokens=output_tokens)
        if created_at is not None:
            row.created_at = created_at
        s.add(row)


# ─────────────────────────────────────────────
# api_usage 전체 행
# ─────────────────────────────────────────────
def rows(factory) -> list[ApiUsage]:
    """id 순 api_usage 행 목록."""
    with factory() as s:
        return list(s.scalars(select(ApiUsage).order_by(ApiUsage.id)))


# ─────────────────────────────────────────────
# api_usage 행 수
# ─────────────────────────────────────────────
def count(factory) -> int:
    """api_usage 행 수."""
    with factory() as s:
        return s.scalar(select(func.count()).select_from(ApiUsage))


# ─────────────────────────────────────────────
# 가짜 Transport
# - 미리 정한 응답·예외를 순서대로 반환, 호출 기록
# ─────────────────────────────────────────────
class FakeTransport:
    """OpenAI 대신 결과 목록을 순서대로 돌려주는 Transport."""
    # ─────────────────────────────────────────────
    # 결과 목록 저장
    # ─────────────────────────────────────────────
    def __init__(self, *results) -> None:
        """반환할 응답·예외 목록을 저장한다."""
        self.results = list(results)
        self.calls: list[tuple[ChatRequest, float]] = []

    # ─────────────────────────────────────────────
    # 다음 결과 반환
    # - 예외 객체면 raise
    # ─────────────────────────────────────────────
    def __call__(self, request: ChatRequest, *, timeout_s: float) -> ChatResponse:
        """요청을 기록하고 다음 결과를 반환하거나 던진다."""
        self.calls.append((request, timeout_s))
        item = self.results.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


# ─────────────────────────────────────────────
# 가짜 sleep
# - 백오프 시간만 기록 — 테스트가 실제로 기다리지 않게
# ─────────────────────────────────────────────
class FakeSleep:
    """sleep 호출 인자를 기록한다."""
    # ─────────────────────────────────────────────
    # 기록 초기화
    # ─────────────────────────────────────────────
    def __init__(self) -> None:
        """호출 기록 목록을 만든다."""
        self.calls: list[float] = []

    # ─────────────────────────────────────────────
    # sleep 기록
    # ─────────────────────────────────────────────
    def __call__(self, seconds: float) -> None:
        """대기 시간을 기록만 한다."""
        self.calls.append(seconds)


# ─────────────────────────────────────────────
# LLMClient 팩토리 fixture
# - 토큰 추정 0, 재시도 2회, 백오프 1초 기본
# ─────────────────────────────────────────────
@pytest.fixture
def make_client(factory):
    """가짜 Transport·sleep 을 주입한 LLMClient 를 만드는 함수를 반환한다."""
    # ─────────────────────────────────────────────
    # 클라이언트 생성
    # ─────────────────────────────────────────────
    def _make(*results, cap: float = 100.0, **kw):
        """(client, transport, sleep) 을 만든다."""
        pricing = make_pricing(cap)
        transport = FakeTransport(*results)
        sleep = FakeSleep()
        params = dict(transport=transport, ledger=CostLedger(factory, pricing), pricing=pricing,
                      token_counter=lambda msgs: 0, max_retries=2, backoff_s=1.0, sleep=sleep)
        params.update(kw)
        return LLMClient(**params), transport, sleep
    return _make


# ─────────────────────────────────────────────
# 성공 응답
# ─────────────────────────────────────────────
def ok(text="hi", i=2, o=3) -> ChatResponse:
    """가짜 성공 ChatResponse."""
    return ChatResponse(text, i, o, "m")


# ─────────────────────────────────────────────
# 재시도 가능 오류
# ─────────────────────────────────────────────
def retryable() -> TransportError:
    """retryable=True TransportError."""
    return TransportError("busy", retryable=True)


# ---------------------------------------------------------------- 단가·비용

# ─────────────────────────────────────────────
# 실제 pricing.yaml 로드
# - 04 test.md P1
# ─────────────────────────────────────────────
def test_p1_real_pricing(repo_root):
    """캡 20, 기본 gpt-4o-mini 와 단가가 기대값이다."""
    p = load_pricing(repo_root / "configs" / "pricing.yaml")
    assert p.hard_cap_usd == 20.0
    assert p.default_model == "gpt-4o-mini"
    assert p.price("gpt-4o-mini") == ModelPrice(0.15, 0.60)


# ─────────────────────────────────────────────
# 기본 경로 pricing 로드
# - 04 test.md P1 변형
# ─────────────────────────────────────────────
def test_p1b_default_path(repo_root, isolated_root):
    """경로 생략 시 configs/pricing.yaml 을 읽는다."""
    shutil.copytree(repo_root / "configs", isolated_root / "configs")
    assert load_pricing().hard_cap_usd == 20.0


# ─────────────────────────────────────────────
# 비용 계산
# - 04 test.md P2
# ─────────────────────────────────────────────
def test_p2_cost():
    """토큰 수 × 단가로 USD 를 계산한다."""
    assert cost_usd(ModelPrice(0.15, 0.60), 1_000_000, 500_000) == pytest.approx(0.45, abs=1e-12)


# ─────────────────────────────────────────────
# 미등록 모델
# - 04 test.md P3
# ─────────────────────────────────────────────
def test_p3_unknown_model(pricing):
    """단가 없는 모델은 PricingError."""
    with pytest.raises(PricingError, match="단가 미정 모델"):
        pricing.price("x")


# ─────────────────────────────────────────────
# 잘못된 단가 파일
# - 04 test.md P4
# ─────────────────────────────────────────────
@pytest.mark.parametrize("body", [
    "hard_cap_usd: 0\ndefault_model: m\nmodels:\n  m: {input_per_1m_usd: 1, output_per_1m_usd: 1}\n",
    "hard_cap_usd: 1\ndefault_model: x\nmodels:\n  m: {input_per_1m_usd: 1, output_per_1m_usd: 1}\n",
    "hard_cap_usd: 1\ndefault_model: m\nmodels:\n  m: {input_per_1m_usd: -1, output_per_1m_usd: 1}\n",
])
def test_p4_invalid_file(tmp_path, body):
    """캡 0·기본 모델 미등록은 PricingError."""
    path = tmp_path / "pricing.yaml"
    path.write_text(body)
    with pytest.raises(PricingError):
        load_pricing(path)


# ─────────────────────────────────────────────
# 단가 파일 없음
# - 04 test.md P4 변형
# ─────────────────────────────────────────────
def test_p4b_missing_file(tmp_path):
    """파일이 없으면 PricingError."""
    with pytest.raises(PricingError):
        load_pricing(tmp_path / "none.yaml")


# ---------------------------------------------------------------- 하드캡(원장)

# ─────────────────────────────────────────────
# 캡과 같으면 허용
# - 04 test.md C1
# ─────────────────────────────────────────────
def test_c1_equal_cap_allowed(ledger, factory):
    """누적+추정이 캡과 같으면 예약된다."""
    ledger.reserve(purpose="qa_gen", model="m", estimated_cost_usd=1.0)
    assert [(r.status, r.estimated_cost_usd) for r in rows(factory)] == [("reserved", 1.0)]


# ─────────────────────────────────────────────
# 캡 초과 차단
# - 04 test.md C2
# ─────────────────────────────────────────────
def test_c2_exceeded(ledger, factory):
    """확정 누적+추정이 캡을 넘으면 CostCapExceeded, 행 불변."""
    add_row(factory, cost=0.6)
    with pytest.raises(CostCapExceeded) as ei:
        ledger.reserve(purpose="qa_gen", model="m", estimated_cost_usd=0.5)
    assert ei.value.committed_usd == pytest.approx(0.6)
    assert ei.value.estimate_usd == 0.5
    assert ei.value.cap_usd == 1.0
    assert count(factory) == 1


# ─────────────────────────────────────────────
# 예약 포함 판정
# - 04 test.md C3
# ─────────────────────────────────────────────
def test_c3_reserved_counts(ledger, factory):
    """reserved 추정도 캡 판정에 포함된다."""
    add_row(factory, status="reserved", estimated=0.6)
    with pytest.raises(CostCapExceeded) as ei:
        ledger.reserve(purpose="verify", model="m", estimated_cost_usd=0.5)
    assert ei.value.reserved_usd == pytest.approx(0.6)
    assert count(factory) == 1


# ─────────────────────────────────────────────
# failed 미포함
# - 04 test.md C4
# ─────────────────────────────────────────────
def test_c4_failed_excluded(ledger, factory):
    """failed 행은 캡 판정에서 제외된다."""
    add_row(factory, status="failed", estimated=5.0, cost=0.0)
    ledger.reserve(purpose="eval", model="m", estimated_cost_usd=0.9)
    assert ledger.totals().reserved_usd == pytest.approx(0.9)


# ─────────────────────────────────────────────
# 예약 확정
# - 04 test.md C5
# ─────────────────────────────────────────────
def test_c5_commit(ledger, factory):
    """commit 후 상태·토큰·비용이 기록된다."""
    uid = ledger.reserve(purpose="qa_gen", model="m", estimated_cost_usd=0.5)
    ledger.commit(uid, input_tokens=3, output_tokens=4, cost_usd=0.1)
    r = rows(factory)[0]
    assert (r.status, r.input_tokens, r.output_tokens, r.cost_usd) == ("committed", 3, 4, 0.1)
    assert ledger.totals().committed_usd == pytest.approx(0.1)
    assert ledger.totals().reserved_usd == 0.0


# ─────────────────────────────────────────────
# 예약 실패
# - 04 test.md C6
# ─────────────────────────────────────────────
def test_c6_fail(ledger, factory):
    """fail 후 상태 failed, 비용 0."""
    uid = ledger.reserve(purpose="qa_gen", model="m", estimated_cost_usd=0.5)
    ledger.fail(uid)
    r = rows(factory)[0]
    assert (r.status, r.cost_usd, r.input_tokens, r.output_tokens) == ("failed", 0.0, None, None)


# ─────────────────────────────────────────────
# 이중 확정 방지
# - 04 test.md C7
# ─────────────────────────────────────────────
def test_c7_double_finish(ledger):
    """이미 끝난 예약을 다시 확정하면 ValueError."""
    uid = ledger.reserve(purpose="qa_gen", model="m", estimated_cost_usd=0.5)
    ledger.commit(uid, input_tokens=1, output_tokens=1, cost_usd=0.1)
    with pytest.raises(ValueError):
        ledger.commit(uid, input_tokens=1, output_tokens=1, cost_usd=0.1)
    with pytest.raises(ValueError):
        ledger.fail(uid)
    with pytest.raises(ValueError):
        ledger.fail(9999)


# ─────────────────────────────────────────────
# purpose 검증
# - 04 test.md C8
# ─────────────────────────────────────────────
def test_c8_purpose(ledger, factory):
    """허용되지 않은 purpose 는 ValueError, 행 없음."""
    with pytest.raises(ValueError):
        ledger.reserve(purpose="chat", model="m", estimated_cost_usd=0.1)
    assert count(factory) == 0


# ─────────────────────────────────────────────
# 캡 초과 메시지
# - 04 test.md C9
# ─────────────────────────────────────────────
def test_c9_message(ledger, factory):
    """메시지에 '비용 하드캡 초과', exit_code 4."""
    add_row(factory, cost=0.6)
    with pytest.raises(CostCapExceeded) as ei:
        ledger.reserve(purpose="qa_gen", model="m", estimated_cost_usd=0.5)
    assert "비용 하드캡 초과" in str(ei.value)
    assert ei.value.exit_code == 4 == cli.EXIT_COST_CAP


# ─────────────────────────────────────────────
# 원장 엔진 IMMEDIATE
# - 04 spec 3장 (test.md 외 추가)
# - stack 6-D 예약 직렬화
# ─────────────────────────────────────────────
def test_c10_ledger_engine_is_immediate(factory):
    """예약 트랜잭션은 BEGIN IMMEDIATE(프로세스 간 직렬화). 쓰기 잠금을 잡은 동안 다른 쓰기 BEGIN 은 대기·실패."""
    import sqlite3

    db_path = factory.kw["bind"].url.database
    with factory() as s, s.begin():
        s.execute(select(func.count()).select_from(ApiUsage))
        other = sqlite3.connect(db_path, timeout=0.05, isolation_level=None)
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("BEGIN IMMEDIATE")
        finally:
            other.close()


# ---------------------------------------------------------------- LLMClient.chat

# ─────────────────────────────────────────────
# 정상 호출
# - 04 test.md L1
# ─────────────────────────────────────────────
def test_l1_ok(make_client, factory):
    """성공 시 텍스트·비용·시도 횟수가 맞고 committed 1행."""
    client, transport, _ = make_client(ok("hi", 2, 3))
    r = client.chat(purpose="qa_gen", messages=MSG, max_tokens=10)
    assert (r.text, r.cost_usd, r.attempts, r.input_tokens, r.output_tokens) == ("hi", 8.0, 1, 2, 3)
    assert r.data is None
    [row] = rows(factory)
    assert (row.id, row.status, row.cost_usd, row.estimated_cost_usd) == (r.usage_id, "committed", 8.0, 20.0)
    request, timeout = transport.calls[0]
    assert request.max_tokens == 10 and request.response_format is None and timeout == 30.0


# ─────────────────────────────────────────────
# 추정에 max_tokens 사용
# - 04 test.md L2
# ─────────────────────────────────────────────
def test_l2_estimate_uses_max_tokens(make_client, factory):
    """출력 상한 기준 추정이 캡을 넘으면 호출하지 않는다."""
    client, transport, _ = make_client(ok(), cap=19.0)
    with pytest.raises(CostCapExceeded):
        client.chat(purpose="qa_gen", messages=MSG, max_tokens=10)
    assert transport.calls == []
    assert count(factory) == 0


# ─────────────────────────────────────────────
# 추정이 캡과 같으면 허용
# - 04 test.md L3
# ─────────────────────────────────────────────
def test_l3_equal_cap_allowed(make_client):
    """추정이 캡과 같으면 호출한다."""
    client, _, _ = make_client(ok("hi", 0, 0), cap=20.0)
    assert client.chat(purpose="qa_gen", messages=MSG, max_tokens=10).text == "hi"


# ─────────────────────────────────────────────
# 재시도 후 성공
# - 04 test.md L4
# ─────────────────────────────────────────────
def test_l4_retry_then_ok(make_client, factory):
    """두 번 재시도 후 성공, 백오프 1·2초, 예약 1건."""
    client, _, sleep = make_client(retryable(), retryable(), ok())
    r = client.chat(purpose="verify", messages=MSG, max_tokens=10)
    assert r.attempts == 3
    assert sleep.calls == [1.0, 2.0]
    assert [x.status for x in rows(factory)] == ["committed"]


# ─────────────────────────────────────────────
# 재시도 소진
# - 04 test.md L5
# ─────────────────────────────────────────────
def test_l5_retry_exhausted(make_client, factory):
    """재시도 소진 시 LLMCallError, failed 1행 비용 0."""
    client, _, sleep = make_client(retryable(), retryable(), retryable())
    with pytest.raises(LLMCallError) as ei:
        client.chat(purpose="verify", messages=MSG, max_tokens=10)
    assert ei.value.attempts == 3 and "busy" in ei.value.last_error
    assert sleep.calls == [1.0, 2.0]
    assert [(x.status, x.cost_usd) for x in rows(factory)] == [("failed", 0.0)]


# ─────────────────────────────────────────────
# 재시도 불가 오류
# - 04 test.md L6
# ─────────────────────────────────────────────
def test_l6_non_retryable(make_client, factory):
    """재시도 불가 오류는 즉시 실패."""
    client, _, sleep = make_client(TransportError("400", retryable=False))
    with pytest.raises(LLMCallError) as ei:
        client.chat(purpose="eval", messages=MSG, max_tokens=10)
    assert ei.value.attempts == 1 and sleep.calls == []
    assert [x.status for x in rows(factory)] == ["failed"]


# ─────────────────────────────────────────────
# max_retries=0
# - 04 test.md L7
# ─────────────────────────────────────────────
def test_l7_no_retries(make_client):
    """재시도 없이 1회만 시도한다."""
    client, transport, sleep = make_client(retryable(), max_retries=0)
    with pytest.raises(LLMCallError) as ei:
        client.chat(purpose="eval", messages=MSG, max_tokens=10)
    assert ei.value.attempts == 1 and len(transport.calls) == 1 and sleep.calls == []


# ─────────────────────────────────────────────
# 예상 밖 예외
# - 04 test.md L8
# ─────────────────────────────────────────────
def test_l8_unexpected(make_client, factory):
    """예상 밖 예외는 전파되고 예약은 failed."""
    client, _, _ = make_client(RuntimeError("bug"))
    with pytest.raises(RuntimeError, match="bug"):
        client.chat(purpose="eval", messages=MSG, max_tokens=10)
    assert [x.status for x in rows(factory)] == ["failed"]


# ─────────────────────────────────────────────
# purpose 검증
# - 04 test.md L9
# ─────────────────────────────────────────────
def test_l9_purpose(make_client, factory):
    """잘못된 purpose 는 예약·호출 없이 ValueError."""
    client, transport, _ = make_client(ok())
    with pytest.raises(ValueError):
        client.chat(purpose="x", messages=MSG)
    assert count(factory) == 0 and transport.calls == []


# ─────────────────────────────────────────────
# 빈 messages
# - 04 test.md L10
# ─────────────────────────────────────────────
def test_l10_empty_messages(make_client, factory):
    """빈 messages 는 ValueError."""
    client, _, _ = make_client(ok())
    with pytest.raises(ValueError):
        client.chat(purpose="eval", messages=[])
    assert count(factory) == 0


# ─────────────────────────────────────────────
# 미등록 모델 호출
# - 04 test.md L10 변형 (입력 검증 실패 시 예약 없음)
# ─────────────────────────────────────────────
def test_l10b_unknown_model(make_client, factory):
    """단가 없는 모델은 예약 없이 PricingError."""
    client, _, _ = make_client(ok())
    with pytest.raises(PricingError):
        client.chat(purpose="eval", messages=MSG, model="x")
    assert count(factory) == 0


# ─────────────────────────────────────────────
# deadline 반영 timeout
# - 04 test.md L11
# ─────────────────────────────────────────────
def test_l11_deadline_timeout(make_client):
    """남은 시간이 timeout 보다 짧으면 남은 시간을 쓴다."""
    client, transport, _ = make_client(ok(), clock=lambda: 100.0, timeout_s=30.0)
    client.chat(purpose="executive", messages=MSG, max_tokens=10, deadline=105.0)
    assert transport.calls[0][1] == 5.0


# ─────────────────────────────────────────────
# deadline 경과
# - 04 test.md L12
# ─────────────────────────────────────────────
def test_l12_deadline_passed(make_client, factory):
    """마감이 지났으면 호출 없이 실패한다."""
    client, transport, _ = make_client(ok(), clock=lambda: 110.0)
    with pytest.raises(LLMCallError):
        client.chat(purpose="executive", messages=MSG, max_tokens=10, deadline=105.0)
    assert transport.calls == []
    assert [x.status for x in rows(factory)] == ["failed"]


# ─────────────────────────────────────────────
# deadline 안에서만 백오프
# - 04 test.md L13
# ─────────────────────────────────────────────
def test_l13_backoff_within_deadline(make_client):
    """백오프가 마감을 넘으면 기다리지 않고 실패한다."""
    client, transport, sleep = make_client(retryable(), ok(), clock=lambda: 100.0)
    with pytest.raises(LLMCallError):
        client.chat(purpose="executive", messages=MSG, max_tokens=10, deadline=100.5)
    assert sleep.calls == [] and len(transport.calls) == 1


# ─────────────────────────────────────────────
# ref 기록
# - 04 test.md L14
# ─────────────────────────────────────────────
def test_l14_ref(make_client, factory):
    """ref_type·ref_id 가 api_usage 에 기록된다."""
    client, _, _ = make_client(ok())
    client.chat(purpose="verify", messages=MSG, max_tokens=10, ref_type="chat_log", ref_id="12")
    [row] = rows(factory)
    assert (row.ref_type, row.ref_id, row.purpose) == ("chat_log", "12", "verify")


# ─────────────────────────────────────────────
# 기본 모델
# - 04 test.md L15
# ─────────────────────────────────────────────
def test_l15_default_model(make_client):
    """model 생략 시 단가표 기본 모델을 쓴다."""
    client, transport, _ = make_client(ok())
    r = client.chat(purpose="verify", messages=MSG, max_tokens=10, seed=7, temperature=0.3)
    request = transport.calls[0][0]
    assert request.model == "m" == r.model
    assert (request.seed, request.temperature, request.messages) == (7, 0.3, tuple(MSG))


# ---------------------------------------------------------------- chat_json

SCHEMA = {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"],
          "additionalProperties": False}


# ─────────────────────────────────────────────
# chat_json 정상
# - 04 test.md J1
# ─────────────────────────────────────────────
def test_j1_ok(make_client):
    """JSON 응답을 data 로 파싱하고 strict json_schema 를 요청한다."""
    client, transport, _ = make_client(ok('{"a": 1}'))
    r = client.chat_json(purpose="executive", messages=MSG, json_schema=SCHEMA, schema_name="s", max_tokens=10)
    assert r.data == {"a": 1}
    assert transport.calls[0][0].response_format == {
        "type": "json_schema", "json_schema": {"name": "s", "schema": SCHEMA, "strict": True}}


# ─────────────────────────────────────────────
# chat_json 파싱 실패·비객체
# - 04 test.md J2, J3
# ─────────────────────────────────────────────
@pytest.mark.parametrize("text", ["not json", "[1,2]"])
def test_j2_j3_bad_json(make_client, factory, text):
    """파싱 불가·비객체 응답은 LLMResponseFormatError, 비용은 committed."""
    client, _, _ = make_client(ok(text))
    with pytest.raises(LLMResponseFormatError) as ei:
        client.chat_json(purpose="executive", messages=MSG, json_schema=SCHEMA, schema_name="s", max_tokens=10)
    assert ei.value.result.cost_usd > 0 and ei.value.result.text == text
    assert [x.status for x in rows(factory)] == ["committed"]


# ---------------------------------------------------------------- OpenAI 예외 매핑

# ─────────────────────────────────────────────
# 상태코드 오류 객체 생성
# - SDK 내부 httpx 응답 더미
# ─────────────────────────────────────────────
def _status_error(cls, status):
    """지정 상태코드의 OpenAI 상태 오류 인스턴스를 만든다."""
    import httpx2

    response = httpx2.Response(status, request=httpx2.Request("POST", "https://example.invalid/v1"))
    return cls("err", response=response, body=None)


# ─────────────────────────────────────────────
# OpenAI 예외 재시도 매핑
# - 04 test.md E1~E4
# ─────────────────────────────────────────────
def test_e_mapping():
    """timeout·연결·429·5xx 는 재시도, 4xx 는 불가로 매핑된다."""
    import httpx2
    import openai

    request = httpx2.Request("POST", "https://example.invalid/v1")
    assert _map_openai_error(openai.APITimeoutError(request=request)).retryable is True
    assert _map_openai_error(openai.APIConnectionError(request=request)).retryable is True
    assert _map_openai_error(_status_error(openai.RateLimitError, 429)).retryable is True
    assert _map_openai_error(_status_error(openai.APIStatusError, 500)).retryable is True
    assert _map_openai_error(_status_error(openai.APIStatusError, 400)).retryable is False
    assert _map_openai_error(_status_error(openai.APIStatusError, 401)).retryable is False


# ─────────────────────────────────────────────
# 키 없으면 클라이언트 생성 거부
# - 04 spec 4장 get_llm_client (test.md 외 추가)
# ─────────────────────────────────────────────
def test_get_llm_client_requires_key():
    """OPENAI_API_KEY 가 없으면 ConfigError."""
    from footmemo.common.config import ConfigError
    from footmemo.llm import get_llm_client

    with pytest.raises(ConfigError):
        get_llm_client()


# ---------------------------------------------------------------- 사용처 리포트

# ─────────────────────────────────────────────
# 사용처별 합계
# - 04 test.md R1
# ─────────────────────────────────────────────
def test_r1_summary(factory, pricing):
    """상태별 호출 수·토큰·비용이 사용처별로 합산된다."""
    add_row(factory, purpose="qa_gen", cost=0.1, input_tokens=10, output_tokens=5)
    add_row(factory, purpose="qa_gen", cost=0.2, input_tokens=20, output_tokens=10)
    add_row(factory, purpose="verify", cost=0.3, input_tokens=1, output_tokens=1)
    add_row(factory, purpose="eval", status="failed", estimated=0.4)
    add_row(factory, purpose="executive", status="reserved", estimated=0.05)
    s = usage_summary(factory, pricing)
    qa = s["by_purpose"]["qa_gen"]
    assert (qa["committed_calls"], qa["input_tokens"], qa["output_tokens"]) == (2, 30, 15)
    assert qa["cost_usd"] == pytest.approx(0.3)
    assert s["by_purpose"]["verify"]["cost_usd"] == pytest.approx(0.3)
    ev = s["by_purpose"]["eval"]
    assert (ev["failed_calls"], ev["cost_usd"]) == (1, 0.0)
    ex = s["by_purpose"]["executive"]
    assert ex["reserved_calls"] == 1 and ex["reserved_usd"] == pytest.approx(0.05)
    assert s["committed_usd"] == pytest.approx(0.6)
    assert s["remaining_usd"] == pytest.approx(pricing.hard_cap_usd - 0.65)


# ─────────────────────────────────────────────
# 빈 DB 요약
# - 04 test.md R2
# ─────────────────────────────────────────────
def test_r2_empty(factory, pricing):
    """빈 원장은 4개 사용처 모두 0, 잔액 = 캡."""
    s = usage_summary(factory, pricing)
    assert set(s["by_purpose"]) == {"qa_gen", "verify", "eval", "executive"}
    assert all(v == 0 for b in s["by_purpose"].values() for v in b.values())
    assert s["remaining_usd"] == pricing.hard_cap_usd
    assert (s["since"], s["until"]) == (None, None)


# ─────────────────────────────────────────────
# 기간 필터
# - 04 test.md R3
# ─────────────────────────────────────────────
def test_r3_period_filter(factory, pricing):
    """기간 필터는 사용처 표에만 적용, 잔액은 전체 기준."""
    add_row(factory, purpose="qa_gen", cost=0.1, input_tokens=1, output_tokens=1,
            created_at=datetime(2026, 11, 27, 23, 59, tzinfo=timezone.utc))
    add_row(factory, purpose="qa_gen", cost=0.2, input_tokens=1, output_tokens=1,
            created_at=datetime(2026, 11, 28, 0, 0, tzinfo=timezone.utc))
    add_row(factory, purpose="qa_gen", cost=0.05, input_tokens=1, output_tokens=1,
            created_at=datetime(2026, 11, 29, 0, 0, tzinfo=timezone.utc))
    s = usage_summary(factory, pricing, since=datetime(2026, 11, 28, tzinfo=timezone.utc),
                      until=datetime(2026, 11, 29, tzinfo=timezone.utc))
    assert s["by_purpose"]["qa_gen"]["committed_calls"] == 1
    assert s["by_purpose"]["qa_gen"]["cost_usd"] == pytest.approx(0.2)
    assert s["committed_usd"] == pytest.approx(0.35)
    assert s["remaining_usd"] == pytest.approx(1.0 - 0.35)


# ─────────────────────────────────────────────
# CLI 테스트 루트
# - 격리 루트에 실제 configs 복사
# ─────────────────────────────────────────────
@pytest.fixture
def cli_root(isolated_root, repo_root):
    """configs 를 복사한 격리 루트."""
    shutil.copytree(repo_root / "configs", isolated_root / "configs")
    return isolated_root


# ─────────────────────────────────────────────
# CLI 미마이그레이션(파일 없음)
# - 04 test.md R4
# ─────────────────────────────────────────────
def test_r4_cli_not_migrated_no_file(cli_root, capsys):
    """DB 파일이 없으면 rc 1 이고 파일을 만들지 않는다."""
    assert cli.main(["cost", "report"]) == 1
    assert "미마이그레이션" in capsys.readouterr().err
    assert not (cli_root / "data").exists()  # 접속으로 빈 DB 파일을 만들지 않음


# ─────────────────────────────────────────────
# CLI 미마이그레이션(테이블 없음)
# - 04 test.md R4 변형
# ─────────────────────────────────────────────
def test_r4b_cli_not_migrated_no_table(cli_root, capsys):
    """테이블 없는 DB 면 rc 1 과 안내 메시지."""
    db = cli_root / "data" / "app" / "app.db"
    make_engine(f"sqlite:///{db}").connect().close()
    assert db.is_file()
    assert cli.main(["cost", "report"]) == 1
    assert "미마이그레이션" in capsys.readouterr().err


# ─────────────────────────────────────────────
# 테이블 있는 앱 DB 생성
# ─────────────────────────────────────────────
def _create_app_db(root):
    """격리 루트 app.db 에 테이블을 만들고 엔진을 반환한다."""
    engine = make_engine(f"sqlite:///{root / 'data' / 'app' / 'app.db'}")
    Base.metadata.create_all(engine)
    return engine


# ─────────────────────────────────────────────
# CLI JSON 출력
# - 04 test.md R5
# ─────────────────────────────────────────────
def test_r5_cli_json(cli_root, capsys):
    """--json 출력이 파싱 가능하고 사용처 4개를 담는다."""
    _create_app_db(cli_root).dispose()
    assert cli.main(["cost", "report", "--json", "--since", "2026-11-01"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data["by_purpose"]) == {"qa_gen", "verify", "eval", "executive"}
    assert data["cap_usd"] == 20.0 and data["since"].startswith("2026-11-01")


# ─────────────────────────────────────────────
# CLI 표 출력
# - 04 spec 5장 (test.md 외 추가)
# ─────────────────────────────────────────────
def test_r6_cli_table(cli_root, capsys):
    """표 출력에 캡·잔액과 사용처 4개가 나온다."""
    _create_app_db(cli_root).dispose()
    assert cli.main(["cost", "report"]) == 0
    out = capsys.readouterr().out
    assert "캡 20.00 / 잔액 20.00 USD" in out
    for purpose in ("qa_gen", "verify", "eval", "executive"):
        assert purpose in out


# ─────────────────────────────────────────────
# CLI 날짜 형식 오류
# - 04 spec 5장 (test.md 외 추가)
# ─────────────────────────────────────────────
def test_r7_cli_bad_date(cli_root):
    """YYYY-MM-DD 가 아니면 argparse exit 2."""
    with pytest.raises(SystemExit) as ei:
        cli.main(["cost", "report", "--since", "2026/11/01"])
    assert ei.value.code == 2


# ---------------------------------------------------------------- (선택) 실제 토큰 추정

# ─────────────────────────────────────────────
# 실제 토큰 추정 (network)
# - 04 test.md N1
# ─────────────────────────────────────────────
@pytest.mark.network
def test_n1_estimate_tokens():
    """tiktoken 인코딩으로 토큰 수를 추정한다."""
    assert estimate_input_tokens([{"role": "user", "content": "hello"}]) > 4
