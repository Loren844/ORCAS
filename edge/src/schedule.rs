//! P2 : échéancier d'acquisition, en temps simulé.
//!
//! Chaque capteur est lu à sa période propre (carte Modbus). L'ammoniaque S08 suit une politique
//! adaptative : 6 h en nominal, une lecture 2 h après chaque nourrissage déclaré, et toutes les
//! heures tant que la dernière valeur dépasse le seuil de surveillance.

use crate::acl::Sensor;

const HOUR: f64 = 3600.0;

/// Politique adaptative : période nominale, période resserrée au-dessus d'un seuil, et lecture
/// différée après un événement déclaré.
#[derive(Debug, Clone, PartialEq)]
pub struct Adaptive {
    pub nominal_s: f64,
    pub watch_s: f64,
    /// Seuil de surveillance ; `None` tant que la configuration ne le fournit pas.
    pub watch_threshold: Option<f64>,
    pub event_delay_s: f64,
}

impl Adaptive {
    /// Politique de S08 (issue #7).
    pub fn ammonia(watch_threshold: Option<f64>) -> Self {
        Self {
            nominal_s: 6.0 * HOUR,
            watch_s: HOUR,
            watch_threshold,
            event_delay_s: 2.0 * HOUR,
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum Policy {
    Fixed(f64),
    Adaptive(Adaptive),
}

#[derive(Debug, Clone)]
struct Entry {
    policy: Policy,
    last_read: Option<f64>,
    last_value: Option<f64>,
    /// Événements déclarés (temps simulé) dont la lecture différée n'a pas encore eu lieu.
    events: Vec<f64>,
}

impl Entry {
    fn next_due(&self) -> f64 {
        let Some(last) = self.last_read else {
            return f64::NEG_INFINITY;
        };
        match &self.policy {
            Policy::Fixed(period) => last + period,
            Policy::Adaptive(a) => {
                let above = matches!(
                    (self.last_value, a.watch_threshold),
                    (Some(v), Some(th)) if v > th
                );
                let periodic = last + if above { a.watch_s } else { a.nominal_s };
                self.events
                    .iter()
                    .map(|e| e + a.event_delay_s)
                    .fold(periodic, f64::min)
            }
        }
    }
}

/// Échéancier des capteurs d'un bassin, indexés comme la liste passée à [`Schedule::new`].
#[derive(Debug, Clone)]
pub struct Schedule {
    entries: Vec<Entry>,
}

impl Schedule {
    pub fn new(policies: impl IntoIterator<Item = Policy>) -> Self {
        Self {
            entries: policies
                .into_iter()
                .map(|policy| Entry {
                    policy,
                    last_read: None,
                    last_value: None,
                    events: Vec::new(),
                })
                .collect(),
        }
    }

    /// Périodes de la carte Modbus ; S08 adaptatif avec le seuil de surveillance donné.
    pub fn for_sensors(sensors: &[Sensor], nh3_watch: Option<f64>) -> Self {
        Self::new(sensors.iter().map(|s| {
            if s.id == "S08" {
                Policy::Adaptive(Adaptive::ammonia(nh3_watch))
            } else {
                Policy::Fixed(s.period_s)
            }
        }))
    }

    /// Indices des capteurs à lire à l'instant `now`.
    pub fn due(&self, now: f64) -> Vec<usize> {
        (0..self.entries.len())
            .filter(|&i| self.entries[i].next_due() <= now)
            .collect()
    }

    /// Enregistre la lecture du capteur `index` à `now`, avec sa valeur si elle est utilisable.
    pub fn done(&mut self, index: usize, now: f64, value: Option<f64>) {
        let entry = &mut self.entries[index];
        // Période fixe : on cale la lecture suivante sur l'échéance, pas sur l'instant de lecture,
        // pour que le retard dû au pas de la boucle ne s'accumule pas.
        let due = entry.next_due();
        entry.last_read = Some(match entry.policy {
            Policy::Fixed(period) if due.is_finite() && now >= due && now - due < period => due,
            _ => now,
        });
        if value.is_some() {
            entry.last_value = value;
        }
        if let Policy::Adaptive(a) = &entry.policy {
            let delay = a.event_delay_s;
            entry.events.retain(|e| e + delay > now);
        }
    }

    /// Déclare un événement (nourrissage) pour les capteurs adaptatifs.
    #[allow(dead_code, reason = "aucun message ne déclare encore un nourrissage")]
    pub fn declare_event(&mut self, at: f64) {
        for entry in &mut self.entries {
            if matches!(entry.policy, Policy::Adaptive(_)) {
                entry.events.push(at);
            }
        }
    }

    /// Après un saut du temps simulé (synchronisation), tout capteur redevient dû.
    pub fn reset(&mut self) {
        for entry in &mut self.entries {
            entry.last_read = None;
            entry.events.clear();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::acl::{S01, S06, S08, SENSORS};

    const T0: f64 = 1_000_000.0;

    fn ammonia(threshold: Option<f64>) -> Schedule {
        Schedule::new([Policy::Adaptive(Adaptive::ammonia(threshold))])
    }

    #[test]
    fn tout_est_du_au_demarrage() {
        let s = Schedule::for_sensors(&SENSORS, None);
        assert_eq!(s.due(T0).len(), SENSORS.len());
    }

    #[test]
    fn periodes_propres() {
        let mut s = Schedule::for_sensors(&[S01, S06], None);
        s.done(0, T0, Some(26.0));
        s.done(1, T0, Some(35.0));
        assert!(s.due(T0 + 59.0).is_empty());
        assert_eq!(s.due(T0 + 60.0), [0]);
        assert_eq!(s.due(T0 + 300.0), [0, 1]);
    }

    #[test]
    fn le_retard_de_lecture_ne_s_accumule_pas() {
        let mut s = Schedule::for_sensors(&[S01], None);
        s.done(0, T0, Some(26.0));
        // Lue avec 20 s de retard : la suivante reste due à T0 + 120.
        s.done(0, T0 + 80.0, Some(26.0));
        assert!(s.due(T0 + 119.0).is_empty());
        assert_eq!(s.due(T0 + 120.0), [0]);
        // Un retard d'une période entière ou plus : on repart de l'instant de lecture.
        s.done(0, T0 + 400.0, Some(26.0));
        assert_eq!(s.due(T0 + 459.0), Vec::<usize>::new());
        assert_eq!(s.due(T0 + 460.0), [0]);
    }

    #[test]
    fn s08_six_heures_en_nominal() {
        let mut s = Schedule::for_sensors(&[S08], Some(0.02));
        s.done(0, T0, Some(0.01));
        assert!(s.due(T0 + 6.0 * HOUR - 1.0).is_empty());
        assert_eq!(s.due(T0 + 6.0 * HOUR), [0]);
    }

    #[test]
    fn s08_deux_heures_apres_un_nourrissage() {
        let mut s = ammonia(None);
        s.done(0, T0, Some(0.01));
        s.declare_event(T0 + HOUR);
        assert!(s.due(T0 + 3.0 * HOUR - 1.0).is_empty());
        assert_eq!(s.due(T0 + 3.0 * HOUR), [0]);
        s.done(0, T0 + 3.0 * HOUR, Some(0.015));
        // Le nourrissage est consommé : retour à 6 h après cette lecture.
        assert!(s.due(T0 + 9.0 * HOUR - 1.0).is_empty());
        assert_eq!(s.due(T0 + 9.0 * HOUR), [0]);
    }

    #[test]
    fn s08_toutes_les_heures_au_dessus_du_seuil() {
        let mut s = ammonia(Some(0.02));
        s.done(0, T0, Some(0.03));
        assert_eq!(s.due(T0 + HOUR), [0]);
        // Une lecture invalide ne fait pas oublier la dernière valeur utilisable.
        s.done(0, T0 + HOUR, None);
        assert_eq!(s.due(T0 + 2.0 * HOUR), [0]);
        s.done(0, T0 + 2.0 * HOUR, Some(0.015));
        assert!(s.due(T0 + 3.0 * HOUR).is_empty());
        assert_eq!(s.due(T0 + 8.0 * HOUR), [0]);
    }

    #[test]
    fn s08_sans_seuil_reste_a_six_heures() {
        let mut s = ammonia(None);
        s.done(0, T0, Some(5.0));
        assert!(s.due(T0 + HOUR).is_empty());
    }

    #[test]
    fn reset_apres_saut_du_temps() {
        let mut s = Schedule::for_sensors(&[S01], None);
        s.done(0, T0, Some(26.0));
        s.reset();
        assert_eq!(s.due(T0 - 86_400.0), [0]);
    }
}
