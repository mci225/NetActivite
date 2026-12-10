"""Sondes réseau simples pour les cibles TCP et HTTP."""

from __future__ import annotations

import socket
from dataclasses import dataclass
from http.client import HTTPException
from time import perf_counter
from typing import BinaryIO, Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .config import TargetConfig


# Les règles distinguent une panne d'une sonde qui n'est pas encore implémentée.
ProbeStatus = Literal["up", "down", "unsupported"]


@dataclass(frozen=True)
class ProbeResult:
    """Résultat d'une vérification d'une cible."""

    target_name: str  # Nom stable repris de l'inventaire YAML.
    target_type: str  # Protocole demandé par la configuration.
    status: ProbeStatus  # Résultat de disponibilité, distinct des règles d'alerte.
    latency_ms: float | None = None  # Temps de sonde, absent pour les types différés.
    detail: str = ""  # Texte sûr pour l'affichage, sans corps HTTP complet.
    http_status: int | None = None  # Code HTTP reçu, même si le corps n'a pas fini d'être lu.
    body_matches_expected: bool | None = None  # None si aucun texte attendu n'a été configuré.


def _failure_detail(
    error: HTTPException | OSError | URLError | ValueError | OverflowError,
) -> str:
    """Traduit les erreurs réseau courantes en message affichable."""
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "délai dépassé"
    return f"erreur de connexion : {reason}"


def _body_contains_expected(response: BinaryIO, expected: str) -> bool:
    """Cherche le texte attendu par blocs sans garder tout le corps en mémoire."""
    needle = expected.encode("utf-8")
    overlap = b""
    found = False

    # Lire le corps complet donne une mesure de latence de bout en bout et
    # permet de détecter une chaîne qui se trouve au-delà du premier bloc.
    while True:
        chunk = response.read(8192)
        if not chunk:
            return found

        combined = overlap + chunk
        if needle in combined:
            found = True

        # Garder le suffixe nécessaire pour repérer une chaîne entre deux blocs.
        overlap = combined[-(len(needle) - 1) :] if len(needle) > 1 else b""


def _probe_tcp(target: TargetConfig) -> ProbeResult:
    """Mesure le temps nécessaire pour établir une connexion TCP."""
    started = perf_counter()
    try:
        # Les champs requis sont validés lors du chargement de la configuration.
        with socket.create_connection(
            (target.host or "", target.port or 0),
            timeout=target.timeout_seconds,
        ):
            pass
    except (OSError, ValueError, OverflowError) as exc:
        return ProbeResult(
            target_name=target.name,
            target_type=target.type,
            status="down",
            latency_ms=(perf_counter() - started) * 1000,
            detail=_failure_detail(exc),
        )

    return ProbeResult(
        target_name=target.name,
        target_type=target.type,
        status="up",
        latency_ms=(perf_counter() - started) * 1000,
        detail="connexion établie",
    )


def _probe_http(target: TargetConfig) -> ProbeResult:
    """Mesure la réponse HTTP et vérifie son corps si une chaîne est configurée."""
    started = perf_counter()
    status_code: int | None = None
    body_matches_expected: bool | None = None

    try:
        request = Request(target.url or "", method=target.method.upper())
        try:
            response = urlopen(request, timeout=target.timeout_seconds)
            status_code = response.getcode()
        except HTTPError as exc:
            # Un code 4xx/5xx reste une réponse reçue et sera comparé à la règle.
            response = exc
            status_code = exc.code

        with response:
            if target.expected_body_contains is not None:
                body_matches_expected = _body_contains_expected(
                    response,
                    target.expected_body_contains,
                )
    except (HTTPException, OSError, URLError, ValueError, OverflowError) as exc:
        # Les erreurs de transport et de protocole deviennent un résultat local à cette cible.
        return ProbeResult(
            target_name=target.name,
            target_type=target.type,
            status="down",
            latency_ms=(perf_counter() - started) * 1000,
            detail=_failure_detail(exc),
            http_status=status_code,
        )

    return ProbeResult(
        target_name=target.name,
        target_type=target.type,
        status="up",
        latency_ms=(perf_counter() - started) * 1000,
        detail=f"réponse HTTP {status_code}",
        http_status=status_code,
        body_matches_expected=body_matches_expected,
    )


def probe_target(target: TargetConfig) -> ProbeResult:
    """Vérifie une cible TCP ou HTTP, ou indique si son type est différé."""
    if target.type == "tcp":
        return _probe_tcp(target)
    if target.type == "http":
        return _probe_http(target)
    return ProbeResult(
        target_name=target.name,
        target_type=target.type,
        status="unsupported",
        detail="type de cible prévu à l'étape 4",
    )
