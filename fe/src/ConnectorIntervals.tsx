import { Form, InputNumber } from 'antd'
import { platforms, type Platform } from './api'

export type PollSettings={poll_interval_seconds:number}
export type SyncSettings={sync_interval_seconds:number}
export type Intervals=PollSettings & SyncSettings

function limits(platform:Platform) {
  return {
    poll_interval_seconds:platform==='graph'?undefined:platform==='telegram'?20:120,
    sync_interval_seconds:['email','graph','slack','mattermost'].includes(platform)?86400:undefined,
  }
}

export function validConfigId(id:unknown):id is string {
  return typeof id==='string' && /^[0-9a-f]{32}$/.test(id)
}

export function validAuthservId(value:unknown) {
  if (typeof value!=='string' || value.length>253) return false
  const labels=value.split('.')
  return labels.length>=2 && /^[a-z]+$/i.test(labels.at(-1)!) &&
    labels.every(label=>/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(label))
}

export function settingsProblem(platform:Platform,value:{configs:unknown[];redirect_uri?:string}) {
  const label=platforms[platform]
  if (!Array.isArray(value?.configs)) return label+' settings response is missing a valid configs list.'
  if (platform==='graph' && (typeof value.redirect_uri!=='string' || !value.redirect_uri.trim()))
    return 'Microsoft Graph settings response is missing the redirect URI.'
  const ids=new Set<string>()
  const bounds=limits(platform)
  for (const [index,item] of value.configs.entries()) {
    const prefix=label+' configuration '+(index+1)
    if (!item || typeof item!=='object' || !('config_id' in item) || !validConfigId(item.config_id))
      return prefix+' has a missing or invalid config_id.'
    if (ids.has(item.config_id)) return prefix+' has a duplicate config_id.'
    ids.add(item.config_id)
    if (platform==='email' && (!('trusted_authserv_id' in item) || !validAuthservId(item.trusted_authserv_id)))
      return prefix+' requires a valid receiving server hostname in trusted_authserv_id.'
    for (const key of ['poll_interval_seconds','sync_interval_seconds'] as const) {
      const max=bounds[key]
      if (max===undefined) {
        if (key in item) return prefix+' contains unsupported '+key+'.'
        continue
      }
      const seconds=(item as Partial<Intervals>)[key]
      if (typeof seconds!=='number' || !Number.isInteger(seconds) || seconds<1 || seconds>max)
        return prefix+' requires '+key+' as a whole number from 1 to '+max+'.'
    }
  }
}

type ChatSettings=Partial<Intervals> & {name?:string}
export function settingsChanges(saved:ChatSettings,values:ChatSettings) {
  const changes:ChatSettings={}
  for (const key of ['poll_interval_seconds','sync_interval_seconds'] as const) {
    if (values[key]!==undefined && values[key]!==saved[key]) changes[key]=values[key]
  }
  if (values.name && values.name!==saved.name) changes.name=values.name
  return changes
}

function Seconds({name,title,max,hint}:{
  name:keyof Intervals;title:string;max:number;hint?:string
}) {
  const range='1–'+max.toLocaleString('en-US')
  return <Form.Item name={name} label={title+' (seconds)'} extra={hint}
    rules={[{required:true,type:'integer',min:1,max,message:'Enter a whole number of seconds in the range '+range+'.'}]}>
    <InputNumber step={1} addonAfter={range} style={{width:'100%'}}/>
  </Form.Item>
}

export function ConnectorIntervals({platform}:{platform:Platform}) {
  const jabber=platform==='jabber'
  const telegram=platform==='telegram'
  const {poll_interval_seconds:poll,sync_interval_seconds:sync}=limits(platform)
  return <>
    {poll!==undefined && <Seconds name="poll_interval_seconds" max={poll}
      title={jabber?'Directory refresh interval':telegram?'Long poll timeout':platform==='email'?'Service inbox polling interval':'Service polling interval'}
      hint={jabber?'Only the directory refresh uses this interval. XMPP messages arrive live.':
        telegram?'Telegram can return messages immediately. This limits how long each request waits for updates.':undefined}/>}
    {sync!==undefined &&
      <Seconds name="sync_interval_seconds" max={sync}
        title={platform==='graph'?'Service and personal mailbox sync interval':platform==='email'?'Personal IMAP sync interval':'Personal sync interval'}/>}
  </>
}
