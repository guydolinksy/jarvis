import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Flex, Form, Input, Modal, Popconfirm, Segmented, Select, Switch, Table, Tag, Tooltip, Typography } from 'antd'
import { api, required, RequestError, useAction, useData } from './api'
import { SaveOutlined, ReloadOutlined, DeleteOutlined, EditOutlined, PlusOutlined, WarningOutlined } from '@ant-design/icons'
import { IconAction, closeIcon, deletePrompt, rowClick, DashboardSection, LastUpdated, QuickAction, Retry } from './ui'

const kinds={skill:'Skill',agent:'Agent',prompt_template:'Prompt template'}
const options=Object.entries(kinds).map(([value,label])=>({value,label}))
type Resource={id:string;name:string;kind:keyof typeof kinds;description:string;body:string;copied?:boolean}
type SkillGroup={group_id:string;show_in_onboarding:boolean;onboarding_message:string}
type Original=Resource & (
  {kind:'skill';groups:SkillGroup[]} |
  {kind:'agent'|'prompt_template';groups:string[];enabled:boolean}
)
const path=(base:string,id:string)=>base+'/'+encodeURIComponent(id)

function Listing({personal}:{personal:boolean}) {
  const base=personal?'copies':'resources'
  const {data,error,reload,updatedAt}=useData<Resource[]>(base)
  const [query,search]=useState('')
  const [kind,filter]=useState<string>()
  const [item,open]=useState<Resource>()
  const [denied,deny]=useState<RequestError>()
  const {busy,run}=useAction()
  const reason=denied??error
  useEffect(()=>{
    if (error || (item && data && !data.some(row=>row.id===item.id) && !item.copied)) open(undefined)
  },[data,error,item])
  const rows=data?.filter(row=>Object.hasOwn(kinds,row.kind)&&(!kind||kind===row.kind)&&
    [row.name,row.description].some(s=>s?.toLowerCase().includes(query.trim().toLowerCase())))
  function refresh(){open(undefined);deny(undefined);reload()}
  function load(row:Resource,pull=false) {
    run(async signal=>{
      try {
        const result=await api<Resource>(path(base,row.id)+(pull?'/pull':''),pull?'POST':'GET',undefined,signal)
        if (pull) reload()
        open(pull?{...result,copied:true}:result)
      } catch (err) {
        open(undefined)
        deny(err instanceof RequestError?err:new RequestError(0))
      }
    })
  }
  return <Flex vertical gap={14}>
    <Flex wrap align="center" gap={10}>
      <Input.Search style={{flex:'1 1 220px'}} aria-label="Search resources" placeholder="Search resources" allowClear value={query} onChange={e=>search(e.target.value)}/>
      <Select style={{minWidth:174}} aria-label="Resource type" placeholder="All types" options={options} allowClear value={kind} onChange={filter}/>
      <LastUpdated at={updatedAt}/>
    </Flex>
    {reason ? <Alert type="warning" message={!personal && reason.status===401 ?
      <><a href="/api/v1/auth/login">Sign in again to browse available resources</a>. You can still open My copies.</> :
      'Could not verify access to these resources.'} action={<Button onClick={refresh}>Retry</Button>}/> :
      !rows ? <Card loading/> : !rows.length ? <Alert message="No matching resources."/> :
      rows.map(row=><Card key={row.id} title={row.name} extra={<Tag>{kinds[row.kind]}</Tag>}>
        <p>{row.description}</p>
        <Button disabled={busy} onClick={()=>load(row)}>{personal?'View copy':row.copied?'Preview original':'Preview'}</Button>
        {row.copied && !personal && <Tag color="green">Saved in My copies</Tag>}
      </Card>)}
    <Modal open={!!item && !reason} title={item?.name} onCancel={()=>open(undefined)} footer={null} destroyOnHidden>
      {item && <>
        <Typography.Paragraph copyable style={{maxHeight:'50vh',overflow:'auto',whiteSpace:'pre-wrap'}}>{item.body}</Typography.Paragraph>
        {!personal && !item.copied && <Button type="primary" loading={busy} onClick={()=>load(item,true)}>Save to My copies</Button>}
        {!personal && item.copied && <Alert type="success" message="Saved in My copies"/>}
      </>}
    </Modal>
  </Flex>
}

