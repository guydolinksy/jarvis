"""Desktop and browser wire formats. Authentication belongs to the host."""
import re
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints
from starlette.requests import HTTPConnection

TOKEN = r'[A-Za-z0-9_-]{43}'


DeviceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128,
                                              pattern=r'^[^\x00-\x1f\x7f]+$')]


class Pair(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: DeviceName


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


class IssueCode(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Renewal(BaseModel):
    model_config = ConfigDict(extra='forbid')
    credential: str = Field(pattern=f'^{TOKEN}$', repr=False)


class Redemption(Renewal):
    name: DeviceName = Field(repr=False)
    code: str = Field(repr=False)
