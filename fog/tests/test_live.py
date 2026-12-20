import json
import uuid
from datetime import UTC, datetime, timedelta

import aiomqtt
import pytest

from orca_fog.ingest import dispatch
from orca_fog.live import LivePark
from orca_fog.messages import ReportValidator
from orca_fog.tanks import load_park
from support import BOOT, T0, TANKS, WINDOW, FakeRepository, FakeTime, payload, report_doc, topic

FACTOR = 60


def clock_payload(time: FakeTime, sim: datetime) -> bytes:
    return json.dumps(
        {"real_epoch": time.now, "sim_epoch": sim.timestamp(), "factor": FACTOR}
    ).encode()


@pytest.fixture
def time() -> FakeTime:
    return FakeTime()


@pytest.fixture
def repo() -> FakeRepository:
    return FakeRepository()


@pytest.fixture
def live(repo: FakeRepository, validator: ReportValidator, time: FakeTime) -> LivePark:
    park = LivePark(load_park(TANKS), repo, validator, real_time=time)
    # Horloge : temps simulé = fin de la fenêtre 1 + 1 s, au temps réel courant.
    park.handle_clock(clock_payload(time, T0 + WINDOW + timedelta(seconds=1)))
    return park


def advance(time: FakeTime, sim: timedelta) -> None:
    """Avance le temps réel de façon à faire passer `sim` en temps simulé."""
    time.now += sim.total_seconds() / FACTOR


def messages(live: LivePark) -> list[dict]:
    client = live.connect()
    out = []
    while not client.queue.empty():
        out.append(client.queue.get_nowait())
    return out


async def test_rapport_rejoue_deux_fois_stocke_une_fois(live: LivePark, repo) -> None:
    assert await live.handle_report(topic(), payload(report_doc(seq=1))) is True
    assert await live.handle_report(topic(), payload(report_doc(seq=1))) is False
    assert len(repo.reports) == 1


async def test_reception_datee_en_temps_simule(live: LivePark, repo, time) -> None:
    advance(time, timedelta(seconds=30))
    await live.handle_report(topic(), payload(report_doc(seq=1)))
    ((_, received_at),) = repo.reports.values()
    assert received_at == T0 + WINDOW + timedelta(seconds=31)


async def test_ecart_mesure_reception_egal_a_la_coupure(live: LivePark, repo, time) -> None:
    """Critère d'acceptation : un rapport rejoué après une coupure de 2 h a 2 h d'écart."""
    await live.handle_report(topic(), payload(report_doc(seq=1)))
    # Le rapport 2 est produit en fin de fenêtre, au moment où le lien est coupé.
    advance(time, WINDOW)
    outage = timedelta(hours=2)
    advance(time, outage)
    # Rapports 2 à 25, tamponnés pendant la coupure, rejoués au retour dans l'ordre.
    for seq in range(2, 26):
        await live.handle_report(topic(), payload(report_doc(seq=seq)))
    r1, received_1 = repo.reports[("a1", T0)]
    r2, received_2 = repo.reports[("a1", T0 + WINDOW)]
    # La réception a lieu 1 s simulée après la fin de fenêtre (voir la fixture `live`).
    assert received_1 - r1.window_end == timedelta(seconds=1)
    assert received_2 - r2.window_end == outage + timedelta(seconds=1)
    assert len(repo.reports) == 25


async def test_rejeu_suspect_rejete(live: LivePark, repo) -> None:
    for seq in (1, 2, 3):
        await live.handle_report(topic(), payload(report_doc(seq=seq)))
    # seq 2 renvoyé avec une autre fenêtre, même boot_id : retour en arrière, pas un doublon.
    suspect = report_doc(seq=2, start=T0 + 10 * WINDOW)
    assert await live.handle_report(topic(), payload(suspect)) is False
    assert len(repo.reports) == 3


async def test_meme_fenetre_autre_rapport_rejete(live: LivePark, repo, caplog) -> None:
    """Clé d'idempotence déjà prise par un autre rapport (ex. temps simulé repris à zéro)."""
    await live.handle_report(topic(), payload(report_doc(seq=1)))
    other = report_doc(seq=1, boot=uuid.uuid4())
    assert await live.handle_report(topic(), payload(other)) is False
    assert "déjà en base avec seq 1" in caplog.text
    assert len(repo.reports) == 1


async def test_doublon_compte_comme_signe_de_vie(live: LivePark, time) -> None:
    live.handle_presence(topic(kind="presence"), b'{"online": true}')
    await live.handle_report(topic(), payload(report_doc(seq=1)))
    advance(time, timedelta(minutes=10))
    await live.handle_report(topic(), payload(report_doc(seq=1)))
    advance(time, timedelta(minutes=10))
    live.check_timeouts()
    assert live.tanks["a1"].presence.online is True


async def test_trou_signale_puis_comble(live: LivePark, repo, caplog) -> None:
    await live.handle_report(topic(), payload(report_doc(seq=1)))
    await live.handle_report(topic(), payload(report_doc(seq=4)))
    assert "seq 2 à 3 manquants" in caplog.text
    assert await live.handle_report(topic(), payload(report_doc(seq=2))) is True
    assert len(repo.reports) == 3


