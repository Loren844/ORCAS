//! P7 : qualification de chaque mesure (rapport data §5.1).
//!
//! Dix règles ordonnées, la première qui s'applique l'emporte, plus la détection de valeur figée.
//! Chaque qualité non VALIDE porte un motif, conservé avec la mesure.
//!
//! Les règles 5 (maintenance), 6 (étalonnage) et 9 (digital twin) dépendent de données qui
//! arriveront avec d'autres issues (#12 configuration, #18 modèle local). Elles sont codées ici de
//! façon générique : [`Context`] et [`ModelWitness`] sont les points d'entrée à alimenter.

use std::collections::{HashMap, HashSet, VecDeque};
use std::fmt;

use serde::Serialize;

/// Niveau de qualité d'une mesure.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize)]
pub enum Quality {
    #[serde(rename = "VALIDE")]
    Valide,
    #[serde(rename = "INTERPOLEE")]
    #[allow(dead_code, reason = "produite par le modèle local (#18)")]
    Interpolee,
    #[serde(rename = "SUSPECTE")]
    Suspecte,
    #[serde(rename = "INVALIDE")]
    Invalide,
}

/// Motif d'une qualité non VALIDE. L'ordre de déclaration est l'ordre des règles P7 : quand
/// plusieurs motifs s'appliquent, le plus petit l'emporte.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Reason {
    /// Règle 1 : absence de réponse ou erreur de bus.
    NoResponse,
    /// Règle 2 : valeur hors de la plage de mesure du capteur.
    OutOfRange,
    /// Règle 3 : valeur sentinelle.
    Sentinel,
    /// Règle 4 : variation plus rapide que l'inertie du bassin ne le permet.
    TooFast,
    /// Règle 5 : capteur en maintenance déclarée (sans alerte).
    Maintenance,
    /// Règle 6 : étalonnage échu depuis plus de 15 jours.
    CalibrationExpired,
    /// Règle 7 : horloge non synchronisée.
    ClockUnsynced,
    /// Règle 8 : écart au capteur redondant supérieur à 3σ.
    RedundantMismatch,
    /// Règle 9 : écart au digital twin supérieur à 3σ sur 5 mesures consécutives.
    ModelDrift,
    /// Écart-type nul sur une longue fenêtre : sonde figée.
    Frozen,
}

impl Reason {
    pub fn quality(self) -> Quality {
        match self {
            Reason::NoResponse | Reason::OutOfRange | Reason::Sentinel | Reason::Maintenance => {
                Quality::Invalide
            }
            Reason::TooFast
            | Reason::CalibrationExpired
            | Reason::ClockUnsynced
            | Reason::RedundantMismatch
            | Reason::ModelDrift
            | Reason::Frozen => Quality::Suspecte,
        }
    }

    /// Motif lisible, publié avec la qualité.
    pub fn label(self) -> &'static str {
        match self {
            Reason::NoResponse => "absence de réponse du capteur",
            Reason::OutOfRange => "hors plage de mesure du capteur",
            Reason::Sentinel => "valeur sentinelle",
            Reason::TooFast => "variation plus rapide que l'inertie du bassin",
            Reason::Maintenance => "capteur en maintenance",
            Reason::CalibrationExpired => "étalonnage échu",
            Reason::ClockUnsynced => "horloge non synchronisée",
            Reason::RedundantMismatch => "écart au capteur redondant",
            Reason::ModelDrift => "écart au modèle local",
            Reason::Frozen => "valeur figée",
        }
    }
}

impl fmt::Display for Reason {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.label())
    }
}

/// Qualité et motif retenus parmi les motifs relevés (règle n°10 si aucun).
pub fn qualify(reasons: impl IntoIterator<Item = Reason>) -> (Quality, Option<Reason>) {
    match reasons.into_iter().min() {
        Some(reason) => (reason.quality(), Some(reason)),
        None => (Quality::Valide, None),
    }
}

/// Délai de grâce après l'échéance d'étalonnage (règle n°6).
pub const CALIBRATION_GRACE_S: f64 = 15.0 * 86_400.0;

/// Données déclarées qui alimentent les règles 5 et 6. Vide tant que la configuration (#12) et
/// le registre d'étalonnage ne sont pas en place : aucune des deux règles ne s'applique alors.
#[derive(Debug, Clone, Default)]
pub struct Context {
    maintenance: HashSet<String>,
    calibration_due: HashMap<String, f64>,
}

