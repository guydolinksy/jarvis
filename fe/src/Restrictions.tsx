import { useRef, useState } from 'react'
import { Alert, AutoComplete, Button, Card, Checkbox, ConfigProvider, Flex, Input, Select, Table, Typography } from 'antd'
import { DeleteOutlined, PlusOutlined } from '@ant-design/icons'
import { api, errorText, queryClient, useAction, platforms, useData, type Platform } from './api'
import { DashboardSection, IconAction } from './ui'

const scopes=[
  {key:'category',title:'Categories',hint:'Give each category a name and describe which outgoing messages it covers.'},
  {key:'connection',title:'Connections',hint:'Choose a platform and one connection. Select a suggestion or enter the exact configuration ID.'},
  {key:'channel',title:'Channels',hint:'Choose the connection first. Select a channel on that connection or enter its exact channel ID.'},
] as const
type Scope=typeof scopes[number]['key']
const decisions=['drop','ask','allow'] as const
type Decision=typeof decisions[number]
type Rule={
  id:number;scope:Scope;me:Decision;assistant:Decision;trusted_private_only:boolean
  name:string;description:string;platform?:Platform;connection:string;channel:string
}
type SavedRule=Pick<Rule,'me'|'assistant'> & {trusted_private_only?:boolean} & (
  {scope:'category';name:string;description:string} |
  {scope:'connection';platform:Platform;connection:string} |
  {scope:'channel';platform:Platform;connection:string;channel:string}
)
type Settings={rules:SavedRule[]}
const endpoint='settings/restrictions'
function serialize({scope,me,assistant,trusted_private_only,name,description,platform,connection,channel}:Rule):SavedRule {
  if (scope==='category') return {scope,me,assistant,trusted_private_only,name:name.trim(),description:description.trim()}
  if (!platform) throw new Error('Missing platform')
  const target={me,assistant,trusted_private_only,platform,connection}
  return scope==='channel'?{...target,scope,channel}:{...target,scope}
}

function problems(row:Rule) {
  const errors:Partial<Record<'name'|'description'|'platform'|'connection'|'channel',string>>={}
  if (row.scope==='category') {
    if (!row.name.trim() || Array.from(row.name.trim()).length>160) errors.name='Enter a category name of 1–160 characters.'
    if (!row.description.trim() || Array.from(row.description.trim()).length>4000) errors.description='Enter a description of 1–4,000 characters.'
  } else {
    if (!row.platform) errors.platform='Choose a platform.'
    if (!/^[0-9a-f]{32}$/.test(row.connection))
      errors.connection='Use exactly 32 lowercase hexadecimal characters (0–9 and a–f), without spaces.'
    if (row.scope==='channel' && (!row.channel || Array.from(row.channel).length>512 ||
        /^\s|\s$|[\r\n\x00]/u.test(row.channel)))
      errors.channel='Use 1–512 characters without surrounding whitespace, line breaks or null characters.'
  }
  return errors
}

type Connection={platform:Platform;config_id:string;name:string}
type Chat=Connection & {instance:string;account:string;channel_id:string}

function Identifier({label,items,value,change,disabled,error}:{
  label:string;items:Map<string,string>;value:string;change:(id:string)=>void;disabled:boolean;error?:string
}) {
  const options=Array.from(items,([value,name])=>({value,label:[name,value].filter(Boolean).join(' · ')}))
  return <div>
    <AutoComplete style={{width:'100%'}} aria-label={label} placeholder={label} disabled={disabled} status={error?'error':undefined}
      value={value} onChange={change} options={options} popupMatchSelectWidth={false}
      filterOption={(input,option)=>String(option?.label??'').toLowerCase().includes(input.toLowerCase())}>
      <Input autoComplete="off" aria-label={label} aria-invalid={!!error}/>
    </AutoComplete>
    {error && <Typography.Text type="danger">{error}</Typography.Text>}
    {!error && value && <Typography.Text type="secondary" style={{overflowWrap:'anywhere'}}>
      {[items.get(value) || (items.has(value)?'Known ID':'Manual ID · unverified'),value].join(' · ')}
    </Typography.Text>}
  </div>
}

