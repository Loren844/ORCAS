// Client de l'API du serveur de parc (docs/contracts/fog-api.md).

export interface MeasurementValue {
  /** `null` : capteur en défaut (sentinelle). */
  value: number | null
  unit: string
  sensor: string
  /** ISO 8601 UTC, temps simulé. */
  timestamp: string
}

export interface Tank {
  id: string
  label: string | null
  profile: string
  /** Dernière mesure par grandeur (`temperature`…). */
  measurements: Record<string, MeasurementValue>
}

const API_BASE = '/api'

export async function fetchTanks(signal?: AbortSignal): Promise<Tank[]> {
  const response = await fetch(`${API_BASE}/tanks`, { signal })
  if (!response.ok) {
    throw new Error(`GET /tanks : ${response.status} ${response.statusText}`)
  }
  return (await response.json()) as Tank[]
}
