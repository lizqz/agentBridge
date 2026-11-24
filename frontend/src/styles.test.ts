import { describe, expect, it } from 'vitest'
// @ts-expect-error Node types are not part of the browser application build.
import { readFileSync } from 'node:fs'

const styles = readFileSync(new URL('./styles.css', import.meta.url), 'utf8')

function declarationBlock(selector: string) {
  const selectorStart = styles.indexOf(selector)
  expect(selectorStart, `missing CSS rule: ${selector}`).toBeGreaterThanOrEqual(0)
  const declarationStart = styles.indexOf('{', selectorStart)
  const declarationEnd = styles.indexOf('}', declarationStart)
  expect(declarationStart).toBeGreaterThan(selectorStart)
  expect(declarationEnd).toBeGreaterThan(declarationStart)
  return styles.slice(declarationStart + 1, declarationEnd)
}

function exactDeclarationBlock(selector: string) {
  const selectorStart = styles.indexOf(`\n${selector} {`)
  expect(selectorStart, `missing exact CSS rule: ${selector}`).toBeGreaterThanOrEqual(0)
  const declarationStart = styles.indexOf('{', selectorStart)
  const declarationEnd = styles.indexOf('}', declarationStart)
  return styles.slice(declarationStart + 1, declarationEnd)
}

function declarationBlockAfter(anchor: string, selector: string) {
  const anchorStart = styles.indexOf(anchor)
  expect(anchorStart, `missing CSS anchor: ${anchor}`).toBeGreaterThanOrEqual(0)
  const nextMedia = styles.indexOf('\n@media ', anchorStart + anchor.length)
  const scopeEnd = nextMedia < 0 ? styles.length : nextMedia
  const selectorStart = styles.indexOf(selector, anchorStart)
  expect(selectorStart, `missing CSS rule after ${anchor}: ${selector}`).toBeGreaterThanOrEqual(anchorStart)
  expect(selectorStart, `CSS rule escaped ${anchor}: ${selector}`).toBeLessThan(scopeEnd)
  const declarationStart = styles.indexOf('{', selectorStart)
  const declarationEnd = styles.indexOf('}', declarationStart)
  return styles.slice(declarationStart + 1, declarationEnd)
}

describe('selectable option color contracts', () => {
  it('keeps pale hover colors away from selected guided options', () => {
    const hover = declarationBlock('.guided-field-options button:hover:not(:disabled):not(.selected)')
    const selectedHover = declarationBlock('.guided-field-options button.selected:hover:not(:disabled)')

    expect(styles).toContain('.guided-field-options button:focus-visible:not(.selected)')
    expect(styles).toContain('.guided-field-options button.selected:focus-visible')
    expect(hover).toContain('color: #5f0b13')
    expect(hover).toContain('background: #fff7f7')
    expect(selectedHover).toContain('color: #fff')
    expect(selectedHover).toContain('background: #75000a')
  })

  it('preserves readable selected states for entry, segmented, and checkbox options', () => {
    expect(declarationBlock('.entry-type-options button.selected:hover:not(:disabled)')).toContain('background: #75000a')
    expect(declarationBlock('.segmented button.selected:hover')).toContain('color: #75000a')
    expect(declarationBlock('.guided-checkbox-list label.selected:hover')).toContain('color: #3e1115')
  })
})

describe('compact workspace layout contracts', () => {
  it('reserves more desktop height for the active work area', () => {
    expect(declarationBlock('.app-shell')).toContain('grid-template-rows: 60px 44px minmax(0, 1fr)')
    expect(declarationBlock('.brand-bar')).toContain('min-height: 60px')
    expect(declarationBlock('.product-tabs')).toContain('min-height: 44px')
    expect(exactDeclarationBlock('.flow-workspace')).toContain('gap: 9px')
    expect(exactDeclarationBlock('.workspace-heading')).toContain('margin: 8px 0 0')
    expect(exactDeclarationBlock('.workflow-steps li > button')).toContain('min-height: 50px')
  })

  it('keeps the confirmation workspace more compact than the shared layout', () => {
    expect(declarationBlock('.flow-workspace.confirmation-workspace')).toContain('grid-template-rows: 42px 42px minmax(0, 1fr)')
    expect(declarationBlock('.confirmation-workspace .workflow-steps li > button')).toContain('min-height: 40px')
    expect(declarationBlock('.confirmation-workspace .workflow-steps li > button')).toContain('padding: 4px 8px')
  })

  it('keeps the workbench body from becoming a hidden focus scroll container', () => {
    const workbenchBody = declarationBlock('.workbench-body')
    const structuredEditor = declarationBlockAfter('.confirmation-main', '.structured-editor')

    expect(workbenchBody).toContain('overflow: clip')
    expect(workbenchBody).not.toContain('overflow: hidden')
    expect(structuredEditor).toContain('overflow-y: auto')
  })

  it('applies the same height reduction on narrow screens', () => {
    const mobile = '@media (max-width: 800px)'
    expect(declarationBlockAfter(mobile, '.app-shell')).toContain('grid-template-rows: 54px 44px minmax(0, 1fr)')
    expect(declarationBlockAfter(mobile, '.brand-bar')).toContain('min-height: 54px')
    expect(declarationBlockAfter(mobile, '.workflow-steps li > button')).toContain('min-height: 46px')
    expect(declarationBlockAfter(mobile, '.flow-workspace.confirmation-workspace')).toContain('grid-template-rows: 42px 40px minmax(0, 1fr)')
    expect(declarationBlockAfter(mobile, '.confirmation-workspace .workflow-steps li > button')).toContain('min-height: 38px')
  })
})
describe('field record layout contracts', () => {
  it('wraps field records and gives nested sub-fields their own full-width block', () => {
    const fieldRecord = exactDeclarationBlock('.field-record')
    expect(fieldRecord).toContain('flex-wrap: wrap')
    expect(fieldRecord).not.toContain('grid-template-columns:')
    expect(exactDeclarationBlock('.field-record .form-field.nested[data-field-key="subFields"]')).toContain('flex: 1 1 100%')
    expect(exactDeclarationBlock('.field-record .object-editor')).toContain('auto-fit')
    expect(exactDeclarationBlock('.field-record > .form-field[data-field-key="description"]')).toContain('flex: 2 1 260px')
  })

  it('keeps overflowing editor content reachable and adapts to the editor width', () => {
    const structuredEditor = declarationBlockAfter('.confirmation-main', '.structured-editor')
    expect(structuredEditor).toContain('container-type: inline-size')
    expect(structuredEditor).toContain('overflow-x: auto')
    expect(styles).toContain('@container field-editor (max-width: 1080px)')
    expect(styles).toContain('@container field-editor (max-width: 760px)')
    expect(styles).toContain('@container field-editor (max-width: 480px)')
  })
})
