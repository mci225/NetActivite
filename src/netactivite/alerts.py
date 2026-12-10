"""Règles d'alerte, transitions d'état et journal JSONL."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from .config import TargetConfig
from .probes import ProbeResult


# N'enregistrer que les deux transitions stables de l'état d'une alerte.
AlertTransition = Literal["triggered", "resolved"]


@dataclass(frozen=True)
class AlertEvent:
    """Un déclenchement ou un rétablissement prêt à afficher et journaliser."""

    timestamp: str  # Date ISO 8601 locale avec fuseau horaire.
    target_name: str  # Cible ayant déclenché le changement d'état.
    rule: str  # Identifiant stable de la règle concernée.
    transition: AlertTransition  # Déclenchement initial ou retour à la normale.
    message: str  # Résumé destiné à la console et au journal JSONL.
    expected: str  # Valeur attendue selon la configuration.
    actual: str  # Valeur observée lors de la transition.


@dataclass(frozen=True)
class _Violation:
    """Valeurs courantes d'une règle qui n'est pas respectée."""

    message: str  # Explication courte de la règle actuellement enfreinte.
    expected: str  # Représentation lisible de la valeur attendue.
    actual: str  # Représentation lisible de la valeur mesurée.


class AlertEngine:
    """Évalue les règles et ne publie que les changements d'état d'une alerte."""

    def __init__(self) -> None:
        # Le compteur et les alertes actives restent en mémoire pendant ce lancement.
        self._latency_streaks: dict[str, int] = {}
        self._active: dict[tuple[str, str], _Violation] = {}

    def observe(self, target: TargetConfig, result: ProbeResult) -> list[AlertEvent]:
        """Compare une mesure aux attentes et retourne ses transitions d'alerte."""
        violations: dict[str, _Violation] = {}

        # Une cible différée n'est ni saine ni en panne : aucune règle ne s'applique.
        if result.status != "unsupported":
            self._evaluate_availability(target, result, violations)
            self._evaluate_latency(target, result, violations)
            self._evaluate_http(target, result, violations)
            self._evaluate_interfaces(target, result, violations)
        else:
            self._latency_streaks[target.name] = 0

        # Une lecture SNMP échouée ne permet pas de confirmer le rétablissement d'une interface.
        if target.type == "device" and result.status != "up":
            self._preserve_interface_violations(target.name, violations)

        return self._transition_events(target.name, violations)

    def _evaluate_availability(
        self,
        target: TargetConfig,
        result: ProbeResult,
        violations: dict[str, _Violation],
    ) -> None:
        """Signale immédiatement un état disponible différent de l'état attendu."""
        actual_up = result.status == "up"
        if actual_up == target.expected_up:
            return

        expected = "disponible" if target.expected_up else "indisponible"
        actual = "disponible" if actual_up else "indisponible"
        violations["availability"] = _Violation(
            message="L'état de disponibilité ne correspond pas à la configuration.",
            expected=expected,
            actual=actual,
        )

    def _evaluate_latency(
        self,
        target: TargetConfig,
        result: ProbeResult,
        violations: dict[str, _Violation],
    ) -> None:
        """Alerte si la latence dépasse son seuil au nombre de cycles configuré."""
        # Une connexion en échec n'a pas une latence de réponse comparable au seuil.
        over_limit = (
            result.status == "up"
            and result.latency_ms is not None
            and result.latency_ms > target.max_latency_ms
        )
        streak = self._latency_streaks.get(target.name, 0) + 1 if over_limit else 0
        self._latency_streaks[target.name] = streak

        # Le délai consécutif par défaut est de trois cycles, comme dans la fiche.
        if not over_limit or streak < target.latency_consecutive_checks:
            return

        violations["latency"] = _Violation(
            message="La latence dépasse le seuil configuré.",
            expected=f"≤ {target.max_latency_ms:.1f} ms",
            actual=f"{result.latency_ms:.1f} ms pendant {streak} cycle(s)",
        )

    def _evaluate_http(
        self,
        target: TargetConfig,
        result: ProbeResult,
        violations: dict[str, _Violation],
    ) -> None:
        """Vérifie le code HTTP attendu et la sous-chaîne configurée, le cas échéant."""
        if target.type != "http":
            return

        # Un code reçu reste exploitable même si la lecture du corps a ensuite échoué.
        if result.http_status is not None and result.http_status != target.expected_status:
            violations["http_status"] = _Violation(
                message="Le code HTTP reçu ne correspond pas au code attendu.",
                expected=str(target.expected_status),
                actual=str(result.http_status),
            )

        if result.body_matches_expected is False:
            violations["http_body"] = _Violation(
                message="La réponse HTTP ne contient pas le texte attendu.",
                expected="sous-chaîne configurée présente",
                actual="sous-chaîne absente",
            )

    def _evaluate_interfaces(
        self,
        target: TargetConfig,
        result: ProbeResult,
        violations: dict[str, _Violation],
    ) -> None:
        """Compare les états SNMP reçus aux états attendus par interface."""
        # Ne comparer que les équipements joignables; l'échec SNMP laisse l'état d'interface inconnu.
        if target.type != "device" or result.status != "up":
            return

        # Chaque interface dispose d'une règle propre pour déclencher et résoudre ses alertes.
        for interface_name, expected_status in target.expected_interfaces.items():
            actual_status = result.interface_statuses.get(interface_name)
            if actual_status == expected_status:
                continue

            # Une interface attendue mais absente de la table SNMP est une violation explicite.
            actual_value = actual_status if actual_status is not None else "absente"
            rule_name = f"interface:{interface_name}"
            violations[rule_name] = _Violation(
                message=f"L'état de l'interface {interface_name} ne correspond pas à l'attendu.",
                expected=expected_status,
                actual=actual_value,
            )

    def _preserve_interface_violations(
        self,
        target_name: str,
        violations: dict[str, _Violation],
    ) -> None:
        """Conserve les alertes d'interface actives tant qu'une lecture fiable manque."""
        # Un équipement injoignable ne donne aucune preuve que ses interfaces sont revenues à la normale.
        for (active_target, rule_name), violation in self._active.items():
            if active_target == target_name and rule_name.startswith("interface:"):
                violations[rule_name] = violation

    def _transition_events(
        self,
        target_name: str,
        violations: dict[str, _Violation],
    ) -> list[AlertEvent]:
        """Crée un événement au déclenchement et un autre au retour à la normale."""
        current_keys = {(target_name, rule) for rule in violations}
        previous_keys = {key for key in self._active if key[0] == target_name}
        events: list[AlertEvent] = []

        # Les règles disparues sont journalisées une seule fois comme rétablies.
        for key in sorted(previous_keys - current_keys):
            previous = self._active.pop(key)
            events.append(
                self._make_event(
                    target_name=target_name,
                    rule=key[1],
                    transition="resolved",
                    message=f"{previous.message} Situation revenue à la normale.",
                    expected=previous.expected,
                    actual="rétabli",
                )
            )

        # Une violation déjà active est mémorisée à jour, sans répéter son alerte.
        for rule, violation in violations.items():
            key = (target_name, rule)
            if key not in self._active:
                events.append(
                    self._make_event(
                        target_name=target_name,
                        rule=rule,
                        transition="triggered",
                        message=violation.message,
                        expected=violation.expected,
                        actual=violation.actual,
                    )
                )
            self._active[key] = violation

        return events

    @staticmethod
    def _make_event(
        target_name: str,
        rule: str,
        transition: AlertTransition,
        message: str,
        expected: str,
        actual: str,
    ) -> AlertEvent:
        """Ajoute une date locale avec fuseau à un changement d'état d'alerte."""
        timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
        return AlertEvent(
            timestamp=timestamp,
            target_name=target_name,
            rule=rule,
            transition=transition,
            message=message,
            expected=expected,
            actual=actual,
        )


class AlertJournal:
    """Ajoute chaque transition d'alerte comme un objet JSON sur une ligne."""

    def __init__(self, path: str | Path) -> None:
        """Mémorise le chemin du journal sans créer le fichier avant une alerte."""
        self.path = Path(path)

    def append(self, event: AlertEvent) -> None:
        """Ajoute l'événement au journal en conservant les anciennes entrées."""
        # Le format JSONL reste facile à lire maintenant et à importer en étape 3.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as journal_file:
            journal_file.write(
                json.dumps(asdict(event), ensure_ascii=False, sort_keys=True) + "\n"
            )
