"""Read LibreChat acknowledgements without logging response content."""
import json
import re
from time import monotonic

import httpx


class TurnFailed(Exception):
    """Only fixed reason codes and protocol metadata may reach diagnostics."""


FAILURES = {'error', 'failed', 'failure', 'cancelled', 'canceled', 'aborted', 'interrupted',
            'timeout', 'timed_out', 'response.failed', 'on_chain_error', 'on_chat_model_error'}


def apparent_error(message):
    # Text alone can be an ordinary answer about errors. Flag it for review
    # without treating arbitrary model output as a protocol failure.
    content = message.get('content')
    texts = [message.get('text')]
    if isinstance(content, list):
        texts.extend(part.get('text') for part in content if isinstance(part, dict))
    return any(isinstance(text, str) and re.match(
        r'^\s*(?:error[: ]|something went wrong|an error occurred|request failed|connection (?:lost|reset|timed out))',
        text, re.IGNORECASE) for text in texts)


def failed(message):
    if not isinstance(message, dict):
        return False
    if (message.get('error') or message.get('errors') or message.get('cancelled')
            or message.get('canceled') or message.get('aborted') or message.get('success') is False):
        return True
    if any(isinstance(value, str) and value.lower() in FAILURES
           for value in (message.get(k) for k in ('type', 'event', 'status', 'finish_reason'))):
        return True
    content = message.get('content')
    if isinstance(content, list) and any(failed(part) for part in content):
        return True
    return any(failed(message.get(k)) for k in ('responseMessage', 'response', 'data'))


def decode(data):
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise TurnFailed('invalid_response') from None


def check_response(response, deadline):
    if not response.is_success:
        raise TurnFailed('http', response.status_code)
    if 'text/event-stream' not in response.headers.get('content-type', '').lower():
        body = bytearray()
        for chunk in response.iter_bytes():
            if monotonic() >= deadline:
                raise TurnFailed('response_timeout')
            body.extend(chunk)
        # LibreChat middleware can emit SSE errors without a content type.
        if body.lstrip().startswith(b'event: error'):
            for line in body.splitlines():
                if line.startswith(b'data:'):
                    try:
                        error = json.loads(line[5:])
                    except (ValueError, RecursionError):
                        break
                    if error == {'message': 'Illegal request'}:
                        raise TurnFailed('user_agent_rejected')
                    break
            raise TurnFailed('admission_error')
        message = decode(body)
        if not isinstance(message, dict) or failed(message):
            raise TurnFailed('application_error')
        # The native resumable endpoint returns JSON before generation ends.
        if not (message.get('streamId') or message.get('final') or message.get('responseMessage')):
            raise TurnFailed('missing_acknowledgement')
        return message

    data = []
    for line in response.iter_lines():
        if monotonic() >= deadline:
            raise TurnFailed('stream_timeout')
        if line:
            field, _, value = line.partition(':')
            if field == 'event' and value.strip().lower() in FAILURES:
                raise TurnFailed('stream_error')
            if field == 'data':
                data.append(value.lstrip())
            continue
        if not data:
            continue
        frame = '\n'.join(data)
        data.clear()
        if frame.strip() == '[DONE]':
            return
        message = decode(frame)
        if failed(message):
            raise TurnFailed('stream_error')
        if isinstance(message, dict) and message.get('final') is True:
            return message
    raise TurnFailed('stream_disconnected')


def submit(url, body, headers):
    # Follow the native trigger host's browser-compatible UA convention.
    # Identify this service explicitly. Authentication uses the owner JWT.
    headers = {**headers, 'User-Agent': (
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
        '(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36 Jarvis-Inbound/1')}
    deadline = monotonic() + 120
    try:
        with httpx.stream('POST', url, json=body, headers=headers, timeout=120,
                          trust_env=False, follow_redirects=False) as response:
            ack = check_response(response, deadline) or {}
            reply = ack.get('responseMessage')
            if not isinstance(reply, dict):
                reply = {}
            cid = ack.get('conversationId') or reply.get('conversationId')
            response_id = ack.get('responseMessageId') or reply.get('messageId')
            if cid != body['conversationId'] or response_id != body['responseMessageId']:
                raise TurnFailed('missing_acknowledgement')
    except httpx.TimeoutException as exc:
        raise TurnFailed('transport_timeout', type(exc).__name__) from None
    except (httpx.HTTPError, httpx.StreamError, OSError) as exc:
        raise TurnFailed('transport_error', type(exc).__name__) from None


def assistant_text(reply):
    """Relay only visible answer text, never tool calls, reasoning or metadata."""
    content = reply.get('content')
    if isinstance(content, list) and content:
        return ''.join(part['text'] for part in content
                       if isinstance(part, dict) and part.get('type') == 'text'
                       and isinstance(part.get('text'), str)).strip()
    text = reply.get('text')
    return text.strip() if isinstance(text, str) else ''


def error_category(reply):
    """LibreChat stores provider errors as JSON strings inside error parts."""
    content = reply.get('content')
    for part in content if isinstance(content, list) else []:
        if not isinstance(part, dict) or part.get('type') != 'error':
            continue
        error = part.get('error')
        if isinstance(error, str):
            try:
                error = json.loads(error)
            except (ValueError, RecursionError):
                continue
        if isinstance(error, dict) and (error.get('type') == 'model_rate_limit'
                or error.get('status') in (429, '429')):
            if 'no credits remaining' in str(error.get('info', '')).casefold():
                return 'credits_exhausted'
            return 'rate_limited'
    return 'persisted_error'


def safe_error(detail):
    if detail == 'credits_exhausted':
        return 'The model provider has no credits remaining (HTTP 429). Please contact your administrator.'
    if detail in ('rate_limited', 429):
        return 'The model provider reached a usage limit (HTTP 429). Please try again later.'
    return 'The assistant could not generate a reply. Please try again later.'
