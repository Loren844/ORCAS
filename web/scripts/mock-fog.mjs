// Faux serveur de parc pour développer l'interface sans broker, base ni contrôleurs.
//
// Sert le WebSocket `/ws` du contrat (docs/contracts/fog-api.md) sur le port 8001 (ORCA_MOCK_PORT)
// avec les bassins de config/tanks.yaml. Le temps simulé avance 60 fois plus vite que le temps
// réel : un Rapport de bassin toutes les 5 s par bassin (5 min simulées).
//
// Scénarios joués en boucle, pour voir chaque cas de l'interface :
//   - 1er bassin : nominal ;
//   - 2e : contrôleur coupé 20 s toutes les 60 s (Last Will puis retour en ligne) ;
//   - 3e : O₂ SUSPECTE (écart entre les sondes redondantes), couverture dégradée ;
//   - 4e : température qui dérive jusqu'en ALERTE ;
//   - 5e : pH INVALIDE (sonde muette) : valeur manquante, couverture dégradée ;
//   - 6e : O₂ bas (CRITIQUE), salinité SUSPECTE (valeur figée), température INTERPOLÉE.
//
// Lancement : `npm run mock` puis, dans un autre terminal, `npm run dev:mock`.

import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { WebSocketServer } from 'ws'

const PORT = Number(process.env.ORCA_MOCK_PORT ?? 8001)
const FACTOR = 60
const WINDOW_MS = 5 * 60 * 1000
const REPORT_EVERY_MS = WINDOW_MS / FACTOR

const SIM_START = Date.parse('2026-12-01T08:00:00Z')
const REAL_START = Date.now()
const simNow = () => new Date(SIM_START + (Date.now() - REAL_START) * FACTOR)

/** Lecture minimale de config/tanks.yaml (id, label, profile) : pas de dépendance YAML. */
function loadPark() {
  const fallback = {
    site: 'parc-nice',
    tanks: ['a1', 'a2', 'b1', 'b2', 'c1', 'c2'].map((id) => ({
      id,
      label: null,
      profile: id[0].toUpperCase(),
    })),
  }
  let text
  try {
    text = readFileSync(new URL('../../config/tanks.yaml', import.meta.url), 'utf8')
  } catch {
    return fallback
  }
  const site = /^site:\s*(\S+)/m.exec(text)?.[1] ?? fallback.site
  const tanks = []
  for (const block of text.split(/^\s*- id:/m).slice(1)) {
    const id = block.split('\n')[0].trim()
    const label = /^\s*label:\s*(.+)$/m.exec(block)?.[1].trim() ?? null
    const profile = /^\s*profile:\s*(\S+)/m.exec(block)?.[1] ?? 'A'
    tanks.push({ id, label, profile })
  }
  return tanks.length ? { site, tanks } : fallback
}

const park = loadPark()
const bootIds = new Map(park.tanks.map((t) => [t.id, randomUUID()]))

const TARGETS = {
  A: { temperature_c: 26, ph: 8.2, o2_mg_l: 6.8, salinity_ppt: 35, nh3_mg_l: 0.008 },
  B: { temperature_c: 26, ph: 6.5, o2_mg_l: 7.0, nh3_mg_l: 0.01 },
  C: { temperature_c: 16, ph: 8.1, o2_mg_l: 8.0, salinity_ppt: 37, nh3_mg_l: 0.006 },
}
const COMMON = { flow_l_min: 120, power_w: 450, reagent_pct: 74 }
const NOISE = {
  temperature_c: 0.05,
  ph: 0.01,
  o2_mg_l: 0.05,
  salinity_ppt: 0.1,
  nh3_mg_l: 0.0005,
  flow_l_min: 2,
  power_w: 15,
  reagent_pct: 0.1,
}

const gauss = () => {
  const u = 1 - Math.random()
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * Math.random())
}

function aggregate(quantity, mean) {
  const sigma = NOISE[quantity] ?? 0.05
  const m = mean + gauss() * sigma * 0.3
  return {
    mean: round(m),
    min: round(m - sigma * 1.8),
    max: round(m + sigma * 1.8),
    std: round(sigma),
    n_valid: quantity === 'salinity_ppt' ? 1 : 5,
    n_rejected: 0,
    quality: 'VALIDE',
  }
}

const round = (v) => Math.round(v * 10000) / 10000

