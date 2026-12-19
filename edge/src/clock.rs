//! P5 : horloge simulée et horodatage à la source.
//!
//! Le simulateur publie sur `orca/sim/clock/{tank}` (QoS 1, *retained*) une référence
//! `{"real_epoch", "sim_epoch", "factor"}` : `sim_now = sim_epoch + (real_now − real_epoch) × factor`.
//!
//! À la réception d'une référence, le contrôleur calcule une seule fois le temps simulé de cet
//! instant (le message étant *retained*, il peut dater de plusieurs heures), puis l'extrapole
//! avec une horloge monotone (`Instant`). Les horodatages ne lisent jamais l'heure système.
//!
//! Avant toute référence, le temps avance au facteur 1 depuis le démarrage et les horodatages
//! sont marqués non synchronisés (règle P7 n°7). Un horodatage synchronisé qui recule est
//! rejeté : une série doit rester monotone (rapport data §4.2).

use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde::Deserialize;
use thiserror::Error;

/// Horloge du parc ; chaque contrôleur écoute celle de son bassin, `orca/sim/clock/{tank}`, que
/// l'API d'incidents du simulateur peut décaler ou couper pour ce seul bassin.
pub const CLOCK_TOPIC: &str = "orca/sim/clock";

/// Topic de l'horloge d'un bassin.
pub fn clock_topic(tank: &str) -> String {
    format!("{CLOCK_TOPIC}/{tank}")
}

/// Référence d'horloge publiée par le simulateur. Époques en secondes Unix (UTC).
#[derive(Debug, Clone, Copy, PartialEq, Deserialize)]
pub struct ClockRef {
    pub real_epoch: f64,
    pub sim_epoch: f64,
    pub factor: f64,
}

#[derive(Debug, Error, PartialEq)]
pub enum ClockError {
    #[error("message d'horloge invalide : {0}")]
    Invalid(String),
}

impl ClockRef {
    pub fn parse(payload: &[u8]) -> Result<Self, ClockError> {
        let r: ClockRef =
            serde_json::from_slice(payload).map_err(|e| ClockError::Invalid(e.to_string()))?;
        if ![r.real_epoch, r.sim_epoch, r.factor]
            .iter()
            .all(|v| v.is_finite())
            || r.factor <= 0.0
        {
            return Err(ClockError::Invalid(
                "valeurs non finies ou facteur ≤ 0".into(),
            ));
        }
        Ok(r)
    }

    /// Temps simulé à l'instant réel `real_now` (secondes Unix).
    pub fn sim_at(&self, real_now: f64) -> f64 {
        self.sim_epoch + (real_now - self.real_epoch) * self.factor
    }
}

/// Heure système en secondes Unix : lue une seule fois par référence d'horloge reçue.
pub fn wall_now() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or(Duration::ZERO)
        .as_secs_f64()
}

/// Un instant en temps simulé, secondes Unix.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Timestamp {
    pub at: f64,
    /// Faux tant qu'aucune référence `orca/sim/clock` n'a été reçue.
    pub synced: bool,
}

#[derive(Debug, Error, PartialEq)]
#[error("horodatage non monotone : {at} < {last}")]
pub struct Backwards {
    pub at: f64,
    pub last: f64,
}

/// Point d'ancrage : temps simulé `sim` à l'instant monotone `instant`, qui avance de `factor`
/// secondes simulées par seconde réelle.
#[derive(Debug, Clone, Copy)]
struct Anchor {
    instant: Instant,
    sim: f64,
    factor: f64,
}

impl Anchor {
    fn at(&self, now: Instant) -> f64 {
        self.sim + now.saturating_duration_since(self.instant).as_secs_f64() * self.factor
    }
}

#[derive(Debug, Clone)]
pub struct SimClock {
    anchor: Anchor,
    synced: bool,
    /// Dernier horodatage synchronisé délivré, pour garantir la monotonie.
    last: Option<f64>,
}

impl SimClock {
    /// Horloge non synchronisée : facteur 1, partant de `wall_at_start` à l'instant `start`.
    pub fn unsynced(start: Instant, wall_at_start: f64) -> Self {
        Self {
            anchor: Anchor {
                instant: start,
                sim: wall_at_start,
                factor: 1.0,
            },
            synced: false,
            last: None,
        }
    }

    pub fn is_synced(&self) -> bool {
        self.synced
    }

