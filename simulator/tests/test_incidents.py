"""Incidents : défauts de capteurs et d'actionneurs, perturbations, nourrissage, mesure S08 à la
demande, horloge par bassin, et API HTTP qui les pose et les retire."""

import asyncio
import json
import random
import socket

import pytest
from fastapi.testclient import TestClient
from orca_model.tank import PROFILES, TankParams, initial_state
from pymodbus.client import AsyncModbusTcpClient

from orca_simulator.api import ChaosController, create_api
from orca_simulator.clock import CLOCK_TOPIC, ClockFault, SimClock, clock_messages
from orca_simulator.modbus_map import SENTINEL, UNIT_ID, Coil, InputRegister
from orca_simulator.network import NetworkError
from orca_simulator.server import create_server
from orca_simulator.tank import SimulatedTank
from test_simulation import T0, make_simulation

PARAMS = TankParams()
MIN = 60.0


def make_tank():
    state = initial_state(PROFILES["A"], PARAMS, room_c=22.0)
    return SimulatedTank("a1", PARAMS, state, random.Random(1), sim_now_s=0.0)


def run(tank, minutes, start_s=None):
    now = tank.sim_now_s if start_s is None else start_s
    for _ in range(int(minutes)):
        now += MIN
        tank.tick(now, MIN)
    return now


def raw(tank, register):
    return tank.registers.get_input(register)


# -- Défauts de capteurs ----------------------------------------------------------------------


def test_derive_biais_croissant_puis_retrait():
    tank = make_tank()
    tank.set_sensor_fault("S04", "drift", rate_per_h=-1.0)
    run(tank, 120)
    s04, s05 = raw(tank, InputRegister.S04_O2_1), raw(tank, InputRegister.S05_O2_2)
    assert s05 - s04 == pytest.approx(200, abs=80)  # 2 mg/L d'écart après 2 h, au bruit près
    tank.clear_sensor_fault("S04")
    run(tank, 1)
    assert abs(raw(tank, InputRegister.S04_O2_1) - raw(tank, InputRegister.S05_O2_2)) < 100


def test_sonde_figee():
    tank = make_tank()
    tank.perturb("temperature_c", set_to=26.0)
    tank.set_sensor_fault("S01", "stuck")
    frozen = raw(tank, InputRegister.S01_TEMPERATURE_1)
    tank.perturb("temperature_c", set_to=28.0)
    run(tank, 10)
    assert raw(tank, InputRegister.S01_TEMPERATURE_1) == frozen
    tank.clear_sensor_fault("S01")
    run(tank, 1)
    assert raw(tank, InputRegister.S01_TEMPERATURE_1) > frozen + 100


def test_sentinelle():
    tank = make_tank()
    tank.set_sensor_fault("S03", "sentinel")
    run(tank, 2)
    assert raw(tank, InputRegister.S03_PH) == SENTINEL
    tank.clear_sensor_fault("S03")
    run(tank, 1)
    assert raw(tank, InputRegister.S03_PH) != SENTINEL


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_sonde_muette_repond_par_une_exception_modbus():
    async def scenario() -> None:
        tank = make_tank()
        tank.set_sensor_fault("S03", "mute")
        port = free_port()
        server = create_server(tank.registers, "127.0.0.1", port)
        task = asyncio.create_task(server.serve_forever())
        client = AsyncModbusTcpClient("127.0.0.1", port=port)
        try:
            for _ in range(50):
                if await client.connect():
                    break
                await asyncio.sleep(0.05)
            ph = await client.read_input_registers(InputRegister.S03_PH, count=1, device_id=UNIT_ID)
            assert ph.isError()
            assert ph.exception_code == 0x0B
            o2 = await client.read_input_registers(
                InputRegister.S04_O2_1, count=1, device_id=UNIT_ID
            )
            assert not o2.isError()
            tank.clear_sensor_fault("S03")
            ph = await client.read_input_registers(InputRegister.S03_PH, count=1, device_id=UNIT_ID)
            assert not ph.isError()
        finally:
            client.close()
            await server.shutdown()
            task.cancel()

    asyncio.run(scenario())


# -- Pannes d'actionneurs ---------------------------------------------------------------------


def test_chauffage_hs_commande_on_sans_conso_ni_chaleur():
    tank = make_tank()
    tank.set_actuator_fault("A01", "broken")
    tank.registers.set_coil(Coil.A01_HEATER, True)
    before = tank.state.temperature_c
    run(tank, 60)
    assert tank.registers.get_coil(Coil.A01_HEATER) is True
    assert tank.state.temperature_c < before  # le local à 22 °C refroidit l'eau
    # Consommation : pompe et aérateur seulement (120 W), pas les 2 000 W du chauffage.
    assert raw(tank, InputRegister.S18_POWER) < 200
    tank.clear_actuator_fault("A01")
    run(tank, 1)
    assert raw(tank, InputRegister.S18_POWER) > 1900


