"""Config-driven model registry supporting version switching and rollback."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from triage_app.models.base import TriageModel
from triage_app.models.hf_llm_model import HfLlmTriageModel
from triage_app.models.placeholder_model import PlaceholderTriageModel
from triage_app.models.tfidf_model import TfidfTriageModel


@dataclass(frozen=True)
class ModelSpec:
    version: str
    model_type: str
    enabled: bool
    confidence_threshold: float
    config: dict[str, Any]


class ModelRegistry:
    """Loads, caches, and switches model versions defined in config/models.yaml."""

    def __init__(
        self,
        config_path: Path = Path("config/models.yaml"),
        active_version_override: str = "",
    ) -> None:
        self.config_path = config_path
        self._active_version_override = active_version_override.strip()
        self._specs: dict[str, ModelSpec] = {}
        self._cache: dict[str, TriageModel] = {}
        self._default_version: str = ""
        self._active_version: str = ""
        self._previous_version: str | None = None
        self.reload_config()

    def reload_config(self) -> None:
        raw = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        models_cfg: dict[str, Any] = raw.get("models", {})
        self._specs = {}
        for version, entry in models_cfg.items():
            self._specs[version] = ModelSpec(
                version=version,
                model_type=str(entry["type"]),
                enabled=bool(entry.get("enabled", True)),
                confidence_threshold=float(entry.get("confidence_threshold", 0.50)),
                config=dict(entry),
            )

        self._default_version = str(raw["default_version"])
        env_override = os.getenv("ACTIVE_MODEL_VERSION", "").strip()
        chosen = self._active_version_override or env_override or self._default_version
        if chosen not in self._specs:
            raise KeyError(f"Configured model version '{chosen}' not found in {self.config_path}")
        self._active_version = chosen
        self._cache.clear()

    @property
    def active_version(self) -> str:
        return self._active_version

    @property
    def available_versions(self) -> list[str]:
        return [v for v, spec in self._specs.items() if spec.enabled]

    def get_spec(self, version: str | None = None) -> ModelSpec:
        target = version or self._active_version
        if target not in self._specs:
            raise KeyError(f"Unknown model version: {target}")
        return self._specs[target]

    def get_model(self, version: str | None = None) -> TriageModel:
        target = version or self._active_version
        if target in self._cache:
            return self._cache[target]

        spec = self.get_spec(target)
        if not spec.enabled:
            raise RuntimeError(f"Model version '{target}' is disabled in {self.config_path}")

        if spec.model_type == "tfidf":
            artifact_path = Path(spec.config["artifact_path"])
            model: TriageModel = TfidfTriageModel.load(artifact_path)
        elif spec.model_type == "hf_llm":
            llm = HfLlmTriageModel(
                model_version=spec.version,
                base_model_id=str(spec.config["base_model_id"]),
                adapter_path=spec.config.get("adapter_path"),
                quantization=str(spec.config.get("quantization", "none")),
                max_new_tokens=int(spec.config.get("max_new_tokens", 120)),
                confidence_threshold=spec.confidence_threshold,
            )
            llm.load()
            model = llm
        elif spec.model_type == "placeholder":
            model = PlaceholderTriageModel(model_version=spec.version)
        else:
            raise ValueError(f"Unsupported model type '{spec.model_type}' for '{target}'")

        self._cache[target] = model
        return model

    def switch_version(self, target_version: str) -> str:
        """Switch active model version (loading it first to verify health)."""
        spec = self.get_spec(target_version)
        if not spec.enabled:
            raise RuntimeError(f"Cannot switch to disabled model '{target_version}'")
        # Eagerly validate/load target before switching pointer.
        self.get_model(target_version)
        self._previous_version = self._active_version
        self._active_version = target_version
        return self._active_version

    def rollback(self) -> str:
        """Roll back to previous active version (or config default)."""
        target = self._previous_version or self._default_version
        if target == self._active_version:
            target = self._default_version
        self.get_model(target)
        self._active_version = target
        return self._active_version

