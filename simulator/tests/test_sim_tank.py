import random

import pytest
from orca_model.tank import PROFILES, Actuators, TankParams, initial_state

from orca_simulator.modbus_map import Coil, InputRegister
from orca_simulator.tank import SimulatedTank

PARAMS = TankParams()


def make_tank(**kwargs):
    state = initial_state(PROFILES["A"], PARAMS, room_c=22.0)
    return SimulatedTank("a1", PARAMS, state, random.Random(1), **kwargs)


def run(tank, hours, dt_s=60.0, start_s=0.0):
    now = start_s
    for _ in range(int(hours * 3600 / dt_s)):
        now += dt_s
        tank.tick(now, dt_s)
    return now


def o2(tank):
    regs = tank.registers
    return (regs.get_input(InputRegister.S04_O2_1) + regs.get_input(InputRegister.S05_O2_2)) / 200


def test_coils_initialises_avec_les_actionneurs_par_defaut():
    tank = make_tank()
    assert tank.registers.get_coil(Coil.A03_AERATOR) is True
    assert tank.registers.get_coil(Coil.A04_PUMP) is True
    assert tank.registers.get_coil(Coil.A01_HEATER) is False


def test_registres_remplis_des_le_demarrage():
    tank = make_tank()
    assert tank.registers.get_input(InputRegister.S03_PH) == pytest.approx(820, abs=30)
    assert tank.registers.get_input(InputRegister.S13_FLOW) == pytest.approx(500, rel=0.1)
    assert tank.registers.get_input(InputRegister.S18_POWER) == pytest.approx(120, rel=0.1)


def test_les_coils_pilotent_le_modele():
    tank = make_tank()
    tank.registers.set_coil(Coil.A01_HEATER, True)
    tank.registers.set_coil(Coil.A06_LIGHT, True)
    tank.tick(60.0, 60.0)
    assert tank.actuators == Actuators(heater=True, aerator=True, pump=True, light=True)


def test_couper_l_aerateur_fait_baisser_l_o2_mesure():
    tank = make_tank()
    before = o2(tank)
    tank.registers.set_coil(Coil.A03_AERATOR, False)
    run(tank, hours=3)
    assert o2(tank) < before - 0.5


def test_arreter_la_pompe_annule_le_debit_et_baisse_la_consommation():
    tank = make_tank()
    tank.registers.set_coil(Coil.A04_PUMP, False)
    run(tank, hours=0.1)
    assert tank.registers.get_input(InputRegister.S13_FLOW) == 0
    assert tank.registers.get_input(InputRegister.S18_POWER) == pytest.approx(40, rel=0.1)


def test_le_coil_a05_est_une_impulsion_qui_injecte_une_dose():
    tank = make_tank()
    reagent = tank.state.reagent_pct
    tank.registers.set_coil(Coil.A05_PH_INJECTOR, True)
    tank.tick(60.0, 60.0)
    assert tank.registers.get_coil(Coil.A05_PH_INJECTOR) is False
    assert tank.state.reagent_pct == reagent - PARAMS.reagent_per_dose_pct
    tank.tick(120.0, 60.0)
    assert tank.state.reagent_pct == reagent - PARAMS.reagent_per_dose_pct


def test_le_chauffage_fait_monter_les_deux_sondes_de_temperature():
    tank = make_tank()
    tank.registers.set_coil(Coil.A01_HEATER, True)
    start = tank.state.temperature_c
    run(tank, hours=2)
    assert tank.state.temperature_c > start + 0.5
    s01 = tank.registers.get_input(InputRegister.S01_TEMPERATURE_1) / 100
    s02 = (tank.registers.get_input(InputRegister.S02_TEMPERATURE_2) / 10 - 32) * 5 / 9
    assert s01 == pytest.approx(tank.state.temperature_c, abs=0.5)
    assert s02 == pytest.approx(tank.state.temperature_c, abs=0.5)
