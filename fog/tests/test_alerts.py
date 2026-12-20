"""Moteur d'alertes : anti-répétition (EX-A06) et cycle de vie."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from orca_fog.alerts import (
    AlertEngine,
    AlertNotFoundError,
    Detection,
    presence_detection,
    report_detections,
)
from orca_fog.messages import ReportValidator, parse_report
from support import T0, FakeRepository, payload, report_doc, topic

MIN = timedelta(minutes=1)


class Engine:
    """Moteur, dépôt factice et messages diffusés."""

    def __init__(self) -> None:
        self.repo = FakeRepository()
        self.sent: list[dict[str, Any]] = []
        self.engine = AlertEngine(self.repo, self.sent.append)

    def events(self) -> list[str]:
        return [m["event"] for m in self.sent]

    def see(self, minutes: float, *, active: bool = True, **kw: Any) -> Any:
        d = Detection(
            tank=kw.pop("tank", "a1"),
            cause=kw.pop("cause", "threshold:temperature_c"),
            active=active,
            at=T0 + minutes * MIN,
            **kw,
        )
        return self.engine.observe(d)


@pytest.fixture
def e() -> Engine:
    return Engine()


async def test_une_cause_une_seule_alerte(e: Engine) -> None:
    for minute in range(0, 30, 5):
        e.see(minute)
    assert len(e.engine.open_alerts()) == 1
    alert = e.engine.open_alerts()[0]
    assert alert.occurrences == 6
    assert alert.last_seen_at == T0 + 25 * MIN
    await e.engine.writer.flush()
    assert len(e.repo.alerts) == 1


async def test_deux_causes_deux_alertes(e: Engine) -> None:
    e.see(0, cause="threshold:temperature_c")
    e.see(0, cause="threshold:ph")
    e.see(0, cause="threshold:ph", tank="a2")
    assert len(e.engine.open_alerts()) == 3


async def test_confirmation_avant_ouverture(e: Engine) -> None:
    assert e.see(0, confirmations=3) is None
    assert e.see(5, confirmations=3) is None
    assert e.engine.open_alerts() == []
    alert, event = e.see(10, confirmations=3)
    assert event == "opened"
    assert alert.opened_at == T0 + 10 * MIN


async def test_confirmation_interrompue_repart_de_zero(e: Engine) -> None:
    e.see(0, confirmations=3)
    e.see(5, confirmations=3)
    e.see(10, active=False)
    e.see(15, confirmations=3)
    e.see(20, confirmations=3)
    assert e.engine.open_alerts() == []
    assert e.see(25, confirmations=3) is not None


async def test_meme_detection_recue_deux_fois_compte_une_fois(e: Engine) -> None:
    e.see(0, confirmations=2)
    e.see(0, confirmations=2)
    assert e.engine.open_alerts() == []
    e.see(5)
    e.see(5)
    assert e.engine.open_alerts()[0].occurrences == 1


async def test_reemission_au_plus_toutes_les_15_min(e: Engine) -> None:
    for minute in range(0, 35, 5):
        e.see(minute)
    # Ouverte à 0, ré-émise à 15 et 30 ; les détections de 5, 10, 20, 25 sont silencieuses.
    assert e.events() == ["opened", "reemitted", "reemitted"]
    assert e.engine.open_alerts()[0].last_emitted_at == T0 + 30 * MIN


async def test_pas_de_reemission_d_une_alerte_acquittee(e: Engine) -> None:
    alert, _ = e.see(0)
    e.engine.acknowledge(alert.id, "tech", T0 + MIN)
    e.see(20)
    e.see(40)
    assert e.events() == ["opened", "acknowledged"]


async def test_aggravation_emise_tout_de_suite(e: Engine) -> None:
    e.see(0, severity="majeure")
    _, event = e.see(1, severity="critique")
    assert event == "escalated"
    assert e.engine.open_alerts()[0].severity == "critique"
    assert len(e.engine.open_alerts()) == 1


async def test_aggravation_d_une_alerte_acquittee_la_rouvre(e: Engine) -> None:
    alert, _ = e.see(0, severity="majeure")
    e.engine.acknowledge(alert.id, "tech", T0 + MIN)
    e.see(2, severity="critique")
    assert alert.status == "OUVERTE"
    assert alert.acknowledged_by is None


async def test_attenuation_sans_emission(e: Engine) -> None:
    e.see(0, severity="critique")
    _, event = e.see(5, severity="majeure")
    assert event == "updated"
    assert e.events() == ["opened", "updated"]


async def test_acquittee_puis_cause_disparue_close(e: Engine) -> None:
    alert, _ = e.see(0)
    assert e.engine.acknowledge(alert.id, "tech", T0 + MIN).status == "ACQUITTEE"
    e.see(10, active=False)
    assert alert.status == "CLOSE"
    assert alert.closed_at == T0 + 10 * MIN
    assert e.engine.open_alerts() == []
    assert e.events() == ["opened", "acknowledged", "closed"]


async def test_cause_disparue_reste_affichee_jusqu_a_l_acquittement(e: Engine) -> None:
    alert, _ = e.see(0)
    e.see(10, active=False)
    assert alert.status == "OUVERTE"
    assert alert.resolved_at == T0 + 10 * MIN
    assert e.engine.open_alerts() == [alert]
    e.engine.acknowledge(alert.id, "tech", T0 + 12 * MIN)
    assert alert.status == "CLOSE"
    assert e.events() == ["opened", "resolved", "closed"]


async def test_cause_revenue_avant_acquittement_meme_alerte(e: Engine) -> None:
    alert, _ = e.see(0)
    e.see(5, active=False)
    _, event = e.see(8)
    assert event == "updated"
    assert alert.active
    assert len(e.engine.open_alerts()) == 1


async def test_apres_cloture_la_cause_ouvre_une_nouvelle_alerte(e: Engine) -> None:
    first, _ = e.see(0)
    e.engine.acknowledge(first.id, "tech", T0 + MIN)
    e.see(5, active=False)
    second, event = e.see(10)
    assert event == "opened"
    assert second.id != first.id
    await e.engine.writer.flush()
    assert {a.status for a in e.repo.alerts.values()} == {"CLOSE", "OUVERTE"}


async def test_acquittement_idempotent(e: Engine) -> None:
    alert, _ = e.see(0)
    e.engine.acknowledge(alert.id, "tech", T0 + MIN)
    e.engine.acknowledge(alert.id, "autre", T0 + 2 * MIN)
    assert alert.acknowledged_by == "tech"
    assert e.events() == ["opened", "acknowledged"]


async def test_acquitter_une_alerte_inconnue(e: Engine) -> None:
    import uuid

    with pytest.raises(AlertNotFoundError):
        e.engine.acknowledge(uuid.uuid4(), "tech", T0)


async def test_detection_rejouee_en_retard_ignoree(e: Engine) -> None:
    alert, _ = e.see(10)
    # Rejeu après coupure : une fin de cause plus ancienne ne ferme rien.
    assert e.see(5, active=False) is None
    assert alert.active
    assert alert.last_seen_at == T0 + 10 * MIN


async def test_etat_relu_au_demarrage(e: Engine) -> None:
    alert, _ = e.see(0)
    await e.engine.writer.flush()
    restarted = AlertEngine(e.repo, lambda m: None)
    await restarted.restore()
    assert [a.id for a in restarted.open_alerts()] == [alert.id]
    # La même cause ne rouvre pas une seconde alerte après redémarrage.
    restarted.observe(Detection("a1", "threshold:temperature_c", True, T0 + 5 * MIN))
    assert len(restarted.open_alerts()) == 1


async def test_base_injoignable_n_arrete_pas_le_moteur(e: Engine) -> None:
    e.repo.fail = True
    e.see(0)
    await e.engine.writer.flush()
    assert len(e.engine.open_alerts()) == 1


async def test_diffusion_websocket(e: Engine) -> None:
    e.see(0, severity="critique", message="Température haute")
    message = e.sent[0]
    assert message["type"] == "alert"
    assert message["event"] == "opened"
    assert message["alert"]["severity"] == "critique"
    assert message["alert"]["status"] == "OUVERTE"
    assert message["alert"]["active"] is True
    assert message["alert"]["opened_at"] == "2026-12-01T13:00:00.000Z"


# -- Détections tirées du rapport et de la présence ----------------------------------------


def test_detections_de_qualite_du_rapport(validator: ReportValidator) -> None:
    report = parse_report(topic(), payload(report_doc()), validator)
    found = {d.cause: d for d in report_detections(report)}
    assert set(found) == {"quality:ph", "quality:temperature_c"}
    assert found["quality:ph"].active
    assert found["quality:ph"].severity == "majeure"
    assert "S03" in found["quality:ph"].message
    assert not found["quality:temperature_c"].active
    assert found["quality:ph"].at == report.window_end


def test_detection_de_presence() -> None:
    assert presence_detection("a1", False, "timeout", T0).active
    assert presence_detection("a1", False, "last_will", T0).severity == "majeure"
    assert not presence_detection("a1", True, "online", T0).active
