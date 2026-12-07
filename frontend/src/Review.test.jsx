// Review page UX: plain-language alerts, next-action lines, grouped and searchable
// queue, Reprocess and Resolve buttons, empty-state actions, step indicator,
// summary header and the PDF/drafts layout controls.
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { API, REVIEWER_KEY } from './api.js'
import Review, { REPROCESS_POLL, groupQueue } from './Review.jsx'
import {
  docSteps, docSummary, nextAction, plainAlertMessage, queueGroup, stepLabel, timeAgo,
} from './review/status.js'

const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const entry = (over = {}) => ({
  id: 1, filename: 'a.pdf', status: 'needs_review', doc_type: 'capital_call', created_at: '2026-12-06 10:00:00',
  unresolved_alert_count: 0, unresolved_error_count: 0, draft_transaction_count: 0, draft_statement_count: 0,
  can_approve_all: false, unassigned_draft_count: 0, open_alert_types: [], pipeline_step: 'finish',
  pipeline_error: null, pipeline_stop_reason: null, pipeline_finished_at: '2026-12-06 10:01:00', ...over,
})

const INTERRUPTED_MSG = 'birch.pdf: processing was interrupted at step queued before it finished. '
  + 'Reprocess to retry (POST /documents/4/reprocess).'

describe('plain-language wording', () => {
  it('removes API paths and step jargon from alert messages', () => {
    const m = plainAlertMessage(INTERRUPTED_MSG, 'birch.pdf')
    expect(m).toBe('Processing was interrupted while waiting to start, before it finished. Reprocess to try again.')
    expect(m).not.toMatch(/POST|\/documents|queued/)
  })

  it('rewrites pipeline and extraction failures', () => {
    expect(plainAlertMessage('x.pdf: processing failed at step classify (APIError: boom). Retry with POST /documents/9/reprocess.', 'x.pdf'))
      .toBe('Processing failed while identifying the document type (APIError: boom). Reprocess to try again.')
    expect(plainAlertMessage('Fields could not be extracted from x.pdf (CassetteMissing: none). It was kept for review; retry with POST /documents/9/extract or /reprocess.', 'x.pdf'))
      .toBe('Fields could not be extracted from x.pdf (CassetteMissing: none). It was kept for review. Reprocess to try again.')
  })

  it('drops match scores and candidate lists and humanizes field names', () => {
    const m = plainAlertMessage("c.pdf: extracted fund 'Cedar II LP'. No fund scored 92 or more (best North IV at 52). "
      + 'Candidates: North IV (id 3, score 52); Granite (id 1, score 42).', 'c.pdf')
    expect(m).toBe("Extracted fund 'Cedar II LP'. No close match among known funds (closest: North IV).")
    expect(plainAlertMessage('c.pdf: notice_date: notice_date 2027-01-15 is after today (2026-12-06).', 'c.pdf'))
      .toBe('Notice date 2027-01-15 is after today (2026-12-06).')
  })

  it('names pipeline steps in words', () => {
    expect(stepLabel(null)).toBe('waiting to start')
    expect(stepLabel('extract_fields')).toBe('extracting fields')
    expect(stepLabel('some_new_step')).toBe('some new step')
  })

  it('formats relative times', () => {
    const now = new Date('2026-12-06T12:00:00Z')
    expect(timeAgo(new Date('2026-12-06T09:00:00Z'), now)).toBe('3 hours ago')
    expect(timeAgo(new Date('2026-12-06T11:59:30Z'), now)).toBe('just now')
  })
})

