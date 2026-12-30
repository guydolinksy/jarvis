import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, Dropdown, Flex, Form, Input, Modal, Popconfirm, Segmented, Select, Switch, Table, Tag, Tooltip, Typography } from 'antd'
import { SkillText } from './SkillText'
import { GroupPicker, groupKey, type GroupId } from './GroupPicker'
import { nativeName, validateSkillName, validateSkillDescription, validateSkillBody, defaultChoices, withDefault, exportSkill, readSkill, skillGroupLabel, skillGroupFields, skillModes, validateSkillGroups, type SkillDraft, type SkillGroup } from './skillFile'
import { api, errorText, queryClient, required, RequestError, useAction, useData } from './api'
import { DownloadOutlined, UploadOutlined, SaveOutlined, ReloadOutlined, DeleteOutlined, EditOutlined, PlusOutlined, WarningOutlined } from '@ant-design/icons'
import { IconAction, closeIcon, deletePrompt, rowClick, DashboardSection, LastUpdated, QuickAction, Retry } from './ui'

const kinds={skill:'Skill',agent:'Agent',prompt_template:'Prompt template'}
const options=Object.entries(kinds).map(([value,label])=>({value,label}))
const nativeStatus={
  missing:['Missing','blue'],current:['Current','green'],different:['Different','orange'],
  conflict:['Name conflict','red'],unavailable:['Unavailable','default'],
} as const
type Resource={
  id:string;name:string;kind:keyof typeof kinds;description:string;body:string;copied?:boolean
  native_name?:string;skill_status?:keyof typeof nativeStatus;checksum?:string;local_checksum?:string|null
}

function SkillActions({row,personal,busy,pull}:{row:Resource;personal:boolean;busy:boolean;pull:()=>void}) {
  const name=row.native_name
  const identifier=name ? <Typography.Text type="secondary">LibreChat name · {name}</Typography.Text> : null
  if (personal) return identifier
  const state=row.skill_status
  const status=state && Object.hasOwn(nativeStatus,state)?state:'unavailable'
  const [title,color]=nativeStatus[status]
  const actionable=canPull(row)
  return <Flex wrap gap={8} align="center">
    {identifier}
    <Tag color={color}>{title}</Tag>
    {status==='conflict' && <Typography.Text>Multiple skills match this name. Resolve the conflict before pulling.</Typography.Text>}
    {(status==='unavailable' || (!actionable && (status==='missing' || status==='different'))) &&
      <Typography.Text>Could not verify your LibreChat skill. Refresh to check again.</Typography.Text>}
    {actionable && status==='missing' && <Button type="primary" disabled={busy} onClick={pull}>Add to LibreChat</Button>}
    {actionable && status==='different' && <Popconfirm key={JSON.stringify([name,row.checksum,row.local_checksum])} title={'Replace '+row.name+' in LibreChat?'}
      description="Pulling the catalog version replaces your personal changes." okText="Replace skill" cancelText="Cancel"
      disabled={busy} onConfirm={pull}><Button disabled={busy}>Pull update</Button></Popconfirm>}
  </Flex>
}

function canPull(row:Resource) {
  return !!row.native_name && !!row.checksum && ((row.skill_status==='missing' && row.local_checksum===null) ||
    (row.skill_status==='different' && !!row.local_checksum && row.local_checksum!==row.checksum))
}
type Original=Resource & (
  {kind:'skill';groups:SkillGroup[]} |
  {kind:'agent'|'prompt_template';groups:string[];enabled:boolean}
)
const path=(base:string,id:string)=>base+'/'+encodeURIComponent(id)

