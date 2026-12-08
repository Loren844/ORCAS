import random
import statistics

import pytest
from orca_model.tank import PROFILES, Actuators, TankParams, initial_state

from orca_simulator.modbus_map import (
    RAW_MAX,
    SENTINEL,
    InputRegister,
    decode_temperature_s01,
    decode_temperature_s02,
    encode_temperature_s01,
    encode_temperature_s02,
)
from orca_simulator.sensors import SENSORS, Reading, SensorBank, true_reading

PARAMS = TankParams()
STATE = initial_state(PROFILES["A"], PARAMS)
READING = true_reading(PARAMS, STATE, Actuators(aerator=True, pump=True))
SPECS = {spec.id: spec for spec in SENSORS}


def test_un_capteur_par_input_register_de_la_carte():
    assert sorted(spec.register for spec in SENSORS) == list(InputRegister)


def test_s02_en_dixiemes_de_degre_fahrenheit():
    assert encode_temperature_s02(25.0) == 770
    assert decode_temperature_s02(encode_temperature_s02(26.3)) == pytest.approx(26.3, abs=0.06)


def test_s01_en_centiemes_de_degre():
    assert encode_temperature_s01(24.567) == 2457
    assert decode_temperature_s01(2457) == 24.57


def test_hors_plage_ecrete_sans_jamais_produire_la_sentinelle():
    assert encode_temperature_s01(-3.0) == 0
    assert encode_temperature_s01(1000.0) == RAW_MAX != SENTINEL


@pytest.mark.parametrize(
    ("sensor_id", "sigma"),
    [("S01", 0.1), ("S03", 0.05), ("S04", 0.2), ("S06", 0.005 * 35)],
)
def test_bruit_a_la_moitie_de_la_precision_constructeur(sensor_id, sigma):
    rng = random.Random(1)
    spec = SPECS[sensor_id]
    samples = [spec.sample(READING, rng) for _ in range(4000)]
    assert statistics.fmean(samples) == pytest.approx(spec.measure(READING), abs=sigma / 10)
    assert statistics.stdev(samples) == pytest.approx(sigma, rel=0.1)


def test_valeur_bruitee_reste_dans_la_plage_du_capteur():
    rng = random.Random(1)
    zero = Reading(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    for spec in SENSORS:
        assert all(spec.low <= spec.sample(zero, rng) for _ in range(200))


def test_chaque_capteur_garde_sa_mesure_jusqu_a_sa_periode():
    bank = SensorBank(random.Random(1))
    first = bank.update(READING, 0.0)
    later = bank.update(READING, 120.0)
    assert later[InputRegister.S08_NH3] == first[InputRegister.S08_NH3]
    assert later[InputRegister.S06_SALINITY] == first[InputRegister.S06_SALINITY]
    assert later[InputRegister.S01_TEMPERATURE_1] != first[InputRegister.S01_TEMPERATURE_1]
    nh3 = bank.values["S08"]
    bank.update(READING, 6 * 3600.0 - 1)
    assert bank.values["S08"] == nh3
    bank.update(READING, 6 * 3600.0)
    assert bank.values["S08"] != nh3


def test_les_deux_sondes_redondantes_ont_des_bruits_independants():
    bank = SensorBank(random.Random(1))
    raw = bank.update(READING, 0.0)
    s01 = decode_temperature_s01(raw[InputRegister.S01_TEMPERATURE_1])
    s02 = decode_temperature_s02(raw[InputRegister.S02_TEMPERATURE_2])
    assert s01 != pytest.approx(s02, abs=1e-3)
    assert s01 == pytest.approx(s02, abs=1.0)
