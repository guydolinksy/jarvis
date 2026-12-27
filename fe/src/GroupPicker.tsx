import { useState } from 'react'
import { Select } from 'antd'

export type GroupId = string|null
const defaultLabel='Default (walk-ins only)'
export const groupLabel=(id:GroupId)=>id===null?defaultLabel:id==='Default' || id===defaultLabel?'LDAP · '+id:id

// Encode both kinds of option so a real directory ID can never be mistaken for the walk-in option.
export const groupKey=(id:GroupId)=>id===null?'default':'ldap:'+id
export function GroupPicker({value=[],onChange,groups,id,maxCount,defaultOption=defaultLabel}:{
  value?:GroupId[];onChange?:(ids:GroupId[])=>void;groups:{id:string;name:string}[];id?:string;maxCount?:number;defaultOption?:string
}) {
  const [search,setSearch]=useState('')
  const term=search.trim()
  const labels=new Map<string,string>(groups.map(group=>[group.id,group.name && group.name!==group.id ?
    group.name+' · '+group.id : groupLabel(group.id)]))
  for (const group of value) if (group!==null && !labels.has(group)) labels.set(group,groupLabel(group))
  const options=[{value:groupKey(null),label:defaultOption},
    ...Array.from(labels,([key,label])=>({value:groupKey(key),label}))]
  if (term && !labels.has(term)) options.push({value:groupKey(term),label:'Add exact LDAP ID · '+term})
  return <Select id={id} mode="multiple" maxCount={maxCount} showSearch searchValue={search} onSearch={setSearch}
    onBlur={()=>setSearch('')} placeholder="Choose Default or search by group name or ID"
    value={value.map(groupKey)} options={options} optionFilterProp="label"
    onChange={(keys:string[])=>{
      onChange?.(keys.map(key=>key==='default'?null:key.slice('ldap:'.length)))
      setSearch('')
    }}/>
}
