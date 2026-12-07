// Part 14: a small Server-Sent Events parser for fetch() bodies. EventSource
// only does GET, and the chat endpoint is a POST.
//
//   const parser = createSSEParser((event) => ...)   // event: {event, data}
//   parser.feed(uint8ArrayOrString)  // any chunking, even one byte at a time
//   parser.end()                     // the stream ended: an unfinished event is
//                                    // discarded, as the SSE spec says
//
// Follows the SSE format: "event:" names the event (default "message"),
// "data:" lines are joined with "\n", a blank line dispatches, lines starting
// with ":" are comments. CRLF, LF and CR line endings all work. `data` is the
// raw string; parseJSON below reads it.

export function createSSEParser(onEvent) {
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  let eventName = ''
  let dataLines = []

  function dispatch() {
    if (dataLines.length > 0 || eventName) {
      onEvent({ event: eventName || 'message', data: dataLines.join('\n') })
    }
    eventName = ''
    dataLines = []
  }

  function line(text) {
    if (text === '') return dispatch()
    if (text.startsWith(':')) return undefined
    const colon = text.indexOf(':')
    const field = colon === -1 ? text : text.slice(0, colon)
    let value = colon === -1 ? '' : text.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'event') eventName = value
    else if (field === 'data') dataLines.push(value)
    return undefined
  }

  function drain(final) {
    for (;;) {
      const m = /\r\n|\n|\r/.exec(buffer)
      if (!m) break
      // A CR at the very end may be the first half of a CRLF split across chunks.
      if (m[0] === '\r' && m.index === buffer.length - 1 && !final) break
      line(buffer.slice(0, m.index))
      buffer = buffer.slice(m.index + m[0].length)
    }
  }

  return {
    feed(chunk) {
      buffer += typeof chunk === 'string' ? chunk : decoder.decode(chunk, { stream: true })
      drain(false)
    },
    end() {
      buffer += decoder.decode()
      drain(true)
      buffer = ''
      eventName = ''
      dataLines = []
    },
  }
}

export function parseJSON(data) {
  try {
    return JSON.parse(data)
  } catch {
    return null
  }
}
