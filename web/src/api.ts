// Appels REST : serveur de parc (`/api/…`, docs/contracts/fog-api.md) et API d'incidents du
// simulateur (`/sim/…`, docs/contracts/chaos-api.md). En développement, Vite relaie les deux
// préfixes : le navigateur ne voit qu'une origine.

export type Severity = 'critique' | 'majeure' | 'information'
export type AlertStatus = 'OUVERTE' | 'ACQUITTEE' | 'CLOSE'

export interface Alert {
  id: string
  tank: string
  cause: string
  source: 'edge' | 'fog'
  severity: Severity
  status: AlertStatus
  /** `false` : la cause a disparu, l'alerte attend son acquittement. */
  active: boolean
  message: string
  detail: Record<string, unknown> | null
  opened_at: string
  last_seen_at: string
  last_emitted_at: string
  occurrences: number
  resolved_at: string | null
  acknowledged_at: string | null
  acknowledged_by: string | null
  closed_at: string | null
}

export type CommandStatus = 'pending' | 'accepted' | 'clipped' | 'refused' | 'expired' | 'failed'
export type CommandValue = boolean | number | null

export interface Command {
  id: string
  tank: string
  actuator: string
  mode: 'AUTO' | 'MANUEL'
  value: CommandValue
  requested_by: string
  issued_at: string
  ttl: number
  expires_at: string
  status: CommandStatus
  reason: string | null
  applied_value: CommandValue
  acked_at: string | null
}

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(url, {
      ...init,
      headers: init?.body ? { 'Content-Type': 'application/json' } : undefined,
    })
  } catch {
    throw new ApiError(0, 'Serveur injoignable')
  }
  if (!response.ok) {
    let message = `Erreur ${response.status}`
    try {
      const body = (await response.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') message = body.detail
      else if (Array.isArray(body.detail)) {
        message = body.detail.map((d: { msg?: string }) => d.msg ?? '').join(' ; ')
      }
    } catch {
      // Corps illisible : on garde le code HTTP.
    }
    throw new ApiError(response.status, message)
  }
  return (await response.json()) as T
}

const post = <T>(url: string, body?: unknown) =>
  request<T>(url, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })

// -- Serveur de parc -----------------------------------------------------------------------------

export function listAlerts(params: { status?: AlertStatus[]; tank?: string; limit?: number } = {}) {
  const query = new URLSearchParams()
  for (const s of params.status ?? []) query.append('status', s)
  if (params.tank) query.set('tank', params.tank)
  if (params.limit) query.set('limit', String(params.limit))
  return request<Alert[]>(`/api/alerts?${query}`)
}

export const acknowledgeAlert = (id: string, by: string) =>
  post<Alert>(`/api/alerts/${encodeURIComponent(id)}/ack`, { by })

export interface CommandRequest {
  actuator: string
  mode: 'AUTO' | 'MANUEL'
  value: CommandValue
  requested_by: string
}

export const sendCommand = (tank: string, command: CommandRequest) =>
  post<Command>(`/api/tanks/${encodeURIComponent(tank)}/commands`, command)

export const listCommands = (tank: string, limit = 20) =>
  request<Command[]>(`/api/tanks/${encodeURIComponent(tank)}/commands?limit=${limit}`)

// -- Simulateur : API d'incidents ---------------------------------------------------------------

export interface SimFault {
  type: string
  rate?: number
  offset_s?: number
}

export interface SimTank {
  id: string
  profile: string
  state: Record<string, number | boolean>
  actuators: Record<string, boolean>
  faults: Record<string, SimFault>
  network_connected: boolean
}

export interface SimClock {
  factor: number
  sim_now: string
}

export interface Injection {
  id: number
  real_time: string
  sim_time: string
  tank: string | null
  action: string
  detail: Record<string, unknown>
}

export const sim = {
  tanks: () => request<SimTank[]>('/sim/tanks'),
  clock: () => request<SimClock>('/sim/clock'),
  injections: () => request<Injection[]>('/sim/injections'),
  perturb: (tank: string, quantity: string, change: { set: number } | { offset: number }) =>
    post<SimTank>(`/sim/tanks/${tank}/perturb`, { quantity, ...change }),
  fault: (tank: string, fault: { device: string } & SimFault) =>
    post<SimTank>(`/sim/tanks/${tank}/faults`, fault),
  clearFault: (tank: string, device: string) =>
    request<SimTank>(`/sim/tanks/${tank}/faults/${device}`, { method: 'DELETE' }),
  network: (tank: string, connected: boolean) =>
    post<SimTank>(`/sim/tanks/${tank}/network`, { connected }),
  feeding: (tank: string) => post<SimTank>(`/sim/tanks/${tank}/feeding`),
  setFactor: (factor: number) =>
    request<SimClock>('/sim/clock', { method: 'PUT', body: JSON.stringify({ factor }) }),
}

// -- Opérateur -----------------------------------------------------------------------------------

const OPERATOR_KEY = 'orca.operator'

/** Nom de l'opérateur, mémorisé dans le navigateur, porté par les acquittements et commandes. */
export function getOperator(): string {
  return localStorage.getItem(OPERATOR_KEY) ?? ''
}

export function setOperator(name: string): void {
  localStorage.setItem(OPERATOR_KEY, name)
}
