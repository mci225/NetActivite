"""Chargement et validation de l'inventaire des cibles réseau (config/targets.yaml)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    """Erreur levée lorsque l'inventaire des cibles est invalide."""


@dataclass(frozen=True)
class TargetConfig:
    """Configuration d'une cible à surveiller et ses seuils attendus."""

    name: str
    type: str  # "tcp", "http" (sites & APIs REST) ou "device"
    host: str | None = None
    port: int | None = None
    url: str | None = None
    method: str = "GET"
    expected_up: bool = True
    expected_status: int = 200
    expected_body_contains: str | None = None
    timeout_seconds: float = 3.0
    max_latency_ms: float = 250.0
    expected_interfaces: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ConfigError("Chaque cible doit avoir un champ 'name' non vide.")

        valid_types = {"tcp", "http", "device"}
        if self.type not in valid_types:
            raise ConfigError(
                f"Cible '{self.name}': type '{self.type}' invalide (attendu: {sorted(valid_types)})."
            )

        if self.timeout_seconds <= 0:
            raise ConfigError(f"Cible '{self.name}': 'timeout_seconds' doit être > 0.")

        if self.max_latency_ms <= 0:
            raise ConfigError(f"Cible '{self.name}': 'max_latency_ms' doit être > 0.")

        if self.type == "tcp":
            if not self.host or self.port is None:
                raise ConfigError(f"Cible TCP '{self.name}': 'host' et 'port' sont obligatoires.")
            if not (1 <= self.port <= 65535):
                raise ConfigError(f"Cible TCP '{self.name}': 'port' doit être entre 1 et 65535.")

        elif self.type == "http":
            if not self.url:
                raise ConfigError(f"Cible HTTP/API '{self.name}': 'url' est obligatoire.")
            if self.method.upper() not in {"GET", "HEAD", "POST"}:
                raise ConfigError(f"Cible HTTP/API '{self.name}': méthode '{self.method}' non supportée.")

        elif self.type == "device":
            if not self.host:
                raise ConfigError(f"Cible device '{self.name}': 'host' est obligatoire.")


def load_targets(config_path: str | Path = "config/targets.yaml") -> list[TargetConfig]:
    """Lit le fichier YAML, vérifie la structure et retourne la liste des cibles validées."""
    path = Path(config_path)
    if not path.exists():
        raise ConfigError(f"Fichier de configuration introuvable : {path}")

    raw_data: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw_data, dict) or "targets" not in raw_data:
        raise ConfigError("Le fichier YAML doit contenir une clé racine 'targets'.")

    raw_targets = raw_data["targets"]
    if not isinstance(raw_targets, list) or len(raw_targets) == 0:
        raise ConfigError("La clé 'targets' doit être une liste non vide.")

    targets: list[TargetConfig] = []
    seen_names: set[str] = set()

    for entry in raw_targets:
        if not isinstance(entry, dict):
            raise ConfigError("Chaque élément de 'targets' doit être un dictionnaire.")

        target = TargetConfig(
            name=str(entry.get("name", "")),
            type=str(entry.get("type", "")),
            host=entry.get("host"),
            port=entry.get("port"),
            url=entry.get("url"),
            method=str(entry.get("method", "GET")).upper(),
            expected_up=bool(entry.get("expected_up", True)),
            expected_status=int(entry.get("expected_status", 200)),
            expected_body_contains=entry.get("expected_body_contains"),
            timeout_seconds=float(entry.get("timeout_seconds", 3.0)),
            max_latency_ms=float(entry.get("max_latency_ms", 250.0)),
            expected_interfaces=dict(entry.get("expected_interfaces") or {}),
        )

        if target.name in seen_names:
            raise ConfigError(f"Nom de cible en doublon détecté : '{target.name}'.")
        seen_names.add(target.name)
        targets.append(target)

    return targets