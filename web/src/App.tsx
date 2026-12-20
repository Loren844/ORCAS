import { NavLink, Route, Routes, useMatch } from 'react-router-dom'
import { OperatorField } from './alerts.tsx'
import AlertesPage from './pages/AlertesPage.tsx'
import BassinPage from './pages/BassinPage.tsx'
import ConsolePage from './pages/ConsolePage.tsx'
import HistoriquePage from './pages/HistoriquePage.tsx'
import NotFoundPage from './pages/NotFoundPage.tsx'
import ParcPage from './pages/ParcPage.tsx'
import { useParc } from './realtime.ts'

const CONNECTION_LABELS = {
  connecting: 'Connexion…',
  open: 'Temps réel',
  closed: 'Hors connexion',
} as const

export default function App() {
  // Abonnement au niveau de l'application : la connexion temps réel survit aux changements de page.
  const { connection, site, alerts } = useParc()
  const toAck = alerts.filter((a) => a.status === 'OUVERTE')
  const critical = toAck.some((a) => a.severity === 'critique')
  // La vue d'un bassin fait partie du parc : l'onglet reste allumé.
  const inTank = useMatch('/bassins/:tankId') !== null
  return (
    <>
      <header className="topbar">
        <span className="brand">ORCA</span>
        {site && <span className="muted">{site}</span>}
        <nav>
          <NavLink to="/" end className={({ isActive }) => (isActive || inTank ? 'active' : '')}>
            Parc
          </NavLink>
          <NavLink to="/alertes">
            Alertes
            {toAck.length > 0 && (
              <span
                className={`count ${critical ? 'severity-critique' : 'severity-majeure'}`}
                title={`${toAck.length} alerte(s) à acquitter`}
              >
                {toAck.length}
              </span>
            )}
          </NavLink>
          <NavLink to="/historique">Historique</NavLink>
          <NavLink to="/console">Console d’incidents</NavLink>
        </nav>
        <OperatorField />
        <span className={`connection connection-${connection}`}>
          {CONNECTION_LABELS[connection]}
        </span>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<ParcPage />} />
          <Route path="/bassins/:tankId" element={<BassinPage />} />
          <Route path="/alertes" element={<AlertesPage />} />
          <Route path="/historique" element={<HistoriquePage />} />
          <Route path="/console" element={<ConsolePage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </main>
    </>
  )
}
