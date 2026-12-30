from fastapi import HTTPException

from . import Call, Scope, register


@register(scope=Scope.PUBLIC)
def send_message(call: Call):
    if call.arguments.keys() - {'connector', 'channel', 'text', 'as', 'at', 'context'}:
        raise HTTPException(422, 'Unexpected send_message argument.')
    turn = call.resolve_turn(include_owner_text=True)
    return call.forward(private_turn=turn.private, owner_text=turn.owner_text,
                        primary_turn=turn.primary, origin_conversation=turn.origin_conversation,
                        origin_message=turn.origin_message)


@register(scope=Scope.PUBLIC)
def contact_user(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE, conditional=True)
def send_email_message(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE, conditional=True)
def send_jabber_message(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE, conditional=True)
def send_teams_message(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE, conditional=True)
def send_telegram_message(call: Call):
    return call.forward()
