"""Sondes réseau simples pour les cibles TCP et HTTP."""

from __future__ import annotations

import socket
import asyncio
import os
from dataclasses import dataclass, field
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
    interface_statuses: dict[str, str] = field(default_factory=dict)  # États IF-MIB reçus par nom.


# Les identifiants numériques évitent d'exiger le chargement des fichiers MIB sur la machine.
_IF_NAME_OID = "1.3.6.1.2.1.31.1.1.1.1"  # IF-MIB::ifName, indexé par ifIndex.
_IF_DESCR_OID = "1.3.6.1.2.1.2.2.1.2"  # IF-MIB::ifDescr, solution de repli pour le nom.
_IF_OPER_STATUS_OID = "1.3.6.1.2.1.2.2.1.8"  # IF-MIB::ifOperStatus, état opérationnel.

# Les numéros suivent l'énumération standard de IF-MIB::ifOperStatus.
_IF_OPER_STATES = {
    1: "up",
    2: "down",
    3: "testing",
    4: "unknown",
    5: "dormant",
    6: "not-present",
    7: "lower-layer-down",
}


async def _walk_snmp_column(
    dispatcher: object,
    community: str,
    transport_target: object,
    column_oid: str,
) -> dict[int, object]:
    """Lit toutes les lignes d'une colonne SNMP indexée par ifIndex."""
    # Importer le client SNMP à la demande garde les sondes TCP/HTTP utilisables avant réinstallation.
    from pysnmp.hlapi.v1arch.asyncio import (
        CommunityData,
        ObjectIdentity,
        ObjectType,
        bulk_walk_cmd,
    )

    # L'OID racine sert à ignorer une éventuelle réponse située hors de la colonne demandée.
    root_oid = tuple(int(part) for part in column_oid.split("."))
    values: dict[int, object] = {}

    # GETBULK lit efficacement toute la colonne sans connaître d'avance le nombre d'interfaces.
    async for error_indication, error_status, error_index, var_binds in bulk_walk_cmd(
        dispatcher,
        CommunityData(community, mpModel=1),
        transport_target,
        0,
        25,
        ObjectType(ObjectIdentity(column_oid)),
        lookupMib=False,
        lexicographicMode=False,
        maxRows=4096,
        maxCalls=64,
    ):
        # Une erreur de protocole arrête cette cible sans interrompre le cycle général.
        if error_indication:
            raise RuntimeError(str(error_indication))
        if error_status:
            failed_oid = "?"
            if error_index and var_binds:
                # L'index SNMP commence à 1; vérifier la borne protège d'une réponse mal formée.
                error_position = int(error_index) - 1
                if 0 <= error_position < len(var_binds):
                    failed_oid = str(var_binds[error_position][0])
            # Les versions de PySNMP et les stubs peuvent exposer l'état comme texte ou entier.
            pretty_print = getattr(error_status, "prettyPrint", None)
            status_text = pretty_print() if callable(pretty_print) else str(error_status)
            raise RuntimeError(f"{status_text} à {failed_oid}")

        # Chaque identifiant retourné se termine par ifIndex pour les colonnes IF-MIB ciblées.
        for returned_oid, value in var_binds:
            oid_parts = tuple(int(part) for part in returned_oid)
            if len(oid_parts) <= len(root_oid) or oid_parts[: len(root_oid)] != root_oid:
                continue
            values[oid_parts[-1]] = value

    return values


