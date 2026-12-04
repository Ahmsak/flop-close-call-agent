"""Synthetic signer/faucet tests for the read-only Testnet wallet adapter.

No real wallet, key, faucet, RPC write, or inference is used. The Ed25519 key
below is an ephemeral in-memory test key, never persisted and never a wallet key.
"""
import hashlib
import unittest
from dataclasses import replace
from typing import Any, Callable

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from wallet_adapter import (
    GENESIS_HASH,
    RPC_URL,
    RUNTIME_SPEC,
    FaucetClient,
    JsonRpcGenesisReader,
    TestnetProfile,
    Wallet,
    WalletAdapter,
    ss58_decode,
    ss58_encode,
)


class MockSigner:
    """Ephemeral Ed25519 test signer. Not persisted and not a wallet key."""
    scheme = 'ed25519'

    def __init__(self) -> None:
        self._key = Ed25519PrivateKey.generate()
        self._public = self._key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.sign_calls = 0

    @property
    def public_key_hex(self) -> str:
        return '0x' + self._public.hex()

    def sign(self, message: bytes) -> str:
        self.sign_calls += 1
        return '0x' + self._key.sign(message).hex()

    def verify(self, message: bytes, signature: str) -> bool:
        if not isinstance(signature, str) or len(signature) != 130 or not signature.startswith('0x'):
            return False
        try:
            self._key.public_key().verify(bytes.fromhex(signature[2:]), message)
            return True
        except Exception:
            return False


class MockFaucet:
    def __init__(self, verify: Callable[[dict[str, str], str], bool]) -> None:
        self.verify = verify
        self.seen: dict[str, dict[str, Any]] = {}
        self.grants = 0

    def submit(self, payload: dict[str, str], genesis: str) -> dict[str, Any]:
        nonce = payload['nonce']
        if nonce in self.seen:
            old = self.seen[nonce]
            if old['payload'] != payload:
                raise ValueError('DUPLICATE_NONCE')
            return old['response']
        if not self.verify(payload, genesis):
            return {'error': 'invalid signature', 'reason': 'INVALID_SIGNATURE'}
        tx = '0x' + hashlib.sha256(f'{nonce}:{payload["address"]}'.encode('utf-8')).hexdigest()
        response = {'txHash': tx, 'status': 'ACCEPTED'}
        self.seen[nonce] = {'payload': payload, 'response': response}
        self.grants += 1
        return response


def verify_payload(signer: MockSigner) -> Callable[[dict[str, str], str], bool]:
    def verify(payload: dict[str, str], genesis: str) -> bool:
        message = f'flop-faucet-agent/v1|{genesis}|{payload["address"]}|{payload["nonce"]}'
        return signer.verify(message.encode('utf-8'), payload['signature'])
    return verify


class MockTransport:
    def __init__(self, faucet: MockFaucet) -> None:
        self.faucet = faucet
        self.calls: list[tuple[str, dict[str, str]]] = []

    def post(self, url: str, payload: dict[str, str]) -> dict[str, Any]:
        self.calls.append((url, payload))
        return self.faucet.submit(payload, GENESIS_HASH)


class FlakyTransport:
    def __init__(self, faucet: MockFaucet) -> None:
        self.faucet = faucet
        self.calls: list[dict[str, str]] = []

    def post(self, url: str, payload: dict[str, str]) -> dict[str, Any]:
        self.calls.append(payload)
        if len(self.calls) == 1:
            raise TimeoutError('lost response')
        return self.faucet.submit(payload, GENESIS_HASH)


class RefusingTransport:
    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response
        self.calls = 0

    def post(self, url: str, payload: dict[str, str]) -> dict[str, Any]:
        self.calls += 1
        return self.response


class BalanceStub:
    def __init__(self, value: int) -> None:
        self.value = value
        self.calls: list[str] = []

    def balance_flop(self, address: str) -> int:
        self.calls.append(address)
        return self.value


class FinalityStub:
    def __init__(self, value: bool) -> None:
        self.value = value
        self.calls: list[str] = []

    def is_finalized(self, tx_hash: str) -> bool:
        self.calls.append(tx_hash)
        return self.value


class GenesisStub:
    def __init__(self, value: str) -> None:
        self.value = value

    def genesis_hash(self) -> str:
        return self.value


class RuntimeStub:
    def __init__(self, value: int) -> None:
        self.value = value

    def runtime_spec(self) -> int:
        return self.value


