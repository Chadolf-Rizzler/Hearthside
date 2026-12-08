"""Real temporary memory/meter with fake app: no provider or live operations."""
import unittest
from unittest.mock import Mock

from tests import test_runtime


class StatusObserverTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_runtime.BridgeTests()
        self.fixture.setUp()
        self.fixture.install()
        self.ctx = self.fixture.ctx
        self.memory = self.ctx.memory
        self.status = self.ctx.app.view_functions['/api/status']

    def tearDown(self):
        self.fixture.tearDown()

    def test_busy_status_uses_labelled_cache_without_touching_journals(self):
        first = self.status()
        self.assertFalse(first['memory']['status_busy'])
        at = first['memory']['status_snapshot_at']
        original = self.memory.status
        self.memory.status = Mock(side_effect=AssertionError('Unsafe journal scan'))
        for name in ('_query_lock', '_worker_lock'):
            lock = getattr(self.memory, name)
            lock.acquire()
            try:
                busy = self.status()
                self.assertTrue(busy['memory']['status_busy'])
                self.assertTrue(busy['memory']['status_stale'])
                self.assertEqual(busy['memory']['status_snapshot_at'], at)
                self.assertEqual(busy['usage']['active_requests'], first['usage']['active_requests'])
            finally:
                lock.release()
        self.memory._active_retrievals = 1
        self.assertTrue(self.status()['memory']['status_busy'])
        self.memory._active_retrievals = 0
        self.memory.status.assert_not_called()
        self.memory.status = original
        self.assertFalse(self.status()['memory']['status_busy'])
        self.assertEqual(self.fixture.http.calls, [])

    def test_first_status_while_busy_has_no_invented_memory_counts(self):
        self.memory._query_lock.acquire()
        try:
            result = self.status()
        finally:
            self.memory._query_lock.release()
        self.assertTrue(result['memory']['status_busy'])
        self.assertFalse(result['memory']['status_stale'])
        self.assertIsNone(result['memory']['status_snapshot_at'])
        self.assertNotIn('events', result['memory'])
        self.assertIn('usage', result)


if __name__ == '__main__':
    unittest.main()
