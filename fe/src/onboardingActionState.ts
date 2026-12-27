// Strip the action from the URL before platform routing or an OIDC redirect.
const key='jarvis.onboarding.action'
const valid=(token:unknown):token is string=>typeof token==='string' && /^[a-f0-9]{32}[A-Za-z0-9_-]{44}$/.test(token)
const lifetime=24*60*60*1000

export function clearOnboardingAction() {
  onboardingAction=undefined
  try { sessionStorage.removeItem(key) } catch { /* Storage may be blocked. */ }
}

function capture():string|undefined {
  if (location.hash.startsWith('#onboarding_action=')) {
    const token=location.hash.slice('#onboarding_action='.length)
    history.replaceState(null,'','/')
    clearOnboardingAction()
    if (!valid(token)) return ''
    try { sessionStorage.setItem(key,JSON.stringify({token,expires:Date.now()+lifetime})) } catch { /* In memory only. */ }
    return token
  }
  try {
    const saved=sessionStorage.getItem(key)
    if (!saved) return
    const {token,expires}=JSON.parse(saved)
    if (valid(token) && Number.isFinite(expires) && expires>Date.now() && expires<=Date.now()+lifetime) return token
  } catch { /* No usable pending action. */ }
  clearOnboardingAction()
}

export let onboardingAction:string|undefined
onboardingAction=capture()
