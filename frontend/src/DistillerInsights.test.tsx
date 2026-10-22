// @vitest-environment jsdom

import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'
import { DistillerInsights, type ProjectInsights } from './DistillerInsights'

afterEach(cleanup)

function projectInsights(): ProjectInsights {
  return {
    purpose: {
      status: 'PARTIAL',
      summary: '已识别技术结构；模板未声明业务目标，具体业务用途无法判断。',
      evidence: ['骨架模板记录了 2 个工程模块。'],
    },
    extractableSkeleton: {
      status: 'PARTIAL',
      summary: '已识别 2 个模块、1 个层级和 1 个扩展点。',
      modules: [
        { key: 'impl', name: 'adapter-impl', path: 'adapter-impl', role: 'impl', status: 'DETERMINED' },
        { key: 'api', name: 'adapter-api', path: 'adapter-api', role: 'api', status: 'DETERMINED' },
      ],
      layers: [{
        key: 'entry',
        label: '接入层',
        moduleKeys: ['api'],
        packageRoots: [{ moduleKey: 'api', package: 'com.example.api', exemplars: [] }],
        preferredGenerationPackage: 'com.example.api',
        status: 'DETERMINED',
      }],
      extensionPoints: [{
        id: 'extension:impl:Handler:handler',
        name: '交易处理器',
        layer: 'entry',
        moduleKey: 'impl',
        package: 'com.example.impl',
        contractType: 'INTERFACE',
        contract: 'Handler',
        description: '新交易实现该契约。',
        status: 'DETERMINED',
      }],
      unresolved: [],
    },
    extractionReasons: [{ subject: '模块结构', reason: '构建模板明确记录了 2 个模块。', evidenceType: 'TEMPLATE' }],
    architecture: {
      nodes: [
        { id: 'module:impl', type: 'MODULE', label: 'adapter-impl', detail: '角色：impl', status: 'DETERMINED' },
        { id: 'module:api', type: 'MODULE', label: 'adapter-api', detail: '角色：api', status: 'DETERMINED' },
        { id: 'layer:entry', type: 'LAYER', label: '接入层', detail: '推荐代码包：com.example.api', status: 'DETERMINED' },
        { id: 'extension:impl:Handler:handler', type: 'EXTENSION_POINT', label: '交易处理器', detail: '新交易实现该契约。', status: 'DETERMINED' },
      ],
      relations: [{
        id: 'module:impl:DEPENDS_ON:module:api',
        source: 'module:impl',
        target: 'module:api',
        type: 'DEPENDS_ON',
        label: '模块依赖',
        evidence: '模板 modules[impl].dependencies 明确声明 artifactId=adapter-api。',
      }],
    },
  }
}

describe('DistillerInsights', () => {
  it('leads with project purpose, extractable structure and the architecture map', () => {
    render(<DistillerInsights insights={projectInsights()} interpretation="AI 解读正文" />)

    expect(screen.getByRole('heading', { name: '原项目是做什么的' })).toBeTruthy()
    expect(screen.getByText(/具体业务用途无法判断/)).toBeTruthy()
    expect(screen.getByRole('heading', { name: '可以提取什么骨架' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: '为什么这样提取' })).toBeTruthy()
    const graph = screen.getByRole('region', { name: /骨架架构图/ })
    expect(within(graph).getAllByText('adapter-api').length).toBeGreaterThan(0)
    expect(within(graph).getAllByText('交易处理器').length).toBeGreaterThan(0)
    expect(graph.getAttribute('tabindex')).toBe('0')
  })

  it('keeps every architecture relation tied to its template evidence', async () => {
    const user = userEvent.setup()
    render(<DistillerInsights insights={projectInsights()} />)

    await user.click(screen.getByText('查看全部关系与依据（1）'))
    expect(screen.getByText('模块依赖')).toBeTruthy()
    expect(screen.getByText(/明确声明 artifactId=adapter-api/)).toBeTruthy()
  })

  it('degrades malformed or partial insight payloads inside the module', () => {
    render(<DistillerInsights insights={{
      purpose: { summary: '' },
      extractableSkeleton: { modules: [{ name: 'partial-module' }] },
      architecture: { nodes: [{ type: 'UNKNOWN' }] },
    } as unknown as ProjectInsights} />)

    expect(screen.getAllByText('无法判断').length).toBeGreaterThan(0)
    expect(screen.getByText('partial-module')).toBeTruthy()
    expect(screen.getByText('当前分析产物没有可用的架构节点，无法生成骨架设计图。')).toBeTruthy()
  })
})
