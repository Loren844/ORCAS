import { Link } from 'react-router-dom'
import { PageHeader } from '../components.tsx'

export default function NotFoundPage() {
  return (
    <section>
      <PageHeader
        title="Page introuvable"
        subtitle={<Link to="/">Retour au parc</Link>}
      />
    </section>
  )
}
