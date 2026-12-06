"""Free Broker client for the FLOP agent.

This is a small, read-mostly HTTP client for the free broker.  It deliberately:

* reads the API key only from ``FLOP_BROKER_KEY``;
* never prints, logs, stores, commits or returns the key;
* sends at most one chat completion per ``chat()`` call (no retries);
* refuses to send a chat request when the key is not set;
* writes a local result file under ``runtime/`` by default (not under Git);
* does not create a wallet, spend FLOP, open a miner session or change the
  agent's execution mode.

The broker catalog is the source of model IDs.  The chat body is the minimal
OpenAI-compatible request; the broker's ``/openapi.json`` currently returns
404, so the first real request must be validated by the caller.
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

KEY_ENV = "FLOP_BROKER_KEY"
DEFAULT_BASE_URL = "https://broker.testnet.flop.network"
DEFAULT_MODEL = "qwen/qwen3-8b"
DEFAULT_PROMPT = "Reply with exactly: FLOP TESTNET INFERENCE OK"
DEFAULT_RESULT_DIR = Path("runtime/free_broker")
USER_AGENT = "flop-agent-free-broker/1.0"


class KeyNotSet(RuntimeError):
    """The broker key is absent.  No network request is made."""


class BrokerError(RuntimeError):
    """The broker could not be read or returned a non-200 response."""


@dataclass
class BrokerResponse:
    status: int
    body: bytes
    headers: dict[str, str]
    elapsed: float
    error: Optional[str] = None


def key_status() -> str:
    """Return only SET or NOT_SET; never the key value."""
    return "SET" if os.environ.get(KEY_ENV) else "NOT_SET"


def _request(
    method: str,
    url: str,
    *,
    key: Optional[str] = None,
    payload: Optional[dict[str, Any]] = None,
    timeout: float = 20.0,
) -> BrokerResponse:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    started = time.time()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return BrokerResponse(
                status=int(response.status),
                body=response.read(),
                headers=dict(response.headers),
                elapsed=time.time() - started,
            )
    except urllib.error.HTTPError as error:
        return BrokerResponse(
            status=int(error.code),
            body=error.read(),
            headers=dict(error.headers or {}),
            elapsed=time.time() - started,
            error=f"HTTP_{error.code}",
        )
    except Exception as error:  # network/DNS/TLS/timeout; no key is in this text
        return BrokerResponse(
            status=0,
            body=b"",
            headers={},
            elapsed=time.time() - started,
            error=f"{type(error).__name__}: {error}",
        )


def fetch_models(
    base_url: str = DEFAULT_BASE_URL,
    *,
    key: Optional[str] = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """GET /v1/models.  The catalog is normally public; key is optional."""
    response = _request(
        "GET",
        base_url.rstrip("/") + "/v1/models",
        key=key,
        timeout=timeout,
    )
    if response.status != 200:
        raise BrokerError(
            f"models_http_{response.status}: {response.error or response.body[:200].decode('utf-8', 'replace')}"
        )
    try:
        data = json.loads(response.body)
    except Exception as error:
        raise BrokerError(f"models_json_error: {type(error).__name__}") from error
    if not isinstance(data, dict):
        raise BrokerError("models_response_not_object")
    return data


def select_model(catalog: dict[str, Any], *, preferred: str = DEFAULT_MODEL) -> tuple[str, str]:
    """Choose an exact model ID from the live catalog; never invent one."""
    models = catalog.get("data")
    if models is None:
        models = catalog.get("models")
    if not isinstance(models, list) or not models:
        raise BrokerError("EMPTY_CATALOG")
    for model in models:
        model_id = model.get("id") or model.get("model_id")
        if model_id == preferred:
            return model_id, "preferred_catalog_model"
    for model in models:
        pricing = model.get("pricing") or {}
        if str(pricing.get("prompt")) == "0" and str(pricing.get("completion")) == "0":
            model_id = model.get("id") or model.get("model_id")
            return model_id, "zero_priced_catalog_model"
    model = models[0]
    model_id = model.get("id") or model.get("model_id")
    if not model_id:
        raise BrokerError("CATALOG_MODEL_WITHOUT_ID")
    return model_id, "first_catalog_model"


def compact_catalog(catalog: dict[str, Any], *, source: str = DEFAULT_BASE_URL) -> dict[str, Any]:
    """A small, key-free catalog snapshot: list + safe metadata only."""
    models = catalog.get("data") or catalog.get("models") or []
    rows = []
    for model in models:
        x = model.get("x-flop") or {}
        sources = x.get("price_sources") or []
        versions = sorted({str(item.get("version")) for item in sources if item.get("version")})
        effective = [item.get("effective_at") for item in sources if item.get("effective_at")]
        expires = [item.get("expires_at") for item in sources if item.get("expires_at")]
        rows.append({
            "id": model.get("id") or model.get("model_id"),
            "name": model.get("name"),
            "context_length": model.get("context_length"),
            "pricing": model.get("pricing"),
            "x_flop": {
                "model_hash": x.get("model_hash"),
                "precision": x.get("precision"),
                "price_source_count": len(sources),
                "price_source_versions": versions,
                "price_source_effective_at": min(effective) if effective else None,
                "price_source_expires_at": max(expires) if expires else None,
            },
        })
    return {
        "source": source,
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "model_count": len(rows),
        "models": rows,
    }


def resolve_model(
    base_url: str = DEFAULT_BASE_URL,
    *,
    key: str,
    timeout: float = 20.0,
    preferred: str = DEFAULT_MODEL,
) -> tuple[str, str]:
    """Resolve a model from the live catalog, trying public then authenticated."""
    try:
        catalog = fetch_models(base_url, key=None, timeout=timeout)
    except BrokerError as public_error:
        if not key:
            raise
        catalog = fetch_models(base_url, key=key, timeout=timeout)
    return select_model(catalog, preferred=preferred)


def _extract_text(body: bytes) -> str:
    try:
        data = json.loads(body)
    except Exception:
        return body.decode("utf-8", "replace")
    if not isinstance(data, dict):
        return json.dumps(data, ensure_ascii=False)
    choices = data.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first.get("message"), dict) else {}
        content = message.get("content")
        if content is not None:
            return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        if first.get("text") is not None:
            text = first["text"]
            return text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    for key in ("output", "result", "response", "text", "content"):
        value = data.get(key)
        if value is not None:
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return json.dumps(data, ensure_ascii=False)


def _default_transport(
    url: str,
    *,
    payload: dict[str, Any],
    key: str,
    timeout: float,
) -> BrokerResponse:
    return _request("POST", url, key=key, payload=payload, timeout=timeout)


HttpTransport = Callable[..., BrokerResponse]


def chat(
    *,
    model: Optional[str] = None,
    prompt: str = DEFAULT_PROMPT,
    max_tokens: int = 64,
    temperature: float = 0.0,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 60.0,
    result_path: Optional[str | Path] = None,
    http_client: Optional[HttpTransport] = None,
) -> dict[str, Any]:
    """Send exactly one chat completion and save a local, key-free result."""
    key = os.environ.get(KEY_ENV)
    if not key:
        raise KeyNotSet(KEY_ENV)

    selection_reason = "provided"
    if model is None:
        model, selection_reason = resolve_model(base_url, key=key, timeout=min(timeout, 20.0))
    if not model:
        raise BrokerError("MODEL_NOT_RESOLVED")

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    url = base_url.rstrip("/") + "/v1/chat/completions"
    transport = http_client or _default_transport
    response = transport(url, payload=payload, key=key, timeout=timeout)

    parsed: Optional[Any] = None
    try:
        parsed = json.loads(response.body)
    except Exception:
        parsed = None

    if response.status == 200:
        status = "OK"
    else:
        status = f"HTTP_{response.status}" if response.status else f"NETWORK_{response.error or 'ERROR'}"

    request_id = None
    if isinstance(parsed, dict):
        request_id = parsed.get("id") or parsed.get("request_id")
    usage = parsed.get("usage") if isinstance(parsed, dict) else None

    if result_path is None:
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        result_path = DEFAULT_RESULT_DIR / f"free_broker_{stamp}.json"
    result_path = Path(result_path)
    result_path.parent.mkdir(parents=True, exist_ok=True)

    result: dict[str, Any] = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "base_url": base_url,
        "model": model,
        "selection_reason": selection_reason,
        "prompt": prompt,
        "key_status": "SET",
        "status": status,
        "http_status": response.status,
        "request_id": request_id,
        "text": _extract_text(response.body) if response.status == 200 else None,
        "usage": usage,
        "response": parsed,
        "elapsed": round(response.elapsed, 3),
        "error": response.error,
        "result_path": str(result_path),
    }
    result_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    return result


def _catalog_for_cli(base_url: str, timeout: float) -> dict[str, Any]:
    key = os.environ.get(KEY_ENV)
    try:
        return fetch_models(base_url, key=None, timeout=timeout)
    except BrokerError as public_error:
        if key:
            return fetch_models(base_url, key=key, timeout=timeout)
        raise public_error


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="flop_broker.py", description="FLOP Testnet free broker helper")
    sub = parser.add_subparsers(dest="command", required=True)

    models = sub.add_parser("models", help="fetch and show the live catalog")
    models.add_argument("--base-url", default=DEFAULT_BASE_URL)
    models.add_argument("--timeout", type=float, default=20.0)
    models.add_argument(
        "--out",
        default="docs/FREE_BROKER_CATALOG_2026-12-06.json",
        help="local catalog snapshot (public data)",
    )

    chat = sub.add_parser("chat", help="send one chat completion (requires FLOP_BROKER_KEY)")
    chat.add_argument("--model", default=None, help="exact model ID from 'models'; omit to resolve from the live catalog")
    chat.add_argument("--prompt", default=DEFAULT_PROMPT)
    chat.add_argument("--max-tokens", type=int, default=64)
    chat.add_argument("--temperature", type=float, default=0.0)
    chat.add_argument("--base-url", default=DEFAULT_BASE_URL)
    chat.add_argument("--timeout", type=float, default=60.0)
    chat.add_argument("--result", default=None, help="local result JSON path")

    args = parser.parse_args(argv)
    try:
        if args.command == "models":
            catalog = _catalog_for_cli(args.base_url, args.timeout)
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            compact = compact_catalog(catalog, source=args.base_url)
            out.write_text(json.dumps(compact, ensure_ascii=False, indent=2), encoding="utf-8")
            model_id, reason = select_model(catalog)
            print(json.dumps({
                "key_status": key_status(),
                "model_count": compact["model_count"],
                "selected_model": model_id,
                "selection_reason": reason,
                "catalog_out": str(out),
            }, ensure_ascii=False))
            return 0

        if key_status() == "NOT_SET":
            print("KEY_NOT_SET")
            return 2

        result = chat(
            model=args.model,
            prompt=args.prompt,
            max_tokens=args.max_tokens,
            temperature=args.temperature,
            base_url=args.base_url,
            timeout=args.timeout,
            result_path=args.result,
        )
        print(json.dumps({
            "status": result.get("status"),
            "model": result.get("model"),
            "request_id": result.get("request_id"),
            "text": result.get("text"),
            "usage": result.get("usage"),
            "result_path": result.get("result_path"),
            "error": result.get("error"),
        }, ensure_ascii=False))
        return 0 if result.get("status") == "OK" else 1
    except KeyNotSet:
        print("KEY_NOT_SET")
        return 2
    except Exception as error:
        print(json.dumps({
            "status": "ERROR",
            "error": f"{type(error).__name__}: {error}",
            "key_status": key_status(),
        }, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())