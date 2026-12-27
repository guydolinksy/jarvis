import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Checkbox, Flex, Input, Tag, Typography } from 'antd'
import { ReloadOutlined } from '@ant-design/icons'
import { api, queryClient, useAction, useData } from './api'
import { IconAction, Retry } from './ui'

const path='settings/telegram/links'
type Claim = {claim_id:string; telegram_id:string}
type Bot = {config_id:string; name:string; linked:boolean; pending:Claim|null}
type StartLink = {url:string; expires_in:number}

function ConfirmLink({id,claim,reload}:{id:string;claim:Claim;reload:()=>void}) {
  const {busy,run}=useAction()
  const [code,setCode]=useState('')
  const [approved,setApproved]=useState(false)
  function confirmLink() {
    if (!approved || !/^\d{8}$/.test(code)) return
    setCode('')
    setApproved(false)
    run(async signal=>{
      try {
        await api(path+'/confirm','POST',{config_id:id,claim_id:claim.claim_id,telegram_id:claim.telegram_id,code},signal,204)
      } finally {
        if (!signal.aborted) reload()
      }
    },'Telegram account linked.')
  }
  return <Flex vertical gap={10} style={{width:'100%'}}>
    <Alert type="warning" showIcon message={'Verify Telegram ID '+claim.telegram_id}
      description="Compare this ID with the one in your private bot chat. Never enter a code for someone else. If you did not request this link, let it expire."/>
    <label>Eight-digit code from Telegram
      <Input.Password inputMode="numeric" maxLength={8} autoComplete="off" disabled={busy}
        value={code} onChange={event=>setCode(event.target.value.trim())}/>
    </label>
    <Checkbox checked={approved} disabled={busy} onChange={event=>setApproved(event.target.checked)}>
      I own Telegram ID {claim.telegram_id} and want future messages with this bot to use my signed-in Jarvis account.
    </Checkbox>
    <Button type="primary" style={{alignSelf:'start'}} disabled={!approved || !/^\d{8}$/.test(code)}
      loading={busy} onClick={confirmLink}>Confirm link</Button>
  </Flex>
}

function LinkBot({id,reload}:{id:string;reload:()=>void}) {
  const {busy,run}=useAction()
  const [link,setLink]=useState<{url:string;expires:number}>()
  useEffect(()=>{
    if (!link) return
    const timer=window.setTimeout(()=>setLink(undefined),link.expires-Date.now())
    return ()=>window.clearTimeout(timer)
  },[link])

  function create() {
    run(async signal=>{
      const started=Date.now()
      const {url,expires_in}=await api<StartLink>(path,'POST',{config_id:id},signal)
      const expires=started+expires_in*1000
      if (signal.aborted) return
      if (typeof url!=='string' || !/^https:\/\/t\.me\/[a-zA-Z0-9_]+\?start=[a-zA-Z0-9_-]{1,64}$/.test(url)
        || !Number.isSafeInteger(expires_in) || expires<=Date.now()) throw new Error()
      setLink({url,expires})
    })
  }

  if (!link) return <Button loading={busy} onClick={create}>Link Accounts</Button>
  return <Flex wrap align="center" gap={8}>
    <Button type="primary" href={link.url} target="_blank" rel="noopener noreferrer"
      onClick={event=>{
        if (Date.now()>=link.expires) {event.preventDefault();setLink(undefined)}
      }}>Open Telegram</Button>
    <Typography.Text type="secondary">Expires at {new Date(link.expires).toLocaleTimeString()}</Typography.Text>
    <Button onClick={reload}>Check for code</Button>
    <Button type="link" onClick={()=>setLink(undefined)}>Hide link</Button>
    <Typography.Text>Tap Start in the private bot chat, then return here and check for the confirmation step.</Typography.Text>
  </Flex>
}

export function TelegramLinks() {
  const {data,error,reload}=useData<{configs:Bot[]}>(path)
  const bots=data?.configs
  const linked=JSON.stringify(bots?.filter(bot=>bot.linked).map(bot=>bot.config_id).sort())
  const previous=useRef<string>()
  useEffect(()=>{
    if (!linked) return
    if (previous.current && previous.current!==linked) void queryClient.invalidateQueries({queryKey:['console','settings/primary-connection']})
    previous.current=linked
  },[linked])
  if (error) return <Card title="Telegram"><Retry reload={reload}/></Card>
  if (!bots?.length) return null
  return <Card title="Telegram" extra={<IconAction label="Refresh Telegram connections" icon={<ReloadOutlined/>} onClick={reload}/>}>
    <Flex vertical gap={12}>
      {bots.some(bot=>!bot.linked) && <Typography.Text>
        You can message a bot privately without signing in. To use this Jarvis account for future messages with a bot, choose <strong>Link Accounts</strong>. Keep the one-time link private. Previous chats and credentials stay separate.
      </Typography.Text>}
      {bots.map(bot=><Flex key={bot.config_id} wrap align="center" justify="space-between" gap={8}>
        <Typography.Text strong style={{overflowWrap:'anywhere'}}>
          {bot.name}
          {bots.some(other=>other.config_id!==bot.config_id && other.name===bot.name) && ' · '+bot.config_id}
        </Typography.Text>
        {bot.linked ? <Tag color="green">Linked</Tag> : bot.pending ?
          <ConfirmLink key={bot.pending.claim_id+':'+bot.pending.telegram_id} id={bot.config_id} claim={bot.pending} reload={reload}/> :
          <LinkBot id={bot.config_id} reload={reload}/>}
      </Flex>)}
    </Flex>
  </Card>
}
