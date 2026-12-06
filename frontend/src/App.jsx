import { useEffect, useState } from 'react'

const API = 'http://127.0.0.1:8000'

const PAGES = {
  dashboard: 'Dashboard',
  funds: 'Funds',
  clients: 'Clients',
  review: 'Review',
}

function currentPage() {
  const key = window.location.hash.replace('#/', '')
  return PAGES[key] ? key : 'dashboard'
}

function DataTable({ path, columns }) {
  const [rows, setRows] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    fetch(`${API}${path}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then(setRows)
      .catch((e) => setError(e.message))
  }, [path])

  if (error) return <p className="error">Could not load {path}: {error}</p>
  if (!rows) return <p>Loading…</p>
  if (rows.length === 0) return <p>No rows yet. Run the seed script.</p>

  return (
    <table>
      <thead>
        <tr>{columns.map(([, label]) => <th key={label}>{label}</th>)}</tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.id}>
            {columns.map(([key]) => <td key={key}>{row[key] ?? '—'}</td>)}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function Funds() {
  return (
    <>
      <h1>Funds</h1>
      <DataTable
        path="/funds"
        columns={[['id', 'ID'], ['name', 'Name'], ['aliases', 'Aliases'], ['commitment_currency', 'Currency']]}
      />
    </>
  )
}

function Clients() {
  return (
    <>
      <h1>Clients</h1>
      <DataTable
        path="/investors"
        columns={[['id', 'ID'], ['name', 'Name'], ['account_number', 'Account #']]}
      />
      <h2>Holdings</h2>
      <DataTable
        path="/holdings"
        columns={[['id', 'ID'], ['investor_name', 'Investor'], ['fund_name', 'Fund'], ['commitment_amount', 'Commitment']]}
      />
    </>
  )
}

function Placeholder({ title }) {
  return (
    <>
      <h1>{title}</h1>
      <p>Coming in a later part.</p>
    </>
  )
}

export default function App() {
  const [page, setPage] = useState(currentPage())

  useEffect(() => {
    const onHash = () => setPage(currentPage())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  return (
    <div className="layout">
      <nav>
        <div className="brand">Fund Intake</div>
        {Object.entries(PAGES).map(([key, label]) => (
          <a key={key} href={`#/${key}`} className={page === key ? 'active' : ''}>
            {label}
          </a>
        ))}
      </nav>
      <main>
        {page === 'funds' && <Funds />}
        {page === 'clients' && <Clients />}
        {page === 'dashboard' && <Placeholder title="Dashboard" />}
        {page === 'review' && <Placeholder title="Review" />}
      </main>
    </div>
  )
}