impl Context {
    /// Déclare un équipement en maintenance, ou l'en sort.
    #[allow(dead_code, reason = "alimentée par le topic maintenance (#12)")]
    pub fn set_maintenance(&mut self, device: &str, active: bool) {
        if active {
            self.maintenance.insert(device.to_owned());
        } else {
            self.maintenance.remove(device);
        }
    }

    #[allow(dead_code, reason = "alimentée par le registre d'étalonnage")]
    /// Enregistre l'échéance d'étalonnage d'un capteur (temps simulé, secondes Unix).
    pub fn set_calibration_due(&mut self, sensor: &str, due: f64) {
        self.calibration_due.insert(sensor.to_owned(), due);
    }

    /// Règle n°5.
    pub fn in_maintenance(&self, device: &str) -> bool {
        self.maintenance.contains(device)
    }

    /// Règle n°6 : échéance dépassée de plus de 15 jours à l'instant `at`.
    pub fn calibration_expired(&self, sensor: &str, at: f64) -> bool {
        self.calibration_due
            .get(sensor)
            .is_some_and(|&due| at - due > CALIBRATION_GRACE_S)
    }
}

/// Prédiction d'un modèle local : valeur attendue et écart-type du résidu.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Prediction {
    pub value: f64,
    pub sigma: f64,
}

/// Troisième témoin d'une grandeur (règle n°9), fourni par le modèle local (#18). Il confronte la
/// mesure à ce qu'il attend ; il ne sert pas d'arbitre entre deux sondes.
pub trait ModelWitness: Send {
    /// Prédiction pour la grandeur `quantity` à l'instant `at`, si le modèle la couvre.
    fn predict(&mut self, quantity: &str, at: f64) -> Option<Prediction>;
}

/// Aucun modèle local : la règle n°9 ne s'applique jamais.
#[derive(Debug, Default)]
pub struct NoModel;

impl ModelWitness for NoModel {
    fn predict(&mut self, _quantity: &str, _at: f64) -> Option<Prediction> {
        None
    }
}

/// Seuil de la règle n°9, en écarts-types, et nombre de mesures consécutives.
pub const DRIFT_SIGMAS: f64 = 3.0;
pub const DRIFT_COUNT: usize = 5;

/// Règle n°9 : compte les écarts consécutifs au modèle supérieurs à 3σ.
#[derive(Debug, Clone, Default)]
pub struct DriftDetector {
    consecutive: usize,
}

impl DriftDetector {
    /// Enregistre une mesure ; vrai quand la dérive est établie (5 écarts consécutifs ou plus).
    pub fn observe(&mut self, value: f64, prediction: Option<Prediction>) -> bool {
        match prediction {
            Some(p) if (value - p.value).abs() > DRIFT_SIGMAS * p.sigma => self.consecutive += 1,
            _ => self.consecutive = 0,
        }
        self.consecutive >= DRIFT_COUNT
    }

    /// Vrai à la mesure qui établit la dérive : l'événement n'est émis qu'une fois.
    pub fn just_started(&self) -> bool {
        self.consecutive == DRIFT_COUNT
    }
}

/// Nombre d'échantillons de la fenêtre de détection de valeur figée.
pub const FROZEN_WINDOW: usize = 30;

/// Valeur figée : écart-type nul (valeurs brutes toutes identiques) sur une fenêtre longue.
#[derive(Debug, Clone)]
pub struct FrozenDetector {
    raws: VecDeque<u16>,
    window: usize,
}

impl Default for FrozenDetector {
    fn default() -> Self {
        Self::new(FROZEN_WINDOW)
    }
}

impl FrozenDetector {
    pub fn new(window: usize) -> Self {
        Self {
            raws: VecDeque::with_capacity(window),
            window,
        }
    }

    /// Ajoute une valeur brute ; vrai si la fenêtre est pleine et constante.
    pub fn push(&mut self, raw: u16) -> bool {
        if self.raws.len() == self.window {
            self.raws.pop_front();
        }
        self.raws.push_back(raw);
        self.raws.len() == self.window && self.raws.iter().all(|&r| r == raw)
    }
}

