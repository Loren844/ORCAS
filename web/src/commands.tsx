// Actionneurs d'un bassin : envoi de commandes (mode manuel ou retour à l'automatique) et suivi
// de la réponse du contrôleur, poussée par le WebSocket (docs/contracts/fog-api.md#commandes).

import { useEffect, useMemo, useState } from 'react'
import {
  ApiError,
  type Command,
  type CommandRequest,
  type CommandValue,
  getOperator,
  listCommands,
  sendCommand,
} from './api.ts'
import { Empty, SectionHeader } from './components.tsx'
import { ACTUATOR_LABELS, COMMAND_STATUS_LABELS, formatValue } from './labels.ts'
import { parcStore, useParc } from './realtime.ts'
import { formatSimTime } from './report.ts'

/** Actionneurs pilotés par une consigne numérique plutôt que par marche / arrêt. */
const SETPOINTS: Record<string, { label: string; unit: string; step: number }> = {
  A01: { label: 'Consigne', unit: '°C', step: 0.1 },
}

/** Actionneurs à impulsion : une commande = une action. */
const PULSES: Record<string, string> = { A05: 'Injecter une dose' }

export function CommandStatusBadge({ command }: { command: Command }) {
  return (
    <span className={`badge command-${command.status}`} title={command.reason ?? undefined}>
      {COMMAND_STATUS_LABELS[command.status]}
    </span>
  )
}

/** Résultat d'une commande en une ligne : statut, motif, valeur réellement appliquée. */
export function CommandResult({ command }: { command: Command }) {
  return (
    <span className="command-result">
      <CommandStatusBadge command={command} />
      {command.reason && <span className="reason"> {command.reason}</span>}
      {command.status === 'clipped' && command.applied_value !== null && (
        <span className="reason"> · appliqué : {formatValue(command.applied_value)}</span>
      )}
    </span>
  )
}

function useTankCommands(tank: string): { commands: Command[]; error: string | null } {
  const { commands: live } = useParc()
  const [history, setHistory] = useState<Command[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    listCommands(tank, 30)
      .then((list) => !cancelled && (setHistory(list), setError(null)))
      .catch((e) => !cancelled && setError(e instanceof ApiError ? e.message : String(e)))
    return () => {
      cancelled = true
    }
  }, [tank])

  const commands = useMemo(() => {
    // Le temps réel l'emporte sur l'historique : il porte le dernier statut.
    const byId = new Map(history.map((c) => [c.id, c]))
    for (const c of Object.values(live)) if (c.tank === tank) byId.set(c.id, c)
    return [...byId.values()].sort((a, b) => b.issued_at.localeCompare(a.issued_at))
  }, [history, live, tank])

  return { commands, error }
}

function ActuatorRow({ tank, actuator, last }: { tank: string; actuator: string; last?: Command }) {
  const setpoint = SETPOINTS[actuator]
  const pulse = PULSES[actuator]
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function send(mode: 'AUTO' | 'MANUEL', commandValue: CommandValue) {
    const requested_by = getOperator()
    if (!requested_by) {
      setError('Indiquez votre nom d’opérateur dans la barre du haut.')
      return
    }
    const request: CommandRequest = { actuator, mode, value: commandValue, requested_by }
    setBusy(true)
    setError(null)
    try {
      const command = await sendCommand(tank, request)
      parcStore.apply({ type: 'command', command })
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <tr>
      <th scope="row">
        {actuator} · {ACTUATOR_LABELS[actuator]}
      </th>
      <td className="controls">
        {setpoint && (
          <form
            className="inline"
            onSubmit={(e) => {
              e.preventDefault()
              const number = Number(value.replace(',', '.'))
              if (value.trim() === '' || !Number.isFinite(number)) {
                setError('Consigne numérique attendue.')
                return
              }
              void send('MANUEL', number)
            }}
          >
            <input
              aria-label={`${setpoint.label} ${ACTUATOR_LABELS[actuator]}`}
              inputMode="decimal"
              size={5}
              value={value}
              placeholder={setpoint.unit}
              onChange={(e) => setValue(e.target.value)}
            />
            <button type="submit" disabled={busy}>
              {setpoint.label}
            </button>
          </form>
        )}
        {pulse ? (
          <button type="button" disabled={busy} onClick={() => send('MANUEL', true)}>
            {pulse}
          </button>
        ) : (
          !setpoint && (
            <button type="button" disabled={busy} onClick={() => send('MANUEL', true)}>
              Marche
            </button>
          )
        )}
        {!pulse && (
          <button type="button" disabled={busy} onClick={() => send('MANUEL', false)}>
            Arrêt
          </button>
        )}
        <button type="button" disabled={busy} onClick={() => send('AUTO', null)}>
          Auto
        </button>
      </td>
      <td>
        {last ? (
          <>
            <span className="muted">
              {last.mode === 'AUTO' ? 'Retour à l’automatique' : formatValue(last.value)} ·{' '}
            </span>
            <CommandResult command={last} />
          </>
        ) : (
          <span className="muted">Aucune commande</span>
        )}
        {error && (
          <div className="error" role="alert">
            {error}
          </div>
        )}
      </td>
    </tr>
  )
}

export function ActuatorPanel({ tank }: { tank: string }) {
  const { commands, error } = useTankCommands(tank)
  const last = (actuator: string) => commands.find((c) => c.actuator === actuator)

  return (
    <>
      <SectionHeader title="Actionneurs" />
      <p className="section-intro">
        Une commande passe l’actionneur en mode manuel ; « Auto » le rend à la régulation. Le
        contrôleur applique ses garde-fous : une consigne trop brutale est écrêtée ou refusée, avec
        son motif.
      </p>
      <div className="table-wrap">
        <table className="measures actuators">
          <thead>
            <tr>
              <th scope="col">Actionneur</th>
              <th scope="col">Commande</th>
              <th scope="col">Dernière commande</th>
            </tr>
          </thead>
          <tbody>
            {Object.keys(ACTUATOR_LABELS).map((a) => (
              <ActuatorRow key={a} tank={tank} actuator={a} last={last(a)} />
            ))}
          </tbody>
        </table>
      </div>

      <SectionHeader
        title="Journal des commandes"
        aside={commands.length > 0 && `${commands.length} commande${commands.length > 1 ? 's' : ''}`}
      />
      {error && (
        <p className="banner" role="alert">
          Journal indisponible : {error}
        </p>
      )}
      {commands.length === 0 ? (
        <Empty>Aucune commande pour ce bassin.</Empty>
      ) : (
        <div className="table-wrap">
          <table className="measures">
            <thead>
              <tr>
                <th scope="col">Émise</th>
                <th scope="col">Actionneur</th>
                <th scope="col">Demande</th>
                <th scope="col">Par</th>
                <th scope="col">Résultat</th>
                <th scope="col">Réponse</th>
              </tr>
            </thead>
            <tbody>
              {commands.map((c) => (
                <tr key={c.id}>
                  <td className="num">{formatSimTime(c.issued_at)}</td>
                  <td>
                    {c.actuator} · {ACTUATOR_LABELS[c.actuator] ?? ''}
                  </td>
                  <td>{c.mode === 'AUTO' ? 'Auto' : formatValue(c.value)}</td>
                  <td>{c.requested_by}</td>
                  <td>
                    <CommandResult command={c} />
                  </td>
                  <td className="num">{formatSimTime(c.acked_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}
