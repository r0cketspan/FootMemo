# -*- coding: utf-8 -*-
"""README 아키텍처 그림용 커스텀 로고를 docs/assets/icons/*.png 로 받는다 — 사용자가 그림 갱신 전에 수동 실행(D21).

diagrams 라이브러리에 내장되지 않은 로고만 대상으로 한다(architecture.md 11장).
- simple-icons(CC0) / lobehub icons(MIT) CDN의 SVG를 받아 cairosvg로 PNG 변환
- 원칙: 실패한 로고는 목록으로 출력하고 넘어간다 → architecture.py가 기본 아이콘으로 대체

사용: python docs/diagrams/fetch_icons.py   (필요 패키지: cairosvg)
로고 상표권은 각 소유자에게 있으며, 비상업 README 표기 용도로만 사용한다.
"""
from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

import cairosvg

ICON_DIR = Path(__file__).resolve().parents[1] / "assets" / "icons"
SIZE = 256

LOBE = "https://unpkg.com/@lobehub/icons-static-svg@1.106.0/icons"

# 파일명 -> SVG URL. simple-icons 슬러그: https://simpleicons.org
ICONS: dict[str, str] = {
    "sqlite": "https://cdn.simpleicons.org/sqlite/003B57",
    "pytorch": "https://cdn.simpleicons.org/pytorch/EE4C2C",
    "nvidia": "https://cdn.simpleicons.org/nvidia/76B900",
    "huggingface": "https://cdn.simpleicons.org/huggingface/FFD21E",
    # simple-icons에 없는 로고: lobehub icons (MIT) — 버전 고정
    "openai": f"{LOBE}/openai.svg",
    "qwen": f"{LOBE}/qwen-color.svg",
    "unsloth": f"{LOBE}/unsloth-color.svg",
    "tensorflow": "https://cdn.simpleicons.org/tensorflow/FF6F00",  # TensorBoard 표기용
    "github": "https://cdn.simpleicons.org/github/181717",
}


# ─────────────────────────────────────────────
# 로고 SVG 다운로드 → PNG 변환
# - 네트워크·변환 실패는 stderr 보고 후 False (예외 전파 안 함)
# ─────────────────────────────────────────────
def fetch(name: str, url: str) -> bool:
    """로고 하나를 받아 PNG 로 저장한다. 성공 여부를 반환한다."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "footmemo-docs"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            svg = resp.read()
        cairosvg.svg2png(bytestring=svg, write_to=str(ICON_DIR / f"{name}.png"),
                         output_width=SIZE, output_height=SIZE)
        return True
    except Exception as exc:  # 네트워크/변환 실패는 보고만 하고 계속
        print(f"[skip] {name}: {exc}", file=sys.stderr)
        return False


# ─────────────────────────────────────────────
# 전체 로고 받기
# - 일부 실패해도 종료코드 0 — 그림 생성은 기본 아이콘으로 계속 가능
# ─────────────────────────────────────────────
def main() -> int:
    """모든 로고를 받고 결과를 요약 출력한다."""
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    failed = [n for n, u in ICONS.items() if not fetch(n, u)]
    print(f"saved {len(ICONS) - len(failed)}/{len(ICONS)} icons to {ICON_DIR}")
    if failed:
        print("missing:", ", ".join(failed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
