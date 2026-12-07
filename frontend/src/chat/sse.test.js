import { describe, expect, it } from 'vitest'
import { createSSEParser } from './sse.js'

const STREAM =
  'event: tool\ndata: {"name": "query_transactions"}\n\n' +
  ': keep-alive comment\n' +
  'event: token\ndata: {"text": "Called €1,000.00 — "}\n\n' +
  'event: token\r\ndata: {"text": "see [doc:12 p.2]"}\r\n\r\n' +
  'event: done\ndata: {"message_id": 7, "citations": [{"document_id": 12, "page": 2}],\ndata: "status": "answered"}\n\n'

function collect(feedAll) {
  const events = []
  const parser = createSSEParser((e) => events.push(e))
  feedAll(parser)
  parser.end()
  return events
}

describe('SSE parser', () => {
  it('reads named events with multi-line data and CRLF endings', () => {
    const events = collect((p) => p.feed(STREAM))
    expect(events.map((e) => e.event)).toEqual(['tool', 'token', 'token', 'done'])
    expect(JSON.parse(events[1].data).text).toBe('Called €1,000.00 — ')
    expect(JSON.parse(events[3].data)).toEqual({ message_id: 7, citations: [{ document_id: 12, page: 2 }], status: 'answered' })
  })

  // Test 3: events split across chunk boundaries, one byte at a time, give the same events.
  it('gives the same events when fed one byte at a time', () => {
    const whole = collect((p) => p.feed(new TextEncoder().encode(STREAM)))
    const bytes = new TextEncoder().encode(STREAM)
    const byteByByte = collect((p) => { for (const b of bytes) p.feed(new Uint8Array([b])) })
    expect(byteByByte).toEqual(whole)
    expect(byteByByte).toHaveLength(4)
    // Multi-byte characters (€, —) survive being split mid-character.
    expect(JSON.parse(byteByByte[1].data).text).toBe('Called €1,000.00 — ')
  })

  it('handles a CRLF split between chunks without inventing a blank line', () => {
    const events = collect((p) => { p.feed('event: token\r'); p.feed('\ndata: {"text":"a"}\r'); p.feed('\n\r\n') })
    expect(events).toEqual([{ event: 'token', data: '{"text":"a"}' }])
  })

  it('discards an unfinished event when the stream ends', () => {
    const events = collect((p) => p.feed('event: token\ndata: {"text":"a"}\n\nevent: done\ndata: {"message_id"'))
    expect(events.map((e) => e.event)).toEqual(['token'])
  })
})
