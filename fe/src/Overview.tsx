import { useEffect, useRef, useState } from 'react'
import dayjs from 'dayjs'
import { Alert, Card, Flex, Form, Input, Modal, Popconfirm, Select, Table, Tooltip, Typography } from 'antd'
import { CrownFilled, SaveOutlined, CloseOutlined, ReloadOutlined, EditOutlined, SearchOutlined, CheckCircleFilled, ClockCircleFilled, CloseCircleFilled, ArrowDownOutlined, ArrowUpOutlined, HolderOutlined, DeleteOutlined, MessageOutlined, PlusOutlined, UserAddOutlined } from '@ant-design/icons'
import { api, errorText, queryClient, platforms, RequestError, required, useAction, useData, type Platform } from './api'
import { IconAction, closeIcon, deletePrompt, displayTime, rowClick, Actions, DashboardSection, QuickAction, Retry } from './ui'
import { Skills } from './Library'
import { Connectors } from './Connections'


const userStates = {active:'Active',inactive:'Inactive',invited:'Invited',initiated:'Initiated',failed:'Failed'}
const deliveryStates = {
  initiated:{label:'Initiated',icon:ClockCircleFilled,color:'#0958d9'},
  success:{label:'Success',icon:CheckCircleFilled,color:'#237804'},
  failure:{label:'Failure',icon:CloseCircleFilled,color:'#b42318'},
}
type Invitation = {platform:Platform; name:string; status:keyof typeof deliveryStates; updated_at:string|null}
type Person = {
  id:string; name:string; last_activity_at:string|null
  status:keyof typeof userStates|null
  invitation_status:Record<string,Invitation>
  primary_connection:{config_id:string; platform:Platform; name:string}|null
}
function InvitationDetails({user,now}:{user:Person;now:dayjs.Dayjs}) {
  const entries = Object.entries(user.invitation_status)
  const primary = user.primary_connection
  const isPrimary = (id:string) => id===primary?.config_id && !Object.hasOwn(platforms,id)
  const crown = <Tooltip title="Primary" trigger={['hover','focus','click']}>
    <CrownFilled tabIndex={0} aria-label="Primary" style={{color:'#d4a017',fontSize:16}}/>
  </Tooltip>
  return <Flex vertical align="start" gap={4}>
    {primary && !entries.some(([id])=>isPrimary(id)) && <div style={{overflowWrap:'anywhere'}}>
      {primary.name || platforms[primary.platform]} {crown}
      <div><Typography.Text type="secondary">No invitation recorded</Typography.Text></div>
    </div>}
    {entries.map(([id,item])=>{
      const {label,icon:Icon,color}=deliveryStates[item.status]
      const name=item.name || platforms[item.platform]
      const updated=dayjs(item.updated_at)
      const when=updated.isValid()?'Updated '+displayTime(updated,now)+' · '+updated.toDate().toLocaleString():'Update time unavailable'
      return <div key={id} style={{overflowWrap:'anywhere'}}>
        <Tooltip trigger={['hover','focus','click']} title={'Invitation · '+label+' · '+when}>
          <span tabIndex={0}><Icon style={{color}} aria-label={label}/> {name}</span>
        </Tooltip> {isPrimary(id) && crown}
      </div>
    })}
    {!primary && <Typography.Text type="secondary">No primary set</Typography.Text>}
  </Flex>
}
type Directory = {users:Person[]; total:number; counts:Record<string,number>}
type Result = {id:string; status:string; message:string}
const labels = {total:'Total', ...userStates, active:'Active (7d)', no_invitation:'Pending', walk_in:'Walk-in'}

