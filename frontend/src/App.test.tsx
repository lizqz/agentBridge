// @vitest-environment jsdom

import { StrictMode, useState } from 'react'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AgentWorkspace, ConfirmationWorkbench, DistillerWorkspace, WorkflowResults } from './App'

vi.mock('./CodePreview', () => ({
  default: ({ files }: { files: Array<{ path: string }> }) => <div data-testid="code-preview">{files.length} files</div>,
}))

const ENTRY_CONFIRMATION_ID = 'transactions.entryType'
const SOURCE_LOCATION = 'DOCX 段落 66'
const SOURCE_QUOTE = '本接口的网络采用浙江省直中心与商业银行的原有专线网络。'

function createSession() {
  return {
    sessionId: 'entry-type-session',
    stage: 'confirmation',
    partialIr: {
      irVersion: '1.0.0',
      transactions: [
        { transactionCode: 'TX_A', transactionName: '查询交易' },
        { transactionCode: 'TX_B', transactionName: '推送交易' },
      ],
      fieldTables: [],
      codeTables: [],
      cryptography: { globalSwitchReference: null, policies: [] },
      communications: [],
    },
    pendingConfirmations: [
      {
        path: '$.transactions',
        taskId: 'transactions',
        status: '待人工确认',
        reason: '文档未明确 HTTP 或 SOCKET，请为每笔交易补充 entryType',
        attempts: 1,
      },
      {
        path: '$.cryptography',
        taskId: 'cryptography',
        status: '待人工确认',
        reason: '请核对加密开关和密钥引用',
        attempts: 0,
      },
      {
        path: '$.communications',
        taskId: 'communications',
        status: '待人工确认',
        reason: '请核对字符集和路由策略',
        attempts: 0,
      },
    ],
    confirmationItems: [
      {
        id: ENTRY_CONFIRMATION_ID,
        group: 'transactions',
        fieldKey: 'entryType',
        title: '确认入口类型',
        question: '外部系统通过网页接口还是长连接报文发起交易？',
        impact: '它决定生成 HTTP 控制入口还是 Socket 监听入口。',
        path: 'transactions[*].entryType',
        required: true,
        affectedLabels: ['TX_A 查询交易', 'TX_B 推送交易'],
        options: [
          { value: 'HTTP', label: 'HTTP', description: '通过 HTTP 请求进入系统' },
          { value: 'SOCKET', label: 'SOCKET', description: '通过 Socket 长连接报文进入系统' },
        ],
        evidence: {
          found: true,
          location: SOURCE_LOCATION,
          quote: SOURCE_QUOTE,
          message: '',
          excerpts: [{ location: SOURCE_LOCATION, quote: SOURCE_QUOTE }],
        },
        fields: [],
        initialValues: { entryType: '' },
        helpSections: [],
        blocked: false,
      },
    ],
    consistencyFindings: [],
    semanticConsistencyAudit: {},
    canContinue: true,
  }
}

type TestSession = Parameters<typeof ConfirmationWorkbench>[0]['session']

function automaticCrossGroupItem() {
  return {
    id: 'crossGroupValidation',
    group: 'crossGroupValidation',
    fieldKey: 'automatic',
    title: '等待跨组自动校验',
    question: '各分组引用是否相互一致？',
    impact: '前置确认保存后由系统自动处理。',
    path: '$',
    required: false,
    affectedLabels: [],
    options: [],
    evidence: { found: false, message: '该项由结构化 IR 自动校验。', excerpts: [] },
    fields: [],
    initialValues: {},
    helpSections: [],
    blocked: false,
  }
}

