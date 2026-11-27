"""프로젝트 경로 규약. 디렉터리를 생성하지 않는다."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ProjectPaths:
    root: Path

    @property
    def configs(self) -> Path:
        return self.root / "configs"

    @property
    def prompts(self) -> Path:
        return self.configs / "prompts"

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def raw(self) -> Path:
        return self.data / "raw"

    @property
    def raw_repo(self) -> Path:
        return self.raw / "worldcup"

    @property
    def source_json(self) -> Path:
        return self.raw / "SOURCE.json"

    @property
    def processed(self) -> Path:
        return self.data / "processed"

    @property
    def canonical_db(self) -> Path:
        return self.processed / "canonical.sqlite"

    @property
    def entity_names(self) -> Path:
        return self.processed / "entity_names.json"

    @property
    def documents(self) -> Path:
        return self.data / "documents"

    @property
    def reflection_qa(self) -> Path:
        return self.data / "reflection_qa"

    @property
    def splits(self) -> Path:
        return self.data / "splits"

    @property
    def app_dir(self) -> Path:
        return self.data / "app"

    @property
    def app_db(self) -> Path:
        return self.app_dir / "app.db"

    @property
    def app_backups(self) -> Path:
        return self.app_dir / "backups"

    @property
    def models(self) -> Path:
        return self.root / "models"

    @property
    def memory_models(self) -> Path:
        return self.models / "memory"

    @property
    def experiments(self) -> Path:
        return self.root / "experiments"

    @property
    def reports(self) -> Path:
        return self.root / "reports"

    @property
    def eval_reports(self) -> Path:
        return self.reports / "eval"

    @property
    def dataset_stats(self) -> Path:
        return self.reports / "dataset_stats.json"

    @property
    def run_dir(self) -> Path:
        return self.root / "run"

    @property
    def gpu_lock(self) -> Path:
        return self.run_dir / "gpu.lock"


def project_root() -> Path:
    """FOOTMEMO_ROOT(프로세스 env 전용)가 있으면 그 경로, 없으면 저장소 루트(editable 설치 전제)."""
    env_root = os.environ.get("FOOTMEMO_ROOT")
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parents[3]


def get_paths() -> ProjectPaths:
    """캐시하지 않는다(테스트가 FOOTMEMO_ROOT 를 바꿀 수 있게)."""
    return ProjectPaths(project_root())
