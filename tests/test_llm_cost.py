"""04-llm-wrapper: 단가·하드캡 원장·LLMClient·리포트. 가짜 Transport·임시 DB만 사용(네트워크·OpenAI 호출 0)."""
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


def make_pricing(cap: float = 1.0) -> Pricing:
    return Pricing(hard_cap_usd=cap, default_model="m", models={"m": ModelPrice(1_000_000.0, 2_000_000.0)})


@pytest.fixture
def factory(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}", sqlite_immediate=True)
    Base.metadata.create_all(engine)
    yield make_session_factory(engine)
    engine.dispose()


@pytest.fixture
def pricing() -> Pricing:
    return make_pricing()


@pytest.fixture
def ledger(factory, pricing) -> CostLedger:
    return CostLedger(factory, pricing)


def add_row(factory, *, purpose="qa_gen", status="committed", estimated=0.0, cost=0.0,
            input_tokens=None, output_tokens=None, created_at=None) -> None:
    with factory() as s, s.begin():
        row = ApiUsage(purpose=purpose, model="m", status=status, estimated_cost_usd=estimated,
                       cost_usd=cost, input_tokens=input_tokens, output_tokens=output_tokens)
        if created_at is not None:
            row.created_at = created_at
        s.add(row)


def rows(factory) -> list[ApiUsage]:
    with factory() as s:
        return list(s.scalars(select(ApiUsage).order_by(ApiUsage.id)))


def count(factory) -> int:
    with factory() as s:
        return s.scalar(select(func.count()).select_from(ApiUsage))


class FakeTransport:
    def __init__(self, *results) -> None:
        self.results = list(results)
        self.calls: list[tuple[ChatRequest, float]] = []

    def __call__(self, request: ChatRequest, *, timeout_s: float) -> ChatResponse:
        self.calls.append((request, timeout_s))
        item = self.results.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class FakeSleep:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def make_client(factory):
    def _make(*results, cap: float = 100.0, **kw):
        pricing = make_pricing(cap)
        transport = FakeTransport(*results)
        sleep = FakeSleep()
        params = dict(transport=transport, ledger=CostLedger(factory, pricing), pricing=pricing,
                      token_counter=lambda msgs: 0, max_retries=2, backoff_s=1.0, sleep=sleep)
        params.update(kw)
        return LLMClient(**params), transport, sleep
    return _make


def ok(text="hi", i=2, o=3) -> ChatResponse:
    return ChatResponse(text, i, o, "m")


def retryable() -> TransportError:
    return TransportError("busy", retryable=True)


# ---------------------------------------------------------------- 단가·비용

def test_p1_real_pricing(repo_root):
    p = load_pricing(repo_root / "configs" / "pricing.yaml")
    assert p.hard_cap_usd == 20.0
    assert p.default_model == "gpt-4o-mini"
    assert p.price("gpt-4o-mini") == ModelPrice(0.15, 0.60)


def test_p1b_default_path(repo_root, isolated_root):
    shutil.copytree(repo_root / "configs", isolated_root / "configs")
    assert load_pricing().hard_cap_usd == 20.0


def test_p2_cost():
    assert cost_usd(ModelPrice(0.15, 0.60), 1_000_000, 500_000) == pytest.approx(0.45, abs=1e-12)


def test_p3_unknown_model(pricing):
    with pytest.raises(PricingError, match="단가 미정 모델"):
        pricing.price("x")


@pytest.mark.parametrize("body", [
    "hard_cap_usd: 0\ndefault_model: m\nmodels:\n  m: {input_per_1m_usd: 1, output_per_1m_usd: 1}\n",
    "hard_cap_usd: 1\ndefault_model: x\nmodels:\n  m: {input_per_1m_usd: 1, output_per_1m_usd: 1}\n",
    "hard_cap_usd: 1\ndefault_model: m\nmodels:\n  m: {input_per_1m_usd: -1, output_per_1m_usd: 1}\n",
])
def test_p4_invalid_file(tmp_path, body):
    path = tmp_path / "pricing.yaml"
    path.write_text(body)
    with pytest.raises(PricingError):
        load_pricing(path)


def test_p4b_missing_file(tmp_path):
    with pytest.raises(PricingError):
        load_pricing(tmp_path / "none.yaml")


# ---------------------------------------------------------------- 하드캡(원장)

