# -*- coding: utf-8 -*-
"""
FootMemo 구성도(docs/assets/architecture.svg)를 그린다 — README 2장 · architecture.md 3~5장 기준.

원칙: 좌표를 손으로 배치한 정적 SVG 한 장만 만든다(레이아웃 엔진 없음 → 결과가 매번 같다).
스타일(defs)·아이콘은 같은 폴더의 icons.json에서 읽는다(nadri 구성도와 같은 시각 언어).
표준 라이브러리만 의존. PNG 변환은 render_png.py(cairosvg + Noto Sans KR) 담당.

사용법: python docs/diagrams/arch.py docs/assets/architecture.svg
"""

import json
import os
import sys

ICON = json.load(open(os.path.join(os.path.dirname(__file__), "icons.json"), encoding="utf-8"))

W, H = 1960, 1500
BLUE, GREEN, PURPLE, PINK, SLATE, RED, TEAL = "#2563eb", "#059669", "#7c3aed", "#db2777", "#64748b", "#dc2626", "#0f766e"

out = [
    f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
    ICON["_defs"],
    "<style>.cht { font-size: 15px; font-weight: 700; } .chs { font-size: 12.5px; fill: #475569; } "
    ".nl { font-size: 21px; font-weight: 700; fill: #0f172a; } .sl { font-size: 15px; fill: #64748b; }</style>",
    '<rect width="100%" height="100%" fill="#ffffff"/>',
    '<rect width="100%" height="100%" fill="url(#dots)"/>',
    '<text x="40" y="76" class="h1">FootMemo</text>',
    '<text x="40" y="110" class="h2">월드컵 Memory AI 아키텍처</text>',
    '<text x="40" y="136" class="h2">MeMo (Memory as a Model) 기반</text>',
]


# ─────────────────────────────────────────────
# 아이콘 배치
# - icons.json 조각은 50×50 고정 → size 로 축소만 허용
# ─────────────────────────────────────────────
def place(icon, x, y, size=50):
    """아이콘 SVG 조각을 (x, y)에 size 크기로 놓는다.

    조각마다 width/height 가 50 으로 박혀 있어 문자열 치환으로 크기를 바꾼다.
    """
    svg = icon.replace("<svg", f'<svg x="{x}" y="{y}"', 1)
    return svg.replace('width="50" height="50"', f'width="{size}" height="{size}"', 1)


# ─────────────────────────────────────────────
# 배경 영역(그룹)과 이름표
# - 영역은 타일·선보다 먼저 그려 맨 뒤에 깔린다
# ─────────────────────────────────────────────
def group(x, y, w, h, color, label, dashed=False, fill=0.045, label_pos="top"):
    """반투명 둥근 사각형 영역과 이름표를 그린다.

    label_pos 는 top / bottom-right 두 가지만 쓴다 — 선이 지나가는 자리를 피해 고른다.
    """
    dash = ' stroke-dasharray="7 5"' if dashed else ""
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="18" fill="{color}" fill-opacity="{fill}" '
               f'stroke="{color}" stroke-opacity="0.4" stroke-width="1.6"{dash}/>')
    if label_pos == "top":
        lx, ly, anchor = x + 18, y + 31, "start"
    else:
        lx, ly, anchor = x + w - 18, y + h - 16, "end"
    out.append(f'<text x="{lx}" y="{ly}" class="ft" fill="{color}" text-anchor="{anchor}">{label}</text>')


# ─────────────────────────────────────────────
# 연결선 (화살표)
# - 종류별 색: 사용자 요청 / MeMo 하위 질의 / 데이터 흐름 / 외부 호출(점선)
# ─────────────────────────────────────────────
STYLE = {"req": (BLUE, ""), "memo": (PINK, ""), "data": (GREEN, ""), "ext": (SLATE, ' stroke-dasharray="7 5"')}


def line(d, kind):
    """화살표 하나를 그린다. d 는 SVG path 문자열.

    마커 id 는 색 코드에서 만든다(m + hex) — icons.json defs 에 색마다 정의돼 있다.
    """
    c, dash = STYLE[kind]
    out.append(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="2.2" stroke-linejoin="round"{dash} '
               f'marker-end="url(#m{c[1:]})"/>')


