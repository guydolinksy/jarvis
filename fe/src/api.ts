import './alfredState'
import { useEffect, useRef, useState } from 'react'
import { QueryClient, useQuery } from '@tanstack/react-query'
import { App } from 'antd'

export type Profile = { id: string; name: string; email: string; org_id: string; admin: boolean }
export class RequestError extends Error {
  constructor(readonly status: number) {
    const messages: Record<number, string> = {
      401: 'Please renew your session.', 403: 'You do not have permission for this action.',
      404: 'This item is no longer available.', 409: 'Conflict. Check the latest settings before trying again.',
      422: 'Check your entries and try again.', 429: 'Too many requests. Try again shortly.',
    }
    super(messages[status] || 'Request failed. Check the current status before retrying.')
  }
}

export class ContractError extends RequestError {
  constructor(message:string,status=0) {
    super(status)
    this.message=message
  }
}

export async function api<T = void>(path: string, method = 'GET', data?: unknown, signal?: AbortSignal, expectedStatus?: number): Promise<T> {
  const url=path.startsWith('/api/alfred/') ? path : '/api/v1/'+path
  const response = await fetch(url, {
    method, credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy:'origin', signal,
    headers: data === undefined ? {} : {'Content-Type': 'application/json'},
    body: data === undefined ? undefined : JSON.stringify(data),
  })
  if (!response.ok) {
    if (response.status === 401 && path !== 'auth/logout' && !signal?.aborted) {
      // Library grants expire independently of the console session.
      if (/^resources(\/|$)/.test(path)) await api('me', 'GET', undefined, signal)
      else window.dispatchEvent(new Event('session-expired'))
    }
    if ([409,422].includes(response.status) && /^(settings|platforms)(\/|$)/.test(path)) {
      const body=await response.json().catch(()=>null)
      if (/^settings\/email(\/|$)/.test(path) && typeof body?.detail==='string' && body.detail.includes('trusted_authserv_id'))
        throw new ContractError('Email requires a valid trusted_authserv_id. Check the trusted receiving server hostname.',response.status)
      if (connectorErrors.has(body?.detail)) throw new ContractError(body.detail,response.status)
    }
    throw new RequestError(response.status)
  }
  if (expectedStatus !== undefined && response.status !== expectedStatus) throw new RequestError(response.status)
  return response.status === 204 ? undefined as T : response.json()
}

export function errorText(error: unknown) {
  return error instanceof RequestError ? error.message : 'Could not confirm the request. Check the current status before retrying.'
}

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      gcTime: 0,
      staleTime: 5_000,
      refetchIntervalInBackground: false,
      retry: false,
    },
    mutations: { retry: false },
  },
})

export function useData<T>(path: string | null, delay = 0, validate?: (data:T)=>string|undefined) {
  const [ready, setReady] = useState(delay ? null : path)
  useEffect(() => {
    if (!delay) return
    const timer = setTimeout(() => setReady(path), delay)
    return () => clearTimeout(timer)
  }, [path, delay])
  const enabled = !!path && (!delay || ready === path)
  const query = useQuery<T, RequestError>({
    queryKey: ['console', path],
    enabled,
    queryFn: async ({signal}) => {
      try {
        const data=await api<T>(path!, 'GET', undefined, signal)
        const problem=validate?.(data)
        if (problem) throw new ContractError(problem)
        return data
      } catch (error) {
        if (signal.aborted || error instanceof RequestError) throw error
        if (validate && error instanceof SyntaxError) throw new ContractError('The server returned invalid JSON.')
        throw new RequestError(0)
      }
    },
    refetchInterval: query => query.state.error instanceof ContractError || [401, 403].includes(query.state.error?.status ?? 0) ? false : 30_000,
  })
  const denied = query.error instanceof ContractError || [401, 403, 404].includes(query.error?.status ?? 0)
  return {
    data: enabled && !denied ? query.data : undefined,
    error: query.error ?? undefined,
    updatedAt: query.dataUpdatedAt,
    reload: () => { if (enabled) void query.refetch() },
  }
}

export function useAction() {
  const { message } = App.useApp()
  const [busy, setBusy] = useState(false)
  const active = useRef<AbortController>()
  useEffect(() => () => active.current?.abort(), [])
  async function run(action: (signal: AbortSignal) => Promise<unknown>, success?: string) {
    if (active.current) return
    const controller = new AbortController()
    active.current = controller
    setBusy(true)
    try {
      await action(controller.signal)
      if (success && !controller.signal.aborted) message.success(success)
    } catch (error) {
      if (!controller.signal.aborted) message.error(errorText(error))
    } finally {
      active.current = undefined
      setBusy(false)
    }
  }
  return { busy, run }
}

export const platforms = { jabber: 'Cisco Jabber', slack: 'Slack', mattermost: 'Mattermost', teams: 'Microsoft Teams', telegram: 'Telegram', email: 'Email', graph: 'Microsoft Graph' }
// Only fixed connector diagnostics may be displayed. Other response bodies stay private.
const connectorErrors=new Set([
  'Slack config_id does not match the selected team_id.',
  'Slack requires both bot and app credentials.',
  'Slack personal sync requires a continuous grant.',
  'Slack personal configuration ID does not match the saved grant.',
])
for (const platform of Object.keys(platforms)) {
  connectorErrors.add(platform+' config_id must contain 32 lowercase hexadecimal characters.')
  connectorErrors.add(platform+' config_id does not identify an available service.')
  for (const field of ['poll_interval_seconds','sync_interval_seconds']) {
    connectorErrors.add(platform+' requires '+field+'.')
    connectorErrors.add(platform+' does not accept '+field+'.')
    const max=field==='sync_interval_seconds'?86400:platform==='telegram'?20:120
    connectorErrors.add(platform+' '+field+' must be an integer from 1 to '+max+'.')
  }
}
export type Platform = keyof typeof platforms
export type ServiceIdentity = {configured:false;config_id?:never} | {configured:true;config_id:string}
export function servicePath(platform:Platform,config:ServiceIdentity) {
  const collection='settings/'+platform
  return config.configured ? collection+'/'+encodeURIComponent(config.config_id) : collection
}
export function isPersonalPlatform(value:string|null): value is Exclude<Platform,'teams'|'telegram'> {
  return value==='jabber' || value==='slack' || value==='mattermost' || value==='email' || value==='graph'
}
const params=new URLSearchParams(location.search)
const graph=params.get('graph')
const result=params.get('result')
export const graphReturn=(graph==='service' || graph==='personal') && (result==='success' || result==='error') ? result : undefined
if (graphReturn) history.replaceState(null,'',graph==='service'?'/#overview':'/#connections')
const target=graphReturn ? (graph==='personal'?'graph':null) : params.get('platform')
export const requested = isPersonalPlatform(target) || target==='outlook' ? target : undefined
if (requested) history.replaceState(null, '', '/#connections')
export const split = (value = '') => [...new Set(value.split(/[\s,]+/).filter(Boolean))]
export const required = [{required: true, whitespace: true}]
