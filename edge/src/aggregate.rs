//! P9 : agrégation temporelle sur des fenêtres de 5 minutes simulées (rapport data §4.3).
//!
//! Les fenêtres sont alignées sur les multiples de 5 minutes. Les statistiques portent sur les
//! échantillons VALIDE ; tous les autres comptent comme rejetés. Une fenêtre est close dès que le
//! temps simulé la dépasse, ou qu'un échantillon tombe hors d'elle (saut d'horloge).

use std::collections::{BTreeMap, HashMap};

use serde::{Serialize, Serializer};

use crate::pipeline::Sample;
use crate::quality::{Quality, Reason};

/// Durée d'une fenêtre, en secondes simulées.
pub const WINDOW_S: f64 = 300.0;

/// Début de la fenêtre qui contient `at`.
pub fn window_start(at: f64) -> f64 {
    (at / WINDOW_S).floor() * WINDOW_S
}

/// Agrégat d'une grandeur sur une fenêtre (`$defs/aggregate` du Rapport de bassin).
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Aggregate {
    #[serde(serialize_with = "rounded")]
    pub mean: Option<f64>,
    #[serde(serialize_with = "rounded")]
    pub min: Option<f64>,
    #[serde(serialize_with = "rounded")]
    pub max: Option<f64>,
    #[serde(serialize_with = "rounded")]
    pub std: Option<f64>,
    pub n_valid: u32,
    pub n_rejected: u32,
    pub quality: Quality,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reason: Option<&'static str>,
}

/// Statut d'un équipement dans le bloc `diagnostics`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum DeviceStatus {
    #[serde(rename = "OK")]
    Ok,
    #[serde(rename = "SUSPECT")]
    Suspect,
    #[serde(rename = "DEFAILLANT")]
    Defaillant,
    #[serde(rename = "MAINTENANCE")]
    Maintenance,
}

