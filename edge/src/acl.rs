//! *Anti-Corruption Layer* : traduit les valeurs brutes des capteurs (encodage constructeur,
//! carte Modbus v1) en grandeurs du domaine. Rien en aval ne voit d'unité brute ni de sentinelle.
//!
//! Chaque capteur porte aussi ce qu'en sait la qualification (rapport data §2.2) : plage de
//! mesure, précision constructeur, période d'acquisition et variation maximale plausible.

/// Valeur renvoyée par un capteur en défaut (maximum d'échelle).
pub const SENTINEL: u16 = 0xFFFF;

const MINUTE: f64 = 60.0;
const HOUR: f64 = 3600.0;

/// Conversion d'un *input register* brut vers l'unité du domaine.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Conversion {
    /// `raw / diviseur` (ex. 0,01 °C → °C : diviseur 100).
    Scale(f64),
    /// Dixièmes de degré Fahrenheit vers °C : `(raw / 10 − 32) × 5/9`.
    DeciFahrenheitToCelsius,
}

impl Conversion {
    fn apply(self, raw: u16) -> f64 {
        let raw = f64::from(raw);
        match self {
            Conversion::Scale(divisor) => raw / divisor,
            Conversion::DeciFahrenheitToCelsius => (raw / 10.0 - 32.0) * 5.0 / 9.0,
        }
    }
}

/// Résultat de l'ACL pour une lecture : une valeur du domaine, ou le motif qui l'écarte
/// (règles P7 n°2 et n°3, évaluées sur la valeur brute).
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Decoded {
    Value(f64),
    /// Valeur sentinelle : maximum d'échelle, ou zéro exact sur une grandeur qui ne peut pas
    /// être nulle.
    Sentinel,
    /// Hors de la plage de mesure du capteur.
    OutOfRange(f64),
}

/// Description d'un capteur dans la carte Modbus.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Sensor {
    /// Identifiant métier (`S01`…).
    pub id: &'static str,
    /// Grandeur du domaine, clé des agrégats du Rapport de bassin (`temperature_c`…).
    pub quantity: &'static str,
    /// Adresse de l'*input register*.
    pub address: u16,
    /// Unité du domaine, après conversion.
    pub unit: &'static str,
    pub conversion: Conversion,
    /// Plage de mesure du capteur, dans l'unité du domaine (rapport data §2.2).
    pub range: (f64, f64),
    /// Précision constructeur, prise comme écart-type de la mesure (fusion P6a).
    pub sigma: f64,
    /// Période nominale d'acquisition, en secondes simulées.
    pub period_s: f64,
    /// Un zéro exact est une sentinelle : la grandeur ne peut pas être nulle dans un bassin.
    pub zero_is_sentinel: bool,
    /// Variation maximale plausible, en unité par seconde (règle P7 n°4). `None` : grandeur
    /// pilotée par un actionneur, qui peut sauter d'un coup (débit, puissance).
    pub max_rate: Option<f64>,
    /// La détection de valeur figée s'applique : grandeur physique toujours bruitée.
    pub frozen_check: bool,
}

impl Sensor {
    /// Valeur dans l'unité du domaine, ou motif de rejet.
    pub fn decode(&self, raw: u16) -> Decoded {
        if raw == SENTINEL || (raw == 0 && self.zero_is_sentinel) {
            return Decoded::Sentinel;
        }
        let value = self.conversion.apply(raw);
        let (low, high) = self.range;
        if value < low || value > high {
            Decoded::OutOfRange(value)
        } else {
            Decoded::Value(value)
        }
    }
}

const TEMPERATURE: Sensor = Sensor {
    id: "S01",
    quantity: "temperature_c",
    address: 0,
    unit: "°C",
    conversion: Conversion::Scale(100.0),
    range: (-10.0, 60.0),
    sigma: 0.2,
    period_s: MINUTE,
    zero_is_sentinel: true,
    max_rate: Some(0.5 / MINUTE),
    frozen_check: true,
};

const OXYGEN: Sensor = Sensor {
    id: "S04",
    quantity: "o2_mg_l",
    address: 3,
    unit: "mg/L",
    conversion: Conversion::Scale(100.0),
    range: (0.0, 20.0),
    // ±2 % de la pleine échelle (20 mg/L).
    sigma: 0.4,
    period_s: MINUTE,
    zero_is_sentinel: false,
    max_rate: Some(1.0 / MINUTE),
    frozen_check: true,
};

/// S01, température de l'eau n°1, en 0,01 °C.
pub const S01: Sensor = TEMPERATURE;

/// S02, température de l'eau n°2 (redondante), en 0,1 °F.
pub const S02: Sensor = Sensor {
    id: "S02",
    address: 1,
    conversion: Conversion::DeciFahrenheitToCelsius,
    // En °F, le zéro brut vaut −17,8 °C : hors plage, pas une sentinelle.
    zero_is_sentinel: false,
    ..TEMPERATURE
};

/// S03, pH, en 0,01.
pub const S03: Sensor = Sensor {
    id: "S03",
    quantity: "ph",
    address: 2,
    unit: "",
    conversion: Conversion::Scale(100.0),
    range: (0.0, 14.0),
    sigma: 0.1,
    period_s: MINUTE,
    zero_is_sentinel: true,
    max_rate: Some(0.2 / MINUTE),
    frozen_check: true,
};

/// S04, O₂ dissous n°1, en 0,01 mg/L.
pub const S04: Sensor = OXYGEN;

/// S05, O₂ dissous n°2 (redondante), en 0,01 mg/L.
pub const S05: Sensor = Sensor {
    id: "S05",
    address: 4,
    ..OXYGEN
};