function buildReport(tank, index, seq, end) {
  const start = new Date(end.getTime() - WINDOW_MS)
  const targets = { ...(TARGETS[tank.profile] ?? TARGETS.A), ...COMMON }
  const aggregates = Object.fromEntries(
    Object.entries(targets).map(([q, v]) => [q, aggregate(q, v)]),
  )
  const diagnostics = []
  let level = 'NOMINAL'
  let degraded = false

  switch (index % 6) {
    case 2: {
      const o2 = aggregates.o2_mg_l
      Object.assign(o2, {
        mean: round(o2.mean + 1.4),
        min: round(o2.min + 1.4),
        max: round(o2.max + 1.4),
        quality: 'SUSPECTE',
        reason: 'Écart entre les sondes redondantes S04 et S05 supérieur à 3σ',
      })
      diagnostics.push({ device: 'S04', status: 'SUSPECT', detail: 'Biais croissant (encrassement probable)' })
      level = 'SURVEILLANCE'
      degraded = true
      break
    }
    case 3: {
      const drift = Math.min(2.5, (seq % 30) * 0.12)
      const t = aggregates.temperature_c
      Object.assign(t, { mean: round(t.mean + drift), min: round(t.min + drift), max: round(t.max + drift) })
      level = drift > 1.5 ? 'ALERTE' : drift > 0.8 ? 'SURVEILLANCE' : 'NOMINAL'
      break
    }
    case 4: {
      aggregates.ph = {
        mean: null,
        min: null,
        max: null,
        std: null,
        n_valid: 0,
        n_rejected: 5,
        quality: 'INVALIDE',
        reason: 'Absence de réponse Modbus de la sonde S03',
      }
      diagnostics.push({ device: 'S03', status: 'DEFAILLANT', detail: 'Sonde muette depuis 08:20' })
      degraded = true
      level = 'SURVEILLANCE'
      break
    }
    case 5: {
      const o2 = aggregates.o2_mg_l
      Object.assign(o2, { mean: 4.1, min: 3.9, max: 4.3 })
      if (aggregates.salinity_ppt) {
        Object.assign(aggregates.salinity_ppt, {
          min: aggregates.salinity_ppt.mean,
          max: aggregates.salinity_ppt.mean,
          std: 0,
          quality: 'SUSPECTE',
          reason: 'Valeur figée : écart-type nul sur 6 h',
        })
      }
      Object.assign(aggregates.temperature_c, {
        n_valid: 0,
        n_rejected: 0,
        quality: 'INTERPOLEE',
        reason: 'Sondes S01 et S02 muettes : valeur prédite par le modèle local',
      })
      diagnostics.push({ device: 'S06', status: 'SUSPECT', detail: 'Valeur figée' })
      level = 'CRITIQUE'
      degraded = true
      break
    }
  }

  return {
    schema_version: 1,
    identity: {
      site: park.site,
      tank: tank.id,
      config_version: 1,
      seq,
      boot_id: bootIds.get(tank.id),
    },
    window: { start: start.toISOString(), end: end.toISOString(), clock_synced: true },
    aggregates,
    state: { level, degraded, mode: 'AUTO' },
    diagnostics,
    local_model: { temperature_c: { residual: 0.02, sigma: 0.1 }, o2_mg_l: { residual: 0.05, sigma: 0.2 } },
    commands: [],
  }
}

// État courant du parc, tel que le fog le garderait en mémoire.
const states = new Map(
  park.tanks.map((t) => [
    t.id,
    {
      ...t,
      presence: { online: true, since: simNow().toISOString(), reason: 'online' },
      received_at: null,
      report: null,
    },
  ]),
)
let seq = 0

const server = createServer((req, res) => {
  if (req.url === '/health') {
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(JSON.stringify({ status: 'ok' }))
    return
  }
  res.writeHead(404, { 'content-type': 'application/json' })
  res.end(JSON.stringify({ detail: 'Not Found' }))
})
const wss = new WebSocketServer({ server, path: '/ws' })

const broadcast = (message) => {
  const data = JSON.stringify(message)
  for (const client of wss.clients) if (client.readyState === client.OPEN) client.send(data)
}

wss.on('connection', (socket) => {
  socket.send(JSON.stringify({ type: 'snapshot', site: park.site, tanks: [...states.values()] }))
})

function tick() {
  seq += 1
  const now = simNow()
  park.tanks.forEach((tank, index) => {
    const state = states.get(tank.id)
    // 2e bassin : hors ligne 20 s toutes les 60 s.
    const online = index % 6 !== 1 || (Date.now() - REAL_START) % 60_000 < 40_000
    if (online !== state.presence.online) {
      state.presence = { online, since: now.toISOString(), reason: online ? 'online' : 'last_will' }
      broadcast({ type: 'presence', tank: tank.id, ...state.presence })
    }
    if (!online) return
    const receivedAt = new Date(now.getTime() + 1000).toISOString()
    state.report = buildReport(tank, index, seq, now)
    state.received_at = receivedAt
    broadcast({ type: 'report', tank: tank.id, received_at: receivedAt, report: state.report })
  })
}

tick()
setInterval(tick, REPORT_EVERY_MS)

server.listen(PORT, () => {
  console.log(`Faux serveur de parc : ws://localhost:${PORT}/ws (${park.tanks.length} bassins, ×${FACTOR})`)
})
