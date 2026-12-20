// Console d'incidents : pilote la démo depuis un second écran, par l'API d'incidents du
// simulateur (docs/contracts/chaos-api.md). Elle ne dépend pas du serveur de parc.

import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ACTUATOR_LABELS } from '../labels.ts'
import { ApiError, type Injection, sim, type SimClock, type SimTank } from '../api.ts'
import { formatNumber, formatSimTime, quantityInfo } from '../report.ts'
import { Empty, PageHeader, SectionHeader } from '../components.tsx'

const REFRESH_MS = 2000
const FACTORS = [1, 10, 60, 120, 600]

const SENSORS: Record<string, string> = {
  S01: 'Température n°1',
  S02: 'Température n°2 (°F)',
  S03: 'pH',
  S04: 'O₂ n°1',
  S05: 'O₂ n°2',
  S06: 'Salinité',
  S08: 'Ammoniaque',
  S13: 'Débit',
  S18: 'Consommation',
  S19: 'Réactif pH',
}

const SENSOR_FAULTS: Record<string, string> = {
  drift: 'Dérive',
  stuck: 'Valeur figée',
  mute: 'Sonde muette',
  sentinel: 'Sentinelle 0xFFFF',
}

const ACTUATOR_FAULTS: Record<string, string> = { broken: 'En panne', unprimed: 'Désamorcée' }
const CLOCK_FAULTS: Record<string, string> = { offset: 'Horloge décalée', silent: 'Horloge muette' }

const PERTURBABLE: Record<string, { label: string; unit: string; digits: number }> = {
  temperature_c: { label: 'Température de l’eau', unit: '°C', digits: 2 },
  room_c: { label: 'Température du local', unit: '°C', digits: 1 },
  o2_mg_l: { label: 'O₂ dissous', unit: 'mg/L', digits: 2 },
  ph: { label: 'pH', unit: '', digits: 2 },
  salinity_ppt: { label: 'Salinité', unit: '‰', digits: 1 },
  nh3_mg_l: { label: 'Ammoniaque', unit: 'mg/L', digits: 3 },
  reagent_pct: { label: 'Réactif pH', unit: '%', digits: 0 },
}

type Action = () => Promise<unknown>

/** Un incident du catalogue (docs/PERIMETRE-POC.md#incidents), posé et retiré en un clic. */
interface Scenario {
  id: string
  label: string
  active: (t: SimTank) => boolean
  inject: (t: SimTank) => Action
  clear: (t: SimTank) => Action
}

const fault = (device: string, type: string, extra: Record<string, number> = {}) => ({
  active: (t: SimTank) => t.faults[device]?.type === type,
  inject: (t: SimTank) => () => sim.fault(t.id, { device, type, ...extra }),
  clear: (t: SimTank) => () => sim.clearFault(t.id, device),
})

const SCENARIOS: Scenario[] = [
  {
    id: 'INC-01',
    label: 'Chauffage HS, local à 20 °C',
    active: (t) => t.faults.A01?.type === 'broken',
    inject: (t) => async () => {
      await sim.fault(t.id, { device: 'A01', type: 'broken' })
      await sim.perturb(t.id, 'room_c', { set: 20 })
    },
    clear: (t) => async () => {
      await sim.clearFault(t.id, 'A01')
      await sim.perturb(t.id, 'room_c', { set: 22 })
    },
  },
  { id: 'INC-02', label: 'Sonde O₂ n°1 encrassée (dérive)', ...fault('S04', 'drift', { rate: -0.5 }) },
  { id: 'INC-03', label: 'Sonde pH muette', ...fault('S03', 'mute') },
  { id: 'INC-04', label: 'Sonde de température figée', ...fault('S01', 'stuck') },
  { id: 'INC-05', label: 'Sentinelle sur la température n°2', ...fault('S02', 'sentinel') },
  { id: 'INC-06', label: 'Pompe désamorcée', ...fault('A04', 'unprimed') },
  {
    id: 'INC-07',
    label: 'Coupure réseau du contrôleur',
    active: (t) => !t.network_connected,
    inject: (t) => () => sim.network(t.id, false),
    clear: (t) => () => sim.network(t.id, true),
  },
  {
    id: 'INC-09',
    label: 'Réactif épuisé (15 %)',
    active: (t) => Number(t.state.reagent_pct) <= 15,
    inject: (t) => () => sim.perturb(t.id, 'reagent_pct', { set: 15 }),
    clear: (t) => () => sim.perturb(t.id, 'reagent_pct', { set: 80 }),
  },
]

