// Part 14: the chat screen. Staff ask questions; answers stream in over SSE
// (POST /chat/sessions/{id}/messages, Part 13) with citation chips, a grounding
// banner and tool activity. Only the reviewer name and the last selected
// session id are kept in localStorage; message text never is.
import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, get, post, setReviewer, useReviewer } from './api.js'
import { AnswerText, citedDocIds, needsGroundingBanner } from './chat/render.jsx'
import { LOST_CONNECTION, SESSION_FULL, streamMessage, toolLabel } from './chat/stream.js'

export const MAX_CHARS = 2000
export const MAX_TURNS = 100
export const SESSION_KEY = 'fundIntake.chatSession'
export const ANNOUNCE_EVERY_MS = 3000

let nextKey = 1
const key = () => `m${nextKey++}`

function storedSessionId() {
  const v = localStorage.getItem(SESSION_KEY)
  return /^\d+$/.test(v ?? '') ? Number(v) : null
}

function rememberSession(id) {
  if (id == null) localStorage.removeItem(SESSION_KEY)
  else localStorage.setItem(SESSION_KEY, String(id))
}

/**
 * Screen-reader text for a streaming answer: the new part of `text` at most
 * once every `everyMs`, and the rest as soon as streaming ends. The visible
 * answer is aria-hidden while it streams so tokens are not read one by one.
 */
export function useThrottledAnnouncement(text, streaming, everyMs = ANNOUNCE_EVERY_MS) {
  const [announced, setAnnounced] = useState('')
  // A message that is already complete when it appears (history) is never announced.
  const state = useRef({ sentLen: streaming ? 0 : text.length, lastAt: 0, timer: null })
  const latest = useRef(text)
  latest.current = text

  useEffect(() => {
    const s = state.current
    const flush = () => {
      s.timer = null
      const full = latest.current
      if (full.length > s.sentLen) {
        setAnnounced(full.slice(s.sentLen))
        s.sentLen = full.length
        s.lastAt = Date.now()
      }
    }
    if (!streaming) {
      if (s.timer) clearTimeout(s.timer)
      flush()
      return undefined
    }
    if (s.timer) return undefined
    const wait = Math.max(0, s.lastAt + everyMs - Date.now())
    s.timer = setTimeout(flush, wait)
    return undefined
  }, [text, streaming, everyMs])

  useEffect(() => () => state.current.timer && clearTimeout(state.current.timer), [])
  return announced
}

function ToolStatus({ name }) {
  if (!name) return null
  return (
    <p className="chat-tool" data-testid="chat-tool-status" data-tool={name}>
      <span className="spinner" aria-hidden="true" /> {toolLabel(name)}…
    </p>
  )
}

function GroundingBanner() {
  return (
    <div className="banner chat-grounding" data-testid="chat-grounding-banner" role="note">
      <span aria-hidden="true">⚠</span> <strong>Warning:</strong> Some figures in this answer could not be verified
      against the records. Check the source documents before using them.
    </div>
  )
}

function Message({ m, docs, toolName }) {
  const streaming = m.role === 'assistant' && m.streaming
  const announced = useThrottledAnnouncement(m.content ?? '', Boolean(streaming))
  if (m.role === 'user') {
    return (
      <div className="chat-msg chat-msg-user" data-testid="chat-message" data-role="user">
        <div className="chat-who">You</div>
        <div className="chat-user-text">{m.content}</div>
      </div>
    )
  }
  return (
    <div className="chat-msg chat-msg-assistant" data-testid="chat-message" data-role="assistant"
      data-streaming={streaming ? 'true' : 'false'} data-message-id={m.id ?? ''}>
      <div className="chat-who">Assistant</div>
      {!streaming && needsGroundingBanner(m.grounding) && <GroundingBanner />}
      {streaming && <ToolStatus name={toolName} />}
      <div aria-hidden={streaming ? 'true' : undefined}>
        {m.content ? <AnswerText text={m.content} citations={m.citations} docs={docs} />
          : streaming && !toolName && <p className="muted">Thinking…</p>}
      </div>
      {m.lost && (
        <p className="state state-error" data-testid="chat-lost" role="alert">
          <span aria-hidden="true">⚠</span> {LOST_CONNECTION}
        </p>
      )}
      {/* Live-region text: the end of the answer, at most every 3 s while streaming. */}
      <span className="sr-only" data-testid="chat-announcer">{announced}</span>
    </div>
  )
}

