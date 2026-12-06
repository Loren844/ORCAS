import { Link } from 'react-router-dom'

export default function NotFoundPage() {
  return (
    <section>
      <h1>Page introuvable</h1>
      <p>
        <Link to="/">Retour au parc</Link>
      </p>
    </section>
  )
}