impl DeviceStatus {
    pub fn from_quality(quality: Quality, reason: Option<Reason>) -> Self {
        match (quality, reason) {
            (Quality::Valide, _) => DeviceStatus::Ok,
            (Quality::Invalide, Some(Reason::Maintenance)) => DeviceStatus::Maintenance,
            (Quality::Invalide, _) => DeviceStatus::Defaillant,
            (Quality::Suspecte | Quality::Interpolee, _) => DeviceStatus::Suspect,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Diagnostic {
    pub device: &'static str,
    pub status: DeviceStatus,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub detail: Option<&'static str>,
}

/// Une fenêtre close, prête à entrer dans le Rapport de bassin.
#[derive(Debug, Clone, PartialEq)]
pub struct Window {
    pub start: f64,
    pub end: f64,
    /// Vrai si tous les échantillons de la fenêtre portaient un horodatage synchronisé.
    pub clock_synced: bool,
    /// Par grandeur ; une grandeur sans aucune mesure dans la fenêtre est absente.
    pub aggregates: BTreeMap<&'static str, Aggregate>,
    /// Dernier état connu de chaque capteur.
    pub diagnostics: Vec<Diagnostic>,
}

#[derive(Debug, Clone, Copy)]
struct Entry {
    value: Option<f64>,
    quality: Quality,
    reason: Option<Reason>,
}

#[derive(Debug, Default)]
pub struct Aggregator {
    start: Option<f64>,
    clock_synced: bool,
    entries: BTreeMap<&'static str, Vec<Entry>>,
    /// État de chaque capteur, conservé d'une fenêtre à l'autre.
    devices: BTreeMap<&'static str, (Quality, Option<Reason>)>,
}

impl Aggregator {
    /// Ajoute un échantillon. Renvoie la fenêtre précédente si l'échantillon l'a close.
    pub fn push(&mut self, sample: &Sample) -> Option<Window> {
        let start = window_start(sample.timestamp.at);
        let closed = match self.start {
            Some(current) if current != start => self.close(),
            _ => None,
        };
        if self.start.is_none() {
            self.start = Some(start);
            self.clock_synced = true;
        }
        self.clock_synced &= sample.timestamp.synced;
        self.entries
            .entry(sample.quantity)
            .or_default()
            .push(Entry {
                value: sample.value,
                quality: sample.quality,
                reason: sample.reason,
            });
        for probe in &sample.sensors {
            self.devices
                .insert(probe.sensor, (probe.quality, probe.reason));
        }
        closed
    }

    /// Clôt la fenêtre courante si le temps simulé `now` en est sorti.
    pub fn flush(&mut self, now: f64) -> Option<Window> {
        let start = self.start?;
        if now >= start + WINDOW_S || now < start {
            self.close()
        } else {
            None
        }
    }

    fn close(&mut self) -> Option<Window> {
        let start = self.start.take()?;
        let aggregates = std::mem::take(&mut self.entries)
            .into_iter()
            .map(|(quantity, entries)| (quantity, aggregate(&entries)))
            .collect();
        let diagnostics = self
            .devices
            .iter()
            .map(|(&device, &(quality, reason))| Diagnostic {
                device,
                status: DeviceStatus::from_quality(quality, reason),
                detail: reason.map(Reason::label),
            })
            .collect();
        Some(Window {
            start,
            end: start + WINDOW_S,
            clock_synced: self.clock_synced,
            aggregates,
            diagnostics,
        })
    }
}

/// Agrégat d'une grandeur. Qualité : VALIDE si tout est valide ; SUSPECTE dès qu'un échantillon
/// est suspect (statistiques sur les suspects s'il n'y a aucun valide, pour garder une valeur à
/// afficher) ; INVALIDE si aucun échantillon n'est exploitable. Le motif est le plus fréquent.
fn aggregate(entries: &[Entry]) -> Aggregate {
    let valid: Vec<f64> = entries
        .iter()
        .filter(|e| e.quality == Quality::Valide)
        .filter_map(|e| e.value)
        .collect();
    let suspect: Vec<&Entry> = entries
        .iter()
        .filter(|e| e.quality == Quality::Suspecte && e.value.is_some())
        .collect();
    let n_valid = valid.len() as u32;
    let n_rejected = entries.len() as u32 - n_valid;

    let (quality, values, motifs): (Quality, Vec<f64>, Vec<&Entry>) = if !suspect.is_empty() {
        let values = if valid.is_empty() {
            suspect.iter().filter_map(|e| e.value).collect()
        } else {
            valid
        };
        (Quality::Suspecte, values, suspect)
    } else if !valid.is_empty() {
        (Quality::Valide, valid, Vec::new())
    } else {
        (Quality::Invalide, Vec::new(), entries.iter().collect())
    };

    let stats = Stats::of(&values);
    Aggregate {
        mean: stats.map(|s| s.mean),
        min: stats.map(|s| s.min),
        max: stats.map(|s| s.max),
        std: stats.map(|s| s.std),
        n_valid,
        n_rejected,
        quality,
        reason: most_frequent(motifs.iter().filter_map(|e| e.reason)).map(Reason::label),
    }
}

#[derive(Debug, Clone, Copy)]
struct Stats {
    mean: f64,
    min: f64,
    max: f64,
    /// Écart-type de population.
    std: f64,
}

impl Stats {
    fn of(values: &[f64]) -> Option<Self> {
        if values.is_empty() {
            return None;
        }
        let n = values.len() as f64;
        let mean = values.iter().sum::<f64>() / n;
        let variance = values.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / n;
        Some(Self {
            mean,
            min: values.iter().copied().fold(f64::INFINITY, f64::min),
            max: values.iter().copied().fold(f64::NEG_INFINITY, f64::max),
            std: variance.sqrt(),
        })
    }
}

/// Motif le plus fréquent ; à égalité, celui de la règle la plus prioritaire.
fn most_frequent(reasons: impl Iterator<Item = Reason>) -> Option<Reason> {
    let mut counts: HashMap<Reason, usize> = HashMap::new();
    for reason in reasons {
        *counts.entry(reason).or_default() += 1;
    }
    counts
        .into_iter()
        .max_by(|(ra, a), (rb, b)| a.cmp(b).then(rb.cmp(ra)))
        .map(|(reason, _)| reason)
}

/// Arrondi à 10⁻⁶ : assez pour toutes les grandeurs, sans le bruit des flottants.
fn rounded<S: Serializer>(value: &Option<f64>, s: S) -> Result<S::Ok, S::Error> {
    match value {
        Some(v) => s.serialize_f64((v * 1e6).round() / 1e6),
        None => s.serialize_none(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::clock::Timestamp;
    use crate::pipeline::SensorSample;

    const T0: f64 = 1_764_590_400.0; // multiple de 300

    fn sample(
        at: f64,
        quantity: &'static str,
        value: Option<f64>,
        reason: Option<Reason>,
    ) -> Sample {
        let quality = reason.map_or(Quality::Valide, Reason::quality);
        Sample {
            quantity,
            unit: "",
            timestamp: Timestamp { at, synced: true },
            value,
            median: value,
            sigma: None,
            quality,
            reason,
            sensors: vec![SensorSample {
                sensor: "S03",
                raw: None,
                value,
                quality,
                reason,
            }],
        }
    }

    fn close(samples: &[Sample]) -> Window {
        let mut a = Aggregator::default();
        for s in samples {
            assert!(a.push(s).is_none());
        }
        a.flush(T0 + WINDOW_S).expect("fenêtre close")
    }

    #[test]
    fn fenetres_alignees_sur_cinq_minutes() {
        assert_eq!(window_start(T0), T0);
        assert_eq!(window_start(T0 + 299.9), T0);
        assert_eq!(window_start(T0 + 300.0), T0 + 300.0);
    }

    #[test]
    fn statistiques_et_comptes() {
        let w = close(&[
            sample(T0, "ph", Some(8.0), None),
            sample(T0 + 60.0, "ph", Some(8.2), None),
            sample(T0 + 120.0, "ph", Some(8.4), None),
            sample(T0 + 180.0, "ph", None, Some(Reason::NoResponse)),
        ]);
        let a = &w.aggregates["ph"];
        assert!((a.mean.unwrap() - 8.2).abs() < 1e-9);
        assert_eq!((a.min, a.max), (Some(8.0), Some(8.4)));
        assert!((a.std.unwrap() - (0.08f64 / 3.0).sqrt()).abs() < 1e-9);
        assert_eq!((a.n_valid, a.n_rejected), (3, 1));
        assert_eq!(a.quality, Quality::Valide);
        assert_eq!(a.reason, None);
        assert_eq!((w.start, w.end), (T0, T0 + WINDOW_S));
        assert!(w.clock_synced);
    }

    #[test]
    fn un_echantillon_suspect_rend_l_agregat_suspect() {
        let w = close(&[
            sample(T0, "ph", Some(8.0), None),
            sample(T0 + 60.0, "ph", Some(9.0), Some(Reason::TooFast)),
        ]);
        let a = &w.aggregates["ph"];
        assert_eq!(a.quality, Quality::Suspecte);
        assert_eq!(
            a.reason,
            Some("variation plus rapide que l'inertie du bassin")
        );
        // Les statistiques restent sur les valeurs valides.
        assert_eq!(a.mean, Some(8.0));
        assert_eq!((a.n_valid, a.n_rejected), (1, 1));
    }

    #[test]
    fn que_des_suspects_statistiques_sur_les_suspects() {
        let w = close(&[
            sample(T0, "ph", Some(8.0), Some(Reason::ClockUnsynced)),
            sample(T0 + 60.0, "ph", Some(8.2), Some(Reason::ClockUnsynced)),
        ]);
        let a = &w.aggregates["ph"];
        assert_eq!(a.quality, Quality::Suspecte);
        assert_eq!(a.reason, Some("horloge non synchronisée"));
        assert!((a.mean.unwrap() - 8.1).abs() < 1e-9);
        assert_eq!((a.n_valid, a.n_rejected), (0, 2));
    }

    #[test]
    fn rien_d_exploitable_donne_invalide() {
        let w = close(&[
            sample(T0, "ph", None, Some(Reason::Sentinel)),
            sample(T0 + 60.0, "ph", None, Some(Reason::Sentinel)),
            sample(T0 + 120.0, "ph", None, Some(Reason::NoResponse)),
        ]);
        let a = &w.aggregates["ph"];
        assert_eq!(a.quality, Quality::Invalide);
        assert_eq!(a.reason, Some("valeur sentinelle"));
        assert_eq!((a.mean, a.min, a.max, a.std), (None, None, None, None));
        assert_eq!((a.n_valid, a.n_rejected), (0, 3));
    }

    #[test]
    fn grandeur_sans_mesure_absente() {
        let w = close(&[sample(T0, "ph", Some(8.0), None)]);
        assert!(!w.aggregates.contains_key("nh3_mg_l"));
    }

    #[test]
    fn un_echantillon_de_la_fenetre_suivante_clot_la_courante() {
        let mut a = Aggregator::default();
        assert!(a.push(&sample(T0 + 10.0, "ph", Some(8.0), None)).is_none());
        let w = a.push(&sample(T0 + 310.0, "ph", Some(8.1), None)).unwrap();
        assert_eq!(w.start, T0);
        assert_eq!(w.aggregates["ph"].n_valid, 1);
        assert!(a.flush(T0 + 400.0).is_none());
        assert_eq!(a.flush(T0 + 600.0).unwrap().start, T0 + 300.0);
        assert!(a.flush(T0 + 900.0).is_none());
    }

    #[test]
    fn horloge_non_synchronisee_sur_la_fenetre() {
        let mut s = sample(T0, "ph", Some(8.0), None);
        s.timestamp.synced = false;
        let w = close(&[s, sample(T0 + 60.0, "ph", Some(8.0), None)]);
        assert!(!w.clock_synced);
    }

    #[test]
    fn diagnostics_par_capteur() {
        assert_eq!(
            DeviceStatus::from_quality(Quality::Valide, None),
            DeviceStatus::Ok
        );
        assert_eq!(
            DeviceStatus::from_quality(Quality::Suspecte, Some(Reason::Frozen)),
            DeviceStatus::Suspect
        );
        assert_eq!(
            DeviceStatus::from_quality(Quality::Invalide, Some(Reason::Maintenance)),
            DeviceStatus::Maintenance
        );
        assert_eq!(
            DeviceStatus::from_quality(Quality::Invalide, Some(Reason::NoResponse)),
            DeviceStatus::Defaillant
        );
        let w = close(&[sample(T0, "ph", None, Some(Reason::NoResponse))]);
        assert_eq!(
            w.diagnostics,
            [Diagnostic {
                device: "S03",
                status: DeviceStatus::Defaillant,
                detail: Some("absence de réponse du capteur"),
            }]
        );
    }
}