function ReviewerPrompt() {
  const [name, setName] = useState('')
  const save = (e) => {
    e.preventDefault()
    const clean = name.trim()
    if (clean && clean.length <= 80) setReviewer(clean)
  }
  return (
    <form className="banner chat-reviewer" data-testid="chat-reviewer-prompt" onSubmit={save}>
      <label>
        Enter your name before sending. It is recorded with each chat.{' '}
        <input data-testid="chat-reviewer-input" value={name} maxLength={80} aria-label="Your name"
          onChange={(e) => setName(e.target.value)} />
      </label>{' '}
      <button type="submit" data-testid="chat-reviewer-save" disabled={!name.trim()}>Save name</button>
    </form>
  )
}

function exampleQuestions(investorName) {
  return [
    investorName
      ? `What is the total called capital for ${investorName}?`
      : 'What capital calls were posted last quarter?',
    'What fees were charged year to date?',
    'Are there any draft distributions that are not yet posted?',
  ]
}

function EmptyIntro({ onAsk, disabled }) {
  const [investor, setInvestor] = useState(null)
  useEffect(() => {
    let live = true
    get('/investors/summary')
      .then((rows) => live && setInvestor(rows.find((r) => r.fund_count > 0)?.investor_name ?? rows[0]?.investor_name ?? null))
      .catch(() => {})
    return () => { live = false }
  }, [])
  return (
    <div className="empty chat-empty" data-testid="chat-empty">
      <p><strong>Ask about the firm's records.</strong> Answers come only from posted transactions, statements and
        uploaded documents, with a link to each page used.</p>
      <p className="muted">Try one of these:</p>
      <ul className="chat-examples">
        {exampleQuestions(investor).map((q) => (
          <li key={q}>
            <button type="button" className="chat-example" data-testid="chat-example" disabled={disabled}
              onClick={() => onAsk(q)}>{q}</button>
          </li>
        ))}
      </ul>
    </div>
  )
}

function titleOf(messages) {
  const first = messages.find((m) => m.role === 'user')
  return first ? first.content : 'New chat'
}

