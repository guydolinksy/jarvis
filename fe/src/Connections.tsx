import { useEffect, useState } from 'react'
import { Alert, Button, Card, Checkbox, Modal, Radio, Empty, Flex, Form, Input, Popconfirm, Select, Typography } from 'antd'
import { api, type Profile, queryClient, servicePath, type ServiceIdentity, isPersonalPlatform, platforms, requested, required, split, useAction, useData, type Platform } from './api'
import { ArrowLeftOutlined, ArrowRightOutlined, SaveOutlined, ReloadOutlined, DeleteOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons'
import { EmailSetup, PersonalEmail, type EmailAccount, type MailSettings } from './EmailSetup'
import { AlfredDevices } from './AlfredDevices'
import { TelegramLinks } from './TelegramLinks'
import { SlackSetup, useSlackLookup } from './SlackSetup'
import { MattermostSetup } from './MattermostSetup'
import { IconAction, closeIcon, deletePrompt, rowClick, DashboardSection, LastUpdated, QuickAction, Retry } from './ui'

const teamsRegions = ['emea','amer','apac'] as const
type TeamsRegion = typeof teamsRegions[number]
type Service = {
  name?:string
  region?:TeamsRegion
  host?:string; search_jid?:string; jid?:string; team_id?:string; user_id?:string
  base_url?:string; username?:string; bot_id?:string
  muc_domains?:string[]
} & ServiceIdentity & Partial<MailSettings>
const identities = {
  telegram: {},
  teams: {username:'Dedicated Teams account email'},
  jabber: {jid:'Service Jabber ID without resource',host:'XMPP hostname'},
  slack: {team_id:'Workspace ID',user_id:'Service account user ID'},
}
const setupHelp = {
  telegram: <ol>
    <li>Open <a href="https://t.me/BotFather" target="_blank" rel="noopener noreferrer">@BotFather</a> in Telegram. Send <code>/newbot</code> and choose a name and username for a dedicated Jarvis bot.</li>
    <li>Paste the bot token below and save. Jarvis reads private messages by polling. Keep this bot free of webhooks and other polling clients.</li>
    <li>Add Default to a cohort to welcome people who send a private message or /start without signing in. Linking in My connections is optional. Telegram groups are ignored.</li>
  </ol>,
  jabber: 'Ask your Jabber administrator for the dedicated account, XMPP server and optional XEP-0055 directory domain. Jarvis uses this server for the account’s credentials and the directory for email lookups.',
  teams: 'Use a dedicated work account that can sign in without interactive prompts. Choose its Teams Web region.',
  slack: <SlackSetup/>,
}
const fieldHelp = {
  jid:'Enter the bare account address, for example jarvis@example.org. Omit the resource suffix.',
  host:'Enter the trusted server that will receive the account credentials, for example xmpp.example.org. Omit the scheme and port.',
  team_id:'The ID begins with T, as in app.slack.com/client/T12345678/…',
  user_id:'Copy the bot’s member ID from its Slack profile. The member ID starts with U or W.',
  username:'Enter the full sign-in address, for example jarvis@example.org.',
}
type Fields = {
  name?:string
  region?:TeamsRegion
  app_token?:string
  secret?:string; username?:string
  host?:string; search_jid?:string; jid?:string; team_id?:string; user_id?:string
  muc_domains?:string
}
function ServiceForm({platform,config,reload}:{platform:Exclude<Platform,'mattermost'|'email'>;config:Service;reload:()=>void}) {
  const [form]=Form.useForm()
  useEffect(() => {
    if (!form.isFieldsTouched()) form.resetFields()
  }, [config, form])
  const {busy,run}=useAction()
  const jabber=platform==='jabber'
  const teams=platform==='teams'
  const telegram=platform==='telegram'
  const slack=platform==='slack'
  const lookup=useSlackLookup(form)
  const path=servicePath(platform,config)
  const credential=telegram?'bot_token':slack?'token':'password'
  const fields=Object.entries(identities[platform]) as ['host'|'jid'|'team_id'|'user_id'|'username',string][]
  function save(values: Fields) {
    if (slack) lookup.cancel()
    const account=Object.fromEntries(fields.map(([key])=>[key,(values[key]??'').trim()]))
    const changed=fields.some(([key])=>account[key]!==config[key])
    if ((!config.configured || changed) && !values.secret) {
      form.setFields([{name:'secret',errors:['Enter the new service credential.']}]);return
    }
    const appToken=slack ? values.app_token || undefined : undefined
    const body={...account,
      ...(appToken!==undefined?{app_token:appToken}:{}),
      ...(values.name?.trim()?{name:values.name.trim()}:{}),
      ...(teams?{region:values.region}:{}),
      ...(jabber?{search_jid:(values.search_jid ?? '').trim().toLowerCase(),muc_domains:split(values.muc_domains?.toLowerCase())}:{}),
      ...(values.secret?{[credential]:values.secret}:{})}
    if (config.configured && !changed && !values.secret && appToken===undefined &&
        (!teams || values.region===(config.region ?? 'emea')) &&
        (!jabber || (body.search_jid===(config.search_jid ?? '') &&
          JSON.stringify(body.muc_domains)===JSON.stringify(config.muc_domains ?? [])))) {
      run(async signal=>{await api(path,'PATCH',{name:body.name},signal,204);reload()},'Connector saved.')
      return
    }
    form.setFieldValue('secret','')
    if (slack) form.setFieldValue('app_token','')
    run(async signal=>{await api(path,config.configured?'PUT':'POST',body,signal,config.configured?204:201);form.resetFields();reload()},'Service settings saved.')
  }
  return <Flex vertical gap={12}>
    <details><summary style={{cursor:'pointer'}}>Setup help</summary>{setupHelp[platform]}</details>
    <Form form={form} layout="vertical" autoComplete="off" disabled={busy} onFinish={save}
      onValuesChange={slack ? lookup.onChange : undefined}
      initialValues={{...config,name:config.configured ? config.name || platforms[platform] : undefined,...(teams?{region:config.region ?? 'emea'}:{}),muc_domains:config.muc_domains?.join('\n')}}>
      <Form.Item name="name" label="Connector name" rules={config.configured?required:undefined}><Input placeholder={platforms[platform]} maxLength={100}/></Form.Item>
      {slack && <>
        <Form.Item name="secret" label="Bot User OAuth Token" required normalize={(value:string)=>value.trim()}
          rules={[
            {required:!config.configured,message:'Enter the bot token for this Slack app.'},
            {pattern:/^xoxb-[!-~]+$/,message:'Enter a Slack bot token beginning with xoxb-.'},
          ]}
          extra={config.configured?'Leave blank to keep the current token. Paste a token to fetch IDs.':undefined}>
          <Input.Password autoComplete="new-password" placeholder="xoxb-…" maxLength={8192}/>
        </Form.Item>
        <Form.Item extra="You can also enter both IDs manually." help={lookup.error || undefined} validateStatus={lookup.error?'error':undefined}>
          <Button htmlType="button" loading={lookup.loading} onClick={lookup.fetchIds}>Fetch IDs</Button>
        </Form.Item>
        <Form.Item name="app_token" label="App-Level Token" required
          normalize={(value:string)=>value.trim()}
          rules={[
            {required:!config.configured,message:'Enter the app-level token for this Slack app.'},
            {pattern:/^xapp-[!-~]+$/,message:'Enter a Slack app-level token beginning with xapp-.'},
          ]}
          extra={config.configured?'Leave blank to keep the saved token. Replace it if you change Slack apps.':'Required for Socket Mode. Generate a token with connections:write in the same Slack app.'}>
          <Input.Password autoComplete="new-password" placeholder="xapp-…" maxLength={8192}/>
        </Form.Item>
      </>}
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
      {telegram && <Form.Item name="secret" label="Bot token" normalize={(value:string)=>value.trim()}
        rules={config.configured?undefined:required}
        extra={config.configured?'Leave blank to keep the current token.':'Get this token from @BotFather. Jarvis reads the bot ID from the token.'}>
        <Input.Password autoComplete="new-password"/>
      </Form.Item>}
      {(teams || jabber) && <Form.Item name="secret" label="Service password" extra={config.configured?'Leave blank to keep the current credential.':undefined}>
        <Input.Password autoComplete="new-password"/>
      </Form.Item>}
      {jabber && <Form.Item name="muc_domains" label="Trusted room service domains" extra="One domain per line. Leave blank to skip room joins.">
        <Input.TextArea rows={3}/>
      </Form.Item>}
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
  const instance = config.imap_host || config.base_url || config.host || config.team_id || config.region?.toUpperCase()
  const account = config.username || config.jid || config.user_id || config.bot_id
  return [platforms[platform],instance,account].filter(Boolean).join(' · ')
}

export function Connectors({enabled, loading, error, reload, updatedAt}: CatalogProps) {
  const [editing,setEditing]=useState<{platform:Platform;config:SavedService}>()
  const {busy,run}=useAction()
  const [adding, setAdding] = useState<Platform | 'catalog'>()
  const email=useData<{configs:(MailSettings & {config_id:string})[]}>(enabled.includes('email')?'settings/email':null)
  const sources = {
    email:{...email,data:email.data && {configs:email.data.configs.map<SavedService>(row=>({...row,configured:true}))}},
    telegram: useData<ConfigList>(enabled.includes('telegram') ? 'settings/telegram' : null),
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
    if (platform==='email') return <EmailSetup config={config} reload={refresh}/>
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
          const account=config.username || config.jid || config.user_id || config.bot_id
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
              {platform==='email' && <div><strong>Email</strong> · IMAP {config.imap_host}:{config.imap_port} · SMTP {config.smtp_host}:{config.smtp_port}</div>}
              {instance && platform!=='telegram' && platform!=='email' && <div><strong>{platforms[platform]} {({mattermost:'URL',jabber:'host',teams:'region',slack:'workspace'})[platform]}</strong> {instance}</div>}
              <div><strong>{platform==='telegram'?'Telegram bot ID':'Account'}</strong> {account || 'Unavailable'}</div>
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
type Account = {continuous?:boolean;sites?:Site[];platform:Exclude<Platform,'email'>;status:string;configured:boolean;config?:{config_id?:string;team_id?:string;user_id?:string;channel_ids?:string[]}}
function Personal({account,reload}:{account:Account;reload:()=>void}) {
  const {platform,config,configured,status}=account
  const slack=platform==='slack'
  const sites=account.sites ?? []
  const savedSite=sites.find(site=>site.config_id===config?.config_id)
  const path='platforms/'+platform
  const [form]=Form.useForm()
  const [generate,setGenerate]=useState(platform==='mattermost' && (configured ? !!account.continuous : requested==='mattermost'))
  const selectedId=Form.useWatch('config_id',form)
  const changedSite=!slack && configured && selectedId!==savedSite?.config_id
  useEffect(() => {
    if (!form.isFieldsTouched()) form.resetFields()
  }, [config, form, savedSite])
  const selectedSite=sites.find(site=>site.config_id===selectedId)
  useEffect(()=>{
    if (!slack) form.resetFields(['token','login_id','password','mfa_token','consent'])
  },[form,slack,selectedId,selectedSite?.base_url,selectedSite?.account,generate])
  const {busy,run}=useAction()
  const reconnect=status==='reconnect'
  return <Card title={platforms[platform]} extra={reconnect?'Reconnect required':configured?(account.continuous?'Continuous sync · ':'Import · ')+status:'Not connected'}>
    {reconnect && <Alert type="warning" message="Check the Mattermost site and channels before reconnecting. You can still revoke the saved connection."/>}
    {savedSite && configured && <Typography.Paragraph style={{overflowWrap:'anywhere'}}>
      {reconnect?'Current site':'Connected to'} {savedSite.base_url} · {savedSite.account}<br/>
      {account.continuous?'Generated personal access token':'Manual personal access token'} · Channels {config?.channel_ids?.join(', ')}
    </Typography.Paragraph>}
    <Form form={form} layout="vertical" autoComplete="off" disabled={busy}
      onValuesChange={(changed:Record<string,unknown>)=>{
        if (generate && ('channel_ids' in changed || 'login_id' in changed)) form.setFieldValue('consent',false)
      }}
      initialValues={{...config,consent:false,config_id:savedSite?.config_id,channel_ids:config?.channel_ids?.join(', ')}}
      onFinish={({channel_ids,team_id,user_id,token,config_id,login_id,password,mfa_token,consent})=>{
        const ids=split(channel_ids)
        const pattern=slack?/^[A-Z0-9]+$/:/^[a-z0-9]{26}$/
        if (!ids.length || ids.some(id=>!pattern.test(id))) {
          form.setFields([{name:'channel_ids',errors:['Enter valid channel IDs.']}]);return
        }
        if (generate && !consent) return
        form.setFieldsValue({token:'',password:'',mfa_token:'',consent:false})
        run(async signal=>{
          if (generate) await api(path+'/token','POST',{
            config_id,channel_ids:ids,login_id:login_id.trim(),password,...(mfa_token?.trim()?{mfa_token:mfa_token.trim()}:{})
          },signal,204)
          else await api(path,'PUT',{config:{channel_ids:ids,...(slack?{team_id:team_id.trim(),user_id:user_id.trim()}:{config_id})},credentials:{token}},signal)
          form.resetFields()
          reload()
        },generate?'Mattermost sync connected.':'Connected. Start mining here or return to Chat.')
      }}>
      {!slack && <Form.Item label="Mattermost site and service account" name="config_id"
        extra="Choose the site where you have a personal account. Check the address before entering credentials."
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
      {!slack && <Form.Item label="Authentication">
        <Radio.Group value={generate} onChange={event=>setGenerate(event.target.value)}>
          <Radio value={false}>Use my personal access token</Radio>
          <Radio value={true}>Generate a token and sync</Radio>
        </Radio.Group>
      </Form.Item>}
      {generate ? <>
        <p>Use your own Mattermost login for the selected site. The email must match your Jarvis account. Jarvis signs out of the temporary session after requesting the token.</p>
        <Form.Item name="login_id" label="Mattermost email or username" rules={required}><Input autoComplete="off"/></Form.Item>
        <Form.Item name="password" label="Mattermost password" rules={required}><Input.Password autoComplete="new-password"/></Form.Item>
        <Form.Item name="mfa_token" label="MFA code (if required)"><Input autoComplete="one-time-code"/></Form.Item>
        <Form.Item name="consent" valuePropName="checked" rules={[{validator:async (_,ok)=>{
          if (!ok) throw new Error('Authorize token creation and ongoing sync to continue.')
        }}]}>
          <Checkbox>I authorize Jarvis to sign in to {selectedSite?.base_url || 'the selected site'}, create and store a personal access token for my account, and continuously sync the listed channels until I revoke access.</Checkbox>
        </Form.Item>
      </> : <Form.Item label={slack?'User OAuth token':'Personal access token'} name="token" rules={required}
        extra={slack?undefined:'In Mattermost, open Profile → Security → Personal Access Tokens and create a token.'}><Input.Password autoComplete="new-password"/></Form.Item>}
      <Flex wrap gap={10}>
        <Button htmlType="submit" type="primary" disabled={busy || (!slack && !sites.length)}>{generate?'Generate token and sync':configured?'Replace credentials':'Connect'}</Button>
        {configured && <>
          {!account.continuous && !reconnect && <Button disabled={busy||changedSite||(!slack&&!savedSite)||['queued','running'].includes(status)} onClick={()=>run(async signal=>{
            await api(path+'/mine','POST',{},signal);reload()
          },'Mining queued.')}>Start mining</Button>}
          <Popconfirm disabled={busy} title={reconnect?'Revoke your saved Mattermost connection?':savedSite?'Stop syncing and revoke access to '+savedSite.base_url+' · '+savedSite.account+'?':'Remove your saved credentials?'}
            description={slack?'This removes the saved connection from Jarvis. Revoke the OAuth token separately in Slack.':account.continuous?'Jarvis will also try to revoke the generated token in Mattermost.':'Revoke the manual token in Mattermost as well.'} onConfirm={()=>run(async signal=>{
            await api(path,'DELETE',undefined,signal)
            form.resetFields()
            reload()
          },'Disconnected.')}><Button danger>Revoke access</Button></Popconfirm>
        </>}
      </Flex>
    </Form>
  </Card>
}

function Alfred({platform,configured:saved,reload}:{platform:'jabber'|'outlook';configured:boolean;reload:()=>void}) {
  const [token,reveal]=useState('')
  useEffect(()=>{if (!saved) reveal('')},[saved])
  const {busy,run}=useAction()
  function change(revoke:boolean) {
    if (saved && !confirm(revoke?'Revoke the upload token and stop future uploads?':'Replace the token? Alfred will need the new one.')) return
    run(async signal=>{
      const data=await api<{token:string}|undefined>('alfred/'+platform+'/token',revoke?'DELETE':'POST',undefined,signal)
      reveal(data?.token??'');reload()
    })
  }
  const name=platform==='outlook'?'Outlook':'Jabber'
  return <Card title={name+' via Alfred'} extra={saved?'Upload token active':'No upload token'}>
    {!saved && <p>Complete Jarvis onboarding before creating a token.</p>}
    <p>Create an upload token for {name}. Configure your local {name} importer with the Jarvis address <code>{location.origin}</code> and this token. Choose what to upload from your device. Outlook and Jabber use separate tokens.</p>
    <Flex wrap gap={12}>
      <Button disabled={busy} onClick={()=>change(false)}>{saved?'Replace':'Create'} upload token</Button>
      {saved && <Button disabled={busy} danger onClick={()=>change(true)}>Revoke token</Button>}
    </Flex>
    {token && <><p>Copy this upload-only token into Alfred now. It is shown only once.</p>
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

function Outlook() {
  const {data,error,reload}=useData<{configured:boolean}>('alfred/outlook/token')
  if (error) return <Card title="Outlook via Alfred"><Retry reload={reload}/></Card>
  return data ? <Alfred platform="outlook" configured={data.configured} reload={reload}/> : <Card loading/>
}

export function Connections({user}:{user:Profile}) {
  const accounts=useData<(Account|EmailAccount|{platform:'outlook'})[]>('platforms')
  const onboarding=useData<{status:string;conversation_url?:string}[]>('onboarding')
  function reload(){accounts.reload();onboarding.reload()}
  const rows=accounts.data?.filter((a):a is Account|EmailAccount=>isPersonalPlatform(a.platform))
  function renderAccount(a:Account|EmailAccount) {
    if (a.platform==='email') return <PersonalEmail
      key={JSON.stringify(['email',user.org_id,user.id,a.config.config_id,a.name,a.configured,a.config.allow_send,a.config.smtp_inherit,
        a.status==='reconnect',a.status==='unavailable'])} account={a} email={user.email} reload={reload}/>
    if (a.platform==='jabber') return <Alfred key="jabber" platform="jabber" configured={a.configured} reload={accounts.reload}/>
    return <Personal key={[a.platform,a.configured,a.config?.config_id,a.continuous,a.status==='reconnect'].join(':')} account={a} reload={reload}/>
  }
  return <Flex vertical gap={16}>
    <Alert message="Never paste passwords or tokens into a chat."
      action={<LastUpdated at={Math.min(accounts.updatedAt,onboarding.updatedAt)}/>}/>
    {(accounts.error||onboarding.error) && <Retry reload={reload}/>}
    {requested==='outlook' ? <Outlook/> : requested && rows && !rows.some(a=>a.platform===requested) &&
      <Alert message={platforms[requested]+' is unavailable for your account.'}/>}
    {rows?.filter(a=>a.platform===requested).map(renderAccount)}
    <AlfredDevices user={user}/>
    <PrimaryConnection/>
    <TelegramLinks/>
    {rows?.filter(a=>a.platform!==requested).map(renderAccount)}
    {requested!=='outlook' && <Outlook/>}
    {onboarding.data?.map((item,i)=>{
      const url=chatLink(item.conversation_url)
      return <Card key={i} title="Welcome">Onboarding · {item.status} {url && <a rel="noopener noreferrer" href={url}>Open onboarding chat →</a>}</Card>
    })}
  </Flex>
}
