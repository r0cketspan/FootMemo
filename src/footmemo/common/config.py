# -*- coding: utf-8 -*-
"""설정 로드 — 환경변수 > .env > 기본값, configs/*.yaml, 프롬프트 파일. 모든 CLI·서버가 쓴다.

원칙: os.environ 을 변경하지 않는다(dotenv_values 사용, load_dotenv 금지). 비밀값(OPENAI_API_KEY)은
repr/str 에서 마스킹하고 `python -m` 조회로도 절대 출력하지 않는다(NFR-04).
`python -m footmemo.common.config <field>` 로 셸 기동 스크립트가 비밀이 아닌 설정값을 조회한다.
pyyaml·python-dotenv 만 의존(02 spec 3.1).
"""
from __future__ import annotations

import functools
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Literal

import yaml
from dotenv import dotenv_values

from footmemo.common.paths import get_paths


# ─────────────────────────────────────────────
# 설정 오류 예외
# - exit_code=1 → cli.main 이 트레이스백 없이 메시지만 출력
# ─────────────────────────────────────────────
class ConfigError(Exception):
    """설정 값·파일 오류. cli.main 이 exit_code 로 종료코드를 정한다."""
    exit_code = 1


# ─────────────────────────────────────────────
# 런타임 설정 값 묶음 (env + .env 결과)
# - frozen — 로드 후 변경 불가
# - openai_api_key 는 repr/str 에서 '***' 마스킹 (NFR-04, test C11)
# - 필드·기본값은 02 spec 3.1 환경변수 표가 계약
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class Settings:
    """환경변수·.env 에서 읽은 런타임 설정.

    호스트·포트·DB URL 등을 환경설정으로 분리해 배포 환경 변경을 막지 않는다(NFR-09).
    """
    openai_api_key: str | None
    api_host: str
    api_port: int
    memory_host: str
    memory_port: int
    memory_url: str
    web_port: int
    tensorboard_port: int
    app_db_url: str
    cors_origins: tuple[str, ...]
    memory_adapter_path: Path | None
    memory_max_new_tokens: int

    # ─────────────────────────────────────────────
    # 비밀 마스킹 repr
    # - openai_api_key 가 None 이 아니면 '***' 로 대체 — 로그·예외 메시지 유출 방지
    # ─────────────────────────────────────────────
    def __repr__(self) -> str:
        """openai_api_key 를 '***' 로 가린 repr. __str__ 도 동일하게 쓴다."""
        parts = []
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name == "openai_api_key" and value is not None:
                value = "***"
            parts.append(f"{f.name}={value!r}")
        return f"Settings({', '.join(parts)})"

    __str__ = __repr__

    # ─────────────────────────────────────────────
    # OpenAI 키 필수 조회
    # - None/빈 문자열 → ConfigError (메시지에 OPENAI_API_KEY 포함, test C12)
    # ─────────────────────────────────────────────
    def require_openai_api_key(self) -> str:
        """키가 없으면 ConfigError 를 던지고, 있으면 반환한다.

        키가 필요한 경로에서만 호출해, 키 없이도 다른 명령은 동작하게 한다.
        """
        if not self.openai_api_key:
            raise ConfigError("OPENAI_API_KEY 미설정: .env 에 직접 기입하세요")
        return self.openai_api_key


# ─────────────────────────────────────────────
# 포트 값 검증
# - 정수 1~65535, 아니면 ConfigError (키 이름 포함, test C5)
# ─────────────────────────────────────────────
def _port(values: Mapping[str, str], key: str, default: int) -> int:
    """키 값을 포트 번호로 파싱한다. 없으면 기본값."""
    raw = values.get(key)
    if raw is None:
        return default
    try:
        port = int(raw)
    except ValueError:
        raise ConfigError(f"{key} 는 정수 포트(1~65535)여야 합니다: {raw!r}") from None
    if not 1 <= port <= 65535:
        raise ConfigError(f"{key} 는 정수 포트(1~65535)여야 합니다: {raw!r}")
    return port


# ─────────────────────────────────────────────
# 양의 정수 값 검증
# - FOOTMEMO_MEMORY_MAX_NEW_TOKENS 용 (13 요청으로 추가)
# ─────────────────────────────────────────────
def _positive_int(values: Mapping[str, str], key: str, default: int) -> int:
    """키 값을 양의 정수로 파싱한다. 없으면 기본값."""
    raw = values.get(key)
    if raw is None:
        return default
    try:
        number = int(raw)
    except ValueError:
        raise ConfigError(f"{key} 는 양의 정수여야 합니다: {raw!r}") from None
    if number < 1:
        raise ConfigError(f"{key} 는 양의 정수여야 합니다: {raw!r}")
    return number