def test_c1_equal_cap_allowed(ledger, factory):
    ledger.reserve(purpose="qa_gen", model="m", estimated_cost_usd=1.0)
    assert [(r.status, r.estimated_cost_usd) for r in rows(factory)] == [("reserved", 1.0)]


def test_c2_exceeded(ledger, factory):
    add_row(factory, cost=0.6)
    with pytest.raises(CostCapExceeded) as ei:
        ledger.reserve(purpose="qa_gen", model="m", estimated_cost_usd=0.5)
    assert ei.value.committed_usd == pytest.approx(0.6)
    assert ei.value.estimate_usd == 0.5
    assert ei.value.cap_usd == 1.0
    assert count(factory) == 1


def test_c3_reserved_counts(ledger, factory):
    add_row(factory, status="reserved", estimated=0.6)
    with pytest.raises(CostCapExceeded) as ei:
        ledger.reserve(purpose="verify", model="m", estimated_cost_usd=0.5)
    assert ei.value.reserved_usd == pytest.approx(0.6)
    assert count(factory) == 1


def test_c4_failed_excluded(ledger, factory):
    add_row(factory, status="failed", estimated=5.0, cost=0.0)
    ledger.reserve(purpose="eval", model="m", estimated_cost_usd=0.9)
    assert ledger.totals().reserved_usd == pytest.approx(0.9)


def test_c5_commit(ledger, factory):
    uid = ledger.reserve(purpose="qa_gen", model="m", estimated_cost_usd=0.5)
    ledger.commit(uid, input_tokens=3, output_tokens=4, cost_usd=0.1)
    r = rows(factory)[0]
    assert (r.status, r.input_tokens, r.output_tokens, r.cost_usd) == ("committed", 3, 4, 0.1)
    assert ledger.totals().committed_usd == pytest.approx(0.1)
    assert ledger.totals().reserved_usd == 0.0


def test_c6_fail(ledger, factory):
    uid = ledger.reserve(purpose="qa_gen", model="m", estimated_cost_usd=0.5)
    ledger.fail(uid)
    r = rows(factory)[0]
    assert (r.status, r.cost_usd, r.input_tokens, r.output_tokens) == ("failed", 0.0, None, None)


def test_c7_double_finish(ledger):
    uid = ledger.reserve(purpose="qa_gen", model="m", estimated_cost_usd=0.5)
    ledger.commit(uid, input_tokens=1, output_tokens=1, cost_usd=0.1)
    with pytest.raises(ValueError):
        ledger.commit(uid, input_tokens=1, output_tokens=1, cost_usd=0.1)
    with pytest.raises(ValueError):
        ledger.fail(uid)
    with pytest.raises(ValueError):
        ledger.fail(9999)


def test_c8_purpose(ledger, factory):
    with pytest.raises(ValueError):
        ledger.reserve(purpose="chat", model="m", estimated_cost_usd=0.1)
    assert count(factory) == 0


def test_c9_message(ledger, factory):
    add_row(factory, cost=0.6)
    with pytest.raises(CostCapExceeded) as ei:
        ledger.reserve(purpose="qa_gen", model="m", estimated_cost_usd=0.5)
    assert "비용 하드캡 초과" in str(ei.value)
    assert ei.value.exit_code == 4 == cli.EXIT_COST_CAP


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

def test_l1_ok(make_client, factory):
    client, transport, _ = make_client(ok("hi", 2, 3))
    r = client.chat(purpose="qa_gen", messages=MSG, max_tokens=10)
    assert (r.text, r.cost_usd, r.attempts, r.input_tokens, r.output_tokens) == ("hi", 8.0, 1, 2, 3)
    assert r.data is None
    [row] = rows(factory)
    assert (row.id, row.status, row.cost_usd, row.estimated_cost_usd) == (r.usage_id, "committed", 8.0, 20.0)
    request, timeout = transport.calls[0]
    assert request.max_tokens == 10 and request.response_format is None and timeout == 30.0


def test_l2_estimate_uses_max_tokens(make_client, factory):
    client, transport, _ = make_client(ok(), cap=19.0)
    with pytest.raises(CostCapExceeded):
        client.chat(purpose="qa_gen", messages=MSG, max_tokens=10)
    assert transport.calls == []
    assert count(factory) == 0


def test_l3_equal_cap_allowed(make_client):
    client, _, _ = make_client(ok("hi", 0, 0), cap=20.0)
    assert client.chat(purpose="qa_gen", messages=MSG, max_tokens=10).text == "hi"


