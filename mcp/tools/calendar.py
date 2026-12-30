from . import Call, Scope, register


@register(scope=Scope.PUBLIC)
def calendar_list(call: Call):
    return call.forward()


@register(scope=Scope.PUBLIC)
def calendar_events(call: Call):
    return call.forward()


@register(scope=Scope.PUBLIC)
def calendar_get(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def calendar_create(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def calendar_update(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def calendar_move(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def calendar_respond(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def calendar_cancel(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def calendar_delete(call: Call):
    return call.forward()
