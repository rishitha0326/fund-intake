import { useEffect, useState } from 'react'
import Review from './Review.jsx'
import { Dashboard, FundPage, InvestorPage, InvestorTable } from './Dashboard.jsx'

const API = 'http://127.0.0.1:8000'

const PAGES = {
  dashboard: 'Dashboard',
  upload: 'Upload',
  funds: 'Funds',
  clients: 'Clients',
  review: 'Review',
}

// Routes: #/<page>, plus #/funds/:id and #/investors/:id (Part 10).
function currentRoute() {
  const parts = window.location.hash.replace(/^#\/?/, '').split('/')
  if (parts[0] === 'funds' && /^\d+$/.test(parts[1] ?? '')) return { page: 'funds', fundId: parts[1] }
  if (parts[0] === 'investors' && /^\d+$/.test(parts[1] ?? '')) return { page: 'clients', investorId: parts[1] }
  return { page: PAGES[parts[0]] ? parts[0] : 'dashboard' }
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
      <p className="muted">Totals across funds, posted rows only.</p>
      <InvestorTable api={API} />
      <h2>Holdings</h2>
      <DataTable
        path="/holdings"
        columns={[['id', 'ID'], ['investor_name', 'Investor'], ['fund_name', 'Fund'], ['commitment_amount', 'Commitment']]}
      />
    </>
  )
}

// SQLite timestamps come back without a zone; they are UTC.
function utcDate(s) {
  return new Date(/(Z|[+-]\d\d:?\d\d)$/.test(s) ? s : `${s}Z`)
}

function Upload() {
  const [file, setFile] = useState(null)
  const [result, setResult] = useState(null)
  const [docs, setDocs] = useState([])
  const [alerts, setAlerts] = useState([])
  const [error, setError] = useState(null)

  const refresh = () => {
    Promise.all([fetch(`${API}/documents`), fetch(`${API}/alerts`)])
      .then(async ([d, a]) => {
        if (!d.ok || !a.ok) throw new Error(`HTTP ${d.status}/${a.status}`)
        setDocs(await d.json())
        setAlerts(await a.json())
        setError(null)
      })
      .catch((e) => setError(e.message))
  }

  useEffect(refresh, [])

  const onUpload = async (e) => {
    e.preventDefault()
    if (!file) return
    const form = new FormData()
    form.append('file', file)
    try {
      const r = await fetch(`${API}/documents`, { method: 'POST', body: form })
      const body = await r.json()
      if (r.status === 202) setResult(`Uploaded: ${body.filename} (processing in the background)`)
      else if (r.status === 409)
        setResult(`Duplicate: this file was already uploaded (existing document #${body.existing_document_id})`)
      else if (r.status === 422) setResult(`Rejected: ${body.detail}`)
      else setResult(`Unexpected response: HTTP ${r.status}`)
    } catch (err) {
      setResult(`Upload failed: ${err.message}`)
    }
    refresh()
  }

  const resolve = async (id) => {
    await fetch(`${API}/alerts/${id}/resolve`, { method: 'POST' })
    refresh()
  }

  return (
    <>
      <h1>Upload</h1>
      <form onSubmit={onUpload}>
        <input type="file" accept=".pdf" onChange={(e) => setFile(e.target.files[0] ?? null)} />{' '}
        <button type="submit" disabled={!file}>Upload</button>
      </form>
      {result && <p>{result}</p>}
      {error && <p className="error">Could not load: {error}</p>}

      <h2>Documents</h2>
      {docs.length === 0 ? (
        <p>No documents yet.</p>
      ) : (
        <table>
          <thead>
            <tr><th>ID</th><th>Filename</th><th>Status</th><th>Uploaded</th></tr>
          </thead>
          <tbody>
            {docs.map((d) => (
              <tr key={d.id}>
                <td>{d.id}</td>
                <td><a href={`${API}/documents/${d.id}/file`} target="_blank" rel="noreferrer">{d.filename}</a></td>
                <td>{d.status}</td>
                <td>{utcDate(d.created_at).toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>Unresolved alerts</h2>
      {alerts.length === 0 ? (
        <p>No unresolved alerts.</p>
      ) : (
        <ul>
          {alerts.map((a) => (
            <li key={a.id}>
              [{a.severity}] {a.message}{' '}
              <button onClick={() => resolve(a.id)}>Resolve</button>
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

export default function App() {
  const [route, setRoute] = useState(currentRoute())
  const { page } = route

  useEffect(() => {
    const onHash = () => setRoute(currentRoute())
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
        {page === 'funds' && (route.fundId ? <FundPage key={route.fundId} api={API} id={route.fundId} /> : <Funds />)}
        {page === 'clients' &&
          (route.investorId ? <InvestorPage key={route.investorId} api={API} id={route.investorId} /> : <Clients />)}
        {page === 'dashboard' && <Dashboard api={API} />}
        {page === 'upload' && <Upload />}
        {page === 'review' && <Review api={API} />}
      </main>
    </div>
  )
}