export default function ConsolePage() {
  const [tanks, setTanks] = useState<SimTank[] | null>(null)
  const [clock, setClock] = useState<SimClock | null>(null)
  const [journal, setJournal] = useState<Injection[]>([])
  const [error, setError] = useState<string | null>(null)
  const [selected, setSelected] = useState('')
  const [now, setNow] = useState(() => Date.now())

  const refresh = useCallback(async () => {
    try {
      const [t, c, j] = await Promise.all([sim.tanks(), sim.clock(), sim.injections()])
      setTanks(t)
      setClock(c)
      setJournal(j)
      setError(null)
      setNow(Date.now())
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    }
  }, [])

  useEffect(() => {
    // Premier chargement, puis rafraîchissement périodique : l'API du simulateur n'a pas de push.
    const first = setTimeout(refresh, 0)
    const timer = setInterval(refresh, REFRESH_MS)
    return () => {
      clearTimeout(first)
      clearInterval(timer)
    }
  }, [refresh])

  /** Lance une action de l'API, puis rafraîchit ; l'erreur s'affiche en bandeau. */
  const run = useCallback(
    async (action: Action) => {
      try {
        await action()
        setError(null)
      } catch (e) {
        setError(e instanceof ApiError ? e.message : String(e))
      }
      await refresh()
    },
    [refresh],
  )

  const tank = tanks?.find((t) => t.id === (selected || tanks[0]?.id))
  const parkRoomRaised = tanks?.some((t) => Number(t.state.room_c) >= 29) ?? false

  return (
    <section className="console">
      <PageHeader
        title="Console d’incidents"
        subtitle="Perturbations, défauts et coupures injectés dans le simulateur. Le reste de l’interface en voit les effets comme un opérateur."
        aside={clock && `Temps simulé ${formatSimTime(clock.sim_now)} · ×${clock.factor}`}
      />
      {error && (
        <p className="banner" role="alert">
          {error === 'Serveur injoignable'
            ? 'API d’incidents injoignable : le simulateur tourne-t-il (port 8100) ?'
            : error}
        </p>
      )}

      <div className="console-bar">
        <div className="segmented" role="group" aria-label="Facteur de temps">
          {FACTORS.map((f) => (
            <button
              key={f}
              type="button"
              aria-pressed={clock?.factor === f}
              onClick={() => run(() => sim.setFactor(f))}
            >
              ×{f}
            </button>
          ))}
        </div>
        <label>
          Bassin{' '}
          <select value={tank?.id ?? ''} onChange={(e) => setSelected(e.target.value)}>
            {tanks?.map((t) => (
              <option key={t.id} value={t.id}>
                {t.id} (profil {t.profile})
              </option>
            ))}
          </select>
        </label>
      </div>

      {tank && (
        <>
          <SectionHeader title="Incidents de la démo" aside={`bassin ${tank.id}`} />
          <ul className="scenarios">
            {SCENARIOS.map((s) => {
              const active = s.active(tank)
              return (
                <li key={s.id} className={active ? 'active' : ''}>
                  <span>
                    <strong>{s.id}</strong> {s.label}
                  </span>
                  <button
                    type="button"
                    className={active ? 'secondary' : 'danger'}
                    onClick={() => run(active ? s.clear(tank) : s.inject(tank))}
                  >
                    {active ? 'Retirer' : 'Déclencher'}
                  </button>
                </li>
              )
            })}
            <li className={parkRoomRaised ? 'active' : ''}>
              <span>
                <strong>INC-08</strong> Panne de clim : local +8 °C, tout le parc
              </span>
              <button
                type="button"
                className={parkRoomRaised ? 'secondary' : 'danger'}
                onClick={() =>
                  run(() =>
                    Promise.all(
                      (tanks ?? []).map((t) =>
                        sim.perturb(t.id, 'room_c', parkRoomRaised ? { set: 22 } : { offset: 8 }),
                      ),
                    ),
                  )
                }
              >
                {parkRoomRaised ? 'Retirer' : 'Déclencher'}
              </button>
            </li>
            <li>
              <span>
                <strong>INC-10</strong> Commande dangereuse : +3 °C d’un coup, depuis la vue bassin
              </span>
              <Link className="button" to={`/bassins/${tank.id}`}>
                Vue bassin
              </Link>
            </li>
          </ul>

          <SectionHeader title="État et injections libres" aside={`bassin ${tank.id}`} />
          <TankPanel tank={tank} run={run} />
        </>
      )}

      <SectionHeader
        title="Journal des injections"
        aside={journal.length > 0 && `${journal.length} injection${journal.length > 1 ? 's' : ''}`}
      />
      <InjectionJournal journal={journal} now={now} />
    </section>
  )
}

