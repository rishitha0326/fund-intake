// Part 11: one shared layout. Left nav with the review badge, top bar with the
// reviewer name and (on dashboard, fund and investor pages) the as-of picker.
import { useCallback, useEffect, useState } from 'react'
import { get, setReviewer, useOnChanged, useReviewer } from './api.js'

export const NAV = [
  ['dashboard', 'Dashboard'],
  ['review', 'Review'],
  ['upload', 'Upload'],
  ['funds', 'Funds'],
  ['clients', 'Clients'],
  ['alerts', 'Alerts'],
  ['chat', 'Chat'],
]

function useReviewCount() {
  const [count, setCount] = useState(null)
  const load = useCallback(() => {
    get('/review/queue').then((q) => setCount(q.length)).catch(() => setCount(null))
  }, [])
  useEffect(() => {
    load()
    const id = setInterval(load, 5000)
    return () => clearInterval(id)
  }, [load])
  useOnChanged(load)
  return count
}

function ReviewerField() {
  const reviewer = useReviewer()
  const [draft, setDraft] = useState(reviewer)
  const [editing, setEditing] = useState(!reviewer)
  useEffect(() => { setDraft(reviewer); if (!reviewer) setEditing(true) }, [reviewer])

  if (!editing)
    return (
      <div className="reviewer" data-testid="reviewer-display">
        Reviewing as <strong data-testid="reviewer-name">{reviewer}</strong>{' '}
        <button className="link" data-testid="reviewer-change" onClick={() => setEditing(true)}>Change</button>
      </div>
    )
  const save = (e) => {
    e.preventDefault()
    const name = draft.trim()
    if (!name || name.length > 80) return
    setReviewer(name)
    setEditing(false)
  }
  return (
    <form className="reviewer" onSubmit={save}>
      <label>
        Your name{' '}
        <input data-testid="reviewer-input" value={draft} maxLength={80} placeholder="needed to approve or resolve"
          onChange={(e) => setDraft(e.target.value)} />
      </label>{' '}
      <button type="submit" data-testid="reviewer-save" disabled={!draft.trim()}>Save</button>
    </form>
  )
}

function AsOfPicker({ asOf, setAsOf }) {
  return (
    <div className="asof" data-testid="asof">
      <label>
        As of{' '}
        <input type="date" data-testid="asof-input" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
      </label>{' '}
      {asOf
        ? <button className="link" data-testid="asof-clear" onClick={() => setAsOf('')}>Show all dates</button>
        : <span className="muted">all posted rows</span>}
    </div>
  )
}

export default function Layout({ page, showAsOf, asOf, setAsOf, children }) {
  const reviewCount = useReviewCount()
  return (
    <div className="layout">
      <nav data-testid="nav">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">FI</span>
          <span className="brand-text">Fund Intake<span className="brand-sub">Fund operations</span></span>
        </div>
        {NAV.map(([key, label]) => (
          <a key={key} href={`#/${key}`} data-testid={`nav-${key}`} className={page === key ? 'active' : ''}
            aria-current={page === key ? 'page' : undefined}>
            {label}
            {key === 'review' && reviewCount > 0 && (
              <span className="nav-badge" data-testid="review-badge" aria-label={`${reviewCount} documents need review`}>
                {reviewCount}
              </span>
            )}
          </a>
        ))}
      </nav>
      <div className="main-col">
        <header className="topbar">
          <ReviewerField />
          {showAsOf && <AsOfPicker asOf={asOf} setAsOf={setAsOf} />}
        </header>
        <main>{children}</main>
      </div>
    </div>
  )
}