function Listing({personal,initialSearch}:{personal:boolean;initialSearch:string}) {
  const base=personal?'copies':'resources'
  const {data,error,reload,updatedAt}=useData<Resource[]>(base)
  const [query,search]=useState(initialSearch)
  const [kind,filter]=useState<string|undefined>(initialSearch?'skill':undefined)
  const [item,open]=useState<Resource>()
  const [notice,setNotice]=useState<string>()
  const [denied,deny]=useState<RequestError>()
  const {busy,run}=useAction()
  const reason=denied??error
  useEffect(()=>{
    if (error || (item && data && !data.some(row=>row.id===item.id) && (item.kind==='skill' || !item.copied))) open(undefined)
  },[data,error,item])
  const rows=data?.filter(row=>Object.hasOwn(kinds,row.kind)&&(!kind||kind===row.kind)&&
    [row.name,row.native_name,row.description].some(s=>s?.toLowerCase().includes(query.trim().toLowerCase())))
  function refresh(){open(undefined);deny(undefined);setNotice(undefined);reload()}
  function load(row:Resource,pull=false) {
    const native=pull && row.kind==='skill'
    if (pull && (personal || (native && !canPull(row)))) return
    run(async signal=>{
      setNotice(undefined)
      try {
        const body=native?{checksum:row.checksum,local_checksum:row.local_checksum}:undefined
        const result=await api<Resource>(path(base,row.id)+(pull?'/pull':''),pull?'POST':'GET',body,signal)
        if (signal.aborted) return
        if (pull) {
          queryClient.removeQueries({queryKey:['console','copies'],exact:true,type:'inactive'})
          reload()
        }
        if (native) {
          open(undefined)
          setNotice('Saved '+row.name+' in LibreChat.')
          return
        }
        open(pull?{...result,copied:true}:result)
      } catch (err) {
        if (signal.aborted) return
        open(undefined)
        if (native && err instanceof RequestError && [409,412].includes(err.status)) {
          setNotice('The catalog or your LibreChat skill changed. Refresh and review the latest versions before trying again.')
          reload()
          return
        }
        deny(err instanceof RequestError?err:new RequestError(0))
      }
    })
  }
  return <Flex vertical gap={14}>
    <Flex wrap align="center" gap={10}>
      <Input.Search style={{flex:'1 1 220px'}} aria-label="Search resources" placeholder="Search resources" allowClear value={query} onChange={e=>search(e.target.value)}/>
      <Select style={{minWidth:174}} aria-label="Resource type" placeholder="All types" options={options} allowClear value={kind} onChange={filter}/>
      <LastUpdated at={updatedAt}/>
      <Button icon={<ReloadOutlined/>} disabled={busy} onClick={refresh}>Refresh</Button>
    </Flex>
    {notice && <Alert type="info" showIcon message={notice}/>}
    {reason ? <Alert type="warning" message={!personal && reason.status===401 ?
      <><a href="/api/v1/auth/login">Sign in again to browse available resources</a>. You can still open My copies.</> :
      'Could not verify access to these resources.'} action={<Button onClick={refresh}>Retry</Button>}/> :
      !rows ? <Card loading/> : !rows.length ? <Alert message="No matching resources."/> :
      rows.map(row=><Card key={row.id} title={row.name} extra={<Tag>{kinds[row.kind]}</Tag>}>
        <p>{row.kind==='skill'?<SkillText text={row.description}/>:row.description}</p>
        <Flex align="center" wrap gap={10}>
          <Button disabled={busy} onClick={()=>load(row)}>{personal?(row.kind==='skill'?'View skill':'View copy'):row.copied?'Preview original':'Preview'}</Button>
          {row.kind==='skill' ? <SkillActions row={row} personal={personal} busy={busy} pull={()=>load(row,true)}/> :
            row.copied && !personal && <Tag color="green">Saved in My copies</Tag>}
        </Flex>
      </Card>)}
    <Modal open={!!item && !reason} title={item?.name} onCancel={()=>open(undefined)} footer={null} destroyOnHidden>
      {item && <>
        <Typography.Paragraph copyable={{text:item.body}} style={{maxHeight:'50vh',overflow:'auto',whiteSpace:'pre-wrap'}}>{item.kind==='skill'?<SkillText text={item.body}/>:item.body}</Typography.Paragraph>
        {item.kind==='skill' && <SkillActions row={item} personal={personal} busy={busy} pull={()=>load(item,true)}/>}
        {item.kind!=='skill' && !personal && !item.copied && <Button type="primary" loading={busy} onClick={()=>load(item,true)}>Save to My copies</Button>}
        {item.kind!=='skill' && !personal && item.copied && <Alert type="success" message="Saved in My copies"/>}
      </>}
    </Modal>
  </Flex>
}

