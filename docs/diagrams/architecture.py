# -*- coding: utf-8 -*-
"""FootMemo 메인 아키텍처 그림 생성 → docs/assets/architecture.png — README 그림 갱신 시 사용자가 수동 실행(D21).

근거: docs/harness/architecture.md 3장(데이터 흐름), 4장(프로세스·GPU), 5장(외부 의존), 11장(README 계획).
원칙: 로고 파일이 없으면 빈 기본 노드로 대체해 그림 생성은 실패하지 않는다.
사용: python docs/diagrams/architecture.py   (필요: graphviz, diagrams; 로고는 fetch_icons.py 먼저 실행)
"""
from __future__ import annotations

import os
from pathlib import Path

from diagrams import Cluster, Diagram, Edge
from diagrams.custom import Custom
from diagrams.generic.blank import Blank
from diagrams.onprem.client import User, Users
from diagrams.programming.framework import Fastapi, Nextjs
from diagrams.programming.language import Python

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "assets" / "icons"
OUT = ROOT / "assets" / "architecture"  # diagrams가 .png를 붙인다


# ─────────────────────────────────────────────
# 커스텀 로고 노드
# - 후보 이름 순서대로 첫 번째 존재 파일 사용, 없으면 Blank
# ─────────────────────────────────────────────
def logo(label: str, *names: str):
    """커스텀 로고 노드. 앞에서부터 있는 로고 파일을 쓰고, 하나도 없으면 빈 기본 노드로 대체."""
    for name in names:
        path = ICONS / f"{name}.png"
        if path.exists():
            return Custom(label, str(path))
    return Blank(label)


graph_attr = {"fontsize": "22", "pad": "0.4", "splines": "spline", "nodesep": "0.6", "ranksep": "0.9"}
cluster_style = {"fontsize": "15", "style": "rounded", "margin": "18"}

os.chdir(ROOT / "assets")
with Diagram("FootMemo — World Cup Memory AI (MeMo)", filename=str(OUT), show=False,
             direction="LR", graph_attr=graph_attr, outformat="png"):
    user = Users("User\n(chat · feedback)")
    admin = User("Admin\n(review · stats)")

    with Cluster("External", graph_attr={**cluster_style, "bgcolor": "#F4F0FF"}):
        openai = logo("OpenAI gpt-4o-mini\nGenerator · Executive\nVerifier · Judge", "openai")
        hf = logo("Hugging Face\nQwen2.5-1.5B-Instruct", "huggingface")
        fjelstul = logo("Fjelstul\nWorld Cup DB", "github")

    with Cluster("Local PC · WSL2 Ubuntu 22.04 · RTX 4060 8GB", graph_attr={**cluster_style, "bgcolor": "#F7FBF9"}):

        with Cluster("Web :3000", graph_attr={**cluster_style, "bgcolor": "#FFFFFF"}):
            web = Nextjs("Next.js 16\nchat · admin UI")

        with Cluster("Main API :8000 (no GPU)", graph_attr={**cluster_style, "bgcolor": "#EAF6FF"}):
            api = Fastapi("FastAPI\nchat · admin")
            executive = Python("Executive loop\n≤3 queries · 60s")
            verifier = Python("AI verifier\n(BackgroundTasks)")
            llm = Python("LLM wrapper\n$20 hard cap")
            appdb = logo("app.db\n(SQLAlchemy)", "sqlite")

        with Cluster("GPU owner (run/gpu.lock · one at a time)", graph_attr={**cluster_style, "bgcolor": "#F1FAE5"}):
            memory = Fastapi("Memory API :8011")
            qwen = logo("Qwen2.5-1.5B\n+ QLoRA adapter", "qwen", "pytorch")
            trainer = logo("Training CLI\nUnsloth QLoRA", "unsloth", "pytorch")
            gpu = logo("RTX 4060\n8GB", "nvidia")

        with Cluster("Offline pipeline (CLI)", graph_attr={**cluster_style, "bgcolor": "#FFF8EC"}):
            etl = Python("ETL\nnormalize")
            canonical = logo("canonical.sqlite\n(read-only)", "sqlite")
            synth = Python("Reflection QA\ngen · SQL verify · split")
            evaluation = Python("Eval CLI\nA · Qwen · E · F · H")
            tb = logo("TensorBoard :6006", "tensorflow")

    # 사용자 경로
    user >> Edge(label="question") >> web
    admin >> Edge(label="login") >> web
    web >> Edge(label="/api proxy") >> api
    api >> executive
    executive >> Edge(label="sub-query", color="#2E7D32", style="bold") >> memory
    memory >> qwen
    qwen - Edge(style="dotted") - gpu
    executive >> llm
    verifier >> llm
    llm >> Edge(label="OpenAI API", color="#6E40C9") >> openai
    api >> appdb
    verifier >> Edge(label="evidence", style="dashed") >> canonical

    # 오프라인 학습
    fjelstul >> etl >> canonical >> synth
    synth >> Edge(label="QA gen", color="#6E40C9", style="dashed") >> llm
    hf >> Edge(label="base weights") >> trainer
    synth >> Edge(label="train JSONL") >> trainer
    trainer >> Edge(label="adapter") >> qwen
    trainer >> Edge(label="metrics") >> tb
    trainer - Edge(style="dotted") - gpu
    evaluation >> Edge(label="reports", style="dashed") >> api
