"""Standalone, database-idempotent hearing reminder worker."""
import logging
import signal
import threading

from app import dispatch_hearing_reminders


logging.basicConfig(level=logging.INFO)
_stop_event = threading.Event()


def _handle_shutdown(signum, frame):
    logging.info('Received signal %s; shutting down hearing reminder worker cleanly.', signum)
    _stop_event.set()


def run_worker(poll_interval=300):
    signal.signal(signal.SIGTERM, _handle_shutdown)
    signal.signal(signal.SIGINT, _handle_shutdown)
    while not _stop_event.is_set():
        try:
            count = dispatch_hearing_reminders()
            if count:
                logging.info('Hearing reminders dispatched: %s', count)
        except Exception:
            logging.exception('Hearing reminder dispatch failed')
        _stop_event.wait(poll_interval)


if __name__ == '__main__':
    run_worker()
