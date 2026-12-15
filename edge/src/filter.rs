//! P3 et P4 : filtre médian puis moyenne glissante (rapport data §4.4).
//!
//! Le médian élimine les valeurs aberrantes isolées, la moyenne lisse ensuite le bruit. Les deux
//! fenêtres ne reçoivent que des valeurs utilisables : une mesure INVALIDE laisse un trou, et les
//! filtres reprennent proprement avec les valeurs disponibles.

use std::collections::VecDeque;

/// Taille de fenêtre du médian (P3) et de la moyenne glissante (P4).
pub const WINDOW: usize = 5;

/// Fenêtre glissante des `capacity` dernières valeurs.
#[derive(Debug, Clone)]
struct Window {
    values: VecDeque<f64>,
    capacity: usize,
}

impl Window {
    fn new(capacity: usize) -> Self {
        assert!(capacity > 0, "fenêtre vide");
        Self {
            values: VecDeque::with_capacity(capacity),
            capacity,
        }
    }

    fn push(&mut self, value: f64) {
        if self.values.len() == self.capacity {
            self.values.pop_front();
        }
        self.values.push_back(value);
    }
}

/// P3 : médian sur les `k` dernières valeurs (moins tant que la fenêtre n'est pas pleine).
#[derive(Debug, Clone)]
pub struct MedianFilter(Window);

impl MedianFilter {
    pub fn new(k: usize) -> Self {
        Self(Window::new(k))
    }

    /// Ajoute une valeur et renvoie la médiane courante.
    pub fn push(&mut self, value: f64) -> f64 {
        self.0.push(value);
        let mut sorted: Vec<f64> = self.0.values.iter().copied().collect();
        sorted.sort_by(f64::total_cmp);
        let n = sorted.len();
        if n % 2 == 1 {
            sorted[n / 2]
        } else {
            (sorted[n / 2 - 1] + sorted[n / 2]) / 2.0
        }
    }
}

/// P4 : moyenne glissante (filtre FIR) sur les `n` dernières valeurs.
#[derive(Debug, Clone)]
pub struct MovingAverage(Window);

impl MovingAverage {
    pub fn new(n: usize) -> Self {
        Self(Window::new(n))
    }

    /// Ajoute une valeur et renvoie la moyenne courante.
    pub fn push(&mut self, value: f64) -> f64 {
        self.0.push(value);
        self.0.values.iter().sum::<f64>() / self.0.values.len() as f64
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn medians(values: &[f64]) -> Vec<f64> {
        let mut f = MedianFilter::new(WINDOW);
        values.iter().map(|&v| f.push(v)).collect()
    }

    #[test]
    fn median_elimine_un_pic_isole() {
        let out = medians(&[26.0, 26.1, 26.0, 26.1, 26.0, 40.0, 26.1, 26.0]);
        assert!(out[4..].iter().all(|&v| v < 26.2), "{out:?}");
    }

    #[test]
    fn median_elimine_deux_aberrations_consecutives() {
        let out = medians(&[26.0, 26.1, 26.0, 26.1, 26.0, 40.0, 41.0, 26.1, 26.0]);
        assert!(out[4..].iter().all(|&v| v < 26.2), "{out:?}");
    }

    #[test]
    fn median_suit_un_vrai_changement_de_niveau() {
        let out = medians(&[26.0, 26.0, 26.0, 26.0, 26.0, 28.0, 28.0, 28.0]);
        assert_eq!(out.last(), Some(&28.0));
    }

    #[test]
    fn median_fenetre_incomplete() {
        assert_eq!(medians(&[3.0]), [3.0]);
        assert_eq!(medians(&[3.0, 1.0]), [3.0, 2.0]);
        assert_eq!(medians(&[3.0, 1.0, 2.0]), [3.0, 2.0, 2.0]);
    }

    #[test]
    fn moyenne_glissante_sur_cinq_points() {
        let mut f = MovingAverage::new(WINDOW);
        let out: Vec<f64> = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
            .iter()
            .map(|&v| f.push(v))
            .collect();
        assert_eq!(out, [1.0, 1.5, 2.0, 2.5, 3.0, 4.0]);
    }

    #[test]
    fn moyenne_reprend_proprement_apres_un_trou() {
        // Le trou n'est simplement pas poussé : la sortie reste la moyenne des valeurs reçues.
        let mut f = MovingAverage::new(WINDOW);
        for v in [10.0, 10.0, 10.0] {
            f.push(v);
        }
        assert_eq!(f.push(10.0), 10.0);
        assert!(f.push(f64::from(11)).is_finite());
    }
}
