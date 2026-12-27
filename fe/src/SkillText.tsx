import type { ReactNode } from 'react'

// Render only inline links. All other input, including HTML, stays plain text.
function linkTarget(raw:string) {
  if (/[\\\u0000-\u001f\u007f]/.test(raw) || raw.startsWith('//')) return
  if (!raw.startsWith('/') && !/^https?:\/\//i.test(raw)) return
  try {
    const url=new URL(raw,location.origin)
    if (url.username || url.password) return
    if (url.protocol==='https:' || (url.protocol==='http:' && url.origin===location.origin)) return url.href
  } catch { return }
}

export function SkillText({text,linksOnly=false}:{text:string;linksOnly?:boolean}) {
  const parts:ReactNode[]=[]
  let start=0
  for (const match of text.matchAll(/(?<!!)\[([^\[\]\r\n]+)\]\(([^()\s]+)\)/g)) {
    const [source,label,raw]=match
    const href=linkTarget(raw)
    if (!href) continue
    const index=match.index!
    parts.push(linksOnly?' ':text.slice(start,index),<a key={index} href={href} rel="noopener noreferrer"
      target="_blank" onClick={event=>event.stopPropagation()}>{label}</a>)
    start=index+source.length
  }
  if (linksOnly) return parts.length ? <div style={{overflowWrap:'anywhere'}}>Links · {parts}</div> : null
  return <>{parts}{text.slice(start)}</>
}
