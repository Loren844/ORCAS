import { NavLink, Route, Routes } from 'react-router-dom'
import BassinPage from './pages/BassinPage.tsx'
import ConsolePage from './pages/ConsolePage.tsx'
import HistoriquePage from './pages/HistoriquePage.tsx'
import NotFoundPage from './pages/NotFoundPage.tsx'
import ParcPage from './pages/ParcPage.tsx'

export default function App() {
  return (
    <>
      <header className="topbar">
        <span className="brand">ORCA</span>
        <nav>
          <NavLink to="/" end>
            Parc
          </NavLink>
          <NavLink to="/historique">Historique</NavLink>
          <NavLink to="/console">Console d’incidents</NavLink>
        </nav>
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
