// @vitest-environment jsdom

import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AppErrorBoundary } from './AppErrorBoundary'

function BrokenSelection(): never {
  throw new Error('malformed selection payload')
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('AppErrorBoundary', () => {
  it('shows a recoverable page instead of clearing the React root', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined)

    render(
      <AppErrorBoundary>
        <BrokenSelection />
      </AppErrorBoundary>,
    )

    expect(screen.getByRole('alert').textContent).toContain('当前页面显示异常')
    expect(screen.getByRole('button', { name: '重新加载' })).toBeTruthy()
  })
})