function Users({adminId}: {adminId:string}) {
  const [now,setNow] = useState(()=>dayjs())
  useEffect(()=>{
    const timer = window.setInterval(()=>setNow(dayjs()), 15000)
    return ()=>window.clearInterval(timer)
  },[])
  const [q,search] = useState('')
  const [filter,filterBy] = useState('total')
  const [page,go] = useState(1)
  const [keys,select] = useState<React.Key[]>([])
  const [targets,review] = useState<Person[]>([])
  const [phrase,type] = useState('')
  const [outcomes,report] = useState<string[]>([])
  const {busy,run} = useAction()
  const params = new URLSearchParams({q:q.trim(),filter,offset:String((page-1)*50),limit:'50'})
  const {data,error,reload,updatedAt} = useData<Directory>('overview/users?'+params,200)
  const chosen = data?.users.filter(u=>keys.includes(u.id)) ?? []
  const expected = targets.length > 1 ? 'DELETE '+targets.length : 'DELETE'
  function reset() { go(1);select([]) }
  function onboard(users: Person[]) {
    if (!users.length || !confirm('Onboard '+(users.length===1?users[0].name:users.length+' users')+' again? Queuing a new invitation clears the user’s previous activity status. Each connector will try to send an invitation. Personal settings stay unchanged.')) return
    report([])
    run(async signal=>{
      const response = await api<{results:Result[]}>('onboarding/again','POST',{user_ids:users.map(u=>u.id)},signal)
      report(users.map(user=>{
        const result = response.results.find(r=>r.id===user.id)
        return user.name+' — '+(result ? [result.status,result.message].filter(Boolean).join(' · ') : 'No result returned')
      }))
      select([])
      await queryClient.invalidateQueries({predicate:query=>query.queryKey[0]==='console' &&
        String(query.queryKey[1]).startsWith('overview/users?')})
    })
  }
  function remove() {
    if (!targets.length || phrase!==expected || targets.some(u=>u.id===adminId)) return
    review([]);type('');report([])
    run(async signal=>{
      const rows:string[] = []
      for (const user of targets) {
        if (signal.aborted) return
        try {
          const result = await api<{status:string}>('overview/users/'+encodeURIComponent(user.id),'DELETE',{confirm:user.id},signal,200)
          if (result.status!=='deleted') throw new Error()
          rows.push(user.name+' — Deleted from Jarvis.')
        } catch (err) {
          if (signal.aborted) return
          rows.push(user.name+' — '+(err instanceof RequestError && err.status===409?'Identity conflict. Verify this user.':errorText(err)))
          if (!(err instanceof RequestError && [404,409,422].includes(err.status))) {
            if (targets.length>rows.length) rows.push((targets.length-rows.length)+' remaining requests were not sent.')
            break
          }
        }
        report([...rows])
      }
      report(rows);reset();reload();void queryClient.invalidateQueries({queryKey:['console','discovery']})
    })
  }
  const [onboarding,setOnboarding] = useState(false)
  return <>
  <DashboardSection title="Users" extra={<QuickAction label="Onboard user" icon={<UserAddOutlined/>} onClick={()=>setOnboarding(true)}/>} updatedAt={updatedAt} counts={data?.counts} labels={labels} selected={filter}
    choose={key=>{filterBy(filter===key ? 'total' : key);reset()}} error={error?.message}>
    <Flex vertical gap={14}>
      <Input prefix={<SearchOutlined/>} placeholder="Search users" aria-label="Search users" allowClear value={q} onChange={e=>{search(e.target.value);reset()}}/>
      {error ? <Retry reload={reload}/> : <Table<Person> rowKey="id" size="middle" loading={!data} dataSource={data?.users} scroll={{x:680}}
        rowSelection={{selectedRowKeys:keys,onChange:select,getCheckboxProps:()=>({disabled:busy})}}
        pagination={{current:page,pageSize:50,total:data?.total,showSizeChanger:false,showTotal:n=>n+' users',onChange:n=>{go(n);select([])}}}
        columns={[{title:'Name',dataIndex:'name'},
          {title:'Status',render:(_,user)=>{
            const status=user.status ? userStates[user.status] : labels.no_invitation
            const activity=dayjs(user.last_activity_at)
            if (!user.last_activity_at || !activity.isValid()) return status
            return <span>{status} <Tooltip title={activity.toDate().toLocaleString()} trigger={['hover','focus','click']}>
              <time tabIndex={0} dateTime={activity.toISOString()} style={{color:'#526675'}}>
                {user.status==='active'?'':'· Last active '}{displayTime(activity,now)}
              </time>
            </Tooltip></span>
          }},
          {title:'Connections',width:250,render:(_,user)=><InvitationDetails user={user} now={now}/>},
          {title:'Actions',width:116,render:(_,u)=><Flex gap={6}>
            <IconAction label="Onboard again" aria-label={'Onboard '+u.name+' again'} icon={<MessageOutlined/>} disabled={busy} onClick={()=>onboard([u])}/>
            {u.id!==adminId && <IconAction danger label="Delete" aria-label={'Delete '+u.name} icon={<DeleteOutlined/>} disabled={busy} onClick={()=>review([u])}/>}
          </Flex>}]}/>}
      {!!chosen.length && <Actions><strong>{chosen.length} selected</strong>
        <IconAction label="Clear" icon={<CloseOutlined/>} disabled={busy} onClick={()=>select([])}/>
        <IconAction label="Onboard again" icon={<MessageOutlined/>} type="primary" disabled={busy} onClick={()=>onboard(chosen)}/>
        <IconAction label="Delete" icon={<DeleteOutlined/>} danger type="primary" disabled={busy||keys.includes(adminId)} onClick={()=>review(chosen)}/>
        {keys.includes(adminId) && 'Deselect your own account to delete users.'}</Actions>}
      {busy && <Alert message="Submitting requests…"/>}
      {!!outcomes.length && <Card size="small" title="Request results"><div role="status">{outcomes.map((row,i)=><div key={i}>{row}</div>)}</div></Card>}
      <Modal closeIcon={closeIcon} open={!!targets.length} title="Permanently delete selected users from Jarvis?" {...deletePrompt}
        okButtonProps={{...deletePrompt.okButtonProps,disabled:phrase!==expected||busy}} onOk={remove} onCancel={()=>{review([]);type('')}}>
        <div style={{maxHeight:'24vh',overflow:'auto',overflowWrap:'anywhere'}}>{targets.map(u=><p key={u.id}><strong>{u.name}</strong><br/>{u.id}</p>)}</div>
        <p>This permanently deletes their Jarvis data and revokes sessions. LibreChat and external accounts stay intact.</p>
        <label>Type <strong>{expected}</strong> to confirm<Input autoComplete="off" value={phrase} onChange={e=>type(e.target.value)}/></label>
      </Modal>
    </Flex>
  </DashboardSection>
  <OnboardUser onQueued={reload} open={onboarding} close={()=>setOnboarding(false)}/>
  </>
}

