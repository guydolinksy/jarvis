import { clearOnboardingAction, onboardingAction } from './onboardingActionState'
import { OnboardingAction } from './OnboardingAction'
import { clearPairing } from './alfredState'
import { QueryClientProvider } from '@tanstack/react-query'
import { createRoot } from 'react-dom/client'
import { useEffect, useState } from 'react'
import { App, Button, ConfigProvider, Flex, Grid, Layout, Menu, Result, Spin, Tooltip } from 'antd'
import { SafetyOutlined, CalendarOutlined, AppstoreOutlined, BookOutlined, DashboardOutlined, LinkOutlined, LogoutOutlined, SearchOutlined, SettingOutlined } from '@ant-design/icons'
import { api, graphReturn, queryClient, requested, type Profile } from './api'
import { IconAction } from './ui'
import { Restrictions } from './Restrictions'
import { defaultSite, Site } from './site'
import { CalendarView } from './CalendarView'
import { Overview } from './Overview'
import { Catalog, Library } from './Library'
import { Connections } from './Connections'
import { Settings, Search } from './Settings'

const pages = [
  {key:'overview', label:'Overview', icon:<DashboardOutlined/>, admin:true},
  {key:'search', label:'Search', icon:<SearchOutlined/>},
  {key:'calendar', label:'Calendar', icon:<CalendarOutlined/>},
  {key:'library', label:'Resources', icon:<BookOutlined/>},
  {key:'connections', label:'My connections', icon:<LinkOutlined/>},
  {key:'restrictions', label:'Restrictions', icon:<SafetyOutlined/>},
  {key:'catalog', label:'Manage resources', icon:<AppstoreOutlined/>, admin:true},
  {key:'settings', label:'Settings', icon:<SettingOutlined/>},
]
const attempt = 'console.oidc.started'
function login() {
  location.replace('/api/v1/auth/login' + (requested && requested!=='graph' && location.hash === '#connections' ? '?platform=' + requested : ''))
}