# ─────────────────────────────────────────────
# Settings 로드 (environ > .env > 기본값)
# - os.environ 비변경 — dotenv_values 만 사용 (test C4)
# - env_file='default' → root/.env, 파일 없으면 조용히 건너뜀. None → .env 미사용
# - MEMORY_ADAPTER_PATH 상대경로는 루트 기준 절대화, 존재 검사는 13 책임
# ─────────────────────────────────────────────
def load_settings(*, environ: Mapping[str, str] | None = None,
                  env_file: Path | None | Literal["default"] = "default") -> Settings:
    """environ > .env > 기본값 우선순위로 Settings 를 만든다.

    load_dotenv 는 os.environ 을 오염시켜 테스트 격리와 비밀 노출 통제를 깨므로 쓰지 않는다.
    """
    paths = get_paths()
    if env_file == "default":
        env_file = paths.root / ".env"
    values: dict[str, str] = {}
    if env_file is not None and Path(env_file).is_file():
        values.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
    values.update(os.environ if environ is None else environ)

    api_key = values.get("OPENAI_API_KEY") or None
    memory_host = values.get("FOOTMEMO_MEMORY_HOST", "127.0.0.1")
    memory_port = _port(values, "FOOTMEMO_MEMORY_PORT", 8011)

    memory_url = values.get("FOOTMEMO_MEMORY_URL", f"http://{memory_host}:{memory_port}")
    if not memory_url.startswith(("http://", "https://")):
        raise ConfigError(f"FOOTMEMO_MEMORY_URL 은 http:// 또는 https:// 로 시작해야 합니다: {memory_url!r}")
    memory_url = memory_url.rstrip("/")

    app_db_url = values.get("FOOTMEMO_APP_DB_URL", f"sqlite:///{paths.app_db}")
    if not app_db_url:
        raise ConfigError("FOOTMEMO_APP_DB_URL 이 비어 있습니다")

    cors_origins = tuple(
        item.strip() for item in values.get("FOOTMEMO_CORS_ORIGINS", "").split(",") if item.strip()
    )

    adapter_raw = values.get("MEMORY_ADAPTER_PATH") or None
    adapter_path = None
    if adapter_raw is not None:
        adapter_path = Path(adapter_raw)
        if not adapter_path.is_absolute():
            adapter_path = paths.root / adapter_path

    return Settings(
        openai_api_key=api_key,
        api_host=values.get("FOOTMEMO_API_HOST", "127.0.0.1"),
        api_port=_port(values, "FOOTMEMO_API_PORT", 8000),
        memory_host=memory_host,
        memory_port=memory_port,
        memory_url=memory_url,
        web_port=_port(values, "FOOTMEMO_WEB_PORT", 3000),
        tensorboard_port=_port(values, "FOOTMEMO_TENSORBOARD_PORT", 6006),
        app_db_url=app_db_url,
        cors_origins=cors_origins,
        memory_adapter_path=adapter_path,
        memory_max_new_tokens=_positive_int(values, "FOOTMEMO_MEMORY_MAX_NEW_TOKENS", 128),
    )


# ─────────────────────────────────────────────
# 프로세스 단위 Settings 캐시
# - lru_cache(maxsize=1) — 테스트는 get_settings.cache_clear() 로 재로드
# ─────────────────────────────────────────────
@functools.lru_cache(maxsize=1)
def get_settings() -> Settings:
    """load_settings() 결과를 캐시해 반환한다."""
    return load_settings()


# ─────────────────────────────────────────────
# YAML 파일 로드
# - 파일 없음·파싱 실패·최상위 mapping 아님 → ConfigError(경로 포함, test C15)
# ─────────────────────────────────────────────
def load_yaml(path: Path) -> dict:
    """YAML 파일을 dict 로 읽는다.

    설정 파일 오류를 트레이스백 대신 경로가 담긴 메시지로 보여 주기 위해 ConfigError 로 통일한다.
    """
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError(f"설정 파일 없음: {path}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML 파싱 실패: {path}: {exc}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"YAML 최상위가 mapping 이 아닙니다: {path}")
    return data


# ─────────────────────────────────────────────
# configs/<name>.yaml 로드
# ─────────────────────────────────────────────
def load_config(name: str) -> dict:
    """configs/<name>.yaml 을 load_yaml 로 읽는다."""
    return load_yaml(get_paths().configs / f"{name}.yaml")


# ─────────────────────────────────────────────
# 프롬프트 버전 파일 로드
# - configs/prompts/<kind>/<version>.md, 없으면 ConfigError (test C17)
# - 프롬프트 버전을 파일로 고정해 재현성 기록 (NFR-03)
# ─────────────────────────────────────────────
def load_prompt(kind: str, version: str) -> str:
    """프롬프트 텍스트(UTF-8)를 읽는다."""
    path = get_paths().prompts / kind / f"{version}.md"
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError(f"프롬프트 파일 없음: {path}") from None


QUERYABLE_FIELDS = ("api_host", "api_port", "memory_host", "memory_port", "memory_url",
                    "web_port", "tensorboard_port", "app_db_url", "memory_adapter_path")


# ─────────────────────────────────────────────
# python -m 설정값 조회
# - QUERYABLE_FIELDS 외(openai_api_key 포함) → stderr '조회 불가 필드', exit 2
# - 비밀값은 절대 출력하지 않는다 (NFR-04, test C19)
# - None 은 빈 줄 출력
# ─────────────────────────────────────────────
def _main(argv: list[str]) -> int:
    """셸 기동 스크립트용으로 비밀이 아닌 설정값 하나를 출력한다.

    허용 목록 방식이라 새 필드가 추가돼도 자동으로 노출되지 않는다.
    """
    if len(argv) != 1 or argv[0] not in QUERYABLE_FIELDS:
        field = argv[0] if argv else ""
        print(f"조회 불가 필드: {field}", file=sys.stderr)
        return 2
    try:
        value = getattr(get_settings(), argv[0])
    except ConfigError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return exc.exit_code
    print("" if value is None else value)
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
