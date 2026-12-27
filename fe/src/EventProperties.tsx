import { Descriptions, Flex, Typography } from 'antd'

export type MeetingProperties={
  importance?:unknown;sensitivity?:unknown;organizer?:unknown;attendees?:unknown[];response?:unknown
  show_as?:unknown;reminders?:unknown[];categories?:string[];is_organizer?:boolean;response_requested?:boolean
  is_online_meeting?:boolean;online_meeting_url?:string;recurrence?:unknown;exceptions?:unknown
  flags:Record<string,unknown>
}

const fields=[
  ['Importance','importance'],
  ['Sensitivity','sensitivity'],
  ['Show as','show_as','busy_status','availability'],
  ['Organizer','organizer'],
  ['You are the organizer','is_organizer'],
  ['Invitees','attendees','invitees','recipients'],
  ['Required invitees','required_attendees'],
  ['Optional invitees','optional_attendees'],
  ['Your response','response','response_status'],
  ['Response requested','response_requested','response_required'],
  ['Recurrence','recurrence','recurrence_pattern'],
  ['Exceptions','exceptions'],
  ['Reminders','reminders'],
  ['Reminder enabled','is_reminder_on','reminder_set'],
  ['Reminder (minutes before start)','reminder_minutes_before_start'],
  ['Categories','categories'],
  ['Online meeting','is_online_meeting'],
  ['Meeting URL','online_meeting_url','join_url','online_meeting_join_url'],
  ['Online meeting details','online_meeting'],
  ['Meeting provider','online_meeting_provider'],
] as const
const normalize=(key:string)=>key.replace(/[_ -]/g,'').toLowerCase()
export function flagEnabled(flags:MeetingProperties['flags'],...keys:string[]) {
  return Object.entries(flags??{}).some(([name,value])=>keys.includes(normalize(name)) && value===true)
}
const words=(text:string)=>text.replace(/([a-z0-9])([A-Z])/g,'$1 $2').replace(/[_-]/g,' ')
const label=(text:string)=>words(text).replace(/^./,letter=>letter.toUpperCase())
const personFields=new Map([
  ['name','Name'],['displayname','Name'],['emailaddress','Email address'],['email','Email'],
  ['address','Address'],['type','Role'],['role','Role'],['attendeetype','Role'],['recipienttype','Role'],
  ['status','Response status'],['response','Response'],['responsestatus','Response status'],['meetingresponsestatus','Response status'],
])

// Provider properties may contain nested objects, arrays, empty values and flags with unfamiliar names.
function Value({value,person=false,raw=false}:{value:unknown;person?:boolean;raw?:boolean}) {
  if (value==null) return <Typography.Text type="secondary">Unspecified</Typography.Text>
  if (typeof value==='boolean') return <>{value?'Yes':'No'}</>
  if (Array.isArray(value)) {
    if (!value.length) return <>None</>
    if (value.every(item=>typeof item==='string' && item.length)) return <>{value.join(' · ')}</>
    return <Flex vertical gap={8} style={{width:'100%'}}>{value.map((item,index)=>
      <div key={index} style={index?{paddingTop:8,borderTop:'1px solid #e5e7eb'}:undefined}>
        <Value value={item} person={person} raw={raw}/>
      </div>)}</Flex>
  }
  if (typeof value==='object') {
    const entries=Object.entries(value)
    if (!entries.length) return <>None</>
    return <dl style={{margin:0}}>{entries.map(([key,item])=>{
      const title=raw?key:(person && personFields.get(normalize(key))) || label(key)
      return <div key={key} style={{display:'flex',flexWrap:'wrap',gap:'0 8px'}}>
        <dt style={{color:'#526675'}}>{title}</dt>
        <dd style={{margin:0,minWidth:0}}><Value value={item} raw={raw}/></dd>
      </div>
    })}</dl>
  }
  return <span style={{whiteSpace:'pre-wrap'}}>{value===''?'(empty)':String(value)}</span>
}

export function EventProperties({event}:{event:MeetingProperties}) {
  const flags=Object.entries(event.flags??{})
  const remaining=new Map(flags)
  const supplied=Object.entries(event)
  const properties=fields.flatMap(([title,...aliases])=>{
    const names=new Set(aliases.map(normalize))
    const top=supplied.find(([name,value])=>names.has(normalize(name)) && value!=null)
    const flag=flags.find(([name])=>names.has(normalize(name)))
    const entry=flag && top && Array.isArray(top[1]) && top[1].length===0 ? flag : top??flag
    if (!entry) return []
    // If both sources disagree, retain the provider's original field in the additional properties.
    if (flag && (entry===flag || (top && JSON.stringify(flag[1])===JSON.stringify(top[1])))) remaining.delete(flag[0])
    const person=title==='Organizer' || title.toLowerCase().includes('invitees')
    return [{key:title,label:title,children:<Value value={entry[1]} person={person}/>}]
  })
  return <>
    {!!properties.length && <Descriptions title="Meeting details" size="small" column={1} bordered items={properties}/>}
    {!!remaining.size && <Descriptions title="Additional Outlook properties" size="small" column={1} bordered
      items={Array.from(remaining,([name,value])=>({key:name,label:name,children:<Value value={value} raw/>}))}/>}
  </>
}
