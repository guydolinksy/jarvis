import { useEffect, useState } from 'react'
import { Alert, Button, Card, Flex, Spin, Typography } from 'antd'
import { api, platforms, RequestError, useAction } from './api'
import { clearOnboardingAction } from './onboardingActionState'
import { SkillText } from './SkillText'

type Offer={name:string;platform:'teams'|'jabber'|'email';message:string}
const unavailable='This link is invalid, expired, already used or intended for another account.'
const path='onboarding/actions/'

function failure(error:unknown,fallback:string) {
  return error instanceof RequestError && [400,403,404,409,410,422].includes(error.status) ? unavailable : fallback
}

export function OnboardingAction({siteName,token,email,close}:{siteName:string;token:string;email:string;close:(skill?:string)=>void}) {
  const [offer,setOffer]=useState<Offer>()
  const [confirmed,setConfirmed]=useState(false)
  const [error,setError]=useState(token?'':unavailable)
  const {busy,run}=useAction()
  useEffect(()=>{
    if (!token) return
    const controller=new AbortController()
    const {signal}=controller
    api<Offer>(path+'preview','POST',{token},signal).then(result=>{
      if (signal.aborted) return
      if (!result.name || !['teams','jabber','email'].includes(result.platform)) throw new Error()
      setOffer(result)
    }).catch(reason=>{
      if (signal.aborted || (reason instanceof RequestError && reason.status===401)) return
      clearOnboardingAction()
      setError(failure(reason,'Could not check this invitation. Reopen the original link to try again.'))
    })
    return ()=>controller.abort()
  },[token])

  function confirm() {
    if (!offer || busy || confirmed || error) return
    run(async signal=>{
      try {
        const result=await api<Offer>(path+'confirm','POST',{token},signal)
        clearOnboardingAction()
        if (signal.aborted) return
        if (result.name!==offer.name || result.platform!==offer.platform) throw new Error()
        setOffer(result)
        setConfirmed(true)
      } catch (reason) {
        // A renewed session can only preview again. Never retry confirmation automatically.
        if (reason instanceof RequestError && reason.status===401) return
        clearOnboardingAction()
        if (!signal.aborted) setError(failure(reason,offer.platform==='email'?'Could not verify the result. Check your invitation email thread before trying again.':
          'Could not verify the result. Check your private chat or Resources before trying again.'))
      }
    })
  }

  const isEmail=offer?.platform==='email'
  return <main style={{maxWidth:560,margin:'8vh auto',padding:16,overflowWrap:'anywhere'}}>
    <Card>
      <Flex vertical gap={16}>
        <Typography.Text type="secondary">Signed in as <bdi>{email}</bdi></Typography.Text>
        {error ? <Alert showIcon type="warning" message={error}/> : !offer ? <Spin/> : <>
          <Typography.Title level={2} style={{margin:0}}><bdi>{offer.name}</bdi></Typography.Title>
          {confirmed ? <>
            <Alert showIcon type="success" message={isEmail?'Request submitted to LibreChat. Look for the answer in your invitation email thread.':'Reply submitted to '+platforms[offer.platform]}/>
            {isEmail ? <>
              <div style={{whiteSpace:'pre-wrap'}}><SkillText text={offer.message}/></div>
              <Button type="primary" onClick={()=>close(offer.name)}>Find skill in Resources</Button>
            </> : <span>Continue in your private chat with <bdi>{siteName}</bdi>.</span>}
          </> : <>
            <span>Send <bdi>Onboard skill {offer.name}</bdi> to {isEmail?'LibreChat and receive the answer by email':
              <>your private chat with <bdi>{siteName}</bdi> on {platforms[offer.platform]}</>}?</span>
            <span>Onboarding installs highlighted skills before the welcome. This reply only starts the setup conversation.</span>
            <Typography.Text type="secondary">You can use this link once within 24 hours of the invitation.</Typography.Text>
            <Button type="primary" loading={busy} onClick={confirm}>Send private reply</Button>
          </>}
        </>}
        <Button disabled={busy} onClick={()=>close()}>{confirmed || error?'Open workspace':'Cancel'}</Button>
      </Flex>
    </Card>
  </main>
}
