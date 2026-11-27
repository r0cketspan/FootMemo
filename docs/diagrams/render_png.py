# -*- coding: utf-8 -*-
"""
구성도 SVG → PNG 변환기 — README 에 넣을 2배 해상도 PNG 를 만든다.

원칙: 렌더링은 헤드리스 Chrome 에 맡긴다. cairosvg 는 이 환경에서 Noto Sans KR 글리프를 깨뜨려
(라틴 문자까지 □) 쓰지 않는다. WSL 에서는 Windows 쪽 Chrome 과 Windows 글꼴을 쓴다.
글꼴·브라우저를 설치하지 않는다 — 없으면 경로를 알려주고 종료 코드 1.
표준 라이브러리만 의존.

사용법: python docs/diagrams/render_png.py docs/assets/architecture.svg docs/assets/architecture.png
"""

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CHROME_CANDIDATES = (
    "/mnt/c/Program Files/Google/Chrome/Application/chrome.exe",
    "/mnt/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "google-chrome",
    "chromium",
)
WIN_TEMP = Path("/mnt/c/Windows/Temp")


# ─────────────────────────────────────────────
# Chrome 실행 파일 찾기
# - Windows Chrome → Edge → Linux Chrome/Chromium 순
# ─────────────────────────────────────────────
def find_chrome():
    """쓸 수 있는 Chrome 계열 실행 파일 경로를 돌려준다. 없으면 None."""
    for cand in CHROME_CANDIDATES:
        if cand.startswith("/") and Path(cand).exists():
            return cand
        if not cand.startswith("/") and shutil.which(cand):
            return shutil.which(cand)
    return None


# ─────────────────────────────────────────────
# 경로 변환 (WSL → Windows)
# - Windows 실행 파일은 /mnt/c/... 경로를 이해하지 못한다
# ─────────────────────────────────────────────
def to_native(path: Path, windows: bool) -> str:
    """windows 이면 wslpath -w 로 바꾼 경로, 아니면 그대로."""
    if not windows:
        return str(path)
    return subprocess.run(["wslpath", "-w", str(path)], check=True, capture_output=True, text=True).stdout.strip()


# ─────────────────────────────────────────────
# SVG → PNG (헤드리스 스크린샷)
# - 창 크기 = SVG width/height, 배율 2
# - Windows Chrome 은 WSL 내부 경로를 못 읽어 Windows 임시 폴더를 거친다
# ─────────────────────────────────────────────
def main(src: str, dst: str) -> int:
    """src SVG 를 2배 해상도 PNG(dst)로 저장한다. 성공 0, 실패 1."""
    chrome = find_chrome()
    if chrome is None:
        print("Chrome/Edge 를 찾지 못함: " + ", ".join(CHROME_CANDIDATES), file=sys.stderr)
        return 1
    svg = Path(src).read_text(encoding="utf-8")
    w, h = re.search(r'<svg[^>]*width="(\d+)"[^>]*height="(\d+)"', svg).groups()
    windows = chrome.endswith(".exe")
    work = Path(tempfile.mkdtemp(dir=WIN_TEMP if windows else None))
    try:
        shutil.copy(src, work / "in.svg")
        subprocess.run(
            [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2",
             f"--window-size={w},{h}", f"--screenshot={to_native(work / 'out.png', windows)}",
             "file:///" + to_native(work / "in.svg", windows).replace("\\", "/")],
            check=True, capture_output=True, timeout=120,
        )
        shutil.copy(work / "out.png", dst)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
