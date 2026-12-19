// Libellés et mises en forme des alertes et des commandes.

import type { CommandStatus, CommandValue, Severity } from './api.ts'
import { formatNumber, quantityInfo } from './report.ts'

export const SEVERITY_LABELS: Record<Severity, string> = {
  critique: 'Critique',
  majeure: 'Majeure',
  information: 'Information',
}

export const SEVERITY_ORDER: Severity[] = ['critique', 'majeure', 'information']

export const ACTUATOR_LABELS: Record<string, string> = {
  A01: 'Chauffage',
  A02: 'Groupe froid',
  A03: 'Aérateur',
  A04: 'Pompe de circulation',
  A05: 'Injecteur pH',
  A06: 'Éclairage',
}

/** Cause lisible : `quality:ph` → « Qualité pH », `presence` → « Présence du contrôleur »… */
export function causeLabel(cause: string): string {
  const [kind, subject] = cause.split(':', 2)
  const what = subject ? (ACTUATOR_LABELS[subject] ?? quantityInfo(subject).label) : ''
  switch (kind) {
    case 'presence':
      return 'Présence du contrôleur'
    case 'quality':
      return `Qualité ${what}`
    case 'threshold':
      return `Seuil ${what}`
    case 'actuator':
      return `Actionneur ${subject ?? ''} ${what}`.trim()
    default:
      return subject ? `${kind} ${what}` : kind
  }
}

export const COMMAND_STATUS_LABELS: Record<CommandStatus, string> = {
  pending: 'En attente du contrôleur…',
  accepted: 'Acceptée',
  clipped: 'Écrêtée',
  refused: 'Refusée',
  expired: 'Expirée sans réponse',
  failed: 'Non envoyée',
}

export function formatValue(value: CommandValue): string {
  if (value === null) return 'auto'
  if (typeof value === 'boolean') return value ? 'marche' : 'arrêt'
  return formatNumber(value, 1)
}
