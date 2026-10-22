export type ApiErrorDetail = {
  message?: string
  issues?: string[]
}

export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { ...init, credentials: 'include' })
  const type = response.headers.get('content-type') || ''
  const body = type.includes('application/json') ? await response.json() : null
  if (!response.ok) {
    const detail = (body?.detail || body || {}) as ApiErrorDetail
    const issueText = detail.issues?.length ? `\n${detail.issues.join('\n')}` : ''
    if (response.status === 401 && !path.startsWith('/api/auth/')) {
      window.dispatchEvent(new Event('agentbridge:unauthorized'))
    }
    throw new ApiError(`${detail.message || `请求失败（${response.status}）`}${issueText}`, response.status)
  }
  return body as T
}

export function releaseAgentSession(sessionId: string) {
  if (!sessionId) return
  try {
    void fetch(`/api/agent/${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
      credentials: 'include',
      keepalive: true,
    }).catch(() => undefined)
  } catch {
    // Cleanup is best-effort and must never interrupt navigation or reset.
  }
}

export function uploadForm(file: File, field: string, values?: Record<string, string>) {
  const form = new FormData()
  form.append(field, file)
  Object.entries(values || {}).forEach(([key, value]) => form.append(key, value))
  return form
}
