// Éléments d'affichage partagés par les pages : en-tête de page, état vide, badges d'état, de
// présence et de qualité, valeur d'une grandeur. Les couleurs viennent de la charte (index.css).

import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import type { Presence, TankState } from './realtime.ts'
import {
  type Aggregate,
  displayedValue,
  formatNumber,
  formatSimTime,
  type Quality,
  QUALITY_LABELS,
  quantityInfo,
  type StateLevel,
  STATE_LABELS,
} from './report.ts'

/** Niveau d'état du bassin, ou « Hors ligne » quand le contrôleur ne répond plus. */
export function StateBadge({ tank }: { tank: TankState }) {
  if (tank.presence && !tank.presence.online) {
    return <span className="badge state-offline">Hors ligne</span>
  }
  const level: StateLevel | undefined = tank.report?.state.level
  if (!level) return <span className="badge state-unknown">Inconnu</span>
  return <span className={`badge state-${level.toLowerCase()}`}>{STATE_LABELS[level]}</span>
}

export function DegradedBadge() {
  return (
    <span className="badge degraded" title="Couverture de surveillance réduite (EX-A08)">
      Couverture dégradée
    </span>
  )
}

export function PresenceText({ presence }: { presence: Presence | null }) {
  if (!presence) return <span className="presence unknown">Présence inconnue</span>
  const since = formatSimTime(presence.since)
  if (presence.online) {
    return <span className="presence online">En ligne depuis {since}</span>
  }
  const cause = presence.reason === 'timeout' ? 'plus de rapport depuis 15 min' : 'déconnecté'
  return (
    <span className="presence offline">
      Hors ligne depuis {since} ({cause})
    </span>
  )
}

export function QualityBadge({ quality, reason }: { quality: Quality; reason?: string }) {
  return (
    <span className={`badge quality-${quality.toLowerCase()}`} title={reason}>
      {quality === 'SUSPECTE' && '⚠ '}
      {QUALITY_LABELS[quality]}
    </span>
  )
}

/**
 * Valeur moyenne d'une grandeur sur la fenêtre. Une valeur absente ou invalide est montrée comme
 * manquante, jamais remplacée ni masquée (EX-D08).
 */
export function AggregateValue({ quantity, aggregate }: { quantity: string; aggregate?: Aggregate }) {
  const info = quantityInfo(quantity)
  const value = displayedValue(aggregate)
  if (value === null) {
    return <span className="measure missing">Valeur manquante</span>
  }
  const quality = aggregate?.quality ?? 'VALIDE'
  return (
    <span className={`measure quality-${quality.toLowerCase()}`}>
      {formatNumber(value, info.digits)}
      {info.unit && <span className="unit"> {info.unit}</span>}
    </span>
  )
}

/** Bandeau de connexion au serveur de parc, affiché tant que le temps réel n'est pas établi. */
export function ConnectionBanner({ connection }: { connection: 'connecting' | 'open' | 'closed' }) {
  if (connection === 'open') return null
  return (
    <p className="banner" role="alert">
      {connection === 'closed'
        ? 'Connexion temps réel perdue avec le serveur de parc. Reconnexion en cours… Les valeurs affichées peuvent être périmées.'
        : 'Connexion au serveur de parc…'}
    </p>
  )
}

/**
 * En-tête commun à toutes les pages : lien de retour éventuel, titre et ses badges, ligne de
 * contexte en dessous, et à droite une information ou une action propre à la page.
 */
export function PageHeader({
  title,
  badges,
  subtitle,
  aside,
  back,
}: {
  title: ReactNode
  badges?: ReactNode
  subtitle?: ReactNode
  aside?: ReactNode
  back?: { to: string; label: string }
}) {
  return (
    <header className="page-header">
      {back && (
        <Link className="breadcrumb" to={back.to}>
          ← {back.label}
        </Link>
      )}
      <div className="page-title">
        <h1>{title}</h1>
        {badges}
      </div>
      {aside && <div className="page-aside">{aside}</div>}
      {subtitle && <p className="page-subtitle">{subtitle}</p>}
    </header>
  )
}

/** Titre de section, avec à droite une précision (fenêtre du rapport, nombre d'éléments…). */
export function SectionHeader({ title, aside }: { title: ReactNode; aside?: ReactNode }) {
  return (
    <header className="section-header">
      <h2>{title}</h2>
      {aside && <span className="section-aside">{aside}</span>}
    </header>
  )
}

/** Liste ou tableau vide : même encadré partout. */
export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>
}
