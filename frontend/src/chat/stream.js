// Part 14: POST /chat/sessions/{id}/messages as Server-Sent Events over fetch.
// Contract (Part 13, docs/chat.md): `tool` {name}, `token` {text}, then `done`
// {message_id, citations, status, grounding}; or `error` {detail}.
import { API, friendlyMessage, getReviewer } from '../api.js'
import { createSSEParser, parseJSON } from './sse.js'

export const TOOL_LABELS = {
  query_transactions: 'Looking up transactions',
  get_holding_summary: 'Checking holding summary',
  search_documents: 'Searching documents',
  get_document_page: 'Reading a page',
  resolve_date: 'Resolving dates',
}

export const toolLabel = (name) => TOOL_LABELS[name] ?? 'Working'

export const LOST_CONNECTION =
  'The connection was lost. Your message was saved; reload to see the reply.'
export const SESSION_FULL = 'This chat is full. Start a new chat to keep going.'

function detailOf(body) {
  const d = body?.detail
  if (typeof d === 'string') return d
  if (Array.isArray(d)) return d.map((e) => e.msg).join('; ')
  return ''
}

/**
 * Sends one question and reads the stream. Resolves (never rejects) with one of:
 *   {kind: 'done', done}                 the reply finished
 *   {kind: 'error', message}             an `error` event, or a non-200 response
 *   {kind: 'full', message}              409: the session hit its turn limit
 *   {kind: 'lost'}                       the stream broke after the request was accepted
 *   {kind: 'unreachable', message}       fetch itself failed (nothing was sent)
 *   {kind: 'aborted'}                    the caller aborted (left the page, new chat)
 */
export async function streamMessage({ sessionId, content, signal, onTool, onToken, fetchImpl = fetch }) {
  let response
  try {
    response = await fetchImpl(`${API}/chat/sessions/${sessionId}/messages?stream=true`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', 'X-Reviewer': getReviewer() },
      body: JSON.stringify({ content }),
      signal,
    })
  } catch (e) {
    if (signal?.aborted) return { kind: 'aborted' }
    return { kind: 'unreachable', message: friendlyMessage(0, e.message) }
  }

  if (!response.ok) {
    let body = null
    try {
      body = await response.json()
    } catch {
      body = null
    }
    const detail = detailOf(body)
    if (response.status === 409) return { kind: 'full', message: SESSION_FULL, detail }
    return { kind: 'error', message: friendlyMessage(response.status, detail) }
  }

  let outcome = null
  const parser = createSSEParser(({ event, data }) => {
    if (outcome) return
    const payload = parseJSON(data) ?? {}
    if (event === 'tool') onTool?.(payload.name)
    else if (event === 'token') onToken?.(typeof payload.text === 'string' ? payload.text : '')
    else if (event === 'done') outcome = { kind: 'done', done: payload }
    else if (event === 'error')
      outcome = { kind: 'error', message: payload.detail || 'The assistant could not answer right now. Please try again.' }
  })

  try {
    const reader = response.body.getReader()
    while (!outcome) {
      const { value, done } = await reader.read()
      if (done) break
      parser.feed(value)
    }
    if (outcome) reader.cancel().catch(() => {})
    else parser.end()
  } catch {
    if (signal?.aborted) return { kind: 'aborted' }
    return outcome ?? { kind: 'lost' }
  }
  if (signal?.aborted && !outcome) return { kind: 'aborted' }
  // The body ended without `done` or `error`: the connection dropped mid-reply.
  return outcome ?? { kind: 'lost' }
}
