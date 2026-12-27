import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Alert, Button, Calendar, Card, Collapse, DatePicker, Descriptions, Empty, Flex, Spin, Tag, Typography } from 'antd'
import { LeftOutlined, ReloadOutlined, RightOutlined } from '@ant-design/icons'
import dayjs, { type Dayjs } from 'dayjs'
import { api, RequestError } from './api'
import { EventProperties, flagEnabled, type MeetingProperties } from './EventProperties'
import { IconAction, LastUpdated } from './ui'

type CalendarEvent=MeetingProperties & {
  id:string;calendar_id:string;title:string;start:string;end:string;timezone?:string
  location?:string;description?:string;source?:string;all_day:boolean;recurring:boolean
  private:boolean;revision?:string;series_id?:string|null
  exception?:boolean;cancelled?:boolean;sync_status?:string;original_start?:string
  occurrence_id?:string;position?:number
}
const eventKey=(event:CalendarEvent)=>JSON.stringify([event.calendar_id,event.id])

type Page={events:CalendarEvent[];next_cursor?:string|null}
const dateKey=(date:Dayjs)=>date.format('YYYY-MM-DD')

async function loadEvents(start:string,end:string,signal:AbortSignal) {
  const params=new URLSearchParams({start,end})
  const left=Date.parse(start),right=Date.parse(end)
  const cursors=new Set<string>()
  const events=new Map<string,CalendarEvent>()
  while (true) {
    const page=await api<Page>('calendar/events?'+params,'GET',undefined,signal)
    for (const event of page.events) {
      const from=Date.parse(event.start),to=Date.parse(event.end)
      if (!(from<to)) throw new Error('Invalid event interval')
      if (from<right && to>left) events.set(eventKey(event),{
        ...event,
        private:event.private ?? flagEnabled(event.flags,'private','isprivate'),
        recurring:event.recurring ?? flagEnabled(event.flags,'recurring','isrecurring'),
        all_day:event.all_day ?? flagEnabled(event.flags,'allday','isallday','alldayevent'),
      })
    }
    if (!page.next_cursor) break
    if (cursors.has(page.next_cursor)) throw new Error('Repeated calendar cursor')
    cursors.add(page.next_cursor)
    params.set('cursor',page.next_cursor)
  }
  return [...events.values()].sort((a,b)=>Number(b.all_day)-Number(a.all_day) || Date.parse(a.start)-Date.parse(b.start))
}

function indexDays(first:Dayjs,events:CalendarEvent[]) {
  const days=new Map<string,CalendarEvent[]>()
  // Local midnights can be 23 or 25 hours apart. An event ending at midnight skips the next day.
  const bounds=Array.from({length:43},(_,i)=>first.add(i,'day').startOf('day'))
  for (const event of events) {
    const start=Date.parse(event.start), end=Date.parse(event.end)
    for (let i=0;i<42;i++) {
      if (start>=bounds[i+1].valueOf() || end<=bounds[i].valueOf()) continue
      const key=dateKey(bounds[i])
      if (!days.has(key)) days.set(key,[])
      days.get(key)!.push(event)
    }
  }
  return days
}

function EventDetails({event}:{event:CalendarEvent}) {
  const stamp=(value:string)=>dayjs(value).format('ddd, D MMM YYYY · HH:mm:ss Z')
  return <Flex vertical gap={12}>
    <Descriptions size="small" column={1} bordered>
      <Descriptions.Item label="Start">{stamp(event.start)}</Descriptions.Item>
      <Descriptions.Item label="End (exclusive)">{stamp(event.end)}</Descriptions.Item>
      <Descriptions.Item label="Original time zone">{event.timezone || 'Unspecified'}</Descriptions.Item>
      <Descriptions.Item label="Calendar">{event.calendar_id}</Descriptions.Item>
      {event.source && <Descriptions.Item label="Source">{event.source}</Descriptions.Item>}
      <Descriptions.Item label="Event ID">{event.id}</Descriptions.Item>
      {event.occurrence_id && <Descriptions.Item label="Occurrence ID">{event.occurrence_id}</Descriptions.Item>}
      {event.original_start && <Descriptions.Item label="Original start">{stamp(event.original_start)}</Descriptions.Item>}
      {event.position!=null && <Descriptions.Item label="Series position">{event.position}</Descriptions.Item>}
      {event.series_id && <Descriptions.Item label="Series ID">{event.series_id}</Descriptions.Item>}
      {event.revision && <Descriptions.Item label="Revision">{event.revision}</Descriptions.Item>}
      {event.sync_status && <Descriptions.Item label="Sync status">{event.sync_status}</Descriptions.Item>}
      {event.exception!==undefined && <Descriptions.Item label="Exception">{event.exception?'Yes':'No'}</Descriptions.Item>}
      {event.cancelled!==undefined && <Descriptions.Item label="Cancelled">{event.cancelled?'Yes':'No'}</Descriptions.Item>}
      {event.location && <Descriptions.Item label="Location">{event.location}</Descriptions.Item>}
      <Descriptions.Item label="All day">{event.all_day?'Yes':'No'}</Descriptions.Item>
      <Descriptions.Item label="Recurring">{event.recurring?'Yes':'No'}</Descriptions.Item>
      <Descriptions.Item label="Private">{event.private?'Yes':'No'}</Descriptions.Item>
    </Descriptions>
    <EventProperties event={event}/>
    {event.description && <div><Typography.Text strong>Description</Typography.Text>
      <div style={{whiteSpace:'pre-wrap'}}>{event.description}</div>
    </div>}
  </Flex>
}