type Discovery = {groups:{id:string;name:string}[];people:{id:string;label:string}[]}
type GroupId = string|null
type CohortFields = {
  group_ids:GroupId[]; priority:number; system_prompt:string; platforms:Platform[]; onboarding_message:string
}
type Cohort = CohortFields & {id:string}
const byPriority=(a:Cohort,b:Cohort)=>a.priority-b.priority
const cohortPath=(id:string)=>'cohorts/'+encodeURIComponent(id)
const defaultLabel='Default (walk-ins only)'
const groupLabel=(id:GroupId)=>id===null?defaultLabel:id==='Default' || id===defaultLabel?'LDAP · '+id:id
const cohortLabel=(row:Cohort)=>row.group_ids.map(groupLabel).join(', ')

// Encode both kinds of option so a real directory ID can never be mistaken for the walk-in option.
const groupKey=(id:GroupId)=>id===null?'default':'ldap:'+id
function GroupPicker({value=[],onChange,groups,id}:{
  value?:GroupId[];onChange?:(ids:GroupId[])=>void;groups:Discovery['groups'];id?:string
}) {
  const [search,setSearch]=useState('')
  const term=search.trim()
  const labels=new Map<string,string>(groups.map(group=>[group.id,group.name && group.name!==group.id ?
    group.name+' · '+group.id : groupLabel(group.id)]))
  for (const group of value) if (group!==null && !labels.has(group)) labels.set(group,groupLabel(group))
  const options=[{value:groupKey(null),label:groupLabel(null)},
    ...Array.from(labels,([key,label])=>({value:groupKey(key),label}))]
  if (term && !labels.has(term)) options.push({value:groupKey(term),label:'Add exact LDAP ID · '+term})
  return <Select id={id} mode="multiple" showSearch searchValue={search} onSearch={setSearch}
    onBlur={()=>setSearch('')} placeholder="Choose Default or search by group name or ID"
    value={value.map(groupKey)} options={options} optionFilterProp="label"
    onChange={(keys:string[])=>{
      onChange?.(keys.map(key=>key==='default'?null:key.slice('ldap:'.length)))
      setSearch('')
    }}/>
}

