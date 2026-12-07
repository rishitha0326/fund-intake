import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { API, REVIEWER_KEY } from './api.js'
import Chat, { MAX_CHARS, SESSION_KEY } from './Chat.jsx'

const enc = new TextEncoder()
const sse = (event, data) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

function deferred() {
  let resolve
  const promise = new Promise((r) => { resolve = r })
  return { promise, resolve }
}

/** An SSE response whose parts are sent in order; a part that is a promise is waited for. */
function sseResponse(parts) {
  const queue = [...parts]
  const body = new ReadableStream({
    async pull(controller) {
      for (;;) {
        const next = queue.shift()
        if (next === undefined) return controller.close()
        if (typeof next.then === 'function') {
          await next
          continue
        }
        controller.enqueue(enc.encode(next))
        return undefined
      }
    },
  })
  return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
}

const DONE_OK = { message_id: 2, status: 'answered', citations: [{ document_id: 12, page: 2, url: '/documents/12/file#page=2' }],
  grounding: { passed: true, repaired: false, unverified: false, status: 'answered' } }

let routes
let calls

function installFetch() {
  calls = []
  globalThis.fetch = vi.fn(async (url, init = {}) => {
    const path = url.replace(API, '').split('?')[0]
    const method = init.method ?? 'GET'
    calls.push({ method, path, init })
    const handler = routes[`${method} ${path}`]
    if (!handler) return json({ detail: 'not found' }, 404)
    return handler(init)
  })
}

beforeEach(() => {
  localStorage.clear()
  localStorage.setItem(REVIEWER_KEY, 'Test Reviewer')
  routes = {
    'GET /investors/summary': () => json([]),
    'POST /chat/sessions': () => json({ id: 1, created_by: 'Test Reviewer' }, 201),
    'GET /documents/12': () => json({ id: 12, filename: 'granite_call.pdf', doc_type: 'capital_call' }),
  }
  installFetch()
})

afterEach(() => vi.restoreAllMocks())

function typeAndSend(text) {
  const input = screen.getByTestId('chat-input')
  fireEvent.change(input, { target: { value: text } })
  fireEvent.keyDown(input, { key: 'Enter' })
}

