"""Desktop and browser wire formats. Authentication belongs to the host."""
import re

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from starlette.requests import HTTPConnection

TOKEN = r'[A-Za-z0-9_-]{43}'


class Pair(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=128, pattern=r'^[^\x00-\x1f\x7f]+$')


class Confirmation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    state: str = Field(pattern=f'^{TOKEN}$', repr=False)


class Artifact(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    metadata: dict[str, JsonValue]
    data: JsonValue


def bearer(request: HTTPConnection):
    headers = request.headers.getlist('authorization')
    match = re.fullmatch(r'(?i:Bearer) (' + TOKEN + ')', headers[0]) if len(headers) == 1 else None
    if not match:
        raise HTTPException(403, 'Permission denied')
    return match[1]