describe('next action and grouping', () => {
  it('gives each state a clear next step', () => {
    expect(nextAction(entry({ doc_type: null, open_alert_types: ['pipeline_interrupted'] })).text)
      .toBe('Processing was interrupted before it finished. Reprocess to try again.')
    expect(nextAction(entry({ doc_type: null, open_alert_types: ['classification_failed'] })).text)
      .toBe('Classification failed. Reprocess to try again.')
    expect(nextAction(entry({ doc_type: null })).text).toBe('Not classified yet. Reprocess to try again.')
    expect(nextAction(entry({ draft_transaction_count: 2, unresolved_error_count: 1 })).text)
      .toBe('Resolve the error alert before approving.')
    expect(nextAction(entry({ draft_transaction_count: 2, unassigned_draft_count: 2 })).tone).toBe('warn')
    expect(nextAction(entry({ draft_transaction_count: 2, can_approve_all: true })).tone).toBe('ok')
    expect(nextAction(entry({ status: 'rejected' })).text).toMatch(/^Not imported/)
  })

  it('groups by what is needed and filters by search', () => {
    const q = [
      entry({ id: 1, filename: 'ready.pdf', draft_transaction_count: 1, can_approve_all: true }),
      entry({ id: 2, filename: 'warn.pdf', draft_transaction_count: 1, unresolved_alert_count: 1 }),
      entry({ id: 3, filename: 'stuck.pdf', doc_type: null }),
    ]
    expect(q.map(queueGroup)).toEqual(['ready', 'action', 'blocked'])
    expect(groupQueue(q).map((g) => [g.key, g.docs.map((d) => d.id)])).toEqual([['action', [2]], ['ready', [1]], ['blocked', [3]]])
    expect(groupQueue(q, 'STUCK').flatMap((g) => g.docs.map((d) => d.id))).toEqual([3])
    expect(groupQueue(q, 'unclassified').flatMap((g) => g.docs.map((d) => d.id))).toEqual([3])
    expect(groupQueue(q, '', 'ready').map((g) => g.key)).toEqual(['ready'])
  })
})

describe('steps and summary', () => {
  const review = { doc_type: 'capital_call', holding_id: null, transactions: [{ status: 'draft' }], statements: [] }
  const info = { extraction: { fund_name: { value: 'Cedar II LP' }, investor_name: { value: 'Birch LLC' },
    total_called_amount: { value: '48500.00' }, currency: { value: 'USD' }, notice_date: { value: '2027-01-15' } },
  validated_at: 'x', matched_at: 'x' }

  it('marks the first unfinished step as stopped', () => {
    const steps = docSteps(review, info)
    expect(steps.map((s) => [s.key, s.state])).toEqual([
      ['uploaded', 'done'], ['classified', 'done'], ['extracted', 'done'], ['validated', 'done'],
      ['matched', 'stopped'], ['drafted', 'done'], ['posted', 'todo']])
    expect(docSteps({ ...review, doc_type: null, transactions: [] }, null, true)[1].state).toBe('running')
    const matched = docSteps({ ...review, holding_id: 3 }, info)
    expect(matched.at(-1).state).toBe('next')
  })

  it('summarizes fund, investor and amount from the match first, then the extraction', () => {
    expect(docSummary(review, info, [])).toMatchObject({ fund: 'Cedar II LP', investor: 'Birch LLC', amount: '48500.00',
      amountLabel: 'Called', date: '2027-01-15', matched: false })
    const holdings = [{ id: 3, fund_name: 'Cedar Fund', investor_name: 'Birch Holdings', currency: 'EUR' }]
    expect(docSummary({ ...review, holding_id: 3 }, info, holdings)).toMatchObject({ fund: 'Cedar Fund', currency: 'EUR', matched: true })
  })
})

// ---- The page, against a fake API ----------------------------------------------------

let routes
let calls

function installFetch() {
  calls = []
  globalThis.fetch = vi.fn(async (url, init = {}) => {
    const path = url.replace(API, '').split('?')[0]
    const method = init.method ?? 'GET'
    calls.push({ method, path, headers: init.headers ?? {} })
    const handler = routes[`${method} ${path}`]
    if (!handler) return json({ detail: 'not found' }, 404)
    return handler(init)
  })
}

const stuck = entry({ id: 4, filename: 'birch.pdf', doc_type: null, unresolved_alert_count: 1, unresolved_error_count: 1,
  open_alert_types: ['pipeline_interrupted'], pipeline_error: 'Interrupted before finishing. Reprocess to retry.' })
const ready = entry({ id: 7, filename: 'granite.pdf', draft_transaction_count: 1, can_approve_all: true })
const stuckReview = { ...stuck, fund_id: null, holding_id: null, round_id: null, transactions: [], statements: [],
  pages: [{ page_number: 1, has_text: true }],
  alerts: [{ id: 11, type: 'pipeline_interrupted', severity: 'error', message: INTERRUPTED_MSG.replace('birch.pdf', 'birch.pdf') }] }
