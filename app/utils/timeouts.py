"""Run slow upstream lookups (Alpaca, Yahoo) off the request thread with a hard
time limit, and log where a stuck lookup is blocked so hangs can be diagnosed."""

import logging
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError

logger = logging.getLogger(__name__)

_POOL_PREFIX = 'lookup'
_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix=_POOL_PREFIX)


class LookupTimeout(Exception):
    pass


def _stack_of(ident):
    frame = sys._current_frames().get(ident)
    return ''.join(traceback.format_stack(frame)[-12:]) if frame else '(thread gone)'


def _busy_lookup_stacks(limit=3):
    stacks = []
    for t in threading.enumerate():
        if t.name.startswith(_POOL_PREFIX) and len(stacks) < limit:
            stacks.append(f"--- {t.name} ---\n{_stack_of(t.ident)}")
    return '\n'.join(stacks) or '(no lookup threads)'


def run_with_timeout(fn, timeout, label):
    """Return fn() or raise LookupTimeout after `timeout` seconds."""
    started = {}

    def wrapped():
        started['ident'] = threading.get_ident()
        return fn()

    future = _pool.submit(wrapped)
    try:
        return future.result(timeout=timeout)
    except FutureTimeoutError:
        future.cancel()
        if 'ident' in started:
            where = _stack_of(started['ident'])
        else:
            where = 'never started: every lookup thread is busy. Busy threads:\n' + _busy_lookup_stacks()
        logger.warning("[TIMEOUT] %s gave up after %ss. Stuck at:\n%s", label, timeout, where)
        raise LookupTimeout(label)
