//! Rapport de bassin : seul format de données publié par le contrôleur, sur
//! `orca/{site}/{tank}/report` toutes les 5 minutes simulées
//! ([schéma](../../docs/contracts/rapport-de-bassin.schema.json)).
//!
//! Les blocs `state`, `local_model` et `commands` sont encore minimaux : la machine d'états (#12),
//! le modèle local (#18) et les commandes (#13) les rempliront.

use std::collections::BTreeMap;

use chrono::{DateTime, SecondsFormat};
use serde::Serialize;

use crate::aggregate::{Aggregate, Diagnostic, Window};
use crate::quality::Quality;

pub const SCHEMA_VERSION: u32 = 1;

/// Grandeurs vitales : l'une d'elles non VALIDE réduit la couverture de surveillance.
const VITAL: [&str; 5] = ["temperature_c", "ph", "o2_mg_l", "salinity_ppt", "nh3_mg_l"];

pub fn topic(site: &str, tank: &str) -> String {
    format!("orca/{site}/{tank}/report")
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Identity {
    pub site: String,
    pub tank: String,
    /// Version de configuration appliquée ; 0 tant qu'aucune n'est reçue (#12).
    pub config_version: u64,
    /// Compteur monotone des rapports, persisté : il survit au redémarrage.
    pub seq: u64,
    /// Identifiant du démarrage du contrôleur.
    pub boot_id: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct WindowBlock {
    pub start: String,
    pub end: String,
    pub clock_synced: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct State {
    pub level: &'static str,
    pub degraded: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Residual {
    pub residual: f64,
    pub sigma: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct CommandEntry {
    pub id: String,
    pub actuator: String,
    pub result: String,
    pub at: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Report {
    pub schema_version: u32,
    pub identity: Identity,
    pub window: WindowBlock,
    pub aggregates: BTreeMap<&'static str, Aggregate>,
    pub state: State,
    pub diagnostics: Vec<Diagnostic>,
    pub local_model: BTreeMap<&'static str, Residual>,
    pub commands: Vec<CommandEntry>,
}

impl Report {
    pub fn new(identity: Identity, window: Window) -> Self {
        let degraded = window
            .aggregates
            .iter()
            .any(|(q, a)| VITAL.contains(q) && a.quality != Quality::Valide);
        Self {
            schema_version: SCHEMA_VERSION,
            identity,
            window: WindowBlock {
                start: iso8601(window.start),
                end: iso8601(window.end),
                clock_synced: window.clock_synced,
            },
            aggregates: window.aggregates,
            state: State {
                level: "NOMINAL",
                degraded,
            },
            diagnostics: window.diagnostics,
            local_model: BTreeMap::new(),
            commands: Vec::new(),
        }
    }
}

/// Secondes Unix (temps simulé) → ISO 8601 UTC à la milliseconde.
pub fn iso8601(at: f64) -> String {
    DateTime::from_timestamp_millis((at * 1000.0).round() as i64)
        .unwrap_or_default()
        .to_rfc3339_opts(SecondsFormat::Millis, true)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::acl::{SENSORS, SENTINEL};
    use crate::aggregate::Aggregator;
    use crate::clock::Timestamp;
    use crate::pipeline::{Pipeline, Reading};

    const T0: f64 = 1_764_590_400.0;

    fn identity(seq: u64) -> Identity {
        Identity {
            site: "parc-nice".into(),
            tank: "a1".into(),
            config_version: 0,
            seq,
            boot_id: "5b0b3c1e-8a52-4a6f-9d39-0f5f4c7b2a10".into(),
        }
    }

    /// Une fenêtre réaliste : tous les capteurs, cinq lectures, une sonde S02 en sentinelle.
    fn window() -> Window {
        let mut pipeline = Pipeline::new(&SENSORS);
        let mut aggregator = Aggregator::default();
        let raws: [u16; 10] = [2600, SENTINEL, 820, 680, 682, 350, 8, 1200, 450, 800];
        for i in 0..5 {
            let ts = Timestamp {
                at: T0 + 60.0 * f64::from(i),
                synced: true,
            };
            let readings: Vec<Reading> = raws
                .iter()
                .enumerate()
                .map(|(sensor, &raw)| Reading {
                    sensor,
                    raw: Some(raw + if raw == SENTINEL { 0 } else { (i % 2) as u16 }),
                })
                .collect();
            let (samples, _) = pipeline.process(ts, &readings);
            for s in &samples {
                assert!(aggregator.push(s).is_none());
            }
        }
        aggregator.flush(T0 + 300.0).unwrap()
    }

    fn validator() -> jsonschema::Validator {
        let schema: serde_json::Value = serde_json::from_str(include_str!(
            "../../docs/contracts/rapport-de-bassin.schema.json"
        ))
        .unwrap();
        jsonschema::options()
            .should_validate_formats(true)
            .build(&schema)
            .unwrap()
    }

    #[test]
    fn le_rapport_valide_le_json_schema() {
        let report = serde_json::to_value(Report::new(identity(42), window())).unwrap();
        let validator = validator();
        let errors: Vec<String> = validator
            .iter_errors(&report)
            .map(|e| e.to_string())
            .collect();
        assert!(errors.is_empty(), "{errors:#?}\n{report:#}");
    }

    #[test]
    fn le_schema_exige_seq_et_boot_id() {
        let validator = validator();
        let mut report = serde_json::to_value(Report::new(identity(1), window())).unwrap();
        report["identity"].as_object_mut().unwrap().remove("seq");
        assert!(!validator.is_valid(&report));
        let mut report = serde_json::to_value(Report::new(identity(1), window())).unwrap();
        report["identity"]["boot_id"] = serde_json::json!("pas un uuid");
        assert!(!validator.is_valid(&report));
    }

    #[test]
    fn contenu_du_rapport() {
        let report = Report::new(identity(7), window());
        let json = serde_json::to_value(&report).unwrap();
        assert_eq!(json["schema_version"], 1);
        assert_eq!(json["identity"]["seq"], 7);
        assert_eq!(json["window"]["start"], "2025-12-01T12:00:00.000Z");
        assert_eq!(json["window"]["end"], "2025-12-01T12:05:00.000Z");
        assert_eq!(json["window"]["clock_synced"], true);
        let keys: Vec<&str> = report.aggregates.keys().copied().collect();
        assert_eq!(
            keys,
            [
                "flow_l_min",
                "nh3_mg_l",
                "o2_mg_l",
                "ph",
                "power_w",
                "reagent_pct",
                "salinity_ppt",
                "temperature_c"
            ]
        );
        let t = &json["aggregates"]["temperature_c"];
        assert_eq!(t["quality"], "VALIDE");
        assert_eq!(t["n_valid"], 5);
        // S02 en sentinelle : la grandeur reste mesurée par S01, la sonde est déclarée défaillante.
        let s02 = report
            .diagnostics
            .iter()
            .find(|d| d.device == "S02")
            .unwrap();
        assert_eq!(serde_json::to_value(s02).unwrap()["status"], "DEFAILLANT");
        assert_eq!(
            json["state"],
            serde_json::json!({"level": "NOMINAL", "degraded": false})
        );
        assert_eq!(json["local_model"], serde_json::json!({}));
        assert_eq!(json["commands"], serde_json::json!([]));
    }

    #[test]
    fn grandeur_vitale_non_valide_degrade_le_bassin() {
        let mut w = window();
        w.aggregates.get_mut("ph").unwrap().quality = Quality::Suspecte;
        assert!(Report::new(identity(1), w).state.degraded);
    }

    #[test]
    fn topic_du_rapport() {
        assert_eq!(topic("parc-nice", "a1"), "orca/parc-nice/a1/report");
    }
}
