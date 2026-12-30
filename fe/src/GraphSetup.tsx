import { ConnectorIntervals, validConfigId, type SyncSettings } from './ConnectorIntervals'
import { useState } from 'react'
import { Button, Card, Checkbox, Flex, Form, Input, Popconfirm, Typography } from 'antd'
import { api, ContractError, required, servicePath, useAction, type ServiceIdentity } from './api'

type GraphApp=SyncSettings & {name:string;tenant:string;client_id:string}
export type GraphCatalog={redirect_uri:string;configs:(GraphApp & {
  config_id:string;configured:boolean;status:string;mailbox:string|null
})[]}
export type GraphAccount={
  platform:'graph';config_id:string;name:string;configured:boolean;status:string
  config:{config_id:string;allow_send:boolean}
}

async function authorize(path:string,signal:AbortSignal,allowSend?:boolean) {
  const body=allowSend===undefined?undefined:{allow_send:allowSend}
  const {url}=await api<{url:string}>(path+'/authorize','POST',body,signal)
  const target=new URL(url)
  if (target.origin!=='https://login.microsoftonline.com' || target.protocol!=='https:' ||
      target.username || target.password) throw new Error('Invalid Microsoft sign-in URL')
  if (!signal.aborted) location.assign(target.href)
}

export function GraphSetup({config,redirectUri,reload}:{
  config:ServiceIdentity & Partial<GraphApp>;redirectUri?:string;reload:()=>void
}) {
  const [form]=Form.useForm<GraphApp & {client_secret?:string}>()
  const {busy,run}=useAction()
  return <Form form={form} layout="vertical" autoComplete="off" disabled={busy}
    initialValues={{sync_interval_seconds:config.sync_interval_seconds,name:config.name,tenant:config.tenant,client_id:config.client_id}}
    onFinish={({name,tenant,client_id,client_secret,sync_interval_seconds})=>{
      form.setFieldValue('client_secret','')
      run(async signal=>{
        const saved=await api<{config_id:string}>(servicePath('graph',config),config.configured?'PUT':'POST',{
          sync_interval_seconds,name:name.trim(),tenant:tenant.trim(),client_id:client_id.trim(),client_secret:client_secret || undefined,
        },signal)
        if (!validConfigId(saved?.config_id) || (config.configured && saved.config_id!==config.config_id))
          throw new ContractError('Microsoft Graph returned an invalid configuration ID. Refresh before retrying.')
        if (!config.configured) {
          try { await authorize('settings/graph/'+encodeURIComponent(saved.config_id),signal) }
          finally { reload() }
        } else reload()
      },config.configured?'Microsoft Graph settings saved.':undefined)
    }}>
    <Typography.Paragraph>Use a Microsoft Entra app for mail. Register this web redirect URI in the app before authorizing the service mailbox.</Typography.Paragraph>
    {redirectUri && <Typography.Paragraph code copyable>{redirectUri}</Typography.Paragraph>}
    <Form.Item name="name" label="Connector name" rules={required}><Input maxLength={100}/></Form.Item>
    <Form.Item name="tenant" label="Directory (tenant) ID" rules={required}><Input/></Form.Item>
    <Form.Item name="client_id" label="Application (client) ID" rules={required}><Input/></Form.Item>
    <Form.Item name="client_secret" label="Client secret value" rules={config.configured?undefined:required}
      extra={config.configured?'Leave blank to keep the saved secret.':undefined}>
      <Input.Password autoComplete="new-password"/>
    </Form.Item>
    <ConnectorIntervals platform="graph"/>
    <Typography.Paragraph>Authorize the assistant to read and send mail from the service mailbox. Users connect their own mailboxes separately in My connections.</Typography.Paragraph>
    <Button type="primary" htmlType="submit" loading={busy} disabled={!redirectUri}>
      {config.configured?'Save settings':'Save and authorize service mailbox'}
    </Button>
  </Form>
}

export function GraphMailbox({id,mailbox,authorized,status}:{
  id:string;mailbox?:string|null;authorized?:boolean;status?:string
}) {
  const {busy,run}=useAction()
  const connected=authorized && status!=='reconnect'
  return <Flex vertical gap={8} align="start">
    <div><strong>Microsoft Graph</strong> · {mailbox || 'Service mailbox'} · {connected?status:'Authorization required'}</div>
    <Typography.Text type="secondary">Configuration ID · {id}</Typography.Text>
    <Button data-actions="true" loading={busy} onClick={event=>{
      event.stopPropagation()
      run(signal=>authorize('settings/graph/'+encodeURIComponent(id),signal))
    }}>{connected?'Reauthorize':'Authorize'} service mailbox</Button>
  </Flex>
}

export function PersonalGraph({account,reload}:{account:GraphAccount;reload:()=>void}) {
  const {name,configured,status,config_id,config}=account
  const {busy,run}=useAction()
  const [allowSend,setAllowSend]=useState(configured && config.allow_send)
  const path='platforms/graph/'+encodeURIComponent(config_id)
  const reconnect=status==='reconnect'
  const disable=configured && config.allow_send && !allowSend
  return <Card title="Microsoft Graph">
    <Flex vertical gap={10}>
      <strong>{name}</strong>
      <Typography.Text type="secondary">Configuration ID · {config_id}</Typography.Text>
      <div>{reconnect?'Reconnect required':configured?'Continuous mail sync · '+status:'Not connected'}
        {configured && (config.allow_send?' · Sending allowed':' · Sending off')}</div>
      <div>Sign in with your own Microsoft account to sync mail. Calendar access is separate.</div>
      <Checkbox checked={allowSend} disabled={busy} onChange={event=>setAllowSend(event.target.checked)}>
        Allow send from my mailbox
      </Checkbox>
      <Flex gap={10} wrap>
        {disable ? <Button type="primary" loading={busy} onClick={()=>run(async signal=>{
          await api(path,'PUT',{allow_send:false},signal,204)
          reload()
        },'Sending disabled.')}>Disable sending</Button> :
          <Button type="primary" loading={busy} onClick={()=>run(signal=>authorize(path,signal,allowSend))}>
            {configured && allowSend && !config.allow_send?'Authorize sending':configured?'Reconnect with Microsoft':'Connect with Microsoft'}
          </Button>}
        {configured && <Popconfirm title={'Disconnect '+name+'?'} disabled={busy}
          description="The assistant will stop syncing and sending from your mailbox through this connection."
          onConfirm={()=>run(async signal=>{
            await api(path,'DELETE',undefined,signal,204)
            reload()
          },'Mailbox disconnected.')}>
          <Button danger disabled={busy}>Disconnect</Button>
        </Popconfirm>}
      </Flex>
    </Flex>
  </Card>
}