function committedSession(): TestSession {
  const current = createSession()
  return {
    ...current,
    partialIr: {
      ...current.partialIr,
      transactions: current.partialIr.transactions.map((transaction) => ({
        ...transaction,
        entryType: 'SOCKET',
      })),
    },
    pendingConfirmations: [
      ...current.pendingConfirmations.filter((item) => item.taskId !== 'transactions'),
      {
        path: '$',
        taskId: 'crossGroupValidation',
        status: '等待自动校验',
        reason: '完成其他确认后自动重新校验',
        attempts: 0,
      },
    ],
    confirmationItems: [
      {
        ...current.confirmationItems[0],
        id: 'cryptography.review',
        group: 'cryptography',
        fieldKey: 'module',
        title: '校对加解密配置',
        question: '加密方案和密钥引用是否完整？',
        required: false,
      },
      {
        ...current.confirmationItems[0],
        id: 'communications.review',
        group: 'communications',
        fieldKey: 'module',
        title: '校对通讯入口',
        question: '字符集和路由策略是否完整？',
        required: false,
      },
      automaticCrossGroupItem(),
    ],
  } as unknown as TestSession
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function fieldEvidence(quote: string) {
  return {
    found: true,
    location: '接口文档第 8 节',
    quote,
    message: '',
    excerpts: [{ location: '接口文档第 8 节', quote }],
  }
}

function createCryptoSession(): TestSession {
  const base = createSession()
  const cryptoItem = {
    id: 'cryptography.review',
    group: 'cryptography',
    fieldKey: 'module',
    title: '校对加解密配置',
    question: '加密方案、分组模式、密文编码和密钥引用是否完整？',
    reason: '文档识别到 SM2、SM4 和 ECB，但密钥引用和部署参数需要人工确认。',
    impact: '这些值决定双方能否使用相同算法并正确解密报文。',
    path: 'cryptography',
    required: true,
    affectedLabels: ['TX_A', 'TX_B'],
    evidence: fieldEvidence('加密方法使用 SM2 与 SM4，分组模式为 ECB。'),
    options: [],
    blocked: false,
    initialValues: {
      selectedTransactions: ['TX_A', 'TX_B'],
      globalReferenceType: 'DEPLOYMENT_PLACEHOLDER',
      globalReferenceName: 'TBD_GLOBAL_CRYPTO_ENABLED',
      schemeId: 'ENVELOPE_SM2_SM4',
      enabledReferenceType: 'DEPLOYMENT_PLACEHOLDER',
      enabledReferenceName: 'TBD_TX_CRYPTO_ENABLED',
      mode: 'ECB',
      ciphertextEncoding: 'BASE64',
      keyReferenceType: 'DEPLOYMENT_PLACEHOLDER',
      peerPublicKeyName: 'TBD_TX_PEER_PUBLIC_KEY',
      selfPrivateKeyName: 'TBD_TX_SELF_PRIVATE_KEY',
      staticSymmetricKeyName: 'TBD_TX_STATIC_SYMMETRIC_KEY',
      sessionKeyLength: 'TBD_BY_DEPLOYMENT',
      useDeploymentPlaceholders: true,
    },
    fields: [
      {
        key: 'selectedTransactions', label: '适用交易', question: '当前配置适用于哪些交易？', meaning: '从交易清单继承，不能在这里缩小范围。', impact: '决定生成哪些交易的加解密策略。', control: 'readonly-list', required: true,
        options: [], recommendedValue: null, valueSource: 'EXTRACTED_STRUCTURE', recommendationBasis: '来自交易清单。', evidence: fieldEvidence('文档包含 TX_A 与 TX_B 两笔交易。'),
      },
      {
        key: 'schemeId',
        label: '整体加密方案',
        question: '接口双方实际约定的是哪一种整体加密方案？',
        meaning: '决定是否加密以及需要哪些密钥。',
        impact: '方案不一致时双方无法互相解密。',
        control: 'radio',
        required: true,
        options: [
          { value: 'NONE', label: '不加密', description: '不生成加解密处理' },
          { value: 'ENVELOPE_SM2_SM4', label: 'SM2 + SM4 数字信封', description: 'SM2 保护每报文 SM4 会话密钥' },
          { value: 'STATIC_SM4_ECB', label: '静态 SM4 ECB', description: '双方通过固定引用取得对称密钥' },
        ],
        recommendedValue: 'ENVELOPE_SM2_SM4',
        valueSource: '文档原文',
        recommendationBasis: '文档同时提到 SM2、SM4 与每次临时密钥。',
        evidence: fieldEvidence('每次请求生成临时 SM4 密钥，使用 SM2 加密。'),
      },
      {
        key: 'mode', label: '分组模式', question: '每组数据如何衔接？', meaning: '决定加解密分组方式。', impact: '不一致将无法解密。', control: 'select', required: true,
        options: [
          { value: 'ECB', label: 'ECB', description: '各分组独立加密，不使用 IV' },
          { value: 'CBC', label: 'CBC', description: '分组链式衔接，需要 IV' },
          { value: 'GCM', label: 'GCM', description: '同时提供密文完整性校验' },
        ],
        recommendedValue: 'ECB', valueSource: '文档原文', recommendationBasis: '原文出现 encryptEcb。', evidence: fieldEvidence('SM4Utils.encryptEcb(data, key)'), visibleWhen: { schemeId: ['ENVELOPE_SM2_SM4'] },
      },
      {
        key: 'ciphertextEncoding', label: '密文文本编码', question: '二进制密文如何放入报文？', meaning: '将二进制密文转换为文本。', impact: '编码不一致会导致解码失败。', control: 'select', required: true,
        options: [
          { value: 'BASE64', label: 'BASE64', description: '使用 Base64 文本承载密文' },
          { value: 'HEX', label: '十六进制 HEX', description: '使用十六进制字符串承载密文' },
        ],
        recommendedValue: 'BASE64', valueSource: '人工待确认', recommendationBasis: '文档证据不足。', evidence: fieldEvidence('加密后将密文放入 JSON 报文。'),
      },
      {
        key: 'keyReferenceType', label: '密钥引用方式', question: '运行时通过哪种方式取得密钥？', meaning: 'IR 只保存引用，不保存真实密钥。', impact: '引用错误会取到错误密钥。', control: 'select', required: true,
        options: [
          { value: 'CONFIG_ITEM', label: '配置项', description: '通过配置名读取密钥引用' },
          { value: 'SECRET_ALIAS', label: '密钥管理别名', description: '通过密钥服务别名读取' },
          { value: 'DEPLOYMENT_PLACEHOLDER', label: '部署占位符', description: '文档未提供时保留 TBD 引用' },
        ],
        recommendedValue: 'DEPLOYMENT_PLACEHOLDER', valueSource: '系统安全默认', recommendationBasis: '不允许把真实密钥写入 IR。', evidence: fieldEvidence('密钥由部署环境提供。'), visibleWhen: { useDeploymentPlaceholders: [false] },
      },
      {
        key: 'useDeploymentPlaceholders', label: '缺失部署参数处理', question: '是否先保留成待配置占位符？', meaning: '生成唯一 TBD 引用。', impact: '部署前必须替换为真实配置引用。', control: 'radio', required: true, options: [
          { value: true, label: '部署时补齐（推荐）', description: '使用 TBD 占位引用，部署前统一配置' },
          { value: false, label: '现在填写引用名', description: '已知配置名或密钥别名时使用' },
        ], recommendedValue: true, valueSource: '系统安全默认', recommendationBasis: '原文未给出可安全写入的引用名。', evidence: fieldEvidence('文档未说明密钥管理别名。'),
      },
      {
        key: 'sessionKeyLength', label: '会话密钥长度', question: '临时密钥使用多少字节？', meaning: '决定每报文会话密钥的长度。', impact: '长度不一致会导致加解密失败。', control: 'number-or-select', required: true,
        options: [{ value: 16, label: '16 字节', description: 'SM4 标准的 128 位密钥长度' }, { value: 'TBD_BY_DEPLOYMENT', label: '部署时确认', description: '不把技术默认冒充为文档约定' }],
        recommendedValue: 'TBD_BY_DEPLOYMENT', valueSource: 'MISSING', recommendationBasis: '原文没有声明长度。', evidence: fieldEvidence('每次请求生成临时 SM4 密钥。'), visibleWhen: { schemeId: ['ENVELOPE_SM2_SM4'] },
      },
    ],
    helpSections: [
      {
        title: '密钥用途与密钥引用不是同一件事',
        description: 'purpose 说明这把密钥做什么；reference 只说明运行时去哪里找它。IR 不应保存真实密钥内容。',
      },
      {
        title: 'PEER_PUBLIC_KEY 与 SELF_PRIVATE_KEY',
        description: 'PEER_PUBLIC_KEY 是对端公钥，本方发送时用它加密临时 SM4 密钥；SELF_PRIVATE_KEY 是本方私钥，本方接收时用它解开临时密钥。',
      },
      {
        title: 'STATIC_SYMMETRIC_KEY',
        description: '只在静态 SM4 方案中使用，表示双方预置的对称密钥别名。不要在页面中粘贴真实密钥。',
      },
    ],
  }
  return {
    ...base,
    partialIr: {
      ...base.partialIr,
      transactions: base.partialIr.transactions.map((item) => ({ ...item, entryType: 'SOCKET' })),
    },
    pendingConfirmations: [
      { path: '$.cryptography', taskId: 'cryptography', status: '待人工确认', reason: cryptoItem.reason, attempts: 0 },
      { path: '$', taskId: 'crossGroupValidation', status: '等待自动校验', reason: '完成加密确认后重新校验', attempts: 0 },
    ],
    confirmationItems: [cryptoItem, automaticCrossGroupItem()],
    canContinue: false,
  } as unknown as TestSession
}

function createCommunicationsSession(): TestSession {
  const base = createSession()
  const communicationItem = {
    id: 'communications.review',
    group: 'communications',
    fieldKey: 'module',
    title: '校对通讯入口',
    question: '报文格式、字符集、路由方式和 Socket 分帧是否完整？',
    reason: '入口交易已确认为 SOCKET，文档识别为 JSON，但字符集和分帧需确认。',
    impact: '通讯配置决定报文还原、长度计算和交易路由。',
    path: 'communications',
    required: true,
    affectedLabels: ['TX_A', 'TX_B'],
    evidence: fieldEvidence('接口参数统一采用 JSON 格式。'),
    options: [],
    blocked: false,
    batch: { entryType: 'SOCKET', transactionCodes: ['TX_A', 'TX_B'], remainingCount: 3 },
    initialValues: {
      selectedTransactions: ['TX_A', 'TX_B'],
      entryType: 'SOCKET',
      messageFormat: 'JSON',
      characterEncoding: 'UTF-8',
      routingStrategy: 'TRANSACTION_CODE',
      endpointTemplate: '',
      contentType: '',
      framing: '',
      transactionCodeField: 'JYDM',
      lengthHeaderBytes: 4,
      delimiter: '',
      fixedLengthBytes: null,
    },
    fields: [
      { key: 'selectedTransactions', label: '适用交易', question: '请先选择本次要统一配置的接口。', meaning: '下方通讯参数会同时作用于所选交易。', impact: '决定本次写入哪些交易的通讯绑定。', control: 'checkbox-list', required: true, options: [{ value: 'TX_A', label: 'TX_A', description: '查询交易' }, { value: 'TX_B', label: 'TX_B', description: '推送交易' }], recommendedValue: ['TX_A', 'TX_B'], valueSource: 'EXTRACTED_STRUCTURE', recommendationBasis: '当前批次的交易入口类型一致。', evidence: fieldEvidence('文档包含 TX_A 与 TX_B 两笔交易。') },
      { key: 'entryType', label: '入口类型', question: '通讯链路使用哪种入口？', meaning: '从已确认的入口交易清单继承。', impact: '决定显示 HTTP 或 Socket 参数。', control: 'readonly', required: true, options: [], recommendedValue: 'SOCKET', valueSource: '继承自入口交易清单', recommendationBasis: '两笔交易均已确认为 SOCKET。', evidence: fieldEvidence('采用原有专线网络。') },
      { key: 'messageFormat', label: '报文格式', question: '报文正文使用什么格式？', meaning: '从文档明确的 JSON 描述继承。', impact: '决定序列化与解析器。', control: 'readonly', required: true, options: [], recommendedValue: 'JSON', valueSource: '文档原文', recommendationBasis: '原文明确提到 JSON。', evidence: fieldEvidence('接口参数统一采用 JSON 格式。') },
      { key: 'characterEncoding', label: '字符编码', question: '报文字节按哪一种字符集转换？', meaning: '将字节和文字互相转换。', impact: '不一致会造成中文乱码与长度误差。', control: 'select', required: true, options: [{ value: 'UTF-8', label: 'UTF-8', description: '通用 Unicode 编码，中文通常占 3 字节' }, { value: 'GBK', label: 'GBK', description: '中文系统常用编码，中文通常占 2 字节' }], recommendedValue: 'UTF-8', valueSource: '待人工确认', recommendationBasis: '文档未明确字符集。', evidence: fieldEvidence('报文包含中文文本。') },
      { key: 'routingStrategy', label: '路由方式', question: '如何将报文分发到对应交易？', meaning: '从 Socket 报文中读取交易码。', impact: '路由错误会把报文送到错误处理器。', control: 'readonly', required: true, options: [{ value: 'TRANSACTION_CODE', label: '按交易码路由', description: '读取报文中的交易码定位处理器' }, { value: 'DIRECT_MANAGER', label: '直接交给管理器', description: '不在入口层拆分交易处理器' }], recommendedValue: 'TRANSACTION_CODE', valueSource: '规则推荐', recommendationBasis: 'Socket 长连接需要用交易码分发。', evidence: fieldEvidence('报文中 JYDM 为交易代码。') },
      { key: 'framing', label: 'Socket 分帧方式', question: '如何在字节流中判断一条报文的边界？', meaning: '避免粘包和拆包造成报文错位。', impact: '分帧不一致会造成截断或吞入下一条报文。', control: 'select', required: true, options: [{ value: 'LENGTH_PREFIXED', label: '长度头', description: '报文前置固定字节数的长度字段' }, { value: 'DELIMITER_TERMINATED', label: '分隔符结束', description: '遇到约定分隔符时结束一条报文' }, { value: 'FIXED_LENGTH', label: '固定长度', description: '每条报文都使用相同字节数' }], recommendedValue: null, valueSource: '待人工确认', recommendationBasis: '文档未说明报文边界。', evidence: fieldEvidence('文档只说明通过专线网络传输。') },
      { key: 'lengthHeaderBytes', label: '长度头字节数', question: '长度头占几个字节？', meaning: '指定解码报文长度所需读取的前缀字节数。', impact: '读取字节数错误会产生错误报文长度。', control: 'number', required: true, options: [], recommendedValue: 4, valueSource: '待人工确认', recommendationBasis: '常用默认值为 4，仍需人工确认。', evidence: fieldEvidence('文档未提供长度头字节数。') },
    ],
    helpSections: [],
  }
  return {
    ...base,
    partialIr: {
      ...base.partialIr,
      transactions: base.partialIr.transactions.map((item) => ({ ...item, entryType: 'SOCKET' })),
      communications: [],
    },
    pendingConfirmations: [
      { path: '$.communications', taskId: 'communications', status: '待人工确认', reason: communicationItem.reason, attempts: 0 },
      { path: '$', taskId: 'crossGroupValidation', status: '等待自动校验', reason: '完成通讯确认后重新校验', attempts: 0 },
    ],
    confirmationItems: [communicationItem, automaticCrossGroupItem()],
    canContinue: false,
  } as unknown as TestSession
}

function renderWorkbench(
  initialSession: TestSession = createSession(),
  setSessionSpy = vi.fn(),
  readOnly = false,
  strictMode = false,
) {
  function StatefulWorkbench() {
    const [session, setSession] = useState(initialSession)
    return (
      <ConfirmationWorkbench
        session={session}
        setSession={(next) => {
          setSessionSpy(next)
          setSession(next as TestSession)
        }}
        onContinue={vi.fn()}
        workflowError=""
        clearWorkflowError={vi.fn()}
        readOnly={readOnly}
      />
    )
  }

  const workbench = <StatefulWorkbench />
  return render(strictMode ? <StrictMode>{workbench}</StrictMode> : workbench)
}

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('AgentWorkspace back navigation', () => {
  const health = {
    taskModes: ['default', 'extend'],
    defaultTaskMode: 'default',
    extendTaskMode: 'extend',
    placementHeaders: [],
    confirmationGroups: [],
  }

  it('keeps an in-flight extraction in the background and does not force a late result onto the user', async () => {
    const user = userEvent.setup()
    let resolveStart!: (response: Response) => void
    const startResponse = new Promise<Response>((resolve) => { resolveStart = resolve })
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      if (String(input) === '/api/agent/start') return startResponse
      throw new Error(`Unexpected request: ${String(input)}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<AgentWorkspace analysisDelayMs={0} generationDelayMs={0} health={health} />)

    await user.click(screen.getByRole('button', { name: '下一步' }))
    const input = document.querySelector<HTMLInputElement>('input[type="file"][accept*=".docx"]')
    expect(input).toBeTruthy()
    await user.upload(input!, new File(['interface'], 'interface.docx', { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }))
    await user.click(screen.getByRole('button', { name: '开始分析' }))
    expect(screen.getByText('接收并校验接口文档')).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '返回上一步' }))
    expect(screen.getByRole('heading', { name: '选择任务' })).toBeTruthy()

    await act(async () => { resolveStart(jsonResponse(createSession())) })
    await waitFor(() => expect(screen.getByRole('button', { name: '步骤 4：提取校对' }).hasAttribute('disabled')).toBe(false))
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('heading', { name: '选择任务' })).toBeTruthy()
    expect(screen.queryByRole('heading', { name: '校对提取结果' })).toBeNull()

    await user.click(screen.getByRole('button', { name: '步骤 4：提取校对' }))
    expect(screen.getByRole('heading', { name: '校对提取结果' })).toBeTruthy()
  })

  it('keeps the accepted agent session when navigating back to the document step', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/agent/start') return Promise.resolve(jsonResponse(createSession()))
      if (init?.method === 'DELETE') return Promise.resolve(jsonResponse({ released: true }))
      throw new Error(`Unexpected request: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<AgentWorkspace analysisDelayMs={0} generationDelayMs={0} health={health} />)

    await user.click(screen.getByRole('button', { name: '下一步' }))
    const input = document.querySelector<HTMLInputElement>('input[type="file"][accept*=".docx"]')!
    await user.upload(input, new File(['interface'], 'interface.docx'))
    await user.click(screen.getByRole('button', { name: '开始分析' }))
    expect(await screen.findByRole('heading', { name: '校对提取结果' })).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '返回接口文档' }))

    expect(screen.getByRole('heading', { name: '上传接口文档' })).toBeTruthy()
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false)
    await user.click(screen.getByRole('button', { name: '步骤 4：提取校对' }))
    expect(screen.getByRole('heading', { name: '校对提取结果' })).toBeTruthy()
  })

  it('releases the accepted agent session on reset without waiting for cleanup', async () => {
    const user = userEvent.setup()
    const pendingDelete = new Promise<Response>(() => undefined)
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/agent/start') return Promise.resolve(jsonResponse(createSession()))
      if (init?.method === 'DELETE') return pendingDelete
      throw new Error(`Unexpected request: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<AgentWorkspace analysisDelayMs={0} generationDelayMs={0} health={health} />)

    await user.click(screen.getByRole('button', { name: '下一步' }))
    const input = document.querySelector<HTMLInputElement>('input[type="file"][accept*=".docx"]')!
    await user.upload(input, new File(['interface'], 'interface.docx'))
    await user.click(screen.getByRole('button', { name: '开始分析' }))
    expect(await screen.findByRole('heading', { name: '校对提取结果' })).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '重新开始' }))

    expect(screen.getByRole('heading', { name: '选择任务' })).toBeTruthy()
    const deleteCall = fetchMock.mock.calls.find(([, init]) => init?.method === 'DELETE')
    expect(String(deleteCall?.[0])).toBe('/api/agent/entry-type-session')
    expect(deleteCall?.[1]).toMatchObject({ method: 'DELETE', credentials: 'include', keepalive: true })
  })

  it('releases a stale session returned after its start request was invalidated', async () => {
    const user = userEvent.setup()
    let resolveStart!: (response: Response) => void
    const startResponse = new Promise<Response>((resolve) => { resolveStart = resolve })
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/agent/start') return startResponse
      if (init?.method === 'DELETE') return Promise.resolve(jsonResponse({ released: true }))
      throw new Error(`Unexpected request: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<AgentWorkspace analysisDelayMs={0} generationDelayMs={0} health={health} />)

    await user.click(screen.getByRole('button', { name: '下一步' }))
    const input = document.querySelector<HTMLInputElement>('input[type="file"][accept*=".docx"]')!
    await user.upload(input, new File(['interface'], 'interface.docx'))
    await user.click(screen.getByRole('button', { name: '开始分析' }))
    await user.click(screen.getByRole('button', { name: '重新开始' }))

    await act(async () => { resolveStart(jsonResponse(createSession())) })

    await waitFor(() => expect(fetchMock.mock.calls.some(([input, init]) => (
      String(input) === '/api/agent/entry-type-session' && init?.method === 'DELETE'
    ))).toBe(true))
    expect(screen.getByRole('heading', { name: '选择任务' })).toBeTruthy()
    expect((screen.getByRole('button', { name: '步骤 4：提取校对' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('shows a background extraction failure after the user has returned to task setup', async () => {
    const user = userEvent.setup()
    let resolveStart!: (response: Response) => void
    const startResponse = new Promise<Response>((resolve) => { resolveStart = resolve })
    vi.stubGlobal('fetch', vi.fn(() => startResponse))
    render(<AgentWorkspace analysisDelayMs={0} generationDelayMs={0} health={health} />)

    await user.click(screen.getByRole('button', { name: '下一步' }))
    const input = document.querySelector<HTMLInputElement>('input[type="file"][accept*=".docx"]')!
    await user.upload(input, new File(['interface'], 'interface.docx'))
    await user.click(screen.getByRole('button', { name: '开始分析' }))
    await user.click(screen.getByRole('button', { name: '返回上一步' }))

    await act(async () => {
      resolveStart(jsonResponse({ detail: { message: '接口文档解析失败，请检查文件内容。' } }, 500))
    })

    expect(screen.getByRole('heading', { name: '选择任务' })).toBeTruthy()
    expect((await screen.findByRole('alert')).textContent).toContain('接口文档解析失败，请检查文件内容。')
  })

  it('does not allow existing-project mode to skip the project preparation step', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn())
    render(<AgentWorkspace analysisDelayMs={0} generationDelayMs={0} health={health} />)

    await user.click(screen.getByRole('button', { name: /已有工程/ }))

    expect((screen.getByRole('button', { name: '步骤 2：工程准备' }) as HTMLButtonElement).disabled).toBe(false)
    expect((screen.getByRole('button', { name: '步骤 3：接口文档' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('invalidates the old confirmation when the user selects another document after going back', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === '/api/agent/start') return jsonResponse(createSession())
      throw new Error(`Unexpected request: ${String(input)}`)
    }))
    render(<AgentWorkspace analysisDelayMs={0} health={health} />)

    await user.click(screen.getByRole('button', { name: '下一步' }))
    const input = document.querySelector<HTMLInputElement>('input[type="file"][accept*=".docx"]')!
    await user.upload(input, new File(['first'], 'first.docx'))
    await user.click(screen.getByRole('button', { name: '开始分析' }))
    expect(await screen.findByRole('heading', { name: '校对提取结果' })).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '返回接口文档' }))
    const returnedInput = document.querySelector<HTMLInputElement>('input[type="file"][accept*=".docx"]')!
    await user.upload(returnedInput, new File(['second'], 'second.docx'))

    expect(screen.getByText('second.docx')).toBeTruthy()
    expect((screen.getByRole('button', { name: '步骤 4：提取校对' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('keeps a completed generation in the background until the user reopens its result', async () => {
    const user = userEvent.setup()
    let resolveGeneration!: (response: Response) => void
    const generationResponse = new Promise<Response>((resolve) => { resolveGeneration = resolve })
    const readySession = {
      ...createSession(),
      pendingConfirmations: [],
      confirmationItems: [],
      canContinue: true,
    }
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/agent/start') return Promise.resolve(jsonResponse(readySession))
      if (url.endsWith('/continue')) return generationResponse
      throw new Error(`Unexpected request: ${url}`)
    }))
    render(<AgentWorkspace analysisDelayMs={0} generationDelayMs={0} health={health} />)

    await user.click(screen.getByRole('button', { name: '下一步' }))
    const input = document.querySelector<HTMLInputElement>('input[type="file"][accept*=".docx"]')!
    await user.upload(input, new File(['interface'], 'interface.docx'))
    await user.click(screen.getByRole('button', { name: '开始分析' }))
    expect(await screen.findByRole('heading', { name: '校对提取结果' })).toBeTruthy()
    await user.click(screen.getByRole('button', { name: '直接生成并验证' }))
    expect(await screen.findByLabelText('生成验证流程步骤')).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '返回上一步' }))
    expect(screen.getByRole('heading', { name: '复核已确认内容' })).toBeTruthy()

    await act(async () => {
      resolveGeneration(jsonResponse({
        taskId: 'background-result',
        stage: 'complete',
        status: 'success',
        validationPassed: true,
        generationAttempts: 1,
        events: [],
        validationReport: { summary: { total: 0, passed: 0 }, checks: [] },
        generatedFiles: [],
        downloads: {},
      }))
    })
    await waitFor(() => expect(screen.getByRole('button', { name: '查看生成结果' })).toBeTruthy())
    expect(screen.queryByRole('heading', { name: '工程生成与验证已完成' })).toBeNull()

    await user.click(screen.getByRole('button', { name: '查看生成结果' }))
    expect(await screen.findByRole('heading', { name: '工程生成与验证已完成' })).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '查看已确认内容' }))
    expect(screen.getByRole('heading', { name: '复核已确认内容' })).toBeTruthy()
    expect(screen.getByText(/工程已按此 IR 快照生成/)).toBeTruthy()
    expect(screen.getByText(/修改它不会改变已生成的工程/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: '直接生成并验证' })).toBeNull()
    expect(screen.getByRole('button', { name: '查看生成结果' })).toBeTruthy()
  })

  it('keeps an immediate backend result behind the injected minimum generation trace duration', async () => {
    const user = userEvent.setup()
    const readySession = {
      ...createSession(),
      pendingConfirmations: [],
      confirmationItems: [],
      canContinue: true,
    }
    const completedResult = {
      taskId: 'delayed-result',
      stage: 'complete',
      status: 'success',
      validationPassed: true,
      generationAttempts: 1,
      events: [],
      validationReport: { summary: { total: 1, passed: 1 }, checks: [{ id: 'compile', name: 'Java 编译验证', passed: true, issues: [] }] },
      generatedFiles: [],
      downloads: {},
    }
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/agent/start') return Promise.resolve(jsonResponse(readySession))
      if (url.endsWith('/continue')) return Promise.resolve(jsonResponse(completedResult))
      throw new Error(`Unexpected request: ${url}`)
    }))
    render(<AgentWorkspace analysisDelayMs={0} generationDelayMs={120} health={health} />)

    await user.click(screen.getByRole('button', { name: '下一步' }))
    const input = document.querySelector<HTMLInputElement>('input[type="file"][accept*=".docx"]')!
    await user.upload(input, new File(['interface'], 'interface.docx'))
    await user.click(screen.getByRole('button', { name: '开始分析' }))
    expect(await screen.findByRole('heading', { name: '校对提取结果' })).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '直接生成并验证' }))

    const trace = await screen.findByLabelText('生成验证流程步骤')
    expect(within(trace).getByText('锁定已确认的 IR 快照')).toBeTruthy()
    expect(within(trace).getByText(/不代表后端实时进度/)).toBeTruthy()
    expect(screen.queryByRole('heading', { name: '工程生成与验证已完成' })).toBeNull()

    expect(await screen.findByRole('heading', { name: '工程生成与验证已完成' })).toBeTruthy()
  })
})

