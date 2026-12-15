// Rapport de bassin (docs/contracts/rapport-de-bassin.schema.json) et libellés pour l'affichage.

export type Quality = 'VALIDE' | 'SUSPECTE' | 'INTERPOLEE' | 'INVALIDE'
export type StateLevel = 'NOMINAL' | 'SURVEILLANCE' | 'ALERTE' | 'CRITIQUE'
export type DeviceStatus = 'OK' | 'SUSPECT' | 'DEFAILLANT' | 'MAINTENANCE'

export interface Aggregate {
  /** `null` : aucune valeur retenue sur la fenêtre. */
  mean: number | null
  min: number | null
  max: number | null
  std: number | null
  n_valid: number
  n_rejected: number
  quality: Quality
  /** Motif de la qualité (règle P7 appliquée). */
  reason?: string
}

export interface Diagnostic {
  device: string
  status: DeviceStatus
  detail?: string
}

export interface CommandEntry {
  id: string
  actuator: string
  origin?: 'REGULATION' | 'OPERATEUR'
  result: 'accepted' | 'clipped' | 'refused'
  reason?: string
  at: string
}

export interface TankReport {
  schema_version: 1
  identity: {
    site: string
    tank: string
    config_version: number
    seq?: number
    boot_id?: string
  }
  window: { start: string; end: string; clock_synced: boolean }
  /** Clé : grandeur (`temperature_c`, `ph`…). */
  aggregates: Record<string, Aggregate>
  state: { level: StateLevel; degraded: boolean; mode?: 'AUTO' | 'MANUEL' }
  diagnostics: Diagnostic[]
  local_model: Record<string, { residual: number; sigma: number }>
  commands: CommandEntry[]
}

export interface QuantityInfo {
  label: string
  unit: string
  digits: number
}

/** Grandeurs du contrat (docs/contracts/README.md), dans l'ordre d'affichage. */
export const QUANTITIES: Record<string, QuantityInfo> = {
  temperature_c: { label: 'Température', unit: '°C', digits: 1 },
  ph: { label: 'pH', unit: '', digits: 2 },
  o2_mg_l: { label: 'O₂ dissous', unit: 'mg/L', digits: 1 },
  salinity_ppt: { label: 'Salinité', unit: '‰', digits: 1 },
  nh3_mg_l: { label: 'Ammoniaque', unit: 'mg/L', digits: 3 },
  flow_l_min: { label: 'Débit', unit: 'L/min', digits: 0 },
  power_w: { label: 'Consommation', unit: 'W', digits: 0 },
  reagent_pct: { label: 'Réactif pH', unit: '%', digits: 0 },
}

/** Grandeurs montrées sur la carte d'un bassin dans la vue parc. */
export const KEY_QUANTITIES = ['temperature_c', 'ph', 'o2_mg_l', 'salinity_ppt']

export function quantityInfo(key: string): QuantityInfo {
  return QUANTITIES[key] ?? { label: key, unit: '', digits: 2 }
}

/** Grandeurs du rapport, connues d'abord dans l'ordre de `QUANTITIES`, puis les autres. */
export function orderedQuantities(aggregates: Record<string, Aggregate>): string[] {
  const known = Object.keys(QUANTITIES).filter((k) => k in aggregates)
  const others = Object.keys(aggregates)
    .filter((k) => !(k in QUANTITIES))
    .sort()
  return [...known, ...others]
}

export const QUALITY_LABELS: Record<Quality, string> = {
  VALIDE: 'Valide',
  SUSPECTE: 'Suspecte',
  INTERPOLEE: 'Interpolée',
  INVALIDE: 'Invalide',
}

export const STATE_LABELS: Record<StateLevel, string> = {
  NOMINAL: 'Nominal',
  SURVEILLANCE: 'Surveillance',
  ALERTE: 'Alerte',
  CRITIQUE: 'Critique',
}

export const DEVICE_LABELS: Record<DeviceStatus, string> = {
  OK: 'OK',
  SUSPECT: 'Suspect',
  DEFAILLANT: 'Défaillant',
  MAINTENANCE: 'Maintenance',
}

export const PROFILES: Record<string, string> = {
  A: 'Récifal tropical',
  B: 'Eau douce tropicale',
  C: 'Tempéré méditerranéen',
}

/**
 * Une valeur affichable : une moyenne existe et la qualité n'est pas `INVALIDE` (rapport data
 * §5.1 : une mesure invalide n'est pas affichée). Sinon, la valeur est montrée comme manquante,
 * jamais masquée (EX-D08).
 */
export function displayedValue(aggregate: Aggregate | undefined): number | null {
  if (!aggregate || aggregate.quality === 'INVALIDE') return null
  return aggregate.mean
}

export function formatNumber(value: number, digits: number): string {
  return value.toLocaleString('fr-FR', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

const timeFormat = new Intl.DateTimeFormat('fr-FR', {
  day: '2-digit',
  month: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
})

/** Horodatage en temps simulé (ISO 8601 UTC), affiché dans le fuseau du navigateur. */
export function formatSimTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : timeFormat.format(date)
}
