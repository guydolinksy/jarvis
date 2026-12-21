import { useState } from 'react'
import { Alert, Button, Card, Collapse, Flex, Form, Input, Select, Switch, Table, Typography } from 'antd'
import { api, queryClient, platforms, required, useAction, useData, type Platform, type Profile } from './api'
import { Actions, LastUpdated, Retry } from './ui'

type Chat = {id:string;config_id:string;account:string;name:string;channel_id:string;instance:string;platform:Platform;active:boolean}
type Preferences = {chats:Chat[];policy:'opt_in'|'opt_out'}

function ChatSettings() {
  const {data,error,reload,updatedAt}=useData<Preferences>('settings/chats')
  const [q,setQuery]=useState('')
  const [keys,select]=useState<React.Key[]>([])
  const {busy,run}=useAction()
  const rows=data?.chats.filter(row=>[row.name,platforms[row.platform],row.instance,row.account,row.config_id,row.channel_id]
    .some(value=>value?.toLowerCase().includes(q.trim().toLowerCase()))) ?? []
  function refresh(){select([]);reload()}
  function update(ids:React.Key[],active:boolean) {
    if (!ids.length||ids.length>10000) return
    run(async signal=>{
      await api('settings/chats','PUT',{ids,active},signal)
      refresh()
    },'Chat choices saved.')
  }
  return <Card title="Group chats" extra={<LastUpdated at={updatedAt}/>} loading={!data&&!error}>
    {error && <Retry reload={refresh}/>}
    {data && <Flex vertical gap={12}>
      <Typography.Text>Jarvis sends each eligible member a private answer, including the person who posted. Answers never appear in the group. Choose a primary connection in My connections or receive direct messages on all eligible connections.</Typography.Text>
      <Typography.Text>Replies to direct messages stay in the original chat and thread. Answers generated in the LibreChat UI stay there. Changing the default leaves existing choices unchanged.</Typography.Text>
      <Select aria-label="When a group chat is discovered" value={data.policy} disabled={busy}
        options={[{value:'opt_out',label:'Opt out · Enable new chats by default'},{value:'opt_in',label:'Opt in · Disable new chats by default'}]}
        onChange={policy=>run(async signal=>{await api('settings/chats/policy','PUT',{policy},signal);refresh()},'Default saved.')}/>
      <Input.Search placeholder="Name, platform, server, account, configuration or channel ID" aria-label="Search group chats" allowClear value={q}
        onChange={e=>{select([]);setQuery(e.target.value)}}/>
      <Typography.Text type="secondary">{rows.length} of {data.chats.length} chats</Typography.Text>
      <Table<Chat> rowKey="id" size="small" dataSource={rows} pagination={false}
        rowSelection={{selectedRowKeys:keys,onChange:select,getCheckboxProps:()=>({disabled:busy})}}
        columns={[{title:'Group chat',render:(_,row)=><><strong>{row.name||row.channel_id}</strong><br/>
          <Typography.Text type="secondary" style={{overflowWrap:'anywhere'}} title={'Configuration ID · '+row.config_id}>{[platforms[row.platform],row.instance,row.account,row.channel_id].join(' · ')}</Typography.Text></>},
          {title:'Routing',width:104,render:(_,row)=><Switch checked={row.active} disabled={busy} aria-label={'Route '+(row.name||row.channel_id)+' via '+row.account+' on '+row.instance}
            checkedChildren="Enabled" unCheckedChildren="Disabled" onChange={active=>update([row.id],active)}/>}]} />
      {!!keys.length && <Actions>{keys.length} selected
        {keys.length>10000 && 'Select up to 10,000 chats.'}
        <Button disabled={busy||keys.length>10000} onClick={()=>update(keys,true)}>Enable all</Button>
        <Button disabled={busy||keys.length>10000} onClick={()=>update(keys,false)}>Disable all</Button>
        <Button onClick={()=>select([])}>Clear selection</Button>
      </Actions>}
    </Flex>}
  </Card>
}

