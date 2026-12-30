import { Site } from './site'
import { useContext, useEffect, useRef, useState } from 'react'
import { Typography, type FormInstance } from 'antd'
import { api } from './api'

export function SlackSetup() {
  const site = useContext(Site)
  if (!site) return <p role="status">Loading app name…</p>
  const name = JSON.stringify(site.name)
  const manifest = `display_information:
  name: ${name}
  description: Personal AI assistant
  background_color: "#16213E"
features:
  bot_user:
    display_name: ${name}
    always_online: true
  app_home:
    home_tab_enabled: false
    messages_tab_enabled: true
    messages_tab_read_only_enabled: false
oauth_config:
  scopes:
    bot:
      - users:read
      - users:read.email
      - channels:read
      - channels:history
      - groups:read
      - groups:history
      - im:read
      - im:history
      - im:write
      - mpim:read
      - mpim:history
      - chat:write
settings:
  org_deploy_enabled: false
  socket_mode_enabled: true
  interactivity:
    is_enabled: true
  token_rotation_enabled: false`
  return <ol style={{paddingInlineStart:20}}>
    <li>Open <a href="https://api.slack.com/apps" target="_blank" rel="noopener noreferrer">Slack apps</a> and choose <strong>Create New App → From a manifest</strong>. Select the workspace where <bdi>{site.name}</bdi> will run.</li>
    <li>Choose YAML, replace the example with this manifest, then select <strong>Next → Create</strong>.
      <Typography.Paragraph copyable={{text:manifest}} style={{marginBlock:8}}>Copy YAML</Typography.Paragraph>
      <pre style={{maxHeight:200,overflow:'auto'}}>{manifest}</pre>
    </li>
    <li>Open <strong>OAuth &amp; Permissions</strong>, choose <strong>Install to Workspace</strong> and select <strong>Allow</strong>.</li>
    <li>Under <strong>OAuth &amp; Permissions</strong>, copy the Bot User OAuth Token beginning with <code>xoxb-</code>. Paste it below and select <strong>Fetch IDs</strong> or enter both IDs manually. Review the IDs.</li>
    <li>Enable <strong>Socket Mode</strong> and <strong>Interactivity &amp; Shortcuts</strong> if you’re updating an existing app. In <strong>Basic Information → App-Level Tokens</strong>, generate a token with <code>connections:write</code>. Paste the <code>xapp-</code> token from this same app below and save. Both tokens are required.</li>
  </ol>
}

type SlackIds = {team_id:string; user_id:string}

export function useSlackLookup(form:FormInstance) {
  const active=useRef<AbortController>()
  const beforeLookup=useRef<Partial<SlackIds>>()
  const [loading,setLoading]=useState(false)
  const [error,setError]=useState('')
  useEffect(()=>()=>active.current?.abort(),[])

  function cancel() {
    active.current?.abort()
    active.current=undefined
    setLoading(false)
    setError('')
  }

  function onChange(changed:Partial<SlackIds> & {secret?:string}) {
    if ('secret' in changed || 'team_id' in changed || 'user_id' in changed) cancel()
    const previous=beforeLookup.current
    if (!previous) return
    if ('team_id' in changed) delete previous.team_id
    if ('user_id' in changed) delete previous.user_id
    if ('secret' in changed) {
      form.setFieldsValue(previous)
      beforeLookup.current=undefined
    }
  }

  async function fetchIds() {
    cancel()
    const token=form.getFieldValue('secret')?.trim()
    if (!token || !/^xoxb-[!-~]+$/.test(token)) {
      setError('Paste a Bot User OAuth Token beginning with xoxb- to fetch IDs.')
      return
    }
    const controller=new AbortController()
    active.current=controller
    setLoading(true)
    try {
      const {team_id,user_id}=await api<SlackIds>('settings/slack/verify','POST',{token},controller.signal)
      if (controller.signal.aborted || form.getFieldValue('secret')?.trim()!==token) return
      if (typeof team_id!=='string' || !team_id.trim() || typeof user_id!=='string' || !user_id.trim()) throw new Error()
      beforeLookup.current={
        team_id:form.getFieldValue('team_id'),
        user_id:form.getFieldValue('user_id'),
        ...beforeLookup.current,
      }
      form.setFieldsValue({team_id:team_id.trim(),user_id:user_id.trim()})
    } catch {
      if (!controller.signal.aborted) setError('Could not fetch Slack IDs. Check the bot token and app installation, or enter both IDs manually.')
    } finally {
      if (active.current===controller) {
        active.current=undefined
        setLoading(false)
      }
    }
  }
  return {fetchIds,loading,error,cancel,onChange}
}