type WalkInReply = {message:string; default_message:string}

function WalkInError() {
  const endpoint='admin/walk-in-error'
  const {data,error,reload}=useData<WalkInReply>(endpoint)
  const [draft,setDraft]=useState<string>()
  const {busy,run}=useAction()
  const saved=data?.message.trim()?data.message:''
  const message=draft??saved
  const override=message.trim()?message:''
  const changed=override!==saved
  function save() {
    if (!data || error) return
    run(async signal=>{
      const result=await api<WalkInReply>(endpoint,'PUT',{message:override},signal)
      if (signal.aborted) return
      queryClient.setQueryData(['console',endpoint],result)
      setDraft(undefined)
    },override?'Custom walk-in reply saved.':'Default walk-in reply restored.')
  }
  return <Flex vertical gap={8} style={{marginBottom:12}}>
    <Flex wrap align="center" gap={8}>
      <label htmlFor="walk-in-reply"><strong>Walk-in reply</strong></label>
      {data && changed && <Typography.Text role="status" type="secondary">
        {override?'Unsaved changes':'Unsaved reset to default'}
      </Typography.Text>}
    </Flex>
    {error && <Retry reload={reload}/>}
    <Input.TextArea id="walk-in-reply" autoSize={{minRows:2,maxRows:6}} maxLength={4000} showCount
      value={message} disabled={!data || busy || !!error} placeholder={data?.default_message}
      onChange={event=>setDraft(event.target.value)}/>
    {changed && <Flex wrap gap={8}>
      <IconAction label={override?'Save':'Restore default'} icon={<SaveOutlined/>} type="primary" loading={busy} disabled={!!error} onClick={save}/>
      <IconAction label="Cancel" icon={<CloseOutlined/>} disabled={busy} onClick={()=>setDraft(undefined)}/>
    </Flex>}
  </Flex>
}

// Prefer a single write between neighbours. Re-space only when a gap is exhausted
// or an existing tie would make the displayed order ambiguous.
function orderedWrites(rows:Cohort[],index:number) {
  const before=rows[index-1]?.priority??0
  const after=rows[index+1]?.priority??1000001
  const middle=Math.floor((before+after)/2)
  const ranks=rows.map((row,i)=>i===index?middle:row.priority)
  const increasing=(values:number[])=>values.every((rank,i)=>rank>0 && (!i || rank>values[i-1]))
  // For consecutive values, reuse the existing slots so only shifted rows change.
  const slots=increasing(ranks)?ranks:rows.map(row=>row.priority).sort((a,b)=>a-b)
  const reuse=increasing(slots)
  return rows.flatMap((row,i)=>{
    const priority=reuse?slots[i]:Math.floor((i+1)*1000001/(rows.length+1))
    return row.id && priority===row.priority?[]:[{...row,priority}]
  })
}

