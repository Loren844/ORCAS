import { Link, useParams } from 'react-router-dom'
import { AlertTable } from '../alerts.tsx'
import { ActuatorPanel } from '../commands.tsx'
import {
  AggregateValue,
  ConnectionBanner,
  DegradedBadge,
  PresenceText,
  QualityBadge,
  StateBadge,
} from '../components.tsx'
import { type TankState, useParc } from '../realtime.ts'
import {
  type Aggregate,
  DEVICE_LABELS,
  formatNumber,
  formatSimTime,
  orderedQuantities,
  PROFILES,
  quantityInfo,
  type TankReport,
} from '../report.ts'

export default function BassinPage() {
  const { tankId } = useParams()
  const { connection, tanks } = useParc()
  const tank = tanks?.find((t) => t.id === tankId)

  return (
    <section>
      <p>
        <Link to="/">← Parc</Link>
      </p>
      <ConnectionBanner connection={connection} />
      {tanks !== null && !tank && (
        <>
          <h1>Bassin {tankId}</h1>
          <p className="banner" role="alert">
            Ce bassin n’est pas déclaré dans le parc.
          </p>
        </>
      )}
      {tanks === null && <h1>Bassin {tankId}</h1>}
      {tank && <TankDetail tank={tank} />}
    </section>
  )
}

function TankDetail({ tank }: { tank: TankState }) {
  const report = tank.report
  const alerts = useParc().alerts.filter((a) => a.tank === tank.id)
  return (
    <>
      <header className="tank-header">
        <h1>{tank.label ?? tank.id}</h1>
        <StateBadge tank={tank} />
        {report?.state.degraded && <DegradedBadge />}
        {report?.state.mode && <span className="badge mode">Mode {report.state.mode}</span>}
      </header>
      <p className="muted">
        {tank.id} · profil {tank.profile} {PROFILES[tank.profile] ?? ''} ·{' '}
        <PresenceText presence={tank.presence} />
      </p>
      <h2>Alertes en cours</h2>
      <AlertTable alerts={alerts} showTank={false} />
      {report ? (
        <ReportDetail report={report} receivedAt={tank.received_at} />
      ) : (
        <p className="measure missing">Aucun rapport reçu pour ce bassin.</p>
      )}
      <ActuatorPanel tank={tank.id} />
    </>
  )
}

function ReportDetail({ report, receivedAt }: { report: TankReport; receivedAt: string | null }) {
  const quantities = orderedQuantities(report.aggregates)
  const faults = report.diagnostics.filter((d) => d.status !== 'OK')

  return (
    <>
      <p className="muted">
        Rapport n° {report.identity.seq ?? '—'} · fenêtre {formatSimTime(report.window.start)} →{' '}
        {formatSimTime(report.window.end)} · reçu à {formatSimTime(receivedAt)}
      </p>
      {!report.window.clock_synced && (
        <p className="banner warning" role="status">
          Horloge du contrôleur non synchronisée : horodatages à prendre avec prudence.
        </p>
      )}

      <h2>Mesures</h2>
      <div className="table-wrap">
        <table className="measures">
          <thead>
            <tr>
              <th scope="col">Grandeur</th>
              <th scope="col">Moyenne</th>
              <th scope="col">Min – max</th>
              <th scope="col">Écart-type</th>
              <th scope="col">Échantillons</th>
              <th scope="col">Qualité</th>
              <th scope="col">Motif</th>
            </tr>
          </thead>
          <tbody>
            {quantities.map((q) => (
              <MeasureRow key={q} quantity={q} aggregate={report.aggregates[q]} />
            ))}
          </tbody>
        </table>
      </div>

      <h2>Équipements</h2>
      {faults.length === 0 ? (
        <p className="muted">Tous les capteurs et actionneurs sont OK.</p>
      ) : (
        <ul className="diagnostics">
          {faults.map((d) => (
            <li key={d.device}>
              <span className={`badge device-${d.status.toLowerCase()}`}>
                {d.device} · {DEVICE_LABELS[d.status]}
              </span>{' '}
              {d.detail}
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

function MeasureRow({ quantity, aggregate }: { quantity: string; aggregate: Aggregate }) {
  const info = quantityInfo(quantity)
  const shown = aggregate.quality !== 'INVALIDE'
  const fmt = (v: number | null) => (shown && v !== null ? formatNumber(v, info.digits) : '—')
  const fmtStd = (v: number | null) => (shown && v !== null ? formatNumber(v, info.digits + 1) : '—')

  return (
    <tr className={`row-${aggregate.quality.toLowerCase()}`}>
      <th scope="row">{info.label}</th>
      <td>
        <AggregateValue quantity={quantity} aggregate={aggregate} />
      </td>
      <td className="num">
        {fmt(aggregate.min)} – {fmt(aggregate.max)}
      </td>
      <td className="num">{fmtStd(aggregate.std)}</td>
      <td className="num">
        {aggregate.n_valid} retenus
        {aggregate.n_rejected > 0 && <span className="rejected">, {aggregate.n_rejected} rejetés</span>}
      </td>
      <td>
        <QualityBadge quality={aggregate.quality} reason={aggregate.reason} />
      </td>
      <td className="reason">{aggregate.reason ?? (aggregate.quality === 'VALIDE' ? '' : '—')}</td>
    </tr>
  )
}
