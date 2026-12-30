"""Microsoft Graph delegated OAuth, profile, Inbox delta and sendMail protocol."""
from base64 import urlsafe_b64encode
from hashlib import sha256
from urllib.parse import urlencode, urlsplit

from .urls import http_url

API = 'https://graph.microsoft.com/v1.0/me'
FIRST = (API + '/mailFolders/inbox/messages/delta'
         '?$select=id,subject,body,bodyPreview,webLink,lastModifiedDateTime,from,receivedDateTime')


def endpoint(app):
    return 'https://login.microsoftonline.com/' + app['tenant'] + '/oauth2/v2.0/'


def scopes(send):
    return 'offline_access User.Read Mail.Read' + (' Mail.Send' if send else '')


def authorize(app, redirect, state, verifier, send):
    challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip('=')
    return endpoint(app) + 'authorize?' + urlencode(dict(
        client_id=app['client_id'], scope=scopes(send), redirect_uri=redirect,
        response_type='code', response_mode='query', prompt='select_account', state=state,
        code_challenge_method='S256', code_challenge=challenge))


def token(client, app, send, **grant):
    response = client.post(endpoint(app) + 'token', data=dict(
        client_id=app['client_id'], client_secret=app['client_secret'], scope=scopes(send), **grant))
    data = response.raise_for_status().json()
    required = {'user.read', 'mail.read'} | ({'mail.send'} if send else set())
    actual = {s.rsplit('/', 1)[-1].lower() for s in data.get('scope', '').split()}
    if not required <= actual or not data.get('access_token'):
        raise ValueError('Missing delegated permissions')
    return data


def profile(client, token):
    return client.get(API + '?$select=id,mail',
                      headers={'Authorization': 'Bearer ' + token}).raise_for_status().json()


def delta_url(link):
    target = urlsplit(link)
    if target.scheme != 'https' or target.netloc != 'graph.microsoft.com':
        raise ValueError('Unexpected Graph delta link')
    return http_url(link)


def delta(client, link, token):
    response = client.get(delta_url(link), headers={
        'Authorization': 'Bearer ' + token,
        'Prefer': 'odata.maxpagesize=20, IdType="ImmutableId", outlook.body-content-type="text"'})
    return response.raise_for_status().json()


def send_mail(client, token, recipient, text, *, subject):
    message = dict(subject=subject, body=dict(contentType='Text', content=text),
                   toRecipients=[dict(emailAddress=dict(address=recipient))])
    response = client.post(API + '/sendMail', headers={'Authorization': 'Bearer ' + token},
                           json={'message': message})
    if response.status_code != 202:
        raise ValueError('Unconfirmed send')


def recent(client, token, folder, field, since):
    url = API + '/mailFolders/' + folder + '/messages?' + urlencode({
        '$filter': field + ' ge ' + since, '$top': 100,
        '$select': 'id,from,sender,toRecipients,ccRecipients,bccRecipients,' + field})
    seen = set()
    while url:
        if url in seen:
            raise ValueError('Repeated Graph page')
        seen.add(url)
        page = delta(client, url, token)
        if not isinstance(page['value'], list) or '@odata.error' in page:
            raise ValueError('Incomplete Graph history')
        yield from page['value']
        if '@odata.nextLink' not in page:
            return
        url = delta_url(page['@odata.nextLink'])


def message(client, token, key):
    from urllib.parse import quote
    url = API + '/mailFolders/inbox/messages/' + quote(key, safe='') + (
        '?$select=id,from,sender,replyTo,toRecipients,ccRecipients,bccRecipients,subject,body,'
        'internetMessageId,internetMessageHeaders,receivedDateTime,isDraft')
    return delta(client, url, token)


def reply(client, token, key, recipient, text):
    from urllib.parse import quote
    message = dict(body=dict(contentType='Text', content=text),
                   toRecipients=[dict(emailAddress=dict(address=recipient))])
    response = client.post(API + '/messages/' + quote(key, safe='') + '/reply',
        headers={'Authorization': 'Bearer ' + token, 'Prefer': 'IdType="ImmutableId"'},
        json={'message': message})
    if response.status_code != 202:
        raise ValueError('Unconfirmed reply')