function TankPanel({ tank, run }: { tank: SimTank; run: (a: Action) => Promise<void> }) {
  const faults = Object.entries(tank.faults)
  return (
    <div className="console-grid">
      <div className="panel">
        <h3>État physique vrai</h3>
        <dl className="key-values">
          {Object.entries(PERTURBABLE).map(([q, info]) => (
            <div key={q} className="key-value">
              <dt>{info.label}</dt>
              <dd className="measure">
                {formatNumber(Number(tank.state[q]), info.digits)}
                {info.unit && <span className="unit"> {info.unit}</span>}
              </dd>
            </div>
          ))}
          <div className="key-value">
            <dt>Nourriture en décomposition</dt>
            <dd className="measure">
              {formatNumber(Number(tank.state.food_mg_l), 3)}
              <span className="unit"> mg/L</span>
            </dd>
          </div>
        </dl>
        <p className="muted">
          Actionneurs :{' '}
          {Object.entries(tank.actuators)
            .filter(([, on]) => on)
            .map(([a]) => ACTUATOR_LABELS[a] ?? a)
            .join(', ') || 'tout arrêté'}
          {' · '}
          Réseau :{' '}
          <strong className={tank.network_connected ? 'ok' : 'error'}>
            {tank.network_connected ? 'connecté' : 'coupé'}
          </strong>
        </p>
      </div>

      <div className="panel">
        <h3>Défauts en cours</h3>
        {faults.length === 0 ? (
          <p className="muted">Aucun défaut en cours.</p>
        ) : (
          <ul className="fault-list">
            {faults.map(([device, f]) => (
              <li key={device}>
                <span>
                  <strong>{device}</strong>{' '}
                  {SENSOR_FAULTS[f.type] ?? ACTUATOR_FAULTS[f.type] ?? CLOCK_FAULTS[f.type] ?? f.type}
                  {f.rate !== undefined && ` (${f.rate} /h)`}
                  {f.offset_s !== undefined && ` (${f.offset_s} s)`}
                </span>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => run(() => sim.clearFault(tank.id, device))}
                >
                  Retirer
                </button>
              </li>
            ))}
          </ul>
        )}
        <button type="button" onClick={() => run(() => sim.feeding(tank.id))}>
          Nourrir (pic d’ammoniaque dans 2 à 3 h)
        </button>
      </div>

      <PerturbForm tank={tank} run={run} />
      <FaultForm tank={tank} run={run} />
    </div>
  )
}

function PerturbForm({ tank, run }: { tank: SimTank; run: (a: Action) => Promise<void> }) {
  const [quantity, setQuantity] = useState('temperature_c')
  const [mode, setMode] = useState<'set' | 'offset'>('offset')
  const [value, setValue] = useState('')
  const info = PERTURBABLE[quantity]
  return (
    <form
      className="panel"
      onSubmit={(e) => {
        e.preventDefault()
        const number = Number(value.replace(',', '.'))
        if (value.trim() === '' || !Number.isFinite(number)) return
        void run(() =>
          sim.perturb(tank.id, quantity, mode === 'set' ? { set: number } : { offset: number }),
        )
      }}
    >
      <h3>Perturbation libre</h3>
      <label className="field">
        Grandeur
        <select value={quantity} onChange={(e) => setQuantity(e.target.value)}>
          {Object.entries(PERTURBABLE).map(([q, i]) => (
            <option key={q} value={q}>
              {i.label}
            </option>
          ))}
        </select>
      </label>
      <div className="segmented" role="group" aria-label="Type de perturbation">
        <button type="button" aria-pressed={mode === 'offset'} onClick={() => setMode('offset')}>
          Décaler de
        </button>
        <button type="button" aria-pressed={mode === 'set'} onClick={() => setMode('set')}>
          Fixer à
        </button>
      </div>
      <label className="field">
        Valeur
        <input
          inputMode="decimal"
          size={6}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder={info.unit || quantityInfo(quantity).unit}
        />
      </label>
      <button type="submit">Appliquer</button>
    </form>
  )
}