def test_pompe_desamorcee_debit_nul_et_retour():
    tank = make_tank()
    tank.set_actuator_fault("A04", "unprimed")
    run(tank, 1)
    assert raw(tank, InputRegister.S13_FLOW) == 0
    assert raw(tank, InputRegister.S18_POWER) > 100  # la pompe tourne toujours
    tank.clear_actuator_fault("A04")
    run(tank, 1)
    assert raw(tank, InputRegister.S13_FLOW) > 400


def test_seule_la_pompe_se_desamorce():
    with pytest.raises(ValueError):
        make_tank().set_actuator_fault("A01", "unprimed")


def test_injecteur_hs_ne_dose_pas():
    tank = make_tank()
    tank.set_actuator_fault("A05", "broken")
    reagent = tank.state.reagent_pct
    tank.registers.set_coil(Coil.A05_PH_INJECTOR, True)
    run(tank, 1)
    assert tank.state.reagent_pct == reagent
    assert tank.registers.get_coil(Coil.A05_PH_INJECTOR) is False


# -- Perturbations, nourrissage, S08 ----------------------------------------------------------


def test_perturbation_fixer_et_decaler_bornee():
    tank = make_tank()
    assert tank.perturb("room_c", offset=8.0) == pytest.approx(30.0)
    assert tank.perturb("reagent_pct", set_to=15.0) == 15.0
    assert tank.perturb("ph", offset=100.0) == 14.0


def test_s08_mesure_a_la_demande():
    tank = make_tank()
    now = run(tank, 1)
    tank.perturb("nh3_mg_l", set_to=0.04)
    run(tank, 10, now)
    assert raw(tank, InputRegister.S08_NH3) < 20  # S08 ne mesure que toutes les 6 h
    tank.registers.set_coil(Coil.S08_TRIGGER, True)
    run(tank, 1)
    assert raw(tank, InputRegister.S08_NH3) == pytest.approx(40, abs=5)
    assert tank.registers.get_coil(Coil.S08_TRIGGER) is False


def test_pic_d_ammoniaque_vu_par_la_mesure_declenchee():
    tank = make_tank()
    base = tank.state.nh3_mg_l
    tank.feed()
    run(tank, 150)  # 2 h 30 après le repas
    tank.registers.set_coil(Coil.S08_TRIGGER, True)
    run(tank, 1)
    assert raw(tank, InputRegister.S08_NH3) / 1000 > base + 0.02


# -- Horloge par bassin -----------------------------------------------------------------------


def test_horloge_par_bassin_decalee_ou_muette():
    clock = SimClock(10.0, 20.0, 60)
    faults = {"a2": ClockFault("offset", 3600.0), "b1": ClockFault("silent")}
    messages = dict(clock_messages(clock, ["a1", "a2", "b1"], faults))
    assert json.loads(messages[CLOCK_TOPIC])["sim_epoch"] == 20.0
    assert json.loads(messages[f"{CLOCK_TOPIC}/a1"])["sim_epoch"] == 20.0
    assert json.loads(messages[f"{CLOCK_TOPIC}/a2"])["sim_epoch"] == 3620.0
    assert messages[f"{CLOCK_TOPIC}/b1"] == ""  # efface le message retained


# -- API HTTP ---------------------------------------------------------------------------------


class FakeNetwork:
    def __init__(self) -> None:
        self.calls: list[tuple[str, bool]] = []
        self.fail = False

    def set_connected(self, tank: str, connected: bool) -> None:
        if self.fail:
            raise NetworkError("démon Docker injoignable")
        self.calls.append((tank, connected))


class FakePublisher:
    def __init__(self) -> None:
        self.faults: dict[str, ClockFault] = {}
        self.published: list[SimClock] = []

    def publish(self, clock: SimClock) -> None:
        self.published.append(clock)


@pytest.fixture
def api():
    network = FakeNetwork()
    publisher = FakePublisher()
    simulation = make_simulation(factor=60.0)
    # Horloge réelle : l'API lit l'heure système (journal, changement de facteur).
    simulation.clock = SimClock.start(60.0, T0)
    simulation.sim_now_s = T0
    chaos = ChaosController(simulation, network, publisher)  # type: ignore[arg-type]
    client = TestClient(create_api(chaos))
    client.network = network  # type: ignore[attr-defined]
    client.publisher = publisher  # type: ignore[attr-defined]
    client.chaos = chaos  # type: ignore[attr-defined]
    return client


def actions(api) -> list[str]:
    return [i["action"] for i in api.get("/injections").json()]