    /// Applique une référence reçue à l'instant monotone `received`, l'heure système valant
    /// alors `wall_at_reception`.
    pub fn sync(&mut self, r: ClockRef, received: Instant, wall_at_reception: f64) {
        self.anchor = Anchor {
            instant: received,
            sim: r.sim_at(wall_at_reception),
            factor: r.factor,
        };
        self.synced = true;
    }

    /// Temps simulé courant, sans contrôle de monotonie (échéancier).
    pub fn now(&self, now: Instant) -> f64 {
        self.anchor.at(now)
    }

    /// Horodatage d'une mesure acquise à `now`. Rejeté s'il recule par rapport au précédent
    /// horodatage synchronisé.
    pub fn stamp(&mut self, now: Instant) -> Result<Timestamp, Backwards> {
        let at = self.anchor.at(now);
        if !self.synced {
            return Ok(Timestamp { at, synced: false });
        }
        if let Some(last) = self.last
            && at < last
        {
            return Err(Backwards { at, last });
        }
        self.last = Some(at);
        Ok(Timestamp { at, synced: true })
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn horloge_propre_a_chaque_bassin() {
        assert_eq!(clock_topic("a1"), "orca/sim/clock/a1");
    }

    use super::*;

    const T0: f64 = 1_764_590_400.0;

    fn secs(s: f64) -> Duration {
        Duration::from_secs_f64(s)
    }

    #[test]
    fn lecture_du_message_du_simulateur() {
        let r = ClockRef::parse(br#"{"real_epoch": 100.0, "sim_epoch": 1000.0, "factor": 600}"#)
            .unwrap();
        assert_eq!(r.sim_at(100.0), 1000.0);
        assert_eq!(r.sim_at(101.0), 1600.0);
        assert!(ClockRef::parse(b"{}").is_err());
        assert!(ClockRef::parse(br#"{"real_epoch": 1, "sim_epoch": 1, "factor": 0}"#).is_err());
    }

    #[test]
    fn non_synchronisee_avant_la_premiere_horloge() {
        let start = Instant::now();
        let mut clock = SimClock::unsynced(start, T0);
        let ts = clock.stamp(start + secs(10.0)).unwrap();
        assert!(!ts.synced);
        assert!((ts.at - (T0 + 10.0)).abs() < 1e-6);
    }

    #[test]
    fn extrapolation_monotone_au_facteur_de_l_horloge() {
        let start = Instant::now();
        let mut clock = SimClock::unsynced(start, T0);
        // Message retained publié 30 s réelles avant sa réception, facteur 600.
        let r = ClockRef {
            real_epoch: T0 - 30.0,
            sim_epoch: T0,
            factor: 600.0,
        };
        clock.sync(r, start, T0);
        let ts = clock.stamp(start + secs(2.0)).unwrap();
        assert!(ts.synced);
        assert!((ts.at - (T0 + 30.0 * 600.0 + 2.0 * 600.0)).abs() < 1e-3);
    }

    #[test]
    fn un_horodatage_qui_recule_est_rejete() {
        let start = Instant::now();
        let mut clock = SimClock::unsynced(start, T0);
        let r = ClockRef {
            real_epoch: T0,
            sim_epoch: T0,
            factor: 1.0,
        };
        clock.sync(r, start, T0);
        clock.stamp(start + secs(100.0)).unwrap();
        // Le simulateur redémarre : nouvelle référence plus en arrière.
        let r = ClockRef {
            real_epoch: T0,
            sim_epoch: T0 - 3600.0,
            factor: 1.0,
        };
        clock.sync(r, start + secs(100.0), T0 + 100.0);
        let err = clock.stamp(start + secs(101.0)).unwrap_err();
        assert!(err.at < err.last);
        // Il repasse devant le dernier horodatage : accepté de nouveau.
        assert!(clock.stamp(start + secs(3700.0)).is_ok());
    }

    #[test]
    fn premiere_synchronisation_peut_partir_en_arriere() {
        // Les horodatages provisoires ne comptent pas pour la monotonie.
        let start = Instant::now();
        let mut clock = SimClock::unsynced(start, T0);
        clock.stamp(start + secs(10.0)).unwrap();
        let r = ClockRef {
            real_epoch: T0,
            sim_epoch: T0 - 86_400.0,
            factor: 1.0,
        };
        clock.sync(r, start + secs(10.0), T0 + 10.0);
        assert!(clock.stamp(start + secs(11.0)).unwrap().synced);
    }

    #[test]
    fn format_iso8601_millisecondes() {
        let ts = Timestamp {
            at: T0 + 0.25,
            synced: true,
        };
        assert_eq!(crate::report::iso8601(ts.at), "2025-12-01T12:00:00.250Z");
    }
}
