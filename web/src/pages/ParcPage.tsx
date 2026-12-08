import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { fetchTanks, type MeasurementValue, type Tank } from '../api.ts'

/** Période de rafraîchissement de la vue parc. */
const REFRESH_MS = 5000

const PROFILES: Record<string, string> = {
  A: 'Récifal tropical',
  B: 'Eau douce tropicale',
  C: 'Tempéré méditerranéen',
}

const number = new Intl.NumberFormat('fr-FR', { minimumFractionDigits: 1, maximumFractionDigits: 1 })

export default function ParcPage() {
  const [tanks, setTanks] = useState<Tank[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    const controller = new AbortController()
    const load = async () => {
      try {
        setTanks(await fetchTanks(controller.signal))
        setError(null)
      } catch (e) {
        if (!controller.signal.aborted) {
          setError(e instanceof Error ? e.message : String(e))
        }
      }
      setNow(Date.now())
    }
    void load()
    const timer = setInterval(() => void load(), REFRESH_MS)
    return () => {
      clearInterval(timer)
      controller.abort()
    }
  }, [])

  return (
    <section>
      <h1>Parc</h1>
      {error && (
        <p className="banner" role="alert">
          Serveur de parc injoignable ({error}). Nouvel essai dans quelques secondes.
        </p>
      )}
      {tanks === null && !error && <p className="muted">Chargement…</p>}
      {tanks?.length === 0 && <p className="muted">Aucun bassin déclaré.</p>}
      <ul className="grid">
        {tanks?.map((tank) => (
          <li key={tank.id}>
            <Link to={`/bassins/${tank.id}`} className="card">
              <span className="card-title">{tank.label ?? tank.id}</span>
              <span className="muted">
                {tank.id} · profil {tank.profile} {PROFILES[tank.profile] ?? ''}
              </span>
              <Temperature measurement={tank.measurements.temperature} now={now} />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  )
}

function Temperature({ measurement, now }: { measurement?: MeasurementValue; now: number }) {
  if (!measurement) {
    return <span className="value empty">Aucune mesure</span>
  }
  const age = formatAge(now - Date.parse(measurement.timestamp))
  if (measurement.value === null) {
    return (
      <span className="value fault">
        Capteur en défaut <small>{age}</small>
      </span>
    )
  }
  return (
    <span className="value">
      {number.format(measurement.value)} {measurement.unit} <small>{age}</small>
    </span>
  )
}

function formatAge(ms: number): string {
  // Horodatage en temps simulé : avec un facteur > 1, il peut être en avance sur l'horloge réelle.
  if (!Number.isFinite(ms) || ms < 0) return ''
  const s = Math.round(ms / 1000)
  if (s < 60) return `il y a ${s} s`
  const min = Math.round(s / 60)
  if (min < 60) return `il y a ${min} min`
  return `il y a ${Math.round(min / 60)} h`
}
