import {
  ArrowRight,
  CheckCircle,
  Code,
  FolderOpen,
  Info,
  Plus,
  Warning,
} from '@phosphor-icons/react'

export type InsightStatus = 'DETERMINED' | 'PARTIAL' | 'UNDETERMINED'

type InsightSection = {
  status: InsightStatus
  summary: string
  evidence: string[]
}

type SkeletonModule = {
  key: string
  name: string
  path: string
  role: string
  status: InsightStatus
}

type SkeletonLayer = {
  key: string
  label: string
  moduleKeys: string[]
  packageRoots: Array<{
    moduleKey: string
    package: string
    exemplars: string[]
  }>
  preferredGenerationPackage: string
  status: InsightStatus
}

type SkeletonExtensionPoint = {
  id: string
  name: string
  layer: string
  moduleKey: string
  package: string
  contractType: string
  contract: string
  description: string
  status: InsightStatus
}

type SkeletonUnresolved = {
  id: string
  fieldPath: string
  description: string
  candidates: string[]
}

type ArchitectureNode = {
  id: string
  type: 'MODULE' | 'LAYER' | 'EXTENSION_POINT'
  label: string
  detail: string
  status: InsightStatus
}

type ArchitectureRelation = {
  id: string
  source: string
  target: string
  type: string
  label: string
  evidence: string
}

export type ProjectInsights = {
  purpose: InsightSection
  extractableSkeleton: {
    status: InsightStatus
    summary: string
    modules: SkeletonModule[]
    layers: SkeletonLayer[]
    extensionPoints: SkeletonExtensionPoint[]
    unresolved: SkeletonUnresolved[]
  }
  extractionReasons: Array<{
    subject: string
    reason: string
    evidenceType: string
  }>
  architecture: {
    nodes: ArchitectureNode[]
    relations: ArchitectureRelation[]
  }
}

const UNKNOWN = '无法判断'

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
}

function text(value: unknown): string {
  return typeof value === 'string' && value.trim() ? value.trim() : UNKNOWN
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string' && Boolean(item.trim())) : []
}

function records(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value) ? value.map(record).filter((item) => Object.keys(item).length > 0) : []
}

function status(value: unknown): InsightStatus {
  return value === 'DETERMINED' || value === 'PARTIAL' || value === 'UNDETERMINED' ? value : 'UNDETERMINED'
}

function normalizeProjectInsights(value: unknown): ProjectInsights {
  const source = record(value)
  const purpose = record(source.purpose)
  const skeleton = record(source.extractableSkeleton)
  const architecture = record(source.architecture)
  const modules = records(skeleton.modules).map((item, index) => ({
    key: text(item.key) === UNKNOWN ? `module-${index + 1}` : text(item.key),
    name: text(item.name),
    path: text(item.path),
    role: text(item.role),
    status: status(item.status),
  }))
  const layers = records(skeleton.layers).map((item, index) => ({
    key: text(item.key) === UNKNOWN ? `layer-${index + 1}` : text(item.key),
    label: text(item.label),
    moduleKeys: strings(item.moduleKeys),
    packageRoots: records(item.packageRoots).map((root) => ({
      moduleKey: text(root.moduleKey),
      package: text(root.package),
      exemplars: strings(root.exemplars),
    })),
    preferredGenerationPackage: text(item.preferredGenerationPackage),
    status: status(item.status),
  }))
  const extensionPoints = records(skeleton.extensionPoints).map((item, index) => ({
    id: text(item.id) === UNKNOWN ? `extension-${index + 1}` : text(item.id),
    name: text(item.name),
    layer: text(item.layer),
    moduleKey: text(item.moduleKey),
    package: text(item.package),
    contractType: text(item.contractType),
    contract: text(item.contract),
    description: text(item.description),
    status: status(item.status),
  }))
  const unresolved = records(skeleton.unresolved).map((item, index) => ({
    id: text(item.id) === UNKNOWN ? `unresolved-${index + 1}` : text(item.id),
    fieldPath: text(item.fieldPath),
    description: text(item.description),
    candidates: strings(item.candidates),
  }))
  const nodeTypes = new Set<ArchitectureNode['type']>(['MODULE', 'LAYER', 'EXTENSION_POINT'])
  const nodes = records(architecture.nodes).flatMap((item, index) => {
    const type = nodeTypes.has(item.type as ArchitectureNode['type']) ? item.type as ArchitectureNode['type'] : null
    if (!type) return []
    return [{
      id: text(item.id) === UNKNOWN ? `node-${index + 1}` : text(item.id),
      type,
      label: text(item.label),
      detail: text(item.detail),
      status: status(item.status),
    }]
  })
  const relations = records(architecture.relations).map((item, index) => ({
    id: text(item.id) === UNKNOWN ? `relation-${index + 1}` : text(item.id),
    source: text(item.source),
    target: text(item.target),
    type: text(item.type),
    label: text(item.label),
    evidence: text(item.evidence),
  }))

  return {
    purpose: {
      status: status(purpose.status),
      summary: text(purpose.summary),
      evidence: strings(purpose.evidence),
    },
    extractableSkeleton: {
      status: status(skeleton.status),
      summary: text(skeleton.summary),
      modules,
      layers,
      extensionPoints,
      unresolved,
    },
    extractionReasons: records(source.extractionReasons).map((item) => ({
      subject: text(item.subject),
      reason: text(item.reason),
      evidenceType: text(item.evidenceType),
    })),
    architecture: { nodes, relations },
  }
}

