import {
  ArrowClockwise,
  ArrowLeft,
  ArrowRight,
  ArrowsIn,
  ArrowsOut,
  Check,
  CheckCircle,
  Code,
  DownloadSimple,
  FileArchive,
  FileArrowUp,
  FileCode,
  FolderOpen,
  Info,
  Eye,
  EyeSlash,
  LockKey,
  PencilSimple,
  Plus,
  SpinnerGap,
  SignOut,
  Trash,
  UploadSimple,
  Warning,
  X,
} from '@phosphor-icons/react'
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, releaseAgentSession, uploadForm } from './api'
import { DistillerInsights, type ProjectInsights } from './DistillerInsights'

const CodePreview = lazy(() => import('./CodePreview'))

type TopTab = 'agent' | 'distiller'
type TaskMode = 'default' | 'extend'
type Phase = 'idle' | 'integration' | 'extracting' | 'confirmation' | 'running' | 'complete' | 'error'
type SetupStep = 'task' | 'integration' | 'document'
type AgentViewStep = 1 | 2 | 3 | 4 | 5
type JsonValue = string | number | boolean | null | JsonObject | JsonValue[]
type JsonObject = { [key: string]: JsonValue }

type Health = {
  taskModes: string[]
  defaultTaskMode: string
  extendTaskMode: string
  placementHeaders: string[]
  confirmationGroups: string[]
}

type AuthStatus = {
  required: boolean
  authenticated: boolean
}

type PendingItem = {
  path?: string
  taskId?: string
  status?: string
  reason?: string
  attempts?: number
}

type ConfirmationEvidenceExcerpt = {
  location: string
  quote: string
}

type ConfirmationEvidence = {
  found: boolean
  location?: string
  quote?: string
  message?: string
  excerpts: ConfirmationEvidenceExcerpt[]
}

const EMPTY_CONFIRMATION_EVIDENCE: ConfirmationEvidence = {
  found: false,
  message: '文档中未找到相关描述',
  excerpts: [],
}

type ConfirmationOption = {
  value: ConfirmationScalar
  label: string
  description: string
}

type ConfirmationScalar = string | number | boolean
type ConfirmationValue = ConfirmationScalar | string[]

type ConfirmationField = {
  key: string
  label: string
  question: string
  meaning: string
  impact: string
  control: 'radio' | 'select' | 'text' | 'number' | 'number-or-select' | 'toggle' | 'readonly' | 'readonly-list' | 'checkbox-list'
  required: boolean
  readonly?: boolean
  options: ConfirmationOption[]
  recommendedValue: ConfirmationValue | null
  valueSource: string
  recommendationBasis: string
  evidence: ConfirmationEvidence
  visibleWhen?: Record<string, ConfirmationScalar[]>
}

type ConfirmationHelpSection = {
  title: string
  description?: string
  body?: string
  items?: Array<{ label: string; description: string }>
}

type ConfirmationItem = {
  id: string
  group: string
  fieldKey: string
  moduleLabel?: string
  title: string
  reason?: string
  question: string
  impact: string
  path: string
  required: boolean
  affectedLabels: string[]
  evidence: ConfirmationEvidence
  options: ConfirmationOption[]
  automatic?: boolean
  status?: string
  fields?: ConfirmationField[]
  initialValues?: Record<string, ConfirmationValue>
  helpSections?: ConfirmationHelpSection[]
  blocked?: boolean
  blockedReason?: string
  batch?: {
    entryType?: string | null
    transactionCodes: string[]
    remainingCount: number
  } | null
}

type ChangeSummary = {
  renamed: Record<string, string>
  removed: string[]
  affected: Record<string, Record<string, number>>
}

type AgentSession = {
  sessionId: string
  stage: string
  partialIr: Record<string, unknown>
  pendingConfirmations: PendingItem[]
  confirmationItems: ConfirmationItem[]
  consistencyFindings: Record<string, unknown>[]
  semanticConsistencyAudit: Record<string, unknown>
  extractionError?: {
    message?: string
    items?: PendingItem[]
  } | null
  canContinue: boolean
  changeSummary?: ChangeSummary
}

function describeChangeSummary(summary?: ChangeSummary): string {
  if (!summary) return ''
  const renamed = Object.entries(summary.renamed || {})
  const removed = summary.removed || []
  if (!renamed.length && !removed.length) return ''
  const affected = summary.affected || {}
  const count = Object.values(affected).reduce((total, group) => {
    if (!group || typeof group !== 'object') return total
    return total + Object.values(group).reduce(
      (sum, value) => sum + (typeof value === 'number' ? value : 0),
      0,
    )
  }, 0)
  const parts: string[] = []
  if (renamed.length) {
    parts.push(`交易码 ${renamed.map(([before, after]) => `${before} → ${after}`).join('、')} 的引用已同步`)
  }
  if (removed.length) {
    parts.push(`已清理 ${removed.join('、')} 的残留引用`)
  }
  parts.push(`共处理 ${count} 处`)
  return `已保存：${parts.join('；')}。`
}

type ConfirmationPreview = {
  draft: Record<string, unknown>
  summary: string
  effectiveGroup?: JsonValue
}

type GroupWriteReview = {
  group: string
  value: JsonValue
}

type IntegrationResult = {
  contextId: string
  status: string
  interpretation: string
  rows: string[][]
  templateDownload?: string
  confirmed?: boolean
  cached?: boolean
}

type WorkflowResult = {
  taskId: string
  stage: string
  status: string
  validationPassed: boolean
  validationStatus?: 'passed' | 'partial' | 'failed'
  generationAttempts: number
  events: Array<Record<string, unknown>>
  validationReport: {
    status?: 'passed' | 'partial' | 'failed'
    summary?: Record<string, number>
    checks?: Array<{
      id?: string
      name?: string
      passed?: boolean
      status?: 'passed' | 'failed' | 'skipped'
      details?: { skipped?: string } & Record<string, unknown>
      issues?: Array<{ message?: string }>
    }>
  }
  generatedFiles: Array<{ kind: string; path: string; changeType?: 'ADDED' | 'MODIFIED' | 'EXISTING' }>
  automaticDefaults?: string[]
  downloads: Record<string, string | null>
}

type DistillerResult = {
  projectName: string
  summary: {
    totalClasses: number
    layerCounts: Record<string, number>
    highConfidenceClasses: number
    reviewClasses: number
    undeterminedClasses: number
  }
  summaryText: string
  interpretation: string
  warnings: string[]
  rows: string[][]
  downloads: Record<string, string | null>
  cached?: boolean
  projectInsights?: ProjectInsights
}

type AnalysisEvent = {
  seq: number
  stage?: string
  progress: number
  message: string
  detail?: string
  status: 'active' | 'complete' | 'error'
}

type AnalysisJob<T> = {
  jobId: string
  kind: 'integration' | 'distiller'
  status: 'running' | 'complete' | 'error'
  progress: number
  message: string
  events: AnalysisEvent[]
  cached: boolean
  replay?: boolean
  pollAfterMs?: number
  estimatedRemainingSeconds?: number | null
  result?: T | null
  error?: string | null
}

const GROUP_LABELS: Record<string, string> = {
  transactions: '交易清单',
  fieldTables: '字段定义',
  codeTables: '码值映射',
  cryptography: '加解密',
  communications: '通讯入口',
}

function emptyGroupValue(group: string): JsonValue {
  return group === 'cryptography' ? {} : []
}

// 旧内核浏览器（Chrome/Edge < 98 等企业内嵌浏览器）没有 structuredClone，
// 直接调用会在校对台挂载时抛 ReferenceError 并命中错误边界。
function cloneJson<T extends JsonValue>(value: T): T {
  if (typeof structuredClone === 'function') return structuredClone(value)
  return JSON.parse(JSON.stringify(value)) as T
}

function sessionGroupValue(session: AgentSession, group: string): JsonValue {
  const partialIr = session.partialIr
  const value = partialIr && typeof partialIr === 'object' && !Array.isArray(partialIr) ? partialIr[group] : undefined
  return cloneJson(value === undefined ? emptyGroupValue(group) : value as JsonValue)
}

const PROPERTY_LABELS: Record<string, string> = {
  transactionCode: '交易码', transactionName: '交易名称', entryType: '入口类型',
  identifierSource: '标识来源',
  requestFields: '请求字段', responseFields: '应答字段', name: '字段名',
  description: '说明', type: '字段类型', documentType: '文档原始类型',
  targetType: '目标类型', length: '长度', precision: '精度', scale: '小数位',
  itemType: '数组元素类型', required: '是否必填', note: '备注',
  encryptedPayload: '加密载荷', subFields: '子字段', confidence: '置信度', source: '来源',
  codeDimension: '码值维度', formatHint: '格式提示', enumValues: '内联枚举',
  requiredWhen: '条件必填', codeSetId: '码表 ID',
  dimensionName: '维度名称', dimensionDescription: '维度说明', codeSetRole: '码表角色',
  scope: '作用域', transactionCodes: '适用交易', values: '码值', code: '代码',
  meaning: '含义', globalSwitchReference: '全局开关引用', policies: '交易策略',
  referenceType: '引用类型', referenceName: '引用名称', schemeId: '加密方案',
  enabledReference: '策略开关引用', algorithms: '算法参数', keyTransport: '密钥传输',
  payloadCipher: '载荷算法', mode: '分组模式', signature: '签名算法',
  ciphertextEncoding: '密文编码', keyReferences: '密钥引用', purpose: '用途',
  reference: '配置引用', sessionKey: '会话密钥', perMessage: '每报文生成',
  lengthBytes: '长度（字节）', communicationId: '通讯 ID', messageFormat: '报文格式',
  characterEncoding: '字符编码', routingStrategy: '路由策略', http: 'HTTP 配置',
  socket: 'Socket 配置', method: '请求方法', endpointPath: '端点路径',
  contentType: '内容类型', framing: '分帧方式', lengthHeaderBytes: '长度头字节数',
  delimiter: '分隔符', fixedLengthBytes: '固定报文字节数',
  transactionCodeField: '交易码字段',
}

const PROPERTY_VALUE_LABELS: Record<string, Record<string, string>> = {
  identifierSource: {
    TRANSACTION_CODE: '银行交易码',
    HTTP_ROUTE: 'HTTP 路径（推断）',
    SECTION: '章节号（推断）',
  },
}

const ARRAY_ITEM_LABELS: Record<string, string> = {
  transactions: '交易',
  fieldTables: '字段表',
  requestFields: '请求字段',
  responseFields: '应答字段',
  codeTables: '码表',
  values: '码值',
  policies: '交易策略',
  keyReferences: '密钥引用',
  communications: '通讯配置',
  transactionCodes: '交易码',
  enumValues: '枚举值',
}

const ENUM_OPTIONS: Record<string, string[]> = {
  entryType: ['HTTP', 'SOCKET'],
  targetType: ['STRING', 'INTEGER', 'LONG', 'DECIMAL', 'BOOLEAN', 'DATE', 'DATETIME', 'OBJECT', 'ARRAY', 'BINARY'],
  itemType: ['STRING', 'INTEGER', 'LONG', 'DECIMAL', 'BOOLEAN', 'OBJECT'],
  codeSetRole: ['SOURCE', 'TARGET'], scope: ['GLOBAL', 'TRANSACTION'],
  referenceType: ['CONFIG_ITEM', 'ENVIRONMENT_VARIABLE', 'SECRET_ALIAS', 'DEPLOYMENT_PLACEHOLDER'],
  schemeId: ['NONE', 'ENVELOPE_SM2_SM4', 'STATIC_SM4_ECB'],
  keyTransport: ['NONE', 'SM2'], payloadCipher: ['NONE', 'SM4'],
  mode: ['NONE', 'ECB', 'CBC', 'GCM'], signature: ['NONE', 'SM2', 'SM3_WITH_SM2'],
  ciphertextEncoding: ['NONE', 'BASE64', 'HEX'],
  purpose: ['PEER_PUBLIC_KEY', 'SELF_PRIVATE_KEY', 'STATIC_SYMMETRIC_KEY'],
  messageFormat: ['JSON', 'XML'], characterEncoding: ['UTF-8', 'GBK'],
  routingStrategy: ['METHOD_LEVEL', 'TRANSACTION_CODE', 'DIRECT_MANAGER'],
  identifierSource: ['TRANSACTION_CODE', 'HTTP_ROUTE', 'SECTION', 'SECTION_HEADING'],
  method: ['POST'], contentType: ['application/json', 'application/xml', 'text/xml', 'text/plain'],
  framing: ['LENGTH_PREFIXED', 'DELIMITER_TERMINATED', 'FIXED_LENGTH'],
}

const NUMBER_KEYS = new Set(['length', 'precision', 'scale', 'lengthBytes', 'lengthHeaderBytes', 'fixedLengthBytes'])
const OPTIONAL_KEYS = new Set([
  'note', 'codeDimension', 'formatHint', 'length', 'precision', 'scale', 'itemType',
  'identifierSource', 'sessionKey', 'http', 'socket', 'lengthHeaderBytes', 'delimiter', 'fixedLengthBytes',
  'enumValues', 'requiredWhen',
])

function optionalFields(value: JsonObject, propertyKey: string): Array<[string, JsonValue]> {
  const candidates: Array<[string, JsonValue]> = []
  const add = (key: string, initial: JsonValue) => {
    if (!(key in value)) candidates.push([key, initial])
  }

  if (propertyKey === 'requestFields' || propertyKey === 'responseFields') {
    add('note', '')
    add('codeDimension', '')
    add('formatHint', '')
    add('requiredWhen', '')
    add('enumValues', [])
  } else if (propertyKey === 'type') {
    add('length', 1)
    add('precision', 1)
    add('scale', 0)
    if (value.targetType === 'ARRAY') add('itemType', 'STRING')
  } else if (propertyKey === 'policies' && value.schemeId === 'ENVELOPE_SM2_SM4') {
    add('sessionKey', { perMessage: true, lengthBytes: 16 })
  } else if (propertyKey === 'communications') {
    if (value.entryType === 'HTTP') add('http', { method: 'POST', endpointPath: '/', contentType: 'application/json' })
    if (value.entryType === 'SOCKET') add('socket', { framing: 'LENGTH_PREFIXED', lengthHeaderBytes: 4, transactionCodeField: 'transactionCode' })
  } else if (propertyKey === 'socket') {
    if (value.framing === 'LENGTH_PREFIXED') add('lengthHeaderBytes', 4)
    if (value.framing === 'DELIMITER_TERMINATED') add('delimiter', '\\n')
    if (value.framing === 'FIXED_LENGTH') add('fixedLengthBytes', 1)
  }

  return candidates
}

function newArrayItem(key: string): JsonValue {
  const templates: Record<string, JsonValue> = {
    transactions: { transactionCode: '', transactionName: '', entryType: 'HTTP' },
    fieldTables: { transactionCode: '', requestFields: [], responseFields: [] },
    requestFields: { name: '', description: '', type: { documentType: '', targetType: 'STRING' }, required: false },
    responseFields: { name: '', description: '', type: { documentType: '', targetType: 'STRING' }, required: false },
    codeTables: { codeSetId: '', dimensionName: '', dimensionDescription: '', codeSetRole: 'SOURCE', scope: 'GLOBAL', transactionCodes: [], values: [] },
    values: { code: '', meaning: '' },
    policies: { transactionCode: '', schemeId: 'NONE', enabledReference: { referenceType: 'DEPLOYMENT_PLACEHOLDER', referenceName: 'TBD_POLICY_SWITCH' }, algorithms: { keyTransport: 'NONE', payloadCipher: 'NONE', mode: 'NONE', signature: 'NONE' }, ciphertextEncoding: 'NONE', keyReferences: [] },
    keyReferences: { purpose: 'STATIC_SYMMETRIC_KEY', reference: { referenceType: 'DEPLOYMENT_PLACEHOLDER', referenceName: 'TBD_KEY_REFERENCE' } },
    communications: { communicationId: '', transactionCodes: [], entryType: 'HTTP', messageFormat: 'JSON', characterEncoding: 'UTF-8', routingStrategy: 'METHOD_LEVEL', http: { method: 'POST', endpointPath: '/', contentType: 'application/json' } },
    transactionCodes: '',
  }
  return cloneJson(templates[key] ?? '')
}

function confirmationGroup(item: PendingItem): string {
  const taskGroup = (typeof item.taskId === 'string' ? item.taskId : '').split(':')[0] || ''
  if (taskGroup === 'crossGroupValidation') return ''
  if (GROUP_LABELS[taskGroup]) return taskGroup
  const evidence = `${item.path || ''} ${item.reason || ''}`
  const firstReferencedGroup = Object.keys(GROUP_LABELS)
    .map((group) => ({ group, index: evidence.indexOf(group) }))
    .filter(({ index }) => index >= 0)
    .sort((left, right) => left.index - right.index)[0]?.group
  return firstReferencedGroup || ''
}

function normalizeJsonPath(path: string, group: string): string {
  const normalized = path
    .replace(/^\$\.?/, '')
    .replace(/\[['"]?([^\]'"\s]+)['"]?\]/g, '.$1')
    .replace(/\[(\d+)\]/g, '.$1')
    .replace(/^\./, '')
  if (!normalized) return group
  return normalized.startsWith(group) ? normalized : `${group}.${normalized}`
}

function confirmationTargetPath(item: PendingItem, partialIr: Record<string, unknown>): string {
  const group = confirmationGroup(item)
  const itemPath = normalizeJsonPath(item.path || '', group)
  const taskKey = typeof item.taskId === 'string' ? item.taskId.split(':')[1] : undefined
  const values = partialIr[group]
  const itemIndex = taskKey && Array.isArray(values)
    ? values.findIndex((value) => value && typeof value === 'object' && 'transactionCode' in value && value.transactionCode === taskKey)
    : -1

  if (itemPath !== group) {
    if (itemIndex >= 0 && taskKey) {
      const taskPath = `${group}.${taskKey}`
      if (itemPath === taskPath || itemPath.startsWith(`${taskPath}.`)) {
        return itemPath.replace(taskPath, `${group}.${itemIndex}`)
      }
    }
    if (taskKey && itemIndex < 0) return group
    return itemPath
  }

  const reasonPath = (typeof item.reason === 'string' ? item.reason : '').match(/\$(?:\.[A-Za-z_][\w-]*)?(?:\[\d+\]|\.[A-Za-z_][\w-]*)+/)?.[0]
  if (reasonPath) {
    const normalizedReasonPath = normalizeJsonPath(reasonPath, group)
    if (normalizedReasonPath !== group) return normalizedReasonPath
  }

  if (itemIndex >= 0) return `${group}.${itemIndex}`
  return group
}