describe('DistillerWorkspace result invalidation', () => {
  it('clears the previous result when a different ZIP is selected after going back', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) !== '/api/distiller/jobs') throw new Error(`Unexpected request: ${String(input)}`)
      return jsonResponse({
        jobId: 'distiller-job-1',
        kind: 'distiller',
        status: 'complete',
        progress: 1,
        message: '分析完成',
        events: [],
        cached: false,
        result: {
          projectName: 'first-project',
          summary: { totalClasses: 1, highConfidenceClasses: 1, reviewClasses: 0, undeterminedClasses: 0, layerCounts: { entry: 1 } },
          interpretation: '',
          warnings: [],
          rows: [],
          downloads: {},
        },
      })
    }))

    render(<DistillerWorkspace />)
    const firstInput = document.querySelector<HTMLInputElement>('input[type="file"][accept=".zip"]')!
    await user.upload(firstInput, new File(['first'], 'first.zip', { type: 'application/zip' }))
    await user.click(screen.getByRole('button', { name: '开始分析' }))
    const resultHeading = await screen.findByRole('heading', { name: 'first-project' })
    expect(resultHeading).toBeTruthy()
    expect(document.activeElement).toBe(resultHeading)
    expect(within(screen.getByLabelText('七层分布')).getByText('entry')).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '返回分析过程' }))
    await user.click(screen.getByRole('button', { name: '返回上一步' }))
    const secondInput = document.querySelector<HTMLInputElement>('input[type="file"][accept=".zip"]')!
    await user.upload(secondInput, new File(['second'], 'second.zip', { type: 'application/zip' }))

    expect(screen.getByText('second.zip')).toBeTruthy()
    expect((screen.getByRole('button', { name: '步骤 3：查看结果' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByRole('button', { name: '重新开始' })).toBeNull()
    expect(screen.queryByRole('heading', { name: 'first-project' })).toBeNull()
  })
})