const STATUS_COPY: Record<InsightStatus, { label: string; icon: typeof CheckCircle }> = {
  DETERMINED: { label: '证据明确', icon: CheckCircle },
  PARTIAL: { label: '部分可判定', icon: Info },
  UNDETERMINED: { label: '无法判断', icon: Warning },
}

const NODE_GROUPS: Array<{
  type: ArchitectureNode['type']
  label: string
  description: string
}> = [
  { type: 'MODULE', label: '原工程模块', description: '来自构建文件的模块边界' },
  { type: 'LAYER', label: '可复用分层', description: '由包路径和逐类职责核验归纳' },
  { type: 'EXTENSION_POINT', label: '项目变化点', description: '换项目时需要实现或调整的契约' },
]

function StatusBadge({ status }: { status: InsightStatus }) {
  const value = STATUS_COPY[status] || STATUS_COPY.UNDETERMINED
  const Icon = value.icon
  return <span className={`insight-status ${status.toLowerCase()}`}><Icon size={14} weight="fill" />{value.label}</span>
}

function ArchitectureMap({ nodes, relations }: ProjectInsights['architecture']) {
  const nodesById = new Map(nodes.map((node) => [node.id, node]))
  const populatedGroups = NODE_GROUPS.filter((group) => nodes.some((node) => node.type === group.type))

  return (
    <section className="insight-band architecture-band" aria-labelledby="architecture-title">
      <header className="insight-band-heading">
        <div><span>04</span><div><h3 id="architecture-title">骨架设计图</h3><p>分开展示模块、分层和可变扩展点，关系只来自骨架模板中的显式绑定。</p></div></div>
        <span>{nodes.length} 个节点 / {relations.length} 条关系</span>
      </header>

      {nodes.length ? (
        <div className="architecture-map" role="region" tabIndex={0} aria-label={`骨架架构图，包含 ${nodes.length} 个节点和 ${relations.length} 条关系`}>
          {populatedGroups.map((group, groupIndex) => {
            const groupNodes = nodes.filter((node) => node.type === group.type)
            return (
              <section className="architecture-lane" key={group.type} aria-labelledby={`architecture-${group.type.toLowerCase()}`}>
                <div className="architecture-lane-label"><strong id={`architecture-${group.type.toLowerCase()}`}>{group.label}</strong><span>{group.description}</span></div>
                <ul className="architecture-node-list">
                  {groupNodes.map((node) => (
                    <li key={node.id}>
                      <article className={`architecture-node ${node.type.toLowerCase()}`}>
                        {node.type === 'MODULE' ? <FolderOpen size={17} /> : node.type === 'LAYER' ? <Code size={17} /> : <Plus size={17} />}
                        <div><strong>{node.label}</strong><span>{node.detail}</span></div>
                      </article>
                    </li>
                  ))}
                </ul>
                {groupIndex < populatedGroups.length - 1 ? <div className="architecture-lane-arrow" aria-hidden="true"><ArrowRight size={18} /></div> : null}
              </section>
            )
          })}
        </div>
      ) : <div className="insight-empty"><Warning size={18} weight="fill" /><span>当前分析产物没有可用的架构节点，无法生成骨架设计图。</span></div>}

      {relations.length ? (
        <details className="architecture-relations">
          <summary>查看全部关系与依据（{relations.length}）</summary>
          <ol>
            {relations.map((relation) => (
              <li key={relation.id}>
                <div>
                  <strong>{nodesById.get(relation.source)?.label || relation.source}</strong>
                  <span>{relation.label}</span>
                  <ArrowRight size={15} aria-hidden="true" />
                  <strong>{nodesById.get(relation.target)?.label || relation.target}</strong>
                </div>
                <p>{relation.evidence}</p>
              </li>
            ))}
          </ol>
        </details>
      ) : null}
    </section>
  )
}

