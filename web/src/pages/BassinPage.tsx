import { Link, useParams } from 'react-router-dom'

export default function BassinPage() {
  const { tankId } = useParams()
  return (
    <section>
      <p>
        <Link to="/">← Parc</Link>
      </p>
      <h1>Bassin {tankId}</h1>
      <p className="muted">Mesures, actionneurs et journal des commandes : à venir.</p>
    </section>
  )
}