/// Règle n°4 : pente entre deux sorties du médian, en unité par seconde.
pub fn too_fast(previous: Option<(f64, f64)>, current: (f64, f64), max_rate: Option<f64>) -> bool {
    let (Some((t0, v0)), Some(max_rate)) = (previous, max_rate) else {
        return false;
    };
    let (t1, v1) = current;
    let dt = t1 - t0;
    dt > 0.0 && (v1 - v0).abs() / dt > max_rate
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn regle_10_valide_sans_motif() {
        assert_eq!(qualify([]), (Quality::Valide, None));
    }

    #[test]
    fn la_premiere_regle_l_emporte() {
        assert_eq!(
            qualify([Reason::ClockUnsynced, Reason::Sentinel, Reason::Frozen]),
            (Quality::Invalide, Some(Reason::Sentinel))
        );
        // La règle 4 (SUSPECTE) précède la règle 5 (INVALIDE).
        assert_eq!(
            qualify([Reason::Maintenance, Reason::TooFast]),
            (Quality::Suspecte, Some(Reason::TooFast))
        );
        assert_eq!(
            qualify([Reason::Frozen, Reason::RedundantMismatch]),
            (Quality::Suspecte, Some(Reason::RedundantMismatch))
        );
    }

    #[test]
    fn qualite_de_chaque_motif() {
        use Quality::*;
        use Reason::*;
        let expected = [
            (NoResponse, Invalide),
            (OutOfRange, Invalide),
            (Sentinel, Invalide),
            (TooFast, Suspecte),
            (Maintenance, Invalide),
            (CalibrationExpired, Suspecte),
            (ClockUnsynced, Suspecte),
            (RedundantMismatch, Suspecte),
            (ModelDrift, Suspecte),
            (Frozen, Suspecte),
        ];
        for (reason, quality) in expected {
            assert_eq!(reason.quality(), quality, "{reason:?}");
        }
        assert_eq!(ClockUnsynced.label(), "horloge non synchronisée");
    }

    #[test]
    fn serialisation_des_qualites() {
        assert_eq!(
            serde_json::to_value(Quality::Interpolee).unwrap(),
            serde_json::json!("INTERPOLEE")
        );
    }

    #[test]
    fn regle_5_maintenance_declaree() {
        let mut ctx = Context::default();
        assert!(!ctx.in_maintenance("S04"));
        ctx.set_maintenance("S04", true);
        assert!(ctx.in_maintenance("S04"));
        ctx.set_maintenance("S04", false);
        assert!(!ctx.in_maintenance("S04"));
    }

    #[test]
    fn regle_6_etalonnage_echu_de_plus_de_15_jours() {
        let mut ctx = Context::default();
        assert!(!ctx.calibration_expired("S03", 1e9));
        ctx.set_calibration_due("S03", 0.0);
        assert!(!ctx.calibration_expired("S03", CALIBRATION_GRACE_S));
        assert!(ctx.calibration_expired("S03", CALIBRATION_GRACE_S + 1.0));
    }

    #[test]
    fn regle_9_cinq_ecarts_consecutifs_au_modele() {
        let p = Some(Prediction {
            value: 7.0,
            sigma: 0.1,
        });
        let mut d = DriftDetector::default();
        for _ in 0..4 {
            assert!(!d.observe(7.5, p));
        }
        assert!(d.observe(7.5, p));
        assert!(d.just_started());
        assert!(d.observe(7.5, p));
        assert!(!d.just_started());
        // Une mesure conforme remet le compte à zéro.
        assert!(!d.observe(7.05, p));
        // Sans modèle, la règle ne s'applique jamais.
        assert!(!d.observe(100.0, None));
    }

    #[test]
    fn valeur_figee() {
        let mut f = FrozenDetector::new(3);
        assert!(!f.push(2600));
        assert!(!f.push(2600));
        assert!(f.push(2600));
        assert!(!f.push(2601));
    }

    #[test]
    fn regle_4_pente_maximale() {
        let max = Some(0.5 / 60.0);
        assert!(!too_fast(None, (60.0, 30.0), max));
        assert!(!too_fast(Some((0.0, 26.0)), (60.0, 26.4), max));
        assert!(too_fast(Some((0.0, 26.0)), (60.0, 27.0), max));
        assert!(!too_fast(Some((0.0, 26.0)), (60.0, 40.0), None));
    }
}
