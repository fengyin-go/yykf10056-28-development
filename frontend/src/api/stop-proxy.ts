import { request } from './client'

export type ApiRecord = Record<string, any>

async function requestJson<T = ApiRecord>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  const text = await response.text()
  const data = (text ? JSON.parse(text) : {}) as T & { detail?: unknown; message?: string }
  if (!response.ok) {
    const detail = data.detail
    const message = Array.isArray(detail)
      ? detail.map((item: any) => item?.msg ?? String(item)).join('；')
      : typeof detail === 'string'
        ? detail
        : data.message || `接口返回 ${response.status}`
    throw new Error(message)
  }
  return data
}

function post(path: string, body: ApiRecord): Promise<ApiRecord> {
  return requestJson(path, { method: 'POST', body: JSON.stringify(body) })
}

function query(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

export const stopProxyApi = {
  snapshot: () => requestJson<ApiRecord>('/api/stop-proxy/snapshot'),
  myContext: (person: string) => requestJson<ApiRecord>(`/api/stop-proxy/my-context${query({ person })}`),
  permissions: (person?: string) => requestJson<ApiRecord>(`/api/stop-proxy/permissions${query({ person })}`),
  receipts: (person?: string) => requestJson<ApiRecord>(`/api/stop-proxy/receipts${query({ person })}`),
  todos: (params: Record<string, string> = {}) => requestJson<ApiRecord>(`/api/stop-proxy/todos${query(params)}`),
  reconcile: (params: Record<string, string> = {}) => requestJson<ApiRecord>(`/api/stop-proxy/reconcile${query(params)}`),
  recover: (body: ApiRecord) => post('/api/stop-proxy/recover', body),
  bootstrap: (scenario = 'handover', reset = true) => post('/api/stop-proxy/bootstrap', { scenario, reset }),
  grant: (body: ApiRecord) => post('/api/stop-proxy/grants', body),
  submitGate: (body: ApiRecord) => post('/api/stop-proxy/gate-submissions', body),
  prepare: (body: ApiRecord) => post('/api/stop-proxy/prepare', body),
  sign: (body: ApiRecord) => post('/api/stop-proxy/sign-offs', body),
  command: (command: string, payload: ApiRecord = {}) => post('/api/stop-proxy/commands', { command, ...payload }),
}