const AGENT_STEPS = [
  ['任务设置', '选择生成方式'],
  ['工程准备', '理解骨架位置'],
  ['接口文档', '上传并提取 IR'],
  ['提取校对', '可选核实五类信息'],
  ['生成验证', '预览并下载工程'],
]

const DISTILLER_STEPS = [
  ['上传工程', '选择源码 ZIP'],
  ['结构分析', '依赖与职责核验'],
  ['查看结果', '下载骨架模板'],
]

const DOCUMENT_TRACE = [
  ['接收并校验接口文档', '检查文件格式、可读取性和解析范围，先建立本次提取任务的文档边界。'],
  ['解析段落、表格与报文证据', '区分说明文字、字段表和请求应答样例，并保留可回看的原文位置。'],
  ['识别交易清单与交易名称', '从章节标题、交易码和业务名称之间的对应关系中整理候选交易。'],
  ['按交易整理请求与应答字段', '结合字段方向、层级和样例取值，建立每笔交易的请求与应答结构。'],
  ['识别码值表与引用关系', '寻找枚举定义及字段引用，检查码值名称、取值和适用范围是否能够对应。'],
  ['核对加解密与密钥引用', '区分算法、模式、开关、密钥用途和运行时引用，标记原文未明确的配置。'],
  ['判断通讯入口与路由方式', '综合 HTTP、Socket、路径、交易码和报文边界描述，形成通讯配置候选。'],
  ['执行跨组与协议一致性检查', '比较交易、字段、码值、加解密和通讯之间的引用，只保留需要处理的明显冲突。'],
  ['整理人工核验清单', '把无法仅凭原文确定的选择放回对应模块，准备逐项展示含义、影响和原文依据。'],
] as const

const GENERATION_TRACE = [
  ['锁定已确认的 IR 快照', '生成阶段会先固定交易、字段、码值、加解密和通讯配置，避免后续产物使用不同版本的输入。'],
  ['组织工程生成计划', '按任务模式整理模块、包路径和文件变更范围，为默认骨架或已有工程准备写入位置。'],
  ['生成交易与字段模型', '把交易清单和请求应答字段转换为 Java 类型，同时保留必填、长度和层级等结构约束。'],
  ['生成码值与协议适配', '组织枚举映射、报文解析和路由代码，并将 HTTP 或 Socket 入口放到对应的工程层。'],
  ['落地加解密与部署引用', '写入已确认的算法、模式和密钥引用；仅保留配置名或占位引用，不写入真实密钥值。'],
  ['执行工程结构与编译验证', '生成流程会检查必要文件、引用关系和 Java 编译结果，具体通过项以最终验证报告为准。'],
  ['核对 IR 落地与文件变更', '比较已确认 IR 与工程产物，整理新增、修改和保留文件的结果清单。'],
  ['整理预览与下载产物', '汇总验证项、代码预览和报告下载信息，最终状态以后端返回的验证结果为准。'],
] as const

const PROJECT_ANALYSIS_TRACE = [
  { at: 0.00, stage: 'scope', title: '界定工程分析范围', detail: '扫描目录、构建文件和源码根，区分业务源码、配置资源与不参与判断的生成产物。' },
  { at: 0.08, stage: 'source-index', title: '建立源码结构索引', detail: '读取包名、类型、方法、注解和继承关系，形成可回溯到具体文件的结构视图。' },
  { at: 0.18, stage: 'file-dependencies', title: '梳理文件级依赖方向', detail: '汇总导入、配置引用和跨模块关系，观察模块之间谁依赖谁以及边界是否清晰。' },
  { at: 0.30, stage: 'call-graph', title: '下钻类与方法协作链路', detail: '追踪关键调用，寻找从入口接收、协议转换、业务编排到外部访问的主要路径。' },
  { at: 0.44, stage: 'responsibility', title: '归纳类的职责候选', detail: '结合命名、注解、实现接口、被调用方式和依赖对象，为每个生产类形成职责判断。' },
  { at: 0.58, stage: 'layering', title: '比较七层位置候选', detail: '把职责判断放入目标分层框架中比较；证据不足或多层皆可解释时保留为待核对。' },
  { at: 0.72, stage: 'cross-check', title: '交叉核验 AI 判断与规则证据', detail: '用包路径、类型后缀和依赖方向复核职责结论，定位证据冲突与低置信度分类。' },
  { at: 0.84, stage: 'architecture', title: '评估骨架结构的适用程度', detail: '汇总各层覆盖、跨层依赖和无法判断项，形成适用、部分适用或不适用的整体结论。' },
  { at: 0.94, stage: 'deliverables', title: '组织结果与可下载产物', detail: '整理逐类理由、核验结果和骨架模板，并检查报告与下载文件之间的一致性。' },
] as const

const DOCUMENT_TRACE_MIN_MS = 6500
const GENERATION_TRACE_MIN_MS = 5000

function delay(milliseconds: number) {
  return new Promise<void>((resolve) => window.setTimeout(resolve, milliseconds))
}

async function runAnalysisJob<T>(path: string, body: FormData, onUpdate: (job: AnalysisJob<T>) => void): Promise<T> {
  let job = await api<AnalysisJob<T>>(path, { method: 'POST', body })
  onUpdate(job)
  while (job.status === 'running') {
    await delay(Math.min(2000, Math.max(500, job.pollAfterMs || 1000)))
    job = await api<AnalysisJob<T>>(`/api/analysis-jobs/${job.jobId}`)
    onUpdate(job)
  }
  if (job.status === 'error' || !job.result) throw new Error(job.error || job.message || '分析作业未返回结果。')
  return job.result
}

function useTimedTrace(
  active: boolean,
  trace: readonly (readonly [string, string])[],
  minimumMs: number,
  stagePrefix: string,
) {
  const [events, setEvents] = useState<AnalysisEvent[]>([])

  useEffect(() => {
    if (!active) {
      setEvents([])
      return
    }
    const startedAt = performance.now()
    const update = () => {
      const elapsed = performance.now() - startedAt
      const progress = minimumMs > 0 ? elapsed / minimumMs : 1
      const visibleCount = Math.min(
        trace.length,
        Math.max(1, Math.floor(progress * trace.length) + 1),
      )
      setEvents(trace.slice(0, visibleCount).map(([message, detail], index) => ({
        seq: index + 1,
        stage: `${stagePrefix}-${index + 1}`,
        progress: Math.min(0.96, (index + 1) / trace.length),
        message,
        detail,
        status: index < visibleCount - 1 ? 'complete' : 'active',
      })))
    }
    update()
    const updateInterval = Math.min(350, Math.max(25, Math.floor(minimumMs / Math.max(1, trace.length * 2))))
    const timer = window.setInterval(update, updateInterval)
    return () => window.clearInterval(timer)
  }, [active, minimumMs, stagePrefix, trace])

  return events
}

function useDocumentTrace(active: boolean) {
  return useTimedTrace(active, DOCUMENT_TRACE, DOCUMENT_TRACE_MIN_MS, 'document')
}

function useGenerationTrace(active: boolean, minimumMs: number) {
  return useTimedTrace(active, GENERATION_TRACE, minimumMs, 'generation')
}

function App() {
  const [tab, setTab] = useState<TopTab>('agent')
  const [auth, setAuth] = useState<AuthStatus | null>(null)
  const [health, setHealth] = useState<Health | null>(null)
  const [bootError, setBootError] = useState('')

  const loadHealth = useCallback(async () => {
    setBootError('')
    try {
      setHealth(await api<Health>('/api/health'))
    } catch (error) {
      setBootError((error as Error).message)
    }
  }, [])

  useEffect(() => {
    api<AuthStatus>('/api/auth/status')
      .then((status) => {
        setAuth(status)
        if (status.authenticated) void loadHealth()
      })
      .catch((error: Error) => setBootError(error.message))
  }, [loadHealth])

  useEffect(() => {
    const requireLogin = () => {
      setAuth((current) => ({ required: current?.required ?? true, authenticated: false }))
      setHealth(null)
      setBootError('')
    }
    window.addEventListener('agentbridge:unauthorized', requireLogin)
    return () => window.removeEventListener('agentbridge:unauthorized', requireLogin)
  }, [])

  const completeLogin = async (status: AuthStatus) => {
    setAuth(status)
    await loadHealth()
  }

  const logout = async () => {
    try {
      const status = await api<AuthStatus>('/api/auth/logout', { method: 'POST' })
      setAuth(status)
      setHealth(null)
      setBootError('')
    } catch (error) {
      setBootError((error as Error).message)
    }
  }

  if (!auth?.authenticated) {
    return (
      <LoginScreen
        loading={!auth && !bootError}
        bootError={bootError}
        onAuthenticated={completeLogin}
      />
    )
  }

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">跳到主要内容</a>
      <header className="brand-bar">
        <div className="brand-lockup">
          <img src="/brand-assets/logo.png" alt="浙商银行" className="brand-logo" />
          <span className="brand-rule" aria-hidden="true" />
          <div className="product-name">
            <span>AGENT BRIDGE</span>
            <strong>接口智能适配生成器</strong>
          </div>
        </div>
        <div className="session-controls">
          <div className="environment-label">
            <span className="status-dot" aria-hidden="true" />
            安全会话
          </div>
          {auth.required ? (
            <button className="logout-button" type="button" onClick={logout} title="退出系统">
              <SignOut size={18} />
              <span>退出</span>
            </button>
          ) : null}
        </div>
      </header>

      <nav className="product-tabs" aria-label="生成器模块">
        <button className={tab === 'agent' ? 'active' : ''} onClick={() => setTab('agent')}>
          接口智能适配 Agent
        </button>
        <button className={tab === 'distiller' ? 'active' : ''} onClick={() => setTab('distiller')}>
          项目骨架蒸馏
        </button>
      </nav>

      <main id="main-content">
        {bootError ? <ErrorBanner message={bootError} /> : null}
        {!health && !bootError ? <PageSkeleton /> : null}
        {health && tab === 'agent' ? <AgentWorkspace health={health} /> : null}
        {health && tab === 'distiller' ? <DistillerWorkspace /> : null}
      </main>
    </div>
  )
}

function LoginScreen({
  loading,
  bootError,
  onAuthenticated,
}: {
  loading: boolean
  bootError: string
  onAuthenticated: (status: AuthStatus) => Promise<void>
}) {
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!password || submitting) return
    setSubmitting(true)
    setError('')
    try {
      const status = await api<AuthStatus>('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password }),
      })
      setPassword('')
      await onAuthenticated(status)
    } catch (requestError) {
      setError((requestError as Error).message)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <main className="login-screen">
      <section className="login-layout" aria-labelledby="login-title">
        <div className="login-brand">
          <img src="/brand-assets/logo.png" alt="浙商银行" className="login-logo" />
          <div>
            <span>AGENT BRIDGE</span>
            <strong>接口智能适配生成器</strong>
          </div>
        </div>
        <form className="login-form" onSubmit={submit}>
          <div className="login-heading">
            <LockKey size={28} weight="duotone" aria-hidden="true" />
            <div>
              <h1 id="login-title">进入工作台</h1>
              <p>请输入访问密码以继续。</p>
            </div>
          </div>
          <label htmlFor="access-password">访问密码</label>
          <div className="password-field">
            <input
              id="access-password"
              type={showPassword ? 'text' : 'password'}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              disabled={loading || submitting}
              aria-describedby={error || bootError ? 'login-error' : undefined}
              aria-invalid={Boolean(error)}
              autoFocus
            />
            <button
              type="button"
              onClick={() => setShowPassword((current) => !current)}
              aria-label={showPassword ? '隐藏密码' : '显示密码'}
              title={showPassword ? '隐藏密码' : '显示密码'}
            >
              {showPassword ? <EyeSlash size={19} /> : <Eye size={19} />}
            </button>
          </div>
          {error || bootError ? <p id="login-error" className="login-error" role="alert">{error || bootError}</p> : null}
          <button className="primary-button login-submit" type="submit" disabled={!password || loading || submitting}>
            {loading || submitting ? <SpinnerGap className="spin" size={18} /> : <LockKey size={18} />}
            {loading ? '正在连接' : submitting ? '正在验证' : '进入系统'}
          </button>
        </form>
      </section>
    </main>
  )
}