describe('ConfirmationWorkbench guided entry type confirmation', () => {
  it('renders the confirmation inside the transaction editor and keeps it off other tabs', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn())

    renderWorkbench()

    const transactionEditor = screen.getByLabelText('交易清单编辑区域')
    expect(within(transactionEditor).getByText('确认入口类型')).toBeTruthy()
    expect(within(transactionEditor).getByText(/TX_A 查询交易/)).toBeTruthy()
    expect(within(transactionEditor).getByText(/TX_B 推送交易/)).toBeTruthy()

    await user.click(screen.getByRole('tab', { name: /字段定义/ }))
    const fieldEditor = await screen.findByLabelText('字段定义编辑区域')
    expect(within(fieldEditor).queryByText('确认入口类型')).toBeNull()
    expect(screen.queryByText('确认入口类型')).toBeNull()
  })

  it('keeps the underlying transaction IR snapshot read-only while the entry guide is pending', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn())

    renderWorkbench()

    const editor = screen.getByLabelText('交易清单编辑区域')
    expect(within(editor).getByText(/当前模块由专用确认引导写入/)).toBeTruthy()
    const snapshot = within(editor).getByRole('group', { name: '交易清单 IR 快照' })
    expect(within(snapshot).getByText(/请使用上方专用引导并确认写入/)).toBeTruthy()
    const snapshotControls = Array.from(snapshot.querySelectorAll<HTMLInputElement | HTMLSelectElement | HTMLButtonElement>('input, select, button'))
    expect(snapshotControls.length).toBeGreaterThan(0)
    for (const control of snapshotControls) expect(control.disabled).toBe(true)
    expect(within(editor).queryByRole('button', { name: '生成修改摘要' })).toBeNull()

    await user.click(screen.getByText('高级：查看原始 JSON 快照'))
    const json = screen.getByLabelText('交易清单 JSON 编辑器') as HTMLTextAreaElement
    expect(json.readOnly).toBe(true)
    expect(screen.getByText(/请通过上方引导修改，避免未确认内容被覆盖/)).toBeTruthy()
  })

  it('keeps source evidence collapsed until requested and then shows its exact location and quote', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn())

    renderWorkbench()

    const transactionEditor = screen.getByLabelText('交易清单编辑区域')
    const evidenceButton = within(transactionEditor).getByRole('button', { name: /查看原文依据/ })
    const evidenceDisclosure = evidenceButton.closest('.confirmation-evidence')
    expect(evidenceDisclosure).toBeTruthy()
    expect(evidenceButton.getAttribute('aria-expanded')).toBe('false')
    expect(within(transactionEditor).queryByText(SOURCE_LOCATION)).toBeNull()
    expect(within(transactionEditor).queryByText(SOURCE_QUOTE)).toBeNull()

    await user.click(evidenceButton)

    expect(evidenceButton.getAttribute('aria-expanded')).toBe('true')
    expect(evidenceButton.textContent).toContain('收起原文依据')
    expect(evidenceDisclosure?.classList.contains('is-expanded')).toBe(true)
    expect(within(evidenceDisclosure as HTMLElement).getByText(SOURCE_LOCATION)).toBeTruthy()
    expect(within(evidenceDisclosure as HTMLElement).getByText(SOURCE_QUOTE)).toBeTruthy()

    await user.click(evidenceButton)

    expect(evidenceButton.getAttribute('aria-expanded')).toBe('false')
    expect(evidenceButton.textContent).toContain('查看原文依据')
    expect(evidenceDisclosure?.classList.contains('is-expanded')).toBe(false)
    expect(within(evidenceDisclosure as HTMLElement).queryByText(SOURCE_QUOTE)).toBeNull()
  })

  it('previews SOCKET without committing and writes only after explicit confirmation', async () => {
    const user = userEvent.setup()
    const setSession = vi.fn()
    const updated = committedSession()
    const previewDraft = {
      version: '2',
      confirmationId: ENTRY_CONFIRMATION_ID,
      value: 'SOCKET',
      stateDigest: 'current-confirmation-state',
    }
    const summary = '将 TX_A、TX_B 的入口类型写入为 SOCKET。'
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith(`/${ENTRY_CONFIRMATION_ID}/preview`)) {
        return jsonResponse({ draft: previewDraft, summary })
      }
      if (url.endsWith(`/${ENTRY_CONFIRMATION_ID}/commit`)) {
        return jsonResponse(updated)
      }
      throw new Error(`Unexpected request: ${url} ${init?.method || 'GET'}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWorkbench(createSession(), setSession)

    const continueButton = screen.getByRole('button', { name: /直接生成并验证/ }) as HTMLButtonElement
    expect(continueButton.disabled).toBe(true)

    await user.click(screen.getByRole('radio', { name: /SOCKET/ }))

    expect(await screen.findByText('待确认写入')).toBeTruthy()
    expect(screen.getByText(summary)).toBeTruthy()
    expect(setSession).not.toHaveBeenCalled()
    expect(continueButton.disabled).toBe(true)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(String(fetchMock.mock.calls[0][0])).toBe(
      `/api/agent/entry-type-session/confirmations/${ENTRY_CONFIRMATION_ID}/preview`,
    )
    expect(fetchMock.mock.calls[0][1]?.method).toBe('POST')
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({ value: 'SOCKET' })
    expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith('/commit'))).toBe(false)

    await user.click(screen.getByRole('button', { name: /确认写入/ }))

    await waitFor(() => expect(setSession).toHaveBeenCalledWith(updated))
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(String(fetchMock.mock.calls[1][0])).toBe(
      `/api/agent/entry-type-session/confirmations/${ENTRY_CONFIRMATION_ID}/commit`,
    )
    expect(fetchMock.mock.calls[1][1]?.method).toBe('POST')
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({ draft: previewDraft })
    expect(screen.queryByText('确认入口类型')).toBeNull()
    await user.click(screen.getByText('高级：查看或编辑原始 JSON'))
    const transactionJson = screen.getByLabelText('交易清单 JSON 编辑器') as HTMLTextAreaElement
    expect(JSON.parse(transactionJson.value)).toEqual(updated.partialIr.transactions)

    const transactionTab = screen.getByRole('tab', { name: /交易清单/ })
    const cryptoTab = screen.getByRole('tab', { name: /加解密/ })
    const communicationsTab = screen.getByRole('tab', { name: /通讯入口/ })
    expect(within(transactionTab).queryByLabelText('建议校对')).toBeNull()
    expect(within(cryptoTab).getByLabelText('建议校对')).toBeTruthy()
    expect(within(communicationsTab).getByLabelText('建议校对')).toBeTruthy()
    const pendingNavigation = screen.getByLabelText('待确认项导航')
    expect(within(pendingNavigation).getByText('加解密')).toBeTruthy()
    expect(within(pendingNavigation).getByText('通讯入口')).toBeTruthy()
    expect(within(pendingNavigation).getByText('请核对加密开关和密钥引用')).toBeTruthy()
    expect(within(pendingNavigation).getByText('请核对字符集和路由策略')).toBeTruthy()
  })

  it('keeps the review visible and continuation blocked when commit fails', async () => {
    const user = userEvent.setup()
    const setSession = vi.fn()
    const previewDraft = {
      version: '2',
      confirmationId: ENTRY_CONFIRMATION_ID,
      value: 'SOCKET',
      stateDigest: 'current-confirmation-state',
    }
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      void init
      const url = String(input)
      if (url.endsWith('/preview')) {
        return jsonResponse({ draft: previewDraft, summary: '将两笔交易写入为 SOCKET。' })
      }
      if (url.endsWith('/commit')) {
        return jsonResponse({ detail: { message: '确认状态已变化，请重新选择。' } }, 409)
      }
      throw new Error(`Unexpected request: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWorkbench(createSession(), setSession)

    await user.click(screen.getByRole('radio', { name: /SOCKET/ }))
    expect(await screen.findByText('待确认写入')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: /确认写入/ }))

    expect(await screen.findByText('确认状态已变化，请重新选择。')).toBeTruthy()
    expect(screen.getByText('待确认写入')).toBeTruthy()
    expect(screen.getByRole('button', { name: /确认写入/ })).toBeTruthy()
    expect((screen.getByRole('button', { name: /直接生成并验证/ }) as HTMLButtonElement).disabled).toBe(true)
    expect(setSession).not.toHaveBeenCalled()
  })
})