# ─────────────────────────────────────────────
# 아이콘 타일 + 제목 · 부제 (+ 알약)
# - 타일 84×84, 중심 x 기준 배치
# ─────────────────────────────────────────────
def tile(cx, top, icon, title, sub, pill=None, pill_color=PINK):
    """아이콘 타일과 그 아래 제목·부제를 그린다.

    pill 은 타일 밑에 붙는 점선 알약(보조 설명) — 없으면 생략.
    """
    x = cx - 42
    out.append(f'<rect x="{x}" y="{top}" width="84" height="84" rx="20" fill="#ffffff" stroke="#e2e8f0" '
               f'stroke-width="1.5" filter="url(#sh)"/>')
    out.append(place(ICON[icon], x + 17, top + 17))
    out.append(f'<text x="{cx}" y="{top + 114}" class="nt">{title}</text>')
    out.append(f'<text x="{cx}" y="{top + 137}" class="ns">{sub}</text>')
    if pill:
        pw = 30 + 9.5 * len(pill)
        out.append(f'<rect x="{cx - pw / 2}" y="{top + 151}" width="{pw}" height="26" rx="13" fill="#fff" '
                   f'stroke="{pill_color}" stroke-width="1.6" stroke-dasharray="4 3"/>')
        out.append(f'<text x="{cx}" y="{top + 169}" class="pl" fill="{pill_color}">{pill}</text>')


# ─────────────────────────────────────────────
# 작은 칩 (엔드포인트 · 파일 · CLI 명령 이름)
# ─────────────────────────────────────────────
def chip(cx, y, text, w=120, color=PURPLE, bg="#f5f3ff", border="#ddd6fe"):
    """가운데 정렬 칩 하나를 그린다."""
    out.append(f'<rect x="{cx - w / 2}" y="{y}" width="{w}" height="26" rx="6" fill="{bg}" stroke="{border}"/>')
    out.append(f'<text x="{cx}" y="{y + 18}" class="ch" style="fill:{color}">{text}</text>')


# ─────────────────────────────────────────────
# 에이전트 상자 (LLM 이 판단 · 반복하는 단위)
# ─────────────────────────────────────────────
def agent_box(x, y, w, title, sub, h=76):
    """로봇 아이콘이 있는 보라 상자를 그린다."""
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="#ede9fe" stroke="{PURPLE}" stroke-width="1.8"/>')
    out.append(place(ICON["agent"], x + w / 2 - 12, y + 6, size=24))
    out.append(f'<text x="{x + w / 2}" y="{y + 48}" class="cht" fill="#5b21b6" text-anchor="middle">{title}</text>')
    out.append(f'<text x="{x + w / 2}" y="{y + 66}" class="chs" text-anchor="middle">{sub}</text>')


# ─────────────────────────────────────────────
# 가드 상자 (결정적 처리: 엔티티 스냅 · 비용 캡)
# - LLM 판단이 아닌 코드 규칙 단계라 에이전트와 색을 구분
# ─────────────────────────────────────────────
def guard_box(x, y, w, title, sub1, sub2, h=76):
    """빨간 테두리의 규칙 기반 처리 상자를 그린다."""
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="#fef2f2" stroke="{RED}" stroke-opacity="0.5"/>')
    out.append(f'<text x="{x + w / 2}" y="{y + 26}" class="cht" fill="{RED}" text-anchor="middle">{title}</text>')
    out.append(f'<text x="{x + w / 2}" y="{y + 47}" class="chs" text-anchor="middle">{sub1}</text>')
    out.append(f'<text x="{x + w / 2}" y="{y + 64}" class="chs" text-anchor="middle">{sub2}</text>')


# ─────────────────────────────────────────────
# 선 라벨 (흰 테두리 후광)
# - paint-order 미지원 렌더러(cairosvg)를 위해 후광 글자를 먼저 따로 그린다
# ─────────────────────────────────────────────
def label(x, y, text, color, anchor="middle"):
    """선 위에 얹는 라벨. 흰 외곽선 글자 → 색 글자 순으로 두 번 그린다."""
    common = f'x="{x}" y="{y}" text-anchor="{anchor}" style="font-size:16px;font-weight:700"'
    out.append(f'<text {common} fill="none" stroke="#ffffff" stroke-width="6" stroke-linejoin="round">{text}</text>')
    out.append(f'<text {common} fill="{color}">{text}</text>')


# 1) 영역 ───────────────────────────────────────
out.append(f'<rect x="400" y="330" width="1530" height="930" rx="18" fill="none" stroke="#475569" '
           f'stroke-opacity="0.4" stroke-width="1.6" stroke-dasharray="7 5"/>')
out.append(f'<text x="420" y="1248" class="ft" fill="#475569">로컬 PC · WSL2 Ubuntu 22.04 '
           f'<tspan class="fs">· RTX 4060 8GB · 모든 서비스 127.0.0.1 바인딩 · 외부 공개 없음</tspan></text>')
