"""Chargement et validation de l'inventaire des cibles réseau (config/targets.yaml)."""

from __future__ import annotations

import math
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
    latency_consecutive_checks: int = 3  # Nombre de dépassements avant l'alerte de latence.
    expected_interfaces: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ConfigError("Chaque cible doit avoir un champ 'name' non vide.")

        valid_types = {"tcp", "http", "device"}
        if self.type not in valid_types:
            raise ConfigError(
                f"Cible '{self.name}': type '{self.type}' invalide (attendu: {sorted(valid_types)})."
            )

        # Les durées doivent être finies pour éviter les timeouts infinis/NaN.
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ConfigError(
                f"Cible '{self.name}': 'timeout_seconds' doit être fini et > 0."
            )

        # Un seuil de latence infini ou NaN rendrait la règle inutilisable.
        if not math.isfinite(self.max_latency_ms) or self.max_latency_ms <= 0:
            raise ConfigError(
                f"Cible '{self.name}': 'max_latency_ms' doit être fini et > 0."
            )

        # La latence ne déclenche une alerte qu'après ce nombre de cycles successifs.
        if self.latency_consecutive_checks < 1:
            raise ConfigError(
                f"Cible '{self.name}': 'latency_consecutive_checks' doit être >= 1."
            )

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
            if not (100 <= self.expected_status <= 599):
                raise ConfigError(
                    f"Cible HTTP/API '{self.name}': 'expected_status' doit être entre 100 et 599."
                )
            if self.expected_body_contains is not None and (
                not isinstance(self.expected_body_contains, str)
                or not self.expected_body_contains
            ):
                raise ConfigError(
                    f"Cible HTTP/API '{self.name}': 'expected_body_contains' doit être une chaîne non vide."
                )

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

        target_name = str(entry.get("name", ""))
        expected_up = entry.get("expected_up", True)
        # Un booléen YAML explicite évite que la chaîne "false" soit lue comme vraie.
        if not isinstance(expected_up, bool):
            raise ConfigError(f"Cible '{target_name}': 'expected_up' doit être true ou false.")

        try:
            # Convertir ici permet de remonter une erreur YAML lisible au lieu d'une trace Python.
            port_value = entry.get("port")
            port = int(port_value) if port_value is not None else None
            expected_status = int(entry.get("expected_status", 200))
            timeout_seconds = float(entry.get("timeout_seconds", 3.0))
            max_latency_ms = float(entry.get("max_latency_ms", 250.0))
            latency_consecutive_checks = int(entry.get("latency_consecutive_checks", 3))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ConfigError(
                f"Cible '{target_name}': valeur numérique invalide dans la configuration."
            ) from exc

        target = TargetConfig(
            name=target_name,
            type=str(entry.get("type", "")),
            host=entry.get("host"),
            port=port,
            url=entry.get("url"),
            method=str(entry.get("method", "GET")).upper(),
            expected_up=expected_up,
            expected_status=expected_status,
            expected_body_contains=entry.get("expected_body_contains"),
            timeout_seconds=timeout_seconds,
            max_latency_ms=max_latency_ms,
            latency_consecutive_checks=latency_consecutive_checks,
            expected_interfaces=dict(entry.get("expected_interfaces") or {}),
        )

        if target.name in seen_names:
            raise ConfigError(f"Nom de cible en doublon détecté : '{target.name}'.")
        seen_names.add(target.name)
        targets.append(target)

    return targets
