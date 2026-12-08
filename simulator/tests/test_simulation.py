import asyncio
import socket
from pathlib import Path

import pytest
from pymodbus.client import AsyncModbusTcpClient

from orca_simulator.clock import SimClock
from orca_simulator.config import load
from orca_simulator.modbus_map import UNIT_ID, Coil, InputRegister
from orca_simulator.server import create_server
from orca_simulator.simulation import Simulation, build_tank

PARK = load(Path(__file__).parent / "data" / "tanks.yaml")
T0 = 1_764_576_000.0  # 2025-12-01T08:00:00Z
HOUR = 3600.0


def make_simulation(factor=600.0, seed="test"):
    clock = SimClock(real_epoch=0.0, sim_epoch=T0, factor=factor)
    tanks = [build_tank(config, seed, T0) for config in PARK.tanks]
    return Simulation(tanks, clock, real_now=0.0)


def advance(simulation, sim_hours, sim_step_s=60.0):
    """Fait avancer l'horloge sans attendre : temps réel fictif."""
    real = (simulation.sim_now_s - T0) / simulation.clock.factor
    for _ in range(int(sim_hours * HOUR / sim_step_s)):
        real += sim_step_s / simulation.clock.factor
        simulation.tick(real_now=real)


def by_id(simulation):
    return {tank.id: tank for tank in simulation.tanks}


def test_un_bassin_par_entree_de_la_configuration():
    assert [t.id for t in make_simulation().tanks] == ["a1", "a2", "b1", "b2", "c1", "c2"]


def test_parametres_reproductibles_et_differents_d_un_bassin_a_l_autre():
    first, again = by_id(make_simulation()), by_id(make_simulation())
    assert first["a1"].params == again["a1"].params
    assert first["a1"].params != first["a2"].params
    assert by_id(make_simulation(seed="autre"))["a1"].params != first["a1"].params


def test_le_pas_simule_suit_l_horloge():
    simulation = make_simulation(factor=600.0)
    simulation.tick(real_now=1.0)
    assert simulation.sim_now_s == T0 + 600.0
    simulation.tick(real_now=1.0)
    assert simulation.sim_now_s == T0 + 600.0


def test_pas_reel_invalide():
    with pytest.raises(ValueError):
        Simulation([], SimClock(0.0, 0.0, 1.0), step_s=0.0)


def test_les_six_bassins_evoluent_de_facon_plausible_sur_24_h():
    simulation = make_simulation()
    initial = {t.id: t.state for t in simulation.tanks}
    advance(simulation, sim_hours=24, sim_step_s=300.0)
    for tank in simulation.tanks:
        start, end = initial[tank.id], tank.state
        # Sans régulation, l'eau tend vers le local (22 °C) sans le dépasser.
        assert min(start.temperature_c, 22.0) - 0.01 <= end.temperature_c
        assert end.temperature_c <= max(start.temperature_c, 22.0) + 0.01
        assert abs(end.temperature_c - 22.0) < abs(start.temperature_c - 22.0)
        # Pompe et aérateur en marche : O₂ et ammoniaque restent près de l'équilibre.
        assert 5.5 < end.o2_mg_l < 10.0
        assert end.nh3_mg_l == pytest.approx(start.nh3_mg_l, rel=0.05)
        # Éclairage éteint : le pH baisse lentement.
        assert start.ph - 0.4 < end.ph < start.ph
        assert end.salinity_ppt == pytest.approx(start.salinity_ppt, rel=0.01)


def free_ports(count):
    sockets = [socket.socket() for _ in range(count)]
    try:
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return [sock.getsockname()[1] for sock in sockets]
    finally:
        for sock in sockets:
            sock.close()


def test_critere_d_acceptation_couper_l_aerateur_fait_baisser_l_o2():
    """Les 6 bassins répondent en Modbus ; couper l'aérateur de a1 fait baisser son O₂."""

    async def scenario() -> None:
        simulation = make_simulation()
        tanks = by_id(simulation)
        ports = dict(zip(tanks, free_ports(len(tanks)), strict=True))
        servers = [create_server(t.registers, "127.0.0.1", ports[t.id]) for t in tanks.values()]
        tasks = [asyncio.create_task(s.serve_forever()) for s in servers]
        clients = {
            tank_id: AsyncModbusTcpClient("127.0.0.1", port=p) for tank_id, p in ports.items()
        }

        async def o2(tank_id: str) -> float:
            response = await clients[tank_id].read_input_registers(
                InputRegister.S04_O2_1, count=2, device_id=UNIT_ID
            )
            assert not response.isError()
            return sum(response.registers) / 200

        try:
            for client in clients.values():
                for _ in range(50):
                    if await client.connect():
                        break
                    await asyncio.sleep(0.05)
            for tank_id, client in clients.items():
                response = await client.read_input_registers(0, count=10, device_id=UNIT_ID)
                assert not response.isError(), tank_id
                assert 0xFFFF not in response.registers

            before = {tank_id: await o2(tank_id) for tank_id in tanks}
            await clients["a1"].write_coil(Coil.A03_AERATOR, False, device_id=UNIT_ID)
            advance(simulation, sim_hours=3)
            after = {tank_id: await o2(tank_id) for tank_id in tanks}

            assert after["a1"] < before["a1"] - 0.6
            assert after["a2"] == pytest.approx(before["a2"], abs=0.6)
        finally:
            for client in clients.values():
                client.close()
            for server in servers:
                await server.shutdown()
            for task in tasks:
                task.cancel()

    asyncio.run(scenario())
