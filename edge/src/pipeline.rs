//! Prétraitement d'un bassin : de la lecture brute à la mesure qualifiée.
//!
//! Pour chaque capteur lu : ACL et règles P7 n°1 à 3 sur la valeur brute, puis, si la valeur est
//! utilisable, médian (P3) et moyenne glissante (P4). Les sondes d'une même grandeur sont ensuite
//! fusionnées (P6a) et la grandeur qualifiée (P7). Une valeur INVALIDE n'entre jamais dans les
//! filtres, mais reste dans la sortie avec son motif. Aucun réseau ici : tout est testable.

use std::collections::HashMap;

use crate::acl::{Decoded, Sensor};
use crate::clock::Timestamp;
use crate::filter::{MedianFilter, MovingAverage, WINDOW};
use crate::fusion::{Estimate, any_incoherent, inverse_variance};
use crate::quality::{
    Context, DriftDetector, FrozenDetector, ModelWitness, NoModel, Quality, Reason, qualify,
    too_fast,
};

/// Une lecture Modbus : la valeur brute, ou `None` si le capteur n'a pas répondu.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Reading {
    /// Indice du capteur dans la liste du pipeline.
    pub sensor: usize,
    pub raw: Option<u16>,
}

/// Résultat pour une sonde.
#[derive(Debug, Clone, PartialEq)]
pub struct SensorSample {
    pub sensor: &'static str,
    pub raw: Option<u16>,
    /// Sortie de la moyenne glissante (P4) ; `None` si la lecture est inutilisable.
    pub value: Option<f64>,
    pub quality: Quality,
    pub reason: Option<Reason>,
}

/// Mesure qualifiée d'une grandeur, après fusion des sondes.
#[derive(Debug, Clone, PartialEq)]
pub struct Sample {
    pub quantity: &'static str,
    pub unit: &'static str,
    pub timestamp: Timestamp,
    /// Valeur filtrée (P4) et fusionnée (P6a) : régulation et affichage.
    pub value: Option<f64>,
    /// Sortie du médian, sans le retard de la moyenne : détection des seuils critiques (§4.4).
    pub median: Option<f64>,
    /// Écart-type de l'estimation fusionnée.
    pub sigma: Option<f64>,
    pub quality: Quality,
    pub reason: Option<Reason>,
    pub sensors: Vec<SensorSample>,
}

