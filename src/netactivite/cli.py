"""Point d'entrée en ligne de commande de NetActivite."""

from __future__ import annotations

import argparse
import math
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Sequence

import yaml
from dotenv import load_dotenv

from .alerts import AlertEngine, AlertEvent, AlertJournal
from .config import ConfigError, TargetConfig, load_targets
from .probes import ProbeResult, probe_target
from .storage import PostgresStore, StorageError


# Ces chemins sont ancrés à la racine du dépôt, même si le lancement vient d'IDE.
DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config" / "targets.yaml"
DEFAULT_ALERT_JOURNAL = Path(__file__).resolve().parents[2] / "logs" / "alerts.jsonl"
# Utiliser un chemin fixe au dépôt garantit le même `.env` depuis le terminal ou l'IDE.
DEFAULT_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


def _positive_seconds(value: str) -> float:
    """Valide un intervalle positif et fini pour l'option de la CLI."""
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("indiquer un nombre de secondes") from exc
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("la durée doit être un nombre fini supérieur à zéro")
    return seconds


def _display_result(result: ProbeResult) -> None:
    """Affiche l'état et les détails d'une sonde sans afficher de corps HTTP."""
    labels = {
        "up": "DISPONIBLE",
        "down": "INDISPONIBLE",
        "unsupported": "NON SONDÉE",
    }
    parts = [
        result.target_name,
        f"[{result.target_type.upper()}]",
        labels[result.status],
    ]
    if result.latency_ms is not None:
        parts.append(f"{result.latency_ms:.1f} ms")
    if result.detail:
        parts.append(result.detail)
    print("  " + " — ".join(parts), flush=True)

    # Montrer chaque état d'interface relevé pour que les détails restent visibles par équipement.
    for interface_name, interface_status in sorted(result.interface_statuses.items()):
        print(f"      interface {interface_name} : {interface_status}", flush=True)


def _display_alert(event: AlertEvent) -> None:
    """Affiche une alerte nouvelle ou son rétablissement dans la console."""
    label = "ALERTE" if event.transition == "triggered" else "RÉTABLI"
    print(
        f"  [{label}] {event.target_name} ({event.rule}) — {event.message} "
        f"Attendu : {event.expected} ; observé : {event.actual}",
        flush=True,
    )


def _run_cycle(
    targets: list[TargetConfig],
    alert_engine: AlertEngine,
    alert_journal: AlertJournal,
    postgres_store: PostgresStore,
) -> None:
    """Sonde les cibles, évalue les règles et persiste le cycle complet."""
    timestamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    print(f"\n[{timestamp}] Vérification des cibles", flush=True)
    measurements: list[ProbeResult] = []
    alert_events: list[AlertEvent] = []

    for target in targets:
        result = probe_target(target)
        measurements.append(result)
        _display_result(result)

        # Le moteur renvoie uniquement un nouveau déclenchement ou un rétablissement.
        for event in alert_engine.observe(target, result):
            alert_events.append(event)
            _display_alert(event)
            try:
                alert_journal.append(event)
            except OSError as exc:
                # Une panne d'écriture ne doit pas interrompre la surveillance réseau.
                print(
                    f"Erreur d'écriture du journal {alert_journal.path} : {exc}",
                    file=sys.stderr,
                    flush=True,
                )

    # Écrire à la fin du cycle permet d'afficher tous les résultats avant une erreur de base.
    postgres_store.record_cycle(measurements, alert_events)


def main(argv: Sequence[str] | None = None) -> int:
    """Sonde périodiquement les cibles et archive les mesures dans PostgreSQL."""
    # Charger les paramètres locaux avant l'accès à PostgreSQL et la lecture de la communauté SNMP.
    # override=False conserve la priorité des variables explicitement fournies par le processus.
    load_dotenv(dotenv_path=DEFAULT_ENV_FILE, override=False)

    parser = argparse.ArgumentParser(
        prog="netactivite",
        description="Vérifie la disponibilité et la latence des cibles réseau.",
    )
    parser.add_argument(
        "--config",
        "-c",
        type=Path,
        default=DEFAULT_CONFIG,
        help=f"fichier YAML des cibles (défaut : {DEFAULT_CONFIG})",
    )
    parser.add_argument(
        "--interval",
        "-i",
        type=_positive_seconds,
        default=30.0,
        metavar="SECONDES",
        help="durée entre deux cycles (défaut : 30 secondes)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="effectuer un seul cycle puis quitter",
    )
    parser.add_argument(
        "--alerts-file",
        type=Path,
        default=DEFAULT_ALERT_JOURNAL,
        metavar="FICHIER",
        help=f"journal JSONL des alertes (défaut : {DEFAULT_ALERT_JOURNAL})",
    )
    args = parser.parse_args(argv)

    try:
        targets = load_targets(args.config)
    except (ConfigError, OSError, yaml.YAMLError) as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2

    print("NetActivite — surveillance réseau")
    print(f"Configuration : {args.config}")
    print(f"Cibles configurées : {len(targets)}")
    alert_engine = AlertEngine()
    alert_journal = AlertJournal(args.alerts_file)
    print(f"Journal des alertes : {alert_journal.path}")

    # La supervision démarre uniquement si PostgreSQL est accessible et son schéma prêt.
    postgres_store: PostgresStore | None = None
    try:
        postgres_store = PostgresStore.connect_from_environment()
        postgres_store.ensure_schema()
    except StorageError as exc:
        if postgres_store is not None:
            postgres_store.close()
        print(f"Erreur PostgreSQL : {exc}", file=sys.stderr)
        return 3

    # L'établissement réussi ci-dessus garantit la présence du magasin pour chaque cycle.
    assert postgres_store is not None
    print("PostgreSQL : connecté, schéma prêt")
    try:
        if args.once:
            _run_cycle(targets, alert_engine, alert_journal, postgres_store)
            return 0

        print(f"Intervalle : {args.interval:g} seconde(s). Ctrl+C pour arrêter.")
        while True:
            cycle_started = time.monotonic()
            _run_cycle(targets, alert_engine, alert_journal, postgres_store)
            remaining = args.interval - (time.monotonic() - cycle_started)
            if remaining > 0:
                time.sleep(remaining)
    except KeyboardInterrupt:
        print("\nSurveillance arrêtée.")
    except StorageError as exc:
        print(f"Erreur PostgreSQL : {exc}", file=sys.stderr)
        return 3
    finally:
        # Fermer la connexion également après Ctrl+C ou une erreur d'écriture.
        postgres_store.close()
    return 0