export function AgentWorkspace({
  health,
  analysisDelayMs = DOCUMENT_TRACE_MIN_MS,
  generationDelayMs = GENERATION_TRACE_MIN_MS,
}: {
  health: Health
  analysisDelayMs?: number
  generationDelayMs?: number
}) {
  const [mode, setMode] = useState<TaskMode>('default')
  const [setupStep, setSetupStep] = useState<SetupStep>('task')
  const [viewStep, setViewStep] = useState<AgentViewStep>(1)
  const viewStepRef = useRef<AgentViewStep>(1)
  const [phase, setPhase] = useState<Phase>('idle')
  const [document, setDocument] = useState<File | null>(null)
  const [integrationArchive, setIntegrationArchive] = useState<File | null>(null)
  const [integration, setIntegration] = useState<IntegrationResult | null>(null)
  const [integrationBusy, setIntegrationBusy] = useState(false)
  const [integrationAnalysisJob, setIntegrationAnalysisJob] = useState<AnalysisJob<IntegrationResult> | null>(null)
  const integrationRequestEpochRef = useRef(0)
  const [session, setSession] = useState<AgentSession | null>(null)
  const sessionRef = useRef<AgentSession | null>(null)
  const [result, setResult] = useState<WorkflowResult | null>(null)
  const [error, setError] = useState('')
  const requestEpochRef = useRef(0)
  const documentTrace = useDocumentTrace(phase === 'extracting')
  const generationTrace = useGenerationTrace(phase === 'running', generationDelayMs)

  const navigateTo = useCallback((step: AgentViewStep) => {
    viewStepRef.current = step
    setViewStep(step)
  }, [])

  const updateSession = useCallback((next: AgentSession | null) => {
    sessionRef.current = next
    setSession(next)
  }, [])

  const abandonSession = useCallback(() => {
    const sessionId = sessionRef.current?.sessionId
    sessionRef.current = null
    if (sessionId) releaseAgentSession(sessionId)
  }, [])

  useEffect(() => () => {
    requestEpochRef.current += 1
    const sessionId = sessionRef.current?.sessionId
    sessionRef.current = null
    if (sessionId) releaseAgentSession(sessionId)
  }, [])

  const changeDocument = useCallback((next: File | null) => {
    requestEpochRef.current += 1
    abandonSession()
    setDocument(next)
    updateSession(null)
    setResult(null)
    setError('')
    setPhase('idle')
    setSetupStep('document')
    navigateTo(3)
  }, [abandonSession, navigateTo, updateSession])

  const changeIntegrationArchive = useCallback((next: File | null) => {
    integrationRequestEpochRef.current += 1
    requestEpochRef.current += 1
    abandonSession()
    setIntegrationArchive(next)
    setIntegration(null)
    setIntegrationBusy(false)
    setIntegrationAnalysisJob(null)
    setDocument(null)
    updateSession(null)
    setResult(null)
    setError('')
    setPhase('integration')
  }, [abandonSession, updateSession])

  const changeIntegration = useCallback((next: IntegrationResult | null) => {
    requestEpochRef.current += 1
    abandonSession()
    setIntegration(next)
    setDocument(null)
    updateSession(null)
    setResult(null)
    setError('')
    setPhase('integration')
  }, [abandonSession, updateSession])

  const resetRun = useCallback(() => {
    requestEpochRef.current += 1
    abandonSession()
    setDocument(null)
    updateSession(null)
    setResult(null)
    setError('')
    setSetupStep('task')
    navigateTo(1)
    setPhase(mode === 'extend' ? 'integration' : 'idle')
  }, [abandonSession, mode, navigateTo, updateSession])

  const switchMode = (next: TaskMode) => {
    requestEpochRef.current += 1
    integrationRequestEpochRef.current += 1
    abandonSession()
    setMode(next)
    setIntegration(null)
    setIntegrationBusy(false)
    setIntegrationAnalysisJob(null)
    setIntegrationArchive(null)
    setDocument(null)
    updateSession(null)
    setResult(null)
    setError('')
    setSetupStep('task')
    navigateTo(1)
    setPhase(next === 'extend' ? 'integration' : 'idle')
  }

  const startExtraction = async () => {
    if (!document || phase === 'extracting' || phase === 'running') return
    if (mode === 'extend' && !integration?.confirmed) {
      setError('请先完成已有工程分析并保存生成位置。')
      setSetupStep('integration')
      setPhase('integration')
      navigateTo(2)
      return
    }
    const requestEpoch = ++requestEpochRef.current
    abandonSession()
    setError('')
    setResult(null)
    updateSession(null)
    setPhase('extracting')
    navigateTo(3)
    try {
      const taskMode = mode === 'extend' ? health.extendTaskMode : health.defaultTaskMode
      const [response] = await Promise.all([
        api<AgentSession>('/api/agent/start', {
          method: 'POST',
          body: uploadForm(document, 'document', {
            task_mode: taskMode,
            integration_context_id: integration?.contextId || '',
          }),
        }),
        delay(analysisDelayMs),
      ])
      if (requestEpoch !== requestEpochRef.current) {
        releaseAgentSession(response.sessionId)
        return
      }
      updateSession(response)
      const confirmed = response.stage === 'confirmation'
      setPhase(confirmed ? 'confirmation' : 'error')
      if (confirmed && viewStepRef.current === 3) navigateTo(4)
    } catch (requestError) {
      if (requestEpoch !== requestEpochRef.current) return
      setError((requestError as Error).message)
      setPhase('error')
    }
  }

  const continueWorkflow = async () => {
    if (!session || phase === 'running') return
    const requestEpoch = ++requestEpochRef.current
    setError('')
    setPhase('running')
    navigateTo(5)
    try {
      const [response] = await Promise.all([
        api<WorkflowResult>(`/api/agent/${session.sessionId}/continue`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ partialIr: session.partialIr }),
        }),
        delay(generationDelayMs),
      ])
      if (requestEpoch !== requestEpochRef.current) return
      setResult(response)
      setPhase('complete')
      if (viewStepRef.current === 5) navigateTo(5)
    } catch (requestError) {
      if (requestEpoch !== requestEpochRef.current) return
      setError((requestError as Error).message)
      setPhase('confirmation')
      if (viewStepRef.current === 5) navigateTo(4)
    }
  }

  const activeStep = viewStep
  const completedThrough = phase === 'complete'
    ? 5
    : phase === 'running'
      ? 4
      : phase === 'confirmation'
        ? 3
        : setupStep === 'document'
          ? 2
          : setupStep === 'integration'
            ? 1
            : 0
  const stepError = phase === 'error' ? (session ? 4 : document ? 3 : activeStep) : 0

  const openSetupStep = (step: SetupStep) => {
    if (step === 'integration' && mode !== 'extend') return
    setSetupStep(step)
    navigateTo(step === 'task' ? 1 : step === 'integration' ? 2 : 3)
    if (phase === 'idle' || phase === 'integration' || phase === 'error') {
      setPhase(step === 'integration' ? 'integration' : 'idle')
    }
    setError('')
  }

  const goFromTask = () => {
    const next = mode === 'extend' ? 'integration' : 'document'
    setSetupStep(next)
    navigateTo(next === 'integration' ? 2 : 3)
    if (phase === 'idle' || phase === 'integration' || phase === 'error') {
      setPhase(next === 'integration' ? 'integration' : 'idle')
    }
  }

  const backFromConfirmation = () => {
    setSetupStep('document')
    navigateTo(3)
  }

  const backFromGeneration = () => {
    if (session) navigateTo(4)
    else {
      setSetupStep('document')
      navigateTo(3)
    }
  }

  return (
    <section className={`workspace flow-workspace ${activeStep === 4 ? 'confirmation-workspace' : ''}`} aria-labelledby="agent-title">
      <div className="workspace-heading">
        <div>
          <span className="section-kicker">Generator</span>
          <h1 id="agent-title">生成接口适配工程</h1>
          <p>从接口规范提取 IR，可选校对后直接生成并验证 Java 工程。</p>
        </div>
        {phase !== 'idle' && phase !== 'integration' ? (
          <button className="icon-command" onClick={resetRun} title="重新开始" aria-label="重新开始">
            <ArrowClockwise size={19} />
          </button>
        ) : null}
      </div>

      <WorkflowSteps
        steps={AGENT_STEPS}
        active={activeStep}
        completedThrough={completedThrough}
        errorStep={stepError}
        onStep={(step) => {
          if (step === 1) openSetupStep('task')
          if (step === 2) openSetupStep('integration')
          if (step === 3) openSetupStep('document')
          if (step === 4 && session) navigateTo(4)
          if (step === 5 && (phase === 'running' || result)) navigateTo(5)
        }}
        isStepAvailable={(step) => (
          step === 1
          || (step === 3 && (mode === 'default' || Boolean(integration?.confirmed) || Boolean(session)))
          || (step === 2 && mode === 'extend')
          || (step === 4 && Boolean(session))
          || (step === 5 && (phase === 'running' || Boolean(result)))
        )}
        skippedSteps={mode === 'default' ? [2] : []}
      />

      <div className="flow-stage" data-step={activeStep}>
        {activeStep === 1 ? (
          <section className="step-panel" aria-labelledby="task-mode-title">
            <StepPanelHeading number="01" title="选择任务" description="生成新工程，或在已有 Java 工程副本中新增接口。" />
            <div className="step-panel-body">
              <div className="segmented" aria-label="任务模式">
                <button className={mode === 'default' ? 'selected' : ''} onClick={() => switchMode('default')}>
                  <FileCode size={19} />
                  <span><strong>默认骨架</strong><small>生成新的适配工程</small></span>
                </button>
                <button className={mode === 'extend' ? 'selected' : ''} onClick={() => switchMode('extend')}>
                  <FolderOpen size={19} />
                  <span><strong>已有工程</strong><small>在工程副本中新增接口</small></span>
                </button>
              </div>
              {error ? <ErrorBanner message={error} onClose={() => setError('')} /> : null}
            </div>
            <StepFooter note={mode === 'extend' ? '下一步先理解已有 Java 工程。' : '下一步直接上传接口规范。'} onNext={goFromTask} nextLabel="下一步" />
          </section>
        ) : null}

        {activeStep === 2 && mode === 'extend' ? (
          <IntegrationSetup
            file={integrationArchive}
            setFile={changeIntegrationArchive}
            value={integration}
            setValue={changeIntegration}
            setError={setError}
            error={error}
            placementHeaders={health.placementHeaders}
            busy={integrationBusy}
            setBusy={setIntegrationBusy}
            analysisJob={integrationAnalysisJob}
            setAnalysisJob={setIntegrationAnalysisJob}
            beginRequest={() => ++integrationRequestEpochRef.current}
            isRequestCurrent={(epoch) => epoch === integrationRequestEpochRef.current}
            onBack={() => openSetupStep('task')}
            onNext={() => openSetupStep('document')}
          />
        ) : null}

        {activeStep === 3 ? (
          <section className="step-panel" aria-labelledby="document-title">
            <StepPanelHeading number="03" title="上传接口文档" description="支持 DOCX、DOC、PDF、Markdown 与纯文本规范。" onBack={() => openSetupStep(mode === 'extend' ? 'integration' : 'task')} />
            <div className="step-panel-body">
              <Dropzone
                accept=".docx,.doc,.pdf,.md,.markdown,.txt,application/vnd.openxmlformats-officedocument.wordprocessingml.document,application/msword,application/pdf,text/markdown,text/plain"
                file={document}
                onFile={changeDocument}
                disabled={phase === 'extracting' || phase === 'running'}
                label="接口规范"
                hint="DOCX / DOC / PDF / MD / TXT"
              />
              {error ? <ErrorBanner message={error} onClose={() => setError('')} /> : null}
              {phase === 'extracting' ? <ProcessWaterfall events={documentTrace} status="running" /> : null}
              {phase === 'error' ? <WorkflowLoading phase="extracting" error /> : null}
              {phase === 'error' && session ? <ExtractionFailureDetails session={session} /> : null}
            </div>
            <StepFooter
              note={mode === 'extend' ? '工程位置已在上一步自动保存。' : document ? `已选择 ${document.name}` : '上传后开始提取 IR。'}
              onNext={startExtraction}
              nextLabel={phase === 'extracting' ? '正在提取' : phase === 'error' ? '重新分析' : '开始分析'}
              nextDisabled={!document || phase === 'extracting' || phase === 'running'}
              loading={phase === 'extracting'}
            />
          </section>
        ) : null}

        {activeStep === 4 && session ? (
          <ConfirmationWorkbench
            session={session}
            setSession={updateSession}
            onContinue={continueWorkflow}
            workflowError={error}
            clearWorkflowError={() => setError('')}
            onBack={backFromConfirmation}
            readOnly={phase === 'running' || phase === 'complete'}
            onShowResult={result ? () => navigateTo(5) : undefined}
          />
        ) : null}

        {activeStep === 5 && phase === 'running' ? <WorkflowLoading phase="running" events={generationTrace} onBack={backFromGeneration} /> : null}
        {activeStep === 5 && error ? <ErrorBanner message={error} onClose={() => setError('')} /> : null}
        {activeStep === 5 && result && phase === 'complete' ? <WorkflowResults result={result} onReset={resetRun} onBack={backFromGeneration} /> : null}
      </div>
    </section>
  )
}

function IntegrationSetup({ file, setFile, value, setValue, setError, error, placementHeaders, busy, setBusy, analysisJob, setAnalysisJob, beginRequest, isRequestCurrent, onBack, onNext }: {
  file: File | null
  setFile: (file: File | null) => void
  value: IntegrationResult | null
  setValue: (value: IntegrationResult | null) => void
  setError: (value: string) => void
  error: string
  placementHeaders: string[]
  busy: boolean
  setBusy: (value: boolean) => void
  analysisJob: AnalysisJob<IntegrationResult> | null
  setAnalysisJob: (value: AnalysisJob<IntegrationResult> | null) => void
  beginRequest: () => number
  isRequestCurrent: (epoch: number) => boolean
  onBack: () => void
  onNext: () => void
}) {
  const analyze = async () => {
    if (!file || busy) return
    const requestEpoch = beginRequest()
    setBusy(true)
    setError('')
    setAnalysisJob(null)
    try {
      const response = await runAnalysisJob<IntegrationResult>('/api/integration/jobs', uploadForm(file, 'archive'), (job) => {
        if (isRequestCurrent(requestEpoch)) setAnalysisJob(job)
      })
      if (!isRequestCurrent(requestEpoch)) return
      setValue(response)
    } catch (requestError) {
      if (!isRequestCurrent(requestEpoch)) return
      setError((requestError as Error).message)
    } finally {
      if (isRequestCurrent(requestEpoch)) setBusy(false)
    }
  }

  const confirm = async (): Promise<boolean> => {
    if (!value || busy) return false
    const requestEpoch = beginRequest()
    setBusy(true)
    setError('')
    try {
      const response = await api<{ contextId: string; status: string; confirmed: boolean }>(`/api/integration/${value.contextId}/confirm`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rows: value.rows }),
      })
      if (!isRequestCurrent(requestEpoch)) return false
      setValue({ ...value, ...response })
      return true
    } catch (requestError) {
      if (!isRequestCurrent(requestEpoch)) return false
      setError((requestError as Error).message)
      return false
    } finally {
      if (isRequestCurrent(requestEpoch)) setBusy(false)
    }
  }

  const updateCell = (row: number, column: number, text: string) => {
    if (!value) return
    const rows = value.rows.map((item, index) => index === row ? item.map((cell, cellIndex) => cellIndex === column ? text : cell) : item)
    setValue({ ...value, rows, confirmed: false })
  }

  return (
    <section className="step-panel integration-panel" aria-labelledby="integration-title">
      <StepPanelHeading number="02" title="理解已有工程" description="分析七层骨架并给出本次生成位置，原始 ZIP 不会被修改。" onBack={onBack} />
      <div className="step-panel-body">
        <Dropzone accept=".zip" file={file} onFile={(next) => { setFile(next); setValue(null) }} disabled={busy} label="Java 工程" hint="ZIP" />
        {error ? <ErrorBanner message={error} onClose={() => setError('')} /> : null}
        <div className="section-action">
          <span className="action-note">{value?.confirmed ? '生成位置已保存。' : file ? `已选择 ${file.name}` : '上传 Java 项目源码压缩包。'}</span>
          <button className="secondary-button" onClick={analyze} disabled={!file || busy}>
            {busy && !value ? <SpinnerGap className="spin" size={18} /> : <Code size={18} />}
            理解工程骨架
          </button>
        </div>
        {busy && analysisJob ? <ProcessWaterfall job={analysisJob} /> : null}
        {value ? (
          <div className="integration-result">
            <StatusLine type={value.confirmed ? 'success' : 'info'}>{stripMarkdown(value.status)}</StatusLine>
            {value.interpretation ? <details><summary>查看 AI 骨架解读</summary><div className="prose-block">{value.interpretation}</div></details> : null}
            <DataTable headers={placementHeaders} rows={value.rows} editable onChange={updateCell} />
            <div className="section-action">
              {value.templateDownload ? <a className="text-action" href={value.templateDownload}><DownloadSimple size={17} />候选骨架模板</a> : <span />}
              <button className="secondary-button" onClick={() => { void confirm() }} disabled={busy || value.confirmed}>
                <Check size={18} />{value.confirmed ? '已保存' : '保存当前位置'}
              </button>
            </div>
          </div>
        ) : null}
      </div>
      <StepFooter
        note={value?.confirmed ? '生成位置已保存。' : '可直接下一步，系统会自动保存当前生成位置。'}
        onNext={async () => {
          if (!value) return
          if (!value.confirmed) {
            const saved = await confirm()
            if (!saved) return
          }
          onNext()
        }}
        nextLabel="下一步"
        nextDisabled={!value || busy}
        loading={busy && Boolean(value)}
      />
    </section>
  )
}

