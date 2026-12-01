import math

import pytest

from orca_model.thermal import equilibrium_c, heat_capacity_j_per_k, step

C = heat_capacity_j_per_k(1000.0)
TAU = 12 * 3600.0


def test_capacite_thermique_d_un_metre_cube_d_eau():
    assert pytest.approx(4.186e6) == C


def test_sans_puissance_l_equilibre_est_la_temperature_du_local():
    assert equilibrium_c(20.0, 0.0, TAU, C) == 20.0


def test_la_puissance_decale_l_equilibre_de_p_tau_sur_c():
    assert equilibrium_c(20.0, 1000.0, TAU, C) == pytest.approx(20.0 + 1000.0 * TAU / C)
    assert equilibrium_c(20.0, -1000.0, TAU, C) == pytest.approx(20.0 - 1000.0 * TAU / C)


def test_pas_nul_ne_change_rien():
    assert step(25.0, 20.0, 1000.0, TAU, C, 0.0) == 25.0


def test_a_l_equilibre_la_temperature_ne_bouge_pas():
    assert step(20.0, 20.0, 0.0, TAU, C, 3600.0) == pytest.approx(20.0)


def test_sans_puissance_l_eau_relaxe_vers_le_local():
    assert 20.0 < step(26.0, 20.0, 0.0, TAU, C, 600.0) < 26.0
    assert 14.0 < step(14.0, 20.0, 0.0, TAU, C, 600.0) < 20.0


def test_apres_une_constante_de_temps_il_reste_un_sur_e_de_l_ecart():
    assert step(26.0, 20.0, 0.0, TAU, C, TAU) - 20.0 == pytest.approx(6.0 / math.e)


def test_chauffage_et_froid_font_monter_et_descendre():
    assert step(24.0, 20.0, 1000.0, TAU, C, 600.0) > 24.0
    assert step(24.0, 20.0, -1000.0, TAU, C, 600.0) < step(24.0, 20.0, 0.0, TAU, C, 600.0)


def test_pente_initiale_conforme_a_l_equation_differentielle():
    t0, dt = 24.0, 1.0
    slope = (step(t0, 20.0, 1000.0, TAU, C, dt) - t0) / dt
    assert slope == pytest.approx((20.0 - t0) / TAU + 1000.0 / C, rel=1e-4)


def test_un_grand_pas_equivaut_a_plusieurs_petits():
    small = 24.0
    for _ in range(60):
        small = step(small, 20.0, 1000.0, TAU, C, 60.0)
    assert step(24.0, 20.0, 1000.0, TAU, C, 3600.0) == pytest.approx(small)


def test_un_pas_tres_long_reste_stable_et_converge():
    assert step(24.0, 20.0, 1000.0, TAU, C, 1e9) == pytest.approx(
        equilibrium_c(20.0, 1000.0, TAU, C)
    )


def test_entrees_invalides_refusees():
    with pytest.raises(ValueError):
        step(24.0, 20.0, 0.0, TAU, C, -1.0)
    with pytest.raises(ValueError):
        step(24.0, 20.0, 0.0, 0.0, C, 1.0)
