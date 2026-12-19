import random
from dataclasses import replace

import pytest

from orca_model.oxygen import o2_saturation_mg_l
from orca_model.tank import (
    DEFAULT_ACTUATORS,
    PROFILES,
    Actuators,
    TankParams,
    dose_ph,
    feed,
    flow_l_min,
    initial_state,
    nh3_equilibrium_mg_l,
    o2_equilibrium_mg_l,
    power_w,
    relax,
    sample_params,
    step,
)

HOUR = 3600.0
PARAMS = TankParams()
REEF = PROFILES["A"]


def reef(**changes):
    return replace(initial_state(REEF, PARAMS, room_c=22.0), **changes)


def run(state, actuators, hours, dt_s=60.0, params=PARAMS):
    for _ in range(int(hours * HOUR / dt_s)):
        state = step(params, state, actuators, dt_s)
    return state


# --- Intégration --------------------------------------------------------------------------


def test_relax_converge_vers_source_sur_taux():
    assert relax(0.0, 2.0, 0.5, 1e6) == pytest.approx(4.0)
    assert relax(1.0, 0.1, 0.0, 10.0) == pytest.approx(2.0)


def test_un_grand_pas_equivaut_a_plusieurs_petits():
    actuators = Actuators(aerator=True, pump=True, light=True)
    big = step(PARAMS, reef(), actuators, 600.0)
    small = run(reef(), actuators, hours=600 / HOUR, dt_s=6.0)
    assert big.o2_mg_l == pytest.approx(small.o2_mg_l, rel=1e-3)
    assert big.nh3_mg_l == pytest.approx(small.nh3_mg_l, rel=1e-6)
    assert big.ph == pytest.approx(small.ph, abs=1e-9)


def test_pas_negatif_refuse():
    with pytest.raises(ValueError):
        step(PARAMS, reef(), DEFAULT_ACTUATORS, -1.0)


# --- Oxygène -------------------------------------------------------------------------------


def test_solubilite_de_l_oxygene():
    assert o2_saturation_mg_l(0.0) == pytest.approx(14.65, abs=0.01)
    assert o2_saturation_mg_l(26.0) == pytest.approx(8.1, abs=0.1)
    assert o2_saturation_mg_l(16.0) > o2_saturation_mg_l(26.0)
    assert o2_saturation_mg_l(26.0, 35.0) == pytest.approx(
        0.81 * o2_saturation_mg_l(26.0), rel=0.01
    )


@pytest.mark.parametrize("profile_id", ["A", "B", "C"])
def test_etat_initial_a_l_equilibre_et_proche_des_cibles(profile_id):
    profile = PROFILES[profile_id]
    state = initial_state(profile, PARAMS, room_c=profile.temperature_c)
    later = run(state, DEFAULT_ACTUATORS, hours=6)
    assert later.o2_mg_l == pytest.approx(state.o2_mg_l, abs=0.01)
    assert later.nh3_mg_l == pytest.approx(state.nh3_mg_l, abs=1e-6)
    assert later.temperature_c == pytest.approx(profile.temperature_c)


def test_couper_l_aerateur_fait_baisser_l_o2():
    state = reef()
    without = run(state, Actuators(pump=True), hours=2)
    assert without.o2_mg_l < state.o2_mg_l - 0.5
    assert run(without, DEFAULT_ACTUATORS, hours=1).o2_mg_l > without.o2_mg_l + 0.5


def test_sans_circulation_ni_aeration_l_o2_s_effondre():
    assert run(reef(), Actuators(), hours=24).o2_mg_l < 2.0


def test_la_lumiere_augmente_l_o2_par_photosynthese():
    lit = Actuators(pump=True, light=True)
    dark = Actuators(pump=True)
    assert o2_equilibrium_mg_l(PARAMS, reef(), lit) > o2_equilibrium_mg_l(PARAMS, reef(), dark)


def test_une_pompe_desamorcee_ne_brasse_plus():
    primed = run(reef(), Actuators(pump=True), hours=3)
    unprimed = run(reef(pump_primed=False), Actuators(pump=True), hours=3)
    assert unprimed.o2_mg_l < primed.o2_mg_l


def test_l_o2_ne_devient_jamais_negatif():
    params = replace(PARAMS, o2_respiration_mg_l_h=50.0)
    assert run(reef(), Actuators(), hours=5, params=params).o2_mg_l == 0.0


# --- Température ---------------------------------------------------------------------------


def test_chauffage_et_groupe_froid():
    state = reef(temperature_c=24.0)
    assert run(state, Actuators(heater=True), hours=1).temperature_c > 24.0
    assert run(state, Actuators(chiller=True), hours=1).temperature_c < 23.5


# --- pH et réactif -------------------------------------------------------------------------


def test_le_ph_baisse_la_nuit_et_remonte_le_jour():
    state = reef()
    assert run(state, Actuators(pump=True), hours=6).ph < state.ph
    assert run(state, Actuators(pump=True, light=True), hours=6).ph > state.ph


def test_une_dose_consomme_du_reactif_et_se_melange_progressivement():
    state = dose_ph(PARAMS, reef())
    assert state.reagent_pct == pytest.approx(80.0 - PARAMS.reagent_per_dose_pct)
    assert state.ph_unmixed == pytest.approx(PARAMS.ph_dose)
    after_5_min = step(PARAMS, state, DEFAULT_ACTUATORS, 300.0)
    after_2_h = run(state, DEFAULT_ACTUATORS, hours=2)
    drift = PARAMS.ph_drift_per_h * 2
    assert 0 < after_5_min.ph - REEF.ph < PARAMS.ph_dose / 2
    assert after_2_h.ph - REEF.ph == pytest.approx(PARAMS.ph_dose + drift, abs=1e-3)