const readyReview = { ...ready, fund_id: 1, holding_id: 1, round_id: 1, pages: [], alerts: [], statements: [],
  transactions: [{ id: 70, type: 'capital_call', amount: '100000.00', amount_cents: 10000000, effective_date: '2026-11-14',
    status: 'draft', holding_id: 1, round_id: 1, confidence: 0.95, source_page: 1, source_quote: 'Total', updated_at: 'x' }] }

function renderReview(docId) {
  const navigate = vi.fn()
  const utils = render(<Review docId={docId} navigate={navigate} />)
  return { ...utils, navigate }
}

beforeEach(() => {
  localStorage.setItem(REVIEWER_KEY, 'Test Reviewer')
  REPROCESS_POLL.everyMs = 1
  routes = {
    'GET /review/queue': () => json([ready, stuck]),
    'GET /holdings': () => json([{ id: 1, fund_id: 1, fund_name: 'Granite III', investor_name: 'Alder Trust', currency: 'USD' }]),
    'GET /rounds': () => json([{ id: 1, fund_id: 1, round_type: 'capital_call', round_number: 4, notice_date: '2026-11-14' }]),
    'GET /documents/4/review': () => json(stuckReview),
    'GET /documents/4': () => json({ id: 4, extraction: null, validated_at: null, matched_at: null, pipeline_finished_at: 'x' }),
    'GET /documents/7/review': () => json(readyReview),
    'GET /documents/7': () => json({ id: 7, extraction: { fund_name: { value: 'Granite Peak III' } }, validated_at: 'x', matched_at: 'x' }),
  }
  installFetch()
})

