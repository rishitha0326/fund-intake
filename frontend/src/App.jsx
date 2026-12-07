import { useCallback, useEffect, useState } from 'react'
import Alerts from './Alerts.jsx'
import Chat from './Chat.jsx'
import { money, useApi } from './api.js'
import { Dashboard, FundPage, InvestorPage, InvestorTable } from './Dashboard.jsx'
import Layout, { NAV } from './Layout.jsx'
import Review from './Review.jsx'
import { Async } from './ui.jsx'
import Upload from './Upload.jsx'

const PAGES = Object.fromEntries(NAV)

// Routes: #/<page>, plus #/funds/:id, #/investors/:id (Part 10) and #/review/:id (Part 11).
function currentRoute() {
  const parts = window.location.hash.replace(/^#\/?/, '').split('/')
  const id = /^\d+$/.test(parts[1] ?? '') ? parts[1] : null
  if (parts[0] === 'funds' && id) return { page: 'funds', fundId: id }
  if (parts[0] === 'investors' && id) return { page: 'clients', investorId: id }
  if (parts[0] === 'review') return { page: 'review', docId: id }
  return { page: PAGES[parts[0]] ? parts[0] : 'dashboard' }
}

function Funds() {
  const q = useApi('/dashboard')
  return (
    <>
      <h1>Funds</h1>
      <Async q={q} what="funds" empty="No funds yet. Run the seed script (cd backend && python seed.py)."
        isEmpty={(d) => d.funds.length === 0}>
        {(data) => (
          <table data-testid="funds-table">
            <thead>
              <tr><th>Fund</th><th>Currency</th><th className="num">Holdings</th><th className="num">Commitment</th>
                <th className="num">Called</th><th className="num">Distributed</th></tr>
            </thead>
            <tbody>
              {data.funds.map((f) => (
                <tr key={f.fund_id}>
                  <td><a href={`#/funds/${f.fund_id}`}>{f.fund_name}</a></td>
                  <td>{f.currency}</td>
                  <td className="num">{f.holding_count}</td>
                  <td className="num">{money(f.commitment, f.currency)}</td>
                  <td className="num">{money(f.called, f.currency)}</td>
                  <td className="num">{money(f.distributed, f.currency)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Async>
    </>
  )
}

function Clients() {
  return (
    <>
      <h1>Clients</h1>
      <p className="muted">Totals across funds, posted rows only.</p>
      <InvestorTable />
    </>
  )
}

export default function App() {
  const [route, setRoute] = useState(currentRoute())
  const [asOf, setAsOf] = useState('')
  const { page } = route

  useEffect(() => {
    const onHash = () => setRoute(currentRoute())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const navigate = useCallback((hash, replace = false) => {
    if (replace) {
      window.history.replaceState(null, '', hash)
      setRoute(currentRoute())
    } else {
      window.location.hash = hash
    }
  }, [])

  // The as-of picker appears on the dashboard, fund and investor pages.
  const showAsOf = page === 'dashboard' || Boolean(route.fundId) || Boolean(route.investorId)

  return (
    <Layout page={page} showAsOf={showAsOf} asOf={asOf} setAsOf={setAsOf}>
      {page === 'dashboard' && <Dashboard asOf={asOf} />}
      {page === 'review' && <Review docId={route.docId} navigate={navigate} />}
      {page === 'upload' && <Upload />}
      {page === 'funds' && (route.fundId ? <FundPage key={route.fundId} id={route.fundId} asOf={asOf} /> : <Funds />)}
      {page === 'clients' &&
        (route.investorId ? <InvestorPage key={route.investorId} id={route.investorId} asOf={asOf} /> : <Clients />)}
      {page === 'alerts' && <Alerts />}
      {page === 'chat' && <Chat />}
    </Layout>
  )
}