def test_l4_retry_then_ok(make_client, factory):
    client, _, sleep = make_client(retryable(), retryable(), ok())
    r = client.chat(purpose="verify", messages=MSG, max_tokens=10)
    assert r.attempts == 3
    assert sleep.calls == [1.0, 2.0]
    assert [x.status for x in rows(factory)] == ["committed"]


def test_l5_retry_exhausted(make_client, factory):
    client, _, sleep = make_client(retryable(), retryable(), retryable())
    with pytest.raises(LLMCallError) as ei:
        client.chat(purpose="verify", messages=MSG, max_tokens=10)
    assert ei.value.attempts == 3 and "busy" in ei.value.last_error
    assert sleep.calls == [1.0, 2.0]
    assert [(x.status, x.cost_usd) for x in rows(factory)] == [("failed", 0.0)]


def test_l6_non_retryable(make_client, factory):
    client, _, sleep = make_client(TransportError("400", retryable=False))
    with pytest.raises(LLMCallError) as ei:
        client.chat(purpose="eval", messages=MSG, max_tokens=10)
    assert ei.value.attempts == 1 and sleep.calls == []
    assert [x.status for x in rows(factory)] == ["failed"]


def test_l7_no_retries(make_client):
    client, transport, sleep = make_client(retryable(), max_retries=0)
    with pytest.raises(LLMCallError) as ei:
        client.chat(purpose="eval", messages=MSG, max_tokens=10)
    assert ei.value.attempts == 1 and len(transport.calls) == 1 and sleep.calls == []


def test_l8_unexpected(make_client, factory):
    client, _, _ = make_client(RuntimeError("bug"))
    with pytest.raises(RuntimeError, match="bug"):
        client.chat(purpose="eval", messages=MSG, max_tokens=10)
    assert [x.status for x in rows(factory)] == ["failed"]


def test_l9_purpose(make_client, factory):
    client, transport, _ = make_client(ok())
    with pytest.raises(ValueError):
        client.chat(purpose="x", messages=MSG)
    assert count(factory) == 0 and transport.calls == []


def test_l10_empty_messages(make_client, factory):
    client, _, _ = make_client(ok())
    with pytest.raises(ValueError):
        client.chat(purpose="eval", messages=[])
    assert count(factory) == 0


def test_l10b_unknown_model(make_client, factory):
    client, _, _ = make_client(ok())
    with pytest.raises(PricingError):
        client.chat(purpose="eval", messages=MSG, model="x")
    assert count(factory) == 0


def test_l11_deadline_timeout(make_client):
    client, transport, _ = make_client(ok(), clock=lambda: 100.0, timeout_s=30.0)
    client.chat(purpose="executive", messages=MSG, max_tokens=10, deadline=105.0)
    assert transport.calls[0][1] == 5.0


def test_l12_deadline_passed(make_client, factory):
    client, transport, _ = make_client(ok(), clock=lambda: 110.0)
    with pytest.raises(LLMCallError):
        client.chat(purpose="executive", messages=MSG, max_tokens=10, deadline=105.0)
    assert transport.calls == []
    assert [x.status for x in rows(factory)] == ["failed"]


def test_l13_backoff_within_deadline(make_client):
    client, transport, sleep = make_client(retryable(), ok(), clock=lambda: 100.0)
    with pytest.raises(LLMCallError):
        client.chat(purpose="executive", messages=MSG, max_tokens=10, deadline=100.5)
    assert sleep.calls == [] and len(transport.calls) == 1


def test_l14_ref(make_client, factory):
    client, _, _ = make_client(ok())
    client.chat(purpose="verify", messages=MSG, max_tokens=10, ref_type="chat_log", ref_id="12")
    [row] = rows(factory)
    assert (row.ref_type, row.ref_id, row.purpose) == ("chat_log", "12", "verify")


def test_l15_default_model(make_client):
    client, transport, _ = make_client(ok())
    r = client.chat(purpose="verify", messages=MSG, max_tokens=10, seed=7, temperature=0.3)
    request = transport.calls[0][0]
    assert request.model == "m" == r.model
    assert (request.seed, request.temperature, request.messages) == (7, 0.3, tuple(MSG))


# ---------------------------------------------------------------- chat_json

SCHEMA = {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"],
          "additionalProperties": False}


def test_j1_ok(make_client):
    client, transport, _ = make_client(ok('{"a": 1}'))
    r = client.chat_json(purpose="executive", messages=MSG, json_schema=SCHEMA, schema_name="s", max_tokens=10)
    assert r.data == {"a": 1}
    assert transport.calls[0][0].response_format == {
        "type": "json_schema", "json_schema": {"name": "s", "schema": SCHEMA, "strict": True}}


