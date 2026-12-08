import json
import shutil
import socket
import subprocess
import time

import paho.mqtt.client as mqtt
import pytest

from orca_simulator.clock import CLOCK_TOPIC, ClockPublisher, SimClock, iso_utc


def test_le_temps_simule_avance_au_facteur():
    clock = SimClock(real_epoch=1000.0, sim_epoch=5000.0, factor=600)
    assert clock.sim_now(1000.0) == 5000.0
    assert clock.sim_now(1001.0) == 5600.0


def test_changer_de_facteur_garde_le_temps_simule_continu():
    clock = SimClock(real_epoch=1000.0, sim_epoch=5000.0, factor=600)
    faster = clock.with_factor(60, real_now=1002.0)
    assert faster.sim_now(1002.0) == clock.sim_now(1002.0)
    assert faster.sim_now(1003.0) == clock.sim_now(1002.0) + 60


def test_demarre_maintenant_par_defaut():
    clock = SimClock.start(factor=1, real_now=1234.0)
    assert clock.real_epoch == clock.sim_epoch == 1234.0


@pytest.mark.parametrize("factor", [0.5, 601, -1])
def test_facteur_hors_bornes_refuse(factor):
    with pytest.raises(ValueError):
        SimClock(0.0, 0.0, factor)


def test_charge_utile_du_contrat():
    payload = json.loads(SimClock(1.5, 2.5, 600).payload())
    assert payload == {"real_epoch": 1.5, "sim_epoch": 2.5, "factor": 600}


def test_iso_utc():
    assert iso_utc(0) == "1970-01-01T00:00:00Z"


@pytest.fixture
def broker():
    exe = shutil.which("mosquitto")
    if exe is None:
        pytest.skip("mosquitto absent")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen([exe, "-p", str(port)], stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    yield port
    proc.terminate()
    proc.wait()


def test_horloge_publiee_retained_sur_le_broker(broker):
    clock = SimClock(10.0, 20.0, 600)
    publisher = ClockPublisher("127.0.0.1", broker, clock)
    try:
        received = []
        time.sleep(0.5)  # le message retained est déjà sur le broker à l'abonnement
        sub = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        sub.on_message = lambda c, u, msg: received.append((msg.retain, msg.payload))
        sub.on_connect = lambda c, u, f, rc, p: c.subscribe(CLOCK_TOPIC, qos=1)
        sub.connect("127.0.0.1", broker)
        sub.loop_start()
        deadline = time.monotonic() + 5
        while not received and time.monotonic() < deadline:
            time.sleep(0.05)
        sub.loop_stop()
        sub.disconnect()
        assert received
        retain, payload = received[0]
        assert retain is True
        assert json.loads(payload) == {"real_epoch": 10.0, "sim_epoch": 20.0, "factor": 600}
    finally:
        publisher.close()