def test_sans_reactif_l_injection_est_sans_effet():
    empty = reef(reagent_pct=0.2)
    assert dose_ph(PARAMS, empty) == empty


# --- Ammoniaque et salinité ----------------------------------------------------------------


def test_l_ammoniaque_monte_quand_la_pompe_s_arrete():
    state = reef()
    assert state.nh3_mg_l == pytest.approx(nh3_equilibrium_mg_l(PARAMS))
    stopped = run(state, Actuators(aerator=True), hours=6)
    assert stopped.nh3_mg_l == pytest.approx(state.nh3_mg_l + 6 * PARAMS.nh3_production_mg_l_h)
    assert run(stopped, DEFAULT_ACTUATORS, hours=24).nh3_mg_l == pytest.approx(
        state.nh3_mg_l, rel=0.01
    )


def test_la_salinite_monte_lentement_par_evaporation():
    later = run(reef(), DEFAULT_ACTUATORS, hours=24, dt_s=600.0)
    assert later.salinity_ppt == pytest.approx(35.0 * (1 + PARAMS.evaporation_per_day), rel=1e-3)


# --- Débit et consommation -----------------------------------------------------------------


def test_debit_nominal_seulement_si_la_pompe_tourne_amorcee():
    assert flow_l_min(PARAMS, reef(), Actuators(pump=True)) == PARAMS.pump_flow_l_min
    assert flow_l_min(PARAMS, reef(), Actuators()) == 0.0
    assert flow_l_min(PARAMS, reef(pump_primed=False), Actuators(pump=True)) == 0.0


def test_consommation_somme_des_actionneurs_en_marche():
    assert power_w(PARAMS, Actuators()) == 0.0
    assert power_w(PARAMS, DEFAULT_ACTUATORS) == PARAMS.aerator_power_w + PARAMS.pump_power_w
    everything = Actuators(True, True, True, True, True, True)
    assert power_w(PARAMS, everything) == pytest.approx(
        PARAMS.heater_power_w
        + PARAMS.chiller_power_w
        + PARAMS.aerator_power_w
        + PARAMS.pump_power_w
        + PARAMS.injector_power_w
        + PARAMS.light_power_w
    )


# --- Paramètres par bassin -----------------------------------------------------------------


def test_deux_bassins_du_meme_profil_different_mais_restent_proches():
    a1 = sample_params(REEF, random.Random("a1"))
    a2 = sample_params(REEF, random.Random("a2"))
    assert a1 != a2
    for params in (a1, a2):
        assert 0.9 * PARAMS.tau_h <= params.tau_h <= 1.1 * PARAMS.tau_h


def test_tirage_reproductible():
    assert sample_params(REEF, random.Random(7)) == sample_params(REEF, random.Random(7))


def test_puissances_dimensionnees_sur_le_volume():
    small = sample_params(REEF, random.Random(1), volume_l=500.0)
    assert small.heater_power_w == pytest.approx(PARAMS.heater_power_w / 4)
    assert small.ph_dose == pytest.approx(PARAMS.ph_dose * 4)


def test_surcharges_appliquees_sans_alea():
    params = sample_params(REEF, random.Random(1), tau_h=8.0)
    assert params.tau_h == 8.0


def test_parametres_invalides_refuses():
    with pytest.raises(ValueError):
        TankParams(volume_l=0.0)
    with pytest.raises(ValueError):
        TankParams(heater_power_w=-1.0)


def nh3_peak_after_feeding(params, state, dt_s=60.0):
    """Heure et hauteur du pic d'ammoniaque après un repas, pompe en marche."""
    state = feed(params, state)
    best = (0.0, state.nh3_mg_l)
    for i in range(1, int(8 * HOUR / dt_s)):
        state = step(params, state, DEFAULT_ACTUATORS, dt_s)
        if state.nh3_mg_l > best[1]:
            best = (i * dt_s / HOUR, state.nh3_mg_l)
    return best


@pytest.mark.parametrize("profile", ["A", "B", "C"])
@pytest.mark.parametrize("seed", range(5))
def test_pic_d_ammoniaque_2_a_3_h_apres_le_nourrissage(profile, seed):
    params = sample_params(PROFILES[profile], random.Random(seed))
    state = initial_state(PROFILES[profile], params)
    hour, peak = nh3_peak_after_feeding(params, state)
    assert 2.0 <= hour <= 3.0
    # Le pic dépasse le seuil d'alerte du profil A (0,02 mg/L) sans atteindre le critique.
    assert 0.02 < peak < 0.05


def test_nourriture_entierement_decomposee():
    state = feed(PARAMS, reef())
    for _ in range(48):
        state = step(PARAMS, state, DEFAULT_ACTUATORS, HOUR)
    assert state.food_mg_l < 1e-6
    assert state.nh3_mg_l == pytest.approx(nh3_equilibrium_mg_l(PARAMS), rel=1e-3)


def test_sans_circulation_l_ammoniaque_du_repas_s_accumule():
    state = feed(PARAMS, reef())
    still = Actuators(aerator=True, pump=False)
    for _ in range(6):
        state = step(PARAMS, state, still, HOUR)
    assert state.nh3_mg_l > reef().nh3_mg_l + 0.9 * PARAMS.feed_nh3_mg_l


def test_nourrissage_negatif_refuse():
    with pytest.raises(ValueError):
        feed(PARAMS, reef(), -1.0)