describe('ConfirmationWorkbench guided cryptography confirmation', () => {
  it.each([false, true])('returns to the first row and moves focus when changing cryptography steps (expanded: %s)', async (expanded) => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn())
    renderWorkbench(createCryptoSession(), vi.fn(), false, true)

    if (expanded) await user.click(screen.getByRole('button', { name: '全屏校对' }))

    const editor = screen.getByLabelText('加解密编辑区域') as HTMLDivElement
    Object.defineProperty(editor, 'scrollHeight', { configurable: true, value: 3200 })
    Object.defineProperty(editor, 'clientHeight', { configurable: true, value: 400 })
    editor.scrollTop = 720

    await user.click(within(editor).getByRole('radio', { name: /静态 SM4 ECB/ }))
    expect(editor.scrollTop).toBe(720)

    await user.click(within(editor).getByRole('button', { name: '下一步' }))

    expect(within(editor).getByRole('button', { name: /核对协议参数/ }).getAttribute('aria-current')).toBe('step')
    const protocolIntro = within(editor).getByRole('region', { name: '当前加解密步骤：核对协议参数' })
    await waitFor(() => {
      expect(editor.scrollTop).toBe(0)
      expect(document.activeElement).toBe(protocolIntro)
    })

    editor.scrollTop = 680
    await user.click(within(editor).getByRole('button', { name: '上一步' }))
    const schemeIntro = within(editor).getByRole('region', { name: '当前加解密步骤：选择加密方案' })
    await waitFor(() => {
      expect(editor.scrollTop).toBe(0)
      expect(document.activeElement).toBe(schemeIntro)
    })

    editor.scrollTop = 640
    await user.click(within(editor).getByRole('button', { name: /确认部署绑定/ }))
    const deploymentIntro = within(editor).getByRole('region', { name: '当前加解密步骤：确认部署绑定' })
    await waitFor(() => {
      expect(editor.scrollTop).toBe(0)
      expect(document.activeElement).toBe(deploymentIntro)
    })
  })

  it('explains selectable fields and key purposes, then commits only after preview', async () => {
    const user = userEvent.setup()
    const initial = createCryptoSession()
    const setSession = vi.fn()
    const previewDraft = { version: '2', group: 'cryptography', stateDigest: 'crypto-state', values: {} }
    const committedCrypto = {
      globalSwitchReference: { referenceType: 'DEPLOYMENT_PLACEHOLDER', referenceName: 'TBD_GLOBAL_CRYPTO_ENABLED' },
      policies: [{
        transactionCodes: ['TX_A', 'TX_B'],
        schemeId: 'STATIC_SM4_ECB',
        enabledReference: { referenceType: 'DEPLOYMENT_PLACEHOLDER', referenceName: 'TBD_TX_CRYPTO_ENABLED' },
        algorithms: { keyTransport: 'NONE', payloadCipher: 'SM4', mode: 'ECB', signature: 'NONE' },
        ciphertextEncoding: 'BASE64',
        keyReferences: [{ purpose: 'STATIC_SYMMETRIC_KEY', reference: { referenceType: 'DEPLOYMENT_PLACEHOLDER', referenceName: 'TBD_TX_STATIC_SYMMETRIC_KEY' } }],
      }],
    }
    const updated = {
      ...initial,
      partialIr: { ...initial.partialIr, cryptography: committedCrypto },
      pendingConfirmations: initial.pendingConfirmations.filter((item) => item.taskId !== 'cryptography'),
      confirmationItems: [automaticCrossGroupItem()],
      canContinue: true,
    } as unknown as TestSession
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/cryptography.review/preview')) {
        return jsonResponse({ draft: previewDraft, summary: '将两笔交易的加密方案确认为静态 SM4 ECB，密钥使用部署占位引用。' })
      }
      if (url.endsWith('/cryptography.review/commit')) return jsonResponse(updated)
      throw new Error(`Unexpected request: ${url} ${init?.method || 'GET'}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWorkbench(initial, setSession)

    const editor = screen.getByLabelText('加解密编辑区域')
    expect(within(editor).getByText('分 3 步确认加解密配置')).toBeTruthy()
    expect(within(editor).getByText(/只保存引用名，不保存真实密钥/)).toBeTruthy()
    expect(within(editor).getByText('应用到 2 笔交易')).toBeTruthy()
    const applicableTransactions = within(editor).getByLabelText('加解密适用交易')
    expect(within(applicableTransactions).getByText('TX_A')).toBeTruthy()
    expect(within(applicableTransactions).getByText('TX_B')).toBeTruthy()
    expect(within(editor).queryByText(/密钥用途与密钥引用不是同一件事/)).toBeNull()
    expect(within(editor).queryByText('密文文本编码')).toBeNull()
    expect(within(editor).queryByText('缺失部署参数处理')).toBeNull()

    expect(within(editor).getByText(/SM2 \+ SM4 数字信封/)).toBeTruthy()
    expect(within(editor).getByText(/SM2 保护每报文 SM4 会话密钥/)).toBeTruthy()
    const envelopeScheme = within(editor).getByRole('radio', { name: /SM2 \+ SM4 数字信封/ })
    expect(envelopeScheme.getAttribute('aria-checked')).toBe('true')
    await user.click(within(editor).getByRole('radio', { name: /静态 SM4 ECB/ }))

    await user.click(within(editor).getByRole('button', { name: '下一步' }))
    expect(within(editor).getByText('密文文本编码')).toBeTruthy()
    expect(within(editor).queryByText('分组模式')).toBeNull()
    expect(within(editor).queryByText('会话密钥长度')).toBeNull()

    await user.click(within(editor).getByRole('button', { name: '下一步' }))
    expect(within(editor).getByText('缺失部署参数处理')).toBeTruthy()
    const deploymentPlaceholder = within(editor).getByRole('radio', { name: /部署时补齐/ })
    expect(deploymentPlaceholder.getAttribute('aria-checked')).toBe('true')
    expect(within(editor).queryByRole('combobox', { name: '密钥引用方式' })).toBeNull()
    const keyHelpSummary = within(editor).getByText('密钥用途和引用说明')
    const keyHelp = keyHelpSummary.closest('details') as HTMLDetailsElement
    expect(keyHelp.open).toBe(false)
    await user.click(keyHelpSummary)
    expect(keyHelp.open).toBe(true)
    expect(within(keyHelp).getByText(/purpose 说明这把密钥做什么/)).toBeTruthy()
    expect(within(keyHelp).getByText(/PEER_PUBLIC_KEY 是对端公钥/)).toBeTruthy()
    expect(within(keyHelp).getByText(/只在静态 SM4 方案中使用/)).toBeTruthy()

    await user.click(within(editor).getByRole('button', { name: /生成.*(?:预览|待确认)/ }))

    expect(await within(editor).findByText('待确认写入')).toBeTruthy()
    expect(setSession).not.toHaveBeenCalled()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(String(fetchMock.mock.calls[0][0])).toBe('/api/agent/entry-type-session/confirmations/cryptography.review/preview')
    const previewBody = JSON.parse(String(fetchMock.mock.calls[0][1]?.body))
    expect(previewBody.values.schemeId).toBe('STATIC_SM4_ECB')
    expect(previewBody.values.useDeploymentPlaceholders).toBe(true)
    expect(previewBody.values.selectedTransactions).toEqual(['TX_A', 'TX_B'])
    expect(previewBody.values.keyReferenceType).toBeUndefined()

    await user.click(within(editor).getByRole('button', { name: /确认写入/ }))

    await waitFor(() => expect(setSession).toHaveBeenCalledWith(updated))
    expect(String(fetchMock.mock.calls[1][0])).toBe('/api/agent/entry-type-session/confirmations/cryptography.review/commit')
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({ draft: previewDraft })
    expect(screen.queryByText('校对加解密配置')).toBeNull()
    await user.click(screen.getByText('高级：查看或编辑原始 JSON'))
    const cryptoJson = screen.getByLabelText('加解密 JSON 编辑器') as HTMLTextAreaElement
    expect(JSON.parse(cryptoJson.value)).toEqual(committedCrypto)
  })

  it('keeps all three steps available during read-only review without mutation controls', async () => {
    const user = userEvent.setup()
    renderWorkbench(createCryptoSession(), vi.fn(), true)

    const editor = screen.getByLabelText('加解密编辑区域')
    expect(within(editor).getByText(/已生成配置复核/)).toBeTruthy()
    expect((within(editor).getByRole('radio', { name: /SM2 \+ SM4 数字信封/ }) as HTMLButtonElement).disabled).toBe(true)

    await user.click(within(editor).getByRole('button', { name: /核对协议参数/ }))
    expect((within(editor).getByRole('combobox', { name: '分组模式' }) as HTMLSelectElement).disabled).toBe(true)
    expect((within(editor).getByRole('combobox', { name: '会话密钥长度预设值' }) as HTMLSelectElement).disabled).toBe(true)

    await user.click(within(editor).getByRole('button', { name: /确认部署绑定/ }))
    expect((within(editor).getByRole('radio', { name: /部署时补齐/ }) as HTMLButtonElement).disabled).toBe(true)
    expect(within(editor).queryByRole('button', { name: /生成待确认写入/ })).toBeNull()
  })
})

describe('ConfirmationWorkbench guided communications confirmation', () => {
  it('keeps the underlying communications IR snapshot read-only while the dedicated guide is pending', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn())

    renderWorkbench(createCommunicationsSession())

    const editor = screen.getByLabelText('通讯入口编辑区域')
    expect(within(editor).getByText(/当前模块由专用确认引导写入/)).toBeTruthy()
    const snapshot = within(editor).getByRole('group', { name: '通讯入口 IR 快照' })
    expect((within(snapshot).getByRole('button', { name: '新增通讯配置' }) as HTMLButtonElement).disabled).toBe(true)
    expect(within(snapshot).getByText(/请使用上方专用引导并确认写入/)).toBeTruthy()
    expect(within(editor).queryByRole('button', { name: '生成修改摘要' })).toBeNull()

    await user.click(screen.getByText('高级：查看原始 JSON 快照'))
    const json = screen.getByLabelText('通讯入口 JSON 编辑器') as HTMLTextAreaElement
    expect(json.readOnly).toBe(true)
    expect(screen.getByText(/原始 JSON 在专用引导完成前为只读快照/)).toBeTruthy()
  })

  it('moves from an HTTP batch to a Socket batch and clears the marker after the final commit', async () => {
    const user = userEvent.setup()
    const base = createCommunicationsSession()
    const baseItem = base.confirmationItems[0]
    const transactions = [
      { transactionCode: 'HTTP_A', transactionName: '查询交易', entryType: 'HTTP' },
      { transactionCode: 'HTTP_B', transactionName: '推送交易', entryType: 'HTTP' },
      { transactionCode: 'SOCKET_C', transactionName: '通知交易', entryType: 'SOCKET' },
    ]
    const httpOptions = [
      { value: 'HTTP_A', label: 'HTTP_A', description: '查询交易' },
      { value: 'HTTP_B', label: 'HTTP_B', description: '推送交易' },
    ]
    const socketOptions = [
      { value: 'SOCKET_C', label: 'SOCKET_C', description: '通知交易' },
    ]
    const httpFields = [
      ...(baseItem.fields || []).map((field) => {
        if (field.key === 'selectedTransactions') return { ...field, options: httpOptions, recommendedValue: ['HTTP_A', 'HTTP_B'] }
        if (field.key === 'entryType') return { ...field, recommendedValue: 'HTTP' }
        if (field.key === 'routingStrategy') return {
          ...field,
          control: 'select' as const,
          readonly: false,
          options: [{ value: 'METHOD_LEVEL', label: '每交易独立方法', description: '按交易方法路由' }],
          recommendedValue: 'METHOD_LEVEL',
        }
        return field
      }),
      {
        key: 'endpointTemplate', label: 'HTTP 路径模板', question: '生成什么路径？', meaning: '对外暴露的路径。', impact: '决定 HTTP 路由。', control: 'text' as const, required: true,
        options: [], recommendedValue: '/adapter/{transactionCode}', valueSource: '当前配置', recommendationBasis: '保留交易码占位符。', evidence: fieldEvidence('接口路径按交易代码区分。'), visibleWhen: { entryType: ['HTTP'] },
      },
      {
        key: 'contentType', label: 'HTTP Content-Type', question: '正文使用什么类型？', meaning: '声明正文解析器。', impact: '必须与报文格式一致。', control: 'readonly' as const, readonly: true, required: true,
        options: [], recommendedValue: 'application/json', valueSource: '由报文格式推导', recommendationBasis: '无需单独选择。', evidence: fieldEvidence('Content-Type 与报文格式一致。'), visibleWhen: { entryType: ['HTTP'] },
      },
    ]
    const httpItem = {
      ...baseItem,
      batch: { entryType: 'HTTP', transactionCodes: ['HTTP_A', 'HTTP_B'], remainingCount: 3 },
      affectedLabels: ['HTTP_A - 查询交易', 'HTTP_B - 推送交易'],
      initialValues: {
        ...baseItem.initialValues,
        selectedTransactions: ['HTTP_A', 'HTTP_B'],
        entryType: 'HTTP',
        routingStrategy: 'METHOD_LEVEL',
        endpointTemplate: '/adapter/{transactionCode}',
        contentType: 'application/json',
      },
      fields: httpFields,
    }
    const socketItem = {
      ...baseItem,
      batch: { entryType: 'SOCKET', transactionCodes: ['SOCKET_C'], remainingCount: 1 },
      affectedLabels: ['SOCKET_C - 通知交易'],
      initialValues: {
        ...baseItem.initialValues,
        selectedTransactions: ['SOCKET_C'],
        entryType: 'SOCKET',
        routingStrategy: 'TRANSACTION_CODE',
        framing: 'LENGTH_PREFIXED',
        transactionCodeField: 'JYDM',
        lengthHeaderBytes: 4,
      },
      fields: (baseItem.fields || []).map((field) => field.key === 'selectedTransactions'
        ? { ...field, options: socketOptions, recommendedValue: ['SOCKET_C'] }
        : field),
    }
    const pending = [
      { path: '$.communications', taskId: 'communications', status: '待人工确认', reason: '仍有通讯交易待确认', attempts: 0 },
      { path: '$', taskId: 'crossGroupValidation', status: '等待自动校验', reason: '完成通讯确认后重新校验', attempts: 0 },
    ]
    const initial = {
      ...base,
      partialIr: { ...base.partialIr, transactions, communications: [] },
      pendingConfirmations: pending,
      confirmationItems: [httpItem, automaticCrossGroupItem()],
      canContinue: false,
    } as unknown as TestSession
    const socketSession = {
      ...initial,
      partialIr: {
        ...initial.partialIr,
        communications: [{ communicationId: 'http-batch', transactionCodes: ['HTTP_A', 'HTTP_B'], entryType: 'HTTP', messageFormat: 'JSON', characterEncoding: 'UTF-8', routingStrategy: 'METHOD_LEVEL', http: { endpointPath: '/adapter/{transactionCode}', contentType: 'application/json' } }],
      },
      confirmationItems: [socketItem, automaticCrossGroupItem()],
    } as unknown as TestSession
    const finalSession = {
      ...socketSession,
      partialIr: {
        ...socketSession.partialIr,
        communications: [
          ...((socketSession.partialIr.communications as Array<Record<string, unknown>>) || []),
          { communicationId: 'socket-batch', transactionCodes: ['SOCKET_C'], entryType: 'SOCKET', messageFormat: 'JSON', characterEncoding: 'UTF-8', routingStrategy: 'TRANSACTION_CODE', socket: { framing: 'LENGTH_PREFIXED', transactionCodeField: 'JYDM', lengthHeaderBytes: 4 } },
        ],
      },
      pendingConfirmations: [],
      confirmationItems: [],
      canContinue: true,
    } as unknown as TestSession
    const drafts = [
      { version: '2', group: 'communications', stateDigest: 'http-batch', values: {} },
      { version: '2', group: 'communications', stateDigest: 'socket-batch', values: {} },
    ]
    const committedSessions = [socketSession, finalSession]
    let previewIndex = 0
    let commitIndex = 0
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      void init
      const url = String(input)
      if (url.endsWith('/communications.review/preview')) {
        const draft = drafts[previewIndex++]
        return jsonResponse({ draft, summary: `预览第 ${previewIndex} 个通讯批次。` })
      }
      if (url.endsWith('/communications.review/commit')) return jsonResponse(committedSessions[commitIndex++])
      throw new Error(`Unexpected request: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWorkbench(initial)

    let editor = screen.getByLabelText('通讯入口编辑区域')
    const communicationsTab = screen.getByRole('tab', { name: /通讯入口/ })
    expect(within(communicationsTab).getByLabelText('建议校对')).toBeTruthy()
    expect(within(editor).getByText('HTTP 入口')).toBeTruthy()

    await user.click(within(editor).getByRole('button', { name: '清空' }))
    expect(within(editor).getByText('已选择 0/2 个接口')).toBeTruthy()
    expect(within(editor).getByText('请至少选择一个接口。')).toBeTruthy()
    expect((within(editor).getByRole('button', { name: '预览应用到 0 个接口' }) as HTMLButtonElement).disabled).toBe(true)

    await user.click(within(editor).getByRole('button', { name: '全选' }))
    expect(within(editor).getByText('已选择 2/2 个接口')).toBeTruthy()
    const httpPreview = within(editor).getByRole('button', { name: '预览应用到 2 个接口' }) as HTMLButtonElement
    expect(httpPreview.disabled).toBe(false)
    await user.click(httpPreview)
    await user.click(await within(editor).findByRole('button', { name: /确认写入/ }))

    editor = await screen.findByLabelText('通讯入口编辑区域')
    expect(within(editor).getByText('SOCKET 入口')).toBeTruthy()
    expect(within(editor).getByText('已选择 1/1 个接口')).toBeTruthy()
    expect(within(editor).getByRole('checkbox', { name: /SOCKET_C.*通知交易/ })).toBeTruthy()
    expect(within(communicationsTab).getByLabelText('建议校对')).toBeTruthy()

    await user.click(within(editor).getByRole('button', { name: '预览应用到 1 个接口' }))
    await user.click(await within(editor).findByRole('button', { name: /确认写入/ }))

    await waitFor(() => expect(within(communicationsTab).queryByLabelText('建议校对')).toBeNull())
    expect(within(screen.getByLabelText('待确认项导航')).queryByText('通讯入口')).toBeNull()
    expect(screen.getByText('结构完整')).toBeTruthy()
    expect((screen.getByRole('button', { name: /直接生成并验证/ }) as HTMLButtonElement).disabled).toBe(false)

    const previewBodies = fetchMock.mock.calls
      .filter(([input]) => String(input).endsWith('/preview'))
      .map(([, init]) => JSON.parse(String(init?.body)).values.selectedTransactions)
    expect(previewBodies).toEqual([['HTTP_A', 'HTTP_B'], ['SOCKET_C']])
  })

  it('inherits SOCKET and JSON, explains conditional framing, and uses preview before commit', async () => {
    const user = userEvent.setup()
    const initial = createCommunicationsSession()
    const setSession = vi.fn()
    const previewDraft = { version: '2', group: 'communications', stateDigest: 'communications-state', values: {} }
    const committedCommunications = [{
      communicationId: 'socket-main',
      transactionCodes: ['TX_A'],
      entryType: 'SOCKET',
      messageFormat: 'JSON',
      characterEncoding: 'GBK',
      routingStrategy: 'TRANSACTION_CODE',
      socket: { framing: 'LENGTH_PREFIXED', transactionCodeField: 'JYDM', lengthHeaderBytes: 4 },
    }]
    const nextCommunicationItem = {
      ...initial.confirmationItems[0],
      batch: { entryType: 'SOCKET', transactionCodes: ['TX_B'], remainingCount: 2 },
      initialValues: { ...initial.confirmationItems[0].initialValues, selectedTransactions: ['TX_B'] },
      fields: initial.confirmationItems[0].fields?.map((field) => field.key === 'selectedTransactions'
        ? { ...field, options: [{ value: 'TX_B', label: 'TX_B', description: '推送交易' }], recommendedValue: ['TX_B'] }
        : field),
    }
    const updated = {
      ...initial,
      partialIr: { ...initial.partialIr, communications: committedCommunications },
      confirmationItems: [nextCommunicationItem, automaticCrossGroupItem()],
      canContinue: false,
    } as unknown as TestSession
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/communications.review/preview')) {
        return jsonResponse({ draft: previewDraft, summary: '将通讯入口确认为 SOCKET + JSON + GBK，使用 4 字节长度头分帧。' })
      }
      if (url.endsWith('/communications.review/commit')) return jsonResponse(updated)
      throw new Error(`Unexpected request: ${url} ${init?.method || 'GET'}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWorkbench(initial, setSession)

    const editor = screen.getByLabelText('通讯入口编辑区域')
    expect(within(editor).getByText(/继承自入口交易清单/)).toBeTruthy()
    expect(within(within(editor).getByLabelText('入口类型当前值')).getByText('SOCKET')).toBeTruthy()
    expect(within(editor).getByText(/从文档明确的 JSON 描述继承/)).toBeTruthy()
    expect(within(within(editor).getByLabelText('报文格式当前值')).getByText('JSON')).toBeTruthy()
    expect(within(editor).getByText(/通用 Unicode 编码/)).toBeTruthy()
    expect(within(editor).getByText(/中文系统常用编码/)).toBeTruthy()
    expect(within(editor).getByText(/报文前置固定字节数的长度字段/)).toBeTruthy()
    expect(within(editor).queryByLabelText('长度头字节数')).toBeNull()
    const batchSummary = within(editor).getByLabelText('通讯入口当前批次')
    expect(within(batchSummary).getByText('SOCKET 入口')).toBeTruthy()
    expect(within(batchSummary).getByText('本批 2 个，全部待确认 3 个')).toBeTruthy()
    expect(within(batchSummary).getByText('完成后还有 1 个接口会进入下一批。', { exact: false })).toBeTruthy()
    expect(within(batchSummary).getByText('TX_A、TX_B')).toBeTruthy()
    expect(within(editor).getByText('已选择 2/2 个接口')).toBeTruthy()
    await user.click(within(editor).getByRole('checkbox', { name: /TX_B.*推送交易/ }))
    expect(within(editor).getByText('已选择 1/2 个接口')).toBeTruthy()
    expect(within(editor).getByText('下方通讯配置将同时应用到：TX_A')).toBeTruthy()
    expect(within(batchSummary).getByText('完成后还有 2 个接口会进入下一批。', { exact: false })).toBeTruthy()

    await user.selectOptions(within(editor).getByRole('combobox', { name: '字符编码' }), 'GBK')
    await user.selectOptions(within(editor).getByRole('combobox', { name: 'Socket 分帧方式' }), 'LENGTH_PREFIXED')
    const lengthHeader = await within(editor).findByRole('spinbutton', { name: '长度头字节数' }) as HTMLInputElement
    expect(lengthHeader.value).toBe('4')
    await user.click(within(editor).getByRole('button', { name: '预览应用到 1 个接口' }))

    expect(await within(editor).findByText('待确认写入')).toBeTruthy()
    expect(setSession).not.toHaveBeenCalled()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(String(fetchMock.mock.calls[0][0])).toBe('/api/agent/entry-type-session/confirmations/communications.review/preview')
    const previewBody = JSON.parse(String(fetchMock.mock.calls[0][1]?.body))
    expect(previewBody.values).toMatchObject({
      entryType: 'SOCKET',
      messageFormat: 'JSON',
      characterEncoding: 'GBK',
      framing: 'LENGTH_PREFIXED',
      lengthHeaderBytes: 4,
      selectedTransactions: ['TX_A'],
    })

    await user.click(within(editor).getByRole('button', { name: /确认写入/ }))

    await waitFor(() => expect(setSession).toHaveBeenCalledWith(updated))
    expect(String(fetchMock.mock.calls[1][0])).toBe('/api/agent/entry-type-session/confirmations/communications.review/commit')
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({ draft: previewDraft })
    expect(screen.getByText('已选择 1/1 个接口')).toBeTruthy()
    expect(screen.getByText('本批 1 个，全部待确认 2 个')).toBeTruthy()
    expect(screen.getByRole('checkbox', { name: /TX_B.*推送交易/ })).toBeTruthy()
    await user.click(screen.getByText('高级：查看原始 JSON 快照'))
    const communicationsJson = screen.getByLabelText('通讯入口 JSON 编辑器') as HTMLTextAreaElement
    expect(JSON.parse(communicationsJson.value)).toEqual(committedCommunications)
  })

  it('derives HTTP Content-Type when the user confirms an ambiguous message format', async () => {
    const user = userEvent.setup()
    const initial = createCommunicationsSession()
    const item = initial.confirmationItems[0]
    const httpItem = {
      ...item,
      batch: { entryType: 'HTTP', transactionCodes: ['TX_A', 'TX_B'], remainingCount: 2 },
      initialValues: {
        ...item.initialValues,
        entryType: 'HTTP',
        messageFormat: 'JSON',
        routingStrategy: 'METHOD_LEVEL',
        endpointTemplate: '/api/adapter/{transactionCode}',
        contentType: 'application/json',
      },
      fields: [
        ...(item.fields || []).map((field) => {
          if (field.key === 'entryType') return { ...field, recommendedValue: 'HTTP' }
          if (field.key === 'messageFormat') return {
            ...field,
            control: 'select',
            readonly: false,
            options: [
              { value: 'JSON', label: 'JSON', description: 'JSON 对象报文' },
              { value: 'XML', label: 'XML', description: 'XML 节点报文' },
            ],
          }
          if (field.key === 'routingStrategy') return {
            ...field,
            control: 'select',
            recommendedValue: 'METHOD_LEVEL',
            options: [{ value: 'METHOD_LEVEL', label: '每交易独立方法', description: '按交易方法路由' }],
          }
          return field
        }),
        {
          key: 'endpointTemplate', label: 'HTTP 路径模板', question: '生成什么路径？', meaning: '对外暴露的路径。', impact: '决定 HTTP 路由。', control: 'text', required: true,
          options: [], recommendedValue: '/api/adapter/{transactionCode}', valueSource: '当前配置', recommendationBasis: '保留现有模板。', evidence: fieldEvidence('接口路径按交易代码区分。'), visibleWhen: { entryType: ['HTTP'] },
        },
        {
          key: 'contentType', label: 'HTTP Content-Type', question: '正文使用什么类型？', meaning: '声明正文解析器。', impact: '必须与报文格式一致。', control: 'readonly', readonly: true, required: true,
          options: [], recommendedValue: 'application/json', valueSource: '由报文格式推导', recommendationBasis: '无需单独选择。', evidence: fieldEvidence('Content-Type 与报文格式一致。'), visibleWhen: { entryType: ['HTTP'] },
        },
      ],
    }
    const initialTransactions = (initial.partialIr as Record<string, unknown>).transactions
    const httpTransactions = Array.isArray(initialTransactions)
      ? initialTransactions.map((transaction) => ({ ...(transaction as Record<string, unknown>), entryType: 'HTTP' }))
      : []
    const httpSession = {
      ...initial,
      partialIr: {
        ...initial.partialIr,
        transactions: httpTransactions,
      },
      confirmationItems: [httpItem, automaticCrossGroupItem()],
    } as unknown as TestSession
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      void input
      void init
      return jsonResponse({
        draft: { version: '2', group: 'communications', stateDigest: 'http-state', values: {} },
        summary: '将 HTTP 通讯报文格式确认为 XML。',
      })
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWorkbench(httpSession)
    const editor = screen.getByLabelText('通讯入口编辑区域')
    await user.selectOptions(within(editor).getByRole('combobox', { name: '报文格式' }), 'XML')

    expect(within(within(editor).getByLabelText('HTTP Content-Type当前值')).getByText('application/xml')).toBeTruthy()
    await user.click(within(editor).getByRole('button', { name: '预览应用到 2 个接口' }))
    const previewBody = JSON.parse(String(fetchMock.mock.calls[0][1]?.body))
    expect(previewBody.values).toMatchObject({
      messageFormat: 'XML',
      contentType: 'application/xml',
      selectedTransactions: ['TX_A', 'TX_B'],
    })
  })
})

describe('ConfirmationWorkbench selection resilience', () => {
  function layoutRect(top: number, height: number, width = 900): DOMRect {
    return {
      x: 0,
      y: top,
      top,
      right: width,
      bottom: top + height,
      left: 0,
      width,
      height,
      toJSON: () => ({}),
    }
  }

  function installEditorScrollMock(editor: HTMLDivElement) {
    Object.defineProperty(editor, 'scrollTo', {
      configurable: true,
      value: vi.fn((options: ScrollToOptions) => {
        editor.scrollTop = Number(options.top ?? editor.scrollTop)
      }),
    })
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: true })))
  }

  for (const expanded of [false, true]) {
    it(`resets every module editor to the first row when switching tabs (${expanded ? 'fullscreen' : 'inline'})`, async () => {
      const user = userEvent.setup()
      vi.stubGlobal('fetch', vi.fn())
      renderWorkbench()
      if (expanded) await user.click(screen.getByRole('button', { name: '全屏校对' }))

      let editor = screen.getByLabelText('交易清单编辑区域') as HTMLDivElement
      for (const group of ['交易清单', '字段定义', '码值映射', '加解密', '通讯入口']) {
        editor.scrollTop = 640
        await user.click(screen.getByRole('tab', { name: new RegExp(group) }))
        editor = await screen.findByLabelText(`${group}编辑区域`) as HTMLDivElement
        await waitFor(() => expect(editor.scrollTop).toBe(0))
      }
    })
  }

  it('returns to the next pending module first row after confirming the previous module', async () => {
    const user = userEvent.setup()
    const initial = createSession()
    const updated = committedSession()
    const previewDraft = {
      version: '2',
      confirmationId: ENTRY_CONFIRMATION_ID,
      value: 'SOCKET',
      stateDigest: 'current-confirmation-state',
    }
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith(`/${ENTRY_CONFIRMATION_ID}/preview`)) {
        return jsonResponse({ draft: previewDraft, summary: '将两笔交易写入为 SOCKET。' })
      }
      if (url.endsWith(`/${ENTRY_CONFIRMATION_ID}/commit`)) return jsonResponse(updated)
      throw new Error(`Unexpected request: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWorkbench(initial)
    const editor = screen.getByLabelText('交易清单编辑区域') as HTMLDivElement
    installEditorScrollMock(editor)
    editor.scrollTop = 420

    await user.click(screen.getByRole('radio', { name: /SOCKET/ }))
    expect(await screen.findByText('待确认写入')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: /确认写入/ }))
    await waitFor(() => expect(screen.queryByText('确认入口类型')).toBeNull())
    expect(editor.scrollTop).toBe(420)

    editor.scrollTop = 860
    const pendingNavigation = screen.getByLabelText('待确认项导航')
    await user.click(within(pendingNavigation).getByRole('button', { name: /加解密/ }))

    const nextEditor = await screen.findByLabelText('加解密编辑区域') as HTMLDivElement
    await waitFor(() => expect(nextEditor.scrollTop).toBe(0))
    expect(screen.getByRole('tab', { name: /加解密/ }).getAttribute('aria-selected')).toBe('true')
  })

  for (const expanded of [false, true]) {
    it(`keeps a long field list anchored during consecutive checkbox changes (${expanded ? 'fullscreen' : 'inline'})`, async () => {
      const user = userEvent.setup()
      vi.stubGlobal('fetch', vi.fn())
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined)
      const browserErrors: unknown[] = []
      const onError = (event: ErrorEvent) => browserErrors.push(event.error || event.message)
      const onUnhandledRejection = (event: PromiseRejectionEvent) => browserErrors.push(event.reason)
      window.addEventListener('error', onError)
      window.addEventListener('unhandledrejection', onUnhandledRejection)

      try {
        const session = createSession()
        ;(session.partialIr as Record<string, unknown>).fieldTables = [{
          transactionCode: 'TX_LONG',
          requestFields: Array.from({ length: 60 }, (_, index) => ({
            name: `field${String(index + 1).padStart(2, '0')}`,
            description: `字段 ${index + 1}`,
            type: { documentType: 'String', targetType: 'STRING' },
            required: index % 2 === 0,
          })),
          responseFields: [],
        }]

        renderWorkbench(session as unknown as TestSession)
        if (expanded) await user.click(screen.getByRole('button', { name: '全屏校对' }))
        await user.click(screen.getByRole('tab', { name: /字段定义/ }))

        const editor = screen.getByLabelText('字段定义编辑区域') as HTMLDivElement
        Object.defineProperty(editor, 'scrollHeight', { configurable: true, value: 4200 })
        Object.defineProperty(editor, 'clientHeight', { configurable: true, value: 320 })
        editor.getBoundingClientRect = () => layoutRect(80, 320)
        editor.scrollTop = 1280

        const checkboxes = within(editor).getAllByRole('checkbox') as HTMLInputElement[]
        expect(checkboxes).toHaveLength(60)
        const targetIndexes = [31, 34, 37, 40, 43, 46]

        for (const index of targetIndexes) {
          const checkbox = checkboxes[index]
          const field = checkbox.closest<HTMLElement>('[data-json-path]')
          expect(field).toBeTruthy()
          const contentTop = 180 + index * 58
          let geometryReads = 0
          field!.getBoundingClientRect = () => {
            const committedLayoutShift = geometryReads >= 2 ? 24 : 0
            geometryReads += 1
            return layoutRect(80 + contentTop + committedLayoutShift - editor.scrollTop, 34)
          }
          const topBefore = field!.getBoundingClientRect().top

          await user.click(checkbox)

          await waitFor(() => expect(field!.getBoundingClientRect().top).toBe(topBefore))
          expect(document.activeElement).toBe(checkbox)
          expect(within(editor).getByDisplayValue(`field${String(index + 1).padStart(2, '0')}`)).toBeTruthy()
          expect(screen.queryByRole('heading', { name: '当前页面显示异常' })).toBeNull()
        }

        expect(editor.scrollTop).toBe(1280 + targetIndexes.length * 24)
        expect(browserErrors).toEqual([])
        expect(consoleError).not.toHaveBeenCalled()
        expect(document.body.style.overflow).toBe(expanded ? 'hidden' : '')
      } finally {
        window.removeEventListener('error', onError)
        window.removeEventListener('unhandledrejection', onUnhandledRejection)
      }
    })
  }

  it('preserves the structured editor position while toggling field definitions', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn())
    const session = createSession()
    ;(session.partialIr as Record<string, unknown>).fieldTables = [{
      transactionCode: 'TX_A',
      requestFields: [
        { name: 'accountNo', description: '账号', type: { documentType: 'String', targetType: 'STRING' }, required: true },
        { name: 'customerName', description: '客户名称', type: { documentType: 'String', targetType: 'STRING' }, required: true },
        { name: 'certificateNo', description: '证件号', type: { documentType: 'String', targetType: 'STRING' }, required: false },
      ],
      responseFields: [],
    }]

    renderWorkbench(session as unknown as TestSession)
    await user.click(screen.getByRole('button', { name: '全屏校对' }))
    expect(document.body.style.overflow).toBe('hidden')
    await user.click(screen.getByRole('tab', { name: /字段定义/ }))
    const editor = screen.getByLabelText('字段定义编辑区域') as HTMLDivElement
    Object.defineProperty(editor, 'scrollHeight', { configurable: true, value: 500 })
    Object.defineProperty(editor, 'clientHeight', { configurable: true, value: 240 })
    editor.scrollTop = 96
    const checkboxes = within(editor).getAllByRole('checkbox')

    expect(checkboxes).toHaveLength(3)
    for (const checkbox of checkboxes) {
      editor.scrollTop = 96
      await user.click(checkbox)
      await waitFor(() => expect(editor.scrollTop).toBe(96))
      expect(document.activeElement).toBe(checkbox)
    }
    expect(within(editor).getByDisplayValue('accountNo')).toBeTruthy()
    expect(within(editor).getByDisplayValue('customerName')).toBeTruthy()
    expect(within(editor).getByDisplayValue('certificateNo')).toBeTruthy()
    expect(editor.textContent?.length).toBeGreaterThan(0)
    await user.click(screen.getByRole('button', { name: '退出全屏校对' }))
    expect(document.body.style.overflow).toBe('')
  })

  it('keeps the editor visible when a returned IR group is temporarily missing', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn())
    const malformed = createSession()
    delete (malformed.partialIr as Record<string, unknown>).fieldTables

    renderWorkbench(malformed as unknown as TestSession)
    await user.click(screen.getByRole('tab', { name: /字段定义/ }))

    const editor = screen.getByLabelText('字段定义编辑区域')
    expect(within(editor).getByText('字段定义结构化表单')).toBeTruthy()
    expect(editor.textContent?.length).toBeGreaterThan(0)
    await user.click(screen.getByText('高级：查看或编辑原始 JSON'))
    expect(JSON.parse((screen.getByLabelText('字段定义 JSON 编辑器') as HTMLTextAreaElement).value)).toEqual([])
  })

  it('renders unknown field properties instead of leaving a visually empty record', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn())
    const session = createSession()
    ;(session.partialIr as Record<string, unknown>).fieldTables = [{
      transactionCode: 'TX_A',
      requestFields: [{ vendorName: 'custom-field', type: { vendorType: 'packed-decimal' } }],
      responseFields: [],
    }]

    renderWorkbench(session as unknown as TestSession)
    await user.click(screen.getByRole('tab', { name: /字段定义/ }))

    expect(within(screen.getByLabelText('字段定义编辑区域')).getByDisplayValue('custom-field')).toBeTruthy()
    expect(within(screen.getByLabelText('字段定义编辑区域')).getByDisplayValue('packed-decimal')).toBeTruthy()
  })

  it('does not navigate to an unknown pending group and blank the workbench', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn())
    const malformed = createSession()
    malformed.pendingConfirmations.unshift({
      taskId: 'unknownProtocolAudit',
      path: '$',
      status: '待人工确认',
      reason: '无法定位到已知 IR 模块',
      attempts: 0,
    })

    renderWorkbench(malformed as unknown as TestSession)
    await user.click(screen.getByRole('button', { name: /unknownProtocolAudit/ }))

    expect(screen.getByText('该待确认项没有可定位的 IR 模块，请刷新后重试。')).toBeTruthy()
    expect(screen.getByLabelText('交易清单编辑区域').textContent?.length).toBeGreaterThan(0)
  })

  it('keeps guided content rendered across conditional choices and malformed optional metadata', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn())
    const malformed = createCryptoSession() as unknown as {
      confirmationItems: Array<Record<string, unknown>>
    }
    const item = malformed.confirmationItems[0]
    item.evidence = undefined
    item.options = undefined
    item.affectedLabels = undefined
    const fields = item.fields as Array<Record<string, unknown>>
    fields[1].evidence = undefined
    fields[6].visibleWhen = { schemeId: 'ENVELOPE_SM2_SM4' }

    renderWorkbench(malformed as unknown as TestSession)
    const editor = screen.getByLabelText('加解密编辑区域')
    expect(within(editor).getByText('分 3 步确认加解密配置')).toBeTruthy()

    await user.click(within(editor).getByRole('radio', { name: /不加密/ }))
    await user.click(within(editor).getByRole('button', { name: /核对协议参数/ }))
    expect(within(editor).getByText('当前选择不加密')).toBeTruthy()
    await user.click(within(editor).getByRole('button', { name: /选择加密方案/ }))
    await user.click(within(editor).getByRole('radio', { name: /SM2 \+ SM4 数字信封/ }))
    await user.click(within(editor).getByRole('button', { name: /核对协议参数/ }))
    expect(within(editor).getByText('密文文本编码')).toBeTruthy()
    expect(editor.textContent?.length).toBeGreaterThan(0)
  })

  it('renders the workbench in browsers without structuredClone', () => {
    vi.stubGlobal('fetch', vi.fn())
    const original = globalThis.structuredClone
    // @ts-expect-error 模拟不含 structuredClone 的旧内核浏览器
    delete globalThis.structuredClone
    try {
      renderWorkbench(createSession())
      expect(screen.getByLabelText('交易清单编辑区域').textContent?.length).toBeGreaterThan(0)
    } finally {
      globalThis.structuredClone = original
    }
  })
})

