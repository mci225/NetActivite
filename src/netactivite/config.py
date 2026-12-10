"""Chargement et validation de l'inventaire des cibles réseau (config/targets.yaml)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


# Les états sont les valeurs standard de ifOperStatus, en écriture lisible YAML.
_INTERFACE_STATES = {
    "up": "up",
    "down": "down",
    "testing": "testing",
    "unknown": "unknown",
    "dormant": "dormant",
    "notpresent": "not-present",
    "lowerlayerdown": "lower-layer-down",
}


def _normalize_interface_state(value: Any, target_name: str, interface_name: str) -> str:
    """Valide et normalise un état d'interface fourni dans le fichier YAML."""
    # Accepter les variantes usuelles sans tiret, comme lowerLayerDown, simplifie l'inventaire.
    if not isinstance(value, str):
        raise ConfigError(
            f"Cible '{target_name}': l'état attendu pour '{interface_name}' doit être du texte."
        )
    normalized_key = re.sub(r"[-_]", "", value.strip().casefold())
    if normalized_key not in _INTERFACE_STATES:
        allowed = ", ".join(_INTERFACE_STATES.values())
        raise ConfigError(
            f"Cible '{target_name}': état '{value}' invalide pour '{interface_name}' "
            f"(attendu: {allowed})."
        )
    return _INTERFACE_STATES[normalized_key]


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
    snmp_port: int = 161  # Port UDP de l'agent SNMP de l'équipement.
    snmp_community_env: str = "NETACTIVITE_SNMP_COMMUNITY"  # Nom de la variable contenant le secret.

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
            if not (1 <= self.snmp_port <= 65535):
                raise ConfigError(
                    f"Cible device '{self.name}': 'snmp_port' doit être entre 1 et 65535."
                )
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.snmp_community_env):
                raise ConfigError(
                    f"Cible device '{self.name}': 'snmp_community_env' doit être un nom de variable valide."
                )

        # Les états d'interface n'ont de sens que pour une cible équipée d'une sonde SNMP.
        if self.type != "device" and self.expected_interfaces:
            raise ConfigError(
                f"Cible '{self.name}': 'expected_interfaces' est réservé au type 'device'."
            )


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
            # L'agent SNMP écoute en UDP sur le port standard 161 si aucun port n'est précisé.
            snmp_port = int(entry.get("snmp_port", 161))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ConfigError(
                f"Cible '{target_name}': valeur numérique invalide dans la configuration."
            ) from exc

        # Rejeter une structure YAML ambiguë avant de construire la configuration de la cible.
        raw_expected_interfaces = entry.get("expected_interfaces") or {}
        if not isinstance(raw_expected_interfaces, dict):
            raise ConfigError(
                f"Cible '{target_name}': 'expected_interfaces' doit être une table nom/état."
            )

        # Normaliser les états dès le chargement pour comparer des valeurs cohérentes ensuite.
        expected_interfaces: dict[str, str] = {}
        for raw_interface_name, raw_interface_state in raw_expected_interfaces.items():
            if not isinstance(raw_interface_name, str) or not raw_interface_name.strip():
                raise ConfigError(
                    f"Cible '{target_name}': chaque nom d'interface attendu doit être non vide."
                )
            interface_name = raw_interface_name.strip()
            if interface_name in expected_interfaces:
                raise ConfigError(
                    f"Cible '{target_name}': nom d'interface répété après normalisation : "
                    f"'{interface_name}'."
                )
            expected_interfaces[interface_name] = _normalize_interface_state(
                raw_interface_state,
                target_name,
                interface_name,
            )

        # Garder le nom de variable configurable sans jamais mettre la communauté dans le YAML.
        snmp_community_env = entry.get(
            "snmp_community_env", "NETACTIVITE_SNMP_COMMUNITY"
        )
        if not isinstance(snmp_community_env, str):
            raise ConfigError(
                f"Cible '{target_name}': 'snmp_community_env' doit être du texte."
            )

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
            expected_interfaces=expected_interfaces,
            snmp_port=snmp_port,
            snmp_community_env=snmp_community_env,
        )

        if target.name in seen_names:
            raise ConfigError(f"Nom de cible en doublon détecté : '{target.name}'.")
        seen_names.add(target.name)
        targets.append(target)

    return targets
