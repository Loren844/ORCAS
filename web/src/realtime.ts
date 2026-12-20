// Client WebSocket du serveur de parc (docs/contracts/fog-api.md, `/ws`).
//
// Une seule connexion pour toute l'application : `parcStore` garde l'état de chaque bassin et le
// statut de la connexion ; les pages s'y abonnent avec `useParc()`. À chaque (re)connexion, le
// serveur renvoie un `snapshot` complet : aucun état n'est à rejouer côté client.

import { useSyncExternalStore } from 'react'
import type { Alert, Command } from './api.ts'
import type { TankReport } from './report.ts'

export type PresenceReason = 'online' | 'last_will' | 'timeout'

export interface Presence {
  online: boolean
  /** Début de l'état actuel, temps simulé. */
  since: string
  reason: PresenceReason
}

export interface TankState {
  id: string
  label: string | null
  profile: string
  /** `null` : présence encore inconnue. */
  presence: Presence | null
  /** Réception du dernier rapport, temps simulé. */
  received_at: string | null
  report: TankReport | null
}

export type ConnectionStatus = 'connecting' | 'open' | 'closed'

export interface ParcState {
  connection: ConnectionStatus
  site: string | null
  /** Bassins triés par identifiant ; `null` tant qu'aucun `snapshot` n'est reçu. */
  tanks: TankState[] | null
  /** Alertes non closes, les plus récentes d'abord. */
  alerts: Alert[]
  /** Commandes vues depuis la connexion (publication, réponse, expiration), par identifiant. */
  commands: Record<string, Command>
}

export type AlertEvent =
  | 'opened'
  | 'escalated'
  | 'reemitted'
  | 'updated'
  | 'acknowledged'
  | 'resolved'
  | 'closed'

export type ServerMessage =
  | { type: 'snapshot'; site: string; tanks: TankState[]; alerts?: Alert[] }
  | { type: 'alert'; event: AlertEvent; alert: Alert }
  | { type: 'command'; command: Command }
  | { type: 'report'; tank: string; received_at: string; report: TankReport }
  | ({ type: 'presence'; tank: string } & Presence)

/** Applique un message du serveur. Fonction pure ; un message inconnu ne change rien. */
export function applyMessage(state: ParcState, message: ServerMessage): ParcState {
  switch (message.type) {
    case 'snapshot':
      return {
        ...state,
        site: message.site,
        tanks: [...message.tanks].sort((a, b) => a.id.localeCompare(b.id)),
        alerts: sortAlerts(message.alerts ?? []),
      }
    case 'alert':
      return { ...state, alerts: applyAlert(state.alerts, message.alert) }
    case 'command':
      return { ...state, commands: { ...state.commands, [message.command.id]: message.command } }
    case 'report':
      return updateTank(state, message.tank, (t) => ({
        ...t,
        received_at: message.received_at,
        report: message.report,
      }))
    case 'presence':
      return updateTank(state, message.tank, (t) => ({
        ...t,
        presence: { online: message.online, since: message.since, reason: message.reason },
      }))
    default:
      return state
  }
}

function sortAlerts(alerts: Alert[]): Alert[] {
  return [...alerts].sort((a, b) => b.opened_at.localeCompare(a.opened_at))
}

/** Remplace l'alerte de même identifiant ; une alerte close quitte la liste. */
export function applyAlert(alerts: Alert[], alert: Alert): Alert[] {
  const others = alerts.filter((a) => a.id !== alert.id)
  return alert.status === 'CLOSE' ? others : sortAlerts([...others, alert])
}

function updateTank(state: ParcState, id: string, update: (t: TankState) => TankState): ParcState {
  // Bassin absent du snapshot (non déclaré dans tanks.yaml) : ignoré, comme côté serveur.
  if (!state.tanks?.some((t) => t.id === id)) return state
  return { ...state, tanks: state.tanks.map((t) => (t.id === id ? update(t) : t)) }
}

/** Délais de reconnexion successifs ; le dernier est répété. */
const RECONNECT_DELAYS_MS = [1000, 2000, 5000]

function wsUrl(): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${window.location.host}/api/ws`
}

class ParcStore {
  private state: ParcState = {
    connection: 'connecting',
    site: null,
    tanks: null,
    alerts: [],
    commands: {},
  }
  private readonly listeners = new Set<() => void>()
  private socket: WebSocket | null = null
  private timer: ReturnType<typeof setTimeout> | null = null
  private closing: ReturnType<typeof setTimeout> | null = null
  private attempt = 0

  getSnapshot = (): ParcState => this.state

  /** Applique localement une réponse REST (acquittement, commande) sans attendre le WebSocket. */
  apply = (message: ServerMessage): void => {
    this.set(applyMessage(this.state, message))
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    if (this.closing !== null) {
      // Réabonnement juste après le départ du dernier abonné (StrictMode, changement de page) :
      // la connexion ouverte est gardée.
      clearTimeout(this.closing)
      this.closing = null
    } else if (this.listeners.size === 1 && this.socket === null && this.timer === null) {
      this.connect()
    }
    return () => {
      this.listeners.delete(listener)
      if (this.listeners.size === 0) {
        this.closing = setTimeout(() => this.disconnect(), 0)
      }
    }
  }

  private set(state: ParcState) {
    this.state = state
    for (const listener of this.listeners) listener()
  }

  private connect() {
    this.timer = null
    this.set({ ...this.state, connection: 'connecting' })
    const socket = new WebSocket(wsUrl())
    this.socket = socket
    socket.onopen = () => {
      this.attempt = 0
      this.set({ ...this.state, connection: 'open' })
    }
    socket.onmessage = (event) => {
      let message: ServerMessage
      try {
        message = JSON.parse(String(event.data)) as ServerMessage
      } catch {
        console.warn('message WebSocket illisible', event.data)
        return
      }
      this.set(applyMessage(this.state, message))
    }
    socket.onclose = () => {
      if (this.socket !== socket) return
      this.socket = null
      this.set({ ...this.state, connection: 'closed' })
      const delay = RECONNECT_DELAYS_MS[Math.min(this.attempt, RECONNECT_DELAYS_MS.length - 1)]
      this.attempt += 1
      this.timer = setTimeout(() => this.connect(), delay)
    }
  }

  private disconnect() {
    this.closing = null
    if (this.timer !== null) clearTimeout(this.timer)
    this.timer = null
    const socket = this.socket
    this.socket = null
    socket?.close()
  }
}

export const parcStore = new ParcStore()

/** État du parc en temps réel ; ouvre la connexion au premier abonné, la ferme au dernier. */
export function useParc(): ParcState {
  return useSyncExternalStore(parcStore.subscribe, parcStore.getSnapshot)
}