async def test_rapport_ancien_historise_sans_remplacer_le_dernier(live: LivePark) -> None:
    await live.handle_report(topic(), payload(report_doc(seq=1)))
    await live.handle_report(topic(), payload(report_doc(seq=3)))
    client = live.connect()
    client.queue.get_nowait()  # snapshot
    await live.handle_report(topic(), payload(report_doc(seq=2)))
    assert client.queue.empty()
    assert live.tanks["a1"].report["identity"]["seq"] == 3


async def test_rapport_invalide_ou_erreur_de_base(live: LivePark, repo) -> None:
    assert await live.handle_report(topic(), b"{}") is False
    repo.fail = True
    assert await live.handle_report(topic(), payload(report_doc(seq=1))) is False


async def test_bassin_inconnu_historise_non_diffuse(live: LivePark, repo) -> None:
    client = live.connect()
    client.queue.get_nowait()
    assert await live.handle_report(topic("z9"), payload(report_doc(tank="z9"))) is True
    assert len(repo.reports) == 1
    assert client.queue.empty()


async def test_diffusion_rapport_et_presence(live: LivePark) -> None:
    client = live.connect()
    snapshot = client.queue.get_nowait()
    assert snapshot["type"] == "snapshot"
    assert snapshot["site"] == "parc-nice"
    assert [t["id"] for t in snapshot["tanks"]] == ["a1", "a2", "b1", "b2", "c1", "c2"]
    assert snapshot["tanks"][0] == {
        "id": "a1",
        "label": "Récif 1",
        "profile": "A",
        "presence": None,
        "received_at": None,
        "report": None,
    }

    live.handle_presence(topic(kind="presence"), b'{"online": true}')
    await live.handle_report(topic(), payload(report_doc(seq=1)))
    presence = client.queue.get_nowait()
    report = client.queue.get_nowait()
    assert presence == {
        "type": "presence",
        "tank": "a1",
        "online": True,
        "since": "2026-12-01T13:05:01.000Z",
        "reason": "online",
    }
    assert report == {
        "type": "report",
        "tank": "a1",
        "received_at": "2026-12-01T13:05:01.000Z",
        "report": report_doc(seq=1),
    }
    assert client.queue.empty()


async def test_last_will_puis_retour(live: LivePark) -> None:
    live.handle_presence(topic(kind="presence"), b'{"online": true}')
    client = live.connect()
    client.queue.get_nowait()
    live.handle_presence(topic(kind="presence"), b'{"online": false}')
    live.handle_presence(topic(kind="presence"), b'{"online": false}')  # retained, rejoué
    live.handle_presence(topic(kind="presence"), b'{"online": true}')
    got = [client.queue.get_nowait() for _ in range(client.queue.qsize())]
    got = [m for m in got if m["type"] == "presence"]
    assert [(m["online"], m["reason"]) for m in got] == [(False, "last_will"), (True, "online")]


async def test_hors_ligne_apres_trois_periodes_sans_rapport(live: LivePark, time) -> None:
    live.handle_presence(topic(kind="presence"), b'{"online": true}')
    await live.handle_report(topic(), payload(report_doc(seq=1)))
    advance(time, timedelta(minutes=14, seconds=59))
    live.check_timeouts()
    assert live.tanks["a1"].presence.online is True
    advance(time, timedelta(seconds=1))
    live.check_timeouts()
    presence = live.tanks["a1"].presence
    assert (presence.online, presence.reason) == (False, "timeout")
    # Les rapports reprennent : de nouveau en ligne.
    await live.handle_report(topic(), payload(report_doc(seq=2)))
    presence = live.tanks["a1"].presence
    assert (presence.online, presence.reason) == (True, "online")


async def test_sans_horloge_temps_reel(repo, validator, time) -> None:
    park = LivePark(load_park(TANKS), repo, validator, real_time=time)
    assert park.sim_now() == datetime.fromtimestamp(time.now, UTC)


async def test_etat_relu_au_demarrage(live: LivePark, repo, validator, time) -> None:
    for seq in (1, 2):
        await live.handle_report(topic(), payload(report_doc(seq=seq)))
    restarted = LivePark(load_park(TANKS), repo, validator, real_time=time)
    await restarted.restore()
    a1 = restarted.snapshot()["tanks"][0]
    assert a1["report"]["identity"]["seq"] == 2
    assert a1["presence"] is None
    # La séquence reprend où elle en était : seq 2 rejoué est un doublon, seq 1 nouveau aussi.
    assert await restarted.handle_report(topic(), payload(report_doc(seq=2))) is False
    other_boot = report_doc(seq=3, boot=uuid.uuid4())
    assert await restarted.handle_report(topic(), payload(other_boot)) is True
    assert BOOT in restarted.sequences._tanks["a1"].boots


async def test_aiguillage_par_topic(live: LivePark, repo, time) -> None:
    await dispatch(live, aiomqtt.Topic(topic()), payload(report_doc(seq=1)))
    await dispatch(live, aiomqtt.Topic(topic("a2", "presence")), b'{"online": false}')
    sim = T0 + timedelta(days=1)
    await dispatch(live, aiomqtt.Topic("orca/sim/clock"), clock_payload(time, sim))
    assert len(repo.reports) == 1
    assert live.tanks["a2"].presence.reason == "last_will"
    assert live.sim_now() == sim
