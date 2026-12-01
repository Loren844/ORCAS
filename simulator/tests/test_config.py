from pathlib import Path

import pytest

from orca_simulator.config import ConfigError, load, parse

DATA = Path(__file__).parent / "data"


def minimal(**tank):
    return {"site": "parc-nice", "tanks": [{"id": "a1", "profile": "A", **tank}]}


def test_charge_les_six_bassins_du_poc_dans_l_ordre():
    park = load(DATA / "tanks.yaml")
    assert park.site == "parc-nice"
    assert [t.id for t in park.tanks] == ["a1", "a2", "b1", "b2", "c1", "c2"]
    assert [t.index for t in park.tanks] == list(range(6))
    assert [t.profile for t in park.tanks] == ["A", "A", "B", "B", "C", "C"]


def test_valeurs_communes_surchargees_par_bassin():
    park = load(DATA / "tanks.yaml")
    c1 = park.tank("c1")
    assert c1.volume_l == 2000
    assert c1.room_temp_c == 22.0
    assert c1.initial_temp_c == 16.0


def test_parametre_physique_fixe_par_la_configuration():
    park = parse(minimal(simulator={"tau_h": 8, "volume_l": 500}))
    assert park.tanks[0].overrides == {"tau_h": 8.0}
    assert park.tanks[0].volume_l == 500.0


@pytest.mark.parametrize(
    "data",
    [
        None,
        {"site": "Parc Nice", "tanks": [{"id": "a1", "profile": "A"}]},
        {"site": "p", "tanks": []},
        minimal(profile="Z"),
        minimal(id="A 1"),
        minimal(simulator={"inconnu": 1}),
        minimal(simulator={"tau_h": "vite"}),
        {"site": "p", "tanks": [{"id": "a1", "profile": "A"}, {"id": "a1", "profile": "B"}]},
    ],
)
def test_configuration_invalide_refusee(data):
    with pytest.raises(ConfigError):
        parse(data)


def test_bassin_inconnu():
    with pytest.raises(ConfigError):
        parse(minimal()).tank("z9")


def test_fichier_absent():
    with pytest.raises(ConfigError):
        load(DATA / "absent.yaml")