group(425, 400, 180, 320, BLUE, "화면")
group(640, 400, 580, 320, BLUE, "API :8000 · GPU 미사용", label_pos="bottom-right")
group(640, 760, 580, 350, PURPLE, "GPU · 한 번에 하나 (run/gpu.lock)", label_pos="bottom-right")
group(1300, 400, 610, 710, GREEN, "데이터 · data/ (git 제외)")
out.append('<rect x="425" y="1140" width="1485" height="70" rx="14" fill="#f8fafc" stroke="#94a3b8" stroke-width="1.4"/>')
out.append(place(ICON["terminal"], 442, 1161, size=28))
out.append('<text x="478" y="1182" class="ft" fill="#475569">오프라인 파이프라인</text>')

# 2) 연결선 (타일보다 먼저 그려 뒤로 깔리게) ─────────────────
# 사용자 요청
line("M152 472 H300 V500 H466", "req")
line("M152 692 H300 V524 H466", "req")
line("M557 512 H620 V470 H654", "req")
# MeMo 하위 질의 (Executive → Memory)
line("M928 586 V740 H724 V794", "memo")
# 데이터 흐름
line("M1200 482 H1402", "data")
line("M1188 626 H1610 V482 H1712", "data")
line("M1610 626 V702 H1712", "data")
line("M1408 702 H1260 V842 H1168", "data")
line("M1162 870 H1238 V922 H1402", "data")
line("M1120 798 V770 H770 V794", "data")
line("M1769 1155 V1028", "data")
# 외부 서비스 호출
line("M900 418 V240", "ext")
line("M1313 1155 V1125 H1284 V310 H940 V240", "ext")
line("M1340 240 V290 H1238 V760 H1150 V794", "ext")
line("M520 240 V300 H414 V1125 H705 V1150", "ext")

# 3) 타일 · 카드 ───────────────────────────────────
tile(110, 430, "user", "사용자", "질문 · 👍/👎 피드백")
tile(110, 650, "admin", "관리자", "검수 · 통계 /admin")
tile(515, 470, "nextjs", "Next.js :3000", "채팅 · 관리자 화면")

# FastAPI 카드: [엔티티 스냅 → Executive 에이전트] MeMo 루프 + 비용 캡 + AI 검증
out.append('<rect x="660" y="420" width="540" height="260" rx="16" fill="#ffffff" stroke="#e2e8f0" stroke-width="1.5" filter="url(#sh)"/>')
out.append(place(ICON["fastapi"], 676, 432, size=40))
out.append('<text x="728" y="456" class="nl">FastAPI · main</text>')
out.append('<text x="728" y="478" class="sl">채팅 · 피드백 · 관리자 조회/검수 · 세션 인증</text>')
out.append(f'<rect x="676" y="496" width="380" height="126" rx="12" fill="#fdf2f8" stroke="{PINK}" stroke-width="1.4" stroke-dasharray="5 4"/>')
guard_box(688, 508, 108, "엔티티 스냅", "영문 canonical", "rapidfuzz")
agent_box(812, 508, 232, "Executive 에이전트", "식별 → 하위 질의 → 판단 → 한국어 종합")
out.append(f'<path d="M796 546 H808" stroke="#94a3b8" stroke-width="2" marker-end="url(#m64748b)"/>')
out.append(f'<text x="866" y="612" class="chs" text-anchor="middle" style="fill:#be185d;font-weight:700">MeMo 루프 · 하위 질의 ≤3회 · 60초</text>')
guard_box(1070, 508, 118, "비용 캡 $20", "llm 래퍼", "예약 → 확정")
agent_box(1070, 592, 118, "AI 검증", "백그라운드 · 4라벨", h=72)

tile(740, 800, "qwen", "Memory API :8011", "Qwen2.5-1.5B + QLoRA")
chip(740, 952, "POST /memory/query", w=170)
tile(930, 800, "nvidia", "RTX 4060", "8GB · bf16")
chip(930, 952, "flock 배타 락", w=120)
tile(1120, 800, "unsloth", "학습 CLI", "Unsloth · 4bit QLoRA")
chip(1062, 952, "metrics.jsonl", w=112)
chip(1180, 952, "adapter/", w=90)
out.append('<text x="930" y="1030" class="chs" text-anchor="middle">학습 · 평가 전에는 Memory API 를 내리고, 그동안 채팅은 "불확실(memory_unavailable)"</text>')

tile(1450, 440, "sqlite", "app.db", "채팅 · trace · 검증 · 피드백 · 비용")
tile(1760, 440, "sqlite", "canonical.sqlite", "정답 근거 · 읽기 전용")
tile(1450, 660, "qa", "Reflection QA", "SQL 검증 · 그룹 분할 · test 격리")
tile(1760, 660, "docs", "지식 문서", "팀 · 선수 · 경기 · 수상 Markdown")
tile(1450, 880, "tensorboard", "TensorBoard :6006", "experiments/ · loss · VRAM")
tile(1760, 880, "chart", "평가 리포트", "A · Qwen 전/후 · E · F · H")