function FaultForm({ tank, run }: { tank: SimTank; run: (a: Action) => Promise<void> }) {
  const [device, setDevice] = useState('S01')
  const isSensor = device in SENSORS
  const isClock = device === 'clock'
  const types = isSensor ? SENSOR_FAULTS : isClock ? CLOCK_FAULTS : ACTUATOR_FAULTS
  const [type, setType] = useState('stuck')
  const [amount, setAmount] = useState('')
  const current = type in types ? type : Object.keys(types)[0]
  const needsAmount = current === 'drift' || current === 'offset'

  return (
    <form
      className="panel"
      onSubmit={(e) => {
        e.preventDefault()
        const number = Number(amount.replace(',', '.'))
        if (needsAmount && (amount.trim() === '' || !Number.isFinite(number))) return
        const extra = current === 'drift' ? { rate: number } : current === 'offset' ? { offset_s: number } : {}
        void run(() => sim.fault(tank.id, { device, type: current, ...extra }))
      }}
    >
      <h3>Défaut d’équipement</h3>
      <label className="field">
        Équipement
        <select value={device} onChange={(e) => setDevice(e.target.value)}>
          <optgroup label="Capteurs">
            {Object.entries(SENSORS).map(([s, l]) => (
              <option key={s} value={s}>
                {s} {l}
              </option>
            ))}
          </optgroup>
          <optgroup label="Actionneurs">
            {Object.entries(ACTUATOR_LABELS).map(([a, l]) => (
              <option key={a} value={a}>
                {a} {l}
              </option>
            ))}
          </optgroup>
          <option value="clock">Horloge du bassin</option>
        </select>
      </label>
      <label className="field">
        Défaut
        <select value={current} onChange={(e) => setType(e.target.value)}>
          {Object.entries(types)
            .filter(([t]) => t !== 'unprimed' || device === 'A04')
            .map(([t, l]) => (
              <option key={t} value={t}>
                {l}
              </option>
            ))}
        </select>
      </label>
      {needsAmount && (
        <label className="field">
          {current === 'drift' ? 'Dérive par heure' : 'Décalage (s simulées)'}
          <input
            inputMode="decimal"
            size={6}
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
          />
        </label>
      )}
      <button type="submit" className="danger">
        Injecter
      </button>
    </form>
  )
}

const ACTION_LABELS: Record<string, string> = {
  perturb: 'Perturbation',
  fault: 'Défaut',
  fault_cleared: 'Retrait',
  network: 'Réseau',
  feeding: 'Nourrissage',
  clock_factor: 'Facteur de temps',
}

function describe(i: Injection): string {
  const d = i.detail
  switch (i.action) {
    case 'perturb':
      return `${PERTURBABLE[String(d.quantity)]?.label ?? d.quantity} : ${d.before} → ${d.after}`
    case 'fault': {
      const type = String(d.type)
      const label = SENSOR_FAULTS[type] ?? ACTUATOR_FAULTS[type] ?? CLOCK_FAULTS[type] ?? type
      return d.device === 'clock' ? label : `${d.device} ${label.toLowerCase()}`
    }
    case 'fault_cleared':
      return `${d.device} rétabli`
    case 'network':
      return d.connected ? 'reconnecté' : 'coupé'
    case 'feeding':
      return `${d.amount_mg_l} mg/L`
    case 'clock_factor':
      return `×${d.before} → ×${d.after}`
    default:
      return JSON.stringify(d)
  }
}

function elapsed(fromIso: string, now: number): string {
  const s = Math.max(0, Math.round((now - Date.parse(fromIso)) / 1000))
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`
}

function InjectionJournal({ journal, now }: { journal: Injection[]; now: number }) {
  if (journal.length === 0) return <Empty>Aucune injection depuis le démarrage du simulateur.</Empty>
  return (
    <div className="table-wrap">
      <table className="measures">
        <thead>
          <tr>
            <th scope="col">Temps simulé</th>
            <th scope="col">Il y a (réel)</th>
            <th scope="col">Bassin</th>
            <th scope="col">Action</th>
            <th scope="col">Détail</th>
          </tr>
        </thead>
        <tbody>
          {[...journal].reverse().map((i) => (
            <tr key={i.id}>
              <td className="num">{formatSimTime(i.sim_time)}</td>
              <td className="num">{elapsed(i.real_time, now)}</td>
              <td>{i.tank ?? 'parc'}</td>
              <td>{ACTION_LABELS[i.action] ?? i.action}</td>
              <td>{describe(i)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
