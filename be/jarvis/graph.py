"""Lifecycle and cadence for the existing scraper process."""
import time

import httpx

from . import intervals
from .core import cfg, db, events, tracer
from .imports import elastic_tls
from .skills.graph_inbox.scripts.delivery import deliver
from .skills.graph_inbox.scripts.sync import sync


def scrape_loop():
    elastic_tls()
    with httpx.Client(timeout=25, trust_env=False, follow_redirects=False) as client:
        next_delivery = 0
        while True:
            try:
                query = {'org': cfg.org_id, 'service': {'$in': [True, False]}, **intervals.due('graph')}
                for item in db.scrapers.find(query, {'_id': 1}).sort('due', 1):
                    try:
                        with tracer.start_as_current_span('scrape', record_exception=False,
                                                          set_status_on_exception=False):
                            sync(client, item['_id'])
                    except intervals.ContractError as exc:
                        print('Graph sync rejected', exc.detail, flush=True)
                    except Exception:
                        events.add(1, {'operation': 'scrape_error'})
            except intervals.ContractError as exc:
                print('Graph configuration rejected', exc.detail, flush=True)
            except Exception:
                events.add(1, {'operation': 'scrape_error'})
            if time.monotonic() >= next_delivery:
                next_delivery = time.monotonic() + 3
                pending = {'org': cfg.org_id, 'state': 'graph_queued'}
                try:
                    for key in db.onboarding_outbox.distinct('service', pending):
                        deliver(client, key)
                except intervals.ContractError as exc:
                    print('Graph delivery rejected', exc.detail, flush=True)
                except Exception:
                    events.add(1, {'operation': 'graph_delivery_error'})
            time.sleep(1)
