from . import Call, Scope, register


@register(scope=Scope.PRIVATE)
def restrictions_initialize(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def agent_create(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def schedule_list(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def schedule_upsert(call: Call):
    return call.forward()
