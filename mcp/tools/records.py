from . import Call, Scope, register


@register(scope=Scope.PUBLIC)
def search_conversations(call: Call):
    return call.forward()


@register(scope=Scope.PUBLIC)
def artifact_get(call: Call):
    return call.forward()


@register(scope=Scope.PUBLIC)
def storage_list(call: Call):
    return call.forward()


@register(scope=Scope.PUBLIC)
def storage_read(call: Call):
    return call.forward()


@register(scope=Scope.PUBLIC)
def storage_write(call: Call):
    if call.arguments.get('path') != 'morning-brief/state.json':
        call.require_private()
    return call.forward()


@register(scope=Scope.PRIVATE)
def storage_delete(call: Call):
    return call.forward()