export function Restrictions({active}:{active:boolean}) {
  const [draft,setDraft]=useState<Rule[]>()
  const [failure,setFailure]=useState<string>()
  const {busy,run}=useAction()
  const settings=useData<Settings>(active?endpoint:null)
  const next=useRef(1)
  const primary=useData<{connections:Connection[]}>(active?'settings/primary-connection':null)
  const chats=useData<{chats:Chat[]}>(active?'settings/chats':null)
  if (!active) return null
  if (!draft && settings.error) return <Alert type="error" message="Could not load restrictions."
    action={<Button onClick={settings.reload}>Retry</Button>}/>
  if (!draft && !settings.data) return <Card loading/>
  const rules:Rule[]=draft??settings.data!.rules.map((rule,index)=>({
    id:-index-1,name:'',description:'',connection:'',channel:'',...rule,trusted_private_only:rule.trusted_private_only??false,
  }))
  const invalidScopes=new Set(rules.filter(row=>Object.keys(problems(row)).length).map(row=>row.scope))
  const incomplete=invalidScopes.size>0
  function save() {
    if (!draft || incomplete || settings.error) return
    run(async signal=>{
      setFailure(undefined)
      try {
        const saved=await api<Settings>(endpoint,'PUT',{rules:rules.map(serialize)},signal)
        const queryKey=['console',endpoint]
        await queryClient.cancelQueries({queryKey})
        if (signal.aborted) return
        queryClient.setQueryData(queryKey,saved)
        setDraft(undefined)
      } catch (error) {
        if (!signal.aborted) setFailure(errorText(error))
        throw error
      }
    },'Restrictions saved.')
  }
  function add(scope:Scope) {
    const id=next.current++
    setDraft([...rules,{id,scope,trusted_private_only:false,me:'ask',assistant:'ask',name:'',description:'',connection:'',channel:''}])
  }
  function update(id:number,patch:Partial<Rule>) {
    setDraft(rules.map(row=>row.id===id?{...row,...patch}:row))
  }
  function target(row:Rule) {
    const {id,platform,connection,channel}=row
    const errors=problems(row)
    if (row.scope==='category') return <Flex vertical gap={6}>
      <Input status={errors.name?'error':undefined} aria-invalid={!!errors.name} aria-label="Category name" placeholder="Category name" autoComplete="off" value={row.name}
        onChange={event=>update(id,{name:event.target.value})}/>
      {errors.name && <Typography.Text type="danger">{errors.name}</Typography.Text>}
      <Input.TextArea status={errors.description?'error':undefined} aria-invalid={!!errors.description} aria-label="Category description" placeholder="Describe what belongs in this category" autoComplete="off"
        autoSize={{minRows:2,maxRows:6}} value={row.description} onChange={event=>update(id,{description:event.target.value})}/>
      {errors.description && <Typography.Text type="danger">{errors.description}</Typography.Text>}
    </Flex>
    const connections=new Map<string,string>()
    const channels=new Map<string,string>()
    for (const chat of chats.data?.chats??[]) {
      if (chat.platform!==platform) continue
      connections.set(chat.config_id,[chat.instance,chat.account].filter(Boolean).join(' · '))
      if (chat.config_id===connection) channels.set(chat.channel_id,chat.name)
    }
    for (const item of primary.data?.connections??[]) {
      if (item.platform===platform) connections.set(item.config_id,item.name)
    }
    return <Flex vertical gap={6}>
      <Select<Platform> status={errors.platform?'error':undefined} aria-label="Platform" placeholder="Platform" value={platform}
        options={Object.entries(platforms).map(([value,label])=>({value,label}))}
        onChange={platform=>update(id,{platform,connection:'',channel:''})}/>
      {errors.platform && <Typography.Text type="danger">{errors.platform}</Typography.Text>}
      <Identifier error={platform?errors.connection:undefined} label="Connection ID" items={connections} value={connection} disabled={busy || !platform}
        change={value=>{if (value!==connection) update(id,{connection:value,channel:''})}}/>
      {row.scope==='channel' && <Identifier error={connection?errors.channel:undefined} label="Channel ID" items={channels} value={channel}
        disabled={busy || !connection.trim()} change={channel=>update(id,{channel})}/>}
    </Flex>
  }
  function decision(field:'me'|'assistant',title:string) {
    return {title,width:136,render:(_:unknown,row:Rule)=><Select<Decision> style={{width:'100%'}}
      aria-label={title+' · '+row.scope+' '+row.id} value={row[field]} options={decisions.map(value=>({value,label:value[0].toUpperCase()+value.slice(1)}))}
      onChange={value=>update(row.id,{[field]:value})}/>}
  }
  return <Flex vertical gap={18}>
    <Alert showIcon type="info" message="Saved rules apply to each send_message request"
      description="Drop blocks the send. Ask blocks the message and forwards one approval request only to your verified primary DM. No request is forwarded if the request came from that chat or the chat is unavailable. Allow still requires permission and a check for newer messages at the destination."/>
    <Flex gap={10} align="center" wrap>
      <Button type="primary" loading={busy} disabled={!draft || incomplete || !!settings.error} onClick={save}>Save restrictions</Button>
      <Typography.Text role="status">{rules.length} / 200 rules{draft?' · Unsaved changes':''}</Typography.Text>
      {incomplete && <Typography.Text type="warning">Check the highlighted fields in {scopes.filter(item=>invalidScopes.has(item.key)).map(item=>item.title).join(', ')}.</Typography.Text>}
    </Flex>
    {failure && <Alert type="error" message={failure}/>}
    {settings.error && <Alert type="warning" message="Could not refresh restrictions. Your edits are still here."
      action={<Button onClick={settings.reload}>Retry</Button>}/>}
    <div>
      <Typography.Paragraph>Choose independently for messages sent as you and as 🧞.</Typography.Paragraph>
      <Typography.Paragraph>Trusted private only limits a rule to requests from a verified, trusted private chat. Message text alone cannot establish trust.</Typography.Paragraph>
      <Typography.Text>Use the most specific match first — <strong>channel → connection → category</strong>. Within that level, the strictest choice wins for that sender — <strong>Drop → Ask → Allow</strong>.</Typography.Text>
    </div>
    {(primary.error || chats.error) && <Alert type="warning" message="Some suggestions are unavailable. You can still enter IDs manually."/>}
    <ConfigProvider componentDisabled={busy}>
    {scopes.map(({key,title,hint})=>{
      const rows=rules.filter(row=>row.scope===key)
      return <DashboardSection key={key} title={title} configured={rows.length} updatedAt={0}>
        <Flex vertical gap={12}>
          <Typography.Text type="secondary">{hint}</Typography.Text>
          {!!rows.length && <Table<Rule> size="small" pagination={false} rowKey="id" dataSource={rows} scroll={{x:750}}
            columns={[
              {title:key==='category'?'Name and description':key==='channel'?'Connection and channel':'Platform and connection',render:(_,row)=>target(row)},
              {title:'Trusted private only',width:136,align:'center',render:(_,row)=>
                <Checkbox aria-label={'Trusted private only · '+key+' '+row.id} checked={row.trusted_private_only}
                  onChange={event=>update(row.id,{trusted_private_only:event.target.checked})}/>},
              decision('me','Send as Me'),decision('assistant','Send as 🧞'),
              {title:'',width:48,render:(_,row)=><IconAction danger type="text" icon={<DeleteOutlined/>}
                label={'Remove '+key} onClick={()=>setDraft(rules.filter(item=>item.id!==row.id))}/>},
            ]}/>}
          <Button disabled={busy || rules.length>=200} style={{alignSelf:'start'}} icon={<PlusOutlined/>} onClick={()=>add(key)}>Add {key}</Button>
        </Flex>
      </DashboardSection>
    })}
    </ConfigProvider>
  </Flex>
}
