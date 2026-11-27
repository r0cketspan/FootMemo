"""설정 로드: 환경변수 > .env > 기본값, configs/*.yaml, 프롬프트 파일.

`python -m footmemo.common.config <field>` 로 셸 스크립트가 비밀이 아닌 설정값을 조회한다.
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


class ConfigError(Exception):
    exit_code = 1


@dataclass(frozen=True)
class Settings:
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

    def __repr__(self) -> str:
        parts = []
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name == "openai_api_key" and value is not None:
                value = "***"
            parts.append(f"{f.name}={value!r}")
        return f"Settings({', '.join(parts)})"

    __str__ = __repr__

    def require_openai_api_key(self) -> str:
        if not self.openai_api_key:
            raise ConfigError("OPENAI_API_KEY 미설정: .env 에 직접 기입하세요")
        return self.openai_api_key


def _port(values: Mapping[str, str], key: str, default: int) -> int:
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


def _positive_int(values: Mapping[str, str], key: str, default: int) -> int:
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


def load_settings(*, environ: Mapping[str, str] | None = None,
                  env_file: Path | None | Literal["default"] = "default") -> Settings:
    paths = get_paths()
    if env_file == "default":
        env_file = paths.root / ".env"
    values: dict[str, str] = {}
    if env_file is not None and Path(env_file).is_file():
        values.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
    values.update(os.environ if environ is None else environ)

    api_key = values.get("OPENAI_API_KEY") or None
    memory_host = values.get("FOOTMEMO_MEMORY_HOST", "127.0.0.1")
    memory_port = _port(values, "FOOTMEMO_MEMORY_PORT", 8001)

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


@functools.lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()


def load_yaml(path: Path) -> dict:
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


def load_config(name: str) -> dict:
    return load_yaml(get_paths().configs / f"{name}.yaml")


def load_prompt(kind: str, version: str) -> str:
    path = get_paths().prompts / kind / f"{version}.md"
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError(f"프롬프트 파일 없음: {path}") from None


QUERYABLE_FIELDS = ("api_host", "api_port", "memory_host", "memory_port", "memory_url",
                    "web_port", "tensorboard_port", "app_db_url", "memory_adapter_path")


def _main(argv: list[str]) -> int:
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
