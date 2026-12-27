"""Microsoft Graph OAuth exchange and Inbox delta protocol."""
from urllib.parse import urlsplit

from .urls import http_url

FIRST = ('https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages/delta'
         '?$select=id,subject,bodyPreview,webLink,lastModifiedDateTime')


def refresh(client, tenant, client_id, client_secret, refresh_token):
    result = client.post('https://login.microsoftonline.com/' + tenant + '/oauth2/v2.0/token',
                         data={'grant_type': 'refresh_token', 'refresh_token': refresh_token,
                               'client_id': client_id, 'client_secret': client_secret})
    return result.raise_for_status().json()


def delta_url(link):
    target = urlsplit(link)
    if target.scheme != 'https' or target.netloc != 'graph.microsoft.com':
        raise ValueError('Unexpected Graph host')
    return http_url(link)


def delta(client, link, token):
    response = client.get(delta_url(link), headers={
        'Authorization': 'Bearer ' + token,
        'Prefer': 'odata.maxpagesize=20, IdType="ImmutableId"'})
    return response.raise_for_status().json()