function EventSummary({event}:{event:CalendarEvent}) {
  const start=dayjs(event.start),end=dayjs(event.end)
  const format=start.isSame(end,'day')?'HH:mm':'D MMM HH:mm'
  return <Flex vertical gap={4}>
    <Flex align="center" wrap gap={4}>
      {event.all_day ? <Tag color="blue">All day</Tag> : <Typography.Text type="secondary">{start.format(format)} – {end.format(format)}</Typography.Text>}
      {event.recurring && <Tag>Recurring</Tag>}
      {event.exception && <Tag color="purple">Exception</Tag>}
      {event.private && <Tag color="gold">Private</Tag>}
    </Flex>
    <Typography.Text strong>{event.title || 'Untitled event'}</Typography.Text>
    {event.location && <Typography.Text type="secondary">{event.location}</Typography.Text>}
  </Flex>
}

export function CalendarView({owner}:{owner:string}) {
  const [selected,select]=useState(()=>dayjs().startOf('day'))
  const first=selected.startOf('month').startOf('week')
  const start=first.toISOString(),end=first.add(42,'day').startOf('day').toISOString()
  const query=useQuery({
    queryKey:['console','calendar/events',owner,start,end],
    queryFn:({signal})=>loadEvents(start,end,signal),
    refetchInterval:state=>state.state.error instanceof RequestError && [401,403,404].includes(state.state.error.status)?false:30000,
  })
  const days=useMemo(()=>indexDays(dayjs(start),query.error?[]:query.data??[]),[start,query.data,query.error])
  const events=days.get(dateKey(selected))??[]
  return <Flex vertical gap={16}>
    <Flex align="center" wrap gap={10}>
      <Typography.Title level={3} style={{margin:0}}>Calendar</Typography.Title>
      <Typography.Text type="secondary">{Intl.DateTimeFormat().resolvedOptions().timeZone}</Typography.Text>
      <div style={{marginLeft:'auto'}}><LastUpdated at={query.dataUpdatedAt}/></div>
      <IconAction label="Refresh calendar" icon={<ReloadOutlined/>} loading={query.isFetching} onClick={()=>void query.refetch()}/>
    </Flex>
    <Flex align="start" wrap gap={16}>
      <Card style={{flex:'1 1 340px',minWidth:0}} styles={{body:{padding:12}}}>
        <Calendar fullscreen={false} value={selected} onSelect={date=>select(date.startOf('day'))}
          headerRender={()=><Flex align="center" justify="space-between" gap={6} wrap>
            <IconAction label="Previous month" icon={<LeftOutlined/>} onClick={()=>select(selected.subtract(1,'month'))}/>
            <DatePicker picker="month" aria-label="Go to month" value={selected} allowClear={false}
              format="MMMM YYYY" style={{width:162}} onChange={date=>{if (date) select(date.startOf('month'))}}/>
            <IconAction label="Next month" icon={<RightOutlined/>} onClick={()=>select(selected.add(1,'month'))}/>
            <Button size="small" onClick={()=>select(dayjs().startOf('day'))}>Today</Button>
          </Flex>}
          fullCellRender={date=>{
            const count=days.get(dateKey(date))?.length??0
            const active=date.isSame(selected,'day')
            return <div className="ant-picker-cell-inner" style={{height:44,lineHeight:'22px',width:'92%'}}
              aria-label={date.format('D MMMM YYYY')+(query.error || !query.data?'':' · '+count+' events')}>
              {date.date()}
              {!!count && <div style={{fontSize:11,lineHeight:'16px',color:active?'inherit':'#096c60',fontWeight:600}}>{count}</div>}
            </div>
          }}/>
        <Typography.Text type="secondary">{query.error?'Event counts unavailable.':query.isPending?'Loading events…':'Numbers below dates show event counts.'}</Typography.Text>
      </Card>
      <Card style={{flex:'2 1 420px',minWidth:0}} title={selected.format('dddd, D MMMM YYYY')}>
        {query.error ? <Alert type="error" message="Could not load your calendar." action={<Button onClick={()=>void query.refetch()}>Retry</Button>}/> :
          query.isPending ? <Spin/> : !events.length ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="No events to display for this day."/> :
          <Collapse key={dateKey(selected)} items={events.map(event=>({
            key:eventKey(event),label:<EventSummary event={event}/>,children:<EventDetails event={event}/>,
          }))}/>}
      </Card>
    </Flex>
  </Flex>
}