export function Library({initialSearch=''}:{initialSearch?:string}) {
  const [tab,setTab]=useState('Available')
  return <Flex vertical gap={16}>
    <Typography.Text>Compare available skills with your LibreChat skills by name. My copies shows your personal LibreChat skills, saved agents and prompt templates.</Typography.Text>
    <Segmented options={['Available','My copies']} value={tab} onChange={value=>setTab(String(value))}/>
    <Listing key={tab} initialSearch={initialSearch} personal={tab==='My copies'}/>
  </Flex>
}

export function Catalog() {
  return <ResourceAdmin skills={false}/>
}

export function Skills() {
  return <ResourceAdmin skills/>
}

function NativePreview({title,explicit}:{title:string;explicit?:string}) {
  if (!title?.trim()) return <span>Enter a name to preview its LibreChat name.</span>
  const slug=explicit ?? nativeName(title)
  if (slug.length>64) return <span>Shorten the LibreChat name to 64 characters or fewer.</span>
  return <span style={{overflowWrap:'anywhere'}}>LibreChat name · {slug || 'Generated automatically'}</span>
}

function NamePreview({explicit}:{explicit?:string}) {
  const title=Form.useWatch('name')
  if (explicit) return <span>Fixed LibreChat name · <code>{explicit}</code></span>
  return <NativePreview title={title}/>
}

function SkillFieldLinks({name}:{name:string}) {
  const value=Form.useWatch(name)
  return typeof value==='string' ? <SkillText text={value} linksOnly/> : null
}

function SkillGroupTable({rows,configured,update}:{rows:SkillGroup[];configured?:Set<GroupId>;update?:(row:SkillGroup)=>void}) {
  return <Table<SkillGroup> rowKey={row=>groupKey(row.group_id)} size="small" pagination={false} dataSource={rows}
    scroll={{x:600}} style={{marginBottom:12}} columns={[
      {title:'Group ID',dataIndex:'group_id',width:'23%',render:(id,row)=><div style={{overflowWrap:'anywhere'}}>{skillGroupLabel(id)}
        {id===null && <div><Tag color={row.mode==='pull'?undefined:'blue'}>{row.mode==='pull'?'Walk-ins only':'All users'}</Tag></div>}</div>},
      {title:'Mode',width:270,render:(_,row)=>{
        const warning=row.group_id===null
          ? 'Available in UI on Default requires a Default cohort and applies only to eligible walk-ins.'
          : 'Onboarding actions have no effect until you add this group to a cohort.'
        return <Flex gap={6} align="center">
          {update ? <Select<SkillGroup['mode']> aria-label={'Skill mode for '+skillGroupLabel(row.group_id)}
            style={{flex:1,minWidth:0}} options={Object.entries(skillModes).map(([value,label])=>({value,label}))}
            value={row.mode} onChange={mode=>update({...row,mode})}/> : skillModes[row.mode]}
          {configured && !configured.has(row.group_id) && (row.group_id!==null || row.mode==='pull') &&
            <Tooltip title={warning} trigger={['hover','focus','click']}>
              <Button type="text" size="small" htmlType="button" style={{color:'#995500'}}
                aria-label={skillGroupLabel(row.group_id)+'. '+warning} icon={<WarningOutlined/>}/>
            </Tooltip>}
        </Flex>
      }},
      {title:'Onboarding message',render:(_,row)=>row.mode!=='option'?'—':update ?
        <><Input.TextArea aria-label={'Onboarding message for '+skillGroupLabel(row.group_id)} aria-required rows={2}
          value={row.onboarding_message} placeholder="Required for this group"
          onChange={event=>update({...row,onboarding_message:event.target.value})}/><SkillText text={row.onboarding_message} linksOnly/></> :
        <span style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}><SkillText text={row.onboarding_message}/></span>},
    ]}/>
}