type Personal = {system_prompt?:string;onboarding_system_prompt:string;litellm_key_configured:boolean;litellm_status:string}
const keyMask='••••••••••••'
const keyStatus:Record<string,string> = {
  pending:'Waiting for Chat to confirm the key.',ready:'Chat reports a saved credential.',
  key_required:'A personal key is required.',revoked:'The key has been revoked.',
  unavailable:'Chat key status is unavailable.',blocked:'Key synchronization is blocked.',
}
export function Settings({user}:{user:Profile}) {
  const {data,error,reload}=useData<Personal>('settings')
  const {busy,run}=useAction()
  const [editingKey,setEditingKey]=useState(false)
  const [keyForm]=Form.useForm<{api_key:string}>()
  const [draft,setDraft]=useState<{original:string;value:string;personal:boolean}>()
  const personal=!!data?.system_prompt?.trim()
  const effective=personal ? data?.system_prompt ?? '' : data?.onboarding_system_prompt ?? ''
  const stale=draft && (draft.original!==effective || draft.personal!==personal)
  function savePrompt() {
    if (!draft || stale || !data) return
    const value=draft.value.trim()?draft.value:''
    if (value===effective || (!personal && !value)) {
      setDraft(undefined)
      return
    }
    run(async signal=>{
      await api('settings/prompt','PUT',{system_prompt:value},signal)
      if (signal.aborted) return
      queryClient.setQueryData<Personal>(['console','settings'],current=>current && {...current,system_prompt:value})
      setDraft(undefined)
      reload()
    },'Prompt saved for new chats.')
  }
  return <Flex vertical gap={16}>
    <ChatSettings/>
    <Card title="Your user ID"><Typography.Text copyable>{user.id}</Typography.Text></Card>
    {error && <Retry reload={reload}/>}
    {data && <>
      <Card title="Personal system prompt">
        <Flex vertical gap={10}>
          <Typography.Text>{personal?'Personal override':effective.trim()?'Onboarding default':'No prompt configured'}</Typography.Text>
          <Input.TextArea aria-label="Instructions for new chats" readOnly={!draft} disabled={busy && !!draft}
            autoSize={{minRows:4,maxRows:12}} maxLength={16000} showCount={!!draft}
            value={draft?.value ?? effective} onChange={event=>draft && setDraft({...draft,value:event.target.value})}/>
          {draft && <Typography.Text type="secondary">Clear and save to use the onboarding default. Keep passwords and keys out of your instructions.</Typography.Text>}
          {stale && <Alert type="warning" message="The saved prompt changed. Copy your edits, then cancel to see the latest version."/>}
          <Flex gap={8}>
            {draft ? <>
              <Button type="primary" disabled={busy || stale} onClick={savePrompt}>Save</Button>
              <Button disabled={busy} onClick={()=>setDraft(undefined)}>Cancel</Button>
            </> : <Button disabled={busy} onClick={()=>setDraft({original:effective,value:effective,personal})}>Edit</Button>}
          </Flex>
        </Flex>
      </Card>
      <Card title="Personal LiteLLM API key">
        <p>{(data.litellm_key_configured?'A key is saved. ':'No key saved. ')+(keyStatus[data.litellm_status]??'')}</p>
        {data.litellm_key_configured && !editingKey ? <Flex align="center" gap={8}>
          <Input readOnly aria-label="Saved API key" value={keyMask} autoComplete="off"/>
          <Button disabled={busy} onClick={()=>setEditingKey(true)}>Edit</Button>
        </Flex> : <Form form={keyForm} layout="vertical" disabled={busy} preserve={false} onFinish={({api_key})=>{
          run(async signal=>{
            await api('settings/litellm','PUT',{api_key},signal)
            if (signal.aborted) return
            keyForm.resetFields()
            setEditingKey(false)
            reload()
          },'Key saved.')
        }}>
          <Form.Item label="New API key" name="api_key"
            rules={[...required,{validator:async (_,value?:string)=>{
              if (value?.trim()===keyMask) throw new Error('Enter a new API key.')
            }}]}>
            <Input.Password autoFocus={editingKey} autoComplete="new-password"/>
          </Form.Item>
          <Flex gap={8}>
            <Button type="primary" htmlType="submit">{data.litellm_key_configured?'Save':'Save key'}</Button>
            {data.litellm_key_configured && <Button onClick={()=>{
              keyForm.resetFields()
              setEditingKey(false)
            }}>Cancel</Button>}
          </Flex>
        </Form>}
      </Card>
    </>}
  </Flex>
}

type Hit={source_id:string;record_id:string;content:unknown;provenance:unknown}
export function Search() {
  const [rows,setRows]=useState<Hit[]>()
  const [updatedAt,stamp]=useState(0)
  const {busy,run}=useAction()
  return <Flex vertical gap={12}>
    <Input.Search aria-label="Search authorized records" placeholder="Search records you have permission to read" enterButton="Search"
      loading={busy} disabled={busy} onSearch={query=>{
        if (!query.trim()) return
        setRows(undefined)
        run(async signal=>{
          const result=await api<{results:Hit[]}>('search','POST',{query:query.trim()},signal)
          setRows(result.results)
          stamp(Date.now())
        })
      }}/>
    {rows && <Alert message={rows.length+' matching records'} action={<LastUpdated at={updatedAt}/>}/>}
    {rows?.map((row,i)=><Card key={i} title={row.source_id+' / '+row.record_id}>
      <Typography.Paragraph style={{whiteSpace:'pre-wrap'}}>{typeof row.content==='string'?row.content:JSON.stringify(row.content,null,2)}</Typography.Paragraph>
      <Collapse ghost items={[{key:'source',label:'Provenance',children:<pre style={{whiteSpace:'pre-wrap'}}>{JSON.stringify(row.provenance,null,2)}</pre>}]}/>
    </Card>)}
  </Flex>
}