export default function Chat() {
  const reviewer = useReviewer()
  const [sessions, setSessions] = useState([]) // [{id, title}], newest first
  const [sessionId, setSessionId] = useState(null)
  const [messages, setMessages] = useState([])
  const [history, setHistory] = useState({ loading: false, error: null })
  const [input, setInput] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [toolName, setToolName] = useState(null)
  const [error, setError] = useState(null)
  const [full, setFull] = useState(false)
  const [docs, setDocs] = useState({})
  const [menuOpen, setMenuOpen] = useState(false)
  const controller = useRef(null)
  const docsRequested = useRef(new Set())
  const listRef = useRef(null)
  const inputRef = useRef(null)

  const abortStream = useCallback(() => {
    controller.current?.abort()
    controller.current = null
    setStreaming(false)
    setToolName(null)
  }, [])

  // Leaving the page aborts any reply in flight.
  useEffect(() => () => controller.current?.abort(), [])

  // Filenames and types for citation chips (GET /documents/{id}).
  const loadDocs = useCallback((ids) => {
    for (const id of ids) {
      if (docsRequested.current.has(id)) continue
      docsRequested.current.add(id)
      get(`/documents/${id}`)
        .then((d) => setDocs((prev) => ({ ...prev, [id]: { filename: d.filename, doc_type: d.doc_type } })))
        .catch(() => {})
    }
  }, [])

  const upsertSession = useCallback((id, title) => {
    setSessions((prev) => {
      const rest = prev.filter((s) => s.id !== id)
      const existing = prev.find((s) => s.id === id)
      const entry = { id, title: title ?? existing?.title ?? 'New chat' }
      return existing ? prev.map((s) => (s.id === id ? entry : s)) : [entry, ...rest]
    })
  }, [])

  const openSession = useCallback(async (id) => {
    abortStream()
    setMenuOpen(false)
    setSessionId(id)
    rememberSession(id)
    setMessages([])
    setError(null)
    setFull(false)
    setHistory({ loading: true, error: null })
    try {
      const rows = await get(`/chat/sessions/${id}/messages`)
      const msgs = rows.map((r) => ({
        key: key(), id: r.id, role: r.role, content: r.content, citations: r.citations ?? [], grounding: r.grounding,
      }))
      setMessages(msgs)
      setHistory({ loading: false, error: null })
      setFull(msgs.filter((m) => m.role === 'user').length >= MAX_TURNS)
      upsertSession(id, titleOf(msgs))
      loadDocs(msgs.flatMap((m) => (m.role === 'assistant' ? citedDocIds(m.content) : [])))
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        rememberSession(null)
        setSessionId(null)
        setSessions((prev) => prev.filter((s) => s.id !== id))
        setHistory({ loading: false, error: null })
      } else {
        setHistory({ loading: false, error: e.message })
      }
    }
  }, [abortStream, loadDocs, upsertSession])

  // Restore the last selected session (the only chat state kept between visits).
  useEffect(() => {
    const id = storedSessionId()
    if (id != null) openSession(id)
  }, [openSession])

  const newChat = () => {
    abortStream()
    setMenuOpen(false)
    setSessionId(null)
    rememberSession(null)
    setMessages([])
    setError(null)
    setFull(false)
    setHistory({ loading: false, error: null })
    inputRef.current?.focus()
  }

  const tooLong = input.length > MAX_CHARS
  const canSend = Boolean(input.trim()) && !tooLong && !streaming && !full && Boolean(reviewer)

  const send = async (text) => {
    const content = text.trim()
    if (!content || content.length > MAX_CHARS || streaming || full) return
    if (!reviewer) {
      setInput(text)
      return
    }
    setError(null)
    let id = sessionId
    if (id == null) {
      try {
        const created = await post('/chat/sessions')
        id = created.id
      } catch (e) {
        setInput(text)
        setError(e.message)
        return
      }
      setSessionId(id)
      rememberSession(id)
      upsertSession(id, content)
    } else if (!messages.some((m) => m.role === 'user')) {
      upsertSession(id, content)
    }

    const userKey = key()
    const replyKey = key()
    setMessages((prev) => [...prev, { key: userKey, role: 'user', content },
      { key: replyKey, role: 'assistant', content: '', streaming: true, citations: [] }])
    setInput('')
    setStreaming(true)
    setToolName(null)
    const ctl = new AbortController()
    controller.current = ctl
    let replyText = ''
    const patchReply = (fn) => setMessages((prev) => prev.map((m) => (m.key === replyKey ? fn(m) : m)))
    const dropBoth = () => setMessages((prev) => prev.filter((m) => m.key !== userKey && m.key !== replyKey))

    const outcome = await streamMessage({
      sessionId: id, content, signal: ctl.signal,
      onTool: (name) => setToolName(name),
      onToken: (t) => { replyText += t; patchReply((m) => ({ ...m, content: m.content + t })) },
    })
    if (outcome.kind === 'aborted' || controller.current !== ctl) return
    controller.current = null
    setStreaming(false)
    setToolName(null)

    if (outcome.kind === 'done') {
      const d = outcome.done
      patchReply((m) => ({ ...m, streaming: false, id: d.message_id, citations: d.citations ?? [], grounding: d.grounding }))
      loadDocs(citedDocIds(replyText))
    } else if (outcome.kind === 'lost') {
      patchReply((m) => ({ ...m, streaming: false, lost: true }))
      setInput(text)
    } else if (outcome.kind === 'full') {
      dropBoth()
      setFull(true)
      setInput(text)
    } else {
      dropBoth()
      setInput(text)
      setError(outcome.message)
    }
  }

  // Keep the newest message in view.
  useEffect(() => {
    const el = listRef.current
    if (el && typeof el.scrollTo === 'function') el.scrollTo({ top: el.scrollHeight })
  }, [messages, toolName])

  const onKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent?.isComposing) {
      e.preventDefault()
      if (canSend) send(input)
    } else if (e.key === 'Escape') {
      e.preventDefault()
      setInput('')
    }
  }

  const current = sessions.find((s) => s.id === sessionId)
  const showIntro = !history.loading && !history.error && messages.length === 0

  return (
    <div className={`chat ${menuOpen ? 'chat-menu-open' : ''}`} data-testid="chat-page">
      <div className="chat-mobilebar">
        <button type="button" data-testid="chat-sessions-toggle" aria-expanded={menuOpen} aria-controls="chat-sessions"
          onClick={() => setMenuOpen((o) => !o)}>☰ Chats</button>
        <span className="chat-current-title">{current?.title ?? 'New chat'}</span>
      </div>

      <aside id="chat-sessions" className="chat-sessions" aria-label="Chat sessions">
        <button type="button" className="chat-new" data-testid="chat-new" onClick={newChat}>+ New chat</button>
        {sessions.length > 0 ? (
          <ul className="chat-session-list" data-testid="chat-session-list">
            {sessions.map((s) => (
              <li key={s.id}>
                <button type="button" data-testid="chat-session" data-session-id={s.id}
                  className={s.id === sessionId ? 'selected' : ''} aria-current={s.id === sessionId ? 'true' : undefined}
                  title={s.title} onClick={() => openSession(s.id)}>
                  {s.title}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted" data-testid="chat-no-sessions">No chats yet.</p>
        )}
      </aside>

      <section className="chat-main" aria-label="Conversation">
        <h1 className="chat-title">Chat</h1>
        <div className="chat-messages" data-testid="chat-messages" ref={listRef} tabIndex={0} role="log"
          aria-live="polite" aria-relevant="additions text" aria-label="Messages">
          {history.loading && (
            <p className="state state-loading" data-testid="chat-history-loading" role="status">
              <span className="spinner" aria-hidden="true" /> Loading this chat…
            </p>
          )}
          {history.error && (
            <div className="state state-error" data-testid="chat-history-error" role="alert">
              <span aria-hidden="true">⚠</span> <strong>Could not load this chat.</strong> {history.error}{' '}
              <button type="button" onClick={() => openSession(sessionId)}>Retry</button>
            </div>
          )}
          {showIntro && <EmptyIntro onAsk={(q) => send(q)} disabled={streaming || !reviewer} />}
          {messages.map((m) => (
            <Message key={m.key} m={m} docs={docs} toolName={m.streaming ? toolName : null} />
          ))}
        </div>

        <div className="chat-composer">
          {!reviewer && <ReviewerPrompt />}
          {full && (
            <p className="banner" data-testid="chat-full" role="status">
              <span aria-hidden="true">ℹ</span> {SESSION_FULL}
            </p>
          )}
          {error && (
            <p className="state state-error" data-testid="chat-error" role="alert">
              <span aria-hidden="true">⚠</span> {error}
            </p>
          )}
          <form onSubmit={(e) => { e.preventDefault(); if (canSend) send(input) }}>
            <label htmlFor="chat-input" className="sr-only">Your question</label>
            <textarea id="chat-input" ref={inputRef} data-testid="chat-input" rows={3} value={input}
              disabled={full} placeholder={full ? 'This chat is full.' : 'Ask a question. Enter sends, Shift+Enter adds a line.'}
              aria-describedby="chat-count" aria-invalid={tooLong ? 'true' : undefined}
              onChange={(e) => setInput(e.target.value)} onKeyDown={onKeyDown} />
            <div className="chat-composer-row">
              <span id="chat-count" className={tooLong ? 'warn-text' : 'muted'} data-testid="chat-char-count">
                {input.length} / {MAX_CHARS}
              </span>
              {tooLong && (
                <span className="warn-text" data-testid="chat-too-long" role="alert">
                  <span aria-hidden="true">⚠</span> Your question is over {MAX_CHARS} characters. Shorten it to send.
                </span>
              )}
              <button type="submit" className="chat-send" data-testid="chat-send" disabled={!canSend}
                aria-label="Send question">
                {streaming ? 'Answering…' : 'Send'}
              </button>
            </div>
          </form>
        </div>
      </section>
    </div>
  )
}