tile(520, 48, "github", "Fjelstul World Cup DB", "2002–2022 남자 6개 대회")
tile(900, 48, "openai", "OpenAI API", "gpt-4o-mini · Generator · Executive · Verifier · Judge",
     pill="누적 $20 하드캡", pill_color=RED)
tile(1340, 48, "huggingface", "Hugging Face", "Qwen2.5-1.5B-Instruct (Unsloth 4bit)")

# 파이프라인 칩 (CLI 명령 순서)
for i, name in enumerate(("fetch-data", "build-canonical", "build-docs", "define-tests", "gen-qa", "split", "train", "eval")):
    cx = 705 + 152 * i
    chip(cx, 1157, name, w=130, color="#334155", bg="#ffffff", border="#cbd5e1")
    if i:
        out.append(f'<path d="M{cx - 87} 1170 H{cx - 69}" stroke="#94a3b8" stroke-width="2" marker-end="url(#m64748b)"/>')

# 4) 선 라벨 ───────────────────────────────────────
for x, y, t, c, a in (
    (226, 464, "질문", BLUE, "middle"), (226, 684, "/admin", BLUE, "middle"),
    (566, 548, "/api/* 프록시", BLUE, "start"),
    (830, 730, "하위 질의 ≤3회", PINK, "middle"),
    (1305, 472, "대화 · 피드백 · 비용", GREEN, "middle"),
    (1420, 616, "근거 검색 (불확실 답변 제외)", GREEN, "middle"),
    (1334, 692, "train JSONL", GREEN, "middle"),
    (1316, 912, "metrics", GREEN, "middle"),
    (945, 762, "adapter 교체", GREEN, "middle"),
    (1779, 1100, "리포트", GREEN, "start"),
    (905, 330, "식별 · 하위 질의 · 종합 · 검증", SLATE, "start"),
    (1110, 302, "QA 생성 · 자동 채점", SLATE, "middle"),
    (1246, 745, "베이스 가중치", SLATE, "start"),
    (430, 292, "git clone · 커밋 35a8667", SLATE, "start"),
):
    label(x, y, t, c, a)

# 5) 범례 ─────────────────────────────────────────
ly = 1300
for i, (c, dash, t) in enumerate(((BLUE, "", "사용자 요청"), (PINK, "", "MeMo 하위 질의 (Executive → Memory)"),
                                  (GREEN, "", "데이터 흐름"), (SLATE, ' stroke-dasharray="7 5"', "외부 서비스 호출"))):
    y = ly + 32 * i
    out.append(f'<line x1="40" y1="{y}" x2="88" y2="{y}" stroke="{c}" stroke-width="2.4"{dash}/><text x="100" y="{y + 6}" class="lg">{t}</text>')
y = ly + 32 * 4
out.append(f'<rect x="40" y="{y - 13}" width="48" height="26" rx="7" fill="#ede9fe" stroke="{PURPLE}" stroke-width="1.8"/>')
out.append(place(ICON["agent"], 52, y - 12, size=24))
out.append(f'<text x="100" y="{y + 6}" class="lg">에이전트 (LLM 이 판단 · 반복)</text>')
y += 32
out.append(f'<rect x="40" y="{y - 11}" width="48" height="22" rx="6" fill="#fef2f2" stroke="{RED}" stroke-opacity="0.5"/><text x="100" y="{y + 6}" class="lg">규칙 기반 가드 (스냅 · 비용 캡)</text>')

# 6) 평가 실험군 ───────────────────────────────────
out.append('<rect x="1300" y="1290" width="630" height="180" rx="18" fill="#f8fafc" stroke="#64748b" stroke-opacity="0.6" stroke-width="1.6" stroke-dasharray="7 5"/>')
out.append(place(ICON["eval"], 1316, 1302, size=26))
out.append(f'<text x="1350" y="1322" class="ft" fill="{TEAL}">평가 실험군 <tspan class="fs">· 같은 격리 test 질문 · footmemo eval</tspan></text>')
for i, name in enumerate(("A · GPT 단독", "Qwen 원본 단독", "Qwen 학습본 단독", "E · Memory 1회 질의",
                          "F · Memory ≤3회 (= 서비스)", "H · 정답 문서 제공 (Oracle)")):
    x = 1320 + 300 * (i % 2)
    y = 1340 + 42 * (i // 2)
    out.append(f'<rect x="{x}" y="{y}" width="290" height="34" rx="10" fill="#ffffff" stroke="#cbd5e1" filter="url(#sh2)"/>')
    out.append(f'<text x="{x + 145}" y="{y + 23}" class="xp">{name}</text>')

out.append("</svg>")
open(sys.argv[1], "w", encoding="utf-8").write("\n".join(out))
