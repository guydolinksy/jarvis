import { ConnectorIntervals, validAuthservId, type Intervals } from './ConnectorIntervals'
import { Alert, Button, Card, Flex, Form, Input, InputNumber, Popconfirm, Switch, Typography } from 'antd'
import { api, required, servicePath, useAction, type ServiceIdentity } from './api'

export type MailSettings=Intervals & {
  trusted_authserv_id:string
  name:string; imap_host:string; imap_port:number; smtp_host:string; smtp_port:number; username:string
}

export function EmailSetup({config,reload}:{config:ServiceIdentity & Partial<MailSettings>;reload:()=>void}) {
  const [form]=Form.useForm<MailSettings & {password?:string}>()
  const {busy,run}=useAction()
  return <Form form={form} layout="vertical" disabled={busy} autoComplete="off"
    initialValues={{imap_port:993,smtp_port:465,...config}}
    onFinish={values=>{
      const {name,imap_host,imap_port,smtp_host,smtp_port,username,password}=values
      const smtpChanged=smtp_host.trim().toLowerCase()!==config.smtp_host || smtp_port!==config.smtp_port
      const imapChanged=imap_host.trim().toLowerCase()!==config.imap_host || imap_port!==config.imap_port
      if (!password && (smtpChanged || username.trim().toLowerCase()!==config.username)) {
        form.setFields([{name:'password',errors:['Enter the password for the new SMTP account.']}])
        return
      }
      if (config.configured && (imapChanged || smtpChanged) &&
        !confirm('Changing an IMAP or SMTP server keeps saved personal connections. Users may need to reconnect before syncing or sending. Save this change?')) return
      form.setFieldValue('password','')
      run(async signal=>{
        await api(servicePath('email',config),config.configured?'PUT':'POST',{
          poll_interval_seconds:values.poll_interval_seconds,
          sync_interval_seconds:values.sync_interval_seconds,
          trusted_authserv_id:values.trusted_authserv_id.trim().toLowerCase(),
          name:name.trim(),imap_host:imap_host.trim(),imap_port,smtp_host:smtp_host.trim(),smtp_port,
          username:username.trim(),...(password?{password}:{})
        },signal,204)
        reload()
      },'Email service saved.')
    }}>
    <p>The connector reads verified messages in the service inbox over IMAP and replies in the same email thread over SMTP. Users connect their own mailboxes in My connections.</p>
    <Form.Item name="name" label="Connector name" rules={required}><Input maxLength={100}/></Form.Item>
    {(['imap','smtp'] as const).map(protocol=><Flex key={protocol} gap={12}>
      <Form.Item name={`${protocol}_host` as const} label={protocol.toUpperCase()+' host'} rules={required} style={{flex:1}}>
        <Input spellCheck={false} placeholder={protocol+'.example.org'}/>
      </Form.Item>
      <Form.Item name={`${protocol}_port` as const} label="Port" rules={[{required:true,type:'integer',min:1,max:65535}]}>
        <InputNumber min={1} max={65535} precision={0}/>
      </Form.Item>
    </Flex>)}
    <Form.Item name="trusted_authserv_id" label="Trusted receiving server hostname"
      extra="Use the server ID at the start of the Authentication-Results header added by your receiving mail server. Confirm it with your mail administrator."
      rules={[{required:true,whitespace:true,message:'Enter the trusted receiving server hostname.'},
        {validator:async (_,value)=>{
          if (value?.trim() && !validAuthservId(value.trim()))
            throw new Error('Enter a full DNS hostname such as mx.example.org without a scheme, port or path.')
        }}]}>
      <Input spellCheck={false} placeholder="mx.example.org"/>
    </Form.Item>
    <Form.Item name="username" label="Service mailbox email" rules={required}><Input type="email"/></Form.Item>
    <Form.Item name="password" label="Service mailbox password" rules={config.configured?undefined:required}
      extra={config.configured?'Re-enter the password if you change the SMTP host, port or mailbox address.':undefined}>
      <Input.Password autoComplete="new-password"/>
    </Form.Item>
    <ConnectorIntervals platform="email"/>
    <Button type="primary" htmlType="submit" loading={busy}>Save</Button>
  </Form>
}

export type EmailAccount={
  platform:'email';configured:boolean;status:string;continuous:boolean;name:string
  config:{config_id:string;allow_send:boolean;smtp_inherit:boolean}
}
type PersonalSettings={allow_send:boolean;smtp_inherit:boolean;password?:string;smtp_password?:string}

