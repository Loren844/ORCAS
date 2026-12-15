import { NavLink, Route, Routes } from 'react-router-dom'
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
  const { connection, site } = useParc()
  return (
    <>
      <header className="topbar">
        <span className="brand">ORCA</span>
        {site && <span className="muted">{site}</span>}
        <nav>
          <NavLink to="/" end>
            Parc
          </NavLink>
          <NavLink to="/historique">Historique</NavLink>
          <NavLink to="/console">Console d’incidents</NavLink>
        </nav>
        <span className={`connection connection-${connection}`}>
          {CONNECTION_LABELS[connection]}
        </span>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<ParcPage />} />
          <Route path="/bassins/:tankId" element={<BassinPage />} />
          <Route path="/historique" element={<HistoriquePage />} />
          <Route path="/console" element={<ConsolePage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </main>
    </>
  )
}