export function Library() {
  const [tab,setTab]=useState('Available')
  return <Flex vertical gap={16}>
    <Typography.Text>Save personal copies of skills, agents and prompt templates. Changes to originals won’t change your copies.</Typography.Text>
    <Segmented options={['Available','My copies']} value={tab} onChange={value=>setTab(String(value))}/>
    <Listing key={tab} personal={tab==='My copies'}/>
  </Flex>
}

export function Catalog() {
  return <ResourceAdmin skills={false}/>
}

export function Skills() {
  return <ResourceAdmin skills/>
}

function SkillGroupTable({rows,configured,update}:{rows:SkillGroup[];configured?:Set<string>;update?:(row:SkillGroup)=>void}) {
  return <Table<SkillGroup> rowKey="group_id" size="small" pagination={false} dataSource={rows}
    scroll={{x:480}} style={{marginBottom:12}} columns={[
      {title:'Group ID',dataIndex:'group_id',width:'30%',render:id=><span style={{overflowWrap:'anywhere'}}>{id}</span>},
      {title:'Show in onboarding',width:126,render:(_,row)=>{
        const warning='This group is not configured for onboarding. These settings have no effect until you add the group explicitly to a cohort.'
        return <Flex gap={6} align="center">
          {update ? <Switch aria-label={'Show in onboarding for '+row.group_id} checked={row.show_in_onboarding}
            onChange={checked=>update({...row,show_in_onboarding:checked})}/> : row.show_in_onboarding?'Yes':'No'}
          {configured && !configured.has(row.group_id) &&
            <Tooltip title={warning} trigger={['hover','focus','click']}>
              <Button type="text" size="small" htmlType="button" style={{color:'#995500'}}
                aria-label={row.group_id+'. '+warning} icon={<WarningOutlined/>}/>
            </Tooltip>}
        </Flex>
      }},
      {title:'Onboarding message',render:(_,row)=>!row.show_in_onboarding?'—':update ?
        <Input.TextArea aria-label={'Onboarding message for '+row.group_id} aria-required rows={2}
          value={row.onboarding_message} placeholder="Required for this group"
          onChange={event=>update({...row,onboarding_message:event.target.value})}/> :
        <span style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{row.onboarding_message}</span>},
    ]}/>
}

function SkillGroups({id,value=[],onChange,configured,retry}:{
  id?:string;value?:SkillGroup[];onChange?:(rows:SkillGroup[])=>void;configured?:Set<string>;retry?:()=>void
}) {
  const directory=useData<{groups:{id:string;name:string}[]}>('discovery')
  const removed=useRef(new Map<string,SkillGroup>())
  const [search,setSearch]=useState('')
  const labels=new Map<string,string>()
  for (const {id,name} of directory.data?.groups??[]) {
    if (id?.trim()) labels.set(id,name && name!==id?name+' · '+id:id)
  }
  for (const group of configured??[]) if (!labels.has(group)) labels.set(group,group)
  for (const row of value) if (!labels.has(row.group_id)) labels.set(row.group_id,row.group_id)
  const term=search.trim()
  if (term && term.length<=512 && !labels.has(term)) labels.set(term,'Add exact LDAP ID · '+term)
  function select(ids:string[]) {
    const current=new Map(value.map(row=>[row.group_id,row]))
    for (const row of value) if (!ids.includes(row.group_id)) removed.current.set(row.group_id,row)
    onChange?.(ids.map(group_id=>current.get(group_id)??removed.current.get(group_id)??{
      group_id,show_in_onboarding:false,onboarding_message:'',
    }))
    setSearch('')
  }
  return <Flex vertical gap={10}>
    <Select id={id} mode="multiple" showSearch maxCount={100} searchValue={search} onSearch={setSearch}
      onBlur={()=>setSearch('')} optionFilterProp="label" placeholder="Search by group name or enter an exact LDAP ID"
      options={Array.from(labels,([value,label])=>({value,label}))} value={value.map(row=>row.group_id)} onChange={select}/>
    {!configured && (retry ? <Alert type="warning" message="Could not check cohort membership. You can still edit and save these settings."
      action={<IconAction label="Retry" icon={<ReloadOutlined/>} onClick={retry}/>}/> : <Typography.Text>Checking onboarding eligibility…</Typography.Text>)}
    {directory.error && <Alert type="warning" message="Directory names unavailable. You can still enter an exact LDAP group ID."
      action={<IconAction label="Retry" icon={<ReloadOutlined/>} onClick={directory.reload}/>}/>}
    {!!value.length && <SkillGroupTable rows={value} configured={configured} update={next=>onChange?.(value.map(row=>row.group_id===next.group_id?next:row))}/>}
  </Flex>
}

