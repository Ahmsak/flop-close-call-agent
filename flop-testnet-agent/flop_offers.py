"""Read-only Testnet direct-session offer discovery, verification and planning.

Safety boundary
---------------
* No wallet, signer, private key, faucet, inference purchase, session open or
  execution is implemented here. ``can_execute`` is always False.
* The only network actions are bounded HTTPS GETs to the official testnet indexer
  and model catalog. Redirects, proxies, caller URLs, credentials and request
  bodies are not accepted.
* Signed offer fields are verified with the official @polkadot/util-crypto
  Sr25519 verifier in tools/flop_offer_helper.js. The message preimage is the
  official ``flop-session-offer-v4`` construction from @flop-labs/sdk 0.15.0
  (offers.js / direct-offers.js). This module does not implement Sr25519.
* A signature-valid spot offer without a testnet price is not purchase-ready.
  ``x-flop.price_sources`` are catalog metadata (the real page is devnet-nominal
  and expired); they are never used as a confirmed price.
* The result is a plan, never an execution. Opening a session requires a
  separate owner grant and an execution rail that this module does not contain.
"""
from __future__ import annotations

import datetime as _dt
import http.client
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Protocol

from ops import NoRedirect, canonical, digest, strict_json
from wallet_adapter import GENESIS_HASH, TestnetProfile, ss58_decode

INDEXER_URL = 'https://mailbox.testnet.flop.network/api/session-offers'
CATALOG_URL = 'https://api.testnet.flop.network/v1/models'
MAX_ROWS = 100
MAX_PAGES = 1
MAX_BYTES = 2 * 1024 * 1024
TIMEOUT = 10.0
MAX_OFFER_AGE = 6 * 3600
GENESIS = TestnetProfile().validate().genesis.lower()
RPC = TestnetProfile().validate().rpc_url

_STATUSES = {
    'VALID', 'EXPIRED', 'INVALID_SIGNATURE', 'WRONG_GENESIS', 'WRONG_MINER',
    'WRONG_MODEL', 'UNSUPPORTED_PRECISION', 'INSUFFICIENT_CAPACITY',
    'PRICE_UNVERIFIED', 'INVALID_ESCROW', 'UNKNOWN',
}


