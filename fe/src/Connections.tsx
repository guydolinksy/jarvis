import { useEffect, useState } from 'react'
import { Alert, Button, Card, Modal, Empty, Flex, Form, Input, Popconfirm, Select, Typography } from 'antd'
import { api, queryClient, servicePath, type ServiceIdentity, isPersonalPlatform, platforms, requested, required, split, useAction, useData, type Platform } from './api'
import { ArrowLeftOutlined, ArrowRightOutlined, SaveOutlined, ReloadOutlined, DeleteOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons'
import { MattermostSetup } from './MattermostSetup'
import { IconAction, closeIcon, deletePrompt, rowClick, DashboardSection, LastUpdated, QuickAction, Retry } from './ui'

const teamsRegions = ['emea','amer','apac'] as const
type TeamsRegion = typeof teamsRegions[number]
type Service = {
  name?:string
  region?:TeamsRegion
  host?:string; search_jid?:string; jid?:string; team_id?:string; user_id?:string
  base_url?:string; username?:string
  muc_domains?:string[]; allowed_recipients?:string[]
} & ServiceIdentity
const identities = {
  teams: {username:'Dedicated Teams account email'},
  jabber: {jid:'Service Jabber ID without resource',host:'XMPP hostname'},
  slack: {team_id:'Workspace ID',user_id:'Service account user ID'},
}
const setupHelp = {
  jabber: 'Ask your Jabber administrator for the dedicated account, XMPP server and optional XEP-0055 directory domain. Jarvis uses this server for the account’s credentials and the directory for email lookups.',
  teams: 'Use a dedicated work account that can sign in without interactive prompts. Choose its Teams Web region and list the people Jarvis may contact.',
  slack: 'Choose a dedicated Slack account. Copy its member ID from the profile and the workspace ID from the workspace URL. Use a token for that account in the same workspace.',
}
const fieldHelp = {
  jid:'Enter the bare account address, for example jarvis@example.org. Omit the resource suffix.',
  host:'Enter the trusted server that will receive the account credentials, for example xmpp.example.org. Omit the scheme and port.',
  team_id:'The ID begins with T, as in app.slack.com/client/T12345678/…',
  user_id:'Use the member ID beginning with U or W. A display name will not work.',
  username:'Enter the full sign-in address, for example jarvis@example.org.',
}
type Fields = {
  name?:string
  region?:TeamsRegion
  secret?:string; username?:string
  host?:string; search_jid?:string; jid?:string; team_id?:string; user_id?:string
  allowed_recipients?:string; muc_domains?:string
}
function ServiceForm({platform,config,reload}:{platform:Exclude<Platform,'mattermost'>;config:Service;reload:()=>void}) {
  const [form]=Form.useForm()
  useEffect(() => {
    if (!form.isFieldsTouched()) form.resetFields()
  }, [config, form])
  const {busy,run}=useAction()
  const jabber=platform==='jabber'
  const teams=platform==='teams'
  const password=jabber || teams
  const path=servicePath(platform,config)
  const fields=Object.entries(identities[platform]) as ['host'|'jid'|'team_id'|'user_id'|'username',string][]
  function save(values: Fields) {
    const account=Object.fromEntries(fields.map(([key])=>[key,(values[key]??'').trim()]))
    const changed=fields.some(([key])=>account[key]!==config[key])
    if ((!config.configured || changed) && !values.secret) {
      form.setFields([{name:'secret',errors:['Enter the new service credential.']}]);return
    }
    const recipients=split(values.allowed_recipients)
    const body={...account,
      ...(values.name?.trim()?{name:values.name.trim()}:{}),
      ...(teams?{region:values.region}:{}),
      ...(jabber?{search_jid:(values.search_jid ?? '').trim().toLowerCase(),muc_domains:split(values.muc_domains?.toLowerCase())}:{}),
      ...(jabber || teams?{allowed_recipients:recipients}:{}),
      ...(values.secret?{[password?'password':'token']:values.secret}:{})}
    if (config.configured && !changed && !values.secret &&
        (!teams || values.region===(config.region ?? 'emea')) &&
        (!jabber || (body.search_jid===(config.search_jid ?? '') &&
          JSON.stringify(body.muc_domains)===JSON.stringify(config.muc_domains ?? []))) &&
        (!(teams || jabber) || JSON.stringify(recipients)===JSON.stringify(config.allowed_recipients ?? []))) {
      run(async signal=>{await api(path,'PATCH',{name:body.name},signal,204);reload()},'Connector saved.')
      return
    }
    form.setFieldValue('secret','')
    run(async signal=>{await api(path,config.configured?'PUT':'POST',body,signal,config.configured?204:201);form.resetFields();reload()},'Service settings saved.')
  }
  return <Flex vertical gap={12}>
    <details><summary style={{cursor:'pointer'}}>Setup help</summary>{setupHelp[platform]}</details>
    <Form form={form} layout="vertical" autoComplete="off" disabled={busy} onFinish={save}
      initialValues={{...config,name:config.configured ? config.name || platforms[platform] : undefined,...(teams?{region:config.region ?? 'emea'}:{}),muc_domains:config.muc_domains?.join('\n'),allowed_recipients:config.allowed_recipients?.join('\n')}}>
      <Form.Item name="name" label="Connector name" rules={config.configured?required:undefined}><Input placeholder={platforms[platform]} maxLength={100}/></Form.Item>
      {fields.map(([key,label])=><Form.Item key={key} name={key} label={label} tooltip={fieldHelp[key]} rules={required}><Input type={teams?'email':'text'}/></Form.Item>)}
      {jabber && <Form.Item name="search_jid" label="XEP-0055 directory service domain"
        rules={[{validator:async (_,raw?:string)=>{
          const domain=raw?.trim()
          if (domain && (domain.length>253 || domain.split('.').some(part=>!/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(part))))
            throw new Error('Enter a DNS domain without a username, scheme, port or path.')
        }}]}
        tooltip="Leave blank to disable directory matching.">
        <Input placeholder="search.example.org" spellCheck={false}/>
      </Form.Item>}
      {teams && <Form.Item name="region" label="Teams Web region" rules={required}>
        <Select options={teamsRegions.map(value=>({value,label:value.toUpperCase()}))}/>
      </Form.Item>}
      <Form.Item name="secret" label={password?'Service password':'Service token'} extra={config.configured?'Leave blank to keep the current credential.':undefined}>
        <Input.Password autoComplete="new-password"/>
      </Form.Item>
      {teams && <Form.Item name="allowed_recipients" label="Allowed outbound recipients" extra="One email per line. Exclude the service account.">
        <Input.TextArea rows={4}/>
      </Form.Item>}
      {jabber && <>
        <Form.Item name="muc_domains" label="Trusted room service domains" extra="One domain per line. Leave blank to skip room joins."><Input.TextArea rows={3}/></Form.Item>
        <Form.Item name="allowed_recipients" label="Allowed outbound recipients" extra="One bare Jabber ID per line. Exclude the service account."><Input.TextArea rows={4}/></Form.Item>
      </>}
      <IconAction label="Save" icon={<SaveOutlined/>} type="primary" htmlType="submit"/>
    </Form>
  </Flex>
}

type CatalogProps = {
  enabled: Platform[]
  loading: boolean
  updatedAt: number
  error?: Error
  reload: () => void
}

type SavedService = Extract<Service,{configured:true}>
type ConfigList = {configs:SavedService[]}
const emptyService:Service = {configured:false}

function serviceLabel(platform:Platform,config:Service) {
  const instance = config.base_url || config.host || config.team_id || config.region?.toUpperCase()
  const account = config.username || config.jid || config.user_id
  return [platforms[platform],instance,account].filter(Boolean).join(' · ')
}

export function Connectors({enabled, loading, error, reload, updatedAt}: CatalogProps) {
  const [editing,setEditing]=useState<{platform:Platform;config:SavedService}>()
  const {busy,run}=useAction()
  const [adding, setAdding] = useState<Platform | 'catalog'>()
  const sources = {
    teams: useData<ConfigList>(enabled.includes('teams') ? 'settings/teams' : null),
    jabber: useData<ConfigList>(enabled.includes('jabber') ? 'settings/jabber' : null),
    slack: useData<ConfigList>(enabled.includes('slack') ? 'settings/slack' : null),
    mattermost: useData<ConfigList>(enabled.includes('mattermost') ? 'settings/mattermost' : null),
  }
  const available = enabled.filter(key=>sources[key].data && !sources[key].error)
  const failed = enabled.filter(key=>sources[key].error)
  const pending = loading || enabled.some(key=>!sources[key].data && !sources[key].error)
  const selected = adding && adding!=='catalog' && available.includes(adding) ? adding : undefined
  const configured = available.flatMap(platform=>sources[platform].data!.configs.map(config=>({platform,config})))

  function refreshPlatform(platform:Platform) {
    sources[platform].reload()
    void queryClient.invalidateQueries({predicate:query=>query.queryKey[0]==='console' &&
      String(query.queryKey[1]).startsWith('overview/users?')})
  }
  function controls(platform:Platform,config:Service) {
    function refresh() {
      setAdding(undefined)
      setEditing(undefined)
      refreshPlatform(platform)
    }
    return platform==='mattermost' ?
      <MattermostSetup config={config} reload={refresh}/> :
      <ServiceForm platform={platform} config={config} reload={refresh}/>
  }

  return <>
    <DashboardSection title="Connectors"
      extra={<QuickAction label="Add connector" icon={<PlusOutlined/>} disabled={!!error || !available.length} onClick={()=>setAdding('catalog')}/>}
      updatedAt={Math.min(updatedAt,...enabled.map(key=>sources[key].updatedAt))}
      error={error ? 'Could not load the connector catalog.' : undefined}
      configured={pending || error || failed.length ? null : configured.length}>
      <Flex vertical gap={16}>
        {error && <IconAction label="Retry" icon={<ReloadOutlined/>} onClick={reload}/>}
        {!error && !pending && !configured.length && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={available.length ? 'No accounts yet.' :
            failed.length ? 'Could not load connector settings. Retry below.' : 'No connectors are enabled for this deployment.'}/>}
        {failed.map(key=><Alert key={key} type="warning" message={'Could not load '+platforms[key]+' settings.'}
          action={<IconAction label="Retry" icon={<ReloadOutlined/>} onClick={sources[key].reload}/>}/>)}
        {configured.map(({platform,config})=>{
          const name=config.name || platforms[platform]
          const instance=config.base_url || config.host || config.team_id || config.region?.toUpperCase()
          const account=config.username || config.jid || config.user_id
          return <Card key={config.config_id} size="small" style={{cursor:busy?'default':'pointer'}}
            onClick={event=>{if (!busy && rowClick(event)) setEditing({platform,config})}} title={<span style={{whiteSpace:'normal',overflowWrap:'anywhere'}}>{name}</span>}
            extra={<Flex data-actions="true" gap={4}>
              <IconAction type="text" icon={<EditOutlined/>} label="Edit" aria-label={'Edit '+name}
                disabled={busy} onClick={()=>setEditing({platform,config})}/>
              <Popconfirm title={'Remove '+name+'?'} description={serviceLabel(platform,config)}
                {...deletePrompt} disabled={busy}
                onConfirm={()=>run(async signal=>{
                  await api(servicePath(platform,config),'DELETE',undefined,signal,204)
                  refreshPlatform(platform)
                },'Connector removed.')}>
                <span><IconAction type="text" danger disabled={busy} icon={<DeleteOutlined/>} label="Delete" aria-label={'Delete '+name}/></span>
              </Popconfirm>
            </Flex>}>
            <Flex vertical gap={4} style={{overflowWrap:'anywhere'}}>
              {instance && <div><strong>{platforms[platform]} {({mattermost:'URL',jabber:'host',teams:'region',slack:'workspace'})[platform]}</strong> {instance}</div>}
              <div><strong>Account</strong> {account || 'Unavailable'}</div>
            </Flex>
          </Card>
        })}
      </Flex>
    </DashboardSection>
    <Modal closeIcon={closeIcon} open={!!editing} title={editing && 'Edit '+platforms[editing.platform]+' connector'}
      centered width={620} footer={null} destroyOnHidden onCancel={()=>setEditing(undefined)}
      styles={{body:{maxHeight:'72vh',overflowY:'auto',paddingInline:4}}}>
      {editing && <div key={editing.config.config_id}>{controls(editing.platform,editing.config)}</div>}
    </Modal>
    <Modal closeIcon={closeIcon} open={!!adding} centered width={620} footer={null} destroyOnHidden
      styles={{body:{maxHeight:'72vh',overflowY:'auto',paddingInline:4}}}
      onCancel={()=>setAdding(undefined)} title={selected ? 'Add '+platforms[selected] : 'Add connector'}>
      {selected ? <Flex vertical gap={18} key={selected}>
        <IconAction label="Back" icon={<ArrowLeftOutlined/>} onClick={()=>setAdding('catalog')}/>
        {controls(selected,emptyService)}
      </Flex> : <Flex vertical gap={14}>
        {!available.length && <Alert type="warning" message="Retry loading connector settings."/>}
        {available.map(key=><Flex key={key} align="center" justify="space-between" style={{cursor:'pointer'}} onClick={()=>setAdding(key)}>
          {platforms[key]}<IconAction label="Select" aria-label={'Select '+platforms[key]} icon={<ArrowRightOutlined/>}/>
        </Flex>)}
      </Flex>}
    </Modal>
  </>
}

type Site = {config_id:string; base_url:string; account:string}
type Account = {sites?:Site[];platform:Platform;status:string;configured:boolean;config?:{config_id?:string;team_id?:string;user_id?:string;channel_ids?:string[]}}
function Personal({account,reload}:{account:Account;reload:()=>void}) {
  const {platform,config,configured,status}=account
  const slack=platform==='slack'
  const sites=account.sites ?? []
  const savedSite=sites.find(site=>site.config_id===config?.config_id)
  const path='platforms/'+platform
  const [form]=Form.useForm()
  const selectedId=Form.useWatch('config_id',form)
  const changedSite=!slack && configured && selectedId!==savedSite?.config_id
  useEffect(() => {
    if (!form.isFieldsTouched()) form.resetFields()
  }, [config, form, savedSite])
  const selectedSite=sites.find(site=>site.config_id===selectedId)
  useEffect(()=>{
    if (!slack && form.getFieldValue('token')) form.setFieldValue('token','')
  },[form,slack,selectedSite?.base_url,selectedSite?.account])
  const {busy,run}=useAction()
  return <Card title={platforms[platform]} extra={configured?'Mining · '+status:'Not connected'}>
    <Form form={form} layout="vertical" autoComplete="off" disabled={busy}
      initialValues={{...config,config_id:savedSite?.config_id,channel_ids:config?.channel_ids?.join(', ')}}
      onFinish={({channel_ids,team_id,user_id,token,config_id})=>{
        const ids=split(channel_ids)
        const pattern=slack?/^[A-Z0-9]+$/:/^[a-z0-9]{26}$/
        if (!ids.length || ids.some(id=>!pattern.test(id))) {
          form.setFields([{name:'channel_ids',errors:['Enter valid channel IDs.']}]);return
        }
        form.setFieldValue('token','')
        run(async signal=>{
          await api(path,'PUT',{config:{channel_ids:ids,...(slack?{team_id:team_id.trim(),user_id:user_id.trim()}:{config_id})},credentials:{token}},signal)
          form.resetFields()
          reload()
        },'Connected. Start mining here or return to Chat.')
      }}>
      {!slack && <Form.Item label="Mattermost site and service account" name="config_id"
        extra="Choose the account for this import. Use your personal token from the selected site."
        rules={[{validator:async (_,value)=>{
          if (!sites.some(site=>site.config_id===value)) throw new Error('Choose an available Mattermost account.')
        }}]}>
        <Select showSearch optionFilterProp="label" placeholder="Choose a site and account"
          onChange={()=>form.setFieldsValue({token:'',channel_ids:''})}
          options={sites.map(site=>({value:site.config_id,label:site.base_url+' · '+site.account}))}/>
      </Form.Item>}
      {changedSite && savedSite && <Alert type="info" message={'Saving replaces your import from '+savedSite.base_url+' · '+savedSite.account+'.'}/>}
      {!slack && !sites.length && <Alert type="warning" message="No Mattermost accounts are available. Contact your administrator."/>}
      {slack && <>
        <Form.Item label="Workspace ID" name="team_id" rules={required}><Input/></Form.Item>
        <Form.Item label="Slack user ID" name="user_id" rules={required}><Input/></Form.Item>
      </>}
      <Form.Item label="Channel IDs, separated by spaces or commas" name="channel_ids" rules={required}><Input/></Form.Item>
      <Form.Item label={slack?'User OAuth token':'Personal access token'} name="token" rules={required}><Input.Password autoComplete="new-password"/></Form.Item>
      <Flex wrap gap={10}>
        <Button htmlType="submit" type="primary" disabled={!slack && !sites.length}>{configured?'Replace credentials':'Connect'}</Button>
        {configured && <>
          <Button disabled={busy||changedSite||(!slack&&!savedSite)||['queued','running'].includes(status)} onClick={()=>run(async signal=>{
            await api(path+'/mine','POST',{},signal);reload()
          },'Mining queued.')}>Start mining</Button>
          <Popconfirm disabled={changedSite || busy} title={savedSite?'Disconnect your import from '+savedSite.base_url+' · '+savedSite.account+'?':'Remove your saved credentials?'} onConfirm={()=>run(async signal=>{
            await api(path,'DELETE',undefined,signal);reload()
          },'Disconnected.')}><Button danger disabled={changedSite}>Disconnect</Button></Popconfirm>
        </>}
      </Flex>
    </Form>
  </Card>
}

function Alfred({configured:saved,reload}:{configured:boolean;reload:()=>void}) {
  const [token,reveal]=useState('')
  const {busy,run}=useAction()
  function change(revoke:boolean) {
    if (saved && !confirm(revoke?'Revoke the upload token and stop future uploads?':'Replace the token? Alfred will need the new one.')) return
    run(async signal=>{
      const data=await api<{token:string}|undefined>('alfred/jabber/token',revoke?'DELETE':'POST',undefined,signal)
      reveal(data?.token??'');reload()
    })
  }
  return <Card title="Jabber via Alfred">
    <p>Alfred uploads chats from your device. No personal Jabber password is required.</p>
    <Flex wrap gap={12}>
      <Button disabled={busy} onClick={()=>change(false)}>{saved?'Replace':'Create'} upload token</Button>
      {saved && <Button disabled={busy} danger onClick={()=>change(true)}>Revoke token</Button>}
    </Flex>
    {token && saved && <><p>Copy this upload-only token into Alfred now. It is shown only once.</p>
      <Input readOnly spellCheck={false} value={token} onClick={e=>e.currentTarget.select()}/>
      <Button onClick={()=>reveal('')}>Hide token</Button></>}
  </Card>
}

function chatLink(value?:string) {
  if (!value || !URL.canParse(value)) return
  const url=new URL(value)
  if (['http:','https:'].includes(url.protocol) && !url.username && !url.password && /\/c\/[A-Za-z0-9_-]+$/.test(url.pathname)) return url.href
}

type PrimarySettings = {primary:string|null;connections:{config_id:string;platform:Platform;name:string}[]}

function PrimaryConnection() {
  const path='settings/primary-connection'
  const {data,error,reload,updatedAt}=useData<PrimarySettings>(path)
  const {busy,run}=useAction()
  const connections=Array.from(new Map(data?.connections.map(c=>[c.config_id,c])).values())
  const options=connections.map(c=>{
    const duplicate=connections.some(other=>other.config_id!==c.config_id && other.platform===c.platform && other.name===c.name)
    return {value:c.config_id,label:[platforms[c.platform]??c.platform,c.name,duplicate && c.config_id].filter(Boolean).join(' · ')}
  })
  function save(config_id:string) {
    run(async signal=>{
      const result=await api<PrimarySettings>(path,'PUT',{config_id},signal)
      await queryClient.cancelQueries({queryKey:['console',path]})
      if (!signal.aborted) queryClient.setQueryData(['console',path],result)
    },'Primary connection saved.')
  }
  return <Card title="Primary Jarvis connection" extra={<LastUpdated at={updatedAt}/>} loading={!data&&!error}>
    {error && <Retry reload={reload}/>}
    {data && <Flex vertical gap={12}>
      <Typography.Text>Jarvis sends you direct messages here with answers to posts in your enabled group chats, including your own posts.</Typography.Text>
      {options.length ? <Select aria-label="Primary Jarvis connection" placeholder="Choose a connection"
        value={data.primary} options={options} loading={busy} disabled={busy} onChange={save}/>
        : <Typography.Text type="secondary">No Jarvis connections are available.</Typography.Text>}
      {data.primary===null && <Typography.Text type="secondary">Without a primary, Jarvis sends group answers by direct message on all eligible connections. Your next verified direct message to Jarvis sets the primary.</Typography.Text>}
    </Flex>}
  </Card>
}

export function Connections() {
  const accounts=useData<Account[]>('platforms')
  const onboarding=useData<{status:string;conversation_url?:string}[]>('onboarding')
  function reload(){accounts.reload();onboarding.reload()}
  const rows=accounts.data?.filter(a=>isPersonalPlatform(a.platform)).sort((a,b)=>Number(b.platform===requested)-Number(a.platform===requested))
  return <Flex vertical gap={16}>
    <Alert message="Never paste passwords or tokens into a chat."
      action={<LastUpdated at={Math.min(accounts.updatedAt,onboarding.updatedAt)}/>}/>
    <PrimaryConnection/>
    {(accounts.error||onboarding.error) && <Retry reload={reload}/>}
    {rows && !rows.length && 'No personal imports are enabled for your account.'}
    {requested && rows && !rows.some(a=>a.platform===requested) && <Alert message={platforms[requested]+' is unavailable for your account.'}/>}
    {rows?.map(a=>a.platform==='jabber'?<Alfred key={a.platform} configured={a.configured} reload={accounts.reload}/>:<Personal key={a.platform} account={a} reload={reload}/>)}
    {onboarding.data?.map((item,i)=>{
      const url=chatLink(item.conversation_url)
      return <Card key={i} title="Welcome">Onboarding · {item.status} {url && <a rel="noopener noreferrer" href={url}>Open onboarding chat →</a>}</Card>
    })}
  </Flex>
}