@pytest.mark.parametrize(
    ("device", "body"),
    [
        ("S04", {"type": "drift", "rate": -0.5}),
        ("S01", {"type": "stuck"}),
        ("S03", {"type": "mute"}),
        ("S02", {"type": "sentinel"}),
        ("A01", {"type": "broken"}),
        ("A04", {"type": "unprimed"}),
        ("clock", {"type": "offset", "offset_s": 3600}),
        ("clock", {"type": "silent"}),
    ],
)
def test_chaque_defaut_se_pose_et_se_retire(api, device, body) -> None:
    response = api.post("/tanks/a1/faults", json={"device": device, **body})
    assert response.status_code == 200, response.text
    assert response.json()["faults"][device]["type"] == body["type"]
    response = api.delete(f"/tanks/a1/faults/{device}")
    assert response.status_code == 200
    assert device not in response.json()["faults"]
    assert actions(api) == ["fault", "fault_cleared"]


def test_defauts_invalides(api) -> None:
    assert api.post("/tanks/zz/faults", json={"device": "S01", "type": "stuck"}).status_code == 404
    assert api.post("/tanks/a1/faults", json={"device": "S99", "type": "stuck"}).status_code == 404
    assert api.post("/tanks/a1/faults", json={"device": "S01", "type": "broken"}).status_code == 422
    assert (
        api.post("/tanks/a1/faults", json={"device": "A01", "type": "unprimed"}).status_code == 422
    )
    assert api.delete("/tanks/a1/faults/S01").status_code == 404


def test_horloge_decalee_republiee(api) -> None:
    api.post("/tanks/a2/faults", json={"device": "clock", "type": "offset", "offset_s": 600})
    assert api.publisher.faults == {"a2": ClockFault("offset", 600.0)}
    assert len(api.publisher.published) == 1
    api.delete("/tanks/a2/faults/clock")
    assert api.publisher.faults == {}


def test_perturbation(api) -> None:
    response = api.post("/tanks/a1/perturb", json={"quantity": "room_c", "offset": 8})
    assert response.status_code == 200
    assert response.json()["state"]["room_c"] == pytest.approx(30.0)
    assert api.post("/tanks/a1/perturb", json={"quantity": "ph"}).status_code == 422
    body = {"quantity": "ph", "set": 7, "offset": 1}
    assert api.post("/tanks/a1/perturb", json=body).status_code == 422
    body = {"quantity": "pump_primed", "set": 0}
    assert api.post("/tanks/a1/perturb", json=body).status_code == 422
    [entry] = api.get("/injections").json()
    assert entry["detail"] == {"quantity": "room_c", "before": 22.0, "after": 30.0}
    assert entry["sim_time"].endswith("Z") and entry["real_time"].endswith("Z")


def test_coupure_reseau(api) -> None:
    response = api.post("/tanks/b1/network", json={"connected": False})
    assert response.json()["network_connected"] is False
    api.post("/tanks/b1/network", json={"connected": False})  # déjà coupé : sans effet
    api.post("/tanks/b1/network", json={"connected": True})
    assert api.network.calls == [("b1", False), ("b1", True)]
    assert actions(api) == ["network", "network"]


def test_coupure_reseau_sans_docker(api) -> None:
    api.network.fail = True
    assert api.post("/tanks/b1/network", json={"connected": False}).status_code == 503
    assert api.get("/tanks/b1").json()["network_connected"] is True


def test_nourrissage(api) -> None:
    response = api.post("/tanks/a1/feeding")
    assert response.json()["state"]["food_mg_l"] == pytest.approx(0.06)
    response = api.post("/tanks/a1/feeding", json={"amount_mg_l": 0.02})
    assert response.json()["state"]["food_mg_l"] == pytest.approx(0.08)


def test_facteur_de_temps(api) -> None:
    response = api.put("/clock", json={"factor": 600})
    assert response.json()["factor"] == 600
    assert api.chaos.simulation.clock.factor == 600
    assert api.publisher.published[-1].factor == 600
    assert api.put("/clock", json={"factor": 1000}).status_code == 422
    assert actions(api) == ["clock_factor"]


def test_etat_des_bassins(api) -> None:
    tanks = api.get("/tanks").json()
    assert [t["id"] for t in tanks] == ["a1", "a2", "b1", "b2", "c1", "c2"]
    assert tanks[0]["actuators"]["A03"] is True
    assert tanks[0]["network_connected"] is True
    assert api.get("/tanks/zz").status_code == 404
    assert "/tanks/{tank_id}/faults" in api.get("/openapi.json").json()["paths"]


def test_journal_en_temps_simule(api) -> None:
    api.post("/tanks/a1/feeding")
    [entry] = api.get("/injections").json()
    assert entry["tank"] == "a1"
    assert entry["sim_time"].startswith("2025-12-01T08:00")  # T0, pas l'heure réelle