function validateSkillGroups(rows:SkillGroup[]=[]) {
  if (!rows.length || rows.length>100 || new Set(rows.map(row=>row.group_id)).size!==rows.length ||
      rows.some(row=>!row.group_id?.trim() || row.group_id!==row.group_id.trim() || row.group_id.length>512))
    return Promise.reject(new Error('Choose 1–100 distinct LDAP groups, up to 512 characters per ID.'))
  const missing=rows.find(row=>row.show_in_onboarding && !row.onboarding_message.trim())
  if (missing) return Promise.reject(new Error('Enter an onboarding message for '+missing.group_id+'.'))
  return Promise.resolve()
}

function ResourceAdmin({skills}:{skills:boolean}) {
  const base='admin/resources'
  const {data,error,reload,updatedAt}=useData<Original[]>(base)
  const cohorts=useData<{group_ids:(string|null)[]}[]>(skills?'cohorts':null)
  const configured=cohorts.error || !cohorts.data ? undefined :
    new Set(cohorts.data.flatMap(row=>row.group_ids.filter((id):id is string=>id!==null)))
  const [edit,setEdit]=useState<Original|null>()
  const {busy,run}=useAction()
  const rows=data?.filter(item=>(item.kind==='skill')===skills)
  const noun=skills?'skill':'resource'
  const content=<Flex vertical gap={14}>
    {!skills && <Typography.Text>Manage agents and prompt templates here. Manage skills in <a href="#overview">Overview</a>. Existing personal copies stay unchanged.</Typography.Text>}
    {skills && cohorts.error && <Alert type="warning" message="Cohort eligibility is unavailable. Saved settings are shown."
      action={<IconAction label="Retry" icon={<ReloadOutlined/>} onClick={cohorts.reload}/>}/>}
    {error ? <Retry reload={reload}/> : rows?.map(item=>item.kind==='skill' ?
      <div key={item.id} onClick={event=>{if (!busy && rowClick(event)) setEdit(item)}}
        style={{cursor:busy?'default':'pointer',borderRadius:8,background:'#f5f7f9',padding:'10px 12px'}}>
        <Flex align="center" gap={10}>
          <Typography.Text strong ellipsis={{tooltip:item.name}} style={{minWidth:0,maxWidth:item.description?'45%':'100%'}}>{item.name}</Typography.Text>
          {item.description && <Tooltip trigger={['hover','focus','click']}
            title={<span style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{item.description}</span>}>
            <span tabIndex={0} style={{flex:1,minWidth:0,whiteSpace:'nowrap',overflow:'hidden',textOverflow:'ellipsis',color:'#526675'}}>
              {item.description.replace(/[\r\n]+/g,' ')}
            </span>
          </Tooltip>}
          <IconAction label="Edit" aria-label={'Edit '+item.name} icon={<EditOutlined/>} size="small" style={{marginLeft:'auto',flexShrink:0}} disabled={busy} onClick={()=>setEdit(item)}/>
        </Flex>
        <details style={{cursor:'default'}}>
          <summary style={{cursor:'pointer',color:'#526675'}}>{item.groups.length} {item.groups.length===1?'group':'groups'}</summary>
          <SkillGroupTable rows={item.groups} configured={configured}/>
        </details>
      </div> : <Card key={item.id} title={item.name}
      extra={<Tag color={item.enabled?'green':'default'}>{item.enabled?'Published':'Hidden'}</Tag>}>
      <Tag>{kinds[item.kind]}</Tag>
      {item.description && <p>{item.description}</p>}
      <p style={{overflowWrap:'anywhere'}}>Allowed groups · {item.groups.join(', ')}</p>
      <Flex gap={10}>
        <Button disabled={busy} onClick={()=>setEdit(item)}>Edit</Button>
        <Popconfirm title={'Remove '+item.name+'?'} description="Existing copies will remain." onConfirm={()=>run(async signal=>{
          await api(path(base,item.id),'DELETE',undefined,signal);reload()
        },'Original removed.')}><Button danger disabled={busy}>Remove</Button></Popconfirm>
      </Flex>
    </Card>)}
    {!error && rows?.length===0 && <Typography.Text type="secondary">{skills?'No skills configured.':'No agents or prompt templates configured.'}</Typography.Text>}
  </Flex>
  return <>
    {skills ? <DashboardSection title="Skills" configured={error?null:rows?.length??null} updatedAt={updatedAt}
      error={error?.message} extra={<QuickAction label="Add skill" icon={<PlusOutlined/>} onClick={()=>setEdit(null)}/>}>
      {content}
    </DashboardSection> : <Flex vertical gap={14}>
      <Flex align="center" justify="space-between"><Button type="primary" onClick={()=>setEdit(null)}>New resource</Button><LastUpdated at={updatedAt}/></Flex>
      {content}
    </Flex>}
    <Modal closeIcon={closeIcon} open={edit!==undefined} title={(edit?'Edit ':'New ')+noun} onCancel={()=>setEdit(undefined)} footer={null} destroyOnHidden
      width={680} styles={{body:{maxHeight:'72vh',overflowY:'auto',paddingInline:4}}}>
      <Form key={edit?.id??'new'} layout="vertical" disabled={busy}
        initialValues={edit ? {...edit,groups:edit.kind==='skill'?edit.groups:edit.groups.join('\n')} :
          skills?{groups:[]}:{kind:'agent',enabled:false}}
        onFinish={({name,description,body,kind,groups,enabled})=>run(async signal=>{
          await api(edit?path(base,edit.id):base,edit?'PUT':'POST',{
            name:name.trim(),description:description?.trim()??'',body,
            ...(skills?{kind:'skill',groups}:{kind,groups:audience(groups),enabled})
          },signal)
          setEdit(undefined);reload()
        },skills?'Skill saved.':'Resource saved.')}>
        {skills ? edit && <Typography.Paragraph copyable={{text:edit.id}}>ID · {edit.id}</Typography.Paragraph> :
          <Form.Item name="kind" label="Resource type" rules={[{required:true}]}><Select options={options.filter(o=>o.value!=='skill')}/></Form.Item>}
        <Form.Item name="name" label="Name" rules={required}><Input maxLength={160}/></Form.Item>
        <Form.Item name="description" label="Description"><Input.TextArea maxLength={2000}/></Form.Item>
        <Form.Item name="body" label={skills?'skills.md':'Content'} rules={required}><Input.TextArea rows={8} maxLength={200000}/></Form.Item>
        {skills ? <Form.Item name="groups" label="Allowed groups" required rules={[{validator:(_,groups)=>validateSkillGroups(groups)}]}
          tooltip="Each skill uses one message, following cohort order.">
          <SkillGroups configured={configured} retry={cohorts.error?cohorts.reload:undefined}/>
        </Form.Item> : <>
          <Form.Item name="groups" label="Allowed groups" extra="Enter one exact group ID per line." rules={[{validator:async (_,value)=>{
            const groups=audience(value)
            if (!groups.length||groups.length>100||groups.some(id=>id.length>512)) throw new Error('Enter 1–100 distinct IDs, up to 512 characters each.')
          }}]}><Input.TextArea rows={3}/></Form.Item>
          <Form.Item name="enabled" label="Published" valuePropName="checked"><Switch/></Form.Item>
        </>}
        <Flex justify="space-between" gap={8}>
          {skills ? <IconAction label="Save" icon={<SaveOutlined/>} type="primary" htmlType="submit" disabled={busy}/> :
            <Button type="primary" htmlType="submit" disabled={busy}>Save {noun}</Button>}
          {skills && edit && <Popconfirm {...deletePrompt} title={'Remove '+edit.name+'?'} description="Existing copies will remain." onConfirm={()=>run(async signal=>{
            await api(path(base,edit.id),'DELETE',undefined,signal)
            setEdit(undefined);reload()
          },'Skill removed.')}><span><IconAction label="Delete" icon={<DeleteOutlined/>} danger disabled={busy}/></span></Popconfirm>}
        </Flex>
      </Form>
    </Modal>
  </>
}

function audience(value='') {
  return [...new Set(value.split(/\r?\n/).map(id=>id.trim()).filter(Boolean))]
}
