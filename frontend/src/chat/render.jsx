// Part 14: answer text to React elements. Plain text only: every piece of the
// answer goes into the page as a text node (React escapes it); there is no
// dangerouslySetInnerHTML anywhere. Supported: line breaks, "- " bullet lines,
// and [doc:ID p.N] citations as link chips. Nothing else from Markdown.
import { API, docTypeLabel } from '../api.js'

const CITATION = /\[doc:(\d+) p\.(\d+)\]/g

/** "a [doc:3 p.2] b" -> ["a ", {docId: 3, page: 2, raw}, " b"] */
export function splitCitations(text) {
  const out = []
  let last = 0
  for (const m of text.matchAll(CITATION)) {
    if (m.index > last) out.push(text.slice(last, m.index))
    out.push({ docId: Number(m[1]), page: Number(m[2]), raw: m[0] })
    last = m.index + m[0].length
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

/** Lines to blocks: runs of "- " lines become a list, other runs a paragraph; blank lines split paragraphs. */
export function parseBlocks(text) {
  const blocks = []
  let current = null
  for (const line of (text ?? '').replace(/\r\n?/g, '\n').split('\n')) {
    const bullet = /^\s*- (.*)$/.exec(line)
    if (bullet) {
      if (current?.type !== 'list') blocks.push((current = { type: 'list', items: [] }))
      current.items.push(bullet[1])
    } else if (line.trim() === '') {
      current = null
    } else {
      if (current?.type !== 'para') blocks.push((current = { type: 'para', lines: [] }))
      current.lines.push(line)
    }
  }
  return blocks
}

function findCitation(citations, docId, page) {
  return (citations ?? []).find((c) => Number(c.document_id) === docId && Number(c.page) === page)
}

export function CitationChip({ docId, page, citation, doc }) {
  const href = `${API}${citation?.url ?? `/documents/${docId}/file#page=${page}`}`
  if (!citation) {
    return (
      <a className="cite-chip cite-unverified" href={href} target="_blank" rel="noopener noreferrer"
        data-testid="citation-chip" data-doc-id={docId} data-page={page} data-verified="false"
        aria-label={`Source page ${page}, unverified citation, opens in a new tab`}
        title="This citation was not in the checked list of sources">
        Source p.{page} <span className="cite-mark" data-testid="citation-unverified">⚠ unverified</span>
      </a>
    )
  }
  const name = doc?.doc_type ? docTypeLabel(doc.doc_type) : doc?.filename ?? `Document ${docId}`
  return (
    <a className="cite-chip" href={href} target="_blank" rel="noopener noreferrer"
      data-testid="citation-chip" data-doc-id={docId} data-page={page} data-verified="true"
      aria-label={`${doc?.filename ?? name}, page ${page}, opens in a new tab`} title={doc?.filename ?? undefined}>
      {name} · p.{page}
    </a>
  )
}

function Inline({ text, citations, docs }) {
  return splitCitations(text).map((part, i) =>
    typeof part === 'string' ? (
      part
    ) : (
      <CitationChip key={i} docId={part.docId} page={part.page}
        citation={findCitation(citations, part.docId, part.page)} doc={docs?.[part.docId]} />
    ),
  )
}

/** The answer as plain text with chips. `citations` is the done event's list; `docs` maps id -> {filename, doc_type}. */
export function AnswerText({ text, citations, docs }) {
  return (
    <div className="answer-text" data-testid="answer-text">
      {parseBlocks(text).map((b, i) =>
        b.type === 'list' ? (
          <ul key={i}>
            {b.items.map((item, j) => <li key={j}><Inline text={item} citations={citations} docs={docs} /></li>)}
          </ul>
        ) : (
          <p key={i}>
            {b.lines.map((l, j) => (
              <span key={j}>{j > 0 && <br />}<Inline text={l} citations={citations} docs={docs} /></span>
            ))}
          </p>
        ),
      )}
    </div>
  )
}

/** Document ids cited anywhere in the text. */
export function citedDocIds(text) {
  return [...new Set(splitCitations(text ?? '').filter((p) => typeof p !== 'string').map((p) => p.docId))]
}

/** Banner rule (Step 4): failed or repaired grounding. Model errors, refusals and the tool-cap apology carry no figures. */
export function needsGroundingBanner(grounding) {
  if (!grounding) return false
  if (grounding.repaired || grounding.unverified) return true
  if (grounding.passed === false && !['model_error', 'refused', 'cap_reached'].includes(grounding.status)) return true
  return false
}