function sessionWithConsistencyFindings(findings: Record<string, unknown>[]): TestSession {
  const base = createSession()
  return {
    ...base,
    pendingConfirmations: [],
    confirmationItems: [],
    consistencyFindings: findings,
    canContinue: true,
  } as unknown as TestSession
}

describe('ConfirmationWorkbench protocol consistency findings', () => {
  const explicitErrors = [
    { code: 'FIELD_DECLARATION_CONFLICT', transactionCode: 'TX_A', direction: 'multiple', jsonPath: '$.fieldTables[0]', message: '同一字段的类型或必填声明不一致', severity: 'ERROR', status: '待处理' },
    { code: 'FIELD_DIRECTION_MISMATCH', transactionCode: 'TX_A', direction: 'request', jsonPath: '$.amount', message: '请求样例包含仅在响应中声明的字段', severity: 'ERROR', status: '待处理' },
    { code: 'FIELD_LENGTH_EXCEEDED', transactionCode: 'TX_B', direction: 'response', jsonPath: '$.message', message: '样例长度超过字段声明长度', severity: 'ERROR', status: '待处理' },
    { code: 'CODE_VALUE_NOT_DECLARED', transactionCode: 'TX_B', direction: 'response', jsonPath: '$.status', message: '样例值不在声明的码值维度中', severity: 'ERROR', status: '待处理' },
  ]
  const nonErrors = [
    { code: 'SAMPLE_PLACEHOLDER_UNVERIFIABLE', transactionCode: 'TX_A', direction: 'request', jsonPath: '$.name', message: '样例值为占位文本，无法校验', severity: 'INFO', status: '无法验证' },
    { code: 'NATURAL_LANGUAGE_CONTRADICTION_CANDIDATE', transactionCode: 'GLOBAL', direction: 'general', jsonPath: '$.communications', message: '模型只识别到候选冲突', severity: 'WARNING', status: '候选冲突' },
  ]

  it('shows only the four explicit ERROR categories and omits informational candidates', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn())
    renderWorkbench(sessionWithConsistencyFindings([...explicitErrors, ...nonErrors]))

    const summary = screen.getByText('协议一致性核查（4）')
    await user.click(summary)
    const table = screen.getByRole('table')
    for (const finding of explicitErrors) expect(within(table).getByText(finding.message)).toBeTruthy()
    for (const finding of nonErrors) expect(screen.queryByText(finding.message)).toBeNull()
    expect(within(table).getAllByText('ERROR')).toHaveLength(4)
  })

  it.each([
    ['empty list', []],
    ['INFO and WARNING only', nonErrors],
  ])('shows the explicit empty state for %s without rendering a findings table', (_label, findings) => {
    vi.stubGlobal('fetch', vi.fn())
    renderWorkbench(sessionWithConsistencyFindings(findings))

    expect(screen.getByText('协议一致性核查（0）')).toBeTruthy()
    expect(screen.getByText('当前没有不一致的需要核对的内容')).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
    for (const finding of nonErrors) expect(screen.queryByText(finding.message)).toBeNull()
  })
})

