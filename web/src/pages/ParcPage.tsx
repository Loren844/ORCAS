import { Link } from 'react-router-dom'
import {
  AggregateValue,
  ConnectionBanner,
  DegradedBadge,
  Empty,
  PageHeader,
  PresenceText,
  QualityBadge,
  StateBadge,
} from '../components.tsx'
import { type TankState, useParc } from '../realtime.ts'
import { formatSimTime, KEY_QUANTITIES, PROFILES, quantityInfo } from '../report.ts'

export default function ParcPage() {
  const { connection, tanks, alerts } = useParc()
  const online = tanks?.filter((t) => t.presence?.online).length ?? 0
  const subtitle =
    tanks &&
    `${tanks.length} bassin${tanks.length > 1 ? 's' : ''} · ${online} en ligne · ${alerts.length} alerte${alerts.length > 1 ? 's' : ''} en cours`

  return (
    <section>
      <PageHeader title="Parc" subtitle={subtitle} />
      <ConnectionBanner connection={connection} />
      {tanks === null && connection === 'open' && <p className="muted">Chargement…</p>}
      {tanks?.length === 0 && <Empty>Aucun bassin déclaré.</Empty>}
      <ul className="grid">
        {tanks?.map((tank) => (
          <li key={tank.id}>
            <TankCard tank={tank} />
          </li>
        ))}
      </ul>
    </section>
  )
}

function TankCard({ tank }: { tank: TankState }) {
  const report = tank.report
  const offline = tank.presence?.online === false
  const level = offline ? 'offline' : (report?.state.level.toLowerCase() ?? 'unknown')
  // Grandeurs clés présentes dans le rapport (la salinité n'est pas mesurée partout).
  const quantities = report ? KEY_QUANTITIES.filter((q) => q in report.aggregates) : []

  return (
    <Link to={`/bassins/${tank.id}`} className={`card level-${level}`}>
      <span className="card-head">
        <span className="card-title">{tank.label ?? tank.id}</span>
        <StateBadge tank={tank} />
      </span>
      <span className="muted">
        {tank.id} · profil {tank.profile} {PROFILES[tank.profile] ?? ''}
      </span>
      <PresenceText presence={tank.presence} />
      {report?.state.degraded && <DegradedBadge />}
      {report ? (
        <dl className="key-values">
          {quantities.map((q) => {
            const aggregate = report.aggregates[q]
            return (
              <div key={q} className="key-value">
                <dt>{quantityInfo(q).label}</dt>
                <dd>
                  <AggregateValue quantity={q} aggregate={aggregate} />
                  {aggregate.quality !== 'VALIDE' && (
                    <QualityBadge quality={aggregate.quality} reason={aggregate.reason} />
                  )}
                </dd>
              </div>
            )
          })}
        </dl>
      ) : (
        <span className="measure missing">Aucun rapport reçu</span>
      )}
      {report && (
        <small className="muted">Fenêtre close à {formatSimTime(report.window.end)}</small>
      )}
    </Link>
  )
}
