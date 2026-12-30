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
        <Typography.Text>Register <strong><bdi>{preview.name}</bdi></strong> to your account <strong>{user.email}</strong>?</Typography.Text>
        <Typography.Text>Confirm only if you started this request on your own device. Pairing expires at {new Date(deadline).toLocaleString()}.</Typography.Text>
      </> : <Typography.Text>Checking the pairing request…</Typography.Text>}
      <Flex gap={8}>
        {preview && !error && <Button type="primary" loading={busy} onClick={register}>Register device</Button>}
        <Button disabled={busy} onClick={dismiss}>{error?'Dismiss':'Cancel'}</Button>
      </Flex>
    </Flex>
  </Card>
}

const codesPath='/api/alfred/codes'
const codeFormat=/^[A-HJ-NP-Z2-9]{4}(?:-[A-HJ-NP-Z2-9]{4}){4}$/

function ManualPairing({user,reload}:{user:Profile;reload:()=>void}) {
  const [issued,setIssued]=useState<{code:string;deadline:number}>()
  const [seconds,setSeconds]=useState(0)
  const [notice,setNotice]=useState('')
  const {busy,run}=useAction()

  useEffect(()=>{
    if (!issued) return
    const {deadline}=issued
    function tick() {
      const left=Math.ceil((deadline-Date.now())/1000)
      if (left>0) setSeconds(left)
      else {
        setIssued(undefined)
        setNotice('Code expired. Generate a new code if you still need to pair.')
      }
    }
    const timer=window.setInterval(tick,1000)
    document.addEventListener('visibilitychange',tick)
    return ()=>{
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange',tick)
    }
  },[issued])

  useEffect(()=>{
    const clear=()=>setIssued(undefined)
    window.addEventListener('pagehide',clear)
    return ()=>window.removeEventListener('pagehide',clear)
  },[])

  function changeCode(cancel:boolean) {
    setIssued(undefined)
    setNotice('')
    run(async signal=>{
      try {
        const current=await api<Profile>('me','GET',undefined,signal)
        if (signal.aborted) return
        if (current.id!==user.id || current.org_id!==user.org_id || current.email!==user.email) {
          setNotice('Your account changed. Reload this page before managing pairing codes.')
          return
        }
        if (cancel) {
          await api(codesPath,'DELETE',undefined,signal,204)
          if (!signal.aborted) setNotice('Any unused pairing code has been cancelled.')
          return
        }
        const result=await api<{code:string;expires_at:string}>(codesPath,'POST',{},signal,200)
        if (signal.aborted) return
        const deadline=Math.min(Date.parse(result.expires_at),Date.now()+600_000)
        const left=Math.ceil((deadline-Date.now())/1000)
        if (typeof result.code!=='string' || !codeFormat.test(result.code) ||
            typeof result.expires_at!=='string' || !/(Z|\+00:00)$/.test(result.expires_at) ||
            !Number.isFinite(left) || left<=0) {
          setNotice('Invalid pairing code or expiry. Cancel the outstanding code before trying again.')
          return
        }
        setSeconds(left)
        setIssued({code:result.code,deadline})
      } catch {
        if (!signal.aborted) setNotice(cancel?'Cancellation could not be confirmed. Try cancelling again.':
          'Could not confirm code creation. Cancel any outstanding code or generate a replacement.')
      }
    })
  }

  return <Flex vertical gap={8}>
    <Typography.Text strong>Pair with a code</Typography.Text>
    <Typography.Text>Enter the code only in Alfred on your own device to connect it to <bdi>{user.email}</bdi>. Keep it private. Each code works once for 10 minutes and replaces any previous code.</Typography.Text>
    {issued && <>
      <strong translate="no" dir="ltr" style={{fontFamily:'monospace',fontSize:18,userSelect:'all'}}>{issued.code}</strong>
      <span role="timer">Expires in {Math.floor(seconds/60)}:{String(seconds%60).padStart(2,'0')} · Shown only once</span>
    </>}
    {notice && <Typography.Text role="status">{notice}</Typography.Text>}
    <Flex wrap gap={8}>
      <Button disabled={busy} onClick={()=>changeCode(false)}>{issued?'Replace code':'Generate pairing code'}</Button>
      {issued && <Button onClick={()=>{
        setIssued(undefined)
        setNotice('Code hidden. It stays valid until used, cancelled, replaced or expired.')
      }}>Hide code</Button>}
      <Button disabled={busy} onClick={()=>changeCode(true)}>Cancel unused code</Button>
    </Flex>
    <Typography.Text type="secondary">After pairing, refresh the list to hide the code and check your device name.</Typography.Text>
    <Button disabled={busy} style={{alignSelf:'start'}} onClick={()=>{setIssued(undefined);setNotice('');reload()}}>Refresh devices</Button>
  </Flex>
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
        <ManualPairing key={JSON.stringify([user.org_id,user.id,user.email])} user={user} reload={reload}/>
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