export function DistillerInsights({ insights, interpretation }: { insights: ProjectInsights; interpretation?: string }) {
  const normalizedInsights = normalizeProjectInsights(insights)
  const skeleton = normalizedInsights.extractableSkeleton
  return (
    <div className="distiller-insights">
      <section className="insight-band project-purpose" aria-labelledby="purpose-title">
        <header className="insight-band-heading">
          <div><span>01</span><div><h3 id="purpose-title">原项目是做什么的</h3><p>业务用途与技术结构分开表达，不根据项目名称推测业务。</p></div></div>
          <StatusBadge status={normalizedInsights.purpose.status} />
        </header>
        <div className="purpose-layout">
          <div className="purpose-summary"><strong>结论</strong><p>{normalizedInsights.purpose.summary}</p></div>
          <div className="purpose-evidence"><strong>结构事实</strong>{normalizedInsights.purpose.evidence.length ? <ul>{normalizedInsights.purpose.evidence.map((item) => <li key={item}>{item}</li>)}</ul> : <p>暂无可用证据。</p>}</div>
        </div>
        {interpretation ? <details className="ai-interpretation"><summary>AI 补充解读</summary><div className="prose-block">{interpretation}</div></details> : null}
      </section>

      <section className="insight-band skeleton-band" aria-labelledby="skeleton-title">
        <header className="insight-band-heading">
          <div><span>02</span><div><h3 id="skeleton-title">可以提取什么骨架</h3><p>保留稳定的模块和分层边界，把项目特有实现放回扩展点。</p></div></div>
          <StatusBadge status={skeleton.status} />
        </header>
        <p className="skeleton-summary">{skeleton.summary}</p>
        <div className="skeleton-metrics" aria-label="可提取骨架统计">
          <span><strong>{skeleton.modules.length}</strong>模块</span>
          <span><strong>{skeleton.layers.length}</strong>分层</span>
          <span><strong>{skeleton.extensionPoints.length}</strong>扩展点</span>
          <span><strong>{skeleton.unresolved.length}</strong>待核对</span>
        </div>
        <div className="skeleton-columns">
          <section><h4>模块边界</h4>{skeleton.modules.length ? <ul className="skeleton-item-list">{skeleton.modules.map((module) => <li key={module.key}><div><strong>{module.name}</strong><span>{module.role} / {module.path}</span></div><StatusBadge status={module.status} /></li>)}</ul> : <p>没有识别到可提取模块。</p>}</section>
          <section><h4>分层落位</h4>{skeleton.layers.length ? <ul className="skeleton-item-list">{skeleton.layers.map((layer) => <li key={layer.key}><div><strong>{layer.label}</strong><span>{layer.moduleKeys.length ? `模块 ${layer.moduleKeys.join('、')}` : '未绑定模块'} / {layer.packageRoots.length} 个包根</span><small>{layer.preferredGenerationPackage}</small></div><StatusBadge status={layer.status} /></li>)}</ul> : <p>没有识别到可提取分层。</p>}</section>
        </div>
        {skeleton.extensionPoints.length ? <details className="extension-points"><summary>查看项目变化点（{skeleton.extensionPoints.length}）</summary><ul>{skeleton.extensionPoints.map((point) => <li key={point.id}><div><strong>{point.name}</strong><span>{point.description}</span><small>{point.layer} / {point.moduleKey} / {point.contract}</small></div><StatusBadge status={point.status} /></li>)}</ul></details> : null}
        {skeleton.unresolved.length ? <details className="skeleton-unresolved"><summary>需要人工核对的骨架决策（{skeleton.unresolved.length}）</summary><ul>{skeleton.unresolved.map((item) => <li key={item.id}><strong>{item.fieldPath}</strong><span>{item.description}</span></li>)}</ul></details> : null}
      </section>

      <section className="insight-band extraction-reasons" aria-labelledby="reasons-title">
        <header className="insight-band-heading">
          <div><span>03</span><div><h3 id="reasons-title">为什么这样提取</h3><p>每项保留决策都对应可追溯的模板或逐类核验产物。</p></div></div>
        </header>
        {normalizedInsights.extractionReasons.length ? <ol>{normalizedInsights.extractionReasons.map((item) => <li key={`${item.subject}-${item.evidenceType}`}><span>{item.evidenceType === 'TEMPLATE' ? '骨架模板' : item.evidenceType === 'CLASSIFICATION' ? '逐类核验' : '证据类型未知'}</span><div><strong>{item.subject}</strong><p>{item.reason}</p></div></li>)}</ol> : <div className="insight-empty"><Warning size={18} weight="fill" /><span>当前产物中没有足够证据说明骨架提取理由。</span></div>}
      </section>

      <ArchitectureMap {...normalizedInsights.architecture} />
    </div>
  )
}
