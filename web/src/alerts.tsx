// Alertes : libellés, badges, liste avec acquittement. Utilisés par la page Alertes et la vue
// bassin.

import { useState } from 'react'
import {
  acknowledgeAlert,
  type Alert,
  ApiError,
  getOperator,
  type Severity,
  setOperator,
} from './api.ts'
import { Empty } from './components.tsx'
import { causeLabel, SEVERITY_LABELS } from './labels.ts'
import { parcStore } from './realtime.ts'
import { formatSimTime } from './report.ts'

export function SeverityBadge({ severity }: { severity: Severity }) {
  return <span className={`badge severity-${severity}`}>{SEVERITY_LABELS[severity]}</span>
}

export function AlertStatusBadge({ alert }: { alert: Alert }) {
  if (alert.status === 'CLOSE') return <span className="badge">Close</span>
  if (alert.status === 'ACQUITTEE') {
    return (
      <span className="badge alert-acked" title={`par ${alert.acknowledged_by ?? '?'}`}>
        Acquittée
      </span>
    )
  }
  return <span className="badge alert-open">Ouverte</span>
}

/**
 * Nom de l'opérateur, dans la barre du haut : saisi une fois, mémorisé dans le navigateur, et
 * repris par les acquittements et les commandes.
 */
export function OperatorField() {
  const [name, setName] = useState(getOperator)
  return (
    <label className="operator">
      Opérateur{' '}
      <input
        value={name}
        placeholder="votre nom"
        size={12}
        onChange={(e) => {
          setName(e.target.value)
          setOperator(e.target.value.trim())
        }}
      />
    </label>
  )
}

export function AckButton({ alert }: { alert: Alert }) {
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  if (alert.status !== 'OUVERTE') return null
  return (
    <>
      <button
        type="button"
        disabled={busy}
        onClick={async () => {
          const by = getOperator()
          if (!by) {
            setError('Indiquez votre nom d’opérateur dans la barre du haut.')
            return
          }
          setBusy(true)
          setError(null)
          try {
            const updated = await acknowledgeAlert(alert.id, by)
            parcStore.apply({ type: 'alert', event: 'acknowledged', alert: updated })
          } catch (e) {
            setError(e instanceof ApiError ? e.message : String(e))
          } finally {
            setBusy(false)
          }
        }}
      >
        Acquitter
      </button>
      {error && (
        <span className="error" role="alert">
          {error}
        </span>
      )}
    </>
  )
}

export function AlertTable({
  alerts,
  showTank = true,
  tankLabel = (id: string) => id,
  empty = 'Aucune alerte.',
}: {
  alerts: Alert[]
  showTank?: boolean
  tankLabel?: (id: string) => string
  empty?: string
}) {
  if (alerts.length === 0) return <Empty>{empty}</Empty>
  return (
    <div className="table-wrap">
      <table className="measures alerts">
        <thead>
          <tr>
            <th scope="col">Criticité</th>
            {showTank && <th scope="col">Bassin</th>}
            <th scope="col">Cause</th>
            <th scope="col">Ouverte</th>
            <th scope="col">Dernière détection</th>
            <th scope="col">État</th>
            <th scope="col" />
          </tr>
        </thead>
        <tbody>
          {alerts.map((a) => (
            <tr key={a.id} className={`alert-row severity-${a.severity}`}>
              <td>
                <SeverityBadge severity={a.severity} />
              </td>
              {showTank && <td>{tankLabel(a.tank)}</td>}
              <td>
                <strong>{causeLabel(a.cause)}</strong>
                <div className="reason">{a.message}</div>
              </td>
              <td className="num">{formatSimTime(a.opened_at)}</td>
              <td className="num">
                {formatSimTime(a.last_seen_at)}
                {a.occurrences > 1 && <span className="muted"> · ×{a.occurrences}</span>}
              </td>
              <td>
                <AlertStatusBadge alert={a} />{' '}
                {!a.active && a.status !== 'CLOSE' && (
                  <span className="badge resolved" title={formatSimTime(a.resolved_at)}>
                    Cause disparue
                  </span>
                )}
              </td>
              <td>
                <AckButton alert={a} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