export function PersonalEmail({account,email,reload}:{account:EmailAccount;email:string;reload:()=>void}) {
  const [form]=Form.useForm<PersonalSettings>()
  const {busy,run}=useAction()
  const {configured,config,status,name,continuous}=account
  const {config_id,allow_send=false,smtp_inherit=true}=config
  const inherit=Form.useWatch('smtp_inherit',form)??smtp_inherit
  const reconnect=status==='reconnect'
  const unavailable=!name || status==='unavailable'
  const needsPassword=!configured || reconnect
  const query='?config_id='+encodeURIComponent(config_id)
  const clearPasswords=()=>form.setFieldsValue({password:'',smtp_password:''})
  const state=unavailable?'Service unavailable':reconnect?'Reconnect required':configured?
    (continuous?'Continuous sync · ':'')+status:'Not connected'
  return <Card title={<span style={{whiteSpace:'normal'}}>Email · {name || 'Saved connection'}</span>}>
    <Flex vertical gap={8}>
      <Typography.Text strong>{email}</Typography.Text>
      <Typography.Text type="secondary" style={{overflowWrap:'anywhere'}}>Configuration ID · {config_id}</Typography.Text>
      <Typography.Text>{state}{configured && ' · Allow send '+(allow_send?'on':'off')}</Typography.Text>
      {unavailable ? <Alert type="warning" message="This service is unavailable. You can revoke your saved access."/> :
        reconnect && <Alert type="warning" message="The mail service changed. Confirm the service with your administrator and re-enter your passwords to reconnect."/>}
    </Flex>
    <Form form={form} layout="vertical" autoComplete="off" disabled={busy} preserve={false}
      initialValues={{allow_send,smtp_inherit}}
      onValuesChange={changed=>{if (changed.smtp_inherit) form.setFieldValue('smtp_password','')}}
      onFinish={values=>{
        if (unavailable || !config_id) return
        const {password,smtp_password,smtp_inherit,allow_send}=values
        const credentials={...(password?{password}:{}),...(!smtp_inherit && smtp_password?{smtp_password}:{})}
        clearPasswords()
        run(async signal=>{
          await api('platforms/email','PUT',{config:{config_id,allow_send,smtp_inherit},credentials},signal,204)
          reload()
        },'Email connection saved.')
      }}>
      {!unavailable && <>
        <p>The connector imports your Inbox for private search. These imports do not trigger replies. Both IMAP and SMTP use {email}. Your administrator sets the servers.</p>
        <Form.Item name="password" label="IMAP app password" rules={needsPassword?required:undefined}
          extra={needsPassword?'Create an app password in your mail provider’s security settings.':'Leave blank to keep the saved IMAP password.'}>
          <Input.Password autoComplete="new-password"/>
        </Form.Item>
        <Form.Item name="allow_send" label="Allow send" valuePropName="checked"
          extra="Allow the assistant to send email from this mailbox. Turning this off keeps Inbox sync active.">
          <Switch/>
        </Form.Item>
        <Form.Item name="smtp_inherit" label="Use IMAP password for SMTP" valuePropName="checked"
          extra={inherit?'Saving uses the IMAP password for sending and removes any separate SMTP password.':'Use a separate password for sending.'}>
          <Switch/>
        </Form.Item>
        {!inherit && <Form.Item name="smtp_password" label="SMTP app password" preserve={false}
          rules={needsPassword || smtp_inherit?required:undefined}
          extra={!needsPassword && !smtp_inherit?'Leave blank to keep the saved SMTP password.':undefined}>
          <Input.Password autoComplete="new-password"/>
        </Form.Item>}
      </>}
      <Flex wrap gap={10}>
        {!unavailable && <Button type="primary" htmlType="submit" disabled={busy || !config_id}>
          {reconnect?'Reconnect email':configured?'Save changes':'Connect and sync email'}
        </Button>}
        {configured && !unavailable && !reconnect && <Button disabled={busy || !config_id || ['queued','running'].includes(status)}
          onClick={()=>run(async signal=>{
            await api('platforms/email/mine'+query,'POST',undefined,signal)
            reload()
          },'Inbox sync queued.')}>Sync now</Button>}
        {configured && <Popconfirm disabled={busy || !config_id} title={'Revoke email access for '+(name || 'saved connection')+'?'}
          description={'Stop sync and sending for '+email+' on '+config_id+'. Other connections stay unchanged.'}
          onConfirm={()=>{
            clearPasswords()
            run(async signal=>{
              await api('platforms/email'+query,'DELETE',undefined,signal,204)
              reload()
            },'Email connection revoked.')
          }}><Button danger disabled={busy || !config_id}>Revoke access</Button></Popconfirm>}
      </Flex>
    </Form>
  </Card>
}
