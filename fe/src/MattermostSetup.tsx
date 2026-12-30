import { ConnectorIntervals, settingsChanges, validConfigId, type Intervals } from './ConnectorIntervals'
import { ArrowRightOutlined, EditOutlined, SafetyCertificateOutlined, SaveOutlined, KeyOutlined } from '@ant-design/icons'
import { IconAction } from './ui'
import { useEffect, useRef, useState } from 'react'
import { Alert, Card, Flex, Form, Input, Steps, Typography } from 'antd'
import { api, ContractError, servicePath, type ServiceIdentity, RequestError, required, useAction } from './api'

type Identity = { username: string; user_id: string }
type Configuration = {
  name?: string
  base_url?: string
  username?: string
} & ServiceIdentity & Partial<Intervals>
type SiteValues=Intervals & {base_url:string;name:string}
const endpoint = 'settings/mattermost'

function explain(error: unknown, saving: boolean) {
  if (error instanceof ContractError) return error.message
  const status = error instanceof RequestError ? error.status : 0
  switch (status) {
    case 403: return 'Administrator access is required. Sign in with an administrator account.'
    case 409: return 'Check for an existing account on this site. Refresh the configuration and verify the token again.'
    case 422: return 'Check the Mattermost site URL and paste a current token from the dedicated account on that site.'
    case 502: return 'Could not reach the Mattermost API. Check the site URL, including any path prefix, and try again.'
    case 503: return 'Verification is temporarily unavailable. Check the site address and try again later.'
    default: return saving ? 'Could not confirm the change. Check the latest connector status before retrying.'
      : 'Could not verify the account. Check your connection and try again.'
  }
}

