from . import Call, Scope, register


@register(scope=Scope.PRIVATE)
def connect_platform(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def mining_status(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def enqueue_mining(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def alfred_routes(call: Call):
    return call.forward()


@register(scope=Scope.PRIVATE)
def alfred_call(call: Call):
    return call.forward()