class SignGuard:
    scheme = 'ed25519'

    def __init__(self, signer: MockSigner) -> None:
        self.public_key_hex = signer.public_key_hex
        self.calls = 0

    def sign(self, message: bytes) -> str:
        self.calls += 1
        raise AssertionError('sign must not be called for a read-only balance')


class Sr25519Stub:
    scheme = 'sr25519'

    def __init__(self, signer: MockSigner) -> None:
        self.public_key_hex = signer.public_key_hex

    def sign(self, message: bytes) -> str:
        raise AssertionError('not used')


class S58Tests(unittest.TestCase):
    ACCOUNT_ID = bytes.fromhex('b6a8b4b6bf796991065035093d3265e314c3fe89e75ccb623985e57b0c2e0c30')
    ADDRESS = '5GCCgshTQCfGkXy6kAkFDW1TZXAdsbCNZJ9Uz2c7ViBnwcVg'

    def test_known_vector(self) -> None:
        self.assertEqual(ss58_encode(self.ACCOUNT_ID, 42), self.ADDRESS)
        payload, prefix = ss58_decode(self.ADDRESS)
        self.assertEqual(payload, self.ACCOUNT_ID)
        self.assertEqual(prefix, 42)

    def test_bad_checksum(self) -> None:
        replacement = '2' if self.ADDRESS[-1] != '2' else '3'
        with self.assertRaises(ValueError):
            ss58_decode(self.ADDRESS[:-1] + replacement)

    def test_round_trip_generated_key(self) -> None:
        signer = MockSigner()
        public_key = bytes.fromhex(signer.public_key_hex[2:])
        address = ss58_encode(public_key, 42)
        payload, prefix = ss58_decode(address)
        self.assertEqual(payload, public_key)
        self.assertEqual(prefix, 42)
        self.assertNotEqual(address, self.ADDRESS)


class ProfileAndWalletTests(unittest.TestCase):
    def test_defaults_validate(self) -> None:
        profile = TestnetProfile()
        self.assertIs(profile.validate(), profile)

    def test_profile_rejects_wrong_network_genesis_runtime_or_format(self) -> None:
        cases = (
            ('network', 'mainnet'),
            ('genesis', '0x' + '0' * 64),
            ('runtime_spec', RUNTIME_SPEC - 1),
            ('ss58_prefix', 0),
            ('decimals', 12),
            ('rpc_url', 'https://evil.invalid'),
            ('faucet_url', 'https://evil.invalid'),
            ('claim_path', '/other'),
        )
        for field_name, value in cases:
            with self.subTest(field=field_name), self.assertRaises(ValueError):
                replace(TestnetProfile(), **{field_name: value}).validate()

    def test_wallet_from_signer_round_trip(self) -> None:
        signer = MockSigner()
        wallet = Wallet.from_signer(signer, TestnetProfile(), agent_did='did:test:agent')
        self.assertEqual(wallet.public_key_hex, signer.public_key_hex)
        payload, prefix = ss58_decode(wallet.ss58_address)
        self.assertEqual(payload, bytes.fromhex(signer.public_key_hex[2:]))
        self.assertEqual(prefix, 42)
        self.assertEqual(wallet.validate(TestnetProfile()).ss58_address, wallet.ss58_address)

    def test_adapter_rejects_non_ed25519_signer(self) -> None:
        signer = MockSigner()
        with self.assertRaises(ValueError):
            WalletAdapter(Sr25519Stub(signer))

    def test_adapter_rejects_mainnet_profile(self) -> None:
        signer = MockSigner()
        with self.assertRaises(ValueError):
            WalletAdapter(signer, replace(TestnetProfile(), network='mainnet'))


class FaucetClaimTests(unittest.TestCase):
    def setUp(self) -> None:
        self.signer = MockSigner()
        self.adapter = WalletAdapter(self.signer, agent_did='did:test:agent')

    def test_message_payload_and_did_separation(self) -> None:
        plan = self.adapter.prepare_claim('123')
        self.assertEqual(plan.message, f'flop-faucet-agent/v1|{GENESIS_HASH}|{self.adapter.address}|123')
        self.assertEqual(set(plan.payload()), {'address', 'nonce', 'signature'})
        self.assertEqual(plan.address, self.adapter.address)
        self.assertEqual(plan.nonce, '123')
        self.assertNotIn('agent_did', plan.payload())
        self.assertNotIn('did:', plan.message)
        self.assertTrue(plan.signature.startswith('0x'))
        self.assertEqual(len(plan.signature), 130)
        self.assertEqual(self.signer.sign_calls, 1)

    def test_nonce_validation(self) -> None:
        for bad in ['', '001', '-1', '1.0', '1' * 20, ' 1', '+1', '0x1', '\u0661']:
            with self.subTest(nonce=bad), self.assertRaises(ValueError):
                self.adapter.prepare_claim(bad)
        self.assertEqual(self.adapter.prepare_claim('0').nonce, '0')

    def test_plan_message_mismatch_rejected_before_submission(self) -> None:
        plan = self.adapter.prepare_claim('123')
        tampered = replace(plan, message=plan.message + 'x')
        client = FaucetClient(profile=self.adapter.profile, submit_enabled=False)
        with self.assertRaises(ValueError):
            client.submit(tampered)


class FaucetClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.signer = MockSigner()
        self.adapter = WalletAdapter(self.signer)
        self.plan = self.adapter.prepare_claim('123')
        self.faucet = MockFaucet(verify_payload(self.signer))
        self.transport = MockTransport(self.faucet)
        self.client = FaucetClient(profile=self.adapter.profile, submit_enabled=True,
                                  transport=self.transport)

    def test_dry_run_is_default_and_does_not_send(self) -> None:
        client = FaucetClient(profile=self.adapter.profile)
        result = client.submit(self.plan)
        self.assertEqual(result['status'], 'DRY_RUN')
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(result['payload'], self.plan.payload())
        self.assertFalse(result['can_treat_as_paid'])
        self.assertEqual(result['settlement'], 'UNVERIFIED')

    def test_same_nonce_is_idempotent_and_not_finalized(self) -> None:
        first = self.client.submit(self.plan)
        second = self.client.submit(self.plan)
        self.assertEqual(first['status'], 'SUBMITTED_UNVERIFIED')
        self.assertEqual(first['tx_hash'], second['tx_hash'])
        self.assertEqual(self.faucet.grants, 1)
        self.assertEqual(len(self.transport.calls), 2)
        self.assertFalse(first['can_treat_as_paid'])
        self.assertEqual(first['settlement'], 'UNVERIFIED')
        self.assertEqual(first['address'], self.adapter.address)
        self.assertEqual(first['nonce'], '123')

    def test_duplicate_nonce_different_payload_does_not_pay_twice(self) -> None:
        first = self.client.submit(self.plan)
        self.assertEqual(first['status'], 'SUBMITTED_UNVERIFIED')
        self.assertEqual(self.faucet.grants, 1)
        tampered = replace(self.plan, signature='0x' + '11' * 64)
        with self.assertRaises(ValueError):
            self.faucet.submit(tampered.payload(), GENESIS_HASH)
        result = self.client.submit(tampered)
        self.assertEqual(result['status'], 'UNKNOWN')
        self.assertEqual(self.faucet.grants, 1)
        self.assertFalse(result['can_treat_as_paid'])

    def test_transport_error_is_unknown_and_same_nonce_can_retry(self) -> None:
        flaky = FlakyTransport(self.faucet)
        client = FaucetClient(profile=self.adapter.profile, submit_enabled=True, transport=flaky)
        first = client.submit(self.plan)
        self.assertEqual(first['status'], 'UNKNOWN')
        self.assertEqual(first['can_treat_as_paid'], False)
        self.assertEqual(len(flaky.calls), 1)
        second = client.submit(self.plan)
        self.assertEqual(second['status'], 'SUBMITTED_UNVERIFIED')
        self.assertEqual(self.faucet.grants, 1)
        self.assertEqual(len(flaky.calls), 2)

    def test_refusal_is_not_paid(self) -> None:
        transport = RefusingTransport({'error': 'busy', 'reason': 'faucet_busy'})
        client = FaucetClient(profile=self.adapter.profile, submit_enabled=True, transport=transport)
        result = client.submit(self.plan)
        self.assertEqual(result['status'], 'REFUSED')
        self.assertEqual(result['reason'], 'faucet_busy')
        self.assertFalse(result['can_treat_as_paid'])
        self.assertIsNone(result['tx_hash'])
        self.assertEqual(transport.calls, 1)

    def test_missing_transport_is_misconfigured(self) -> None:
        client = FaucetClient(profile=self.adapter.profile, submit_enabled=True)
        result = client.submit(self.plan)
        self.assertEqual(result['status'], 'MISCONFIGURED')
        self.assertEqual(result['reason'], 'FAUCET_TRANSPORT_REQUIRED')
        self.assertFalse(result['can_treat_as_paid'])


