"""Read-only Testnet wallet/faucet preparation adapter for the existing agent.

Safety boundary:
- The agent never creates, loads, stores, or logs a private key. The caller injects
  an Ed25519 Signer (OS keychain, hardware signer, or another external process).
- The faucet path is DRY_RUN by default. A real POST requires an explicit
  submit_enabled=True plus an injected transport; no real transport is bundled.
- Testnet only. The profile is pinned to genesis 0x918..., runtime 1014042,
  SS58 prefix 42, and 18 decimals. No Mainnet/DEVNET configuration is accepted.
- A faucet accepted/200 response is not settlement. Only a separate finalized
  chain/balance reader can return can_treat_as_paid=True.
- No network, key, SQLite, or config side effects occur at import time.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol

from ops import NoRedirect, strict_json

GENESIS_HASH = '0x918abd58fb16306b30ef3886514cfaebffecb4de43e82b6f8ec4795c43cfd800'
RUNTIME_SPEC = 1014042
SS58_PREFIX = 42
DECIMALS = 18
CLAIM_PATH = '/v1/testnet/agent-claims'
FAUCET_URL = 'https://faucet.flop.network'
RPC_URL = 'https://testnet.flop.network'
CLAIM_TEXT = 'flop-faucet-agent/v1|{genesis}|{address}|{nonce}'

_B58 = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
_HEX = set('0123456789abcdefABCDEF')
_REFUSAL_REASONS = {
    'faucet_busy', 'daily_cap', 'agent_daily_cap', 'transfer_failed',
    'agent_spend_missing', 'rate_limited', 'queue_full',
}


def _hash32(value: object) -> bool:
    return (isinstance(value, str) and len(value) == 66 and value[:2].lower() == '0x'
            and all(c in _HEX for c in value[2:]))


def _base58_encode(data: bytes) -> str:
    if not data:
        return ''
    number = int.from_bytes(data, 'big')
    encoded = ''
    while number:
        number, remainder = divmod(number, 58)
        encoded = _B58[remainder] + encoded
    padding = len(data) - len(data.lstrip(b'\x00'))
    return '1' * padding + encoded


def _base58_decode(text: str) -> bytes:
    if not isinstance(text, str) or not text:
        raise ValueError('BASE58_INVALID')
    number = 0
    for char in text:
        try:
            digit = _B58.index(char)
        except ValueError as error:
            raise ValueError('BASE58_INVALID') from error
        number = number * 58 + digit
    padding = len(text) - len(text.lstrip('1'))
    body = number.to_bytes((number.bit_length() + 7) // 8, 'big') if number else b''
    return b'\x00' * padding + body


def _ss58_prefix_bytes(prefix: int) -> bytes:
    if not 0 <= prefix < 16384:
        raise ValueError('SS58_PREFIX_OUT_OF_RANGE')
    if prefix < 64:
        return bytes((prefix,))
    return bytes((
        ((prefix & 0xFC) >> 2) | 0x40,
        (prefix >> 8) | ((prefix & 0x03) << 6),
    ))


def _ss58_prefix_int(prefix_bytes: bytes) -> int:
    if len(prefix_bytes) == 1:
        return prefix_bytes[0]
    if len(prefix_bytes) == 2:
        return ((prefix_bytes[0] & 0x3F) << 2) | (prefix_bytes[1] >> 6) | ((prefix_bytes[1] & 0x3F) << 8)
    raise ValueError('SS58_PREFIX_INVALID')


def ss58_encode(payload: bytes, prefix: int = SS58_PREFIX) -> str:
    if len(payload) not in (32, 33):
        raise ValueError('SS58_PAYLOAD_LENGTH_INVALID')
    prefix_bytes = _ss58_prefix_bytes(prefix)
    body = prefix_bytes + payload
    checksum = hashlib.blake2b(b'SS58PRE' + body, digest_size=64).digest()[:2]
    return _base58_encode(body + checksum)


def ss58_decode(address: str) -> tuple[bytes, int]:
    raw = _base58_decode(address)
    if len(raw) not in (35, 36, 37):
        raise ValueError('SS58_ADDRESS_LENGTH_INVALID')
    body, checksum = raw[:-2], raw[-2:]
    expected = hashlib.blake2b(b'SS58PRE' + body, digest_size=64).digest()[:2]
    if checksum != expected:
        raise ValueError('SS58_CHECKSUM_INVALID')
    prefix_length = 2 if body[0] & 0x40 else 1
    prefix = _ss58_prefix_int(body[:prefix_length])
    payload = body[prefix_length:]
    if len(payload) not in (32, 33):
        raise ValueError('SS58_PAYLOAD_LENGTH_INVALID')
    return payload, prefix


def _public_key_bytes(value: object) -> bytes:
    if not isinstance(value, str):
        raise ValueError('PUBLIC_KEY_INVALID')
    text = value[2:] if value[:2].lower() == '0x' else value
    if len(text) != 64 or any(char not in _HEX for char in text):
        raise ValueError('PUBLIC_KEY_INVALID')
    return bytes.fromhex(text.lower())


def _normalize_public_key(value: object) -> str:
    return '0x' + _public_key_bytes(value).hex()


def _valid_signature(value: object) -> bool:
    return (isinstance(value, str) and len(value) == 130 and value[:2].lower() == '0x'
            and all(char in _HEX for char in value[2:]))


def _validate_nonce(value: object) -> None:
    if (not isinstance(value, str) or len(value) > 19
            or not value.isascii() or not value.isdigit()
            or str(int(value)) != value):
        raise ValueError('NONCE_INVALID')


class Signer(Protocol):
    """Narrow signer boundary. The key must stay outside the agent/Git/SQLite/logs."""
    scheme: str

    @property
    def public_key_hex(self) -> str:
        ...

    def sign(self, message: bytes) -> str:
        ...


@dataclass(frozen=True)
class TestnetProfile:
    network: str = 'testnet'
    genesis: str = GENESIS_HASH
    runtime_spec: int = RUNTIME_SPEC
    ss58_prefix: int = SS58_PREFIX
    decimals: int = DECIMALS
    rpc_url: str = RPC_URL
    faucet_url: str = FAUCET_URL
    claim_path: str = CLAIM_PATH

    def validate(self) -> 'TestnetProfile':
        if self.network != 'testnet':
            raise ValueError('TESTNET_ONLY')
        if not _hash32(self.genesis) or self.genesis != GENESIS_HASH:
            raise ValueError('GENESIS_MISMATCH')
        if self.runtime_spec != RUNTIME_SPEC:
            raise ValueError('UNSUPPORTED_RUNTIME')
        if self.ss58_prefix != SS58_PREFIX:
            raise ValueError('SS58_PREFIX_INVALID')
        if self.decimals != DECIMALS:
            raise ValueError('DECIMALS_INVALID')
        if self.rpc_url != RPC_URL:
            raise ValueError('RPC_URL_NOT_TESTNET')
        if self.faucet_url != FAUCET_URL:
            raise ValueError('FAUCET_URL_NOT_TESTNET')
        if self.claim_path != CLAIM_PATH:
            raise ValueError('CLAIM_PATH_INVALID')
        return self


@dataclass(frozen=True)
class Wallet:
    public_key_hex: str
    ss58_address: str
    agent_did: Optional[str] = None

    @classmethod
    def from_signer(cls, signer: Signer, profile: TestnetProfile,
                   agent_did: Optional[str] = None) -> 'Wallet':
        if getattr(signer, 'scheme', '') != 'ed25519':
            raise ValueError('CLAIM_SIGNER_MUST_BE_ED25519')
        profile = profile.validate()
        public_key = _normalize_public_key(signer.public_key_hex)
        if len(_public_key_bytes(public_key)) != 32:
            raise ValueError('ED25519_PUBLIC_KEY_LENGTH_INVALID')
        address = ss58_encode(_public_key_bytes(public_key), profile.ss58_prefix)
        return cls(public_key, address, agent_did)

    def validate(self, profile: TestnetProfile) -> 'Wallet':
        profile = profile.validate()
        public_key = _normalize_public_key(self.public_key_hex)
        if len(_public_key_bytes(public_key)) != 32:
            raise ValueError('ED25519_PUBLIC_KEY_LENGTH_INVALID')
        payload, prefix = ss58_decode(self.ss58_address)
        if payload != _public_key_bytes(public_key) or prefix != profile.ss58_prefix:
            raise ValueError('WALLET_ADDRESS_MISMATCH')
        return self


@dataclass(frozen=True)
class FaucetClaimPlan:
    address: str
    nonce: str
    signature: str
    message: str
    genesis: str

    def payload(self) -> dict[str, str]:
        return {'address': self.address, 'nonce': self.nonce, 'signature': self.signature}


@dataclass(frozen=True)
class FaucetClaimBuilder:
    signer: Signer
    profile: TestnetProfile = field(default_factory=TestnetProfile)

    def build(self, nonce: str) -> FaucetClaimPlan:
        profile = self.profile.validate()
        if getattr(self.signer, 'scheme', '') != 'ed25519':
            raise ValueError('CLAIM_SIGNER_MUST_BE_ED25519')
        _validate_nonce(nonce)
        public_key = _normalize_public_key(self.signer.public_key_hex)
        if len(_public_key_bytes(public_key)) != 32:
            raise ValueError('ED25519_PUBLIC_KEY_LENGTH_INVALID')
        address = ss58_encode(_public_key_bytes(public_key), profile.ss58_prefix)
        message = CLAIM_TEXT.format(genesis=profile.genesis, address=address, nonce=nonce)
        signature = self.signer.sign(message.encode('utf-8'))
        if not _valid_signature(signature):
            raise ValueError('INVALID_SIGNATURE_FORMAT')
        return FaucetClaimPlan(address=address, nonce=nonce, signature=signature,
                               message=message, genesis=profile.genesis)

    def build_fresh(self) -> FaucetClaimPlan:
        # Explicit new claim only. Never use this to retry an unknown prior nonce.
        return self.build(str(secrets.randbelow(10 ** 19)))


class FaucetTransport(Protocol):
    def post(self, url: str, payload: dict[str, str]) -> dict[str, Any]:
        ...


@dataclass(frozen=True)
class FaucetClient:
    profile: TestnetProfile = field(default_factory=TestnetProfile)
    submit_enabled: bool = False
    transport: Optional[FaucetTransport] = None

    @staticmethod
    def _normalize(response: Any, plan: FaucetClaimPlan) -> dict[str, Any]:
        base: dict[str, Any] = {
            'address': plan.address,
            'nonce': plan.nonce,
            'tx_hash': None,
            'settlement': 'UNVERIFIED',
            'can_treat_as_paid': False,
        }
        if not isinstance(response, dict):
            return {**base, 'status': 'INVALID_RESPONSE',
                    'reason': 'INVALID_RESPONSE',
                    'instruction': 'inspect_local_record'}
        error = response.get('error')
        reason = response.get('reason')
        if error or reason in _REFUSAL_REASONS:
            safe_reason = reason if isinstance(reason, str) and reason in _REFUSAL_REASONS else 'REFUSED'
            return {**base, 'status': 'REFUSED', 'reason': safe_reason,
                    'instruction': 'follow_reason'}
        tx = response.get('txHash') or response.get('tx_hash')
        if isinstance(tx, str) and len(tx) == 66 and tx[:2].lower() == '0x' and all(c in _HEX for c in tx[2:]):
            return {**base, 'status': 'SUBMITTED_UNVERIFIED',
                    'tx_hash': tx.lower(),
                    'instruction': 'verify_finalized_state'}
        return {**base, 'status': 'SUBMITTED_NO_TXHASH',
                'instruction': 'verify_with_same_nonce_and_finality'}

    def submit(self, plan: FaucetClaimPlan) -> dict[str, Any]:
        profile = self.profile.validate()
        expected_message = CLAIM_TEXT.format(genesis=profile.genesis, address=plan.address, nonce=plan.nonce)
        _validate_nonce(plan.nonce)
        if (plan.genesis != profile.genesis or plan.message != expected_message
                or not _valid_signature(plan.signature)):
            raise ValueError('INVALID_PLAN')
        try:
            ss58_decode(plan.address)
        except ValueError as error:
            raise ValueError('ADDRESS_INVALID') from error
        if not self.submit_enabled:
            return {
                'status': 'DRY_RUN',
                'address': plan.address,
                'nonce': plan.nonce,
                'settlement': 'UNVERIFIED',
                'can_treat_as_paid': False,
                'payload': plan.payload(),
                'instruction': 'dry_run_only',
            }
        if self.transport is None:
            return {
                'status': 'MISCONFIGURED',
                'reason': 'FAUCET_TRANSPORT_REQUIRED',
                'address': plan.address,
                'nonce': plan.nonce,
                'settlement': 'UNVERIFIED',
                'can_treat_as_paid': False,
                'instruction': 'explicit_transport_required',
            }
        url = profile.faucet_url.rstrip('/') + profile.claim_path
        try:
            response = self.transport.post(url, plan.payload())
        except Exception:
            return {
                'status': 'UNKNOWN',
                'reason': 'TRANSPORT_ERROR',
                'address': plan.address,
                'nonce': plan.nonce,
                'settlement': 'UNVERIFIED',
                'can_treat_as_paid': False,
                'instruction': 'repeat_same_nonce',
            }
        return self._normalize(response, plan)


def _default_json_rpc_transport(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    body = json.dumps(payload, separators=(',', ':'), sort_keys=True).encode('utf-8')
    request = urllib.request.Request(
        url, data=body, method='POST',
        headers={'Content-Type': 'application/json', 'Accept': 'application/json',
                 'User-Agent': 'FLOP-Agent/wallet-prep'},
    )
    opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=timeout) as response:
        raw = response.read(64 * 1024 + 1)
        if len(raw) > 64 * 1024:
            raise ValueError('RESPONSE_TOO_LARGE')
        return strict_json(raw.decode('utf-8'))


class JsonRpcGenesisReader:
    """Read-only chain_getBlockHash(0) check. It does not sign or spend."""

    def __init__(self, profile: TestnetProfile | None = None,
                 transport: Optional[Callable[[str, dict[str, Any], float], dict[str, Any]]] = None,
                 timeout: float = 8.0) -> None:
        self.profile = (profile or TestnetProfile()).validate()
        self.transport = transport or _default_json_rpc_transport
        self.timeout = timeout

    def genesis_hash(self) -> str:
        request = {'jsonrpc': '2.0', 'id': 1, 'method': 'chain_getBlockHash', 'params': [0]}
        response = self.transport(self.profile.rpc_url, request, self.timeout)
        if (not isinstance(response, dict) or response.get('jsonrpc') != '2.0'
                or 'error' in response or not _hash32(response.get('result'))):
            raise ValueError('JSON_RPC_INVALID')
        if response['result'].lower() != self.profile.genesis.lower():
            raise ValueError('GENESIS_MISMATCH')
        return response['result'].lower()


class RuntimeReader(Protocol):
    def runtime_spec(self) -> int:
        ...


class BalanceReader(Protocol):
    def balance_flop(self, address: str) -> int:
        ...


class FinalityReader(Protocol):
    def is_finalized(self, tx_hash: str) -> bool:
        ...


class WalletAdapter:
    def __init__(self, signer: Signer, profile: Optional[TestnetProfile] = None, *,
                 balance_reader: Optional[BalanceReader] = None,
                 finality_reader: Optional[FinalityReader] = None,
                 faucet_client: Optional[FaucetClient] = None,
                 agent_did: Optional[str] = None) -> None:
        self.profile = (profile or TestnetProfile()).validate()
        if getattr(signer, 'scheme', '') != 'ed25519':
            raise ValueError('CLAIM_SIGNER_MUST_BE_ED25519')
        self.signer = signer
        self.wallet = Wallet.from_signer(signer, self.profile, agent_did=agent_did)
        self.wallet.validate(self.profile)
        self.balance_reader = balance_reader
        self.finality_reader = finality_reader
        self.faucet_client = faucet_client or FaucetClient(profile=self.profile, submit_enabled=False)
        if self.faucet_client.profile != self.profile:
            raise ValueError('FAUCET_PROFILE_MISMATCH')
        self.claim_builder = FaucetClaimBuilder(signer=signer, profile=self.profile)

    @property
    def address(self) -> str:
        return self.wallet.ss58_address

    @property
    def public_key_hex(self) -> str:
        return self.wallet.public_key_hex

    def prepare_claim(self, nonce: str) -> FaucetClaimPlan:
        return self.claim_builder.build(nonce)

    def prepare_fresh_claim(self) -> FaucetClaimPlan:
        return self.claim_builder.build_fresh()

    def read_only_balance(self) -> int:
        if self.balance_reader is None:
            raise RuntimeError('BALANCE_READER_REQUIRED')
        balance = self.balance_reader.balance_flop(self.wallet.ss58_address)
        if type(balance) is not int or balance < 0:
            raise ValueError('INVALID_BALANCE')
        return balance

    def verify_submission(self, submission: dict[str, Any], *,
                         balance_reader: Optional[BalanceReader] = None,
                         finality_reader: Optional[FinalityReader] = None) -> dict[str, Any]:
        finality = finality_reader or self.finality_reader
        balance = balance_reader or self.balance_reader
        tx = submission.get('tx_hash') if isinstance(submission, dict) else None
        address = submission.get('address') if isinstance(submission, dict) else None
        if (submission.get('status') not in ('SUBMITTED_UNVERIFIED', 'SUBMITTED_NO_TXHASH')
                or not isinstance(tx, str) or len(tx) != 66 or tx[:2].lower() != '0x'
                or address != self.wallet.ss58_address):
            return {
                'tx_hash': tx if isinstance(tx, str) else None,
                'finalized': False,
                'balance_flop': None,
                'settlement': 'UNVERIFIED',
                'can_treat_as_paid': False,
                'error': 'NOT_SUBMITTED_OR_ADDRESS_MISMATCH',
                'note': 'HTTP/faucet acceptance is not settlement proof.',
            }
        finalized = False
        balance_value: Optional[int] = None
        errors: list[str] = []
        if finality is None:
            errors.append('FINALITY_READER_REQUIRED')
        else:
            try:
                finalized = bool(finality.is_finalized(tx))
            except Exception:
                errors.append('FINALITY_READ_FAILED')
        if balance is None:
            errors.append('BALANCE_READER_REQUIRED')
        else:
            try:
                candidate = balance.balance_flop(self.wallet.ss58_address)
                if type(candidate) is int and candidate >= 0:
                    balance_value = candidate
                else:
                    errors.append('INVALID_BALANCE')
            except Exception:
                errors.append('BALANCE_READ_FAILED')
        return {
            'tx_hash': tx.lower(),
            'finalized': finalized,
            'balance_flop': balance_value,
            'settlement': 'FINALIZED' if finalized and not errors else 'UNVERIFIED',
            'can_treat_as_paid': bool(finalized and not errors),
            'error': ','.join(errors) if errors else None,
            'note': 'Finality must come from an independent chain/SDK reader, not the faucet response.',
        }

    def verify_chain(self, genesis_reader: Optional[Any] = None,
                     runtime_reader: Optional[RuntimeReader] = None) -> dict[str, Any]:
        genesis_status = 'UNVERIFIED'
        if genesis_reader is not None:
            try:
                actual = genesis_reader.genesis_hash()
                genesis_status = 'VERIFIED' if actual.lower() == self.profile.genesis.lower() else 'MISMATCH'
            except Exception:
                genesis_status = 'UNVERIFIED'
        runtime_status = 'UNVERIFIED'
        if runtime_reader is not None:
            try:
                actual = runtime_reader.runtime_spec()
                runtime_status = 'VERIFIED' if actual == self.profile.runtime_spec else 'MISMATCH'
            except Exception:
                runtime_status = 'UNVERIFIED'
        if genesis_reader is None and runtime_reader is None:
            status, reason = 'CONFIG_ONLY', 'CHAIN_READERS_REQUIRED'
        elif genesis_status == 'VERIFIED' and runtime_status == 'VERIFIED':
            status, reason = 'CHAIN_VERIFIED', None
        elif 'MISMATCH' in (genesis_status, runtime_status):
            status, reason = 'MISMATCH', 'CHAIN_MISMATCH'
        else:
            status, reason = 'UNVERIFIED', 'CHAIN_READER_FAILED'
        return {
            'genesis': genesis_status,
            'runtime': runtime_status,
            'status': status,
            'can_execute': False,
            'reason': reason,
            'note': 'Chain verification is not execution authorization.',
        }
