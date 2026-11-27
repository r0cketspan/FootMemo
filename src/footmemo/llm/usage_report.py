# -*- coding: utf-8 -*-
"""사용처별 API 비용 집계 + `footmemo cost report` CLI(04 spec 5장, arch 9장 비용 하드캡 복구 절차).

원칙: 앱 DB 가 없거나 미마이그레이션이면 DB 파일을 새로 만들지 않고 안내 메시지와 exit 1.
캡 잔액은 기간 필터와 무관하게 전체 누적 기준. 관리자 통계(18)가 usage_summary 를 재사용할 수 있다.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from footmemo.common.config import get_settings
from footmemo.db.models import USAGE_PURPOSES, ApiUsage
from footmemo.db.session import make_engine, make_session_factory
from footmemo.llm.cost import Pricing, load_pricing, usage_totals

NOT_MIGRATED_MSG = "앱 DB 미마이그레이션: scripts/backup_app_db.sh 후 alembic upgrade head (사용자 승인 필요)"


# ─────────────────────────────────────────────
# 사용처별 빈 집계
# ─────────────────────────────────────────────
def _empty_bucket() -> dict:
    """사용처 하나의 0 값 집계 dict 를 만든다."""
    return {"committed_calls": 0, "failed_calls": 0, "reserved_calls": 0, "input_tokens": 0,
            "output_tokens": 0, "cost_usd": 0.0, "reserved_usd": 0.0}


# ─────────────────────────────────────────────
# 사용처별 비용 요약
# - by_purpose 는 USAGE_PURPOSES 4개 키 항상 포함 (test R2)
# - since/until 은 사용처 표에만 적용, 캡·잔액은 전체 누적 (test R3)
# ─────────────────────────────────────────────
def usage_summary(session_factory: sessionmaker[Session], pricing: Pricing, *,
                  since: datetime | None = None, until: datetime | None = None) -> dict:
    """기간 필터를 적용한 사용처별 집계와 전체 누적·잔액을 반환한다."""
    stmt = (select(ApiUsage.purpose, ApiUsage.status, func.count(),
                   func.coalesce(func.sum(ApiUsage.input_tokens), 0),
                   func.coalesce(func.sum(ApiUsage.output_tokens), 0),
                   func.coalesce(func.sum(ApiUsage.cost_usd), 0.0),
                   func.coalesce(func.sum(ApiUsage.estimated_cost_usd), 0.0))
            .group_by(ApiUsage.purpose, ApiUsage.status))
    if since is not None:
        stmt = stmt.where(ApiUsage.created_at >= since)
    if until is not None:
        stmt = stmt.where(ApiUsage.created_at < until)

    by_purpose = {p: _empty_bucket() for p in USAGE_PURPOSES}
    with session_factory() as session:
        totals = usage_totals(session)  # 캡은 누적이므로 기간 필터와 무관하게 전체 기준
        rows = session.execute(stmt).all()
    for purpose, status, count, in_tok, out_tok, cost, estimated in rows:
        bucket = by_purpose.setdefault(purpose, _empty_bucket())
        if status == "committed":
            bucket["committed_calls"] += count
            bucket["input_tokens"] += int(in_tok)
            bucket["output_tokens"] += int(out_tok)
            bucket["cost_usd"] += float(cost)
        elif status == "failed":
            bucket["failed_calls"] += count
        elif status == "reserved":
            bucket["reserved_calls"] += count
            bucket["reserved_usd"] += float(estimated)

    cap = pricing.hard_cap_usd
    return {
        "cap_usd": cap,
        "committed_usd": totals.committed_usd,
        "reserved_usd": totals.reserved_usd,
        "remaining_usd": cap - totals.committed_usd - totals.reserved_usd,
        "by_purpose": by_purpose,
        "since": since.isoformat() if since else None,
        "until": until.isoformat() if until else None,
    }


# ─────────────────────────────────────────────
# 요약 표 텍스트
# ─────────────────────────────────────────────
def format_summary(summary: dict) -> str:
    """usage_summary 결과를 사람이 읽는 표로 만든다."""
    header = f"{'사용처':<10} {'완료':>5} {'실패':>5} {'예약':>5} {'입력토큰':>10} {'출력토큰':>10} {'비용USD':>10} {'예약USD':>10}"
    lines = []
    if summary.get("since") or summary.get("until"):
        lines.append(f"기간: {summary.get('since') or '-'} ~ {summary.get('until') or '-'} (사용처 표만 적용)")
    lines.append(header)
    total = _empty_bucket()
    for purpose, b in summary["by_purpose"].items():
        for key in total:
            total[key] += b[key]
        lines.append(f"{purpose:<10} {b['committed_calls']:>5} {b['failed_calls']:>5} {b['reserved_calls']:>5} "
                     f"{b['input_tokens']:>10} {b['output_tokens']:>10} {b['cost_usd']:>10.4f} {b['reserved_usd']:>10.4f}")
    lines.append(f"{'합계':<10} {total['committed_calls']:>5} {total['failed_calls']:>5} {total['reserved_calls']:>5} "
                 f"{total['input_tokens']:>10} {total['output_tokens']:>10} {total['cost_usd']:>10.4f} "
                 f"{total['reserved_usd']:>10.4f}")
    lines.append(f"누적(전체) 확정 {summary['committed_usd']:.4f} / 예약 {summary['reserved_usd']:.4f} USD")
    lines.append(f"캡 {summary['cap_usd']:.2f} / 잔액 {summary['remaining_usd']:.2f} USD")
    return "\n".join(lines)


# ─────────────────────────────────────────────
# --since/--until 날짜 파서
# - YYYY-MM-DD → UTC 0시, 형식 오류는 argparse 오류
# ─────────────────────────────────────────────
def _utc_date(value: str) -> datetime:
    """날짜 문자열을 UTC aware datetime 으로 파싱한다."""
    try:
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise argparse.ArgumentTypeError(f"YYYY-MM-DD 형식이어야 합니다: {value!r}") from None


# ─────────────────────────────────────────────
# `cost report` 서브커맨드 등록
# - 중첩 명령 구성 (02 spec 3.8)
# ─────────────────────────────────────────────
def register(subparsers) -> None:
    """cost → report 서브커맨드를 등록한다."""
    cost = subparsers.add_parser("cost", help="OpenAI API 비용 확인")
    cost_sub = cost.add_subparsers(dest="cost_command", metavar="<cost-command>", required=True)
    report = cost_sub.add_parser("report", help="사용처별 비용·하드캡 잔액")
    report.add_argument("--json", action="store_true", help="JSON 출력")
    report.add_argument("--since", type=_utc_date, default=None, help="YYYY-MM-DD(UTC, 포함)")
    report.add_argument("--until", type=_utc_date, default=None, help="YYYY-MM-DD(UTC, 미포함)")
    report.set_defaults(func=run_report)


# ─────────────────────────────────────────────
# `cost report` 실행
# - sqlite 파일이 없으면 접속하지 않음 — 접속 시 빈 DB 파일이 생기므로 (test R4)
# - no such table 만 미마이그레이션으로 처리, 그 외 DB 오류는 전파
# ─────────────────────────────────────────────
def run_report(args) -> int:
    """비용 요약을 표 또는 JSON 으로 출력한다."""
    url = get_settings().app_db_url
    parsed = make_url(url)
    database = parsed.database
    if (parsed.get_backend_name() == "sqlite" and database and database != ":memory:"
            and not database.startswith("file:") and not Path(database).is_file()):
        # 접속하면 빈 DB 파일이 생기므로 파일이 없으면 접속하지 않는다
        print(NOT_MIGRATED_MSG, file=sys.stderr)
        return 1
    pricing = load_pricing()
    engine = make_engine(url)
    try:
        summary = usage_summary(make_session_factory(engine), pricing, since=args.since, until=args.until)
    except OperationalError as exc:
        if "no such table" not in str(exc):
            raise
        print(NOT_MIGRATED_MSG, file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(format_summary(summary))
    return 0
