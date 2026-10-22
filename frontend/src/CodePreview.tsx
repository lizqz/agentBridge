import Editor, { loader } from '@monaco-editor/react'
import { FileCode, SpinnerGap, Warning } from '@phosphor-icons/react'
import * as monaco from 'monaco-editor/editor/editor.api'
import editorWorker from 'monaco-editor/editor/editor.worker?worker'
import 'monaco-editor/language/json/monaco.contribution'
import 'monaco-editor/languages/definitions/ini/register'
import 'monaco-editor/languages/definitions/java/register'
import 'monaco-editor/languages/definitions/markdown/register'
import 'monaco-editor/languages/definitions/xml/register'
import 'monaco-editor/languages/definitions/yaml/register'
import { useEffect, useMemo, useState } from 'react'
import { api } from './api'

self.MonacoEnvironment = {
  getWorker: () => new editorWorker(),
}
loader.config({ monaco })

type GeneratedFile = {
  kind: string
  path: string
}

type SourcePreview = {
  path: string
  language: string
  sizeBytes: number
  content: string
}

const PREVIEWABLE_SUFFIXES = [
  '.java', '.xml', '.json', '.md', '.markdown', '.properties', '.yml', '.yaml', '.gradle', '.txt',
]

function isPreviewable(path: string) {
  const lower = path.toLowerCase()
  return lower.endsWith('/pom.xml') || lower === 'pom.xml' || PREVIEWABLE_SUFFIXES.some((suffix) => lower.endsWith(suffix))
}

function filename(path: string) {
  return path.split('/').pop() || path
}

export default function CodePreview({ taskId, files, fill = false }: { taskId: string; files: GeneratedFile[]; fill?: boolean }) {
  const previewable = useMemo(() => files.filter((file) => isPreviewable(file.path)), [files])
  const initialPath = previewable.find((file) => file.path.endsWith('.java'))?.path || previewable[0]?.path || ''
  const [selectedPath, setSelectedPath] = useState(initialPath)
  const [source, setSource] = useState<SourcePreview | null>(null)
  const [loading, setLoading] = useState(Boolean(initialPath))
  const [error, setError] = useState('')

  useEffect(() => {
    if (!selectedPath) return
    const controller = new AbortController()
    let active = true
    setLoading(true)
    setError('')
    api<SourcePreview>(`/api/tasks/${taskId}/source?path=${encodeURIComponent(selectedPath)}`, {
      signal: controller.signal,
    })
      .then((value) => { if (active) setSource(value) })
      .catch((requestError: Error) => {
        if (active && requestError.name !== 'AbortError') setError(requestError.message)
      })
      .finally(() => { if (active) setLoading(false) })
    return () => {
      active = false
      controller.abort()
    }
  }, [selectedPath, taskId])

  if (!previewable.length) {
    return <div className="code-preview-empty"><FileCode size={20} /><span>该工程没有可在线预览的文本源码。</span></div>
  }

  return (
    <section className={`code-preview ${fill ? 'is-fill' : ''}`} aria-labelledby="code-preview-title">
      <header className="code-preview-header">
        <div>
          <span>生成源码</span>
          <h3 id="code-preview-title">代码预览</h3>
        </div>
        <span>{previewable.length} 个文本文件</span>
      </header>
      <div className="code-preview-layout">
        <nav className="source-file-list" aria-label="生成源码文件">
          {previewable.map((file) => (
            <button
              type="button"
              key={file.path}
              className={selectedPath === file.path ? 'active' : ''}
              aria-current={selectedPath === file.path ? 'true' : undefined}
              onClick={() => setSelectedPath(file.path)}
              title={file.path}
            >
              <FileCode size={16} />
              <span><strong>{filename(file.path)}</strong><small>{file.path}</small></span>
            </button>
          ))}
        </nav>
        <div className="monaco-shell">
          <div className="source-preview-toolbar">
            <span>{selectedPath}</span>
            <span>{source ? `${source.language.toUpperCase()} / ${Math.max(1, Math.ceil(source.sizeBytes / 1024))} KB` : '读取中'}</span>
          </div>
          {loading ? (
            <div className="monaco-state"><SpinnerGap className="spin" size={22} /><span>正在读取生成源码</span></div>
          ) : error ? (
            <div className="monaco-state error"><Warning size={22} weight="fill" /><span>{error}</span></div>
          ) : source ? (
            <div className="monaco-editor-frame">
              <Editor
                height="100%"
                path={`agentbridge://${taskId}/${source.path}`}
                language={source.language}
                value={source.content}
                theme="vs"
                loading={<div className="monaco-state"><SpinnerGap className="spin" size={22} /><span>正在加载 Monaco 编辑器</span></div>}
                options={{
                  readOnly: true,
                  domReadOnly: true,
                  automaticLayout: true,
                  accessibilitySupport: 'on',
                  minimap: { enabled: false },
                  fontFamily: 'Consolas, "SFMono-Regular", monospace',
                  fontSize: 13,
                  lineHeight: 20,
                  lineNumbersMinChars: 3,
                  padding: { top: 12, bottom: 12 },
                  renderLineHighlight: 'line',
                  scrollBeyondLastLine: false,
                  smoothScrolling: true,
                  stickyScroll: { enabled: true },
                  wordWrap: 'off',
                }}
              />
            </div>
          ) : null}
        </div>
      </div>
    </section>
  )
}
