"""Every model-facing call goes through this registry, including programmatic calls."""
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from functools import partial

from fastapi import HTTPException


class Scope(Enum):
    PUBLIC = 'public'
    PRIVATE = 'private'


@dataclass(frozen=True)
class Call:
    arguments: dict
    forward: Callable
    resolve_turn: Callable

    def require_private(self):
        if not self.resolve_turn().private:
            raise HTTPException(403, 'This tool requires a verified private turn.')


@dataclass(frozen=True)
class Tool:
    scope: Scope
    handler: Callable
    conditional: bool


_registry: dict[str, Tool] = {}


def register(*, scope: Scope, conditional=False):
    def decorate(handler):
        name = handler.__name__
        if name in _registry:
            raise ValueError(f'Duplicate MCP tool registration: {name}')
        _registry[name] = Tool(Scope(scope), handler, conditional)
        return handler

    return decorate


def catalog(entries):
    names = {entry.get('name') for entry in entries
             if isinstance(entry, dict) and isinstance(entry.get('name'), str)}
    required = {name for name, tool in _registry.items() if not tool.conditional}
    if len(names) != len(entries) or not required <= names <= _registry.keys():
        raise HTTPException(502, 'Backend tool catalog does not match the MCP registry.')
    return entries


def dispatch(name, arguments, forward, resolve_turn):
    tool = _registry.get(name)
    if tool is None:
        raise HTTPException(422, 'Unknown tool')
    call = Call(arguments, partial(forward, name=name, arguments=arguments), resolve_turn)
    if tool.scope is Scope.PRIVATE:
        call.require_private()
    return tool.handler(call)


from . import calendar, connections, management, messaging, records  # noqa: E402,F401
