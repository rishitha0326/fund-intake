// Part 11: shared loading, empty and error states. Every page uses these.

export function Loading({ what = 'data' }) {
  return (
    <p className="state state-loading" data-testid="loading" role="status">
      <span className="spinner" aria-hidden="true" /> Loading {what}…
    </p>
  )
}

export function Empty({ children, testid = 'empty-state' }) {
  return <div className="empty" data-testid={testid}>{children}</div>
}

export function ErrorState({ message, onRetry }) {
  return (
    <div className="state state-error" data-testid="error-state" role="alert">
      <span aria-hidden="true">⚠</span> <strong>Something went wrong.</strong> {message}{' '}
      {onRetry && <button data-testid="retry" onClick={onRetry}>Retry</button>}
    </div>
  )
}

/**
 * Renders loading / error / empty / content for a useApi() result.
 *   <Async q={q} what="documents" empty="No documents yet." isEmpty={(d) => d.length === 0}>
 *     {(data) => ...}
 *   </Async>
 */
export function Async({ q, what, empty, isEmpty = (d) => Array.isArray(d) && d.length === 0, children }) {
  if (q.error) return <ErrorState message={q.error} onRetry={q.reload} />
  if (q.data == null) return <Loading what={what} />
  if (empty && isEmpty(q.data)) return <Empty>{empty}</Empty>
  return children(q.data)
}

/** A status chip: text always present, color only reinforces it. */
export function StatusBadge({ status, testid }) {
  const tone = { needs_review: 'warn', rejected: 'error', completed: 'ok', posted: 'ok', draft: '' }[status] ?? ''
  const label = {
    needs_review: 'Needs review', rejected: 'Rejected', completed: 'Completed', processing: 'Processing',
    uploaded: 'Uploaded', posted: 'Posted', draft: 'Draft',
  }[status] ?? status
  return <span className={`badge ${tone ? `badge-${tone}` : ''}`} data-testid={testid}>{label}</span>
}
