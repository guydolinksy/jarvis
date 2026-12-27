// Capture before reading platform deep links or starting authentication.
const key='jarvis.alfred.pending'
const valid=(state:unknown):state is string=>typeof state==='string' && /^[A-Za-z0-9_-]{43}$/.test(state)
type Pending={state:string;expires:number}
let pending:Pending|undefined
let expiry:number|undefined
let invalid=false

export function clearPairing() {
  pending=undefined
  invalid=false
  window.clearTimeout(expiry)
  try { sessionStorage.removeItem(key) } catch { /* In-memory only when storage is unavailable. */ }
}

function remember(value:Pending) {
  pending=value
  window.clearTimeout(expiry)
  expiry=window.setTimeout(()=>{clearPairing();invalid=true},value.expires-Date.now())
  try { sessionStorage.setItem(key,JSON.stringify(value)) } catch { /* A redirect will require a new link. */ }
}

function capture() {
  const incoming=new URLSearchParams(location.search).getAll('alfred_state')
  if (incoming.length) {
    history.replaceState(null,'','/#connections')
    clearPairing()
    if (incoming.length===1 && valid(incoming[0])) remember({state:incoming[0],expires:Date.now()+600000})
    else invalid=true
    return
  }
  try {
    const raw=sessionStorage.getItem(key)
    if (!raw) return
    const stored=JSON.parse(raw)
    if (valid(stored?.state) && Number.isFinite(stored.expires) && stored.expires>Date.now() && stored.expires<=Date.now()+600000) {
      remember(stored)
    } else {
      clearPairing()
      invalid=true
    }
    history.replaceState(null,'','/#connections')
  } catch { clearPairing() }
}
capture()

export function pairing() {
  return {pending,invalid}
}

export function limitPairing(state:string,expires:number) {
  if (!pending || pending.state!==state || !Number.isFinite(expires)) return
  remember({state,expires:Math.min(pending.expires,expires)})
}
