import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('history', Path(__file__).with_name('uptime-history.py'))
history = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history)


def job(result, hour, marker='skipped'):
    steps = [dict(name='Probe availability', conclusion=result,
                  completed_at=f'2026-11-11T{hour:02d}:00:00Z')]
    if marker is not None:
        steps.append(dict(name='Outage notification sent', conclusion=marker,
                          completed_at=f'2026-11-11T{hour:02d}:00:01Z'))
    return dict(steps=steps)


class HistoryTest(unittest.TestCase):
    def test_streak_stops_at_recovery_and_remembers_last_delivery(self):
        result = history.summarize([
            job('failure', 15), job('failure', 14, 'success'),
            job('failure', 13, 'success'), job('success', 12),
            job('failure', 11, 'success'),
        ])
        self.assertEqual(result, ('failed', history.epoch('2026-11-11T13:00:00Z'),
                                  history.epoch('2026-11-11T14:00:01Z')))

    def test_initial_success_and_unknown(self):
        self.assertEqual(history.summarize([]), ('unknown', 0, 0))
        self.assertEqual(history.summarize([job('success', 15), job('failure', 14)]),
                         ('ok', 0, 0))

    def test_legacy_alert_and_unexecuted_probe(self):
        self.assertEqual(history.summarize([job('skipped', 15), job('failure', 14, None)]),
                         ('failed', history.epoch('2026-11-11T14:00:00Z'),
                          history.epoch('2026-11-11T14:00:00Z')))

    def test_failed_or_skipped_delivery_does_not_reset_reminder(self):
        state, started, last = history.summarize([
            job('failure', 15, 'failure'), job('failure', 14, 'skipped'),
            job('failure', 13, 'success')])
        self.assertEqual(state, 'failed')
        self.assertEqual(started, history.epoch('2026-11-11T13:00:00Z'))
        self.assertEqual(last, history.epoch('2026-11-11T13:00:01Z'))
