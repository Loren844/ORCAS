"""Tests du dépôt contre une vraie base TimescaleDB, migrations de fog/migrations/ appliquées.

Ignorés sans `ORCA_FOG_TEST_DATABASE_URL` : URL d'une base TimescaleDB où l'utilisateur peut créer
des bases (par exemple celle de `compose.yml`). Chaque test travaille dans une base jetable.

    ORCA_FOG_TEST_DATABASE_URL=postgresql://orca:orca-dev@localhost:5432/orca pytest
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import asyncpg
import pytest

from orca_fog.alerts import AlertEngine, Detection
from orca_fog.commands import Command
from orca_fog.live import LivePark
from orca_fog.messages import EdgeAlert, ReportValidator, parse_alert, parse_report
from orca_fog.repository import PgRepository
from orca_fog.tanks import load_park
from support import BOOT, SCHEMA, T0, TANKS, WINDOW, payload, report_doc, topic

URL = os.environ.get("ORCA_FOG_TEST_DATABASE_URL")
MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"

pytestmark = pytest.mark.skipif(URL is None, reason="ORCA_FOG_TEST_DATABASE_URL non définie")


@pytest.fixture
async def pool() -> AsyncIterator[asyncpg.Pool]:
    assert URL is not None
    name = f"orca_test_{uuid.uuid4().hex[:12]}"
    admin = await asyncpg.connect(URL)
    await admin.execute(f'CREATE DATABASE "{name}"')
    try:
        test_url = URL.rsplit("/", 1)[0] + f"/{name}"
        conn = await asyncpg.connect(test_url)
        try:
            for migration in sorted(MIGRATIONS.glob("*.sql")):
                async with conn.transaction():
                    await conn.execute(migration.read_text(encoding="utf-8"))
        finally:
            await conn.close()
        pool = await asyncpg.create_pool(test_url, min_size=1, max_size=2)
        try:
            yield pool
        finally:
            await pool.close()
    finally:
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        await admin.close()


def parsed(validator: ReportValidator, tank: str = "a1", **kwargs):
    return parse_report(topic(tank), payload(report_doc(tank=tank, **kwargs)), validator)


async def test_rapport_rejoue_deux_fois_stocke_une_fois(pool, validator) -> None:
    repo = PgRepository(pool)
    received = T0 + WINDOW + timedelta(seconds=1)
    assert await repo.insert_report(parsed(validator, seq=1), received) is True
    assert await repo.insert_report(parsed(validator, seq=1), received + WINDOW) is False
    assert await pool.fetchval("SELECT count(*) FROM tank_report") == 1
    # Un agrégat par grandeur, écrit une seule fois aussi.
    rows = await pool.fetch(
        "SELECT quantity, mean, min, quality, reason, received_at FROM measurement_agg"
        " ORDER BY quantity"
    )
    assert [(r["quantity"], r["mean"], r["min"], r["quality"]) for r in rows] == [
        ("ph", None, None, "INVALIDE"),
        ("temperature_c", 26.1, 26.0, "VALIDE"),
    ]
    assert {r["received_at"] for r in rows} == {received}


async def test_colonnes_extraites_et_rapport_complet(pool, validator) -> None:
    repo = PgRepository(pool)
    received = T0 + 3 * WINDOW
    await repo.insert_report(parsed(validator, seq=2), received)
    row = await pool.fetchrow("SELECT * FROM tank_report")
    assert (row["tank"], row["site"], row["seq"], row["boot_id"]) == ("a1", "parc-nice", 2, BOOT)
    assert (row["window_start"], row["window_end"]) == (T0 + WINDOW, T0 + 2 * WINDOW)
    assert row["received_at"] - row["window_end"] == WINDOW
    assert (row["state_level"], row["degraded"], row["mode"]) == ("NOMINAL", True, None)
    assert await repo.stored_identity("a1", T0 + WINDOW) == (2, BOOT)
    assert await repo.stored_identity("a1", T0) is None


async def test_received_at_sans_valeur_par_defaut(pool) -> None:
    with pytest.raises(asyncpg.NotNullViolationError):
        await pool.execute(
            "INSERT INTO tank_report (tank, window_start, window_end, site, schema_version,"
            " config_version, clock_synced, state_level, degraded, report, seq, boot_id)"
            " VALUES ('a1', now(), now(), 'p', 1, 0, true, 'NOMINAL', false, '{}', 1, $1)",
            BOOT,
        )


async def test_dernier_rapport_et_demarrages_relus(pool, validator) -> None:
    repo = PgRepository(pool)
    other = uuid.uuid4()
    await repo.insert_report(parsed(validator, seq=1), T0 + WINDOW)
    await repo.insert_report(parsed(validator, seq=2, boot=other), T0 + 2 * WINDOW)
    await repo.insert_report(parsed(validator, seq=1, tank="b1"), T0 + WINDOW)
    stored = {s.tank: s for s in await repo.latest_reports()}
    assert stored["a1"].seq == 2
    assert stored["a1"].boot_id == other
    assert stored["a1"].boots == {BOOT, other}
    assert stored["a1"].document == report_doc(seq=2, boot=other)
    assert stored["b1"].window_start == T0


async def test_ingestion_de_bout_en_bout(pool, validator) -> None:
    repo = PgRepository(pool)
    park = load_park(TANKS)
    await repo.sync_tanks(park)
    live = LivePark(park, repo, validator)
    for seq in (1, 2, 2, 3):
        await live.handle_report(topic(), payload(report_doc(seq=seq)))
    assert await pool.fetchval("SELECT count(*) FROM tank_report") == 3
    restarted = LivePark(park, repo, validator)
    await restarted.restore()
    assert restarted.tanks["a1"].report == report_doc(seq=3)


# -- Alertes et commandes (#15) ---------------------------------------------------------------


def edge_alert(minute: int, active: bool = True) -> EdgeAlert:
    return parse_alert(
        "orca/parc-nice/a1/alert/critique",
        json.dumps(
            {
                "type": "threshold",
                "subject": "temperature_c",
                "active": active,
                "timestamp": f"2026-12-01T13:{minute:02d}:00Z",
                "message": "Température haute",
                "detail": {"value": 29.4},
            }
        ),
    )


async def test_alerte_persistee_et_relue(pool) -> None:
    repo = PgRepository(pool, "parc-nice")
    engine = AlertEngine(repo, lambda m: None)
    alert, _ = engine.observe(
        Detection("a1", "threshold:temperature_c", True, T0, "critique", "haute", {"v": 29.4})
    )
    engine.observe(Detection("a1", "threshold:temperature_c", True, T0 + WINDOW, "critique"))
    await engine.writer.flush()
    [stored] = await repo.open_alerts()
    assert stored == alert
    engine.acknowledge(alert.id, "tech", T0 + 2 * WINDOW)
    engine.observe(Detection("a1", "threshold:temperature_c", False, T0 + 3 * WINDOW))
    await engine.writer.flush()
    assert await repo.open_alerts() == []
    [closed] = await repo.list_alerts(["CLOSE"], "a1", 10)
    assert (closed.status, closed.acknowledged_by, closed.occurrences) == ("CLOSE", "tech", 2)
    assert await repo.list_alerts(["OUVERTE"], None, 10) == []


async def test_une_seule_alerte_non_close_par_cause(pool) -> None:
    repo = PgRepository(pool, "parc-nice")
    first = AlertEngine(repo, lambda m: None)
    second = AlertEngine(repo, lambda m: None)
    first.observe(Detection("a1", "presence", True, T0))
    await first.writer.flush()
    with pytest.raises(asyncpg.UniqueViolationError):
        alert, _ = second.observe(Detection("a1", "presence", True, T0))
        await repo.save_alert(alert)


async def test_journal_des_alertes_de_l_edge(pool) -> None:
    repo = PgRepository(pool, "parc-nice")
    park = load_park(TANKS)
    await repo.sync_tanks(park)
    received = T0 + WINDOW
    assert await repo.insert_alert_event(edge_alert(0), received) is True
    assert await repo.insert_alert_event(edge_alert(0), received) is False
    live = LivePark(park, repo, ReportValidator.from_file(SCHEMA))
    await live.handle_alert(
        "orca/parc-nice/a1/alert/critique",
        json.dumps(
            {"type": "threshold", "subject": "temperature_c", "timestamp": "2026-12-01T13:05:00Z"}
        ),
    )
    await live.alerts.writer.flush()
    [alert] = live.alerts.open_alerts()
    linked = await pool.fetchval("SELECT alert_id FROM alert_event WHERE ts = $1", T0 + WINDOW)
    assert linked == alert.id


async def test_commande_persistee(pool) -> None:
    repo = PgRepository(pool, "parc-nice")
    command = Command(
        id=str(uuid.uuid4()),
        site="parc-nice",
        tank="a1",
        actuator="A01",
        mode="MANUEL",
        value=27.5,
        requested_by="tech",
        issued_at=T0,
        ttl_s=300,
    )
    await repo.insert_command(command)
    assert [c.id for c in await repo.pending_commands()] == [command.id]
    command.status = "clipped"
    command.reason = "rampe"
    command.applied_value = 26.5
    command.acked_at = T0 + WINDOW
    await repo.update_command(command)
    assert await repo.get_command(command.id) == command
    assert await repo.pending_commands() == []
    row = await pool.fetchrow("SELECT result, issued_at FROM command")
    assert (row["result"], row["issued_at"]) == ("clipped", T0)
    assert await repo.list_commands("a1", 10) == [command]
    assert await repo.get_command("inconnue") is None
