import io
import json
import tempfile
import threading
import time
import unittest
from email.utils import formatdate
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError, URLError

from dispatcher.store import TaskStore
from dispatcher.workers import deepseek_worker as worker


class DeepSeekRetryTests(unittest.TestCase):
    def setUp(self):
        self.cancel = threading.Event()

    def http_error(self, status, headers=None):
        return HTTPError(worker.DEFAULT_BASE_URL, status, 'failure', headers, io.BytesIO(b'error body'))

    def run_worker(self, responses, *, timeout_seconds=None):
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.dict('os.environ', {'DEEPSEEK_API_KEY': 'synthetic'}),
            mock.patch.object(worker.urllib.request, 'urlopen', side_effect=responses) as urlopen,
        ):
            root = Path(tmp)
            result = worker.run_deepseek_task(
                'test', root, TaskStore(root / 'store'), self.cancel, sandbox_mode='read-only',
                timeout_seconds=timeout_seconds,
            )
            return result, urlopen

    def test_rate_limit_respects_retry_after_then_accounts_success(self):
        reply = io.BytesIO(json.dumps({
            'choices': [{'message': {'content': 'done'}}],
            'usage': {'prompt_tokens': 8, 'completion_tokens': 2, 'total_tokens': 10},
        }).encode())
        with (
            mock.patch.dict('os.environ', {'DEEPSEEK_FORMAT_GATE': '0'}),
            mock.patch.object(self.cancel, 'wait', return_value=False) as wait,
        ):
            result, urlopen = self.run_worker([self.http_error(429, {'Retry-After': '2'}), reply])
        self.assertTrue(result.ok)
        self.assertEqual(result.output, 'done')
        self.assertEqual(result.usage['total_tokens'], 10)
        self.assertEqual(result.usage['steps'], 1)
        self.assertEqual(urlopen.call_count, 2)
        wait.assert_called_once_with(2.0)

    def test_server_error_exhausts_two_retries(self):
        with mock.patch.object(self.cancel, 'wait', return_value=False) as wait:
            result, urlopen = self.run_worker([self.http_error(503) for _ in range(3)])
        self.assertFalse(result.ok)
        self.assertIn('HTTP 503: error body', result.error)
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual(wait.call_args_list, [mock.call(0.5), mock.call(1.0)])

    def test_cancel_interrupts_retry_wait(self):
        def cancel_during_wait(_delay):
            self.cancel.set()
            return True

        with mock.patch.object(self.cancel, 'wait', side_effect=cancel_during_wait) as wait:
            result, urlopen = self.run_worker([self.http_error(429)])
        self.assertFalse(result.ok)
        self.assertIn('cancelled', result.error)
        self.assertEqual(urlopen.call_count, 1)
        wait.assert_called_once()

    def test_retry_after_http_date_outside_deadline_skips_retry(self):
        retry_at = formatdate(time.time() + 5, usegmt=True)
        with mock.patch.object(self.cancel, 'wait') as wait:
            result, urlopen = self.run_worker(
                [self.http_error(429, {'Retry-After': retry_at})], timeout_seconds=1,
            )
        self.assertIn('remaining task time', result.error)
        self.assertEqual(urlopen.call_count, 1)
        self.assertLessEqual(urlopen.call_args.kwargs['timeout'], 1)
        wait.assert_not_called()

    def test_retry_after_over_30_seconds_skips_retry(self):
        with mock.patch.object(self.cancel, 'wait') as wait:
            result, urlopen = self.run_worker([self.http_error(429, {'Retry-After': '31'})])
        self.assertIn('HTTP 429', result.error)
        urlopen.assert_called_once()
        wait.assert_not_called()

    def test_invalid_retry_after_uses_default_backoff(self):
        with mock.patch.object(self.cancel, 'wait', return_value=False) as wait:
            result, urlopen = self.run_worker([
                self.http_error(429, {'Retry-After': 'not a date'}), self.http_error(401),
            ])
        self.assertIn('HTTP 401', result.error)
        self.assertEqual(urlopen.call_count, 2)
        wait.assert_called_once_with(0.5)

    def test_cancel_before_loop_prevents_request_and_backoff(self):
        self.cancel.set()
        with (
            mock.patch.object(self.cancel, 'wait') as wait,
            mock.patch.object(worker.urllib.request, 'urlopen') as urlopen,
            self.assertRaisesRegex(RuntimeError, 'cancelled'),
        ):
            worker._chat_completion(worker.DEFAULT_BASE_URL, 'synthetic', {}, cancel_event=self.cancel)
        urlopen.assert_not_called()
        wait.assert_not_called()

    def test_server_error_then_timeout_consumes_shared_retry_budget(self):
        with mock.patch.object(self.cancel, 'wait', return_value=False) as wait:
            result, urlopen = self.run_worker([
                self.http_error(503), TimeoutError(), self.http_error(503),
            ])
        self.assertIn('HTTP 503', result.error)
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual(wait.call_args_list, [mock.call(0.5), mock.call(1.0)])
        self.assertEqual(result.usage['steps'], 0)

    def test_timeout_allows_only_one_replay(self):
        with mock.patch.object(self.cancel, 'wait', return_value=False):
            result, urlopen = self.run_worker([TimeoutError(), TimeoutError()])
        self.assertIn('request timed out', result.error)
        self.assertEqual(urlopen.call_count, 2)

    def test_connection_error_retries_but_client_error_does_not(self):
        with mock.patch.object(self.cancel, 'wait', return_value=False) as wait:
            result, urlopen = self.run_worker([URLError(ConnectionResetError()), self.http_error(401)])
        self.assertIn('HTTP 401: error body', result.error)
        self.assertEqual(urlopen.call_count, 2)
        wait.assert_called_once_with(0.5)