/// Événement du domaine émis par le prétraitement.
#[derive(Debug, Clone, PartialEq)]
pub enum Event {
    /// Deux sondes d'une même grandeur s'écartent de plus de 3σ, sans coupable désigné.
    IncoherenceCapteursRedondants {
        quantity: &'static str,
        sensors: Vec<(&'static str, f64)>,
    },
    /// La grandeur s'écarte du modèle local depuis 5 mesures (règle n°9).
    DeriveCapteurSuspectee { quantity: &'static str },
}

#[derive(Debug, Clone)]
struct SensorState {
    median: MedianFilter,
    average: MovingAverage,
    /// Dernière sortie du médian, `(instant, valeur)`, pour la règle n°4.
    last_median: Option<(f64, f64)>,
    frozen: FrozenDetector,
}

impl Default for SensorState {
    fn default() -> Self {
        Self {
            median: MedianFilter::new(WINDOW),
            average: MovingAverage::new(WINDOW),
            last_median: None,
            frozen: FrozenDetector::default(),
        }
    }
}

/// Une sonde après filtrage et règles propres, avant fusion.
struct Probe {
    sample: SensorSample,
    sigma: f64,
    median: Option<f64>,
    reasons: Vec<Reason>,
}

pub struct Pipeline {
    sensors: Vec<Sensor>,
    states: Vec<SensorState>,
    drift: HashMap<&'static str, DriftDetector>,
    /// Maintenance et étalonnage déclarés (règles n°5 et 6).
    pub context: Context,
    model: Box<dyn ModelWitness>,
}

impl Pipeline {
    pub fn new(sensors: &[Sensor]) -> Self {
        Self::with_model(sensors, Box::new(NoModel))
    }

    /// Pipeline confronté au modèle local `model` (règle n°9).
    pub fn with_model(sensors: &[Sensor], model: Box<dyn ModelWitness>) -> Self {
        Self {
            sensors: sensors.to_vec(),
            states: vec![SensorState::default(); sensors.len()],
            drift: HashMap::new(),
            context: Context::default(),
            model,
        }
    }

    /// Traite les lectures d'un même instant. Une grandeur sort dès qu'une de ses sondes a été
    /// lue ; ses sondes sont fusionnées entre elles.
    pub fn process(
        &mut self,
        timestamp: Timestamp,
        readings: &[Reading],
    ) -> (Vec<Sample>, Vec<Event>) {
        let mut groups: Vec<(&'static str, Vec<Probe>)> = Vec::new();
        for reading in readings {
            let probe = self.probe(timestamp, *reading);
            let quantity = self.sensors[reading.sensor].quantity;
            match groups.iter_mut().find(|(q, _)| *q == quantity) {
                Some((_, probes)) => probes.push(probe),
                None => groups.push((quantity, vec![probe])),
            }
        }

        let mut events = Vec::new();
        let samples = groups
            .into_iter()
            .map(|(quantity, probes)| self.fuse(timestamp, quantity, probes, &mut events))
            .collect();
        (samples, events)
    }

    /// Règles propres à une sonde : 1 à 7 et valeur figée.
    fn probe(&mut self, timestamp: Timestamp, reading: Reading) -> Probe {
        let sensor = self.sensors[reading.sensor];
        let state = &mut self.states[reading.sensor];
        let mut reasons = Vec::new();
        let mut value = None;
        let mut median = None;

        match reading.raw.map(|raw| (raw, sensor.decode(raw))) {
            None => reasons.push(Reason::NoResponse),
            Some((_, Decoded::Sentinel)) => reasons.push(Reason::Sentinel),
            Some((_, Decoded::OutOfRange(_))) => reasons.push(Reason::OutOfRange),
            Some(_) if self.context.in_maintenance(sensor.id) => {
                reasons.push(Reason::Maintenance);
            }
            Some((raw, Decoded::Value(v))) => {
                let m = state.median.push(v);
                let current = (timestamp.at, m);
                if too_fast(state.last_median, current, sensor.max_rate) {
                    reasons.push(Reason::TooFast);
                }
                state.last_median = Some(current);
                median = Some(m);
                value = Some(state.average.push(m));
                if self.context.calibration_expired(sensor.id, timestamp.at) {
                    reasons.push(Reason::CalibrationExpired);
                }
                if sensor.frozen_check && state.frozen.push(raw) {
                    reasons.push(Reason::Frozen);
                }
            }
        }
        if !timestamp.synced {
            reasons.push(Reason::ClockUnsynced);
        }

        Probe {
            sample: SensorSample {
                sensor: sensor.id,
                raw: reading.raw,
                value,
                quality: Quality::Valide,
                reason: None,
            },
            sigma: sensor.sigma,
            median,
            reasons,
        }
    }

    /// Fusion P6a (règle n°8) et confrontation au modèle (règle n°9).
    fn fuse(
        &mut self,
        timestamp: Timestamp,
        quantity: &'static str,
        mut probes: Vec<Probe>,
        events: &mut Vec<Event>,
    ) -> Sample {
        let unit = self
            .sensors
            .iter()
            .find(|s| s.quantity == quantity)
            .map_or("", |s| s.unit);

        // Règle n°8 : toutes les sondes utilisables passent SUSPECTE, aucune n'est désignée.
        let usable: Vec<usize> = (0..probes.len())
            .filter(|&i| probes[i].sample.value.is_some())
            .collect();
        let estimates: Vec<Estimate> = usable
            .iter()
            .map(|&i| estimate(&probes[i], probes[i].sample.value))
            .collect();
        if any_incoherent(&estimates) {
            for &i in &usable {
                probes[i].reasons.push(Reason::RedundantMismatch);
            }
            events.push(Event::IncoherenceCapteursRedondants {
                quantity,
                sensors: usable
                    .iter()
                    .filter_map(|&i| Some((probes[i].sample.sensor, probes[i].sample.value?)))
                    .collect(),
            });
        }
        for probe in &mut probes {
            (probe.sample.quality, probe.sample.reason) = qualify(probe.reasons.iter().copied());
        }

        // On fusionne les sondes valides ; à défaut, toutes les sondes utilisables.
        let valid: Vec<usize> = usable
            .iter()
            .copied()
            .filter(|&i| probes[i].sample.quality == Quality::Valide)
            .collect();
        let retained = if valid.is_empty() { usable } else { valid };
        let fused = inverse_variance(
            &retained
                .iter()
                .map(|&i| estimate(&probes[i], probes[i].sample.value))
                .collect::<Vec<_>>(),
        );
        let median = inverse_variance(
            &retained
                .iter()
                .map(|&i| estimate(&probes[i], probes[i].median))
                .collect::<Vec<_>>(),
        );

        let mut reasons: Vec<Reason> = if retained.is_empty() {
            probes
                .iter()
                .flat_map(|p| p.reasons.iter().copied())
                .collect()
        } else {
            retained
                .iter()
                .flat_map(|&i| probes[i].reasons.iter().copied())
                .collect()
        };
        if let Some(fused) = fused {
            let prediction = self.model.predict(quantity, timestamp.at);
            let drift = self.drift.entry(quantity).or_default();
            if drift.observe(fused.value, prediction) {
                reasons.push(Reason::ModelDrift);
                if drift.just_started() {
                    events.push(Event::DeriveCapteurSuspectee { quantity });
                }
            }
        }
        let (quality, reason) = qualify(reasons);

        Sample {
            quantity,
            unit,
            timestamp,
            value: fused.map(|e| e.value),
            median: median.map(|e| e.value),
            sigma: fused.map(|e| e.sigma),
            quality,
            reason,
            sensors: probes.into_iter().map(|p| p.sample).collect(),
        }
    }
}

fn estimate(probe: &Probe, value: Option<f64>) -> Estimate {
    Estimate {
        value: value.expect("sonde utilisable"),
        sigma: probe.sigma,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::acl::{S01, S02, S03, S04, S08, SENSORS, SENTINEL};
    use crate::quality::Prediction;

    const T0: f64 = 1_764_590_400.0;

    fn synced(at: f64) -> Timestamp {
        Timestamp { at, synced: true }
    }

    fn index(id: &str) -> usize {
        SENSORS.iter().position(|s| s.id == id).unwrap()
    }

    fn read(id: &str, raw: Option<u16>) -> Reading {
        Reading {
            sensor: index(id),
            raw,
        }
    }

    /// °C → dixièmes de °F (encodage de S02).
    fn deci_f(celsius: f64) -> u16 {
        ((celsius * 9.0 / 5.0 + 32.0) * 10.0).round() as u16
    }

    fn one(p: &mut Pipeline, at: Timestamp, readings: &[Reading], quantity: &str) -> Sample {
        let (samples, _) = p.process(at, readings);
        samples
            .into_iter()
            .find(|s| s.quantity == quantity)
            .unwrap()
    }

    /// Mesures de pH bruitées : valeurs brutes qui varient, jamais figées.
    fn ph_raw(i: usize) -> u16 {
        820 + (i % 3) as u16
    }

    #[test]
    fn regle_1_absence_de_reponse() {
        let mut p = Pipeline::new(&SENSORS);
        let s = one(&mut p, synced(T0), &[read("S03", None)], "ph");
        assert_eq!(s.quality, Quality::Invalide);
        assert_eq!(s.reason, Some(Reason::NoResponse));
        assert_eq!(s.value, None);
    }

    #[test]
    fn regle_2_hors_plage_du_capteur() {
        let mut p = Pipeline::new(&SENSORS);
        let s = one(&mut p, synced(T0), &[read("S03", Some(1500))], "ph");
        assert_eq!(
            (s.quality, s.reason),
            (Quality::Invalide, Some(Reason::OutOfRange))
        );
    }

    #[test]
    fn regle_3_sentinelle_donne_invalide() {
        let mut p = Pipeline::new(&SENSORS);
        let s = one(&mut p, synced(T0), &[read("S03", Some(SENTINEL))], "ph");
        assert_eq!(
            (s.quality, s.reason),
            (Quality::Invalide, Some(Reason::Sentinel))
        );
        let s = one(&mut p, synced(T0), &[read("S03", Some(0))], "ph");
        assert_eq!(s.reason, Some(Reason::Sentinel));
    }

    #[test]
    fn critere_une_sonde_en_sentinelle_donne_invalide() {
        let mut p = Pipeline::new(&SENSORS);
        let s = one(
            &mut p,
            synced(T0),
            &[read("S01", Some(SENTINEL)), read("S02", Some(deci_f(26.0)))],
            "temperature_c",
        );
        let s01 = &s.sensors[0];
        assert_eq!(
            (s01.quality, s01.reason),
            (Quality::Invalide, Some(Reason::Sentinel))
        );
        // L'autre sonde prend le relais : la grandeur reste mesurée.
        assert_eq!(s.quality, Quality::Valide);
        assert!((s.value.unwrap() - 26.0).abs() < 0.01);
    }

    #[test]
    fn regle_4_variation_trop_rapide() {
        let mut p = Pipeline::new(&SENSORS);
        for i in 0..5 {
            one(
                &mut p,
                synced(T0 + 60.0 * i as f64),
                &[read("S03", Some(820))],
                "ph",
            );
        }
        // Un pas de +1 pH soutenu : le médian le suit au 3ᵉ point, à 0,33 pH/min au moins.
        let mut reasons = Vec::new();
        for i in 5..8 {
            let s = one(
                &mut p,
                synced(T0 + 60.0 * i as f64),
                &[read("S03", Some(920))],
                "ph",
            );
            reasons.push(s.reason);
        }
        assert!(reasons.contains(&Some(Reason::TooFast)), "{reasons:?}");
    }

    #[test]
    fn regle_5_maintenance_declaree_donne_invalide() {
        let mut p = Pipeline::new(&SENSORS);
        p.context.set_maintenance("S03", true);
        let s = one(&mut p, synced(T0), &[read("S03", Some(820))], "ph");
        assert_eq!(
            (s.quality, s.reason),
            (Quality::Invalide, Some(Reason::Maintenance))
        );
        assert_eq!(s.value, None);
    }

    #[test]
    fn regle_6_etalonnage_echu() {
        let mut p = Pipeline::new(&SENSORS);
        p.context.set_calibration_due("S03", T0 - 16.0 * 86_400.0);
        let s = one(&mut p, synced(T0), &[read("S03", Some(820))], "ph");
        assert_eq!(
            (s.quality, s.reason),
            (Quality::Suspecte, Some(Reason::CalibrationExpired))
        );
    }

    #[test]
    fn regle_7_et_critere_horloge_non_synchronisee() {
        let mut p = Pipeline::new(&SENSORS);
        let unsynced = Timestamp {
            at: T0,
            synced: false,
        };
        let s = one(&mut p, unsynced, &[read("S03", Some(820))], "ph");
        assert_eq!(
            (s.quality, s.reason),
            (Quality::Suspecte, Some(Reason::ClockUnsynced))
        );
        assert_eq!(s.reason.unwrap().label(), "horloge non synchronisée");
        assert!(s.value.is_some());
    }

    #[test]
    fn regle_8_et_critere_deux_sondes_divergentes_donnent_suspecte() {
        let mut p = Pipeline::new(&SENSORS);
        let (samples, events) = p.process(
            synced(T0),
            &[read("S01", Some(2600)), read("S02", Some(deci_f(28.0)))],
        );
        let s = &samples[0];
        assert_eq!(
            (s.quality, s.reason),
            (Quality::Suspecte, Some(Reason::RedundantMismatch))
        );
        // Aucun coupable : les deux sondes sont SUSPECTE.
        assert!(s.sensors.iter().all(|p| p.quality == Quality::Suspecte));
        assert!(matches!(
            &events[..],
            [Event::IncoherenceCapteursRedondants {
                quantity: "temperature_c",
                ..
            }]
        ));
    }

    #[test]
    fn fusion_par_inverse_de_la_variance() {
        let mut p = Pipeline::new(&SENSORS);
        let (samples, events) = p.process(
            synced(T0),
            &[read("S04", Some(680)), read("S05", Some(700))],
        );
        assert!(events.is_empty());
        let s = &samples[0];
        assert_eq!(s.quantity, "o2_mg_l");
        assert_eq!(s.quality, Quality::Valide);
        assert!((s.value.unwrap() - 6.9).abs() < 1e-9);
        assert!((s.sigma.unwrap() - S04.sigma / 2f64.sqrt()).abs() < 1e-9);
    }

    struct FixedModel(f64);

    impl ModelWitness for FixedModel {
        fn predict(&mut self, quantity: &str, _at: f64) -> Option<Prediction> {
            (quantity == "o2_mg_l").then_some(Prediction {
                value: self.0,
                sigma: 0.1,
            })
        }
    }

    #[test]
    fn regle_9_ecart_au_modele_sur_cinq_mesures() {
        let mut p = Pipeline::with_model(&SENSORS, Box::new(FixedModel(7.0)));
        let mut last = None;
        let mut all_events = Vec::new();
        for i in 0..5 {
            let (samples, events) = p.process(
                synced(T0 + 60.0 * i as f64),
                &[read("S04", Some(800 + i)), read("S05", Some(801 + i))],
            );
            last = samples.into_iter().next();
            all_events.extend(events);
            if i < 4 {
                assert_eq!(last.as_ref().unwrap().quality, Quality::Valide);
            }
        }
        let s = last.unwrap();
        assert_eq!(
            (s.quality, s.reason),
            (Quality::Suspecte, Some(Reason::ModelDrift))
        );
        assert_eq!(
            all_events,
            [Event::DeriveCapteurSuspectee {
                quantity: "o2_mg_l"
            }]
        );
    }

    #[test]
    fn regle_10_valide() {
        let mut p = Pipeline::new(&SENSORS);
        let s = one(&mut p, synced(T0), &[read("S03", Some(820))], "ph");
        assert_eq!((s.quality, s.reason), (Quality::Valide, None));
        assert!((s.value.unwrap() - 8.2).abs() < 1e-9);
        assert_eq!(s.unit, "");
    }

    #[test]
    fn valeur_figee_donne_suspecte() {
        let mut p = Pipeline::new(&SENSORS);
        let mut last = None;
        for i in 0..30 {
            last = Some(one(
                &mut p,
                synced(T0 + 60.0 * i as f64),
                &[read("S03", Some(820))],
                "ph",
            ));
        }
        let s = last.unwrap();
        assert_eq!(
            (s.quality, s.reason),
            (Quality::Suspecte, Some(Reason::Frozen))
        );
    }

    #[test]
    fn pas_de_valeur_figee_sur_un_signal_bruite_ni_sur_les_grandeurs_pilotees() {
        let mut p = Pipeline::new(&SENSORS);
        for i in 0..40 {
            let at = synced(T0 + 60.0 * i as f64);
            let (samples, _) =
                p.process(at, &[read("S03", Some(ph_raw(i))), read("S13", Some(1200))]);
            assert!(
                samples.iter().all(|s| s.quality == Quality::Valide),
                "{samples:?}"
            );
        }
    }

    #[test]
    fn une_sonde_figee_est_ecartee_de_la_fusion() {
        let mut p = Pipeline::new(&SENSORS);
        let mut last = None;
        for i in 0..30 {
            let at = synced(T0 + 60.0 * i as f64);
            let raw2 = deci_f(26.0) + (i % 2) as u16;
            last = Some(one(
                &mut p,
                at,
                &[read("S01", Some(2600)), read("S02", Some(raw2))],
                "temperature_c",
            ));
        }
        let s = last.unwrap();
        assert_eq!(s.sensors[0].reason, Some(Reason::Frozen));
        assert_eq!(s.quality, Quality::Valide);
    }

    #[test]
    fn la_premiere_regle_l_emporte_dans_le_pipeline() {
        // Sentinelle et horloge non synchronisée : la règle 3 précède la règle 7.
        let mut p = Pipeline::new(&SENSORS);
        let unsynced = Timestamp {
            at: T0,
            synced: false,
        };
        let s = one(&mut p, unsynced, &[read("S03", Some(SENTINEL))], "ph");
        assert_eq!(s.reason, Some(Reason::Sentinel));
    }

    #[test]
    fn le_median_ecarte_un_pic_isole() {
        let mut p = Pipeline::new(&[S01, S02, S03]);
        for i in 0..5 {
            one(
                &mut p,
                synced(T0 + 60.0 * i as f64),
                &[read("S03", Some(ph_raw(i)))],
                "ph",
            );
        }
        let s = one(&mut p, synced(T0 + 300.0), &[read("S03", Some(1300))], "ph");
        assert!(s.median.unwrap() < 8.3);
        assert_eq!(s.quality, Quality::Valide);
    }

    #[test]
    fn une_sonde_seule_suffit() {
        let mut p = Pipeline::new(&SENSORS);
        let s = one(&mut p, synced(T0), &[read("S08", Some(15))], "nh3_mg_l");
        assert_eq!(s.quality, Quality::Valide);
        assert!((s.value.unwrap() - 0.015).abs() < 1e-12);
        assert_eq!(S08.unit, s.unit);
    }
}
