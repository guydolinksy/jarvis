"""Device HTTP operations. Callers supply a credential for one destination."""
import httpx
from pydantic import BaseModel, Field


class Issued(BaseModel):
    state: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$', repr=False)
    credential: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$', repr=False)
    expires_in: int


async def pair(origin, name):
    async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
        response = await client.post(origin + '/api/alfred/pair', json={'name': name})
        response.raise_for_status()
        return Issued.model_validate_json(response.content)


async def status(origin, token):
    async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
        return await client.get(origin + '/api/alfred/status',
                                headers={'Authorization': 'Bearer ' + token})


async def redeem(origin, name, code, candidate):
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=15) as client:
        return await client.post(origin + '/api/alfred/redeem',
                                 json=dict(name=name, code=code, credential=candidate))


async def renew(origin, token, candidate):
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=15) as client:
        return await client.post(origin + '/api/alfred/renew', json=dict(credential=candidate),
                                 headers={'Authorization': 'Bearer ' + token})


async def post_batch(origin, token, transcript, bodies):
    endpoint = 'transcript' if transcript else 'ingest'
    async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
        return await client.post(origin + '/api/alfred/' + endpoint,
                                 headers={'Authorization': 'Bearer ' + token}, json=bodies)
