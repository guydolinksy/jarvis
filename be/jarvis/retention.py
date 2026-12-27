"""Order committed imports against review cutoffs and retire source payloads."""
from datetime import timezone

from pymongo import ReturnDocument

from .core import cfg, db


def iso(stamp):
    return stamp.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def tick(session=None):
    # An import ticks after reserving its ES generation. Calendar writes tick
    # in their transaction. A review freezes the same clock before refresh.
    row = db.analytics.find_one_and_update(
        {'_id': cfg.org_id},
        [{'$set': {'record_clock': {'$max': ['$$NOW', {'$add': ['$record_clock', 1]}]}}}],
        upsert=True, session=session, return_document=ReturnDocument.AFTER)
    return row['record_clock']