async def _collect_device_interfaces(target: TargetConfig, community: str) -> dict[str, str]:
    """Lit les noms et les états opérationnels des interfaces d'un équipement."""
    # Ces imports restent dans la sonde pour rendre l'absence de PySNMP explicite par cible.
    from pysnmp.hlapi.v1arch.asyncio import SnmpDispatcher, UdpTransportTarget

    # Inclure la résolution du nom et les deux lectures de table dans le délai de la cible.
    async def collect_with_timeout() -> dict[str, str]:
        # Le dispatcher libère son socket et ses ressources lorsque la collecte est terminée.
        with SnmpDispatcher() as dispatcher:
            # PySNMP 7.1 construit les cibles UDP de façon asynchrone.
            transport_target = await UdpTransportTarget.create(
                (target.host or "", target.snmp_port),
                timeout=target.timeout_seconds,
                retries=0,
            )

            # ifName fournit le nom lisible; ifDescr couvre les agents plus anciens ou incomplets.
            interface_names = await _walk_snmp_column(
                dispatcher,
                community,
                transport_target,
                _IF_NAME_OID,
            )
            if not interface_names:
                interface_names = await _walk_snmp_column(
                    dispatcher,
                    community,
                    transport_target,
                    _IF_DESCR_OID,
                )

            # Une seconde lecture relève l'état courant de chaque interface par son index commun.
            raw_statuses = await _walk_snmp_column(
                dispatcher,
                community,
                transport_target,
                _IF_OPER_STATUS_OID,
            )

        # Associer les deux colonnes par ifIndex, puis convertir les valeurs numériques en noms.
        statuses: dict[str, str] = {}
        for interface_index, raw_status in raw_statuses.items():
            raw_name = interface_names.get(interface_index)
            if raw_name is None:
                continue
            interface_name = raw_name.prettyPrint().strip()
            if not interface_name:
                continue
            status_number = int(raw_status)
            statuses[interface_name] = _IF_OPER_STATES.get(status_number, "unknown")
        return statuses

    # asyncio.wait_for impose un plafond global même si plusieurs colonnes nécessitent des échanges.
    return await asyncio.wait_for(collect_with_timeout(), timeout=target.timeout_seconds)


def _probe_device(target: TargetConfig) -> ProbeResult:
    """Interroge un équipement en SNMP v2c et rapporte l'état opérationnel de ses interfaces."""
    # La communauté reste une donnée d'environnement et ne transite jamais par l'inventaire YAML.
    community = os.environ.get(target.snmp_community_env, "")
    if not community:
        return ProbeResult(
            target_name=target.name,
            target_type=target.type,
            status="unsupported",
            detail=f"communauté SNMP absente; définir {target.snmp_community_env}",
        )

    # perf_counter mesure le temps réseau sans dépendre de l'horloge système.
    started = perf_counter()
    try:
        interface_statuses = asyncio.run(_collect_device_interfaces(target, community))
    except ModuleNotFoundError:
        # Un environnement ancien peut lancer les autres sondes avant l'installation des dépendances.
        return ProbeResult(
            target_name=target.name,
            target_type=target.type,
            status="unsupported",
            detail="PySNMP absent; réinstaller le projet avec pip install -e .",
            latency_ms=(perf_counter() - started) * 1000,
        )
    except (asyncio.TimeoutError, TimeoutError):
        # Un délai SNMP dépassé indique que la sonde de cet équipement n'a pas abouti.
        return ProbeResult(
            target_name=target.name,
            target_type=target.type,
            status="down",
            latency_ms=(perf_counter() - started) * 1000,
            detail="délai SNMP dépassé",
        )
    except Exception as exc:
        # Isoler toute erreur de sonde SNMP; seul le type d'exception est affiché pour protéger le secret.
        return ProbeResult(
            target_name=target.name,
            target_type=target.type,
            status="down",
            latency_ms=(perf_counter() - started) * 1000,
            detail=f"erreur SNMP : {type(exc).__name__}",
        )

    # Une réponse SNMP valide signifie que l'équipement répond; les états par interface restent distincts.
    return ProbeResult(
        target_name=target.name,
        target_type=target.type,
        status="up",
        latency_ms=(perf_counter() - started) * 1000,
        detail=f"{len(interface_statuses)} interface(s) lue(s)",
        interface_statuses=interface_statuses,
    )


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
    """Vérifie une cible TCP, HTTP ou un équipement réseau SNMP."""
    if target.type == "tcp":
        return _probe_tcp(target)
    if target.type == "http":
        return _probe_http(target)
    if target.type == "device":
        return _probe_device(target)
    return ProbeResult(
        target_name=target.name,
        target_type=target.type,
        status="unsupported",
        detail="type de cible non pris en charge",
    )
