"""Lifecycle and cadence for the existing scraper process."""
import time

import httpx

from .core import cfg, events, tracer
from .imports import elastic_tls
from .skills.graph_inbox.scripts.sync import sync


def scrape_loop():
    elastic_tls()
    with httpx.Client(timeout=25) as client:
        while True:
            for source in cfg.graph_sources:
                try:
                    with tracer.start_as_current_span('scrape', record_exception=False,
                                                      set_status_on_exception=False):
                        sync(client, source)
                except Exception:
                    events.add(1, {'operation': 'scrape_error'})
                    print('Graph sync deferred', flush=True)
            time.sleep(3)