@pytest.mark.parametrize("text", ["not json", "[1,2]"])
def test_j2_j3_bad_json(make_client, factory, text):
    client, _, _ = make_client(ok(text))
    with pytest.raises(LLMResponseFormatError) as ei:
        client.chat_json(purpose="executive", messages=MSG, json_schema=SCHEMA, schema_name="s", max_tokens=10)
    assert ei.value.result.cost_usd > 0 and ei.value.result.text == text
    assert [x.status for x in rows(factory)] == ["committed"]


# ---------------------------------------------------------------- OpenAI 예외 매핑

def _status_error(cls, status):
    import httpx2

    response = httpx2.Response(status, request=httpx2.Request("POST", "https://example.invalid/v1"))
    return cls("err", response=response, body=None)


def test_e_mapping():
    import httpx2
    import openai

    request = httpx2.Request("POST", "https://example.invalid/v1")
    assert _map_openai_error(openai.APITimeoutError(request=request)).retryable is True
    assert _map_openai_error(openai.APIConnectionError(request=request)).retryable is True
    assert _map_openai_error(_status_error(openai.RateLimitError, 429)).retryable is True
    assert _map_openai_error(_status_error(openai.APIStatusError, 500)).retryable is True
    assert _map_openai_error(_status_error(openai.APIStatusError, 400)).retryable is False
    assert _map_openai_error(_status_error(openai.APIStatusError, 401)).retryable is False


def test_get_llm_client_requires_key():
    from footmemo.common.config import ConfigError
    from footmemo.llm import get_llm_client

    with pytest.raises(ConfigError):
        get_llm_client()


# ---------------------------------------------------------------- 사용처 리포트

def test_r1_summary(factory, pricing):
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


def test_r2_empty(factory, pricing):
    s = usage_summary(factory, pricing)
    assert set(s["by_purpose"]) == {"qa_gen", "verify", "eval", "executive"}
    assert all(v == 0 for b in s["by_purpose"].values() for v in b.values())
    assert s["remaining_usd"] == pricing.hard_cap_usd
    assert (s["since"], s["until"]) == (None, None)


def test_r3_period_filter(factory, pricing):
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


@pytest.fixture
def cli_root(isolated_root, repo_root):
    shutil.copytree(repo_root / "configs", isolated_root / "configs")
    return isolated_root


def test_r4_cli_not_migrated_no_file(cli_root, capsys):
    assert cli.main(["cost", "report"]) == 1
    assert "미마이그레이션" in capsys.readouterr().err
    assert not (cli_root / "data").exists()  # 접속으로 빈 DB 파일을 만들지 않음


def test_r4b_cli_not_migrated_no_table(cli_root, capsys):
    db = cli_root / "data" / "app" / "app.db"
    make_engine(f"sqlite:///{db}").connect().close()
    assert db.is_file()
    assert cli.main(["cost", "report"]) == 1
    assert "미마이그레이션" in capsys.readouterr().err


def _create_app_db(root):
    engine = make_engine(f"sqlite:///{root / 'data' / 'app' / 'app.db'}")
    Base.metadata.create_all(engine)
    return engine


def test_r5_cli_json(cli_root, capsys):
    _create_app_db(cli_root).dispose()
    assert cli.main(["cost", "report", "--json", "--since", "2026-11-01"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data["by_purpose"]) == {"qa_gen", "verify", "eval", "executive"}
    assert data["cap_usd"] == 20.0 and data["since"].startswith("2026-11-01")


def test_r6_cli_table(cli_root, capsys):
    _create_app_db(cli_root).dispose()
    assert cli.main(["cost", "report"]) == 0
    out = capsys.readouterr().out
    assert "캡 20.00 / 잔액 20.00 USD" in out
    for purpose in ("qa_gen", "verify", "eval", "executive"):
        assert purpose in out


def test_r7_cli_bad_date(cli_root):
    with pytest.raises(SystemExit) as ei:
        cli.main(["cost", "report", "--since", "2026/11/01"])
    assert ei.value.code == 2


# ---------------------------------------------------------------- (선택) 실제 토큰 추정

@pytest.mark.network
def test_n1_estimate_tokens():
    assert estimate_input_tokens([{"role": "user", "content": "hello"}]) > 4