function SkillGroups({id,value=[],onChange,configured,retry}:{
  id?:string;value?:SkillGroup[];onChange?:(rows:SkillGroup[])=>void;configured?:Set<GroupId>;retry?:()=>void
}) {
  const directory=useData<{groups:{id:string;name:string}[]}>('discovery')
  const removed=useRef(new Map<GroupId,SkillGroup>())
  const groups=[...(directory.data?.groups??[])]
  const known=new Set(groups.map(group=>group.id))
  for (const group of configured??[]) if (group!==null && !known.has(group)) groups.push({id:group,name:group})
  function select(ids:GroupId[]) {
    const current=new Map(value.map(row=>[row.group_id,row]))
    for (const row of value) if (!ids.includes(row.group_id)) removed.current.set(row.group_id,row)
    onChange?.(ids.map(group_id=>current.get(group_id)??removed.current.get(group_id)??{
      group_id,mode:'pull' as const,onboarding_message:'',
    }))
  }
  return <Flex vertical gap={10}>
    <GroupPicker defaultOption="Default" id={id} groups={groups} maxCount={100} value={value.map(row=>row.group_id)} onChange={select}/>
    {!!value.length && <Typography.Text type="secondary">
      Available in UI lets users add the skill from Resources. Auto install silently adds a personal copy.
      Highlight in onboarding installs the skill before the welcome and includes your required message in it.
      Auto use silently installs the skill and tells LibreChat to apply it on every turn. Personal edits are preserved.
    </Typography.Text>}
    {value.some(row=>row.group_id===null) && <Typography.Text type="secondary">
      On Default, Auto install, Highlight in onboarding and Auto use apply to everyone at onboarding, including directory users. Without a Default cohort, they rank last. Available in UI on Default applies only to eligible walk-ins with a Default cohort. These settings do not enroll users.
    </Typography.Text>}
    {!configured && (retry ? <Alert type="warning" message="Could not check cohort membership. You can still edit and save these settings."
      action={<IconAction label="Retry" icon={<ReloadOutlined/>} onClick={retry}/>}/> : <Typography.Text>Checking onboarding eligibility…</Typography.Text>)}
    {directory.error && <Alert type="warning" message="Directory names unavailable. You can still enter an exact LDAP group ID."
      action={<IconAction label="Retry" icon={<ReloadOutlined/>} onClick={directory.reload}/>}/>}
    {!!value.length && <SkillGroupTable rows={value} configured={configured} update={next=>onChange?.(value.map(row=>row.group_id===next.group_id?next:row))}/>}
  </Flex>
}

type ImportRow={
  file:string; skill?:SkillDraft; choices?:SkillGroup[]; status:'Choose Default'|'Invalid'|'Ready'|'Saving'|'Saved'|'Rejected'|'Unconfirmed'; error?:string
}

function readEntry(file:string,text:string):ImportRow {
  try {
    const skill=readSkill(text)
    const choices=defaultChoices(skill)
    if (choices.length>1) return {file,skill,choices,status:'Choose Default'}
    return {file,skill:choices.length?withDefault(skill,choices[0]):skill,status:'Ready'}
  } catch (err) {
    return {file,status:'Invalid',error:err instanceof Error?err.message:'Could not read the skill.'}
  }
}

async function readImport(file:File):Promise<ImportRow[]> {
  try {
    const text=await file.text()
    if (!/\.jsonl$/i.test(file.name)) return [readEntry(file.name,text)]
    const rows=text.split(/\r?\n/).flatMap((line,index)=>line.trim()?[readEntry(file.name+' · line '+(index+1),line)]:[])
    if (rows.length) return rows
    return [{file:file.name,status:'Invalid',error:'Enter one skill object per line.'}]
  } catch {
    return [{file:file.name,status:'Invalid',error:'Could not read the skill file.'}]
  }
}

function DefaultChoice({row,choose,disabled}:{row:ImportRow;choose:(skill:SkillDraft)=>void;disabled?:boolean}) {
  const {skill,choices}=row
  if (!skill || !choices) return null
  return <Flex vertical gap={8}>
    <Typography.Text>Choose which rule to copy to Default for all users at onboarding. Directory rules stay in place.</Typography.Text>
    {choices.map(choice=><Flex key={groupKey(choice.group_id)} vertical gap={4}>
      <Button disabled={disabled} style={{whiteSpace:'normal',height:'auto',overflowWrap:'anywhere'}}
        onClick={()=>choose(withDefault(skill,choice))}>{skillModes[choice.mode]} · {skillGroupLabel(choice.group_id)}</Button>
      {choice.onboarding_message && <Typography.Text style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>
        {choice.mode!=='option' && 'Retained message (not sent) · '}{choice.onboarding_message}
      </Typography.Text>}
    </Flex>)}
  </Flex>
}