describe('Review page', () => {
  it('groups the queue, shows type, upload time and next action, and filters by search', async () => {
    renderReview(4)
    const groups = await screen.findAllByTestId('queue-group')
    expect(groups.map((g) => g.dataset.group)).toEqual(['ready', 'blocked'])
    expect(within(groups[0]).getByText('Ready to approve')).toBeTruthy()
    const item = screen.getAllByTestId('queue-item').find((li) => li.dataset.filename === 'birch.pdf')
    expect(within(item).getByTestId('queue-doc-type').textContent).toBe('Unclassified')
    expect(within(item).getByTestId('queue-uploaded').getAttribute('title')).toMatch(/^Uploaded /)
    expect(within(item).getByTestId('queue-next-action').textContent).toBe('Processing was interrupted before it finished. Reprocess to try again.')

    fireEvent.change(screen.getByTestId('queue-search'), { target: { value: 'granite' } })
    expect(screen.getAllByTestId('queue-item').map((li) => li.dataset.filename)).toEqual(['granite.pdf'])
    fireEvent.change(screen.getByTestId('queue-search'), { target: { value: 'nothing-matches' } })
    expect(screen.getByTestId('queue-no-match')).toBeTruthy()
    fireEvent.change(screen.getByTestId('queue-search'), { target: { value: '' } })
    fireEvent.change(screen.getByTestId('queue-filter'), { target: { value: 'blocked' } })
    expect(screen.getAllByTestId('queue-item').map((li) => li.dataset.filename)).toEqual(['birch.pdf'])
  })

  it('shows plain alerts, the step indicator and the empty-state actions for a stuck document', async () => {
    renderReview(4)
    expect((await screen.findByTestId('review-title')).textContent).toBe('birch.pdf')
    const msg = screen.getByTestId('review-alert-message').textContent
    expect(msg).not.toMatch(/POST|\/documents|step queued/)
    expect(screen.getByTestId('review-next-action').textContent).toMatch(/Reprocess to try again/)
    const steps = screen.getAllByTestId('doc-step')
    expect(steps.map((s) => s.dataset.state)).toEqual(['done', 'stopped', 'todo', 'todo', 'todo', 'todo', 'todo'])
    const empty = screen.getByTestId('empty-state')
    expect(within(empty).getByTestId('empty-reprocess')).toBeTruthy()
    expect(within(empty).getByTestId('empty-view-alerts').getAttribute('href')).toBe('#/alerts')
    expect(within(empty).getByTestId('empty-upload').getAttribute('href')).toBe('#/upload')
  })

  it('Reprocess posts, shows progress in words, and reloads when the run finishes', async () => {
    let polls = 0
    routes['POST /documents/4/reprocess'] = () => json({ id: 4, status: 'needs_review', pipeline_step: 'queued' }, 202)
    routes['GET /documents/4'] = () => {
      polls += 1
      return json(polls < 3
        ? { id: 4, pipeline_step: 'extract_fields', pipeline_finished_at: null }
        : { id: 4, pipeline_step: 'finish', pipeline_finished_at: '2026-12-06 12:00:00', extraction: {}, validated_at: 'x', matched_at: 'x' })
    }
    renderReview(4)
    fireEvent.click(await screen.findByTestId('empty-reprocess'))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/documents/4/reprocess')).toBe(true))
    const post = calls.find((c) => c.path === '/documents/4/reprocess')
    expect(post.headers['X-Reviewer']).toBe('Test Reviewer')
    await waitFor(() => expect(screen.queryByTestId('review-reprocess-status')).toBeNull())
    await waitFor(() => expect(screen.getByTestId('review-error').textContent).toMatch(/Reprocessed, but it still needs attention/))
    expect(polls).toBeGreaterThanOrEqual(3)
  })

  it('Reprocess shows the reason when the server refuses', async () => {
    routes['POST /documents/4/reprocess'] = () => json({ detail: 'Document 4 has posted rows and cannot be reprocessed' }, 409)
    renderReview(4)
    fireEvent.click(await screen.findByTestId('empty-reprocess'))
    await waitFor(() => expect(screen.getByTestId('review-error').textContent)
      .toMatch(/Could not reprocess birch.pdf. Document 4 has posted rows/))
  })

  it('Resolve sends the reviewer name and reloads the alerts', async () => {
    routes['POST /alerts/11/resolve'] = () => json({ id: 11, resolved_at: 'x' })
    renderReview(4)
    fireEvent.click(await screen.findByTestId('review-resolve-alert'))
    await waitFor(() => expect(screen.getByTestId('review-message').textContent).toMatch(/Resolved: Processing interrupted/))
    expect(calls.find((c) => c.path === '/alerts/11/resolve').headers['X-Reviewer']).toBe('Test Reviewer')
  })

  it('shows the summary header and lets the reviewer resize, stack and hide panels', async () => {
    renderReview(7)
    await screen.findByTestId('txn-row')
    await waitFor(() => expect(screen.getByTestId('summary-fund').textContent).toBe('Granite III'))
    expect(screen.getByTestId('summary-investor').textContent).toBe('Alder Trust')
    expect(screen.queryByTestId('summary-unmatched')).toBeNull()
    expect(screen.getByTestId('review-next-action').textContent).toMatch(/^Next: Ready/)

    const handle = screen.getByTestId('pdf-resizer')
    expect(handle.getAttribute('aria-valuenow')).toBe('40')
    fireEvent.keyDown(handle, { key: 'ArrowRight' })
    expect(handle.getAttribute('aria-valuenow')).toBe('45')
    fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    expect(handle.getAttribute('aria-valuenow')).toBe('35')

    fireEvent.click(screen.getByTestId('layout-stacked'))
    expect(screen.getByTestId('review-split').dataset.layout).toBe('stacked')
    expect(screen.queryByTestId('pdf-resizer')).toBeNull()
    expect(screen.getByTestId('pdf-open-tab').getAttribute('href')).toBe(`${API}/documents/7/file#page=1`)

    fireEvent.click(screen.getByTestId('review-toggle-queue'))
    expect(screen.queryByTestId('review-queue')).toBeNull()
    fireEvent.click(screen.getByTestId('review-toggle-queue'))
    expect(screen.getByTestId('review-queue')).toBeTruthy()
  })

  it('picks the first document in grouped order when none is in the URL', async () => {
    routes['GET /review/queue'] = () => json([stuck, ready])  // server order: newest first
    const { navigate } = renderReview(null)
    await waitFor(() => expect(navigate).toHaveBeenCalledWith('#/review/7', true))
  })
})