function siteAddress(value: string) {
  const raw = value.trim()
  if (!/^https?:\/\//i.test(raw) || /[?#\s\\]/.test(raw)) return ''
  try {
    const url = new URL(raw)
    if (url.username || url.password || /\/(channels|api\/v4|login)(\/|$)/i.test(url.pathname)) return ''
    const address = url.href.replace(/\/+$/, '')
    const sameLocalOrigin = url.hostname === 'localhost' && url.origin === location.origin
    return url.protocol === 'https:' || sameLocalOrigin ? address : ''
  } catch {
    return ''
  }
}

export function MattermostSetup({config, reload}: {
  config: Configuration; reload: () => void
}) {
  const [form] = Form.useForm<{token: string}>()
  const [siteForm]=Form.useForm<SiteValues>()
  const [intervals,setIntervals]=useState<Partial<Intervals>>({
    poll_interval_seconds:config.poll_interval_seconds,
    sync_interval_seconds:config.sync_interval_seconds,
  })
  const savedSite = config.configured ? siteAddress(config.base_url ?? '') : ''
  const savedName = config.configured ? config.name || 'Mattermost' : ''
  const [name,setName]=useState(savedName)
  const [site, setSite] = useState(savedSite)
  const [choosingSite, setChoosingSite] = useState(true)
  const sameSite=config.configured && !!savedSite && siteAddress(site)===savedSite
  const [identity, setIdentity] = useState<Identity>()
  const [error, setError] = useState('')
  const path = servicePath('mattermost',config)
  const token = useRef('')
  const {busy, run} = useAction()
  useEffect(() => () => { token.current = '' }, [])

  function reset(backToSite: boolean) {
    token.current = ''
    setIdentity(undefined)
    setChoosingSite(backToSite)
    setError('')
  }

  function update(values: {token: string}) {
    if (!config.configured || !site || !name.trim() || !values.token.trim()) return
    const body = {...intervals,name:name.trim(), base_url:site, token:values.token.trim()}
    form.resetFields()
    run(async signal => {
      await api(path, 'PUT', body, signal, 204)
      if (!signal.aborted) reload()
    }, 'Connector saved.')
  }

  function verify(values: {token: string}) {
    if (config.configured || !site || choosingSite) return
    const value = values.token.trim()
    form.resetFields()
    setError('')
    run(async signal => {
      try {
        const account = await api<Identity>(endpoint + '/verify', 'POST', {base_url: site, token: value}, signal)
        if (signal.aborted) return
        if (!account?.username || !account.user_id) throw new Error()
        token.current = value
        setIdentity(account)
      } catch (err) {
        if (!signal.aborted) setError(explain(err, false))
      }
    })
  }

  function save() {
    if (config.configured) return
    if (!identity || !token.current) return
    setError('')
    run(async signal => {
      try {
        const body = {...intervals,base_url:site, token:token.current,...(name.trim()?{name:name.trim()}:{})}
        token.current = ''
        const saved=await api<{config_id:string}>(path, 'POST', body, signal, 201)
        if (!validConfigId(saved?.config_id)) throw new ContractError('Mattermost creation returned an invalid config_id. Refresh before retrying.')
        if (!signal.aborted) reload()
      } catch (err) {
        if (signal.aborted) return
        setIdentity(undefined)
        setError(explain(err, true))
      }
    })
  }

  function continueToAccount(values:SiteValues) {
    setIntervals({poll_interval_seconds:values.poll_interval_seconds,sync_interval_seconds:values.sync_interval_seconds})
    setSite(siteAddress(values.base_url))
    setName(values.name??'')
    reset(false)
  }

  return <Flex vertical gap={16}>
    <Steps size="small" current={choosingSite ? 0 : identity ? 2 : 1}
      items={[{title:'Site'},{title:'Account'},...(config.configured ? [] : [{title:'Review'}])]}/>
    {error && <Alert type="error" role="alert" showIcon message={error}/>}
    {choosingSite ? <Form<SiteValues> form={siteForm} layout="vertical" autoComplete="off" disabled={busy}
      initialValues={{base_url:site,name,...intervals}} onValuesChange={(_,values)=>{
        setSite(values.base_url)
      }} onFinish={values => {
        if (!sameSite) return continueToAccount(values)
        const patch=settingsChanges(config,{...values,name:values.name.trim()})
        if (!Object.keys(patch).length) return reload()
        run(async signal=>{
          await api(path,'PATCH',patch,signal,204)
          if (!signal.aborted) reload()
        },'Connector saved.')
      }}>
      <Form.Item name="name" label="Connector name" rules={config.configured ? required : undefined}>
        <Input maxLength={100} placeholder="Mattermost"/>
      </Form.Item>
      <Form.Item name="base_url" label="Mattermost URL" tooltip="Include the site prefix. Omit team, channel and API paths."
        rules={[{validator: async (_, value) => {
          if (!siteAddress(value ?? '')) throw new Error('Enter a valid Mattermost URL.')
        }}]}>
        <Input type="url" placeholder="https://chat.example.org" autoComplete="off" spellCheck={false}/>
      </Form.Item>
      <ConnectorIntervals platform="mattermost"/>
      <Flex wrap gap={8}>
        <IconAction label={sameSite?'Save settings':'Continue'} icon={sameSite?<SaveOutlined/>:<ArrowRightOutlined/>}
          type="primary" htmlType="submit" loading={busy}/>
        {sameSite && <IconAction label="Continue to replace token" icon={<ArrowRightOutlined/>}
          onClick={()=>void siteForm.validateFields().then(continueToAccount,()=>{})}/>}
      </Flex>
    </Form> : <>
      {site && <Flex align="center" wrap gap={8}>
        <Typography.Text strong>Mattermost URL</Typography.Text>
        <Typography.Text>{site}</Typography.Text>
        <IconAction label="Edit site" icon={<EditOutlined/>} type="link" disabled={busy} onClick={() => reset(true)}/>
      </Flex>}
    {!identity ? <Card size="small" title="Get a service account token">
      <Typography.Link href={site} target="_blank" rel="noopener noreferrer">Open Mattermost ↗</Typography.Link>
      <details style={{marginBlock:12}}>
        <summary style={{cursor:'pointer'}}>How to get a token</summary>
        <ol>
        <li>As a Mattermost administrator, create or choose a team. Invite the dedicated service account and the people who will receive messages.</li>
        <li>Open System Console → User Management → Users. For the service account, choose Manage Roles and grant permission to create personal access tokens.</li>
        <li>Sign in as the dedicated account in a separate browser profile. Open Profile → Security → Personal Access Tokens and create a token. If the option is missing, ask a Mattermost administrator to enable token access.</li>
        <li>Paste the token below.{!config.configured && ' Check the returned username before continuing.'}</li>
        </ol>
      </details>
      <Form form={form} layout="vertical" onFinish={config.configured ? update : verify} disabled={busy} autoComplete="off">
        <Form.Item name="token" label="Service account token" rules={required}>
          <Input.Password autoComplete="new-password"/>
        </Form.Item>
        <Flex wrap gap={8}>
          <IconAction label={config.configured ? "Save" : "Verify account"} icon={config.configured ? <SaveOutlined/> : <SafetyCertificateOutlined/>} type="primary" htmlType="submit" loading={busy}/>
        </Flex>
      </Form>
    </Card> : <>
      <Flex align="center" wrap gap={8}>
        <Typography.Text strong>Verified account</Typography.Text>
        <Typography.Text>{identity.username}</Typography.Text>
      </Flex>
      <Flex wrap gap={10}>
        <IconAction label="Save" icon={<SaveOutlined/>} type="primary" loading={busy} onClick={save}/>
        <IconAction label="Replace token" icon={<KeyOutlined/>} disabled={busy} onClick={() => reset(false)}/>
      </Flex>
    </>}
    </>}
  </Flex>
}