function BatchImport({files,configured,close,reload}:{
  files:ImportRow[];configured?:Set<GroupId>;close:()=>void;reload:()=>void
}) {
  const [rows,setRows]=useState(files)
  const {busy,run}=useAction()
  const ready=rows.filter(row=>row.status==='Ready').length
  const saved=rows.filter(row=>row.status==='Saved').length
  const colors={'Choose Default':'orange',Ready:'blue',Invalid:'red',Saving:'processing',Saved:'green',Rejected:'red',Unconfirmed:'orange'}
  function mark(index:number,status:ImportRow['status'],error?:string) {
    setRows(current=>current.map((row,i)=>i===index?{...row,status,error}:row))
  }
  function save() {
    run(async signal=>{
      for (const [index,row] of rows.entries()) {
        if (signal.aborted) return
        if (!row.skill || row.status!=='Ready') continue
        mark(index,'Saving')
        try {
          await api('admin/resources','POST',row.skill,signal)
          if (signal.aborted) return
          mark(index,'Saved')
        } catch (error) {
          if (signal.aborted) return
          if (error instanceof RequestError && error.status>=400 && error.status<500 && error.status!==408) {
            mark(index,'Rejected',errorText(error))
            if ([401,403,429].includes(error.status)) break
          } else {
            mark(index,'Unconfirmed','Check the Skills list before importing this entry again. The server may have saved it.')
          }
        }
      }
      if (!signal.aborted) reload()
    })
  }
  return <Modal open title="Review skill imports" width={760} maskClosable={!busy} keyboard={!busy}
    closable={!busy} onCancel={close} styles={{body:{maxHeight:'65vh',overflowY:'auto'}}}
    footer={<Flex align="center" wrap gap={10}>
      <Typography.Text role="status" style={{marginRight:'auto'}}>{saved} saved · {ready} ready · {rows.length} entries</Typography.Text>
      <Button disabled={busy} onClick={close}>Close</Button>
      <Button type="primary" loading={busy} disabled={!ready} onClick={save}>Import ready skills ({ready})</Button>
    </Flex>}>
    <p>Expand each entry to review its content and group settings. Only ready entries create new skills. Existing skills stay unchanged.</p>
    <p>Imports keep existing Default rules. If Default is missing, Auto install, Highlight in onboarding or Auto use is copied to Default for all users at onboarding. Choose a rule when several differ.</p>
    <Flex vertical gap={8}>
      {rows.map((row,index)=><Card size="small" key={index}>
        <Flex align="center" justify="space-between" gap={8}>
          <Typography.Text strong style={{overflowWrap:'anywhere'}}>{row.skill?.name ?? row.file}</Typography.Text>
          <Tag color={colors[row.status]}>{row.status}</Tag>
        </Flex>
        {row.status==='Choose Default' && <DefaultChoice row={row} disabled={busy} choose={skill=>
          setRows(current=>current.map((item,i)=>i===index?{...item,skill,status:'Ready'}:item))}/>}
        {row.status==='Ready' && row.choices && <Button size="small" disabled={busy} onClick={()=>
          setRows(current=>current.map((item,i)=>i===index?files[index]:item))}>Change Default</Button>}
        {row.skill?.groups.map(group=>group.group_id===null && group.mode!=='pull' &&
          <Tag key="default" color="blue">All users · {skillModes[group.mode]}</Tag>)}
        {row.error && <Alert type={row.status==='Unconfirmed'?'warning':'error'} message={row.error}/>}
        {row.skill && <details style={{overflowWrap:'anywhere'}}>
          <summary style={{cursor:'pointer'}}>{row.file} · {row.skill.groups.length} {row.skill.groups.length===1?'group':'groups'}</summary>
          <NativePreview title={row.skill.name} explicit={row.skill.native_name}/>
          <p><SkillText text={row.skill.description}/></p>
          <div style={{whiteSpace:'pre-wrap',maxHeight:220,overflow:'auto',marginBottom:12}}><SkillText text={row.skill.body}/></div>
          <SkillGroupTable rows={row.skill.groups} configured={configured}/>
        </details>}
      </Card>)}
    </Flex>
  </Modal>
}

