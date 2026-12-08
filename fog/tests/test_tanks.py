from pathlib import Path

from orca_fog.tanks import load_park

ROOT = Path(__file__).resolve().parents[2]


def test_lit_la_configuration_du_depot() -> None:
    park = load_park(ROOT / "config" / "tanks.yaml")
    assert park.site == "parc-nice"
    assert [t.id for t in park.tanks] == ["a1", "a2", "b1", "b2", "c1", "c2"]
    assert park.tanks[0].profile == "A"
    assert park.tanks[0].label == "Récif 1"
