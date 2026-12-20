import { useEffect, useState } from 'react'
import { type Alert, ApiError, listAlerts, type Severity } from '../api.ts'
import { AlertTable } from '../alerts.tsx'
import { SEVERITY_LABELS, SEVERITY_ORDER } from '../labels.ts'
import { ConnectionBanner, PageHeader } from '../components.tsx'
import { useParc } from '../realtime.ts'

type View = 'actives' | 'closes'

export default function AlertesPage() {
  const { connection, alerts, tanks } = useParc()
  const [view, setView] = useState<View>('actives')
  const [severity, setSeverity] = useState<Severity | ''>('')
  const [tank, setTank] = useState('')
  const [closed, setClosed] = useState<Alert[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Alertes closes : historique lu à la demande (les alertes non closes arrivent en temps réel).
  useEffect(() => {
    if (view !== 'closes') return
    let cancelled = false
    listAlerts({ status: ['CLOSE'], tank: tank || undefined, limit: 200 })
      .then((list) => !cancelled && (setClosed(list), setError(null)))
      .catch((e) => !cancelled && setError(e instanceof ApiError ? e.message : String(e)))
    return () => {
      cancelled = true
    }
  }, [view, tank])

  const label = (id: string) => tanks?.find((t) => t.id === id)?.label ?? id
  const source = view === 'actives' ? alerts : (closed ?? [])
  const shown = source.filter(
    (a) => (!severity || a.severity === severity) && (!tank || a.tank === tank),
  )
  const counts = SEVERITY_ORDER.map((s) => [s, alerts.filter((a) => a.severity === s).length] as const)
  const toAck = alerts.filter((a) => a.status === 'OUVERTE').length

  return (
    <section>
      <PageHeader
        title="Alertes"
        subtitle={
          <>
            {alerts.length} alerte{alerts.length > 1 ? 's' : ''} en cours, dont {toAck} à acquitter ·{' '}
            {counts.map(([s, n]) => `${n} ${SEVERITY_LABELS[s].toLowerCase()}`).join(' · ')}
          </>
        }
      />
      <ConnectionBanner connection={connection} />

      <div className="filters">
        <div className="segmented" role="group" aria-label="Alertes affichées">
          <button
            type="button"
            aria-pressed={view === 'actives'}
            onClick={() => setView('actives')}
          >
            En cours
          </button>
          <button
            type="button"
            aria-pressed={view === 'closes'}
            onClick={() => setView('closes')}
          >
            Closes
          </button>
        </div>
        <label>
          Criticité{' '}
          <select value={severity} onChange={(e) => setSeverity(e.target.value as Severity | '')}>
            <option value="">Toutes</option>
            {SEVERITY_ORDER.map((s) => (
              <option key={s} value={s}>
                {SEVERITY_LABELS[s]}
              </option>
            ))}
          </select>
        </label>
        <label>
          Bassin{' '}
          <select value={tank} onChange={(e) => setTank(e.target.value)}>
            <option value="">Tous</option>
            {tanks?.map((t) => (
              <option key={t.id} value={t.id}>
                {t.label ?? t.id}
              </option>
            ))}
          </select>
        </label>
      </div>

      {error && (
        <p className="banner" role="alert">
          {error}
        </p>
      )}
      {view === 'closes' && closed === null && !error ? (
        <p className="muted">Chargement…</p>
      ) : (
        <AlertTable
          alerts={shown}
          tankLabel={label}
          empty={view === 'actives' ? 'Aucune alerte en cours.' : 'Aucune alerte close.'}
        />
      )}
    </section>
  )
}
