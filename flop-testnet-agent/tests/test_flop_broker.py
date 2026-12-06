import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import flop_broker
import jobs


class FakeTransport:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def __call__(self, url, *, payload, key, timeout):
        self.calls.append({"url": url, "payload": payload, "key": key, "timeout": timeout})
        return self.response


class FakeStore:
    def __init__(self):
        self.events = []

    def record(self, room, kind, payload):
        self.events.append((room, kind, payload))


class FlopBrokerTests(unittest.TestCase):
    def setUp(self):
        self._old_key = os.environ.get("FLOP_BROKER_KEY")
        self.key = "dummy-key-for-tests"
        os.environ["FLOP_BROKER_KEY"] = self.key
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def tearDown(self):
        if self._old_key is None:
            os.environ.pop("FLOP_BROKER_KEY", None)
        else:
            os.environ["FLOP_BROKER_KEY"] = self._old_key

    def catalog(self):
        return {
            "data": [
                {"id": "qwen/qwen3-14b", "pricing": {"prompt": "0", "completion": "0"}},
                {"id": "qwen/qwen3-8b", "pricing": {"prompt": "0", "completion": "0"}},
            ]
        }

    def chat_response(self):
        return {
            "id": "req-1",
            "choices": [{"message": {"content": "FLOP TESTNET INFERENCE OK"}}],
            "usage": {"total_tokens": 12},
        }

    def test_key_not_set_refuses_without_request(self):
        os.environ.pop("FLOP_BROKER_KEY", None)
        transport = FakeTransport(flop_broker.BrokerResponse(200, b"{}", {}, 0.0))
        result_path = self.tmp / "should-not-exist.json"
        with self.assertRaises(flop_broker.KeyNotSet):
            flop_broker.chat(
                model="qwen/qwen3-8b",
                http_client=transport,
                result_path=result_path,
            )
        self.assertEqual(transport.calls, [])
        self.assertFalse(result_path.exists())

    def test_models_catalog_and_selection(self):
        catalog = self.catalog()
        with mock.patch.object(
            flop_broker,
            "_request",
            return_value=flop_broker.BrokerResponse(
                200,
                json.dumps(catalog).encode("utf-8"),
                {},
                0.0,
            ),
        ) as request:
            fetched = flop_broker.fetch_models()
            model_id, reason = flop_broker.select_model(fetched)
        self.assertEqual(model_id, "qwen/qwen3-8b")
        self.assertEqual(reason, "preferred_catalog_model")
        self.assertEqual(request.call_args.kwargs["key"], None)

    def test_chat_one_request_sanitizes_key(self):
        transport = FakeTransport(
            flop_broker.BrokerResponse(
                200,
                json.dumps(self.chat_response()).encode("utf-8"),
                {},
                0.1,
            )
        )
        result_path = self.tmp / "result.json"
        result = flop_broker.chat(
            model="qwen/qwen3-8b",
            prompt="test prompt",
            http_client=transport,
            result_path=result_path,
        )
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["text"], "FLOP TESTNET INFERENCE OK")
        self.assertEqual(result["request_id"], "req-1")
        self.assertEqual(result["usage"], {"total_tokens": 12})
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(transport.calls[0]["key"], self.key)
        self.assertEqual(transport.calls[0]["payload"]["model"], "qwen/qwen3-8b")
        self.assertEqual(transport.calls[0]["payload"]["messages"][0]["content"], "test prompt")
        serialized = json.dumps(result)
        self.assertNotIn(self.key, serialized)
        self.assertNotIn(self.key, result_path.read_text(encoding="utf-8"))

    def test_chat_http_401_one_attempt_no_retry(self):
        transport = FakeTransport(
            flop_broker.BrokerResponse(
                401,
                b'{"error":"unauthorized"}',
                {},
                0.1,
            )
        )
        result_path = self.tmp / "unauthorized.json"
        result = flop_broker.chat(
            model="qwen/qwen3-8b",
            http_client=transport,
            result_path=result_path,
        )
        self.assertEqual(result["status"], "HTTP_401")
        self.assertEqual(result["http_status"], 401)
        self.assertIsNone(result["text"])
        self.assertEqual(len(transport.calls), 1)
        self.assertNotIn(self.key, result_path.read_text(encoding="utf-8"))

    def test_chat_resolves_model_from_live_catalog(self):
        transport = FakeTransport(
            flop_broker.BrokerResponse(
                200,
                json.dumps(self.chat_response()).encode("utf-8"),
                {},
                0.1,
            )
        )
        result_path = self.tmp / "resolved.json"
        with mock.patch.object(
            flop_broker,
            "_request",
            return_value=flop_broker.BrokerResponse(
                200,
                json.dumps(self.catalog()).encode("utf-8"),
                {},
                0.0,
            ),
        ):
            result = flop_broker.chat(
                prompt="test prompt",
                http_client=transport,
                result_path=result_path,
            )
        self.assertEqual(result["model"], "qwen/qwen3-8b")
        self.assertEqual(result["selection_reason"], "preferred_catalog_model")
        self.assertEqual(transport.calls[0]["payload"]["model"], "qwen/qwen3-8b")
        self.assertEqual(len(transport.calls), 1)

    def test_job_key_not_set_records_event(self):
        os.environ.pop("FLOP_BROKER_KEY", None)
        store = FakeStore()
        with mock.patch.object(flop_broker, "chat") as chat_mock:
            output = jobs.free_broker_chat(store, now=123.0)
        self.assertEqual(output["status"], "KEY_NOT_SET")
        self.assertEqual(len(store.events), 1)
        room, kind, payload = store.events[0]
        self.assertEqual(room, "")
        self.assertEqual(kind, "free_broker_key_not_set")
        self.assertEqual(payload["status"], "KEY_NOT_SET")
        self.assertEqual(payload["key_status"], "NOT_SET")
        chat_mock.assert_not_called()

    def test_job_success_records_result(self):
        store = FakeStore()
        result = {
            "at": "2026-12-06T06:00:00Z",
            "status": "OK",
            "model": "qwen/qwen3-8b",
            "selection_reason": "provided",
            "request_id": "req-1",
            "result_path": "runtime/free_broker/result.json",
            "usage": {"total_tokens": 1},
            "error": None,
        }
        with mock.patch.object(flop_broker, "chat", return_value=result) as chat_mock:
            output = jobs.free_broker_chat(store, model="qwen/qwen3-8b", now=123.0)
        self.assertIs(output, result)
        self.assertEqual(len(store.events), 1)
        room, kind, payload = store.events[0]
        self.assertEqual(kind, "free_broker_result")
        self.assertEqual(payload["status"], "OK")
        self.assertEqual(payload["model"], "qwen/qwen3-8b")
        self.assertEqual(payload["request_id"], "req-1")
        self.assertNotIn(self.key, json.dumps(payload))
        chat_mock.assert_called_once()

    def test_job_error_records_event(self):
        store = FakeStore()
        with mock.patch.object(flop_broker, "chat", side_effect=RuntimeError("boom")):
            output = jobs.free_broker_chat(store, model="qwen/qwen3-8b", now=123.0)
        self.assertEqual(output["status"], "ERROR")
        self.assertEqual(len(store.events), 1)
        room, kind, payload = store.events[0]
        self.assertEqual(kind, "free_broker_error")
        self.assertEqual(payload["status"], "ERROR")
        self.assertIn("boom", payload["error"])

    def test_cli_chat_requires_key(self):
        os.environ.pop("FLOP_BROKER_KEY", None)
        with mock.patch.object(flop_broker, "chat") as chat_mock, redirect_stdout(io.StringIO()) as out:
            code = flop_broker.main(["chat"])
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue().strip(), "KEY_NOT_SET")
        chat_mock.assert_not_called()

    def test_cli_models_writes_catalog(self):
        out = self.tmp / "catalog.json"
        with mock.patch.object(
            flop_broker,
            "_request",
            return_value=flop_broker.BrokerResponse(
                200,
                json.dumps(self.catalog()).encode("utf-8"),
                {},
                0.0,
            ),
        ), redirect_stdout(io.StringIO()) as captured:
            code = flop_broker.main(["models", "--out", str(out)])
        self.assertEqual(code, 0)
        self.assertTrue(out.exists())
        self.assertIn("qwen/qwen3-8b", out.read_text(encoding="utf-8"))
        self.assertIn("selected_model", captured.getvalue())


if __name__ == "__main__":
    unittest.main()