import { Alert, Badge, Button, Card, Flex, Grid, Statistic, Tooltip, Typography, type ButtonProps } from 'antd'
import { DownOutlined, RightOutlined, ReloadOutlined, CloseOutlined, DeleteOutlined } from '@ant-design/icons'
import { useEffect, useState, type MouseEvent, type ReactNode } from 'react'

import dayjs from 'dayjs'
import relativeTime from 'dayjs/plugin/relativeTime'

dayjs.extend(relativeTime)

export function displayTime(date:dayjs.Dayjs,now:dayjs.Dayjs) {
  return date.isAfter(now.subtract(30,'day')) ? date.from(now) : date.toDate().toLocaleDateString()
}

export function LastUpdated({at,relative=false}: {at:number;relative?:boolean}) {
  const compact = !Grid.useBreakpoint().sm
  const [now,setNow]=useState(()=>dayjs())
  useEffect(()=>{
    if (!relative) return
    const timer=window.setInterval(()=>setNow(dayjs()),15000)
    return ()=>window.clearInterval(timer)
  },[relative])
  if (!at) return null
  const date=dayjs(at)
  const exact=date.toDate().toLocaleString()
  return <Tooltip title={exact} trigger={['hover','focus','click']}>
    <time tabIndex={0} aria-label={'Last updated '+exact} dateTime={date.toISOString()}
      style={{fontSize:12,fontWeight:400,color:'#64748b',whiteSpace:'nowrap'}}>
      {!compact && 'Last updated '}{relative?displayTime(date,date.isAfter(now)?dayjs():now):date.toDate().toLocaleTimeString()}
    </time>
  </Tooltip>
}

export function IconAction({label,icon,...props}:Omit<ButtonProps,'children'|'icon'> & {label:string;icon:ReactNode}) {
  return <Tooltip title={label} trigger={['hover','focus']}>
    <Button aria-label={label} icon={icon} {...props}/>
  </Tooltip>
}

export const closeIcon=<Tooltip title="Close"><CloseOutlined/></Tooltip>
export const deletePrompt={
  okText:<Tooltip title="Delete"><DeleteOutlined/></Tooltip>,
  cancelText:<Tooltip title="Cancel"><CloseOutlined/></Tooltip>,
  okButtonProps:{danger:true,'aria-label':'Delete'},
  cancelButtonProps:{'aria-label':'Cancel'},
}

export function rowClick(event:MouseEvent) {
  return event.target instanceof Element && event.currentTarget.contains(event.target) &&
    !event.target.closest('button, a, details, [draggable="true"], [data-actions], input, textarea')
}

export function QuickAction({label,icon,onClick,disabled}: {
  label:string; icon:ReactNode; onClick:()=>void; disabled?:boolean
}) {
  return <IconAction type="primary" size="small" icon={icon} label={label} disabled={disabled} onClick={onClick}/>
}

export function DashboardSection({title, extra, configured, counts, children, error, labels, selected, choose, updatedAt}: {
  configured?: number | null
  extra?: ReactNode
  updatedAt: number
  title: string; counts?: Record<string,number>; children: ReactNode; error?: string
  labels?: Record<string,string>; selected?: string; choose?: (key:string)=>void
}) {
  const sectionId=title.replace(/\s+/g,'-')
  const [open,setOpen] = useState<boolean>()
  useEffect(()=>{
    if (configured != null) setOpen(previous=>previous ?? configured===0)
  },[configured])
  const screen = Grid.useBreakpoint()
  return <Card styles={{body:configured!==undefined && !open && !error ? {display:"none"} : undefined,header:{paddingInline:screen.sm?24:10}}}
    title={<Flex align="center" gap={6} onClick={()=>setOpen(!open)}
      style={{cursor:'pointer',fontSize:screen.sm?20:15,fontWeight:600}}>
      <IconAction type="text" size="small" label={open?'Collapse':'Expand'} aria-label={(open?'Collapse ':'Expand ')+title}
        aria-expanded={!!open} aria-controls={sectionId}
      icon={open ? <DownOutlined/> : <RightOutlined/>}/>{title}
        {configured != null && <Badge showZero count={configured} overflowCount={Number.MAX_SAFE_INTEGER}
          title={configured+' configured'} color="#145652"/>}
      </Flex>}
    extra={<Flex align="center" gap={8}><LastUpdated relative at={updatedAt}/>{extra}</Flex>}>
    <Flex vertical gap={18}>
      {error ? <Alert type="warning" message={error}/> : configured !== undefined ? null :
        <div role={choose?'radiogroup':undefined} aria-label={title+' counters'}
          style={{display:'grid',gap:10,gridTemplateColumns:'repeat('+(screen.xl?(labels?Object.keys(labels).length:5):screen.md?3:2)+',minmax(0,1fr))'}}>
          {Object.keys(labels ?? counts ?? {}).map(key=>{
            const active = selected === key
            const metric = <Statistic title={<span style={{color:active?'#d2f8ed':'#526675'}}>{labels?.[key] ?? key}</span>}
              value={counts?.[key] ?? '—'} valueStyle={{color:active?'white':'#123b40',fontWeight:650}}/>
            const style = {background:active?'#145652':'#f2f7f7',padding:12,borderRadius:10}
            return choose ? <div key={key} role="radio" tabIndex={0} title={labels?.[key] ?? key} aria-checked={active}
              style={{...style,border:0,cursor:'pointer',textAlign:'left'}} onClick={()=>{choose(key);setOpen(true)}}
              onKeyDown={event=>{
                if (event.key==='Enter' || event.key===' ') {event.preventDefault();event.currentTarget.click();return}
                if (!['ArrowDown','ArrowRight','ArrowUp','ArrowLeft'].includes(event.key)) return
                event.preventDefault()
                const controls = Array.from(event.currentTarget.parentElement!.querySelectorAll<HTMLElement>('[role=radio]'))
                const delta = ['ArrowDown','ArrowRight'].includes(event.key)?1:-1
                const target = controls[(controls.indexOf(event.currentTarget)+delta+controls.length)%controls.length]
                target.focus(); target.click()
              }}>{metric}</div> : <div key={key} style={style}>{metric}</div>
          })}
          {!counts && !labels && <Typography.Text>Loading…</Typography.Text>}
        </div>}
      <div id={sectionId} hidden={!open}>{children}</div>
    </Flex>
  </Card>
}

export function Actions({children}: {children: ReactNode}) {
  return <Flex wrap gap={10} align="center" style={{position:'sticky',bottom:12,zIndex:5,padding:14,
    background:'#102633',color:'white',borderRadius:12,boxShadow:'0 6px 20px #10263333'}}>{children}</Flex>
}

export function Retry({reload}: {reload:()=>void}) {
  return <Alert type="warning" message="Could not load this section." action={<IconAction label="Retry" icon={<ReloadOutlined/>} onClick={reload}/>}/>
}
