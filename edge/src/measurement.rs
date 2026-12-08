//! Mesure publiée sur `orca/{site}/{tank}/measurement/{quantity}` (provisoire, contrôleur v0 :
//! remplacée par le Rapport de bassin, #8).

use chrono::{DateTime, SecondsFormat, Utc};
use serde::{Serialize, Serializer};

/// Une mesure prétraitée. `value` vaut `null` si la lecture est inutilisable.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Measurement {
    pub sensor: &'static str,
    pub value: Option<f64>,
    pub unit: &'static str,
    #[serde(serialize_with = "iso8601")]
    pub timestamp: DateTime<Utc>,
}

/// Topic de la mesure de température, seule grandeur publiée par le contrôleur v0.
pub fn topic(site: &str, tank: &str) -> String {
    format!("orca/{site}/{tank}/measurement/temperature")
}

fn iso8601<S: Serializer>(t: &DateTime<Utc>, s: S) -> Result<S::Ok, S::Error> {
    s.serialize_str(&t.to_rfc3339_opts(SecondsFormat::Millis, true))
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::TimeZone;
    use serde_json::json;

    #[test]
    fn topic_de_temperature() {
        assert_eq!(
            topic("brest", "b01"),
            "orca/brest/b01/measurement/temperature"
        );
    }

    #[test]
    fn charge_utile_json() {
        let m = Measurement {
            sensor: "S01",
            value: Some(24.12),
            unit: "°C",
            timestamp: Utc.with_ymd_and_hms(2026, 11, 24, 18, 30, 0).unwrap(),
        };
        assert_eq!(
            serde_json::to_value(&m).unwrap(),
            json!({
                "sensor": "S01",
                "value": 24.12,
                "unit": "°C",
                "timestamp": "2026-11-24T18:30:00.000Z",
            })
        );
    }
}