class WalletAdapterTests(unittest.TestCase):
    def test_read_only_balance_does_not_sign(self) -> None:
        signer = MockSigner()
        guard = SignGuard(signer)
        balances = BalanceStub(1234)
        adapter = WalletAdapter(guard, balance_reader=balances)
        self.assertEqual(adapter.read_only_balance(), 1234)
        self.assertEqual(balances.calls, [adapter.address])
        self.assertEqual(guard.calls, 0)

    def test_balance_requires_reader(self) -> None:
        adapter = WalletAdapter(MockSigner())
        with self.assertRaises(RuntimeError):
            adapter.read_only_balance()

    def test_verify_submission_requires_finality(self) -> None:
        signer = MockSigner()
        submission = {
            'status': 'SUBMITTED_UNVERIFIED',
            'tx_hash': '0x' + '11' * 32,
            'address': None,
            'nonce': '123',
        }
        adapter = WalletAdapter(signer, balance_reader=BalanceStub(1000),
                               finality_reader=FinalityStub(False))
        submission['address'] = adapter.address
        unverified = adapter.verify_submission(submission)
        self.assertEqual(unverified['settlement'], 'UNVERIFIED')
        self.assertFalse(unverified['can_treat_as_paid'])
        finalized_adapter = WalletAdapter(signer, balance_reader=BalanceStub(1000),
                                         finality_reader=FinalityStub(True))
        verified = finalized_adapter.verify_submission(submission)
        self.assertEqual(verified['settlement'], 'FINALIZED')
        self.assertTrue(verified['can_treat_as_paid'])
        self.assertEqual(verified['balance_flop'], 1000)

    def test_verify_submission_rejects_wrong_address(self) -> None:
        signer = MockSigner()
        adapter = WalletAdapter(signer, finality_reader=FinalityStub(True))
        submission = {
            'status': 'SUBMITTED_UNVERIFIED',
            'tx_hash': '0x' + '11' * 32,
            'address': '5GCCgshTQCfGkXy6kAkFDW1TZXAdsbCNZJ9Uz2c7ViBnwcVg',
            'nonce': '123',
        }
        result = adapter.verify_submission(submission)
        self.assertFalse(result['can_treat_as_paid'])
        self.assertIn('ADDRESS_MISMATCH', result['error'])

    def test_verify_chain_requires_readers(self) -> None:
        adapter = WalletAdapter(MockSigner())
        config_only = adapter.verify_chain()
        self.assertEqual(config_only['status'], 'CONFIG_ONLY')
        self.assertFalse(config_only['can_execute'])
        verified = adapter.verify_chain(GenesisStub(GENESIS_HASH), RuntimeStub(RUNTIME_SPEC))
        self.assertEqual(verified['status'], 'CHAIN_VERIFIED')
        self.assertFalse(verified['can_execute'])
        mismatch = adapter.verify_chain(GenesisStub('0x' + '0' * 64), RuntimeStub(RUNTIME_SPEC))
        self.assertEqual(mismatch['status'], 'MISMATCH')


class GenesisReaderTests(unittest.TestCase):
    def test_request_shape_and_success(self) -> None:
        calls: list[tuple[str, dict[str, Any], float]] = []

        def transport(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
            calls.append((url, payload, timeout))
            return {'jsonrpc': '2.0', 'id': 1, 'result': GENESIS_HASH}

        reader = JsonRpcGenesisReader(transport=transport)
        self.assertEqual(reader.genesis_hash(), GENESIS_HASH)
        self.assertEqual(calls[0][0], RPC_URL)
        self.assertEqual(calls[0][1]['method'], 'chain_getBlockHash')
        self.assertEqual(calls[0][1]['params'], [0])
        self.assertEqual(calls[0][2], 8.0)

    def test_rejects_error_or_mismatch(self) -> None:
        with self.assertRaises(ValueError):
            JsonRpcGenesisReader(transport=lambda *_: {'jsonrpc': '2.0', 'error': 'x'}).genesis_hash()
        with self.assertRaises(ValueError):
            JsonRpcGenesisReader(
                transport=lambda *_: {'jsonrpc': '2.0', 'result': '0x' + '0' * 64}
            ).genesis_hash()

    def test_profile_mismatch_rejected_before_transport(self) -> None:
        with self.assertRaises(ValueError):
            JsonRpcGenesisReader(profile=replace(TestnetProfile(), network='mainnet'))


if __name__ == '__main__':
    unittest.main()
