"""Point d'entrée en ligne de commande de NetActivite."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

import yaml

from .config import ConfigError, TargetConfig, load_targets


DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config" / "targets.yaml"


def _target_address(target: TargetConfig) -> str:
    if target.type == "tcp":
        return f"{target.host}:{target.port}"
    if target.type == "http":
        return target.url or "URL absente"
    return target.host or "hôte absent"


def main(argv: Sequence[str] | None = None) -> int:
    """Charge et affiche l'inventaire configuré."""
    parser = argparse.ArgumentParser(
        prog="netactivite",
        description="Charge et valide l'inventaire des cibles réseau.",
    )
    parser.add_argument(
        "--config",
        "-c",
        type=Path,
        default=DEFAULT_CONFIG,
        help=f"fichier YAML des cibles (défaut : {DEFAULT_CONFIG})",
    )
    args = parser.parse_args(argv)

    try:
        targets = load_targets(args.config)
    except (ConfigError, OSError, yaml.YAMLError) as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2

    print("NetActivite — inventaire chargé")
    print(f"Configuration : {args.config}")
    print(f"Cibles configurées : {len(targets)}")
    for target in targets:
        print(f"  • {target.name} [{target.type.upper()}] — {_target_address(target)}")

    print(
        "\nLe point d'entrée valide et affiche l'inventaire. "
        "Les sondes réseau et la collecte PostgreSQL restent à implémenter."
    )
    return 0
