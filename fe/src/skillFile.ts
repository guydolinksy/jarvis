import { groupLabel, type GroupId } from './GroupPicker'

export const skillGroupLabel=(id:GroupId)=>id===null?'Default':groupLabel(id)
export const skillModes={
  pull:'Available in UI',
  push:'Auto install',
  option:'Highlight in onboarding',
  always:'Auto use',
}
export type SkillGroup={group_id:GroupId;mode:keyof typeof skillModes;onboarding_message:string}
export type SkillDraft={kind:'skill';name:string;native_name?:string;description:string;body:string;groups:SkillGroup[]}

const reservedNames=new Set(['help','clear','compact','model','exit','quit','settings','anthropic','claude'])

export function nativeName(title:string) {
  // Mirror the ASCII part of the server's case folding before compatibility decomposition.
  return title.trim().toLowerCase().replace(/ß/g,'ss').normalize('NFKD')
    .replace(/[^\x00-\x7f]/g,'').replace(/[^a-z0-9]+/g,'-').replace(/^-|-$/g,'')
}

export function validateSkillName(value:string,explicit?:string) {
  if (!value?.trim()) throw new Error('Enter a skill name.')
  if (value.trim().length>128) throw new Error('Shorten the display name to 128 UTF-16 units or fewer.')
  if (explicit!==undefined && (typeof explicit!=='string' || explicit.length>64 || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(explicit)))
    throw new Error('Use 1–64 lowercase letters or digits with single hyphens between words for native_name.')
  const slug=explicit ?? nativeName(value)
  if (slug.length>64) throw new Error('Shorten the name so the LibreChat name fits within 64 characters.')
  if (reservedNames.has(slug) || /^(claude|anthropic)-/.test(slug))
    throw new Error('LibreChat reserves “'+slug+'”. Change '+(explicit?'native_name in the skill file.':'the skill name.'))
}

export function validateSkillDescription(value='') {
  if (value.trim().length>1024) throw new Error('Shorten the description to 1,024 UTF-16 units or fewer.')
}

export function validateSkillBody(value:string) {
  if (!value?.trim()) throw new Error('Enter SKILL.md content.')
  if (value.length>100000) throw new Error('Shorten SKILL.md to 100,000 UTF-16 units or fewer.')
}

export function skillGroupFields({group_id,mode,onboarding_message}:SkillGroup):SkillGroup {
  return {group_id,mode,onboarding_message}
}

export function exportSkill({name,native_name,description,body,groups}:SkillDraft,format:'json'|'jsonl'='json') {
  const skill:SkillDraft={
    kind:'skill',name,native_name,description,body,
    groups:groups.map(skillGroupFields),
  }
  const url=URL.createObjectURL(new Blob([JSON.stringify(skill,null,format==='json'?2:0)+'\n'],{type:format==='json'?'application/json':'application/x-ndjson'}))
  const link=document.createElement('a')
  link.href=url
  link.download=(name.replace(/[^\p{L}\p{N}_-]+/gu,'-').slice(0,80)||'skill')+'.'+format
  link.click()
  window.setTimeout(()=>URL.revokeObjectURL(url),1000)
}

function hasFields(value:unknown,keys:string[]):value is Record<string,unknown> {
  return !!value && typeof value==='object' && !Array.isArray(value) &&
    Object.keys(value).length===keys.length && keys.every(key=>Object.hasOwn(value,key))
}

export function validateSkillGroups(rows:SkillGroup[]=[]) {
  if (!rows.length || rows.length>100 || new Set(rows.map(row=>row.group_id)).size!==rows.length ||
      rows.some(({group_id:id})=>id!==null && (!id.trim() || id!==id.trim() || Array.from(id).length>512)))
    throw new Error('Choose 1–100 distinct groups. LDAP IDs can have up to 512 characters.')
  if (rows.some(row=>!Object.hasOwn(skillModes,row.mode))) throw new Error('Choose a mode for each group.')
  const missing=rows.find(row=>row.mode==='option' && !row.onboarding_message.trim())
  if (missing) throw new Error('Enter an onboarding message for '+skillGroupLabel(missing.group_id)+'.')
}

export function readSkill(text:string):SkillDraft {
  let value:unknown
  try { value=JSON.parse(text) }
  catch { throw new Error('Choose a valid JSON file containing one skill.') }
  const keys=['kind','name','description','body','groups']
  if (value && typeof value==='object' && Object.hasOwn(value,'native_name')) keys.push('native_name')
  if (!hasFields(value,keys) || value.kind!=='skill')
    throw new Error('Choose one exported skill with kind, name, description, body and groups. Only native_name is optional.')
  const {name,native_name,description,body,groups}=value
  if (typeof name!=='string' || typeof description!=='string' || typeof body!=='string')
    throw new Error('Name, description and SKILL.md content must be text.')
  if (native_name!==undefined && typeof native_name!=='string') throw new Error('native_name must be text.')
  validateSkillName(name,native_name)
  validateSkillDescription(description)
  validateSkillBody(body)
  if (!Array.isArray(groups) || !groups.every((row:unknown):row is SkillGroup=>
    hasFields(row,['group_id','mode','onboarding_message']) &&
    (row.group_id===null || typeof row.group_id==='string') &&
    typeof row.mode==='string' && Object.hasOwn(skillModes,row.mode) && typeof row.onboarding_message==='string'))
    throw new Error('Each group needs a group ID, a mode (pull, push, option or always) and an onboarding message field.')
  validateSkillGroups(groups)
  return {kind:'skill',name:name.trim(),native_name,description:description.trim(),body,groups:groups.map(skillGroupFields)}
}

// Preserve explicit Default settings and every directory rule. Distinct messages matter even when retained for later editing.
export function defaultChoices({groups}:SkillDraft) {
  if (groups.some(row=>row.group_id===null)) return []
  const choices:SkillGroup[]=[]
  for (const row of groups) {
    if (row.mode==='pull' || choices.some(other=>other.mode===row.mode && other.onboarding_message===row.onboarding_message)) continue
    choices.push(row)
  }
  if (choices.length && groups.length===100)
    throw new Error('Adding Default would exceed 100 groups. Review the file and make room for Default.')
  return choices
}

export function withDefault(skill:SkillDraft,choice:SkillGroup):SkillDraft {
  return {...skill,groups:[...skill.groups,{...choice,group_id:null}]}
}
