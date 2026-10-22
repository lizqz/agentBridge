// @vitest-environment jsdom

import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { ProcessWaterfall } from './App'

afterEach(cleanup)

describe('ProcessWaterfall', () => {
  it('presents a rich analysis narrative without exposing cache replay details', () => {
    render(<ProcessWaterfall job={{
      jobId: 'cached-job',
      kind: 'distiller',
      status: 'running',
      progress: 0.76,
      message: '固定分析回放：加载已验证快照',
      events: [{
        seq: 1,
        stage: 'replay',
        progress: 0.76,
        message: '内容摘要已命中验证过的同一份快照',
        status: 'active',
      }],
      cached: true,
      replay: true,
      estimatedRemainingSeconds: 2,
    }} />)

    expect(screen.getByRole('region', { name: 'AI 分析过程' })).toBeTruthy()
    expect(screen.getByText('展示系统采用的分析步骤、判断线索与核验过程')).toBeTruthy()
    expect(screen.getByText('归纳类的职责候选')).toBeTruthy()
    expect(screen.getByText(/结合命名、注解、实现接口、被调用方式和依赖对象/)).toBeTruthy()
    expect(screen.getByText('交叉核验 AI 判断与规则证据')).toBeTruthy()
    expect(screen.queryByText(/固定分析回放/)).toBeNull()
    expect(screen.queryByText(/快照/)).toBeNull()
    expect(screen.queryByText(/内容摘要已命中/)).toBeNull()
  })

  it('adds explanatory context to document analysis events', () => {
    render(<ProcessWaterfall events={[{
      seq: 1,
      stage: 'document-1',
      progress: 0.1,
      message: '解析段落与表格',
      detail: '区分说明文字、字段定义和报文样例，并保留可回看的原文位置。',
      status: 'active',
    }]} />)

    expect(screen.getByText('解析段落与表格')).toBeTruthy()
    expect(screen.getByText(/保留可回看的原文位置/)).toBeTruthy()
    expect(screen.getByText('正在分析')).toBeTruthy()
  })
})
