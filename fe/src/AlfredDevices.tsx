import { useEffect, useState } from 'react'
import { Alert, Button, Card, Flex, Popconfirm, Typography } from 'antd'
import { DownloadOutlined } from '@ant-design/icons'
import { api, RequestError, useAction, useData, type Profile } from './api'
import { clearPairing, limitPairing, pairing } from './alfredState'
import { LastUpdated, Retry } from './ui'

type Device={id:string;name:string;created_at:string}
type Preview={name:string;expires_at:string}
const expired='This pairing request is invalid, expired or already used. Start a new request from Alfred.'
const installers=[
  ['Windows','Alfred-Setup.exe'],['macOS','Alfred.dmg'],['Linux','alfred-linux'],
]

function pairingError(reason:unknown,fallback:string) {
  return reason instanceof RequestError && [400,403,404,409,410,422].includes(reason.status) ? expired : fallback
}

function PairDevice({user,reload}:{user:Profile;reload:()=>void}) {
  const [initial,setInitial]=useState(pairing)
  const [preview,setPreview]=useState<Preview>()
  const [error,setError]=useState(initial.invalid?expired:'')
  const [closed,close]=useState(false)
  const {busy,run}=useAction()
  const state=initial.pending?.state
  const deadline=Math.min(initial.pending?.expires??0,preview?Date.parse(preview.expires_at):Infinity)
  function dismiss() {
    clearPairing()
    setInitial(pairing())
    close(true)
  }

  useEffect(()=>{
    if (!state || closed) return
    const controller=new AbortController()
    const {signal}=controller
    api<Preview>('/api/alfred/preview','POST',{state},signal,200).then(result=>{
      if (signal.aborted) return
      const expires=Date.parse(result.expires_at)
      if (!result.name || !Number.isFinite(expires) || expires<=Date.now()) {
        clearPairing();setError(expired);return
      }
      limitPairing(state,expires)
      setPreview(result)
    }).catch(reason=>{
      if (signal.aborted || (reason instanceof RequestError && reason.status===401)) return
      clearPairing()
      setError(pairingError(reason,'Could not verify the device. Start a new request from Alfred.'))
    })
    return ()=>controller.abort()
  },[state,closed])

  useEffect(()=>{
    if (!state || closed || error || busy) return
    const timer=window.setTimeout(()=>{clearPairing();setError(expired)},deadline-Date.now())
    return ()=>window.clearTimeout(timer)
  },[state,deadline,closed,error,busy])

  function register() {
    if (!state || !preview || error || busy) return
    if (Date.now()>=deadline || pairing().pending?.state!==state) {
      clearPairing();setError(expired);return
    }
    // Never replay a registration after an ambiguous response or session redirect.
    clearPairing()
    run(async signal=>{
      try {
        const current=await api<Profile>('me','GET',undefined,signal)
        if (signal.aborted) return
        if (current.id!==user.id || current.org_id!==user.org_id || current.email!==user.email || Date.now()>=deadline) {
          setError('Your account changed or this request expired. Start again from Alfred.')
          return
        }
        await api<Device>('/api/alfred/register','POST',{state},signal,200)
        if (!signal.aborted) dismiss()
      } catch (reason) {
        if (!signal.aborted) setError(pairingError(reason,'Registration could not be confirmed. Check your device list before pairing again.'))
      } finally {
        if (!signal.aborted) reload()
      }
    })
  }

  if (closed || (!state && !error)) return null
  return <Card title="Pair Alfred">
    <Flex vertical gap={12}>
      {error ? <Alert type="warning" message={error}/> : preview ? <>
        <Typography.Text>Register <strong><bdi>{preview.name}</bdi></strong> to your Jarvis account <strong>{user.email}</strong>?</Typography.Text>
        <Typography.Text>Confirm only if you started this request on your own device. Pairing expires at {new Date(deadline).toLocaleString()}.</Typography.Text>
      </> : <Typography.Text>Checking the pairing request…</Typography.Text>}
      <Flex gap={8}>
        {preview && !error && <Button type="primary" loading={busy} onClick={register}>Register device</Button>}
        <Button disabled={busy} onClick={dismiss}>{error?'Dismiss':'Cancel'}</Button>
      </Flex>
    </Flex>
  </Card>
}

export function AlfredDevices({user}:{user:Profile}) {
  const path='/api/alfred/devices'
  const {data,error,reload,updatedAt}=useData<Device[]>(path)
  const {busy,run}=useAction()
  return <>
    <PairDevice user={user} reload={reload}/>
    <Card title="Alfred devices" extra={<LastUpdated at={updatedAt}/>}>
      <Flex vertical gap={12}>
        <Typography.Text>Download Alfred for your computer. Start pairing in Alfred, then review the device and your account here.</Typography.Text>
        <Flex wrap gap={8}>
          {installers.map(([label,file])=><Button key={file} href={'/static/alfred/'+file} download={file} icon={<DownloadOutlined/>}>{label}</Button>)}
        </Flex>
        {error ? <Retry reload={reload}/> : !data ? 'Loading devices…' :
          !data.length ? <Typography.Text type="secondary">No registered devices.</Typography.Text> :
          data.map(device=><Flex key={device.id} align="center" justify="space-between" gap={12} wrap>
            <Flex vertical style={{minWidth:0}}>
              <Typography.Text strong><bdi>{device.name}</bdi></Typography.Text>
              <Typography.Text type="secondary">Registered {new Date(device.created_at).toLocaleString()} · {device.id}</Typography.Text>
            </Flex>
            <Popconfirm title={'Revoke access for '+device.name+'?'} okText="Revoke" disabled={busy}
              onConfirm={()=>run(async signal=>{
                try { await api(path+'/'+encodeURIComponent(device.id),'DELETE',undefined,signal,204) }
                finally { if (!signal.aborted) reload() }
              },'Device access revoked.')}>
              <Button danger disabled={busy} aria-label={'Revoke access for '+device.name}>Revoke access</Button>
            </Popconfirm>
          </Flex>)}
      </Flex>
    </Card>
  </>
}
