"""Persistance PostgreSQL des mesures et transitions d'alerte."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Sequence

import psycopg
from psycopg.types.json import Jsonb

from .alerts import AlertEvent
from .probes import ProbeResult


class StorageError(RuntimeError):
    """Erreur lisible de connexion ou d'écriture dans PostgreSQL."""


class PostgresStore:
    """Enregistre les cycles de supervision dans deux tables PostgreSQL."""

    # Ces tables sont créées dans la base configurée; le programme ne crée pas la base elle-même.
    _SCHEMA_STATEMENTS = (
        """
        -- Une ligne conserve le résultat de chaque sonde exécutée.
        CREATE TABLE IF NOT EXISTS netactivite_measurements (
            id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            measured_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            target_name TEXT NOT NULL,
            target_type TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('up', 'down', 'unsupported')),
            latency_ms DOUBLE PRECISION CHECK (latency_ms IS NULL OR latency_ms >= 0),
            detail TEXT NOT NULL DEFAULT '',
            http_status SMALLINT CHECK (http_status IS NULL OR http_status BETWEEN 100 AND 599),
            body_matches_expected BOOLEAN,
            interface_statuses JSONB NOT NULL DEFAULT '{}'::jsonb
        )
        """,
        """
        -- Ajouter la colonne aux bases déjà créées lors de l'étape PostgreSQL précédente.
        ALTER TABLE netactivite_measurements
            ADD COLUMN IF NOT EXISTS interface_statuses JSONB NOT NULL DEFAULT '{}'::jsonb
        """,
        """
        -- Les événements d'alerte conservent séparément les déclenchements et rétablissements.
        CREATE TABLE IF NOT EXISTS netactivite_alerts (
            id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            occurred_at TIMESTAMPTZ NOT NULL,
            target_name TEXT NOT NULL,
            rule_name TEXT NOT NULL,
            transition TEXT NOT NULL CHECK (transition IN ('triggered', 'resolved')),
            message TEXT NOT NULL,
            expected TEXT NOT NULL,
            actual TEXT NOT NULL
        )
        """,
        """
        -- Cet index accélère les consultations chronologiques par cible.
        CREATE INDEX IF NOT EXISTS netactivite_measurements_target_time_idx
            ON netactivite_measurements (target_name, measured_at DESC)
        """,
        """
        -- Cet index applique le même accès rapide aux événements d'alerte.
        CREATE INDEX IF NOT EXISTS netactivite_alerts_target_time_idx
            ON netactivite_alerts (target_name, occurred_at DESC)
        """,
    )

    # Les paramètres de mesure sont liés séparément pour éviter de construire du SQL avec les données.
    _INSERT_MEASUREMENT = """
        INSERT INTO netactivite_measurements (
            target_name, target_type, status, latency_ms, detail,
            http_status, body_matches_expected, interface_statuses
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    """

    # L'heure de l'alerte provient de l'événement; le reste des valeurs suit le même ordre que la table.
    _INSERT_ALERT = """
        INSERT INTO netactivite_alerts (
            occurred_at, target_name, rule_name, transition, message, expected, actual
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
    """

    def __init__(self, connection: psycopg.Connection) -> None:
        """Garde une connexion ouverte pour la durée du processus de surveillance."""
        self._connection = connection

    @classmethod
    def connect_from_environment(cls) -> PostgresStore:
        """Ouvre PostgreSQL avec NETACTIVITE_DATABASE_URL ou les variables PG* standard."""
        # Une chaîne de connexion vide laisse libpq lire PGHOST, PGPORT, PGDATABASE, PGUSER et PGPASSWORD.
        conninfo = os.environ.get("NETACTIVITE_DATABASE_URL", "")
        try:
            connection = psycopg.connect(conninfo, connect_timeout=5)
        except psycopg.Error as exc:
            # Ne jamais inclure la chaîne de connexion dans l'erreur, car elle peut contenir un mot de passe.
            raise StorageError(
                "Connexion PostgreSQL impossible; vérifie le serveur et les variables d'environnement."
            ) from exc

        return cls(connection)

    def ensure_schema(self) -> None:
        """Crée les tables et index requis sans effacer les données existantes."""
        try:
            # Un seul bloc transactionnel évite de laisser un schéma partiellement créé.
            with self._connection.transaction():
                with self._connection.cursor() as cursor:
                    for statement in self._SCHEMA_STATEMENTS:
                        cursor.execute(statement)
        except psycopg.Error as exc:
            raise StorageError(f"Préparation du schéma PostgreSQL impossible : {exc}") from exc

    def record_cycle(
        self,
        measurements: Sequence[ProbeResult],
        alerts: Sequence[AlertEvent],
    ) -> None:
        """Enregistre atomiquement toutes les mesures et alertes d'un cycle."""
        if not measurements and not alerts:
            return

        try:
            # Un cycle est tout ou rien : ses mesures et ses alertes partagent la transaction.
            with self._connection.transaction():
                with self._connection.cursor() as cursor:
                    if measurements:
                        cursor.executemany(
                            self._INSERT_MEASUREMENT,
                            [
                                (
                                    result.target_name,
                                    result.target_type,
                                    result.status,
                                    result.latency_ms,
                                    result.detail,
                                    result.http_status,
                                    result.body_matches_expected,
                                    # Jsonb garde la table d'interfaces comme objet JSON interrogeable.
                                    Jsonb(result.interface_statuses),
                                )
                                for result in measurements
                            ],
                        )

                    if alerts:
                        cursor.executemany(
                            self._INSERT_ALERT,
                            [
                                (
                                    datetime.fromisoformat(event.timestamp),
                                    event.target_name,
                                    event.rule,
                                    event.transition,
                                    event.message,
                                    event.expected,
                                    event.actual,
                                )
                                for event in alerts
                            ],
                        )
        except (psycopg.Error, ValueError) as exc:
            # Un échec de conversion d'heure ou d'insertion annule le cycle complet.
            raise StorageError(f"Enregistrement du cycle PostgreSQL impossible : {exc}") from exc

    def close(self) -> None:
        """Libère la session PostgreSQL à l'arrêt de la CLI."""
        self._connection.close()