class OfferError(ValueError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class DiscoveryError(RuntimeError):
    def __init__(self, reason: str, http_status: Optional[int] = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.http_status = http_status


class VerifierUnavailable(RuntimeError):
    pass


class WrongGenesis(RuntimeError):
    pass


class Reader(Protocol):
    def read(self, url: str, timeout: float = TIMEOUT) -> dict[str, Any]:
        ...


class _OpenerReader:
    """Bounded, redirect-free, proxy-free public JSON GET.

    The URL is built by the caller from the module's fixed endpoints; this class
    never accepts a caller URL as a general-purpose fetch target.
    """

    def read(self, url: str, timeout: float = TIMEOUT) -> dict[str, Any]:
        request = urllib.request.Request(
            url, method='GET',
            headers={'Accept': 'application/json', 'Accept-Encoding': 'identity',
                     'User-Agent': 'FLOP-Agent/offer-discovery'})
        opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=timeout) as response:
                if response.status != 200:
                    raise DiscoveryError('HTTP_ERROR', response.status)
                if response.geturl() != url:
                    raise DiscoveryError('REDIRECT_BLOCKED')
                raw = response.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise DiscoveryError('RESPONSE_TOO_LARGE')
                return {'body': raw.decode('utf-8'), 'status': response.status,
                        'headers': dict(response.headers)}
        except urllib.error.HTTPError as error:
            if 300 <= error.code < 400:
                raise DiscoveryError('REDIRECT_BLOCKED', error.code) from None
            raise DiscoveryError('HTTP_ERROR', error.code) from None
        except (TimeoutError, socket.timeout):
            raise DiscoveryError('NETWORK_TIMEOUT') from None
        except urllib.error.URLError as error:
            reason = ('NETWORK_TIMEOUT' if isinstance(error.reason, TimeoutError)
                      else 'NETWORK_UNAVAILABLE')
            raise DiscoveryError(reason) from None
        except (OSError, http.client.HTTPException):
            raise DiscoveryError('NETWORK_UNAVAILABLE') from None
        except (UnicodeError, ValueError):
            raise DiscoveryError('BODY_INVALID') from None


def _url(base: str, params: dict[str, Any]) -> str:
    return base + '?' + urllib.parse.urlencode(params, doseq=True)


def _hex32(value: Any, name: str) -> str:
    if (not isinstance(value, str) or len(value) != 66 or value[:2].lower() != '0x'
            or any(c not in '0123456789abcdefABCDEF' for c in value[2:])):
        raise OfferError(name.upper() + '_INVALID')
    return '0x' + value[2:].lower()


def _hex_sig(value: Any) -> str:
    if (not isinstance(value, str) or len(value) != 130 or value[:2].lower() != '0x'
            or any(c not in '0123456789abcdefABCDEF' for c in value[2:])):
        raise OfferError('SIGNATURE_INVALID')
    return '0x' + value[2:].lower()


def _unsigned(value: Any, name: str) -> int:
    if type(value) is int and value >= 0:
        return value
    if (isinstance(value, str) and 1 <= len(value) <= 39 and value.isdigit()
            and str(int(value)) == value):
        return int(value)
    raise OfferError(name.upper() + '_INVALID')


def _le(value: int, size: int) -> bytes:
    if type(value) is not int or value < 0 or value >= (1 << (8 * size)):
        raise OfferError('OFFER_TOO_LARGE')
    return value.to_bytes(size, 'little')


def _account(value: str) -> bytes:
    payload, prefix = ss58_decode(value)
    if prefix != 42 or len(payload) != 32:
        raise OfferError('MINER_INVALID')
    return payload


@dataclass(frozen=True)
class Offer:
    miner: str
    model_hash: str
    precision: int
    enclave_key: str
    min_escrow: int
    max_turns: int
    max_duration: int
    reattest_every: int
    capacity_hint: int
    expiry: int
    nonce: int
    fee_profile: Optional[int]
    forward: Optional[dict[str, Any]]
    miner_signature: str

    @property
    def offer_id(self) -> str:
        return digest({
            'miner': self.miner, 'model_hash': self.model_hash, 'nonce': self.nonce,
            'expiry': self.expiry, 'miner_signature': self.miner_signature,
        })[:24]

    def as_dict(self) -> dict[str, Any]:
        return {
            'offer_id': self.offer_id, 'miner': self.miner, 'model_hash': self.model_hash,
            'precision': self.precision, 'enclave_key': self.enclave_key,
            'min_escrow': self.min_escrow, 'max_turns': self.max_turns,
            'max_duration': self.max_duration, 'reattest_every': self.reattest_every,
            'capacity_hint': self.capacity_hint, 'expiry': self.expiry,
            'nonce': self.nonce, 'fee_profile': self.fee_profile,
            'forward': self.forward, 'miner_signature': self.miner_signature,
        }


def parse_offer_row(row: Any, *, index: int = 0) -> Offer:
    if not isinstance(row, dict):
        raise OfferError('MALFORMED_ROW')
    raw = row.get('offer')
    if not isinstance(raw, dict):
        raise OfferError('MALFORMED_ROW')
    miner = raw.get('miner')
    if not isinstance(miner, str):
        raise OfferError('MINER_INVALID')
    _account(miner)  # validate SS58/checksum and 32-byte payload
    model_hash = _hex32(raw.get('modelHash'), 'modelHash')
    enclave_key = _hex32(raw.get('enclaveKey'), 'enclaveKey')
    precision = raw.get('precision')
    if type(precision) is not int:
        raise OfferError('PRECISION_INVALID')
    min_escrow = _unsigned(raw.get('minEscrow'), 'minEscrow')
    max_turns = _unsigned(raw.get('maxTurns'), 'maxTurns')
    max_duration = _unsigned(raw.get('maxDuration'), 'maxDuration')
    reattest_every = _unsigned(raw.get('reattestEvery'), 'reattestEvery')
    capacity_hint = _unsigned(raw.get('capacityHint'), 'capacityHint')
    expiry = _unsigned(raw.get('expiry'), 'expiry')
    nonce = _unsigned(raw.get('nonce'), 'nonce')
    fee_profile = raw.get('feeProfile')
    if fee_profile is not None and type(fee_profile) is not int:
        raise OfferError('FEE_PROFILE_INVALID')
    forward = raw.get('forward')
    if forward is not None:
        if not isinstance(forward, dict):
            raise OfferError('FORWARD_INVALID')
        forward = {
            'startBlock': _unsigned(forward.get('startBlock'), 'startBlock'),
            'endBlock': _unsigned(forward.get('endBlock'), 'endBlock'),
            'durationSeconds': _unsigned(forward.get('durationSeconds'), 'durationSeconds'),
            'quotaTotal': _unsigned(forward.get('quotaTotal'), 'quotaTotal'),
            'pricePerGn': _unsigned(forward.get('pricePerGn'), 'pricePerGn'),
            'bond': _unsigned(forward.get('bond'), 'bond'),
            'backup': forward.get('backup'),
        }
        if forward['backup'] is not None and not isinstance(forward['backup'], str):
            raise OfferError('FORWARD_INVALID')
    return Offer(
        miner=miner, model_hash=model_hash, precision=precision,
        enclave_key=enclave_key, min_escrow=min_escrow, max_turns=max_turns,
        max_duration=max_duration, reattest_every=reattest_every,
        capacity_hint=capacity_hint, expiry=expiry, nonce=nonce,
        fee_profile=fee_profile, forward=forward,
        miner_signature=_hex_sig(row.get('minerSignature')),
    )


def encode_offer_message(offer: Offer, genesis: str = GENESIS) -> bytes:
    """Official flop-session-offer-v1/v3/v4 preimage (no JSON)."""
    if offer.precision < 0 or offer.precision > 5:
        raise OfferError('PRECISION_UNSUPPORTED')
    if offer.fee_profile is not None and offer.fee_profile != 1:
        raise OfferError('FEE_PROFILE_UNSUPPORTED')
    if offer.forward is not None and offer.fee_profile is not None:
        raise OfferError('FEE_PROFILE_UNSUPPORTED')
    genesis_bytes = bytes.fromhex(genesis[2:] if genesis.startswith('0x') else genesis)
    if len(genesis_bytes) != 32:
        raise OfferError('GENESIS_INVALID')
    if offer.forward is not None:
        f = offer.forward
        if f['endBlock'] <= f['startBlock']:
            raise OfferError('FORWARD_INVALID')
        if f['durationSeconds'] <= 0 or f['durationSeconds'] != f['endBlock'] - f['startBlock']:
            raise OfferError('FORWARD_INVALID')
        if f['quotaTotal'] <= 0 or f['pricePerGn'] <= 0 or f['bond'] <= 0:
            raise OfferError('FORWARD_INVALID')
        if f['backup'] is not None:
            _account(f['backup'])
    tag = (b'flop-session-offer-v4' if offer.fee_profile is not None
           else b'flop-session-offer-v3' if offer.forward is not None
           else b'flop-session-offer-v1')
    body = (_account(offer.miner) + bytes.fromhex(offer.model_hash[2:])
            + bytes([offer.precision]) + bytes.fromhex(offer.enclave_key[2:])
            + _le(offer.min_escrow, 16) + _le(offer.max_turns, 4)
            + _le(offer.max_duration, 4) + _le(offer.reattest_every, 4)
            + _le(offer.capacity_hint, 4) + _le(offer.expiry, 4) + _le(offer.nonce, 8))
    if offer.forward is not None:
        f = offer.forward
        body += b'\x01'
        body += _le(f['startBlock'], 4) + _le(f['endBlock'], 4)
        body += _le(f['durationSeconds'], 8) + _le(f['quotaTotal'], 16)
        body += _le(f['pricePerGn'], 16) + _le(f['bond'], 16)
        body += b'\x01' + _account(f['backup']) if f['backup'] is not None else b'\x00'
    return tag + genesis_bytes + (bytes([offer.fee_profile]) if offer.fee_profile is not None else b'') + body


@dataclass(frozen=True)
class ChainContext:
    genesis: str
    finalized_hash: str
    finalized_block: int
    fee_profile: Optional[int]
    fee_status: str
    max_turns: int
    verifier: str = 'official-sdk'

    def as_dict(self) -> dict[str, Any]:
        return {'genesis': self.genesis, 'finalized_hash': self.finalized_hash,
                'finalized_block': self.finalized_block, 'fee_profile': self.fee_profile,
                'fee_status': self.fee_status, 'max_turns': self.max_turns,
                'verifier': self.verifier}


@dataclass(frozen=True)
class OfferProof:
    index: int
    signature_ok: bool = False
    nonce_used: Optional[bool] = None
    nonce_error: Optional[str] = None


class OfferVerifier(Protocol):
    def context(self) -> ChainContext:
        ...

    def assess(self, offers: list[Offer]) -> tuple[ChainContext, list[OfferProof]]:
        ...


class FakeOfferVerifier:
    """Deterministic test double; never used by production discovery."""

    def __init__(self, context: ChainContext, *, signature: bool = True,
                 nonce_used: bool = False, nonce_error: Optional[str] = None) -> None:
        self.context_value = context
        self.signature = signature
        self.nonce_used = nonce_used
        self.nonce_error = nonce_error
        self.assessed: list[list[Offer]] = []

    def context(self) -> ChainContext:
        return self.context_value

    def assess(self, offers: list[Offer]) -> tuple[ChainContext, list[OfferProof]]:
        self.assessed.append(list(offers))
        return self.context_value, [
            OfferProof(index=i, signature_ok=self.signature,
                       nonce_used=(None if self.nonce_error else self.nonce_used),
                       nonce_error=self.nonce_error)
            for i in range(len(offers))
        ]


class OfficialOfferVerifier:
    """Official SDK/util-crypto adapter. The helper does the Sr25519 and chain reads."""

    def __init__(self, helper: Optional[str | Path] = None, node: str = 'node',
                 node_path: Optional[str] = None, timeout: float = 60.0) -> None:
        self.helper = str(helper or Path(__file__).parent / 'tools' / 'flop_offer_helper.js')
        self.node = node
        self.node_path = node_path
        self.timeout = timeout

    def _run(self, offers: list[Offer]) -> dict[str, Any]:
        import os
        import subprocess
        input_data = {
            'network': 'testnet', 'genesis': GENESIS,
            'offers': [
                {'index': i, 'miner': offer.miner, 'nonce': str(offer.nonce),
                 'message': encode_offer_message(offer).hex(),
                 'signature': offer.miner_signature}
                for i, offer in enumerate(offers)
            ],
        }
        env = os.environ.copy()
        if self.node_path:
            env['NODE_PATH'] = str(self.node_path)
        try:
            proc = subprocess.run(
                [self.node, self.helper], input=json.dumps(input_data),
                capture_output=True, text=True, timeout=self.timeout, env=env,
                cwd=str(Path(self.helper).parent),
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise VerifierUnavailable(type(error).__name__) from None
        try:
            result = json.loads(proc.stdout)
        except (TypeError, ValueError):
            raise VerifierUnavailable('VERIFIER_OUTPUT_INVALID') from None
        if not isinstance(result, dict):
            raise VerifierUnavailable('VERIFIER_OUTPUT_INVALID')
        status = result.get('status')
        if status == 'WRONG_GENESIS':
            raise WrongGenesis('WRONG_GENESIS')
        if status != 'OK':
            raise VerifierUnavailable(str(status or 'VERIFIER_UNAVAILABLE'))
        return result

    def context(self) -> ChainContext:
        return self._assess([])[0]

    def assess(self, offers: list[Offer]) -> tuple[ChainContext, list[OfferProof]]:
        return self._assess(offers)

    def _assess(self, offers: list[Offer]) -> tuple[ChainContext, list[OfferProof]]:
        result = self._run(offers)
        if result.get('genesis', '').lower() != GENESIS:
            raise WrongGenesis('WRONG_GENESIS')
        context = ChainContext(
            genesis=result['genesis'].lower(), finalized_hash=result['finalizedHash'],
            finalized_block=int(result['finalizedBlock']), fee_profile=result.get('feeProfile'),
            fee_status=str(result.get('feeStatus', 'UNKNOWN')),
            max_turns=int(result['maxTurns']), verifier='flop-labs/sdk 0.15.0 + @polkadot/util-crypto')
        proofs = {int(item['index']): item for item in result.get('results', [])
                  if isinstance(item, dict) and 'index' in item}
        out = []
        for i in range(len(offers)):
            item = proofs.get(i, {})
            out.append(OfferProof(
                index=i, signature_ok=bool(item.get('signature_ok', False)),
                nonce_used=(None if item.get('nonce_error') else item.get('nonce_used')),
                nonce_error=item.get('nonce_error')))
        return context, out


@dataclass(frozen=True)
class PriceSource:
    miner_address: str
    source: str
    effective_at: Optional[str]
    expires_at: Optional[str]
    flop_per_gn: Optional[str]
    gn_per_prompt_token: Optional[str]
    gn_per_completion_token: Optional[str]
    flop_usd: Optional[str]
    rounding: Optional[dict[str, Any]]
    is_devnet_nominal: bool
    is_expired: bool

    @classmethod
    def from_row(cls, row: dict[str, Any], now: float) -> 'PriceSource':
        def iso(value: Any) -> Optional[str]:
            return value if isinstance(value, str) else None

        def parse(value: Optional[str]) -> Optional[_dt.datetime]:
            if not value:
                return None
            try:
                return _dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
            except ValueError:
                return None

        expires = parse(iso(row.get('expires_at')))
        return cls(
            miner_address=str(row.get('miner_address', '')),
            source=str(row.get('source', '')), effective_at=iso(row.get('effective_at')),
            expires_at=iso(row.get('expires_at')),
            flop_per_gn=(str(row['flop_per_gn']) if 'flop_per_gn' in row else None),
            gn_per_prompt_token=(str(row['gn_per_prompt_token'])
                                if 'gn_per_prompt_token' in row else None),
            gn_per_completion_token=(str(row['gn_per_completion_token'])
                                     if 'gn_per_completion_token' in row else None),
            flop_usd=(str(row['flop_usd']) if 'flop_usd' in row else None),
            rounding=(row.get('rounding') if isinstance(row.get('rounding'), dict) else None),
            is_devnet_nominal=str(row.get('source', '')) == 'devnet-nominal',
            is_expired=expires is not None and expires.timestamp() < now,
        )

    def as_dict(self) -> dict[str, Any]:
        return {'miner_address': self.miner_address, 'source': self.source,
                'effective_at': self.effective_at, 'expires_at': self.expires_at,
                'flop_per_gn': self.flop_per_gn,
                'gn_per_prompt_token': self.gn_per_prompt_token,
                'gn_per_completion_token': self.gn_per_completion_token,
                'flop_usd': self.flop_usd, 'rounding': self.rounding,
                'is_devnet_nominal': self.is_devnet_nominal,
                'is_expired': self.is_expired,
                'trust': 'CATALOG_METADATA_NOT_OFFER'}


@dataclass(frozen=True)
class Model:
    model_id: str
    model_hash: str
    precision: int
    context_length: Optional[int]
    capacity_tpm: Optional[int]
    registry_model: Optional[str]
    backend_model_name: Optional[str]
    price_sources: tuple[PriceSource, ...]

    @property
    def price_status(self) -> str:
        if not self.price_sources:
            return 'UNVERIFIED_NO_PRICE_SOURCE'
        if any(source.is_devnet_nominal and source.is_expired for source in self.price_sources):
            return 'UNVERIFIED_DEVNET_NOMINAL_EXPIRED'
        return 'UNVERIFIED_CATALOG_METADATA_NOT_OFFER'

    def as_dict(self) -> dict[str, Any]:
        return {'model_id': self.model_id, 'model_hash': self.model_hash,
                'precision': self.precision, 'context_length': self.context_length,
                'capacity_tpm': self.capacity_tpm,
                'registry_model': self.registry_model,
                'backend_model_name': self.backend_model_name,
                'price_status': self.price_status,
                'price_sources': [source.as_dict() for source in self.price_sources]}


@dataclass(frozen=True)
class Catalog:
    status: str
    source: str
    observed_at: float
    models: tuple[Model, ...]
    total_count: Optional[int] = None
    coverage: str = 'RETURNED_PAGE'
    sha256: Optional[str] = None
    reason: Optional[str] = None

    def by_hash(self) -> dict[str, Model]:
        return {model.model_hash: model for model in self.models}

    def as_dict(self) -> dict[str, Any]:
        return {'status': self.status, 'source': self.source,
                'observed_at': self.observed_at, 'coverage': self.coverage,
                'total_count': self.total_count, 'sha256': self.sha256,
                'reason': self.reason,
                'models': [model.as_dict() for model in self.models]}


def _catalog_models(value: Any, now: float) -> tuple[Model, ...]:
    if not isinstance(value, dict) or value.get('object') != 'list':
        raise OfferError('CATALOG_SCHEMA_INVALID')
    rows = value.get('data')
    if not isinstance(rows, list):
        raise OfferError('CATALOG_SCHEMA_INVALID')
    models = []
    for row in rows:
        if not isinstance(row, dict) or row.get('object') != 'model':
            raise OfferError('CATALOG_SCHEMA_INVALID')
        x_flop = row.get('x-flop')
        if not isinstance(x_flop, dict):
            raise OfferError('CATALOG_SCHEMA_INVALID')
        model_hash = _hex32(x_flop.get('model_hash'), 'model_hash')
        precision = x_flop.get('precision')
        if type(precision) is not int or precision < 0 or precision > 5:
            raise OfferError('CATALOG_PRECISION_INVALID')
        raw_sources = x_flop.get('price_sources', [])
        if not isinstance(raw_sources, list):
            raise OfferError('CATALOG_SCHEMA_INVALID')
        sources = tuple(PriceSource.from_row(source, now) for source in raw_sources
                        if isinstance(source, dict))
        models.append(Model(
            model_id=str(row.get('id', '')), model_hash=model_hash, precision=precision,
            context_length=(row.get('context_length')
                            if type(row.get('context_length')) is int else None),
            capacity_tpm=(x_flop.get('capacity_tpm')
                          if type(x_flop.get('capacity_tpm')) is int else None),
            registry_model=(x_flop.get('registry_model')
                            if isinstance(x_flop.get('registry_model'), str) else None),
            backend_model_name=(x_flop.get('backend_model_name')
                                if isinstance(x_flop.get('backend_model_name'), str) else None),
            price_sources=sources,
        ))
    return tuple(models)


def discover_catalog(*, reader: Optional[Reader] = None, now: Optional[float] = None) -> Catalog:
    """Bounded GET of the official testnet catalog. Catalog data is metadata only."""
    now = time.time() if now is None else now
    reader = reader or _OpenerReader()
    url = _url(CATALOG_URL, {'network': 'testnet'})
    try:
        response = reader.read(url, TIMEOUT)
        body = response.get('body', '')
        if response.get('status') != 200:
            return Catalog('UNAVAILABLE', url, now, (), reason='HTTP_ERROR')
        value = strict_json(body)
        models = _catalog_models(value, now)
        total = value.get('total_count')
        coverage = 'RETURNED_PAGE'
        links = value.get('links')
        if isinstance(links, dict) and links.get('next'):
            coverage = 'PARTIAL'
        if not models:
            return Catalog('EMPTY', url, now, (), total, coverage)
        return Catalog('OK', url, now, tuple(models),
                       total if type(total) is int else len(models), coverage,
                       digest(body))
    except (OfferError, ValueError, TypeError, KeyError, IndexError):
        return Catalog('SCHEMA_INVALID', url, now, (), reason='CATALOG_SCHEMA_INVALID')
    except DiscoveryError as error:
        return Catalog('UNAVAILABLE', url, now, (), reason=error.reason)
    except (UnicodeError, json.JSONDecodeError):
        return Catalog('SCHEMA_INVALID', url, now, reason='JSON_INVALID')


def _indexer_url(offset: int, limit: int, min_expiry: Optional[int]) -> str:
    params: dict[str, Any] = {'limit': limit, 'offset': offset}
    if min_expiry is not None:
        params['minExpiry'] = min_expiry
    return _url(INDEXER_URL, params)


def _page(response: dict[str, Any]) -> tuple[list[Any], dict[str, Any]]:
    if response.get('status') != 200:
        raise DiscoveryError('HTTP_ERROR', response.get('status'))
    value = strict_json(response.get('body', ''))
    if not isinstance(value, dict) or not isinstance(value.get('data'), list):
        raise DiscoveryError('SCHEMA_INVALID')
    pagination_in = value.get('pagination') if isinstance(value.get('pagination'), dict) else {}
    total = pagination_in.get('total')
    limit = pagination_in.get('limit')
    offset = pagination_in.get('offset')
    has_more = pagination_in.get('hasMore')
    if not isinstance(total, int) or total < 0:
        raise DiscoveryError('PAGINATION_INVALID')
    if type(limit) is not int or limit <= 0:
        raise DiscoveryError('PAGINATION_INVALID')
    if type(offset) is not int or offset < 0:
        raise DiscoveryError('PAGINATION_INVALID')
    if not isinstance(has_more, bool):
        raise DiscoveryError('PAGINATION_INVALID')
    return value['data'], {'total': total, 'limit': limit, 'offset': offset,
                          'has_more': has_more}


def _fetch_pages(reader: Reader, *, offset: Any, pages: int, limit: int,
                 min_expiry: Optional[int]) -> tuple[list[Any], dict[str, Any], list[str]]:
    if offset == 'latest':
        pages = max(pages, 2)
    rows: list[Any] = []
    last: Optional[dict[str, Any]] = None
    errors: list[str] = []
    first_total: Optional[int] = None
    requested = 0
    if offset == 'latest':
        try:
            data, pagination = _page(reader.read(_indexer_url(0, limit, min_expiry), TIMEOUT))
        except DiscoveryError as error:
            raise
        first_total = pagination['total']
        last_offset = max(0, first_total - limit)
        requested = 1
        if last_offset == 0:
            rows = data
            last = pagination
        else:
            rows, last = _fetch_page(reader, last_offset, limit, min_expiry)
            requested += 1
        pagination = {'total': first_total, 'limit': limit, 'offset': last['offset'] if last else 0,
                      'has_more': last['has_more'] if last else False}
        errors = []
    else:
        start = int(offset)
        for page_index in range(max(1, pages)):
            requested += 1
            data, pagination = _fetch_page(reader, start + page_index * limit, limit, min_expiry)
            rows.extend(data)
            last = pagination
            if not pagination['has_more']:
                break
        if last is None:
            raise DiscoveryError('NO_PAGE')
        pagination = {'total': last['total'], 'limit': last['limit'],
                      'offset': last['offset'], 'has_more': last['has_more']}
    if last is None:
        raise DiscoveryError('NO_PAGE')
    if offset == 'latest':
        coverage = 'LATEST_PAGE'
    elif last['has_more'] and requested >= max(1, pages):
        coverage = 'PAGE_1_OF_MANY'
    else:
        coverage = 'COMPLETE'
    return rows, {'total': pagination['total'], 'limit': limit,
                  'offset': pagination['offset'], 'has_more': pagination['has_more'],
                  'pages_read': requested, 'max_pages': pages, 'coverage': coverage}, errors


def _fetch_page(reader: Reader, offset: int, limit: int,
                min_expiry: Optional[int]) -> tuple[list[Any], dict[str, Any]]:
    response = reader.read(_indexer_url(offset, limit, min_expiry), TIMEOUT)
    return _page(response)


def _status_for(offer: Offer, *, proof: OfferProof, context: ChainContext,
                budget_raw: Optional[int], expected_miner: Optional[str],
                expected_model_hash: Optional[str], expected_precision: Optional[int],
                catalog: Catalog, now: float) -> tuple[str, dict[str, Any], bool]:
    reasons: list[str] = []
    details: dict[str, Any] = {
        'signature_ok': proof.signature_ok,
        'nonce_used': proof.nonce_used,
        'nonce_error': proof.nonce_error,
        'fee_profile': offer.fee_profile,
        'chain_fee_profile': context.fee_profile,
        'fee_status': context.fee_status,
        'expiry_block': offer.expiry,
        'finalized_block': context.finalized_block,
        'model_status': 'UNMATCHED',
        'catalog_price_status': None,
        'price_status': 'UNVERIFIED',
        'escrow_status': 'WITHIN_BUDGET' if budget_raw is None or offer.min_escrow <= budget_raw
        else 'EXCEEDS_BUDGET',
        'published_at': None,
        'age_seconds': None,
        'annotations': {},
        'ready': False,
    }
    if offer.fee_profile is not None and context.fee_profile is not None:
        if offer.fee_profile != context.fee_profile:
            return 'UNKNOWN', {**details, 'reasons': ['FEE_PROFILE_MISMATCH']}, False
    elif offer.fee_profile is not None and context.fee_profile is None:
        return 'UNKNOWN', {**details, 'reasons': ['FEE_PROFILE_NOT_READY']}, False
    elif offer.fee_profile is None and context.fee_profile is not None:
        return 'UNKNOWN', {**details, 'reasons': ['FEE_PROFILE_MISSING']}, False
    if offer.precision < 0 or offer.precision > 5:
        return 'UNSUPPORTED_PRECISION', {**details, 'reasons': ['PRECISION_OUT_OF_RANGE']}, False
    if expected_miner is not None and offer.miner != expected_miner:
        return 'WRONG_MINER', {**details, 'reasons': ['MINER_MISMATCH']}, False
    if expected_model_hash is not None and offer.model_hash != expected_model_hash:
        return 'WRONG_MODEL', {**details, 'reasons': ['MODEL_MISMATCH']}, False
    if expected_precision is not None and offer.precision != expected_precision:
        return 'UNSUPPORTED_PRECISION', {**details, 'reasons': ['PRECISION_MISMATCH']}, False
    if offer.max_turns < 1 or offer.max_turns > context.max_turns:
        return 'UNKNOWN', {**details, 'reasons': ['MAX_TURNS_EXCEEDS_RUNTIME']}, False
    if not proof.signature_ok:
        return 'INVALID_SIGNATURE', {**details, 'reasons': ['MINER_SIGNATURE_INVALID']}, False
    if proof.nonce_error is not None:
        return 'UNKNOWN', {**details, 'reasons': ['NONCE_CHECK_UNAVAILABLE']}, False
    if proof.nonce_used is True:
        return 'UNKNOWN', {**details, 'reasons': ['OFFER_NONCE_ALREADY_USED']}, False
    if offer.expiry <= context.finalized_block:
        return 'EXPIRED', {**details, 'reasons': ['OFFER_EXPIRED']}, False
    if budget_raw is not None and offer.min_escrow > budget_raw:
        return 'INSUFFICIENT_CAPACITY', {**details, 'reasons': ['MIN_ESCROW_EXCEEDS_BUDGET']}, False
    model = catalog.by_hash().get(offer.model_hash) if catalog.status in ('OK', 'EMPTY') else None
    if model is not None:
        details['model_status'] = 'MATCHED'
        details['catalog_price_status'] = model.price_status
        details['model'] = {'model_id': model.model_id, 'precision': model.precision,
                           'registry_model': model.registry_model,
                           'capacity_tpm': model.capacity_tpm,
                           'price_status': model.price_status}
    else:
        details['model_status'] = 'UNMATCHED'
    if offer.forward is not None:
        details['price_status'] = 'OFFER_FIELD_FORWARD'
        details['forward'] = offer.forward
        details['contract_payment'] = (offer.forward['quotaTotal'] * offer.forward['pricePerGn'])
        details['ready'] = True
        return 'VALID', details, True
    # A spot offer has no signed per-GN price and the catalog price sources are
    # metadata (devnet-nominal/expired), never a confirmed testnet quote.
    details['price_status'] = 'UNVERIFIED'
    details['ready'] = False
    return 'PRICE_UNVERIFIED', details, False


def _assess_offer(offer: Offer, row: dict[str, Any], proof: OfferProof,
                  context: ChainContext, catalog: Catalog, budget_raw: Optional[int],
                  expected_miner: Optional[str], expected_model_hash: Optional[str],
                  expected_precision: Optional[int], now: float) -> dict[str, Any]:
    status, details, ready = _status_for(
        offer, proof=proof, context=context, budget_raw=budget_raw,
        expected_miner=expected_miner, expected_model_hash=expected_model_hash,
        expected_precision=expected_precision, catalog=catalog, now=now)
    published_at = row.get('publishedAt')
    if type(published_at) is int:
        details['published_at'] = published_at
        details['age_seconds'] = max(0, int(now - published_at / 1000))
    venue = row.get('venue')
    details['annotations'] = {
        'venue': venue if isinstance(venue, (dict, str)) else None,
        'venue_verified': row.get('venueVerified') is True,
        'on_chain_facts_present': isinstance(row.get('onChainFacts'), dict),
        'venue_signed': False,
        'note': 'venue/on-chain annotations are not used for offer validity',
    }
    if expected_precision is not None and offer.precision != expected_precision:
        status, details, ready = 'UNSUPPORTED_PRECISION', {**details, 'reasons': ['PRECISION_MISMATCH']}, False
    return {
        'index': None, 'offer_id': offer.offer_id, 'status': status,
        'reasons': details.get('reasons', []), 'offer': offer.as_dict(),
        'checks': details, 'ready_for_purchase': ready,
        'signature': 'VALID' if proof.signature_ok else 'INVALID',
        'nonce': 'UNUSED' if proof.nonce_used is False else ('USED' if proof.nonce_used else 'UNAVAILABLE'),
        'price': details['price_status'], 'model': details['model_status'],
        'execution': 'EXECUTION_DISABLED', 'can_execute': False,
    }


def _build_plan(assessments: list[dict[str, Any]], catalog: Catalog, budget_raw: Optional[int],
                finalized_block: int) -> dict[str, Any]:
    valid = [item for item in assessments if item['status'] in ('VALID', 'PRICE_UNVERIFIED')]
    priced = [item for item in valid if item['price'] == 'OFFER_FIELD_FORWARD']
    unpriced = [item for item in valid if item['price'] == 'UNVERIFIED']
    def key(item: dict[str, Any]) -> tuple:
        offer = item['offer']
        return (0 if item['model'] == 'MATCHED' else 1,
                offer['min_escrow'], -offer['max_turns'], -offer['max_duration'],
                offer['reattest_every'], -offer['capacity_hint'], -offer['expiry'],
                item['offer_id'])
    candidates = sorted(valid, key=key)[:10]
    selected = None
    plan_status = 'BLOCKED_PRICE_UNVERIFIED'
    if budget_raw is None:
        plan_status = 'BLOCKED_BUDGET_REQUIRED'
    elif priced:
        # A forward offer carries a signed per-GN price; its contract payment is exact.
        candidates_sorted = sorted(priced, key=key)
        for item in candidates_sorted:
            offer = item['offer']
            payment = offer['forward']['quotaTotal'] * offer['forward']['pricePerGn']
            if offer['min_escrow'] <= budget_raw and payment <= budget_raw:
                selected = item
                plan_status = 'PLAN_ONLY'
                break
    elif unpriced:
        plan_status = 'BLOCKED_PRICE_UNVERIFIED'
    else:
        plan_status = 'BLOCKED_NO_CANDIDATES'
    plan_candidates = []
    for item in candidates:
        offer = item['offer']
        escrow = offer['min_escrow']
        plan_candidates.append({
            'offer_id': item['offer_id'], 'miner': offer['miner'],
            'model_hash': offer['model_hash'], 'model_status': item['model'],
            'precision': offer['precision'], 'min_escrow': escrow,
            'max_turns': offer['max_turns'], 'max_duration': offer['max_duration'],
            'reattest_every': offer['reattest_every'],
            'capacity_hint': offer['capacity_hint'], 'expiry': offer['expiry'],
            'nonce': offer['nonce'], 'fee_profile': offer['fee_profile'],
            'price_status': item['price'], 'model_status': item['model'],
            'escrow_status': 'WITHIN_BUDGET' if budget_raw is None or escrow <= budget_raw
            else 'EXCEEDS_BUDGET',
            'available_for_price': (None if budget_raw is None else max(0, budget_raw - escrow)),
            'estimated_cost': ('UNKNOWN' if item['price'] != 'OFFER_FIELD_FORWARD'
                               else str(offer['forward']['quotaTotal'] * offer['forward']['pricePerGn'])),
            'status': item['status'], 'ready_for_purchase': item['ready_for_purchase'],
        })
    selected_payload = None
    if selected is not None:
        offer = selected['offer']
        payment = offer['forward']['quotaTotal'] * offer['forward']['pricePerGn']
        selected_payload = {
            'offer_id': selected['offer_id'], 'miner': offer['miner'],
            'model_hash': offer['model_hash'], 'min_escrow': offer['min_escrow'],
            'contract_payment': payment, 'quota_total': offer['forward']['quotaTotal'],
            'price_per_gn': offer['forward']['pricePerGn'],
            'price_status': 'OFFER_FIELD_FORWARD',
            'model_status': selected['model'],
        }
    return {
        'status': plan_status, 'execution': 'EXECUTION_DISABLED', 'can_execute': False,
        'owner_approval_required': True, 'budget_raw': budget_raw,
        'currency': 'FLOP', 'raw_unit': '10^18',
        'selected_offer': selected_payload,
        'candidates': plan_candidates,
        'max_escrow_reserved': (max((item['offer']['min_escrow'] for item in candidates), default=None)
                               if budget_raw is not None else None),
        'available_for_price': (None if budget_raw is None else
                               max(0, budget_raw - (max((item['offer']['min_escrow'] for item in candidates), default=0)))),
        'estimated_cost': ('UNKNOWN' if selected_payload is None else selected_payload['contract_payment']),
        'price_basis': ('OFFER_FIELD_FORWARD' if selected_payload is not None else 'UNVERIFIED'),
        'gaps': ([] if selected_payload is not None else
                 (['BUDGET_REQUIRED'] if budget_raw is None else
                  ['TESTNET_PRICE_SOURCE_REQUIRED'] if plan_status == 'BLOCKED_PRICE_UNVERIFIED'
                  else ['NO_CANDIDATES'])),
        'notes': ['Plan only; no wallet, no session, no purchase, no execution.',
                  'Catalog price sources are metadata, never a confirmed testnet price.',
                  'A spot offer without an offer price remains PRICE_UNVERIFIED.'],
        'finalized_block': finalized_block,
    }


def discover_offers(*, store=None, now: Optional[float] = None, budget_raw: Optional[int] = None,
                   pages: int = MAX_PAGES, offset: Any = 0, limit: int = MAX_ROWS,
                   verifier: Optional[OfferVerifier] = None, catalog: Optional[Catalog] = None,
                   reader: Optional[Reader] = None, catalog_reader: Optional[Reader] = None,
                   expected_miner: Optional[str] = None,
                   expected_model_hash: Optional[str] = None,
                   expected_precision: Optional[int] = None,
                   min_expiry_block: Optional[int] = None) -> dict[str, Any]:
    """Read-only discovery, verification, classification, model intelligence and a plan.

    This function never opens a session, signs, spends, or writes a wallet.
    """
    now = time.time() if now is None else now
    started = time.monotonic()
    if limit <= 0 or limit > MAX_ROWS:
        return _error_result('LIMIT_INVALID', {'limit': limit}, started)
    if verifier is None:
        verifier = OfficialOfferVerifier()
    reader = reader or _OpenerReader()
    catalog_reader = catalog_reader or reader
    base: dict[str, Any] = {
        'schema': 'flop-offer-discovery-v1', 'environment': 'testnet',
        'execution': 'EXECUTION_DISABLED', 'can_execute': False,
        'genesis': GENESIS, 'indexer': INDEXER_URL, 'catalog_url': CATALOG_URL,
        'checked_at': now, 'request_attempts': 0, 'pages_read': 0,
        'offers_received': 0, 'offers_unique': 0, 'offers': [],
        'counts': {status: 0 for status in _STATUSES},
        'coverage': {'offers_received': 0, 'offers_verified': 0, 'offers_valid': 0,
                    'offers_purchase_ready': 0, 'catalog_status': 'UNKNOWN',
                    'catalog_models': 0, 'matched_offers': 0, 'unmatched_offers': 0,
                    'unmatched_model_hashes': [], 'duplicate_rows': 0,
                    'check_complete': False, 'unknown_state': []},
        'model_intelligence': {'status': 'UNKNOWN', 'models': [],
                            'unmatched_model_hashes': [], 'coverage': {}},
        'purchase_plan': _build_plan([], Catalog('UNKNOWN', CATALOG_URL, now, (), reason='NOT_LOADED'),
                                   budget_raw, 0),
        'execution': 'EXECUTION_DISABLED',
    }
    try:
        context = verifier.context()
    except WrongGenesis:
        return _error_result('WRONG_GENESIS', {'reason': 'CHAIN_GENESIS_MISMATCH'}, started, base)
    except VerifierUnavailable as error:
        return _error_result('VERIFIER_UNAVAILABLE', {'reason': str(error)}, started, base)
    except Exception:
        return _error_result('VERIFIER_UNAVAILABLE', {'reason': 'VERIFIER_UNAVAILABLE'}, started, base)
    min_expiry = min_expiry_block if min_expiry_block is not None else context.finalized_block + 1
    pagination = {'pages_read': 0, 'total': None, 'limit': limit, 'offset': offset,
                  'has_more': False, 'coverage': 'UNKNOWN'}
    try:
        rows, pagination, _ = _fetch_pages(reader, offset=offset, pages=pages, limit=limit,
                                          min_expiry=min_expiry)
    except DiscoveryError as error:
        status = 'ENDPOINT_UNSUPPORTED' if error.http_status == 404 else 'UNAVAILABLE'
        return _error_result(status, {'reason': error.reason, 'http_status': error.http_status,
                                    'pagination': pagination}, started, base)
    except (ValueError, TypeError, KeyError):
        return _error_result('SCHEMA_INVALID', {'reason': 'OFFER_RESPONSE_INVALID'}, started, base)
    # Catalog: optional for the offer checks, required for the plan/price basis.
    if catalog is None:
        catalog = discover_catalog(reader=catalog_reader, now=now)
    catalog_status = catalog.status
    parsed: list[tuple[Offer, dict[str, Any]]] = []
    malformed: list[tuple[int, dict[str, Any], str]] = []
    duplicates = 0
    for index, row in enumerate(rows):
        try:
            parsed.append((parse_offer_row(row, index=index), row))
        except OfferError as error:
            malformed.append((index, row, error.reason))
    # Dedupe by the signed identity; the first occurrence wins.
    unique: list[tuple[Offer, dict[str, Any]]] = []
    seen: set[str] = set()
    for offer, row in parsed:
        if offer.offer_id in seen:
            duplicates += 1
            continue
        seen.add(offer.offer_id)
        unique.append((offer, row))
    try:
        context, proofs = verifier.assess([offer for offer, _ in unique])
    except WrongGenesis:
        return _error_result('WRONG_GENESIS', {'reason': 'CHAIN_GENESIS_MISMATCH'}, started, base)
    except VerifierUnavailable as error:
        return _error_result('VERIFIER_UNAVAILABLE', {'reason': str(error)}, started, base)
    except Exception:
        return _error_result('VERIFIER_UNAVAILABLE', {'reason': 'VERIFIER_UNAVAILABLE'}, started, base)
    if context.genesis.lower() != GENESIS:
        return _error_result('WRONG_GENESIS', {'reason': 'CHAIN_GENESIS_MISMATCH'}, started, base)
    proof_by_index = {proof.index: proof for proof in proofs}
    assessments: list[dict[str, Any]] = []
    counts = {status: 0 for status in _STATUSES}
    for index, (offer, row) in enumerate(unique):
        proof = proof_by_index.get(index, OfferProof(index=index, nonce_error='NONCE_CHECK_UNAVAILABLE'))
        status, details, ready = _status_for(
            offer, proof=proof, context=context, budget_raw=budget_raw,
            expected_miner=expected_miner, expected_model_hash=expected_model_hash,
            expected_precision=expected_precision, catalog=catalog, now=now)
        published_at = row.get('publishedAt')
        if type(published_at) is int:
            details['published_at'] = published_at
            details['age_seconds'] = max(0, int(now - published_at / 1000))
            if details['age_seconds'] > MAX_OFFER_AGE:
                status, details, ready = 'UNKNOWN', {**details, 'reasons': ['OFFER_STALE']}, False
        details['annotations'] = {
            'venue': row.get('venue') if isinstance(row.get('venue'), (dict, str)) else None,
            'venue_verified': row.get('venueVerified') is True,
            'on_chain_facts_present': isinstance(row.get('onChainFacts'), dict),
            'venue_signed': False,
            'note': 'venue/on-chain annotations are not used for offer validity',
        }
        assessment = {
            'index': index, 'offer_id': offer.offer_id, 'status': status,
            'reasons': details.get('reasons', []), 'offer': offer.as_dict(),
            'checks': details, 'ready_for_purchase': ready,
            'signature': 'VALID' if proof.signature_ok else 'INVALID',
            'nonce': 'UNUSED' if proof.nonce_used is False else ('USED' if proof.nonce_used else 'UNAVAILABLE'),
            'price': details['price_status'], 'model': details['model_status'],
            'execution': 'EXECUTION_DISABLED', 'can_execute': False,
        }
        assessments.append(assessment)
        counts[status] = counts.get(status, 0) + 1
    # Malformed rows: no offer object, but visible in the report.
    for index, row, reason in malformed:
        status = 'INVALID_ESCROW' if reason in ('MIN_ESCROW_INVALID', 'MINESCROW_INVALID', 'ESCROW_INVALID') else 'UNKNOWN'
        assessments.append({
            'index': index, 'offer_id': None, 'status': status, 'reasons': [reason],
            'offer': None, 'checks': {'parse_error': reason}, 'ready_for_purchase': False,
            'signature': 'UNAVAILABLE', 'nonce': 'UNAVAILABLE', 'price': 'UNVERIFIED',
            'model': 'UNVERIFIED', 'execution': 'EXECUTION_DISABLED', 'can_execute': False,
        })
        counts[status] = counts.get(status, 0) + 1
    assessments.sort(key=lambda item: (item['status'] != 'VALID', item['offer_id'] or ''))
    model_map = catalog.by_hash() if catalog.status in ('OK', 'EMPTY') else {}
    matched = sum(1 for item in assessments if item['offer'] and item['offer']['model_hash'] in model_map)
    hash_counts: dict[str, int] = {}
    for item in assessments:
        if item['offer']:
            hash_counts[item['offer']['model_hash']] = hash_counts.get(item['offer']['model_hash'], 0) + 1
    unmatched_hashes = [{'model_hash': h, 'offers': n} for h, n in sorted(hash_counts.items())
                       if h not in model_map]
    intelligence_models = []
    for model in catalog.models:
        model_assessments = [item for item in assessments
                            if item['offer'] and item['offer']['model_hash'] == model.model_hash]
        intelligence_models.append({
            **model.as_dict(),
            'offer_count': len(model_assessments),
            'valid_count': sum(1 for item in model_assessments if item['status'] == 'VALID'),
            'price_unverified_count': sum(1 for item in model_assessments if item['price'] == 'UNVERIFIED'),
            'min_escrow': min((item['offer']['min_escrow'] for item in model_assessments), default=None),
            'max_escrow': max((item['offer']['min_escrow'] for item in model_assessments), default=None),
            'miners': sorted({item['offer']['miner'] for item in model_assessments}),
        })
    intelligence = {
        'status': catalog.status, 'source': catalog.source, 'observed_at': now,
        'coverage_rule': 'x-flop.price_sources are catalog metadata, never a confirmed testnet price',
        'models': intelligence_models,
        'unmatched_model_hashes': unmatched_hashes,
        'coverage': {'catalog_models': len(catalog.models), 'offer_hashes': len(hash_counts),
                    'matched_offers': matched, 'unmatched_offers': len(assessments) - matched,
                    'unmatched_model_hashes': len(unmatched_hashes)},
    }
    valid_count = sum(1 for item in assessments if item['status'] == 'VALID')
    ready_count = sum(1 for item in assessments if item['ready_for_purchase'])
    plan = _build_plan(assessments, catalog, budget_raw, context.finalized_block)
    coverage = {
        'offers_received': len(rows), 'offers_verified': len(assessments),
        'offers_valid': valid_count, 'offers_purchase_ready': ready_count,
        'catalog_status': catalog_status, 'catalog_models': len(catalog.models),
        'matched_offers': matched, 'unmatched_offers': len(assessments) - matched,
        'unmatched_model_hashes': len(unmatched_hashes),
        'duplicate_rows': duplicates, 'check_complete': not pagination['has_more'],
        'unknown_state': sorted({item['status'] for item in assessments
                                if item['status'] in ('UNKNOWN', 'PRICE_UNVERIFIED')}),
        'pagination': pagination, 'page_observed_at': now,
        'min_expiry_block': min_expiry, 'finalized_block': context.finalized_block,
    }
    result = {
        **base,
        'status': 'OK' if not pagination['has_more'] else 'PARTIAL',
        'check_complete': not pagination['has_more'],
        'pagination': pagination,
        'chain': context.as_dict(),
        'catalog': catalog.as_dict(),
        'catalog_status': catalog_status,
        'coverage': coverage,
        'model_intelligence': intelligence,
        'offers': assessments,
        'counts': counts,
        'offers_received': len(rows),
        'offers_unique': len(unique),
        'offers_verified': len(assessments),
        'offers_valid': valid_count,
        'offers_purchase_ready': ready_count,
        'pages_read': pagination.get('pages_read', 0),
        'purchase_plan': plan,
        'verifier': 'official-sdk' if not isinstance(verifier, FakeOfferVerifier) else 'fake-test-double',
        'request_attempts': pagination.get('pages_read', 0),
        'duration_seconds': round(time.monotonic() - started, 6),
        'execution': 'EXECUTION_DISABLED',
        'can_execute': False,
        'notes': [
            'Read-only discovery; no wallet, signer, faucet, purchase or session open.',
            'PRICE_UNVERIFIED means no signed testnet price is present in the offer; the catalog price sources are not used.',
            'WRONG_GENESIS/VERIFIER_UNAVAILABLE are fail-closed states, not empty-offer success.',
        ],
    }
    if store is not None and hasattr(store, 'record'):
        try:
            store.record('', 'gateway_offer_discovery', result)
            result['history'] = {'recorded': True, 'event_kind': 'gateway_offer_discovery'}
        except Exception as error:
            result['history'] = {'recorded': False, 'error': type(error).__name__}
    else:
        result['history'] = {'recorded': False, 'reason': 'NO_STORE'}
    return result


def _error_result(status: str, extra: dict[str, Any], started: float,
                  base: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    result = dict(base or {})
    result.update({
        'schema': 'flop-offer-discovery-v1', 'environment': 'testnet',
        'execution': 'EXECUTION_DISABLED', 'can_execute': False,
        'genesis': GENESIS, 'indexer': INDEXER_URL, 'catalog_url': CATALOG_URL,
        'checked_at': time.time(), 'status': status, 'check_complete': False,
        'offers': [], 'counts': {name: 0 for name in _STATUSES},
        'coverage': {'offers_received': 0, 'offers_verified': 0, 'offers_valid': 0,
                    'offers_purchase_ready': 0, 'catalog_status': 'UNKNOWN',
                    'catalog_models': 0, 'matched_offers': 0, 'unmatched_offers': 0,
                    'unmatched_model_hashes': [], 'duplicate_rows': 0,
                    'check_complete': False, 'unknown_state': [status]},
        'model_intelligence': {'status': 'UNKNOWN', 'models': [],
                            'unmatched_model_hashes': [], 'coverage': {}},
        'purchase_plan': _build_plan([], Catalog('UNKNOWN', CATALOG_URL, time.time(), (),
                                                reason='NOT_RUN'), None, 0),
        'request_attempts': 0, 'duration_seconds': round(time.monotonic() - started, 6),
        'execution': 'EXECUTION_DISABLED', 'can_execute': False,
        'error': extra, 'notes': ['Discovery did not complete; no offers are claimed.'],
    })
    return result