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
    uvicorn.run('jarvis.api:app', host='0.0.0.0', port=8000, access_log=False)
elif role == 'indexer':
    from .ingestion import index_loop
    index_loop()
elif role == 'onboarding':
    from .onboarding import monitor
    monitor()
else:
    from .graph import scrape_loop
    scrape_loop()
