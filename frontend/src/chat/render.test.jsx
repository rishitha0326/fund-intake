import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { API } from '../api.js'
import { AnswerText, needsGroundingBanner, parseBlocks, splitCitations } from './render.jsx'

const cite = (id, page) => ({ document_id: id, page, url: `/documents/${id}/file#page=${page}` })

describe('answer renderer', () => {
  // Test 1
  it('turns [doc:12 p.2] into a link to /documents/12/file#page=2', () => {
    render(<AnswerText text="Called $500.00 [doc:12 p.2]." citations={[cite(12, 2)]}
      docs={{ 12: { filename: 'granite_call.pdf', doc_type: 'capital_call' } }} />)
    const link = screen.getByTestId('citation-chip')
    expect(link.tagName).toBe('A')
    expect(link.getAttribute('href')).toBe(`${API}/documents/12/file#page=2`)
    expect(new URL(link.href).pathname).toBe('/documents/12/file')
    expect(new URL(link.href).hash).toBe('#page=2')
    expect(link.getAttribute('target')).toBe('_blank')
    expect(link.getAttribute('rel')).toContain('noopener')
    expect(link.textContent).toBe('Capital call · p.2')
    expect(link.dataset.verified).toBe('true')
    expect(link.getAttribute('aria-label')).toContain('granite_call.pdf')
  })

  // Test 2
  it('renders HTML-like text as text, never as markup', () => {
    const evil = 'See <img src=x onerror=alert(1)> and <script>alert(2)</script>\n- <b>bold?</b>'
    const { container } = render(<AnswerText text={evil} citations={[]} />)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
    expect(container.textContent).toContain('<img src=x onerror=alert(1)>')
    expect(container.textContent).toContain('<script>alert(2)</script>')
    expect(container.textContent).toContain('<b>bold?</b>')
  })

  // Test 5
  it('shows "Source p.N" and an unverified mark for a citation missing from the done list', () => {
    render(<AnswerText text="Fee [doc:99 p.4]" citations={[cite(12, 2)]} />)
    const chip = screen.getByTestId('citation-chip')
    expect(chip.textContent).toContain('Source p.4')
    expect(chip.dataset.verified).toBe('false')
    expect(screen.getByTestId('citation-unverified').textContent).toContain('unverified')
    expect(chip.getAttribute('href')).toBe(`${API}/documents/99/file#page=4`)
  })

  it('falls back to "Document N" until the filename is known', () => {
    render(<AnswerText text="[doc:5 p.1]" citations={[cite(5, 1)]} docs={{}} />)
    expect(screen.getByTestId('citation-chip').textContent).toBe('Document 5 · p.1')
  })

  it('keeps line breaks and turns "- " lines into a list', () => {
    const { container } = render(<AnswerText text={'Two rows:\n- Call [doc:1 p.1]\n- Fee\nLine one\nLine two'}
      citations={[cite(1, 1)]} />)
    expect(container.querySelectorAll('li')).toHaveLength(2)
    expect(container.querySelector('li a')).not.toBeNull()
    expect(container.querySelectorAll('br')).toHaveLength(1)
    expect(parseBlocks('a\n\nb').map((b) => b.type)).toEqual(['para', 'para'])
  })

  it('splits citations out of text', () => {
    expect(splitCitations('a [doc:3 p.2] b')).toEqual(['a ', { docId: 3, page: 2, raw: '[doc:3 p.2]' }, ' b'])
    expect(splitCitations('[doc:x p.2]')).toEqual(['[doc:x p.2]'])
  })
})

describe('grounding banner rule', () => {
  it('shows for failed or repaired grounding, not for passed', () => {
    expect(needsGroundingBanner({ passed: true, repaired: false, unverified: false, status: 'answered' })).toBe(false)
    expect(needsGroundingBanner({ passed: true, repaired: true, unverified: false, status: 'repaired' })).toBe(true)
    expect(needsGroundingBanner({ passed: false, repaired: true, unverified: true, status: 'unverified' })).toBe(true)
    expect(needsGroundingBanner({ passed: false, repaired: false, unverified: false, status: 'answered' })).toBe(true)
    expect(needsGroundingBanner({ passed: false, repaired: false, unverified: false, status: 'model_error' })).toBe(false)
    expect(needsGroundingBanner(null)).toBe(false)
  })
})
