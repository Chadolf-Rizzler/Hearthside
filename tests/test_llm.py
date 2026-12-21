"""New attempts in conversation/llm.py: only for passing failures, within the role's whole timeout,
and never once part of a streamed reply was given out."""

import asyncio
import time
import unittest
from unittest import mock

import httpx

from conversation import llm
from conversation.llm import LLMError, Role, embed, stream_chat

ROLE = dict(url="http://model.test/v1", model="m", key="secret")
DELTA = b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n'
VECTORS = {"data": [{"index": 0, "embedding": [1.0, 2.0]}]}


def client(*replies):
    """Answers each request with the next reply (a Response, or an exception to raise)."""
    calls = []

    def handle(request):
        calls.append(request)
        reply = replies[min(len(calls), len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    return httpx.AsyncClient(transport=httpx.MockTransport(handle)), calls


async def chat(http, role):
    return "".join([t async for t in stream_chat(http, role, [{"role": "user", "content": "x"}])])


class Retries(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = mock.patch.object(llm, "_delay", return_value=0.0)  # no real waits, unless a test says so
        self.patcher, self.delay = patcher, patcher.start()
        self.addCleanup(patcher.stop)

    async def test_503_then_success(self):
        http, calls = client(httpx.Response(503), httpx.Response(200, content=DELTA))
        self.assertEqual(await chat(http, Role(**ROLE)), "hi")
        self.assertEqual(len(calls), 2)
        http, calls = client(httpx.Response(503), httpx.Response(200, json=VECTORS))
        self.assertEqual(await embed(http, Role(**ROLE), ["a"]), [[1.0, 2.0]])
        self.assertEqual(len(calls), 2)

    async def test_network_cut_then_success(self):
        http, calls = client(httpx.ConnectError("down"), httpx.Response(200, json=VECTORS))
        self.assertEqual(await embed(http, Role(**ROLE), ["a"]), [[1.0, 2.0]])
        self.assertEqual(len(calls), 2)

    async def test_lasting_failures_not_retried(self):
        for status, code in ((400, "http"), (401, "auth"), (403, "auth"), (404, "http")):
            http, calls = client(httpx.Response(status), httpx.Response(200, content=DELTA))
            with self.assertRaises(LLMError) as e:
                await chat(http, Role(**ROLE))
            self.assertEqual((e.exception.code, len(calls)), (code, 1))
        http, calls = client(httpx.Response(200, json={"data": "nonsense"}))
        with self.assertRaises(LLMError) as e:
            await embed(http, Role(**ROLE), ["a"])
        self.assertEqual((e.exception.code, len(calls)), ("bad_reply", 1))

    async def test_retries_counted(self):
        http, calls = client(httpx.Response(502))
        with self.assertRaises(LLMError):
            await chat(http, Role(**ROLE, retries=3))
        self.assertEqual(len(calls), 4)
        http, calls = client(httpx.Response(502))
        with self.assertRaises(LLMError):
            await chat(http, Role(**ROLE, retries=0))
        self.assertEqual(len(calls), 1)

    async def test_retry_after(self):
        self.patcher.stop()
        http, calls = client(httpx.Response(429, headers={"Retry-After": "1"}), httpx.Response(200, content=DELTA))
        start = time.monotonic()
        self.assertEqual(await chat(http, Role(**ROLE)), "hi")
        self.assertGreaterEqual(time.monotonic() - start, 0.95)
        self.assertEqual(len(calls), 2)

    async def test_no_retry_after_first_delta(self):
        def cut():
            yield b'data: {"choices":[{"delta":{"content":"hel"}}]}\n\n'
            raise httpx.ReadError("cut")

        class Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                for part in cut():
                    yield part

        http, calls = client(httpx.Response(200, stream=Body()), httpx.Response(200, content=DELTA))
        got = []
        with self.assertRaises(LLMError) as e:
            async for t in stream_chat(http, Role(**ROLE), []):
                got.append(t)
        self.assertEqual((got, e.exception.code, len(calls)), (["hel"], "unreachable", 1))

    async def test_whole_timeout_kept(self):
        self.delay.return_value = 5.0  # longer than the role's whole timeout: given up at once
        http, calls = client(httpx.Response(503), httpx.Response(200, content=DELTA))
        start = time.monotonic()
        with self.assertRaises(LLMError):
            await chat(http, Role(**ROLE, timeout=0.5))
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertEqual(len(calls), 1)

        self.delay.return_value = 0.2  # each wait fits, but not all of them: the timeout ends the call

        async def slow(request):
            await asyncio.sleep(0.1)
            return httpx.Response(503)

        http = httpx.AsyncClient(transport=httpx.MockTransport(slow))
        start = time.monotonic()
        with self.assertRaises(LLMError) as e:
            await chat(http, Role(**ROLE, timeout=0.5, retries=5))
        self.assertLess(time.monotonic() - start, 0.6)

    async def test_log_has_no_key(self):
        http, _ = client(httpx.Response(503), httpx.Response(200, content=DELTA))
        with self.assertLogs(llm.log, "WARNING") as logs:
            await chat(http, Role(**ROLE))
        self.assertEqual(len(logs.output), 1)
        self.assertIn("503", logs.output[0])
        self.assertIn("attempt 2", logs.output[0])
        self.assertNotIn("secret", logs.output[0])

    def test_retry_after_parsed(self):
        self.patcher.stop()
        err = lambda h: httpx.HTTPStatusError("", request=None, response=httpx.Response(503, headers=h))
        self.assertEqual(llm._delay(1, err({"Retry-After": "7"})), 7.0)
        self.assertEqual(llm._delay(1, err({"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"})), 0.0)  # past
        self.assertLessEqual(llm._delay(3, err({"Retry-After": "soon"})), 2.0 * 1.2)


if __name__ == "__main__":
    unittest.main()