function ResourceAdmin({skills}:{skills:boolean}) {
  const base='admin/resources'
  const {data,error,reload,updatedAt}=useData<Original[]>(base)
  const cohorts=useData<{group_ids:(string|null)[]}[]>(skills?'cohorts':null)
  const configured=cohorts.error || !cohorts.data ? undefined :
    new Set(cohorts.data.flatMap(row=>row.group_ids))
  const [edit,setEdit]=useState<Original|null>()
  const [draft,setDraft]=useState<SkillDraft>()
  const fileInput=useRef<HTMLInputElement>(null)
  const [reading,setReading]=useState(false)
  const {message}=App.useApp()
  const [pending,setPending]=useState<ImportRow>()
  const [batch,setBatch]=useState<ImportRow[]>()
  async function importSkills(files:File[]) {
    setReading(true)
    try {
      const results=(await Promise.all(files.map(readImport))).flat()
      if (!fileInput.current) return
      if (results.length>1) {
        setBatch(results)
      } else if (results[0].choices) {
        setPending(results[0])
      } else if (results[0].skill) {
        setDraft(results[0].skill)
        setEdit(null)
      } else {
        message.error(results[0].file+' · '+results[0].error)
      }
    } finally {
      setReading(false)
    }
  }
  const {busy,run}=useAction()
  const rows=data?.filter(item=>(item.kind==='skill')===skills)
  const explicit=edit ? edit.native_name : draft?.native_name
  const noun=skills?'skill':'resource'
  const content=<Flex vertical gap={14}>
    {!skills && <Typography.Text>Manage agents and prompt templates here. Manage skills in <a href="#overview">Overview</a>. Existing personal copies stay unchanged.</Typography.Text>}
    {skills && cohorts.error && <Alert type="warning" message="Cohort eligibility is unavailable. Saved settings are shown."
      action={<IconAction label="Retry" icon={<ReloadOutlined/>} onClick={cohorts.reload}/>}/>}
    {error ? <Retry reload={reload}/> : rows?.map(item=>item.kind==='skill' ?
      <div key={item.id} onClick={event=>{if (!busy && !reading && rowClick(event)) setEdit(item)}}
        style={{cursor:busy?'default':'pointer',borderRadius:8,background:'#f5f7f9',padding:'10px 12px'}}>
        <Flex align="center" gap={10}>
          <Typography.Text strong ellipsis={{tooltip:item.name}} style={{minWidth:0,maxWidth:item.description?'45%':'100%'}}>{item.name}</Typography.Text>
          {item.description && <Tooltip trigger={['hover','focus','click']}
            title={<span style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}><SkillText text={item.description}/></span>}>
            <span tabIndex={0} style={{flex:1,minWidth:0,whiteSpace:'nowrap',overflow:'hidden',textOverflow:'ellipsis',color:'#526675'}}>
              <SkillText text={item.description.replace(/[\r\n]+/g,' ')}/>
            </span>
          </Tooltip>}
          <Flex gap={6} style={{marginLeft:'auto',flexShrink:0}}>
            <Dropdown trigger={['click']} menu={{items:[{key:'json',label:'Export JSON'},{key:'jsonl',label:'Export JSONL'}],
              onClick:({key,domEvent})=>{domEvent.stopPropagation();exportSkill(item,key==='jsonl'?'jsonl':'json')}}}>
              <Button aria-label={'Export '+item.name} title="Export" icon={<DownloadOutlined/>} size="small"/>
            </Dropdown>
            <IconAction label="Edit" aria-label={'Edit '+item.name} icon={<EditOutlined/>} size="small" disabled={busy||reading} onClick={()=>setEdit(item)}/>
          </Flex>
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
      error={error?.message} extra={<>
        <input hidden ref={fileInput} type="file" multiple accept=".json,.jsonl,application/json,application/x-ndjson" onChange={event=>{
          const files=Array.from(event.currentTarget.files??[])
          event.currentTarget.value=''
          if (files.length) void importSkills(files)
        }}/>
        <QuickAction label="Import skill" icon={<UploadOutlined/>} disabled={reading||busy} onClick={()=>fileInput.current?.click()}/>
        <QuickAction label="Add skill" icon={<PlusOutlined/>} disabled={reading||busy} onClick={()=>{setDraft(undefined);setEdit(null)}}/>
      </>}>
      {content}
    </DashboardSection> : <Flex vertical gap={14}>
      <Flex align="center" justify="space-between"><Button type="primary" onClick={()=>setEdit(null)}>New resource</Button><LastUpdated at={updatedAt}/></Flex>
      {content}
    </Flex>}
    {pending && <Modal open title={'Choose Default for '+pending.skill?.name} footer={null} onCancel={()=>setPending(undefined)}>
      <DefaultChoice row={pending} choose={skill=>{setPending(undefined);setDraft(skill);setEdit(null)}}/>
    </Modal>}
    {batch && <BatchImport files={batch} configured={configured} close={()=>setBatch(undefined)} reload={reload}/>}
    <Modal closeIcon={closeIcon} open={edit!==undefined} title={(edit?'Edit ':'New ')+noun} onCancel={()=>setEdit(undefined)} afterClose={()=>setDraft(undefined)} footer={null} destroyOnHidden
      width={680} styles={{body:{maxHeight:'72vh',overflowY:'auto',paddingInline:4}}}>
      <Form key={edit?.id??(draft?'import':'new')} layout="vertical" disabled={busy}
        initialValues={edit ? {...edit,groups:edit.kind==='skill'?edit.groups.map(skillGroupFields):edit.groups.join('\n')} :
          skills?(draft??{groups:[]}):{kind:'agent',enabled:false}}
        onFinish={({name,description,body,kind,groups,enabled})=>run(async signal=>{
          await api(edit?path(base,edit.id):base,edit?'PUT':'POST',{
            name:name.trim(),description:description?.trim()??'',body,
            ...(skills?{kind:'skill',native_name:explicit,groups:groups.map(skillGroupFields)}:{kind,groups:audience(groups),enabled})
          },signal)
          setEdit(undefined);reload()
        },skills?'Skill saved.':'Resource saved.')}>
        {skills && !edit && draft && <Alert type="info" message="Review the imported skill and its allowed groups. Saving creates a new skill."
          description={draft.groups.some(row=>row.group_id===null && row.mode!=='pull') ?
            'This file opens with a Default rule for all users at onboarding. Review its priority and audience before saving.':undefined}/>}
        {skills ? edit && <Typography.Paragraph copyable={{text:edit.id}}>ID · {edit.id}</Typography.Paragraph> :
          <Form.Item name="kind" label="Resource type" rules={[{required:true}]}><Select options={options.filter(o=>o.value!=='skill')}/></Form.Item>}
        <Form.Item name="name" label="Name" extra={skills?<NamePreview explicit={explicit}/>:undefined} required
          rules={skills?[{validator:async (_,value)=>validateSkillName(value,explicit)}]:required}>
          <Input maxLength={skills?undefined:160}/>
        </Form.Item>
        <Form.Item name="description" label="Description" extra={skills?<SkillFieldLinks name="description"/>:undefined}
          rules={skills?[{validator:async (_,value)=>validateSkillDescription(value)}]:undefined}>
          <Input.TextArea maxLength={skills?undefined:2000}/>
        </Form.Item>
        <Form.Item name="body" extra={skills?<SkillFieldLinks name="body"/>:undefined} label={skills?'SKILL.md':'Content'} required
          rules={skills?[{validator:async (_,value)=>validateSkillBody(value)}]:required}>
          <Input.TextArea rows={8} maxLength={skills?undefined:200000}/>
        </Form.Item>
        {skills ? <Form.Item name="groups" label="Allowed groups" required rules={[{validator:async (_,groups)=>validateSkillGroups(groups)}]}
          tooltip="The lowest numeric priority wins across matching groups and Default. Available in UI suppresses lower-priority installations and highlights. Directory groups need a cohort to participate.">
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