function Cohorts({enabledPlatforms}:{enabledPlatforms:Platform[]}) {
  const cohorts = useData<Cohort[]>('cohorts')
  const discovery = useData<Discovery>('discovery')
  const [edit,setEdit] = useState<Cohort|null>()
  const {busy,run} = useAction()
  const suppressEditUntil=useRef(0)
  const [drag,setDrag]=useState<string>()
  const [over,setOver]=useState<string>()
  const [preview,setPreview]=useState<Cohort[]>()
  const rows=preview??cohorts.data?.slice().sort(byPriority)??[]
  const dragIndex=drag ? rows.findIndex(row=>row.id===drag) : -1
  const locked=busy || !cohorts.data || !!cohorts.error
  function refresh() {
    cohorts.reload()
    discovery.reload()
  }
  async function persist(order:Cohort[],index:number,signal:AbortSignal) {
    try {
      // PUT replaces the entire cohort. Keep any edits made since the last poll.
      const latest=await api<Cohort[]>('cohorts','GET',undefined,signal)
      const current=new Map(latest.map(row=>[row.id,row]))
      if (latest.length!==rows.length || rows.some(row=>current.get(row.id)?.priority!==row.priority))
        throw new RequestError(409)
      const writes=orderedWrites(order,index)
      for (const {id,priority} of writes) {
        if (!id) continue
        const {group_ids,system_prompt,onboarding_message,platforms}=current.get(id)!
        await api(cohortPath(id),'PUT',{group_ids,system_prompt,onboarding_message,platforms,priority},signal)
      }
      // Create last, so a failed reorder cannot duplicate a new cohort on retry.
      const added=writes.find(row=>!row.id)
      if (added) {
        const {group_ids,system_prompt,onboarding_message,platforms,priority}=added
        await api('cohorts','POST',{group_ids,system_prompt,onboarding_message,platforms,priority},signal)
      }
    } finally {
      if (!signal.aborted) await queryClient.invalidateQueries({queryKey:['console','cohorts']})
    }
  }
  function move(id:string,to:number) {
    const from=rows.findIndex(row=>row.id===id)
    if (locked || from<0 || from===to || to<0 || to>=rows.length) return
    const order=rows.slice()
    order.splice(to,0,...order.splice(from,1))
    setPreview(order)
    run(async signal=>{
      try { await persist(order,to,signal) }
      finally { setPreview(undefined) }
    })
  }
  function endDrag() { suppressEditUntil.current=Date.now()+300;setDrag(undefined);setOver(undefined) }
  return <>
    <DashboardSection title="Cohorts" extra={<QuickAction label="Add cohort" icon={<PlusOutlined/>} disabled={locked} onClick={()=>setEdit(null)}/>}
      updatedAt={cohorts.updatedAt} configured={cohorts.data?.length ?? null} error={cohorts.error?.message}>
      <Flex vertical gap={10}>
        {cohorts.data && !cohorts.error && !rows.some(row=>row.group_ids.includes(null)) && <WalkInError/>}
        {cohorts.error ? <IconAction label="Retry" icon={<ReloadOutlined/>} onClick={cohorts.reload}/> :
          cohorts.data && rows.length!==1 && <Typography.Text type="secondary">
            {rows.length?'Jarvis uses the first matching cohort.':'Add Default to welcome walk-ins when they message Jarvis.'}
          </Typography.Text>}
        {rows.map((row,index)=>{
          const label=cohortLabel(row)
          const duplicate=rows.some(other=>other.id!==row.id && cohortLabel(other)===label)
          const target=over===row.id && drag!==row.id
          return <div key={row.id} onClick={event=>{
            if (!locked && !drag && Date.now()>=suppressEditUntil.current && rowClick(event)) setEdit(row)
          }} onDragOver={event=>{
            if (!drag || locked) return
            event.preventDefault()
            event.dataTransfer.dropEffect='move'
            setOver(row.id)
          }} onDrop={event=>{
            event.preventDefault()
            if (drag) move(drag,index)
            endDrag()
          }} style={{cursor:locked?'default':'pointer',display:'flex',alignItems:'center',gap:6,padding:'10px 8px',borderRadius:8,
            background:target?'#d2f8ed':'#f5f7f9',opacity:drag===row.id?0.55:1,
            boxShadow:target?'inset 0 '+(dragIndex<index?'-3px':'3px')+' #147766':undefined}}>
            {rows.length>1 && <span draggable={!locked} onDragStart={event=>{
              event.dataTransfer.setData('application/x-jarvis-cohort',row.id)
              event.dataTransfer.effectAllowed='move'
              setDrag(row.id)
            }} onDragEnd={endDrag} title="Reorder" style={{cursor:rows.length>1?'grab':'default',padding:4,color:'#64748b'}}>
              <HolderOutlined/>
            </span>}
            <div style={{flex:1,minWidth:0,overflowWrap:'anywhere'}}>
              <Typography.Text strong>{label}</Typography.Text>
              {duplicate && <Typography.Text type="secondary" ellipsis style={{display:'block'}}>{row.onboarding_message || row.system_prompt}</Typography.Text>}
            </div>
            {rows.length>1 && <Flex data-actions="true" gap={6}>
              <IconAction label="Move Up" type="text" size="small" aria-label={'Move '+label+' up'} disabled={locked || index===0}
                icon={<ArrowUpOutlined/>} onClick={()=>move(row.id,index-1)}/>
              <IconAction label="Move Down" type="text" size="small" aria-label={'Move '+label+' down'} disabled={locked || index===rows.length-1}
                icon={<ArrowDownOutlined/>} onClick={()=>move(row.id,index+1)}/>
            </Flex>}
            <IconAction label="Edit" icon={<EditOutlined/>} size="small" disabled={locked} aria-label={'Edit '+label} onClick={()=>setEdit(row)}/>
          </div>
        })}
      </Flex>
    </DashboardSection>
    <Modal closeIcon={closeIcon} open={edit!==undefined} title={edit?'Edit cohort':'Add cohort'} footer={null} destroyOnHidden onCancel={()=>setEdit(undefined)}
      width={640} styles={{body:{maxHeight:'72vh',overflowY:'auto',paddingInline:4}}}>
      <Form<Omit<CohortFields,'priority'>> key={edit?.id??'new'} layout="vertical" disabled={locked}
        initialValues={edit??{group_ids:[],platforms:[],onboarding_message:'Welcome! Sign in to get started at'}}
        onFinish={({group_ids,system_prompt,onboarding_message,platforms})=>run(async signal=>{
          const fields={group_ids,system_prompt,onboarding_message,platforms}
          if (edit) {
            const current=rows.find(row=>row.id===edit.id)
            if (!current) throw new RequestError(404)
            await api(cohortPath(edit.id),'PUT',{...fields,priority:current.priority},signal)
            cohorts.reload()
          } else {
            const fallback=rows.findIndex(row=>row.group_ids.includes(null))
            const index=fields.group_ids.includes(null) || fallback<0 ? rows.length : fallback
            const order=rows.slice()
            order.splice(index,0,{...fields,id:'',priority:0})
            await persist(order,index,signal)
          }
          setEdit(undefined);discovery.reload()
        },'Cohort saved.')}>
        <Form.Item name="group_ids" label="Groups" extra="Default replies only when a walk-in sends a new direct message. Select LDAP groups for automatic onboarding."
          rules={[{type:'array',required:true,min:1,message:'Choose Default or at least one group.'},
            {validator:async (_,ids:GroupId[]=[])=>{
              if (ids.some(id=>id!==null && (!id.trim() || id.length>512))) throw new Error('Enter group IDs of 1–512 characters.')
            }}]}>
          <GroupPicker groups={discovery.data?.groups??[]}/>
        </Form.Item>
        {discovery.error && <Alert type="warning" message="Enter a group ID or retry the directory." action={<IconAction label="Retry" icon={<ReloadOutlined/>} onClick={discovery.reload}/>}/>}
        <Form.Item name="system_prompt" label="System prompt" rules={required}><Input.TextArea rows={5} maxLength={16000}/></Form.Item>
        <Form.Item name="onboarding_message" label="Onboarding message" extra="Selected skill names and messages follow this text. Only Mattermost uses bullets and buttons.">
          <Input.TextArea rows={3}/>
        </Form.Item>
        <Form.Item name="platforms" label="Suggested connections">
          <Select mode="multiple" options={enabledPlatforms.map(value=>({value,label:platforms[value]}))} placeholder="Choose deployed connectors"/>
        </Form.Item>
        <Flex justify="space-between" gap={8}>
          <IconAction label="Save" icon={<SaveOutlined/>} type="primary" htmlType="submit" loading={busy}/>
          {edit && <Popconfirm title="Remove this cohort?" description={cohortLabel(edit)} {...deletePrompt}
            onConfirm={()=>run(async signal=>{
              await api(cohortPath(edit.id),'DELETE',undefined,signal)
              setEdit(undefined);refresh()
            },'Cohort removed.')}>
            <span><IconAction label="Delete" icon={<DeleteOutlined/>} danger/></span>
          </Popconfirm>}
        </Flex>
      </Form>
    </Modal>
  </>
}