describe('Chat page', () => {
  // Test 4
  it('shows the tool status line with a plain-words label and removes it on done', async () => {
    const gate = deferred()
    routes['POST /chat/sessions/1/messages'] = () => sseResponse([
      sse('tool', { name: 'query_transactions' }),
      gate.promise,
      sse('token', { text: 'Called $500.00 ' }),
      sse('token', { text: '[doc:12 p.2]' }),
      sse('done', DONE_OK),
    ])
    render(<Chat />)
    typeAndSend('What was called?')

    const status = await screen.findByTestId('chat-tool-status')
    expect(status.textContent).toContain('Looking up transactions')
    expect(screen.getByTestId('chat-send').disabled).toBe(true)

    await act(async () => { gate.resolve() })
    await waitFor(() => expect(screen.queryByTestId('chat-tool-status')).toBeNull())
    const chip = await screen.findByTestId('citation-chip')
    expect(chip.getAttribute('href')).toBe(`${API}/documents/12/file#page=2`)
    await waitFor(() => expect(chip.textContent).toBe('Capital call · p.2'))
    expect(screen.queryByTestId('chat-grounding-banner')).toBeNull()

    const post = calls.find((c) => c.path === '/chat/sessions/1/messages')
    expect(post.init.headers['X-Reviewer']).toBe('Test Reviewer')
    expect(post.init.headers.Accept).toBe('text/event-stream')
    expect(JSON.parse(post.init.body)).toEqual({ content: 'What was called?' })
    // Only the session id is stored, never message text.
    expect(localStorage.getItem(SESSION_KEY)).toBe('1')
    expect(JSON.stringify({ ...localStorage })).not.toContain('What was called?')
  })

  it.each([
    ['query_transactions', 'Looking up transactions'],
    ['get_holding_summary', 'Checking holding summary'],
    ['search_documents', 'Searching documents'],
    ['get_document_page', 'Reading a page'],
    ['resolve_date', 'Resolving dates'],
  ])('labels %s as "%s"', async (name, label) => {
    const gate = deferred()
    routes['POST /chat/sessions/1/messages'] = () => sseResponse([sse('tool', { name }), gate.promise])
    render(<Chat />)
    typeAndSend('q')
    expect((await screen.findByTestId('chat-tool-status')).textContent).toContain(label)
    await act(async () => { gate.resolve() })
  })

  // Test 6
  it('shows the grounding banner for failed grounding and not for passed', async () => {
    const unverified = { ...DONE_OK, status: 'unverified',
      grounding: { passed: false, repaired: true, unverified: true, status: 'unverified' } }
    routes['POST /chat/sessions/1/messages'] = () => sseResponse([sse('token', { text: 'About $9.99 [doc:12 p.2]' }),
      sse('done', unverified)])
    render(<Chat />)
    typeAndSend('first')
    const banner = await screen.findByTestId('chat-grounding-banner')
    expect(banner.textContent).toContain('Warning')
    expect(banner.textContent).toContain('Some figures in this answer could not be verified against the records.')

    routes['POST /chat/sessions/1/messages'] = () => sseResponse([sse('token', { text: 'Fine [doc:12 p.2]' }),
      sse('done', DONE_OK)])
    typeAndSend('second')
    await waitFor(() => expect(screen.getAllByTestId('chat-message').filter((m) => m.dataset.role === 'assistant'))
      .toHaveLength(2))
    await waitFor(() => expect(screen.getAllByTestId('chat-message')[3].dataset.streaming).toBe('false'))
    expect(screen.getAllByTestId('chat-grounding-banner')).toHaveLength(1)
  })

  // Test 7
  it('blocks sending over 2000 characters', async () => {
    render(<Chat />)
    const input = screen.getByTestId('chat-input')
    fireEvent.change(input, { target: { value: 'x'.repeat(MAX_CHARS + 1) } })
    expect(screen.getByTestId('chat-char-count').textContent).toBe(`${MAX_CHARS + 1} / ${MAX_CHARS}`)
    expect(screen.getByTestId('chat-too-long').textContent).toContain('over 2000 characters')
    expect(screen.getByTestId('chat-send').disabled).toBe(true)
    fireEvent.keyDown(input, { key: 'Enter' })
    fireEvent.submit(input.closest('form'))
    await new Promise((r) => setTimeout(r, 20))
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(0)

    fireEvent.change(input, { target: { value: 'x'.repeat(MAX_CHARS) } })
    expect(screen.queryByTestId('chat-too-long')).toBeNull()
    expect(screen.getByTestId('chat-send').disabled).toBe(false)
  })

  // Test 8
  it('disables the input and shows the full message for a session at the turn limit', async () => {
    localStorage.setItem(SESSION_KEY, '5')
    const history = []
    for (let i = 0; i < 100; i += 1) {
      history.push({ id: 2 * i + 1, role: 'user', content: `q${i}`, citations: [], grounding: null })
      history.push({ id: 2 * i + 2, role: 'assistant', content: `a${i}`, citations: [],
        grounding: { passed: true, repaired: false, unverified: false, status: 'answered' } })
    }
    routes['GET /chat/sessions/5/messages'] = () => json(history)
    render(<Chat />)
    expect((await screen.findByTestId('chat-full')).textContent).toContain('This chat is full. Start a new chat to keep going.')
    expect(screen.getByTestId('chat-input').disabled).toBe(true)
    expect(screen.getByTestId('chat-send').disabled).toBe(true)
    expect(screen.getByTestId('chat-session').textContent).toBe('q0')
  })

  it('treats a 409 on send as a full session and keeps the text', async () => {
    routes['POST /chat/sessions/1/messages'] = () => json({ detail: 'This session has reached 100 questions.' }, 409)
    render(<Chat />)
    typeAndSend('one more')
    await screen.findByTestId('chat-full')
    expect(screen.getByTestId('chat-input').disabled).toBe(true)
    expect(screen.getByTestId('chat-input').value).toBe('one more')
  })

  it('shows the lost-connection message, keeps the text and does not resend', async () => {
    routes['POST /chat/sessions/1/messages'] = () => sseResponse([sse('tool', { name: 'search_documents' }),
      sse('token', { text: 'Partial' })])
    render(<Chat />)
    typeAndSend('will drop')
    expect((await screen.findByTestId('chat-lost')).textContent)
      .toContain('The connection was lost. Your message was saved; reload to see the reply.')
    expect(screen.getByTestId('chat-input').value).toBe('will drop')
    expect(screen.queryByTestId('chat-tool-status')).toBeNull()
    expect(calls.filter((c) => c.path === '/chat/sessions/1/messages')).toHaveLength(1)
  })

  it('shows the server message on an error event or a 5xx and keeps the text', async () => {
    routes['POST /chat/sessions/1/messages'] = () =>
      sseResponse([sse('error', { detail: 'The assistant could not answer right now. Please try again.' })])
    render(<Chat />)
    typeAndSend('try me')
    expect((await screen.findByTestId('chat-error')).textContent).toContain('could not answer right now')
    expect(screen.getByTestId('chat-input').value).toBe('try me')

    routes['POST /chat/sessions/1/messages'] = () => json({ detail: 'boom' }, 500)
    typeAndSend('again')
    await waitFor(() => expect(screen.getByTestId('chat-error').textContent).toContain('Server error (500)'))
    expect(screen.getByTestId('chat-input').value).toBe('again')
  })

  it('asks for the reviewer name before sending', async () => {
    localStorage.removeItem(REVIEWER_KEY)
    render(<Chat />)
    expect(screen.getByTestId('chat-reviewer-prompt')).toBeTruthy()
    fireEvent.change(screen.getByTestId('chat-input'), { target: { value: 'hello' } })
    expect(screen.getByTestId('chat-send').disabled).toBe(true)
    fireEvent.change(screen.getByTestId('chat-reviewer-input'), { target: { value: 'Pat' } })
    fireEvent.click(screen.getByTestId('chat-reviewer-save'))
    await waitFor(() => expect(screen.queryByTestId('chat-reviewer-prompt')).toBeNull())
    expect(screen.getByTestId('chat-send').disabled).toBe(false)
  })

  it('Shift+Enter does not send and Escape clears the input', () => {
    render(<Chat />)
    const input = screen.getByTestId('chat-input')
    fireEvent.change(input, { target: { value: 'line one' } })
    fireEvent.keyDown(input, { key: 'Enter', shiftKey: true })
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(0)
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(input.value).toBe('')
  })

  it('shows three clickable example questions when there are no chats', async () => {
    routes['GET /investors/summary'] = () => json([{ investor_name: 'Example Investor', fund_count: 1 }])
    render(<Chat />)
    await waitFor(() => expect(screen.getAllByTestId('chat-example')[0].textContent)
      .toBe('What is the total called capital for Example Investor?'))
    expect(screen.getAllByTestId('chat-example')).toHaveLength(3)
  })

  it('aborts the stream when the page unmounts', async () => {
    let signal
    routes['POST /chat/sessions/1/messages'] = (init) => { signal = init.signal; return sseResponse([deferred().promise]) }
    const { unmount } = render(<Chat />)
    typeAndSend('q')
    await waitFor(() => expect(signal).toBeDefined())
    unmount()
    expect(signal.aborted).toBe(true)
  })

  it('throttles screen-reader announcements during streaming', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const gate = deferred()
    routes['POST /chat/sessions/1/messages'] = () => sseResponse([sse('token', { text: 'One ' }), sse('token', { text: 'two ' }),
      gate.promise, sse('token', { text: 'three' }), sse('done', { ...DONE_OK, citations: [] })])
    render(<Chat />)
    typeAndSend('q')
    await waitFor(() => expect(screen.getByTestId('answer-text').textContent).toBe('One two '))
    // Nothing is announced before the 3-second window has passed.
    const announcer = () => screen.getAllByTestId('chat-announcer').at(-1).textContent
    expect(announcer()).toBe('')
    await act(async () => { vi.advanceTimersByTime(3100) })
    expect(announcer()).toBe('One two ')
    await act(async () => { gate.resolve() })
    await waitFor(() => expect(screen.getByTestId('answer-text').textContent).toBe('One two three'))
    await waitFor(() => expect(screen.getAllByTestId('chat-message').at(-1).dataset.streaming).toBe('false'))
    expect(announcer()).toBe('three')
    vi.useRealTimers()
  })
})