describe('WorkflowResults generation overview', () => {
  it('shows validation checks, file totals, additions, and supports returning to review', async () => {
    const user = userEvent.setup()
    const onBack = vi.fn()
    const result = {
      taskId: 'task-1',
      stage: 'complete',
      status: 'success',
      validationPassed: true,
      generationAttempts: 1,
      events: [],
      validationReport: {
        summary: { total: 2, passed: 2 },
        checks: [
          { id: 'compile', name: 'Java 编译验证', passed: true, issues: [] },
          { id: 'ir', name: 'IR 落地完整性', passed: true, issues: [] },
        ],
      },
      generatedFiles: [
        { kind: 'Java', path: 'src/NewAdapter.java', changeType: 'ADDED' as const },
        { kind: '文档', path: 'README.md', changeType: 'MODIFIED' as const },
        { kind: '配置', path: 'application.yml', changeType: 'EXISTING' as const },
      ],
      automaticDefaults: [],
      downloads: { project: '/project.zip', workflowReport: '/workflow.json', validationReport: '/validation.json' },
    }

    render(<WorkflowResults result={result} onReset={vi.fn()} onBack={onBack} />)

    expect(screen.getByText('已生成可下载的接口适配工程')).toBeTruthy()
    expect(screen.getByText('本次结果共包含 3 个文件；新增 1 个，修改 1 个，保留 1 个。')).toBeTruthy()
    expect(screen.getByText('Java 编译验证')).toBeTruthy()
    expect(screen.getByText('IR 落地完整性')).toBeTruthy()
    expect(screen.getByText('src/NewAdapter.java')).toBeTruthy()
    expect(screen.getByText('README.md')).toBeTruthy()
    expect(screen.getByText('工程内 3 个文件')).toBeTruthy()
    expect((await screen.findByTestId('code-preview')).textContent).toBe('3 files')

    await user.click(screen.getByRole('button', { name: '查看已确认内容' }))
    expect(onBack).toHaveBeenCalledOnce()
  })

  it('derives a consistent validation total when the report summary is absent', () => {
    render(<WorkflowResults result={{
      taskId: 'task-without-summary',
      stage: 'complete',
      status: 'warning',
      validationPassed: false,
      generationAttempts: 2,
      events: [],
      validationReport: {
        summary: {},
        checks: [
          { id: 'compile', name: 'Java 编译验证', passed: true, issues: [] },
          { id: 'ir', name: 'IR 落地完整性', passed: false, issues: [] },
        ],
      },
      generatedFiles: [],
      downloads: {},
    }} onReset={vi.fn()} onBack={vi.fn()} />)

    expect(screen.getByText('1/2 项通过，共生成 2 次')).toBeTruthy()
    expect(screen.getByText('1/2 通过')).toBeTruthy()
    expect(screen.getAllByText('检查未通过，报告未返回问题详情').length).toBeGreaterThan(0)
  })

  it('uses readable labels for extension validation checks without backend names', () => {
    render(<WorkflowResults result={{
      taskId: 'extension-validation-labels',
      stage: 'complete',
      status: 'success',
      validationPassed: true,
      generationAttempts: 1,
      events: [],
      validationReport: {
        summary: { total: 4, passed: 4 },
        checks: [
          { id: 'blueprint_contract', passed: true, issues: [] },
          { id: 'change_integrity', passed: true, issues: [] },
          { id: 'blueprint_artifacts', passed: true, issues: [] },
          { id: 'compile', passed: true, issues: [] },
        ],
      },
      generatedFiles: [],
      downloads: {},
    }} onReset={vi.fn()} onBack={vi.fn()} />)

    expect(screen.getByText('生成蓝图契约')).toBeTruthy()
    expect(screen.getByText('文件变更完整性')).toBeTruthy()
    expect(screen.getByText('生成产物内容')).toBeTruthy()
    expect(screen.getByText('整工程编译与测试')).toBeTruthy()
  })
})
