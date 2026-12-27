import argparse
import logging

from .core import telemetry

parser = argparse.ArgumentParser()
parser.add_argument('role', choices=['api', 'indexer', 'scraper', 'onboarding'], nargs='?', default='api')
role = parser.parse_args().role
logging.getLogger('httpx').disabled = True
telemetry()
if role == 'api':
    import uvicorn
    import socket
    from contextlib import ExitStack
    from .api import LISTENERS, dispatch

    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.create_server(('0.0.0.0', port))) for port in LISTENERS]
        server = uvicorn.Server(uvicorn.Config(dispatch, access_log=False, lifespan='on'))
        server.run(sockets=sockets)
        if not server.started:
            raise SystemExit(1)
elif role == 'indexer':
    from .ingestion import index_loop
    index_loop()
elif role == 'onboarding':
    from .onboarding import monitor
    monitor()
else:
    from .graph import scrape_loop
    scrape_loop()