function Console() {
  const [action,setAction]=useState(onboardingAction)
  const [skill,setSkill]=useState('')
  const [user, setUser] = useState<Profile>()
  const [state, setState] = useState<'loading'|'signed-out'|'retry'|'failed'>('loading')
  const [hash, setHash] = useState(location.hash)
  const [branding, setSite] = useState<typeof defaultSite>()
  const site = branding ?? defaultSite
  const [loggingOut, setLoggingOut] = useState(false)
  const {message} = App.useApp()
  useEffect(()=>{
    if (graphReturn==='error') message.error('Microsoft authorization failed. Check the connection and try again.')
    if (graphReturn==='success') message.info('Returned from Microsoft. Check the mailbox status below.')
  },[message])
  const wide = Grid.useBreakpoint().md
  const allowed = pages.filter(item => !item.admin || user?.admin === true)
  const current = allowed.find(item => '#' + item.key === hash) ?? allowed[0]
  useEffect(() => {
    document.title = user ? (action!==undefined?'Skill invitation':current.label) + ' | ' + site.name : site.name
  }, [user, current, site, action])
  useEffect(() => {
    const controller = new AbortController()
    const change = () => {
      // A fragment link opened in this tab can skip document navigation.
      if (location.hash.startsWith('#onboarding_action=')) {
        location.reload()
        return
      }
      setSkill('')
      setHash(location.hash)
    }
    const restore = (event: PageTransitionEvent) => { if (event.persisted) location.reload() }
    let expired = false
    function expire() {
      if (expired) return
      expired = true
      queryClient.clear()
      setUser(undefined)
      try {
        const last = Number(sessionStorage.getItem(attempt))
        if (!last || Date.now() - last >= 300000) {
          sessionStorage.setItem(attempt, String(Date.now()))
          login()
          return
        }
      } catch { /* Do not loop when browser storage is blocked. */ }
      setState('retry')
    }
    window.addEventListener('hashchange', change)
    window.addEventListener('pageshow', restore)
    window.addEventListener('session-expired', expire)
    fetch('/branding/site.json', {credentials:'omit', redirect:'error', signal:controller.signal})
      .then(async response => {
        if (!response.ok) return defaultSite
        const data = await response.json()
        const name = typeof data?.name === 'string' && data.name.trim()
        return name ? {name} : defaultSite
      }).then(setSite).catch(() => {
        if (!controller.signal.aborted) setSite(defaultSite)
      })
    api<Profile>('me','GET',undefined,controller.signal).then(setUser).catch(() => {
      if (!expired && !controller.signal.aborted) setState('failed')
    })
    return () => {
      controller.abort()
      window.removeEventListener('hashchange',change)
      window.removeEventListener('pageshow',restore)
      window.removeEventListener('session-expired',expire)
    }
  }, [])
  async function logout() {
    clearOnboardingAction()
    clearPairing()
    setLoggingOut(true)
    try {
      await api('auth/logout','POST')
      queryClient.clear()
      setUser(undefined)
      setState('signed-out')
      try { sessionStorage.removeItem(attempt) } catch { /* No tab storage. */ }
    } catch { message.error('Could not confirm sign-out.') }
    finally { setLoggingOut(false) }
  }
  if (!user) return state === 'loading' ? <Spin fullscreen/> :
    <Result status="info" title={state === 'signed-out' ? 'Signed out' : 'Session unavailable'}
      subTitle={state === 'signed-out' ? 'Reload to sign in through your configured sign-in provider.' :
        state === 'retry' ? 'Retry takes you to your configured sign-in provider.' : 'Check your connection and browser cookie settings.'}
      extra={state !== 'signed-out' && <Button onClick={state === 'retry' ? login : () => location.reload()}>Retry</Button>}/>
  if (action!==undefined) return <OnboardingAction siteName={site.name} token={action} email={user.email} close={name=>{
    clearOnboardingAction()
    if (name) {
      setSkill(name)
      history.replaceState(null,'','/#library')
      setHash('#library')
    }
    setAction(undefined)
  }}/>
  const screens: Record<string, React.ReactNode> = {
    overview: user.admin === true && <Overview adminId={user.id}/>, search:<Search/>,
    calendar:<CalendarView owner={user.id}/>, library:<Library initialSearch={skill}/>, connections:<Connections user={user}/>, catalog:user.admin === true && <Catalog/>,
    settings:<Settings user={user}/>,
  }
  return <Layout style={{height:'100dvh',overflow:'hidden',flexDirection:wide?'row':'column'}}>
    <Flex vertical style={{background:'#102633',width:wide?244:'100%',padding:wide?16:8,flexShrink:0,minHeight:0}} gap={wide?18:4}>
      <a href="/" style={{display:'flex',alignItems:'center',flexShrink:0,gap:12,color:'white',fontSize:wide?22:18,
        fontWeight:650,padding:wide?8:0,overflowWrap:'anywhere',textDecoration:'none'}}>
        <img width="34" height="34" src="/branding/logo.svg" alt=""/>{site.name}
      </a>
      <nav aria-label="Main" style={{flex:wide?'1 1 0':'none',minHeight:0,overflowY:wide?'auto':undefined,overscrollBehavior:'contain'}}>
        <Menu theme="dark" mode={wide?'inline':'horizontal'} selectedKeys={[current.key]}
          items={allowed.map(({key,label,icon})=>({key,icon,label:<a href={'#'+key}>{label}</a>}))}/>
      </nav>
      <Flex align="center" gap={8}
        style={{flexShrink:0,padding:wide?8:0,color:'white',overflowWrap:'anywhere'}}>
        <Flex vertical style={{minWidth:0,flex:1}}>
          <strong>{user.name || user.id}</strong>
          <Tooltip title={user.email} trigger={['hover','focus','click']}>
            <span tabIndex={0} style={{whiteSpace:'nowrap',overflow:'hidden',textOverflow:'ellipsis'}}>{user.email}</span>
          </Tooltip>
        </Flex>
        <IconAction label="Sign out" ghost style={{flexShrink:0}} loading={loggingOut} icon={<LogoutOutlined/>} onClick={logout}/>
      </Flex>
    </Flex>
    <Layout.Content style={{minWidth:0,minHeight:0,overflow:'auto',padding:wide?'36px 4vw':16,overflowWrap:'anywhere'}}>
      <div style={{maxWidth:wide?'calc(1320px - 8vw)':undefined}}>
        <Restrictions key={JSON.stringify([user.org_id,user.id])} active={current.key==='restrictions'}/>
        <Site.Provider value={branding}>{screens[current.key]}</Site.Provider>
      </div>
    </Layout.Content>
  </Layout>
}

createRoot(document.getElementById('root')!).render(
  <ConfigProvider theme={{token:{colorPrimary:'#096c60',colorBgLayout:'#f4f6f8',borderRadius:9},
    components:{Menu:{darkItemBg:'#102633',darkItemSelectedBg:'#145652'}}}}>
    <QueryClientProvider client={queryClient}><App><Console/></App></QueryClientProvider>
  </ConfigProvider>
)