/// S06, salinité, en 0,1 ‰.
pub const S06: Sensor = Sensor {
    id: "S06",
    quantity: "salinity_ppt",
    address: 5,
    unit: "‰",
    conversion: Conversion::Scale(10.0),
    range: (0.0, 50.0),
    // ±1 % de la valeur, soit environ 0,35 ‰ en eau de mer.
    sigma: 0.35,
    period_s: 5.0 * MINUTE,
    zero_is_sentinel: false,
    max_rate: Some(1.0 / (5.0 * MINUTE)),
    frozen_check: true,
};

/// S08, ammoniaque, en 0,001 mg/L. Acquisition adaptative (voir `schedule`).
pub const S08: Sensor = Sensor {
    id: "S08",
    quantity: "nh3_mg_l",
    address: 6,
    unit: "mg/L",
    conversion: Conversion::Scale(1000.0),
    range: (0.0, 10.0),
    sigma: 0.005,
    period_s: 6.0 * HOUR,
    zero_is_sentinel: false,
    max_rate: None,
    // Analyseur colorimétrique : une valeur toutes les 6 h, la constance est normale.
    frozen_check: false,
};

/// S13, débit de circulation, en 0,1 L/min.
pub const S13: Sensor = Sensor {
    id: "S13",
    quantity: "flow_l_min",
    address: 7,
    unit: "L/min",
    conversion: Conversion::Scale(10.0),
    range: (0.0, 200.0),
    sigma: 6.0,
    period_s: MINUTE,
    zero_is_sentinel: false,
    max_rate: None,
    frozen_check: false,
};

/// S18, consommation électrique, en W.
pub const S18: Sensor = Sensor {
    id: "S18",
    quantity: "power_w",
    address: 8,
    unit: "W",
    conversion: Conversion::Scale(1.0),
    range: (0.0, 3000.0),
    sigma: 60.0,
    period_s: MINUTE,
    zero_is_sentinel: false,
    max_rate: None,
    frozen_check: false,
};

/// S19, niveau de réactif pH, en 0,1 %.
pub const S19: Sensor = Sensor {
    id: "S19",
    quantity: "reagent_pct",
    address: 9,
    unit: "%",
    conversion: Conversion::Scale(10.0),
    range: (0.0, 100.0),
    sigma: 5.0,
    period_s: HOUR,
    zero_is_sentinel: false,
    max_rate: None,
    frozen_check: false,
};

/// Tous les capteurs de la carte Modbus v1, dans l'ordre des adresses.
pub const SENSORS: [Sensor; 10] = [S01, S02, S03, S04, S05, S06, S08, S13, S18, S19];

#[cfg(test)]
mod tests {
    use super::*;

    fn value(decoded: Decoded) -> f64 {
        match decoded {
            Decoded::Value(v) => v,
            other => panic!("valeur attendue, obtenu {other:?}"),
        }
    }

    fn assert_close(actual: Decoded, expected: f64) {
        let actual = value(actual);
        assert!((actual - expected).abs() < 1e-9, "{actual} ≠ {expected}");
    }

    #[test]
    fn carte_modbus_v1() {
        let addresses: Vec<u16> = SENSORS.iter().map(|s| s.address).collect();
        assert_eq!(addresses, (0..10).collect::<Vec<_>>());
        let ids: Vec<&str> = SENSORS.iter().map(|s| s.id).collect();
        assert_eq!(
            ids,
            [
                "S01", "S02", "S03", "S04", "S05", "S06", "S08", "S13", "S18", "S19"
            ]
        );
        assert_eq!(S01.quantity, S02.quantity);
        assert_eq!(S04.quantity, S05.quantity);
    }

    #[test]
    fn conversions_des_dix_capteurs() {
        assert_close(S01.decode(2412), 24.12);
        assert_close(S02.decode(770), 25.0);
        assert_close(S03.decode(820), 8.2);
        assert_close(S04.decode(680), 6.8);
        assert_close(S05.decode(681), 6.81);
        assert_close(S06.decode(350), 35.0);
        assert_close(S08.decode(12), 0.012);
        assert_close(S13.decode(1205), 120.5);
        assert_close(S18.decode(450), 450.0);
        assert_close(S19.decode(875), 87.5);
    }

    #[test]
    fn dixiemes_de_fahrenheit_vers_celsius() {
        assert_close(S02.decode(320), 0.0);
        assert_close(S02.decode(1400), 60.0);
        assert_close(S02.decode(788), 26.0);
    }

    #[test]
    fn sentinelle_maximum_d_echelle() {
        for sensor in SENSORS {
            assert_eq!(sensor.decode(SENTINEL), Decoded::Sentinel, "{}", sensor.id);
        }
    }

    #[test]
    fn zero_exact_sentinelle_seulement_si_la_grandeur_ne_peut_etre_nulle() {
        assert_eq!(S01.decode(0), Decoded::Sentinel);
        assert_eq!(S03.decode(0), Decoded::Sentinel);
        assert_eq!(S04.decode(0), Decoded::Value(0.0));
        assert_eq!(S13.decode(0), Decoded::Value(0.0));
        assert!(matches!(S02.decode(0), Decoded::OutOfRange(_)));
    }

    #[test]
    fn hors_plage_du_capteur() {
        assert!(matches!(S01.decode(6001), Decoded::OutOfRange(v) if (v - 60.01).abs() < 1e-9));
        assert_close(S01.decode(6000), 60.0);
        assert!(matches!(S03.decode(1401), Decoded::OutOfRange(_)));
        assert!(matches!(S04.decode(2001), Decoded::OutOfRange(_)));
        assert!(matches!(S19.decode(1001), Decoded::OutOfRange(_)));
        // −10 °C en °F : 14 °F, soit 140 dixièmes ; en dessous, hors plage.
        assert!(matches!(S02.decode(139), Decoded::OutOfRange(_)));
    }
}
