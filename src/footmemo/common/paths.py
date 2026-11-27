# -*- coding: utf-8 -*-
"""프로젝트 경로 규약 — 모든 모듈이 data/·models/·run/ 등의 위치를 여기서만 얻는다.

원칙: 디렉터리를 생성하지 않는다(생성은 쓰는 쪽 책임). 결과를 캐시하지 않는다.
루트는 FOOTMEMO_ROOT(프로세스 env 전용, .env 로 설정 불가) 또는 저장소 루트(editable 설치 전제).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


# ─────────────────────────────────────────────
# 프로젝트 경로 묶음 (root 기준 @property)
# - 모든 경로는 계산만 하고 디렉터리를 만들지 않는다 (02 spec 3.2, test P3)
# - frozen dataclass — 경로 규약을 호출부가 바꾸지 못하게
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class ProjectPaths:
    """root 기준 프로젝트 경로 모음.

    경로 문자열을 각 모듈에 흩어 두지 않고 한 곳에서 정의해 위치 규약(arch 8장)을 고정한다.
    """
    root: Path

    # ─────────────────────────────────────────────
    # 설정 YAML 디렉터리 (root/configs)
    # ─────────────────────────────────────────────
    @property
    def configs(self) -> Path:
        """설정 YAML 디렉터리."""
        return self.root / "configs"

    # ─────────────────────────────────────────────
    # 프롬프트 버전 파일 디렉터리 (root/configs/prompts)
    # ─────────────────────────────────────────────
    @property
    def prompts(self) -> Path:
        """프롬프트 버전 파일 디렉터리."""
        return self.configs / "prompts"

    # ─────────────────────────────────────────────
    # 데이터 루트 (root/data)
    # ─────────────────────────────────────────────
    @property
    def data(self) -> Path:
        """데이터 루트."""
        return self.root / "data"

    # ─────────────────────────────────────────────
    # 원본 데이터 디렉터리 (root/data/raw)
    # ─────────────────────────────────────────────
    @property
    def raw(self) -> Path:
        """원본 데이터 디렉터리."""
        return self.data / "raw"

    # ─────────────────────────────────────────────
    # Fjelstul 원본 체크아웃 위치 (root/data/raw/worldcup, 05)
    # ─────────────────────────────────────────────
    @property
    def raw_repo(self) -> Path:
        """Fjelstul 원본 체크아웃 위치."""
        return self.raw / "worldcup"

    # ─────────────────────────────────────────────
    # 원본 버전·출처 기록 파일 (root/data/raw/SOURCE.json, FR-01)
    # ─────────────────────────────────────────────
    @property
    def source_json(self) -> Path:
        """원본 버전·출처 기록 파일."""
        return self.raw / "SOURCE.json"

    # ─────────────────────────────────────────────
    # 가공 데이터 디렉터리 (root/data/processed)
    # ─────────────────────────────────────────────
    @property
    def processed(self) -> Path:
        """가공 데이터 디렉터리."""
        return self.data / "processed"

    # ─────────────────────────────────────────────
    # Canonical SQLite 경로 (FR-04 읽기 전용 사실 DB)
    # ─────────────────────────────────────────────
    @property
    def canonical_db(self) -> Path:
        """Canonical SQLite 경로."""
        return self.processed / "canonical.sqlite"

    # ─────────────────────────────────────────────
    # 엔티티 이름 목록 파일 (FR-04 예외, D22 스냅용)
    # ─────────────────────────────────────────────
    @property
    def entity_names(self) -> Path:
        """엔티티 이름 목록 파일."""
        return self.processed / "entity_names.json"

    # ─────────────────────────────────────────────
    # 지식 문서 디렉터리 (FR-05)
    # ─────────────────────────────────────────────
    @property
    def documents(self) -> Path:
        """지식 문서 디렉터리."""
        return self.data / "documents"

    # ─────────────────────────────────────────────
    # Reflection QA 디렉터리 (FR-08~12)
    # ─────────────────────────────────────────────
    @property
    def reflection_qa(self) -> Path:
        """Reflection QA 디렉터리."""
        return self.data / "reflection_qa"

    # ─────────────────────────────────────────────
    # train/val/test 분할 디렉터리 (FR-13)
    # ─────────────────────────────────────────────
    @property
    def splits(self) -> Path:
        """train/val/test 분할 디렉터리."""
        return self.data / "splits"

    # ─────────────────────────────────────────────
    # 앱 데이터 디렉터리 (root/data/app)
    # ─────────────────────────────────────────────
    @property
    def app_dir(self) -> Path:
        """앱 데이터 디렉터리."""
        return self.data / "app"

    # ─────────────────────────────────────────────
    # 앱 DB 파일 경로 (FR-37)
    # ─────────────────────────────────────────────
    @property
    def app_db(self) -> Path:
        """앱 DB 파일 경로."""
        return self.app_dir / "app.db"

    # ─────────────────────────────────────────────
    # 앱 DB 백업 디렉터리 (arch 9장 마이그레이션 롤백)
    # ─────────────────────────────────────────────
    @property
    def app_backups(self) -> Path:
        """앱 DB 백업 디렉터리."""
        return self.app_dir / "backups"

    # ─────────────────────────────────────────────
    # 모델 루트 (root/models)
    # ─────────────────────────────────────────────
    @property
    def models(self) -> Path:
        """모델 루트."""
        return self.root / "models"

    # ─────────────────────────────────────────────
    # Memory 어댑터 run 디렉터리 루트 (root/models/memory)
    # ─────────────────────────────────────────────
    @property
    def memory_models(self) -> Path:
        """Memory 어댑터 run 디렉터리 루트."""
        return self.models / "memory"

    # ─────────────────────────────────────────────
    # 학습 실행 기록 루트 (TensorBoard logdir, FR-17)
    # ─────────────────────────────────────────────
    @property
    def experiments(self) -> Path:
        """학습 실행 기록 루트."""
        return self.root / "experiments"

    # ─────────────────────────────────────────────
    # 리포트 루트 (root/reports)
    # ─────────────────────────────────────────────
    @property
    def reports(self) -> Path:
        """리포트 루트."""
        return self.root / "reports"

    # ─────────────────────────────────────────────
    # 평가 리포트 고정 위치 (FR-36)
    # ─────────────────────────────────────────────
    @property
    def eval_reports(self) -> Path:
        """평가 리포트 고정 위치."""
        return self.reports / "eval"

    # ─────────────────────────────────────────────
    # 데이터셋 통계 파일 (FR-26)
    # ─────────────────────────────────────────────
    @property
    def dataset_stats(self) -> Path:
        """데이터셋 통계 파일."""
        return self.reports / "dataset_stats.json"

    # ─────────────────────────────────────────────
    # 실행 중 상태 파일 디렉터리 (root/run)
    # ─────────────────────────────────────────────
    @property
    def run_dir(self) -> Path:
        """실행 중 상태 파일 디렉터리."""
        return self.root / "run"

    # ─────────────────────────────────────────────
    # GPU 배타 락 파일 (NFR-02, A2)
    # ─────────────────────────────────────────────
    @property
    def gpu_lock(self) -> Path:
        """GPU 배타 락 파일."""
        return self.run_dir / "gpu.lock"


# ─────────────────────────────────────────────
# 프로젝트 루트 결정
# - FOOTMEMO_ROOT 는 프로세스 env 전용 (.env 로 설정하지 않음)
# - 미지정 시 parents[3] = 저장소 루트 (editable 설치 전제, 02 spec 3.2)
# ─────────────────────────────────────────────
def project_root() -> Path:
    """FOOTMEMO_ROOT(프로세스 env 전용)가 있으면 그 경로, 없으면 저장소 루트(editable 설치 전제).

    테스트 격리(conftest)가 FOOTMEMO_ROOT 를 tmp 로 바꿔 실제 data/·run/ 을 건드리지 않게 한다.
    """
    env_root = os.environ.get("FOOTMEMO_ROOT")
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parents[3]


# ─────────────────────────────────────────────
# 현재 루트 기준 ProjectPaths 생성
# - 캐시 금지 — 테스트가 FOOTMEMO_ROOT 를 바꿀 수 있게
# ─────────────────────────────────────────────
def get_paths() -> ProjectPaths:
    """현재 루트 기준 ProjectPaths 를 만든다.

    캐시하지 않는다(테스트가 FOOTMEMO_ROOT 를 바꿀 수 있게).
    """
    return ProjectPaths(project_root())