export function ConfirmationWorkbench({ session, setSession, onContinue, workflowError, clearWorkflowError, onBack, readOnly = false, onShowResult }: {
  session: AgentSession
  setSession: (value: AgentSession) => void
  onContinue: () => void
  workflowError: string
  clearWorkflowError: () => void
  onBack?: () => void
  readOnly?: boolean
  onShowResult?: () => void
}) {
  const groups = Object.keys(GROUP_LABELS)
  const confirmationItems = Array.isArray(session.confirmationItems)
    ? session.confirmationItems.filter((item): item is ConfirmationItem => Boolean(item) && typeof item === 'object' && typeof item.group === 'string')
    : []
  const pendingConfirmations = Array.isArray(session.pendingConfirmations)
    ? session.pendingConfirmations.filter((item): item is PendingItem => Boolean(item) && typeof item === 'object')
    : []
  const consistencyFindings = Array.isArray(session.consistencyFindings)
    ? session.consistencyFindings.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object' && !Array.isArray(item))
    : []
  const partialIr = session.partialIr && typeof session.partialIr === 'object' && !Array.isArray(session.partialIr)
    ? session.partialIr
    : {}
  const initial = confirmationItems.find((item) => groups.includes(item.group))?.group
    || groups.find((group) => pendingConfirmations.some((item) => confirmationGroup(item) === group))
    || groups[0]
  const [active, setActive] = useState(initial)
  const [renderedGroup, setRenderedGroup] = useState(initial)
  const [groupValue, setGroupValue] = useState<JsonValue>(() => sessionGroupValue(session, initial))
  const [draft, setDraft] = useState(() => JSON.stringify(sessionGroupValue(session, initial), null, 2))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [groupWriteNotice, setGroupWriteNotice] = useState('')
  useEffect(() => { setGroupWriteNotice('') }, [active])
  const [expanded, setExpanded] = useState(false)
  const [attentionMessage, setAttentionMessage] = useState('')
  const [focusRequest, setFocusRequest] = useState<{ id: number; group: string; path: string; message: string } | null>(null)
  const [entryTypeChoice, setEntryTypeChoice] = useState<'HTTP' | 'SOCKET' | ''>('')
  const [entryTypePreview, setEntryTypePreview] = useState<ConfirmationPreview | null>(null)
  const [previewingEntryType, setPreviewingEntryType] = useState(false)
  const [committingEntryType, setCommittingEntryType] = useState(false)
  const [groupWriteReview, setGroupWriteReview] = useState<GroupWriteReview | null>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const highlightedRef = useRef<HTMLElement | null>(null)
  const attentionTimerRef = useRef<number | null>(null)
  const focusSequenceRef = useRef(0)
  const previewSequenceRef = useRef(0)
  const previousActiveRef = useRef(active)
  const editorRestoreRef = useRef<{
    scrollTop: number
    focusPath?: string
    anchorOffset?: number
    focusedControl?: HTMLElement | null
  } | null>(null)

  const clearAttention = useCallback(() => {
    highlightedRef.current?.classList.remove('needs-attention')
    highlightedRef.current = null
    if (attentionTimerRef.current !== null) window.clearTimeout(attentionTimerRef.current)
    attentionTimerRef.current = null
    setAttentionMessage('')
    setFocusRequest(null)
  }, [])

  const showGroupAtTop = (group: string) => {
    clearAttention()
    editorRestoreRef.current = null
    if (bodyRef.current) bodyRef.current.scrollTop = 0
    setActive(group)
  }

  useLayoutEffect(() => {
    const groupChanged = previousActiveRef.current !== active
    previousActiveRef.current = active
    if (groupChanged) {
      editorRestoreRef.current = null
      if (bodyRef.current) bodyRef.current.scrollTop = 0
    }
    const next = sessionGroupValue(session, active)
    setGroupValue(next)
    setDraft(JSON.stringify(next, null, 2))
    setGroupWriteReview(null)
    setRenderedGroup(active)
  }, [active, session])

  useEffect(() => () => {
    highlightedRef.current?.classList.remove('needs-attention')
    if (attentionTimerRef.current !== null) window.clearTimeout(attentionTimerRef.current)
  }, [])

  useEffect(() => {
    if (!expanded) return
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const exitExpanded = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setExpanded(false)
    }
    window.addEventListener('keydown', exitExpanded)
    return () => {
      document.body.style.overflow = previousOverflow
      window.removeEventListener('keydown', exitExpanded)
    }
  }, [expanded])

  useEffect(() => {
    if (!focusRequest || active !== focusRequest.group || renderedGroup !== focusRequest.group) return

    const frame = window.requestAnimationFrame(() => {
      const body = bodyRef.current
      if (!body) return

      const targets = Array.from(body.querySelectorAll<HTMLElement>('[data-json-path]'))
      let candidate = focusRequest.path
      let target: HTMLElement | undefined
      while (candidate && !target) {
        target = targets.find((element) => element.dataset.jsonPath === candidate)
        if (candidate === focusRequest.group) break
        candidate = candidate.includes('.') ? candidate.slice(0, candidate.lastIndexOf('.')) : focusRequest.group
      }
      target ||= targets.find((element) => element.dataset.jsonPath === focusRequest.group)
      if (!target) return

      highlightedRef.current?.classList.remove('needs-attention')
      target.classList.remove('needs-attention')
      void target.offsetWidth
      target.classList.add('needs-attention')
      highlightedRef.current = target
      setAttentionMessage(focusRequest.message)

      const bodyRect = body.getBoundingClientRect()
      const targetRect = target.getBoundingClientRect()
      const noticeReserve = Math.min(88, Math.max(0, bodyRect.height - targetRect.height - 16))
      const targetOffset = targetRect.height < bodyRect.height
        ? Math.max(16, (bodyRect.height - targetRect.height) / 2, noticeReserve)
        : 16
      const top = body.scrollTop + targetRect.top - bodyRect.top - targetOffset
      const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
      body.scrollTo({ top: Math.max(0, top), behavior: reduceMotion ? 'auto' : 'smooth' })
      const editable = target.matches('.form-field:not(.nested)')
        ? target.querySelector<HTMLElement>('input:not([type="hidden"]), select, textarea')
        : null
      ;(editable || target).focus({ preventScroll: true })

      if (attentionTimerRef.current !== null) window.clearTimeout(attentionTimerRef.current)
      attentionTimerRef.current = window.setTimeout(clearAttention, 5200)
    })

    return () => window.cancelAnimationFrame(frame)
  }, [active, clearAttention, focusRequest, renderedGroup])

  const focusPending = (item: PendingItem) => {
    const group = confirmationGroup(item)
    if (!GROUP_LABELS[group]) {
      setAttentionMessage('该待确认项没有可定位的 IR 模块，请刷新后重试。')
      return
    }
    const path = confirmationTargetPath(item, partialIr)
    clearAttention()
    setActive(group)
    setFocusRequest({
      id: ++focusSequenceRef.current,
      group,
      path,
      message: `请核对高亮的“${GROUP_LABELS[group]}”内容，确认写入后继续。`,
    })
  }

  const transactions = Array.isArray(partialIr.transactions)
    ? partialIr.transactions.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object' && !Array.isArray(item))
    : []
  const entryTypeItem = confirmationItems.find((item) => item.id === 'transactions.entryType')
    || confirmationItems.find((item) => item.group === 'transactions' && item.fieldKey === 'entryType')
  const fallbackAffectedLabels = transactions
    .filter((item) => !['HTTP', 'SOCKET'].includes(String(item.entryType || '').toUpperCase()))
    .map((item, index) => String(item.transactionCode || `交易 ${index + 1}`))

  useEffect(() => {
    previewSequenceRef.current += 1
    setEntryTypeChoice('')
    setEntryTypePreview(null)
    setPreviewingEntryType(false)
  }, [entryTypeItem?.id, session.sessionId])

  const syncCommittedGroup = (response: AgentSession, group: string) => {
    const next = sessionGroupValue(response, group)
    setActive(group)
    setGroupValue(next)
    setDraft(JSON.stringify(next, null, 2))
    setRenderedGroup(group)
    setGroupWriteReview(null)
    setSession(response)
  }

  const previewEntryType = async (choice: 'HTTP' | 'SOCKET') => {
    if (!entryTypeItem || committingEntryType) return
    const requestSequence = ++previewSequenceRef.current
    setEntryTypeChoice(choice)
    setEntryTypePreview(null)
    setPreviewingEntryType(true)
    setError('')
    try {
      const response = await api<ConfirmationPreview>(`/api/agent/${session.sessionId}/confirmations/transactions.entryType/preview`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ value: choice }),
      })
      if (requestSequence === previewSequenceRef.current) setEntryTypePreview(response)
    } catch (requestError) {
      if (requestSequence === previewSequenceRef.current) setError((requestError as Error).message)
    } finally {
      if (requestSequence === previewSequenceRef.current) setPreviewingEntryType(false)
    }
  }

  const commitEntryType = async () => {
    if (!entryTypeItem || !entryTypePreview || committingEntryType) return
    setCommittingEntryType(true)
    setError('')
    try {
      const response = await api<AgentSession>(`/api/agent/${session.sessionId}/confirmations/transactions.entryType/commit`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ draft: entryTypePreview.draft }),
      })
      clearAttention()
      syncCommittedGroup(response, 'transactions')
      setEntryTypeChoice('')
      setEntryTypePreview(null)
    } catch (requestError) {
      setError((requestError as Error).message)
    } finally {
      setCommittingEntryType(false)
    }
  }

  const returnToEntryTypeChoice = () => {
    previewSequenceRef.current += 1
    setEntryTypePreview(null)
    setPreviewingEntryType(false)
  }

  const entryTypeOptions = Array.isArray(entryTypeItem?.options) && entryTypeItem.options.length
    ? entryTypeItem.options
    : [
        { value: 'HTTP', label: 'HTTP', description: '通过 HTTP 请求进入系统' },
        { value: 'SOCKET', label: 'SOCKET', description: '通过 Socket 长连接报文进入系统' },
      ]
  const activeGuidanceItems = confirmationItems.filter((item) => (
    item.group === active
    && item.id !== entryTypeItem?.id
    && !item.automatic
    && item.status !== 'automatic'
  ))
  const activeGuidedItems = activeGuidanceItems.filter((item) => Array.isArray(item.fields) && item.fields.length > 0)
  const activeLegacyGuidanceItems = activeGuidanceItems.filter((item) => !Array.isArray(item.fields) || item.fields.length === 0)
  const hasDedicatedConfirmation = (active === 'transactions' && Boolean(entryTypeItem)) || activeGuidedItems.length > 0
  const irSnapshotReadOnly = readOnly || hasDedicatedConfirmation
  const hasRequiredConfirmations = confirmationItems.some((item) => item.required)

  const updateStructured = (next: JsonValue) => {
    if (irSnapshotReadOnly) return
    const editor = bodyRef.current
    const focusedControl = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null
    const focused = focusedControl?.closest<HTMLElement>('[data-json-path]') || null
    editorRestoreRef.current = editor
      ? {
          scrollTop: editor.scrollTop,
          focusPath: focused?.dataset.jsonPath,
          anchorOffset: focused ? focused.getBoundingClientRect().top - editor.getBoundingClientRect().top : undefined,
          focusedControl: editor.contains(focusedControl) ? focusedControl : null,
        }
      : null
    setGroupValue(next)
    setDraft(JSON.stringify(next, null, 2))
    setGroupWriteReview(null)
  }

  useLayoutEffect(() => {
    const restore = editorRestoreRef.current
    const editor = bodyRef.current
    if (!restore || !editor) return
    editorRestoreRef.current = null
    const restorePosition = () => {
      const target = restore.focusPath
        ? Array.from(editor.querySelectorAll<HTMLElement>('[data-json-path]'))
            .find((element) => element.dataset.jsonPath === restore.focusPath)
        : undefined
      const anchorDelta = target && restore.anchorOffset !== undefined
        ? target.getBoundingClientRect().top - editor.getBoundingClientRect().top - restore.anchorOffset
        : 0
      const maximumScrollTop = Math.max(0, editor.scrollHeight - editor.clientHeight)
      const desiredScrollTop = target && restore.anchorOffset !== undefined
        ? editor.scrollTop + anchorDelta
        : restore.scrollTop
      editor.scrollTop = Math.min(maximumScrollTop, Math.max(0, desiredScrollTop))
      if (restore.focusedControl?.isConnected || editor.contains(document.activeElement)) return
      const control = target?.querySelector<HTMLElement>('input, select, textarea, button')
      ;(control || target)?.focus({ preventScroll: true })
    }
    restorePosition()
    const frame = window.requestAnimationFrame(restorePosition)
    return () => window.cancelAnimationFrame(frame)
  }, [groupValue])

  const updateJson = (text: string) => {
    if (irSnapshotReadOnly) return
    setDraft(text)
    setGroupWriteReview(null)
    try { setGroupValue(JSON.parse(text) as JsonValue); setError('') } catch { /* Keep draft visible until valid. */ }
  }

  const prepareGroupWriteReview = () => {
    let parsed: unknown
    try { parsed = JSON.parse(draft) } catch { setError('当前编辑内容不是合法 JSON，请检查括号、逗号和引号。'); return }
    setError('')
    setGroupWriteReview({ group: active, value: cloneJson(parsed as JsonValue) })
  }

  const commitGroupWrite = async () => {
    if (!groupWriteReview || groupWriteReview.group !== active) return
    setSaving(true)
    setError('')
    try {
      const response = await api<AgentSession>(`/api/agent/${session.sessionId}/groups/${active}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value: groupWriteReview.value }),
      })
      clearAttention()
      syncCommittedGroup(response, active)
      setGroupWriteNotice(describeChangeSummary(response.changeSummary))
    } catch (requestError) {
      setError((requestError as Error).message)
    } finally { setSaving(false) }
  }

  return (
    <section className={`workbench ${expanded ? 'is-expanded' : ''}`} aria-labelledby="confirmation-title">
      <div className="workbench-header">
        <div className="workbench-heading-group">
          {onBack ? <BackStepButton onClick={onBack} label="返回接口文档" /> : null}
          <div><span className="section-kicker">Node 02</span><h2 id="confirmation-title">{readOnly ? '复核已确认内容' : '校对提取结果'}</h2><p>{readOnly ? '工程已按此 IR 快照生成，当前页仅用于追溯核对；如需调整，请重新开始一次生成。' : '待确认项会显示在所属模块内，只有明确确认后才会写入。'}</p></div>
        </div>
        <div className="workbench-tools">
          <div className={`pending-count ${pendingConfirmations.length === 0 ? 'done' : ''}`}>
            {pendingConfirmations.length === 0 ? <CheckCircle size={18} weight="fill" /> : <Info size={18} weight="fill" />}
            {pendingConfirmations.length === 0 ? '结构完整' : `${pendingConfirmations.length} 项待确认`}
          </div>
          <button
            type="button"
            className="icon-command workbench-expand"
            onClick={() => setExpanded((current) => !current)}
            aria-label={expanded ? '退出全屏校对' : '全屏校对'}
            aria-pressed={expanded}
            title={expanded ? '退出全屏（Esc）' : '全屏校对'}
          >
            {expanded ? <ArrowsIn size={19} /> : <ArrowsOut size={19} />}
          </button>
        </div>
      </div>

      <div className="workbench-body">
        {workflowError ? <ErrorBanner message={workflowError} onClose={clearWorkflowError} /> : null}
        {attentionMessage ? (
          <div className="confirmation-attention" role="alert">
            <Warning size={18} weight="fill" aria-hidden="true" />
            <span>{attentionMessage}</span>
            <button type="button" onClick={clearAttention} aria-label="关闭校对提示" title="关闭提示"><X size={15} /></button>
          </div>
        ) : null}
        {groupWriteNotice ? <StatusLine type="success">{groupWriteNotice}</StatusLine> : null}
        <div className="confirmation-content">
          <div className={`confirmation-layout ${pendingConfirmations.length === 0 ? 'is-confirmed' : ''}`}>
          <aside className="pending-panel" aria-label="待确认项导航">
            <div className="pending-panel-heading">
              <strong>待确认项</strong>
              <span>{pendingConfirmations.length}</span>
            </div>
            {pendingConfirmations.length ? (
              <div className="pending-list" aria-label="待确认项清单">
                {pendingConfirmations.map((item, index) => {
                  const automatic = item.taskId === 'crossGroupValidation'
                  const taskId = typeof item.taskId === 'string' ? item.taskId : ''
                  return (
                    <button key={`${taskId}-${index}`} className={automatic ? 'automatic-check' : ''} onClick={() => { if (!automatic) focusPending(item) }} disabled={automatic}>
                      <span>{String(index + 1).padStart(2, '0')}</span>
                      <strong>{automatic ? '跨组自动检查' : GROUP_LABELS[taskId.split(':')[0]] || taskId || '未命名任务'}</strong>
                      <small>{automatic ? '完成前述确认后自动执行' : (typeof item.reason === 'string' && item.reason) || item.path}</small>
                      {automatic ? <Info size={16} /> : <ArrowRight size={16} />}
                    </button>
                  )
                })}
              </div>
            ) : <StatusLine type="success">五个 IR 分组及跨组关系均已通过校验。</StatusLine>}
          </aside>

          <div className="confirmation-main">
            <div className="editor-shell">
              <div className="editor-tabs" role="tablist" aria-label="IR 分组">
                {groups.map((group) => {
                  const pending = confirmationItems.length
                    ? confirmationItems.some((item) => item.group === group && !item.automatic && item.status !== 'automatic')
                    : pendingConfirmations.some((item) => item.taskId !== 'crossGroupValidation' && confirmationGroup(item) === group)
                  return <button key={group} role="tab" aria-selected={active === group} className={active === group ? 'active' : ''} onClick={() => showGroupAtTop(group)}>{GROUP_LABELS[group]}{pending ? <span className="alert-mark" aria-label="建议校对" /> : null}</button>
                })}
              </div>
              <div className="structured-editor" ref={bodyRef} aria-label={`${GROUP_LABELS[active]}编辑区域`}>
                <div className="form-intro" data-json-path={active} tabIndex={-1}>
                  <strong>{GROUP_LABELS[active]}结构化表单</strong>
                  <span>{readOnly
                    ? '当前是已生成的 IR 快照，仅供追溯核对。'
                    : hasDedicatedConfirmation
                      ? '当前模块由专用确认引导写入，请通过下方引导进行修改。'
                      : '枚举、布尔和数字字段会使用对应控件，确认写入时由 Python 后端执行官方 IR 校验。'}</span>
                </div>
                {active === 'transactions' && entryTypeItem ? (
                  <section className="guided-confirmation entry-type-confirmation" aria-labelledby="entry-type-title" data-json-path="transactions.entryType-confirmation" tabIndex={-1}>
                    <header className="guided-confirmation-header">
                      <span className="confirmation-state-label"><Warning size={15} weight="fill" />待确认</span>
                      <EvidenceDisclosure evidence={entryTypeItem.evidence} />
                    </header>
                    <div className="guided-confirmation-copy">
                      <span>{entryTypeItem.title}</span>
                      <h3 id="entry-type-title">{entryTypeItem.question}</h3>
                      {entryTypeItem.reason ? <p><strong>为什么需要确认：</strong>{entryTypeItem.reason}</p> : null}
                      <p><strong>会影响：</strong>{entryTypeItem.impact}</p>
                    </div>
                    <div className="entry-type-codes" aria-label="受影响交易">
                      <strong>受影响交易</strong>
                      <div>{(Array.isArray(entryTypeItem.affectedLabels) && entryTypeItem.affectedLabels.length ? entryTypeItem.affectedLabels : fallbackAffectedLabels).map((label) => <span key={label}>{label}</span>)}</div>
                    </div>
                    <div className="entry-type-options" role="radiogroup" aria-label="入口类型">
                      {entryTypeOptions.map((option) => {
                        const supported = option.value === 'HTTP' || option.value === 'SOCKET'
                        return (
                          <button
                            key={String(option.value)}
                            type="button"
                            role="radio"
                            aria-checked={entryTypeChoice === option.value}
                            className={entryTypeChoice === option.value ? 'selected' : ''}
                            disabled={readOnly || !supported || previewingEntryType || committingEntryType || Boolean(entryTypePreview)}
                            onClick={() => { if (supported) void previewEntryType(option.value as 'HTTP' | 'SOCKET') }}
                          >
                            <strong>{option.label}</strong>
                            <span>{option.description}</span>
                          </button>
                        )
                      })}
                    </div>
                    {previewingEntryType ? (
                      <div className="confirmation-review is-loading" role="status"><SpinnerGap className="spin" size={18} /><span>正在生成待确认写入…</span></div>
                    ) : null}
                    {entryTypePreview ? (
                      <div className="confirmation-review" role="status" aria-label="待确认写入">
                        <div><strong>待确认写入</strong><p>{plainConfirmationSummary(entryTypePreview.summary)}</p></div>
                        <div className="confirmation-review-actions">
                          <button className="secondary-button compact" type="button" onClick={returnToEntryTypeChoice} disabled={committingEntryType}><ArrowLeft size={16} />返回修改</button>
                          <button className="primary-button compact" type="button" onClick={commitEntryType} disabled={committingEntryType}>
                            {committingEntryType ? <SpinnerGap className="spin" size={17} /> : <Check size={17} />}确认写入
                          </button>
                        </div>
                      </div>
                    ) : null}
                  </section>
                ) : null}
                {activeGuidedItems.map((item) => (
                  <GuidedModuleConfirmation
                    item={item}
                    sessionId={session.sessionId}
                    onCommitted={syncCommittedGroup}
                    readOnly={readOnly}
                    key={`${session.sessionId}:${item.id}:${JSON.stringify(item.initialValues || {})}`}
                  />
                ))}
                {activeLegacyGuidanceItems.map((item) => <ConfirmationGuidanceNotice item={item} key={item.id} />)}
                <div className={`ir-snapshot ${irSnapshotReadOnly ? 'is-readonly' : ''}`} role="group" aria-label={`${GROUP_LABELS[active]} IR 快照`}>
                  {hasDedicatedConfirmation && !readOnly ? (
                    <div className="ir-snapshot-note"><Info size={17} weight="fill" /><span>下方是当前 IR 快照，仅供核对。需要修改时，请使用上方专用引导并确认写入。</span></div>
                  ) : null}
                  <JsonForm value={groupValue} propertyKey={active} path={active} onChange={updateStructured} readOnly={irSnapshotReadOnly} />
                </div>
              </div>
              <details className="advanced-json">
                <summary>{irSnapshotReadOnly ? '高级：查看原始 JSON 快照' : '高级：查看或编辑原始 JSON'}</summary>
                {hasDedicatedConfirmation && !readOnly ? (
                  <div className="advanced-json-note"><Info size={16} weight="fill" /><span>原始 JSON 在专用引导完成前为只读快照；请通过上方引导修改，避免未确认内容被覆盖。</span></div>
                ) : null}
                <div className="code-editor">
                  <div className="code-editor-bar"><span>{active}.json</span><span>JSON</span></div>
                  <textarea value={draft} onChange={(event) => updateJson(event.target.value)} spellCheck={false} aria-label={`${GROUP_LABELS[active]} JSON 编辑器`} readOnly={irSnapshotReadOnly} />
                </div>
              </details>
              {error ? <ErrorBanner message={error} onClose={() => setError('')} /> : null}
              {!readOnly && !hasDedicatedConfirmation && groupWriteReview ? (
                <div className="confirmation-review group-write-review" role="status" aria-label={`${GROUP_LABELS[active]}待确认写入`}>
                  <div><strong>待确认写入</strong><p>将当前编辑内容写入“{GROUP_LABELS[active]}”模块，后端校验通过后才会更新 IR 和待确认状态。</p></div>
                  <div className="confirmation-review-actions">
                    <button className="secondary-button compact" type="button" onClick={() => setGroupWriteReview(null)} disabled={saving}><ArrowLeft size={16} />返回修改</button>
                    <button className="primary-button compact" type="button" onClick={commitGroupWrite} disabled={saving}>
                      {saving ? <SpinnerGap className="spin" size={17} /> : <Check size={17} />}确认写入
                    </button>
                  </div>
                </div>
              ) : null}
              {!readOnly && !hasDedicatedConfirmation ? (
                <div className="section-action editor-action">
                  <span className="action-note">{groupWriteReview ? '请核对上方待写入摘要，确认前不会更改 IR。' : '修改当前模块后先生成待写入摘要，再明确确认。'}</span>
                  {!groupWriteReview ? <button className="secondary-button" onClick={prepareGroupWriteReview} disabled={saving}><PencilSimple size={18} />生成修改摘要</button> : null}
                </div>
              ) : null}
            </div>
            <ConsistencyTable rows={consistencyFindings} />
          </div>
          </div>
        </div>
      </div>
      <div className="continue-band">
        <div><strong>{readOnly ? '当前为已生成快照' : session.canContinue && !hasRequiredConfirmations ? '准备进入生成验证' : '还有必需确认项'}</strong><span>{readOnly ? '已确认的 IR 只供核对，修改它不会改变已生成的工程。需要调整时请重新开始。' : session.canContinue && !hasRequiredConfirmations ? (pendingConfirmations.length ? `当前有 ${pendingConfirmations.length} 项校对建议，可按需修改。` : '提取结构完整，可直接继续。') : '请按引导完成待确认项并确认写入。'}</span></div>
        {readOnly ? (
          <button className="primary-button large" onClick={onShowResult} disabled={!onShowResult}>{onShowResult ? '查看生成结果' : '正在生成并验证'} <ArrowRight size={18} /></button>
        ) : <button className="primary-button large" onClick={onContinue} disabled={!session.canContinue || hasRequiredConfirmations}>直接生成并验证 <ArrowRight size={18} /></button>}
      </div>
    </section>
  )
}

function plainConfirmationSummary(value: string) {
  return stripMarkdown(value)
    .replace(/^#{1,6}\s*/gm, '')
    .replace(/^[-*]\s+/gm, '')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

function EvidenceDisclosure({ evidence: rawEvidence, label = '查看原文依据' }: { evidence?: ConfirmationEvidence | null; label?: string }) {
  const [expanded, setExpanded] = useState(false)
  const evidence = rawEvidence && typeof rawEvidence === 'object' ? rawEvidence : EMPTY_CONFIRMATION_EVIDENCE
  const evidenceExcerpts = Array.isArray(evidence.excerpts)
    ? evidence.excerpts.filter((excerpt): excerpt is ConfirmationEvidenceExcerpt => (
        Boolean(excerpt) && typeof excerpt === 'object' && typeof excerpt.location === 'string' && typeof excerpt.quote === 'string'
      ))
    : []
  const excerpts = evidenceExcerpts.length
    ? evidenceExcerpts
    : evidence.found && evidence.location && evidence.quote
      ? [{ location: evidence.location, quote: evidence.quote }]
      : []
  const expandedLabel = label.startsWith('查看') ? label.replace(/^查看/, '收起') : `收起${label}`
  return (
    <div className={`confirmation-evidence ${expanded ? 'is-expanded' : ''}`}>
      <button className="confirmation-evidence-toggle" type="button" aria-expanded={expanded} onClick={() => setExpanded((current) => !current)}>
        {expanded ? <EyeSlash size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}
        <span>{expanded ? expandedLabel : label}</span>
      </button>
      {expanded ? <div className="confirmation-evidence-body">
        <p>以下是文档中与该待确认项相关的原文线索，不代表文档已经给出明确结论。</p>
        {excerpts.length ? excerpts.map((excerpt, index) => (
          <article key={`${excerpt.location}-${index}`}>
            <span>{excerpt.location}</span>
            <blockquote>{excerpt.quote}</blockquote>
          </article>
        )) : <p className="no-confirmation-evidence">{evidence.message || '文档中未找到相关描述'}</p>}
      </div> : null}
    </div>
  )
}

function ConfirmationGuidanceNotice({ item }: { item: ConfirmationItem }) {
  const affectedLabels = Array.isArray(item.affectedLabels) ? item.affectedLabels : []
  const options = Array.isArray(item.options) ? item.options : []
  return (
    <section className="guided-confirmation guidance-notice" aria-labelledby={`confirmation-${item.id}`} data-json-path={`${item.group}.${item.fieldKey}-confirmation`} tabIndex={-1}>
      <header className="guided-confirmation-header">
        <span className="confirmation-state-label"><Warning size={15} weight="fill" />待确认</span>
        <EvidenceDisclosure evidence={item.evidence} />
      </header>
      <div className="guided-confirmation-copy">
        <span>{item.title}</span>
        <h3 id={`confirmation-${item.id}`}>{item.question}</h3>
        {item.reason ? <p><strong>为什么需要确认：</strong>{item.reason}</p> : null}
        <p><strong>会影响：</strong>{item.impact}</p>
        {affectedLabels.length ? <p><strong>受影响范围：</strong>{affectedLabels.join('、')}</p> : null}
      </div>
      {options.length ? (
        <div className="guidance-option-reference" aria-label={`${item.title}可选值`}>
          {options.map((option) => <span key={String(option.value)}><strong>{option.label}</strong>{option.description}</span>)}
        </div>
      ) : null}
      <p className="guidance-edit-note">请在下方结构化表单中调整该项，然后生成待确认写入摘要。</p>
    </section>
  )
}

const CRYPTO_ALIAS_FIELDS = new Set([
  'globalReferenceName',
  'enabledReferenceName',
  'peerPublicKeyName',
  'selfPrivateKeyName',
  'staticSymmetricKeyName',
])
const HTTP_CONFIRMATION_FIELDS = new Set(['endpointTemplate', 'contentType'])
const SOCKET_CONFIRMATION_FIELDS = new Set([
  'framing',
  'transactionCodeField',
  'lengthHeaderBytes',
  'delimiter',
  'fixedLengthBytes',
])
type CryptoConfirmationStep = 'scheme' | 'protocol' | 'deployment'
const CRYPTO_CONFIRMATION_STEPS: Array<{ id: CryptoConfirmationStep; label: string; description: string }> = [
  { id: 'scheme', label: '选择加密方案', description: '确认报文是否加密，以及使用哪套算法组合。' },
  { id: 'protocol', label: '核对协议参数', description: '确认双方必须保持一致的分组模式、编码和密钥长度。' },
  { id: 'deployment', label: '确认部署绑定', description: '决定缺失的开关和密钥引用现在填写，还是部署时补齐。' },
]
const CRYPTO_STEP_FIELDS: Record<CryptoConfirmationStep, Set<string>> = {
  scheme: new Set(['schemeId']),
  protocol: new Set(['mode', 'ciphertextEncoding', 'sessionKeyLength']),
  deployment: new Set([
    'useDeploymentPlaceholders',
    'globalReferenceType',
    'globalReferenceName',
    'enabledReferenceType',
    'enabledReferenceName',
    'keyReferenceType',
    'peerPublicKeyName',
    'selfPrivateKeyName',
    'staticSymmetricKeyName',
  ]),
}

function confirmationFieldVisible(field: ConfirmationField, group: string, values: Record<string, ConfirmationValue>) {
  if (field.visibleWhen && !Object.entries(field.visibleWhen).every(([key, allowedValues]) => (
    Array.isArray(allowedValues) && allowedValues.some((allowedValue) => Object.is(allowedValue, values[key]))
  ))) return false

  if (group === 'cryptography' && CRYPTO_ALIAS_FIELDS.has(field.key)) {
    if (values.useDeploymentPlaceholders === true) return false
    if (field.key === 'globalReferenceName') return values.globalReferenceType !== 'DEPLOYMENT_PLACEHOLDER'
    if (field.key === 'enabledReferenceName') return values.enabledReferenceType !== 'DEPLOYMENT_PLACEHOLDER'
    return values.keyReferenceType !== 'DEPLOYMENT_PLACEHOLDER'
  }
  if (group !== 'communications') return true

  const entryType = String(values.entryType || '').toUpperCase()
  if (HTTP_CONFIRMATION_FIELDS.has(field.key)) return entryType === 'HTTP'
  if (SOCKET_CONFIRMATION_FIELDS.has(field.key) && entryType !== 'SOCKET') return false
  if (field.key === 'lengthHeaderBytes') return values.framing === 'LENGTH_PREFIXED'
  if (field.key === 'delimiter') return values.framing === 'DELIMITER_TERMINATED'
  if (field.key === 'fixedLengthBytes') return values.framing === 'FIXED_LENGTH'
  return true
}

function confirmationValuePresent(value: ConfirmationValue | undefined) {
  return Array.isArray(value)
    ? value.length > 0
    : typeof value === 'boolean' || typeof value === 'number' || (typeof value === 'string' && value.trim().length > 0)
}

function displayConfirmationValue(value: ConfirmationValue | null | undefined) {
  if (Array.isArray(value)) return value.length ? value.join('、') : '未提供'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (value === null || value === undefined || value === '') return '未提供'
  return String(value)
}

function GuidedModuleConfirmation({ item, sessionId, onCommitted, readOnly = false }: {
  item: ConfirmationItem
  sessionId: string
  onCommitted: (response: AgentSession, group: string) => void
  readOnly?: boolean
}) {
  const fields = Array.isArray(item.fields)
    ? item.fields.filter((field) => field && typeof field === 'object' && typeof field.key === 'string')
    : []
  const initialValues = item.initialValues && typeof item.initialValues === 'object' && !Array.isArray(item.initialValues)
    ? item.initialValues
    : {}
  const helpSections = Array.isArray(item.helpSections)
    ? item.helpSections.filter((section) => section && typeof section === 'object')
    : []
  const fallbackValues = Object.fromEntries(fields.flatMap((field) => (
    field.recommendedValue === null || field.recommendedValue === undefined
      ? []
      : [[field.key, field.recommendedValue]]
  ))) as Record<string, ConfirmationValue>
  const [values, setValues] = useState<Record<string, ConfirmationValue>>(() => ({
    ...fallbackValues,
    ...initialValues,
  }))
  const [preview, setPreview] = useState<ConfirmationPreview | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [committing, setCommitting] = useState(false)
  const [localError, setLocalError] = useState('')
  const [cryptoStep, setCryptoStep] = useState<CryptoConfirmationStep>('scheme')
  const moduleRef = useRef<HTMLElement>(null)
  const cryptoStepIntroRef = useRef<HTMLElement>(null)
  const previousCryptoStepRef = useRef(cryptoStep)
  const fieldRestoreRef = useRef<{ scrollTop: number; fieldKey?: string; anchorOffset?: number } | null>(null)
  const visibleFields = fields.filter((field) => confirmationFieldVisible(field, item.group, values))
  const missingRequired = visibleFields.filter((field) => field.required && !confirmationValuePresent(values[field.key]))
  const isCrypto = item.group === 'cryptography'
  const displayedFields = isCrypto
    ? visibleFields.filter((field) => CRYPTO_STEP_FIELDS[cryptoStep].has(field.key))
    : visibleFields
  const missingDisplayedRequired = displayedFields.filter((field) => field.required && !confirmationValuePresent(values[field.key]))
  const cryptoStepIndex = CRYPTO_CONFIRMATION_STEPS.findIndex((step) => step.id === cryptoStep)
  const cryptoStepDefinition = CRYPTO_CONFIRMATION_STEPS[cryptoStepIndex]
  const cryptoTransactionCodes = isCrypto && Array.isArray(values.selectedTransactions)
    ? values.selectedTransactions
    : []
  const controlsDisabled = item.blocked || readOnly || previewing || committing || Boolean(preview)
  const batchCodes = Array.isArray(item.batch?.transactionCodes) ? item.batch.transactionCodes : []
  const selectedCommunicationCodes = item.group === 'communications' && Array.isArray(values.selectedTransactions)
    ? values.selectedTransactions
    : []
  const laterBatchCount = Math.max(0, Number(item.batch?.remainingCount || 0) - selectedCommunicationCodes.length)

  useLayoutEffect(() => {
    const editor = moduleRef.current?.closest<HTMLElement>('.structured-editor')
    const stepChanged = previousCryptoStepRef.current !== cryptoStep
    previousCryptoStepRef.current = cryptoStep
    if (!editor) return
    if (stepChanged) {
      fieldRestoreRef.current = null
      const resetPosition = () => {
        cryptoStepIntroRef.current?.focus({ preventScroll: true })
        editor.scrollTop = 0
      }
      resetPosition()
      const frame = window.requestAnimationFrame(resetPosition)
      return () => window.cancelAnimationFrame(frame)
    }

    const restore = fieldRestoreRef.current
    if (!restore) return
    fieldRestoreRef.current = null
    const restorePosition = () => {
      const target = restore.fieldKey
        ? Array.from(moduleRef.current?.querySelectorAll<HTMLElement>('[data-confirmation-field]') || [])
            .find((element) => element.dataset.confirmationField === restore.fieldKey)
        : null
      const anchorDelta = target && restore.anchorOffset !== undefined
        ? target.getBoundingClientRect().top - editor.getBoundingClientRect().top - restore.anchorOffset
        : 0
      const maximumScrollTop = Math.max(0, editor.scrollHeight - editor.clientHeight)
      const desiredScrollTop = target && restore.anchorOffset !== undefined
        ? editor.scrollTop + anchorDelta
        : restore.scrollTop
      editor.scrollTop = Math.min(maximumScrollTop, Math.max(0, desiredScrollTop))
    }
    restorePosition()
    const frame = window.requestAnimationFrame(restorePosition)
    return () => window.cancelAnimationFrame(frame)
  }, [cryptoStep, values])

  const changeCryptoStep = (nextStep: CryptoConfirmationStep) => {
    if (nextStep === cryptoStep) return
    fieldRestoreRef.current = null
    setCryptoStep(nextStep)
  }

  const updateValue = (key: string, value: ConfirmationValue) => {
    if (readOnly) return
    const editor = moduleRef.current?.closest<HTMLElement>('.structured-editor')
    const target = Array.from(moduleRef.current?.querySelectorAll<HTMLElement>('[data-confirmation-field]') || [])
      .find((element) => element.dataset.confirmationField === key)
    fieldRestoreRef.current = editor
      ? {
          scrollTop: editor.scrollTop,
          fieldKey: key,
          anchorOffset: target ? target.getBoundingClientRect().top - editor.getBoundingClientRect().top : undefined,
        }
      : null
    setValues((current) => ({
      ...current,
      [key]: value,
      ...(item.group === 'communications' && key === 'messageFormat'
        ? { contentType: value === 'XML' ? 'application/xml' : value === 'JSON' ? 'application/json' : '' }
        : {}),
    }))
    setPreview(null)
    setLocalError('')
  }

  const preparePreview = async () => {
    if (item.blocked || readOnly || missingRequired.length || previewing || committing) return
    const visibleKeys = new Set(visibleFields.map((field) => field.key))
    const submittedValues = Object.fromEntries(Object.entries(values).filter(([key]) => visibleKeys.has(key)))
    setPreviewing(true)
    setLocalError('')
    try {
      const response = await api<ConfirmationPreview>(`/api/agent/${sessionId}/confirmations/${encodeURIComponent(item.id)}/preview`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ values: submittedValues }),
      })
      setPreview(response)
    } catch (requestError) {
      setLocalError((requestError as Error).message)
    } finally {
      setPreviewing(false)
    }
  }

  const commitPreview = async () => {
    if (!preview || committing) return
    setCommitting(true)
    setLocalError('')
    try {
      const response = await api<AgentSession>(`/api/agent/${sessionId}/confirmations/${encodeURIComponent(item.id)}/commit`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ draft: preview.draft }),
      })
      onCommitted(response, item.group)
    } catch (requestError) {
      setLocalError((requestError as Error).message)
    } finally {
      setCommitting(false)
    }
  }

  return (
    <section ref={moduleRef} className="guided-confirmation guided-module-confirmation" aria-labelledby={`guided-module-${item.id}`} data-json-path={`${item.group}.guided-confirmation`} tabIndex={-1}>
      <header className="guided-confirmation-header">
        <span className="confirmation-state-label"><Warning size={15} weight="fill" />{readOnly ? '已生成配置复核' : '待确认'}·{item.moduleLabel || GROUP_LABELS[item.group] || item.title}</span>
        <EvidenceDisclosure evidence={item.evidence} />
      </header>
      <div className="guided-confirmation-copy">
        <h3 id={`guided-module-${item.id}`}>{isCrypto ? '分 3 步确认加解密配置' : item.question}</h3>
        {isCrypto ? (
          <p>先选算法方案，再核对通讯双方必须一致的参数，最后决定部署时如何查找开关和密钥。这里只保存引用名，不保存真实密钥。</p>
        ) : (
          <>
            {item.reason ? <p><strong>为什么需要确认：</strong>{item.reason}</p> : null}
            <p><strong>会影响：</strong>{item.impact}</p>
          </>
        )}
      </div>

      {isCrypto ? (
        <>
          <section className="crypto-scope-summary" aria-label="加解密适用交易">
            <div><span>生效范围</span><strong>应用到 {cryptoTransactionCodes.length} 笔交易</strong></div>
            <details>
              <summary>查看交易清单</summary>
              <div>{cryptoTransactionCodes.length ? cryptoTransactionCodes.map((code) => <span key={code}>{code}</span>) : <span>未识别到交易</span>}</div>
            </details>
          </section>
          <nav className="crypto-confirmation-steps" aria-label="加解密确认步骤">
            {CRYPTO_CONFIRMATION_STEPS.map((step, index) => (
              <button type="button" className={step.id === cryptoStep ? 'active' : ''} aria-current={step.id === cryptoStep ? 'step' : undefined} onClick={() => changeCryptoStep(step.id)} key={step.id}>
                <span>{index + 1}</span><strong>{step.label}</strong>
              </button>
            ))}
          </nav>
          <section ref={cryptoStepIntroRef} className="crypto-step-intro" aria-live="polite" aria-label={`当前加解密步骤：${cryptoStepDefinition.label}`} tabIndex={-1}>
            <span>第 {cryptoStepIndex + 1} 步</span>
            <div><strong>{cryptoStepDefinition.label}</strong><p>{cryptoStepDefinition.description}</p></div>
          </section>
        </>
      ) : null}

      {item.group === 'communications' && item.batch ? (
        <section className="communication-batch-summary" aria-label="通讯入口当前批次">
          <header>
            <div><span>当前批次</span><strong>{item.batch.entryType || '待确认'} 入口</strong></div>
            <span>本批 {batchCodes.length} 个，全部待确认 {item.batch.remainingCount} 个</span>
          </header>
          <p>先勾选本次要处理的接口，下方的字符集、路由和分帧等配置会同时应用到它们。{laterBatchCount ? ` 完成后还有 ${laterBatchCount} 个接口会进入下一批。` : ''}</p>
          <div><strong>当前将写入</strong><span>{selectedCommunicationCodes.length ? selectedCommunicationCodes.join('、') : '尚未选择接口'}</span></div>
        </section>
      ) : null}

      {helpSections.length && !isCrypto ? (
        <div className="guided-help-sections" aria-label={`${item.moduleLabel || item.title}帮助`}>
          {helpSections.map((section) => {
            const helpItems = Array.isArray(section.items) ? section.items : []
            return (
            <section key={section.title}>
              <h4>{section.title}</h4>
              <p>{section.description || section.body}</p>
              {helpItems.length ? <dl>{helpItems.map((helpItem) => <div key={helpItem.label}><dt>{helpItem.label}</dt><dd>{helpItem.description}</dd></div>)}</dl> : null}
            </section>
            )
          })}
        </div>
      ) : null}

      {item.blocked ? <StatusLine type="warning">{item.blockedReason || '前置确认尚未完成，暂时无法填写该模块。'}</StatusLine> : null}

      {isCrypto && cryptoStep === 'deployment' && helpSections.length ? (
        <details className="crypto-key-help">
          <summary>密钥用途和引用说明</summary>
          <div className="guided-help-sections" aria-label="密钥用途和引用说明">
            {helpSections.map((section) => {
              const helpItems = Array.isArray(section.items) ? section.items : []
              return (
                <section key={section.title}>
                  <h4>{section.title}</h4>
                  <p>{section.description || section.body}</p>
                  {helpItems.length ? <dl>{helpItems.map((helpItem) => <div key={helpItem.label}><dt>{helpItem.label}</dt><dd>{helpItem.description}</dd></div>)}</dl> : null}
                </section>
              )
            })}
          </div>
        </details>
      ) : null}

      <div className="guided-fields">
        {isCrypto && cryptoStep === 'protocol' && values.schemeId === 'NONE' ? (
          <div className="crypto-step-empty"><CheckCircle size={20} weight="fill" /><div><strong>当前选择不加密</strong><p>无需确认分组模式、密文编码或会话密钥长度，可以直接进入下一步。</p></div></div>
        ) : null}
        {displayedFields.map((field) => {
          const value = values[field.key]
          const options = Array.isArray(field.options) ? field.options : []
          return (
            <section className="guided-field" key={field.key} data-confirmation-field={field.key} aria-labelledby={`${item.id}-${field.key}-label`}>
              <header>
                <div><strong id={`${item.id}-${field.key}-label`}>{field.label}</strong>{field.required ? <span>必填</span> : <span>可选</span>}</div>
                <EvidenceDisclosure evidence={field.evidence} label={`查看${field.label}原文依据`} />
              </header>
              <div className="guided-field-copy">
                {isCrypto ? (
                  <>
                    <span>{field.meaning}</span>
                    <span><strong>为什么要确认：</strong>{field.impact}</span>
                  </>
                ) : (
                  <>
                    <p>{field.question}</p>
                    <span><strong>含义：</strong>{field.meaning}</span>
                    <span><strong>影响：</strong>{field.impact}</span>
                  </>
                )}
              </div>

              {field.control === 'radio' ? (
                <div className="guided-field-options" role="radiogroup" aria-label={field.label}>
                  {options.map((option) => (
                    <button type="button" role="radio" aria-checked={Object.is(value, option.value)} className={Object.is(value, option.value) ? 'selected' : ''} key={String(option.value)} onClick={() => updateValue(field.key, option.value)} disabled={controlsDisabled}>
                      <strong>{option.label}</strong><span>{option.description}</span>
                    </button>
                  ))}
                </div>
              ) : null}
              {field.control === 'select' ? (
                <select
                  className="guided-select"
                  aria-label={field.label}
                  value={options.some((option) => Object.is(value, option.value)) ? String(value) : ''}
                  onChange={(event) => {
                    const option = options.find((candidate) => String(candidate.value) === event.target.value)
                    if (option) updateValue(field.key, option.value)
                  }}
                  disabled={controlsDisabled}
                >
                  <option value="" disabled>请选择{field.label}</option>
                  {options.map((option) => <option value={String(option.value)} key={String(option.value)}>{option.label}：{option.description}</option>)}
                </select>
              ) : null}
              {field.control === 'text' ? <input type="text" aria-label={field.label} value={String(value ?? '')} onChange={(event) => updateValue(field.key, event.target.value)} disabled={controlsDisabled} /> : null}
              {field.control === 'number' ? <input type="number" aria-label={field.label} value={value === undefined || value === null ? '' : String(value)} onChange={(event) => updateValue(field.key, event.target.value === '' ? '' : Number(event.target.value))} disabled={controlsDisabled} /> : null}
              {field.control === 'number-or-select' ? (
                <div className="guided-number-or-select">
                  <select
                    aria-label={`${field.label}预设值`}
                    value={options.some((option) => Object.is(value, option.value)) ? String(value) : '__custom__'}
                    onChange={(event) => {
                      const option = options.find((candidate) => String(candidate.value) === event.target.value)
                      updateValue(field.key, option ? option.value : '')
                    }}
                    disabled={controlsDisabled}
                  >
                    {options.map((option) => <option value={String(option.value)} key={String(option.value)}>{option.label}：{option.description}</option>)}
                    <option value="__custom__">填写其他数值</option>
                  </select>
                  <input type="number" min="1" aria-label={`${field.label}自定义数值`} placeholder="其他数值" value={typeof value === 'number' ? value : ''} onChange={(event) => updateValue(field.key, event.target.value === '' ? '' : Number(event.target.value))} disabled={controlsDisabled} />
                </div>
              ) : null}
              {field.control === 'toggle' ? (
                <label className="guided-toggle"><input type="checkbox" aria-label={field.label} checked={value === true} onChange={(event) => updateValue(field.key, event.target.checked)} disabled={controlsDisabled} /><span aria-hidden="true" /><strong>{value === true ? '是' : '否'}</strong></label>
              ) : null}
              {field.control === 'readonly' ? (
                <div className="guided-readonly" aria-label={`${field.label}当前值`}><strong>{displayConfirmationValue(value)}</strong><span>来源：{field.valueSource || '当前 IR'}</span></div>
              ) : null}
              {field.control === 'readonly-list' ? (
                <div className="guided-readonly-list" aria-label={`${field.label}当前值`}>
                  {Array.isArray(value) && value.length ? value.map((entry) => <span key={entry}>{entry}</span>) : <strong>未提供</strong>}
                </div>
              ) : null}
              {field.control === 'checkbox-list' ? (
                <div className="guided-checkbox-group">
                  <div className="guided-checkbox-summary">
                    <span>已选择 {Array.isArray(value) ? value.length : 0}/{options.length} 个接口</span>
                    <div>
                      <button type="button" className="text-action" onClick={() => updateValue(field.key, options.map((option) => String(option.value)))} disabled={controlsDisabled || options.length === 0 || (Array.isArray(value) && value.length === options.length)}>全选</button>
                      <button type="button" className="text-action" onClick={() => updateValue(field.key, [])} disabled={controlsDisabled || !Array.isArray(value) || value.length === 0}>清空</button>
                    </div>
                  </div>
                  <div className="guided-checkbox-list" role="group" aria-label={field.label}>
                    {options.map((option) => {
                      const optionValue = String(option.value)
                      const selected = Array.isArray(value) && value.includes(optionValue)
                      return (
                        <label key={optionValue} className={selected ? 'selected' : ''}>
                          <input
                            type="checkbox"
                            checked={selected}
                            disabled={controlsDisabled}
                            onChange={(event) => {
                              const current = Array.isArray(value) ? value : []
                              updateValue(field.key, event.target.checked
                                ? [...current, optionValue]
                                : current.filter((entry) => entry !== optionValue))
                            }}
                          />
                          <span><strong>{option.label}</strong><small>{option.description}</small></span>
                        </label>
                      )
                    })}
                  </div>
                  <p className={`guided-checkbox-application ${Array.isArray(value) && value.length ? '' : 'is-empty'}`}>
                    {Array.isArray(value) && value.length ? `下方通讯配置将同时应用到：${value.join('、')}` : '请至少选择一个接口。'}
                  </p>
                </div>
              ) : null}

              {field.recommendedValue !== null && field.recommendedValue !== undefined ? (
                <div className="guided-recommendation"><span>建议值：<strong>{displayConfirmationValue(field.recommendedValue)}</strong></span>{field.recommendationBasis ? <p>{field.recommendationBasis}</p> : null}</div>
              ) : null}
            </section>
          )
        })}
      </div>

      {(isCrypto ? missingDisplayedRequired : missingRequired).length && !item.blocked ? <p className="guided-missing">请先完成：{(isCrypto ? missingDisplayedRequired : missingRequired).map((field) => field.label).join('、')}</p> : null}
      {localError ? <ErrorBanner message={localError} onClose={() => setLocalError('')} /> : null}
      {previewing ? <div className="confirmation-review is-loading" role="status"><SpinnerGap className="spin" size={18} /><span>正在生成待确认写入…</span></div> : null}
      {preview ? (
        <div className="confirmation-review" role="status" aria-label={`${item.moduleLabel || item.title}待确认写入`}>
          <div><strong>待确认写入</strong><p>{plainConfirmationSummary(preview.summary)}</p></div>
          <div className="confirmation-review-actions">
            <button className="secondary-button compact" type="button" onClick={() => setPreview(null)} disabled={committing}><ArrowLeft size={16} />返回修改</button>
            <button className="primary-button compact" type="button" onClick={commitPreview} disabled={committing}>{committing ? <SpinnerGap className="spin" size={17} /> : <Check size={17} />}确认写入</button>
          </div>
        </div>
      ) : null}
      {!preview && isCrypto ? (
        <div className="crypto-step-actions">
          <span>{readOnly ? '当前为只读复核，可来回查看三步配置。' : cryptoStep === 'deployment' ? '生成摘要只会预览，确认前不会写入 IR。' : '当前选择会保留，进入下一步不会写入 IR。'}</span>
          <div>
            {cryptoStepIndex > 0 ? <button className="secondary-button compact" type="button" onClick={() => changeCryptoStep(CRYPTO_CONFIRMATION_STEPS[cryptoStepIndex - 1].id)}><ArrowLeft size={16} />上一步</button> : null}
            {cryptoStepIndex < CRYPTO_CONFIRMATION_STEPS.length - 1 ? (
              <button className="primary-button compact" type="button" onClick={() => changeCryptoStep(CRYPTO_CONFIRMATION_STEPS[cryptoStepIndex + 1].id)} disabled={item.blocked || Boolean(missingDisplayedRequired.length)}>下一步<ArrowRight size={16} /></button>
            ) : !readOnly ? (
              <button className="primary-button compact" type="button" onClick={preparePreview} disabled={item.blocked || Boolean(missingRequired.length) || previewing || committing}><PencilSimple size={17} />生成待确认写入</button>
            ) : null}
          </div>
        </div>
      ) : null}
      {!preview && !readOnly && !isCrypto ? <div className="guided-module-action"><span>生成摘要只会预览，确认前不会写入 IR。</span><button className="primary-button compact" type="button" onClick={preparePreview} disabled={item.blocked || Boolean(missingRequired.length) || previewing || committing}><PencilSimple size={17} />{item.group === 'communications' ? `预览应用到 ${selectedCommunicationCodes.length} 个接口` : '生成待确认写入'}</button></div> : null}
    </section>
  )
}

function JsonForm({ value, propertyKey, path, onChange, readOnly = false }: { value: JsonValue; propertyKey: string; path: string; onChange: (value: JsonValue) => void; readOnly?: boolean }) {
  if (Array.isArray(value)) {
    const itemLabel = ARRAY_ITEM_LABELS[propertyKey] || PROPERTY_LABELS[propertyKey] || '条目'
    const recordList = value.some((item) => item !== null && typeof item === 'object' && !Array.isArray(item))
    const compactRecords = ['transactions', 'requestFields', 'responseFields', 'values', 'policies', 'keyReferences', 'communications', 'subFields'].includes(propertyKey)
    return (
      <div className={`array-editor ${recordList ? 'record-list' : 'primitive-list'} ${compactRecords ? 'compact-record-list' : ''}`} data-json-path={path} data-property-key={propertyKey} tabIndex={-1}>
        {value.length ? value.map((item, index) => (
          <div className="array-item" key={`${path}-${index}`}>
            <div className="array-item-head" data-json-path={`${path}.${index}`} tabIndex={-1}>
              <strong>{itemLabel} {index + 1}</strong>
              <div className="array-item-actions">
                {(propertyKey === 'requestFields' || propertyKey === 'responseFields') && item !== null && typeof item === 'object' && !Array.isArray(item)
                  ? <FieldRecordAddSelect value={item} onChange={(next) => onChange(value.map((current, itemIndex) => itemIndex === index ? next : current))} readOnly={readOnly} />
                  : null}
                <button className="icon-command small" onClick={() => onChange(value.filter((_, itemIndex) => itemIndex !== index))} title="删除此项" aria-label={`删除${itemLabel}第 ${index + 1} 项`} disabled={readOnly}><Trash size={16} /></button>
              </div>
            </div>
            <JsonForm value={item} propertyKey={propertyKey} path={`${path}.${index}`} onChange={(next) => onChange(value.map((current, itemIndex) => itemIndex === index ? next : current))} readOnly={readOnly} />
          </div>
        )) : <div className="form-empty">当前没有{itemLabel}。</div>}
        <button className="add-row" onClick={() => onChange([...value, newArrayItem(propertyKey)])} disabled={readOnly}><Plus size={16} />新增{itemLabel}</button>
      </div>
    )
  }

  if (value !== null && typeof value === 'object') {
    if (propertyKey === 'requestFields' || propertyKey === 'responseFields') {
      return <FieldRecordForm value={value} path={path} onChange={onChange} readOnly={readOnly} />
    }
    const entries = Object.entries(value)
    const available = optionalFields(value, propertyKey)
    return <div className="object-editor" data-json-path={path} data-property-key={propertyKey} tabIndex={-1}>
      {entries.map(([key, child]) => (
        <div className={`form-field ${child !== null && typeof child === 'object' ? 'nested' : ''}`} key={`${path}.${key}`} data-field-key={key} data-json-path={child === null || typeof child !== 'object' ? `${path}.${key}` : undefined} tabIndex={child === null || typeof child !== 'object' ? -1 : undefined}>
          <div className="field-label-row" data-json-path={child !== null && typeof child === 'object' ? `${path}.${key}` : undefined} tabIndex={child !== null && typeof child === 'object' ? -1 : undefined}>
            <label title={`${PROPERTY_LABELS[key] || key}（${key}）`}>{PROPERTY_LABELS[key] || key}<small>{key}</small></label>
            {OPTIONAL_KEYS.has(key) ? <button className="remove-field" type="button" onClick={() => {
              const next = { ...value }
              delete next[key]
              onChange(next)
            }} title={`删除${PROPERTY_LABELS[key] || key}`} aria-label={`删除${PROPERTY_LABELS[key] || key}`} disabled={readOnly}><X size={14} /></button> : null}
          </div>
          <JsonForm value={child} propertyKey={key} path={`${path}.${key}`} onChange={(next) => onChange({ ...value, [key]: next })} readOnly={readOnly} />
        </div>
      ))}
      {available.length ? <div className="optional-fields" aria-label="可添加字段">
        {available.map(([key, initial]) => <button type="button" key={`${path}.${key}`} onClick={() => onChange({ ...value, [key]: cloneJson(initial) })} disabled={readOnly}><Plus size={14} />添加{PROPERTY_LABELS[key] || key}</button>)}
      </div> : null}
    </div>
  }

  if (typeof value === 'boolean') {
    return <label className="toggle-field"><input type="checkbox" checked={value} onChange={(event) => onChange(event.target.checked)} disabled={readOnly} /><span aria-hidden="true" /><strong>{value ? '是' : '否'}</strong></label>
  }

  const options = ENUM_OPTIONS[propertyKey]
  if (options) {
    return <select value={String(value ?? '')} onChange={(event) => onChange(event.target.value)} disabled={readOnly}>{options.map((option) => <option value={option} key={option}>{PROPERTY_VALUE_LABELS[propertyKey]?.[option] || option}</option>)}</select>
  }

  if (NUMBER_KEYS.has(propertyKey) || typeof value === 'number') {
    return <input type="number" min={propertyKey === 'scale' ? 0 : 1} value={value === null ? '' : String(value)} onChange={(event) => onChange(event.target.value === '' ? null : Number(event.target.value))} disabled={readOnly} />
  }

  return <input type="text" value={String(value ?? '')} onChange={(event) => onChange(event.target.value)} disabled={readOnly} />
}

function fieldGenerationHints(value: JsonObject): string[] {
  const hints: string[] = []
  const typeValue = value.type !== null && typeof value.type === 'object' && !Array.isArray(value.type)
    ? value.type as JsonObject
    : {}
  const length = typeof typeValue.length === 'number' ? typeValue.length : Number(typeValue.length)
  const evidence = `${value.note ?? ''} ${value.description ?? ''} ${value.formatHint ?? ''} ${typeValue.documentType ?? ''}`
  if (['定长', '固定长度', '固定长'].some((marker) => evidence.includes(marker)) && length > 0) {
    const direction = evidence.includes('左补') ? '左补' : '右补'
    hints.push(`定长 ${length} 位（${direction}，生成补位逻辑）`)
  }
  if (Array.isArray(value.enumValues) && value.enumValues.length) {
    hints.push(`内联枚举 ${value.enumValues.length} 项，生成 @Pattern 取值约束`)
  }
  if (typeof value.requiredWhen === 'string' && value.requiredWhen.trim()) {
    hints.push(`条件必填：${value.requiredWhen.trim()}`)
  }
  return hints
}

function FieldRecordForm({ value, path, onChange, readOnly = false }: { value: JsonObject; path: string; onChange: (value: JsonValue) => void; readOnly?: boolean }) {
  const rawType = value.type
  const typeIsRecord = rawType !== null && typeof rawType === 'object' && !Array.isArray(rawType)
  const typeValue: JsonObject = typeIsRecord
    ? rawType as JsonObject
    : {}
  const knownTopLevelKeys = ['name', 'description', 'required', 'note', 'codeDimension', 'formatHint', 'requiredWhen', 'enumValues']
  const knownTypeKeys = ['documentType', 'targetType', 'length', 'precision', 'scale', 'itemType']
  const topLevelKeys = [
    ...knownTopLevelKeys,
    ...Object.keys(value).filter((key) => key !== 'type' && !knownTopLevelKeys.includes(key)),
  ]
  const typeKeys = [
    ...knownTypeKeys,
    ...Object.keys(typeValue).filter((key) => !knownTypeKeys.includes(key)),
  ]
  const updateTopLevel = (key: string, next: JsonValue) => onChange({ ...value, [key]: next })
  const updateType = (key: string, next: JsonValue) => onChange({ ...value, type: { ...typeValue, [key]: next } })
  const removeTopLevel = (key: string) => {
    const next = { ...value }
    delete next[key]
    onChange(next)
  }
  const removeType = (key: string) => {
    const nextType = { ...typeValue }
    delete nextType[key]
    onChange({ ...value, type: nextType })
  }

  return (
    <div className="field-record" data-json-path={path} tabIndex={-1}>
      {topLevelKeys.filter((key) => key in value).map((key) => {
        const child = value[key]
        const nested = child !== null && typeof child === 'object'
        return (
          <div className={`form-field compact-cell${nested ? ' nested' : ''}`} data-field-key={key} data-json-path={`${path}.${key}`} tabIndex={-1} key={`${path}.${key}`}>
            <div className="field-label-row">
              <label title={`${PROPERTY_LABELS[key] || key}（${key}）`}>{PROPERTY_LABELS[key] || key}<small>{key}</small></label>
              {OPTIONAL_KEYS.has(key) ? <button className="remove-field" type="button" onClick={() => removeTopLevel(key)} title={`删除${PROPERTY_LABELS[key] || key}`} aria-label={`删除${PROPERTY_LABELS[key] || key}`} disabled={readOnly}><X size={12} /></button> : null}
            </div>
            <JsonForm value={child} propertyKey={key} path={`${path}.${key}`} onChange={(next) => updateTopLevel(key, next)} readOnly={readOnly} />
          </div>
        )
      })}
      {'type' in value && !typeIsRecord ? (
        <div className="form-field compact-cell" data-field-key="type" data-json-path={`${path}.type`} tabIndex={-1}>
          <div className="field-label-row"><label>{PROPERTY_LABELS.type || 'type'}<small>type</small></label></div>
          <JsonForm value={value.type} propertyKey="type" path={`${path}.type`} onChange={(next) => updateTopLevel('type', next)} readOnly={readOnly} />
        </div>
      ) : null}
      {typeKeys.filter((key) => key in typeValue).map((key) => (
        <div className="form-field compact-cell" data-field-key={key} data-json-path={`${path}.type.${key}`} tabIndex={-1} key={`${path}.type.${key}`}>
          <div className="field-label-row">
            <label title={`${PROPERTY_LABELS[key] || key}（${key}）`}>{PROPERTY_LABELS[key] || key}<small>{key}</small></label>
            {OPTIONAL_KEYS.has(key) ? <button className="remove-field" type="button" onClick={() => removeType(key)} title={`删除${PROPERTY_LABELS[key] || key}`} aria-label={`删除${PROPERTY_LABELS[key] || key}`} disabled={readOnly}><X size={12} /></button> : null}
          </div>
          <JsonForm value={typeValue[key]} propertyKey={key} path={`${path}.type.${key}`} onChange={(next) => updateType(key, next)} readOnly={readOnly} />
        </div>
      ))}
      {fieldGenerationHints(value).length ? (
        <div className="field-generation-hints">
          {fieldGenerationHints(value).map((hint) => <span key={hint}>{hint}</span>)}
        </div>
      ) : null}
    </div>
  )
}

function FieldRecordAddSelect({ value, onChange, readOnly = false }: { value: JsonObject; onChange: (value: JsonValue) => void; readOnly?: boolean }) {
  const typeValue = value.type !== null && typeof value.type === 'object' && !Array.isArray(value.type)
    ? value.type
    : {}
  const options: Array<[string, string, JsonValue]> = [
    ...([['note', ''], ['codeDimension', ''], ['formatHint', '']] as Array<[string, JsonValue]>)
      .filter(([key]) => !(key in value))
      .map(([key, initial]) => ['top', key, initial] as [string, string, JsonValue]),
    ...([['length', 1], ['precision', 1], ['scale', 0]] as Array<[string, JsonValue]>)
      .filter(([key]) => !(key in typeValue))
      .map(([key, initial]) => ['type', key, initial] as [string, string, JsonValue]),
    ...(typeValue.targetType === 'ARRAY' && !('itemType' in typeValue)
      ? [['type', 'itemType', 'STRING'] as [string, string, JsonValue]]
      : []),
  ]
  if (!options.length) return null

  return (
    <select
      className="compact-add-fields"
      value=""
      aria-label="添加可选字段"
      title="添加可选字段"
      disabled={readOnly}
      onChange={(event) => {
        const [scope, key] = event.target.value.split(':')
        const candidate = options.find(([itemScope, itemKey]) => itemScope === scope && itemKey === key)
        if (!candidate) return
        if (scope === 'top') onChange({ ...value, [key]: cloneJson(candidate[2]) })
        else onChange({ ...value, type: { ...typeValue, [key]: cloneJson(candidate[2]) } })
      }}
    >
      <option value="">＋</option>
      {options.map(([scope, key]) => <option value={`${scope}:${key}`} key={`${scope}:${key}`}>添加{PROPERTY_LABELS[key] || key}</option>)}
    </select>
  )
}

export function WorkflowResults({ result, onReset, onBack }: { result: WorkflowResult; onReset: () => void; onBack: () => void }) {
  const summary = result.validationReport.summary || {}
  const checks = result.validationReport.checks || []
  const validationStatus = result.validationStatus || (result.validationPassed ? 'passed' : 'failed')
  const isPartial = validationStatus === 'partial'
  const skippedChecks = checks.filter((check) => check.status === 'skipped')
  const addedFiles = result.generatedFiles.filter((file) => file.changeType === 'ADDED' || !file.changeType)
  const modifiedFiles = result.generatedFiles.filter((file) => file.changeType === 'MODIFIED')
  const existingFiles = result.generatedFiles.filter((file) => file.changeType === 'EXISTING')
  const totalChecks = typeof summary.total === 'number' && Number.isFinite(summary.total) ? summary.total : checks.length
  const passedChecks = typeof summary.passed === 'number' && Number.isFinite(summary.passed) ? summary.passed : checks.filter((check) => check.passed).length
  const failedChecks = checks.filter((check) => (check.status ? check.status === 'failed' : !check.passed))
  const issueCount = failedChecks.reduce(
    (total, check) => total + Math.max(1, check.issues?.length || 0),
    0,
  ) || 1
  const [issuesOpen, setIssuesOpen] = useState(false)
  const titleRef = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    const previousOverflow = document.body.style.overflow
    const appShell = document.querySelector<HTMLElement>('.app-shell')
    const previousInert = appShell?.inert
    document.body.style.overflow = 'hidden'
    if (appShell) appShell.inert = true
    titleRef.current?.focus()
    return () => {
      document.body.style.overflow = previousOverflow
      if (appShell) appShell.inert = Boolean(previousInert)
    }
  }, [])

  useEffect(() => {
    if (!issuesOpen) return
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setIssuesOpen(false)
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [issuesOpen])

  return createPortal(
    <section className="results-workspace" role="dialog" aria-modal="true" aria-labelledby="results-title">
      <header className="results-toolbar">
        <div className="results-toolbar-leading">
          <BackStepButton onClick={onBack} label="查看已确认内容" />
          <div className={`results-status ${isPartial ? 'partial' : result.validationPassed ? 'passed' : 'failed'}`}>
            {result.validationPassed && !isPartial ? <CheckCircle size={21} weight="fill" /> : <Warning size={21} weight="fill" />}
            <div>
              <h2 id="results-title" ref={titleRef} tabIndex={-1}>{isPartial ? '工程已生成，部分检查已跳过' : result.validationPassed ? '工程生成与验证已完成' : '工程已生成，验证存在问题'}</h2>
              <span>{passedChecks}/{totalChecks} 项通过{skippedChecks.length ? `，${skippedChecks.length} 项跳过` : ''}，共生成 {result.generationAttempts} 次</span>
            </div>
          </div>
        </div>
        <div className="results-toolbar-actions">
          {result.downloads.project ? <a className="primary-button compact" href={result.downloads.project}><DownloadSimple size={17} />下载工程</a> : null}
          <button className="icon-command" type="button" onClick={onReset} title="关闭结果并开始新任务" aria-label="关闭结果并开始新任务">
            <ArrowClockwise size={18} />
          </button>
        </div>
      </header>

      <section className="generation-overview" aria-label="生成结果概览">
        <div className="generation-summary">
          <span className="section-kicker">Generation summary</span>
          <h3>{isPartial ? '已生成工程，但有检查项未执行（详见右侧验证列表）' : result.validationPassed ? '已生成可下载的接口适配工程' : '已生成工程，但需先处理验证问题'}</h3>
          <p>本次结果共包含 {result.generatedFiles.length} 个文件；新增 {addedFiles.length} 个，修改 {modifiedFiles.length} 个，保留 {existingFiles.length} 个。</p>
          <div className="generation-metrics" aria-label="文件变更统计">
            <span><strong>{result.generatedFiles.length}</strong>总文件</span>
            <span><strong>{addedFiles.length}</strong>新增</span>
            <span><strong>{modifiedFiles.length}</strong>修改</span>
            <span><strong>{existingFiles.length}</strong>保留</span>
          </div>
        </div>
        <div className="generation-validation">
          <header><strong>生成后验证</strong><span>{passedChecks}/{totalChecks} 通过</span></header>
          {checks.length ? <ValidationChecks checks={checks} /> : <p>验证报告未返回细分检查项。</p>}
        </div>
        <div className="generation-file-changes">
          <header><strong>本次文件变更</strong><span>{addedFiles.length + modifiedFiles.length}</span></header>
          {addedFiles.length ? <div className="file-change-group"><strong>新增 {addedFiles.length}</strong><ul>{addedFiles.map((file) => <li key={file.path}><FileCode size={14} /><span>{file.path}</span></li>)}</ul></div> : null}
          {modifiedFiles.length ? <div className="file-change-group"><strong>修改 {modifiedFiles.length}</strong><ul>{modifiedFiles.map((file) => <li key={file.path}><PencilSimple size={14} /><span>{file.path}</span></li>)}</ul></div> : null}
          {!addedFiles.length && !modifiedFiles.length ? <p>本次没有新增或修改文件。</p> : null}
        </div>
      </section>

      <main className="results-source">
        <Suspense fallback={<div className="code-preview-loading"><SpinnerGap className="spin" size={22} /><span>正在加载代码预览</span></div>}>
          <CodePreview taskId={result.taskId} files={result.generatedFiles} fill />
        </Suspense>
      </main>

      <footer className="results-footer">
        <div className="results-meta">
          <span>工程内 {result.generatedFiles.length} 个文件</span>
          {result.automaticDefaults?.length ? (
            <details className="automatic-defaults-popover">
              <summary>系统自动补全 {result.automaticDefaults.length} 项</summary>
              <div><ul>{result.automaticDefaults.map((item) => <li key={item}>{item}</li>)}</ul></div>
            </details>
          ) : null}
        </div>
        <div className="results-report-links">
          {result.downloads.workflowReport ? <a href={result.downloads.workflowReport}>工作流报告</a> : null}
          {result.downloads.validationReport ? <a href={result.downloads.validationReport}>验证报告</a> : null}
        </div>
      </footer>

      {!result.validationPassed ? (
        <div className="validation-issues-dock">
          {issuesOpen ? (
            <aside id="validation-issues-panel" className="validation-issues-panel" role="dialog" aria-modal="false" aria-labelledby="validation-issues-title">
              <header>
                <div><Warning size={18} weight="fill" /><strong id="validation-issues-title">验证问题</strong><span>{issueCount}</span></div>
                <button type="button" onClick={() => setIssuesOpen(false)} aria-label="收起验证问题" title="收起验证问题"><X size={16} /></button>
              </header>
              <div className="validation-issues-body">
                {failedChecks.length ? <ValidationChecks checks={failedChecks} /> : (
                  <p>验证未通过，但报告没有返回细分检查项，请打开验证报告查看详情。</p>
                )}
              </div>
            </aside>
          ) : null}
          <button
            type="button"
            className="validation-issues-trigger"
            onClick={() => setIssuesOpen((current) => !current)}
            aria-expanded={issuesOpen}
            aria-controls="validation-issues-panel"
            aria-label={`查看 ${issueCount} 个验证问题`}
            title="查看验证问题"
          >
            <Warning size={20} weight="fill" />
            <span>{issueCount}</span>
          </button>
        </div>
      ) : null}
    </section>,
    document.body,
  )
}

export function DistillerWorkspace() {
  const [file, setFile] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [viewStep, setViewStep] = useState<1 | 2 | 3>(1)
  const viewStepRef = useRef<1 | 2 | 3>(1)
  const [error, setError] = useState('')
  const [result, setResult] = useState<DistillerResult | null>(null)
  const [analysisJob, setAnalysisJob] = useState<AnalysisJob<DistillerResult> | null>(null)

  const reset = () => {
    setFile(null)
    setError('')
    setResult(null)
    setAnalysisJob(null)
    viewStepRef.current = 1
    setViewStep(1)
  }

  const navigateTo = (step: 1 | 2 | 3) => {
    viewStepRef.current = step
    setViewStep(step)
  }

  const changeFile = (next: File | null) => {
    setFile(next)
    setError('')
    setResult(null)
    setAnalysisJob(null)
  }

  const analyze = async () => {
    if (!file || busy) return
    setBusy(true); setError(''); setResult(null); setAnalysisJob(null); navigateTo(2)
    try {
      const response = await runAnalysisJob<DistillerResult>('/api/distiller/jobs', uploadForm(file, 'archive'), setAnalysisJob)
      setResult(response)
      if (viewStepRef.current === 2) navigateTo(3)
    }
    catch (requestError) { setError((requestError as Error).message) }
    finally { setBusy(false) }
  }

  return (
    <section className="workspace flow-workspace" aria-labelledby="distiller-title">
      <div className="workspace-heading"><div><span className="section-kicker">Project distiller</span><h1 id="distiller-title">蒸馏 Java 工程骨架</h1><p>识别七层结构、交叉核验类职责，并输出可复用骨架模板。</p></div>{result ? <button className="icon-command" onClick={reset} title="重新开始" aria-label="重新开始"><ArrowClockwise size={19} /></button> : null}</div>
      <WorkflowSteps
        steps={DISTILLER_STEPS}
        active={viewStep}
        completedThrough={result ? 3 : busy ? 1 : 0}
        errorStep={error ? 2 : 0}
        onStep={(step) => {
          if (step === 1) navigateTo(1)
          if (step === 2 && (busy || result)) navigateTo(2)
          if (step === 3 && result) navigateTo(3)
        }}
      />
      <div className="flow-stage" data-step={viewStep}>
        {viewStep === 1 ? (
          <section className="step-panel">
            <StepPanelHeading number="01" title="上传项目源码" description="上传 ZIP 后执行 Depends 分析、AI 解读与规则交叉核验。" />
            <div className="step-panel-body">
              <Dropzone accept=".zip" file={file} onFile={changeFile} disabled={busy} label="Java 项目" hint="ZIP" />
              {error ? <ErrorBanner message={error} onClose={() => setError('')} /> : null}
            </div>
            <StepFooter note={busy ? '分析仍在后台继续，可返回分析步骤查看进度。' : file ? `已选择 ${file.name}` : '源码只在独立分析目录中解压。'} onNext={analyze} nextLabel={busy ? '正在分析' : error ? '重新分析' : '开始分析'} nextDisabled={!file || busy} loading={busy} />
          </section>
        ) : null}
        {viewStep === 2 ? (
          <section className="step-panel analysis-step-panel">
            <StepPanelHeading number="02" title={busy ? '正在分析工程结构' : '工程结构分析已完成'} description="依赖、调用链、类职责与七层位置正在交叉核验。" onBack={() => navigateTo(1)} />
            <div className="step-panel-body">
              {busy ? (analysisJob ? <ProcessWaterfall job={analysisJob} /> : <DistillerLoading />) : result ? <StatusLine type="success">分析已完成，可前往结果页。</StatusLine> : <StatusLine type="warning">本次分析未完成。</StatusLine>}
            </div>
            <StepFooter note={busy ? '分析会在后台继续，返回上一步不会中断。' : '结果已保留。'} onNext={() => navigateTo(3)} nextLabel="查看结果" nextDisabled={!result} loading={busy} />
          </section>
        ) : null}
        {viewStep === 3 && result ? <DistillerResults result={result} onReset={reset} onBack={() => navigateTo(2)} /> : null}
      </div>
    </section>
  )
}

function DistillerResults({ result, onReset, onBack }: { result: DistillerResult; onReset: () => void; onBack: () => void }) {
  const title = useRef<HTMLHeadingElement>(null)
  const layerEntries = Object.entries(result.summary.layerCounts || {})

  useEffect(() => {
    title.current?.focus()
  }, [])

  return (
    <section className="results distiller-results">
      <div className="results-heading"><div className="results-heading-leading"><BackStepButton onClick={onBack} label="返回分析过程" /><div><span className="section-kicker">Analysis complete</span><h2 ref={title} tabIndex={-1}>{result.projectName}</h2></div></div><div className="download-row">{Object.entries(result.downloads).map(([name, url]) => url ? <a key={name} className={name === 'template' ? 'primary-button' : 'secondary-button'} href={url}><DownloadSimple size={17} />{name === 'template' ? '骨架模板' : name === 'markdown' ? '完整报告' : 'JSON'}</a> : null)}</div></div>
      {result.warnings.map((warning) => <StatusLine type="warning" key={warning}>{warning}</StatusLine>)}
      <div className="metric-strip">
        <Metric value={result.summary.totalClasses} label="生产类总数" />
        <Metric value={result.summary.highConfidenceClasses} label="高置信度" />
        <Metric value={result.summary.reviewClasses} label="建议复核" />
        <Metric value={result.summary.undeterminedClasses} label="规则未判断" />
      </div>
      {layerEntries.length ? <div className="layer-summary" aria-label="七层分布">{layerEntries.map(([layer, count]) => <span key={layer}><strong>{count}</strong>{layer}</span>)}</div> : null}
      {result.projectInsights ? <DistillerInsights insights={result.projectInsights} interpretation={result.interpretation} /> : <StatusLine type="warning">本次结果没有返回项目解读结构，请重新分析工程。</StatusLine>}
      <details className="class-review-details">
        <summary>逐类交叉核验明细（{result.rows.length}）</summary>
        <div><DataTable headers={['类名', 'AI 初步判断', '规则核验判断', '交叉核验状态', '人工标注']} rows={result.rows} /></div>
      </details>
      <button className="text-action restart" onClick={onReset}><ArrowClockwise size={17} />分析另一个工程</button>
    </section>
  )
}

function Dropzone({ accept, file, onFile, disabled, label, hint }: { accept: string; file: File | null; onFile: (file: File | null) => void; disabled?: boolean; label: string; hint: string }) {
  const input = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const choose = (files: FileList | null) => { if (files?.[0]) onFile(files[0]) }
  return (
    <div className={`dropzone ${dragging ? 'dragging' : ''} ${disabled ? 'disabled' : ''}`} onDragOver={(event) => { event.preventDefault(); if (!disabled) setDragging(true) }} onDragLeave={() => setDragging(false)} onDrop={(event) => { event.preventDefault(); setDragging(false); if (!disabled) choose(event.dataTransfer.files) }}>
      <input ref={input} type="file" accept={accept} hidden disabled={disabled} onChange={(event) => choose(event.target.files)} />
      <div className="file-icon">{accept === '.zip' ? <FileArchive size={27} /> : <FileArrowUp size={27} />}</div>
      <div><strong>{file ? file.name : `拖放${label}到此处`}</strong><span>{file ? formatBytes(file.size) : `${hint}，或从本机选择文件`}</span></div>
      {file ? <button className="icon-command small" onClick={() => onFile(null)} disabled={disabled} aria-label="移除文件" title="移除文件"><X size={17} /></button> : <button className="secondary-button compact" onClick={() => input.current?.click()} disabled={disabled}><UploadSimple size={17} />选择文件</button>}
    </div>
  )
}

function BackStepButton({ onClick, label }: { onClick: () => void; label: string }) {
  return <button type="button" className="step-back-button" onClick={onClick} aria-label={label} title={label}><ArrowLeft size={19} /></button>
}

function StepPanelHeading({ number, title, description, onBack }: { number: string; title: string; description: string; onBack?: () => void }) {
  return <header className={`step-panel-heading ${onBack ? 'has-back' : ''}`}>{onBack ? <BackStepButton onClick={onBack} label="返回上一步" /> : null}<span>{number}</span><div><h2>{title}</h2><p>{description}</p></div></header>
}

function StepFooter({ note, onBack, onNext, nextLabel, nextDisabled, loading }: {
  note: string
  onBack?: () => void
  onNext: () => void
  nextLabel: string
  nextDisabled?: boolean
  loading?: boolean
}) {
  return <footer className="step-footer"><span>{note}</span><div>{onBack ? <button className="secondary-button" onClick={onBack}><ArrowLeft size={17} />返回</button> : null}<button className="primary-button" onClick={onNext} disabled={nextDisabled}>{loading ? <SpinnerGap className="spin" size={18} /> : <ArrowRight size={17} />}{nextLabel}</button></div></footer>
}

function WorkflowSteps({ steps, active, completedThrough, errorStep = 0, onStep, isStepAvailable, skippedSteps = [] }: {
  steps: string[][]
  active: number
  completedThrough: number
  errorStep?: number
  onStep?: (step: number) => void
  isStepAvailable?: (step: number) => boolean
  skippedSteps?: number[]
}) {
  const list = useRef<HTMLOListElement>(null)

  useEffect(() => {
    const current = list.current?.querySelector<HTMLElement>('[aria-current="step"]')
    current?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest', inline: 'center' })
  }, [active])

  return <ol ref={list} className="workflow-steps" aria-label="工作流步骤">{steps.map(([name, description], index) => {
    const number = index + 1
    const skipped = skippedSteps.includes(number)
    const done = !skipped && number <= completedThrough
    const current = number === active
    const available = isStepAvailable ? isStepAvailable(number) : (number <= completedThrough + 1 || current)
    const clickable = Boolean(onStep) && available && !skipped
    return <li key={name} className={`${done ? 'done' : ''} ${current ? 'current' : ''} ${skipped ? 'skipped' : ''} ${number === errorStep ? 'error' : ''}`} aria-current={current ? 'step' : undefined}>
      <button type="button" onClick={() => clickable && onStep?.(number)} disabled={!clickable} aria-label={`步骤 ${number}：${name}`}>
        <span>{done ? <Check size={15} weight="bold" /> : skipped ? '−' : number}</span><div><strong>{name}</strong><small>{skipped ? '当前模式跳过' : description}</small></div><ArrowRight className="step-arrow" size={16} aria-hidden="true" />
      </button>
    </li>
  })}</ol>
}

function WorkflowLoading({ phase, error = false, events, onBack }: { phase: Phase; error?: boolean; events?: AnalysisEvent[]; onBack?: () => void }) {
  if (error) return <StatusLine type="warning">接口规范提取未完成，请查看错误信息并重新分析。</StatusLine>
  return <section className="loading-panel">{onBack ? <div className="loading-panel-back"><BackStepButton onClick={onBack} label="返回上一步" /><span>可返回查看已确认内容，后台任务会继续。</span></div> : null}{phase === 'running' && events?.length ? <ProcessWaterfall events={events} status="running" title="生成验证流程" description="按预设流程展示处理步骤，不代表后端实时进度；实际结果以验证报告为准" ariaLabel="生成验证流程步骤" processOnly /> : <><div className="loading-copy"><SpinnerGap className="spin" size={22} /><div><strong>{phase === 'extracting' ? '正在理解接口规范' : '正在生成并验证工程'}</strong><span>{phase === 'extracting' ? '模型将分别提取交易、字段、码值、加解密和通讯信息。' : '后端正在执行决策、模板生成、javac 编译与 IR 落地检查。'}</span></div></div><div className="skeleton-lines"><i /><i /><i /></div></>}</section>
}

function ExtractionFailureDetails({ session }: { session: AgentSession }) {
  const pending = Array.isArray(session.pendingConfirmations) ? session.pendingConfirmations : []
  const reported = Array.isArray(session.extractionError?.items) ? session.extractionError.items : []
  const items = reported.length ? reported : pending.filter((item) => item?.taskId !== 'crossGroupValidation')
  return <section className="extraction-error-details" aria-label="提取失败详情">
    <div className="extraction-error-details-heading"><strong>{session.extractionError?.message || '提取没有形成可校对的交易清单。'}</strong><span>下面是本次提取实际失败的任务和最后一次校验原因。</span></div>
    {items.length ? <ul>{items.map((item, index) => <li key={`${typeof item?.taskId === 'string' ? item.taskId : 'task'}-${index}`}><strong>{typeof item?.taskId === 'string' && item.taskId ? item.taskId : '未命名任务'}</strong><span>{typeof item?.reason === 'string' && item.reason ? item.reason : '未返回具体原因'}</span><small>已尝试 {typeof item?.attempts === 'number' ? item.attempts : 0} 次</small></li>)}</ul> : <p>后端没有返回更具体的失败原因，请查看服务端日志。</p>}
  </section>
}

function projectAnalysisEvents<T>(job: AnalysisJob<T>): AnalysisEvent[] {
  const visible = PROJECT_ANALYSIS_TRACE.filter((step) => step.at <= job.progress)
  const steps = visible.length ? visible : PROJECT_ANALYSIS_TRACE.slice(0, 1)
  return steps.map((step, index) => {
    const isLast = index === steps.length - 1
    const eventStatus: AnalysisEvent['status'] = isLast && job.status === 'error'
      ? 'error'
      : job.status === 'complete' || !isLast
        ? 'complete'
        : 'active'
    return {
      seq: index + 1,
      stage: step.stage,
      progress: isLast ? job.progress : PROJECT_ANALYSIS_TRACE[index + 1]?.at ?? step.at,
      message: step.title,
      detail: step.detail,
      status: eventStatus,
    }
  })
}

export function ProcessWaterfall<T>({ job, events, status = 'running', title = 'AI 分析过程', description = '展示系统采用的分析步骤、判断线索与核验过程', ariaLabel = 'AI 分析过程', processOnly = false }: {
  job?: AnalysisJob<T>
  events?: AnalysisEvent[]
  status?: AnalysisJob<T>['status']
  title?: string
  description?: string
  ariaLabel?: string
  processOnly?: boolean
}) {
  const list = useRef<HTMLOListElement>(null)
  const renderedEvents = job ? projectAnalysisEvents(job) : events?.length ? events : [{
    seq: 1,
    stage: 'prepare',
    progress: 0.01,
    message: '正在建立分析作业',
    detail: '确认输入内容和分析范围，准备进入结构化处理流程。',
    status: 'active' as const,
  }]
  const currentStatus = job?.status || status
  const progress = job?.progress ?? renderedEvents[renderedEvents.length - 1]?.progress ?? 0

  useEffect(() => {
    const latest = list.current?.lastElementChild as HTMLElement | null
    latest?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' })
  }, [renderedEvents.length])

  return (
    <section className="process-waterfall" aria-live="polite" aria-label={ariaLabel}>
      <header>
        <div>
          {currentStatus === 'error' ? <Warning size={20} weight="fill" /> : <Code size={20} weight="duotone" />}
          <div>
            <strong>{title}</strong>
            <span>{description}</span>
          </div>
        </div>
        {!processOnly ? <div className="waterfall-progress">
          <strong>{Math.round(progress * 100)}%</strong>
          {job?.estimatedRemainingSeconds != null && currentStatus === 'running' ? <span>约 {job.estimatedRemainingSeconds} 秒</span> : null}
        </div> : null}
      </header>
      <ol ref={list}>
        {renderedEvents.map((event, index) => (
          <li key={`${event.seq}-${event.stage || index}`} className={event.status}>
            <span className="waterfall-marker">
              {event.status === 'complete' ? <Check size={13} weight="bold" /> : event.status === 'error' ? <Warning size={13} weight="fill" /> : <SpinnerGap className="spin" size={14} />}
            </span>
            <div>
              <strong>{event.message}</strong>
              <span className="waterfall-detail">{event.detail || '正在结合当前输入整理结构化证据，并为下一阶段准备可核验结果。'}</span>
              <span className="waterfall-state">{processOnly ? (event.status === 'complete' ? '流程步骤' : '当前展示') : event.status === 'complete' ? '阶段完成' : event.status === 'error' ? '处理失败' : '正在分析'}</span>
            </div>
            {!processOnly ? <small>{Math.round(event.progress * 100)}%</small> : null}
          </li>
        ))}
      </ol>
    </section>
  )
}

function DistillerLoading() {
  return <section className="loading-panel"><div className="loading-copy"><SpinnerGap className="spin" size={22} /><div><strong>正在分析 Java 工程</strong><span>Depends 构建依赖图后，AI 与规则系统会逐类交叉核验。</span></div></div><div className="table-skeleton">{Array.from({ length: 4 }).map((_, index) => <i key={index} />)}</div></section>
}

const VALIDATION_CHECK_LABELS: Record<string, string> = {
  blueprint_contract: '生成蓝图契约',
  change_integrity: '文件变更完整性',
  blueprint_artifacts: '生成产物内容',
  key_literals: '密钥字面量扫描',
  compile: '整工程编译与测试',
}

function ValidationChecks({ checks }: { checks: NonNullable<WorkflowResult['validationReport']['checks']> }) {
  return (
    <div className="validation-list">
      {checks.map((check) => {
        const skipped = check.status === 'skipped'
        const passed = !skipped && Boolean(check.passed)
        const skippedReason = typeof check.details?.skipped === 'string' ? check.details.skipped : '检查已跳过'
        return (
          <div key={check.id || check.name} className={skipped ? 'skip' : passed ? 'pass' : 'fail'}>
            {passed ? <CheckCircle size={20} weight="fill" /> : <Warning size={20} weight="fill" />}
            <div>
              <strong>{check.name || (check.id ? VALIDATION_CHECK_LABELS[check.id] : '') || check.id}</strong>
              {skipped ? <span>已跳过：{skippedReason}</span> : check.issues?.length ? <span>{check.issues.map((item) => item.message).filter(Boolean).join('；')}</span> : <span>{passed ? '检查通过' : '检查未通过，报告未返回问题详情'}</span>}
            </div>
          </div>
        )
      })}
    </div>
  )
}

const ACTIONABLE_CONSISTENCY_CODES = new Set([
  'FIELD_DECLARATION_CONFLICT',
  'FIELD_DIRECTION_MISMATCH',
  'FIELD_LENGTH_EXCEEDED',
  'CODE_VALUE_NOT_DECLARED',
])

function ConsistencyTable({ rows }: { rows: Record<string, unknown>[] }) {
  const actionableRows = rows.filter((row) => (
    row.severity === 'ERROR'
    && row.status === '待处理'
    && ACTIONABLE_CONSISTENCY_CODES.has(String(row.code || ''))
  ))
  const rendered = actionableRows.map((row) => [String(row.transactionCode || ''), String(row.direction || ''), String(row.jsonPath || ''), String(row.message || ''), String(row.severity || ''), String(row.status || '')])
  return (
    <details className={`consistency-panel ${rendered.length ? 'has-errors' : 'is-empty'}`}>
      <summary>协议一致性核查（{rendered.length}）</summary>
      <div className="consistency-panel-body">
        <p>这里只核对字段声明与报文样例之间可直接判定的明显错误，不包含占位样例提示或语义候选项。</p>
        {rendered.length ? (
          <DataTable headers={['交易', '方向', 'JSON 路径', '问题说明', '级别', '状态']} rows={rendered} />
        ) : (
          <div className="consistency-empty"><CheckCircle size={18} weight="fill" /><span>当前没有不一致的需要核对的内容</span></div>
        )}
      </div>
    </details>
  )
}

function DataTable({ headers, rows, editable, onChange }: { headers: string[]; rows: Array<Array<string | number>>; editable?: boolean; onChange?: (row: number, column: number, value: string) => void }) {
  return <div className="table-scroll"><table><thead><tr>{headers.map((header) => <th key={header}>{header}</th>)}</tr></thead><tbody>{rows.length ? rows.map((row, rowIndex) => <tr key={rowIndex}>{headers.map((_, columnIndex) => <td key={columnIndex}>{editable ? <input value={String(row[columnIndex] ?? '')} onChange={(event) => onChange?.(rowIndex, columnIndex, event.target.value)} aria-label={`${headers[columnIndex]}，第 ${rowIndex + 1} 行`} /> : String(row[columnIndex] ?? '')}</td>)}</tr>) : <tr><td colSpan={headers.length} className="empty-cell">暂无数据</td></tr>}</tbody></table></div>
}

function Metric({ value, label }: { value: number; label: string }) { return <div className="metric"><strong>{value}</strong><span>{label}</span></div> }
function StatusLine({ type, children }: { type: 'success' | 'info' | 'warning'; children: React.ReactNode }) { return <div className={`status-line ${type}`}>{type === 'success' ? <CheckCircle size={19} weight="fill" /> : type === 'warning' ? <Warning size={19} weight="fill" /> : <Info size={19} weight="fill" />}<span>{children}</span></div> }
function ErrorBanner({ message, onClose }: { message: string; onClose?: () => void }) { return <div className="error-banner" role="alert"><Warning size={20} weight="fill" /><div><strong>操作未完成</strong><span>{message}</span></div>{onClose ? <button onClick={onClose} aria-label="关闭错误提示"><X size={17} /></button> : null}</div> }
function PageSkeleton() { return <div className="page-skeleton"><i /><i /><i /><i /></div> }
function stripMarkdown(value: string) { return value.replace(/\*\*/g, '').replace(/`/g, '').trim() }
function formatBytes(bytes: number) { if (bytes < 1024) return `${bytes} B`; if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`; return `${(bytes / 1024 / 1024).toFixed(1)} MB` }

export default App