function OnboardUser({open,close,onQueued}:{open:boolean;close:()=>void;onQueued:()=>void}) {
  const cohorts = useData<Cohort[]>('cohorts')
  const discovery = useData<Discovery>('discovery')
  const people = discovery.data?.people ?? []
  const {busy,run} = useAction()
  return <Modal closeIcon={closeIcon} open={open} title="Onboard user" footer={null} destroyOnHidden onCancel={close}>
    {cohorts.error && <Retry reload={cohorts.reload}/>}
    {discovery.error && <Retry reload={discovery.reload}/>}
    {cohorts.data?.length===0 && <Alert message="Add a cohort before manual enrollment."/>}
    {discovery.data && !people.length && <Alert message="No LDAP users are awaiting first enrollment."/>}
    <Form layout="vertical" disabled={busy||!people.length||!cohorts.data?.length||!!cohorts.error||!!discovery.error}
      onFinish={({uid,cohort_id})=>run(async signal=>{
        await api('onboarding/direct','POST',{uid,cohort_id},signal)
        close();discovery.reload();onQueued()
      },'Onboarding queued.')}>
      <Form.Item name="uid" label="LDAP user" rules={[{required:true}]}><Select showSearch optionFilterProp="label" options={people.map(p=>({value:p.id,label:p.label+' · '+p.id}))}/></Form.Item>
      <Form.Item name="cohort_id" label="Cohort" rules={[{required:true}]}>
        <Select showSearch optionFilterProp="label" options={cohorts.data?.slice().sort(byPriority).map(row=>({value:row.id,label:cohortLabel(row)+(row.onboarding_message?' · '+row.onboarding_message.slice(0,60):'')}))}/>
      </Form.Item>
      <IconAction label="Onboard user" icon={<UserAddOutlined/>} type="primary" htmlType="submit"/>
    </Form>
  </Modal>
}

function Ingestion() {
  const {data,error,reload,updatedAt} = useData<Record<string,number>>('analytics')
  return <DashboardSection title="Ingestion" updatedAt={updatedAt} error={error?.message} counts={data && {
    Indexed:data.indexed, Pending:data.pending, Accepted:data.accepted, Duplicates:data.duplicates, Searches:data.searches}}>
    {error ? <Retry reload={reload}/> : <Card title="Indexing queue" loading={!data}>
      <p>{data?.pending ? data.pending+' pending' : 'Queue empty'}</p>
      <a href="#search">Search authorized records →</a>
    </Card>}
  </DashboardSection>
}

export function Overview({adminId}:{adminId:string}) {
  const catalog = useData<{enabled: Platform[]}>('settings/connectors')
  const enabled = [...new Set(catalog.data?.enabled ?? [])].filter(key => Object.hasOwn(platforms, key))
  return <Flex vertical gap={18}>
    <Connectors enabled={enabled} loading={!catalog.data && !catalog.error} error={catalog.error}
      updatedAt={catalog.updatedAt} reload={catalog.reload}/>
    <Skills/>
    <Cohorts enabledPlatforms={enabled}/>
    <Users adminId={adminId}/>
    <Ingestion/>
  </Flex>
}
