//! P6a : fusion compétitive des sondes redondantes T et O₂ (rapport data §4.5).
//!
//! La valeur retenue est la moyenne des sondes pondérée par l'inverse de leur variance. Le même
//! calcul donne un test de cohérence : si les sondes s'écartent de plus de 3σ, elles sont toutes
//! incohérentes, sans qu'on sache laquelle est fausse.

/// Seuil du test de cohérence, en écarts-types.
pub const COHERENCE_SIGMAS: f64 = 3.0;

/// Une estimation et son écart-type.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Estimate {
    pub value: f64,
    pub sigma: f64,
}

/// Moyenne pondérée par l'inverse de la variance. `None` si aucune estimation.
pub fn inverse_variance(estimates: &[Estimate]) -> Option<Estimate> {
    if estimates.is_empty() {
        return None;
    }
    let weights: Vec<f64> = estimates
        .iter()
        .map(|e| 1.0 / (e.sigma * e.sigma))
        .collect();
    let total: f64 = weights.iter().sum();
    let value = estimates
        .iter()
        .zip(&weights)
        .map(|(e, w)| e.value * w)
        .sum::<f64>()
        / total;
    Some(Estimate {
        value,
        sigma: 1.0 / total.sqrt(),
    })
}

/// Vrai si deux estimations s'écartent plus que leur imprécision ne l'explique.
pub fn incoherent(a: Estimate, b: Estimate) -> bool {
    let sigma = (a.sigma * a.sigma + b.sigma * b.sigma).sqrt();
    (a.value - b.value).abs() > COHERENCE_SIGMAS * sigma
}

/// Vrai si au moins une paire d'estimations est incohérente.
pub fn any_incoherent(estimates: &[Estimate]) -> bool {
    estimates
        .iter()
        .enumerate()
        .any(|(i, &a)| estimates[i + 1..].iter().any(|&b| incoherent(a, b)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn t(value: f64) -> Estimate {
        Estimate { value, sigma: 0.2 }
    }

    #[test]
    fn deux_sondes_de_meme_precision() {
        let f = inverse_variance(&[t(26.0), t(26.2)]).unwrap();
        assert!((f.value - 26.1).abs() < 1e-9);
        // ±0,2 °C chacune → ±0,14 °C combinées (rapport data §4.5).
        assert!((f.sigma - 0.2 / 2f64.sqrt()).abs() < 1e-9);
        assert!((f.sigma - 0.141).abs() < 1e-3);
    }

    #[test]
    fn la_sonde_la_plus_precise_pese_davantage() {
        let precise = Estimate {
            value: 10.0,
            sigma: 0.1,
        };
        let imprecise = Estimate {
            value: 20.0,
            sigma: 0.3,
        };
        let f = inverse_variance(&[precise, imprecise]).unwrap();
        assert!((f.value - 11.0).abs() < 1e-9);
    }

    #[test]
    fn une_seule_sonde() {
        assert_eq!(inverse_variance(&[t(26.0)]), Some(t(26.0)));
        assert_eq!(inverse_variance(&[]), None);
    }

    #[test]
    fn coherence_a_trois_sigmas() {
        // σ de l'écart : √(0,2² + 0,2²) ≈ 0,283 ; seuil ≈ 0,849 °C.
        assert!(!incoherent(t(26.0), t(26.8)));
        assert!(incoherent(t(26.0), t(26.9)));
        assert!(any_incoherent(&[t(26.0), t(24.0)]));
        assert!(!any_incoherent(&[t(26.0)]));
    }
}
