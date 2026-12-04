"""Acceptance tests for read-only Testnet direct-session offer discovery.

The default suite uses a deterministic fake chain context and a fake verifier,
so it runs without a wallet, keys or network.  Optional official-SDK tests run
only when FLOP_SDK_PATH points at an installed @flop-labs/sdk; they exercise the
real helper against the live testnet chain but still only read finalized chain
state.
"""

import copy
import inspect
import json
import os
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ops import Store

import flop_offers as offers
from flop_offers import (
    Catalog,
    ChainContext,
    DiscoveryError,
    FakeOfferVerifier,
    GENESIS,
    OfficialOfferVerifier,
    VerifierUnavailable,
    discover_catalog,
    discover_offers,
    encode_offer_message,
    parse_offer_row,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests' / 'fixtures'
NOW = 1796418400  # 2026-12-04T21:06:40Z, after the offer page's 21:03:29Z publication.

DEFAULT_CONTEXT = ChainContext(
    genesis=GENESIS,
    finalized_hash='0x' + '11' * 32,
    finalized_block=792000,
    fee_profile=1,
    fee_status='Ready',
    max_turns=1024,
    verifier='fake-test-double',
)

EXPECTED_FIRST_MESSAGE_HEX = (
    '666c6f702d73657373696f6e2d6f666665722d7634918abd58fb16306b30ef3886514c'
    'faebffecb4de43e82b6f8ec4795c43cfd80001706568efca16e6391061f80a2bcf88'
    'a0625cff3414cbb1dd053794a3bc2ca84e4f8fcb1427199f8eaeaab751b6df123366'
    'a5792d021a695223c2c78e9e2634ce029e248437d0366399774d829c8736392f4f2f'
    '4afd756bbf7b285eacf16de9f3410000dcce86b42ad0000000000000000000040000b'
    '00400000100000001000000541a0c000374260d76ce24c5'
)


def load_page() -> dict:
    return json.loads((FIXTURES / 'offers-real.json').read_text())


def load_catalog(now: float = NOW) -> Catalog:
    class JsonReader:
        def read(self, url: str, timeout: float = offers.TIMEOUT):
            return {
                'body': (FIXTURES / 'models-real.json').read_text(),
                'status': 200,
                'headers': {},
            }

    return discover_catalog(reader=JsonReader(), now=now)


class FakeReader:
    """Minimal Reader: offer pages by offset, catalog payload when supplied."""

    def __init__(self, pages, catalog=None):
        self.pages = pages
        self.catalog = catalog
        self.calls = []

    def read(self, url: str, timeout: float = offers.TIMEOUT):
        self.calls.append(url)
        if 'api.testnet.flop.network/v1/models' in url:
            if self.catalog is None:
                raise AssertionError('unexpected catalog fetch')
            return {
                'body': json.dumps(self.catalog),
                'status': 200,
                'headers': {},
            }
        if 'mailbox.testnet.flop.network/api/session-offers' in url:
            if isinstance(self.pages, dict) and 'data' in self.pages:
                return {'body': json.dumps(self.pages), 'status': 200, 'headers': {}}
            query = parse_qs(urlparse(url).query)
            offset = int(query.get('offset', ['0'])[0])
            if callable(self.pages):
                page = self.pages(offset)
            elif isinstance(self.pages, dict):
                page = self.pages[offset]
            else:
                index = offset // 100
                page = self.pages[min(index, len(self.pages) - 1)]
            return {'body': json.dumps(page), 'status': 200, 'headers': {}}
        raise AssertionError('unexpected URL ' + url)


def one_page(row, *, total=1, offset=0, has_more=False, limit=1):
    return {
        'data': [row],
        'pagination': {'total': total, 'limit': limit, 'offset': offset, 'hasMore': has_more},
    }


def make_result(page, catalog, *, context=None, verifier=None, now=NOW,
                budget_raw=10 ** 27, pages=1, offset=0, **kwargs):
    if verifier is None:
        verifier = FakeOfferVerifier(context or DEFAULT_CONTEXT)
    return discover_offers(
        reader=FakeReader(page),
        catalog=catalog,
        verifier=verifier,
        now=now,
        budget_raw=budget_raw,
        pages=pages,
        offset=offset,
        **kwargs,
    )


class OfferEncodingTests(unittest.TestCase):
    def test_real_first_row_official_preimage_known_answer(self):
        page = load_page()
        offer = parse_offer_row(page['data'][0])
        encoded = encode_offer_message(offer)
        self.assertEqual(encoded.hex(), EXPECTED_FIRST_MESSAGE_HEX)
        self.assertEqual(len(encoded), 195)
        self.assertTrue(encoded.startswith(b'flop-session-offer-v4'))
        self.assertIn(GENESIS[2:], encoded.hex())
        self.assertEqual(offer.miner, page['data'][0]['offer']['miner'])

    def test_round_trip_first_row(self):
        page = load_page()
        offer = parse_offer_row(page['data'][0])
        encoded = encode_offer_message(offer)
        self.assertEqual(len(encoded), 195)
        # Re-encoding the same parsed object must be deterministic.
        self.assertEqual(encode_offer_message(offer).hex(), encoded.hex())


class RealOfferPageTests(unittest.TestCase):
    def test_real_page_is_partial_price_unverified(self):
        page = load_page()
        catalog = load_catalog()
        result = make_result(page, catalog)

        self.assertEqual(result['schema'], 'flop-offer-discovery-v1')
        self.assertEqual(result['status'], 'PARTIAL')
        self.assertEqual(result['offers_received'], 100)
        self.assertEqual(len(result['offers']), 100)
        self.assertEqual(result['offers_verified'], 100)
        self.assertEqual(result['offers_valid'], 0)
        self.assertEqual(result['offers_purchase_ready'], 0)
        self.assertEqual(result['counts']['PRICE_UNVERIFIED'], 100)
        self.assertEqual(result['counts']['VALID'], 0)
        self.assertEqual(sum(result['counts'].values()), 100)

        self.assertEqual(result['coverage']['catalog_status'], 'OK')
        self.assertEqual(result['coverage']['catalog_models'], 2)
        self.assertEqual(result['coverage']['matched_offers'], 46)
        self.assertEqual(result['coverage']['unmatched_offers'], 54)
        self.assertEqual(result['coverage']['unmatched_model_hashes'], 7)
        self.assertEqual(len(result['model_intelligence']['unmatched_model_hashes']), 7)
        self.assertEqual(result['model_intelligence']['coverage']['matched_offers'], 46)
        self.assertEqual(result['model_intelligence']['coverage']['unmatched_offers'], 54)
        self.assertEqual(result['model_intelligence']['coverage']['unmatched_model_hashes'], 7)

        self.assertEqual(result['pagination']['total'], 4050)
        self.assertTrue(result['pagination']['has_more'])
        self.assertEqual(result['pagination']['pages_read'], 1)
        self.assertEqual(result['pagination']['limit'], 100)
        self.assertEqual(result['pagination']['coverage'], 'PAGE_1_OF_MANY')
        self.assertFalse(result['check_complete'])

        self.assertEqual(result['chain']['genesis'], GENESIS)
        self.assertEqual(result['chain']['finalized_block'], 792000)
        self.assertEqual(result['chain']['fee_profile'], 1)
        self.assertEqual(result['chain']['max_turns'], 1024)
        self.assertEqual(result['verifier'], 'fake-test-double')

        for item in result['offers']:
            self.assertEqual(item['status'], 'PRICE_UNVERIFIED')
            self.assertEqual(item['signature'], 'VALID')
            self.assertEqual(item['nonce'], 'UNUSED')
            self.assertEqual(item['price'], 'UNVERIFIED')
            self.assertFalse(item['ready_for_purchase'])
            self.assertEqual(item['execution'], 'EXECUTION_DISABLED')
            self.assertFalse(item['can_execute'])

        plan = result['purchase_plan']
        self.assertEqual(plan['status'], 'BLOCKED_PRICE_UNVERIFIED')
        self.assertIsNone(plan['selected_offer'])
        self.assertEqual(plan['price_basis'], 'UNVERIFIED')
        self.assertEqual(plan['estimated_cost'], 'UNKNOWN')
        self.assertEqual(plan['gaps'], ['TESTNET_PRICE_SOURCE_REQUIRED'])
        self.assertEqual(plan['execution'], 'EXECUTION_DISABLED')
        self.assertFalse(plan['can_execute'])
        self.assertTrue(plan['owner_approval_required'])
        self.assertEqual(len(plan['candidates']), 10)
        for candidate in plan['candidates']:
            self.assertEqual(candidate['status'], 'PRICE_UNVERIFIED')
            self.assertEqual(candidate['estimated_cost'], 'UNKNOWN')

    def test_catalog_price_is_never_treated_as_offer_price(self):
        page = load_page()
        catalog = load_catalog()
        result = make_result(page, catalog)

        catalog_models = {m['model_hash']: m for m in result['model_intelligence']['models']}
        self.assertEqual(len(catalog_models), 2)
        qwen = catalog_models.get('0x' + '4f8f' + '0' * 28)
        if qwen is None:
            qwen = next(iter(catalog_models.values()))
        self.assertTrue(qwen['price_sources'])
        self.assertTrue(all(ps.get('flop_per_gn') is not None for ps in qwen['price_sources']))
        self.assertEqual(qwen['price_status'], 'UNVERIFIED_DEVNET_NOMINAL_EXPIRED')

        self.assertEqual(result['purchase_plan']['price_basis'], 'UNVERIFIED')
        self.assertEqual(result['purchase_plan']['estimated_cost'], 'UNKNOWN')
        self.assertTrue(all(o['price'] == 'UNVERIFIED' for o in result['offers'] if o['offer']))


class RejectionMatrixTests(unittest.TestCase):
    def test_expired_offers(self):
        page = load_page()
        catalog = load_catalog()
        context = ChainContext(
            genesis=GENESIS, finalized_hash='0x' + '11' * 32, finalized_block=793200,
            fee_profile=1, fee_status='Ready', max_turns=1024, verifier='fake-test-double',
        )
        result = make_result(page, catalog, context=context)
        self.assertEqual(result['offers_verified'], 100)
        self.assertEqual(result['offers_valid'], 0)
        self.assertEqual(result['counts']['EXPIRED'], 100)
        self.assertEqual(result['purchase_plan']['status'], 'BLOCKED_NO_CANDIDATES')
        self.assertEqual(result['purchase_plan']['gaps'], ['NO_CANDIDATES'])
        for item in result['offers']:
            self.assertEqual(item['status'], 'EXPIRED')

    def test_wrong_miner(self):
        page = load_page()
        catalog = load_catalog()
        expected_miner = page['data'][0]['offer']['miner']
        result = make_result(page, catalog, expected_miner=expected_miner)
        self.assertEqual(result['offers_verified'], 100)
        self.assertEqual(result['counts']['WRONG_MINER'], 99)
        self.assertEqual(result['counts']['PRICE_UNVERIFIED'], 1)
        self.assertEqual(result['purchase_plan']['status'], 'BLOCKED_PRICE_UNVERIFIED')
        self.assertTrue(any(o['status'] == 'WRONG_MINER' for o in result['offers']))

    def test_wrong_model(self):
        page = load_page()
        catalog = load_catalog()
        expected_model = '0x' + '1a52' + '0' * 28  # catalog-only model, absent from page 1
        result = make_result(page, catalog, expected_model_hash=expected_model)
        self.assertEqual(result['offers_verified'], 100)
        self.assertEqual(result['counts']['WRONG_MODEL'], 100)
        self.assertEqual(result['purchase_plan']['status'], 'BLOCKED_NO_CANDIDATES')
        self.assertTrue(all(o['status'] == 'WRONG_MODEL' for o in result['offers']))

    def test_unsupported_precision(self):
        page = load_page()
        catalog = load_catalog()
        row = copy.deepcopy(page['data'][0])
        row['offer']['precision'] = 6
        result = make_result(one_page(row), catalog)
        self.assertEqual(result['offers_verified'], 1)
        self.assertEqual(result['offers_valid'], 0)
        self.assertEqual(result['counts']['UNSUPPORTED_PRECISION'], 1)
        self.assertEqual(result['offers'][0]['status'], 'UNSUPPORTED_PRECISION')
        self.assertEqual(result['purchase_plan']['status'], 'BLOCKED_NO_CANDIDATES')

    def test_invalid_escrow(self):
        page = load_page()
        catalog = load_catalog()
        row = copy.deepcopy(page['data'][0])
        row['offer']['minEscrow'] = -1
        result = make_result(one_page(row), catalog)
        self.assertEqual(result['offers_verified'], 1)
        self.assertEqual(result['offers_valid'], 0)
        self.assertEqual(result['counts']['INVALID_ESCROW'], 1)
        self.assertIsNone(result['offers'][0]['offer'])
        self.assertEqual(result['offers'][0]['status'], 'INVALID_ESCROW')
        self.assertEqual(result['purchase_plan']['status'], 'BLOCKED_NO_CANDIDATES')

    def test_invalid_signature(self):
        page = load_page()
        catalog = load_catalog()
        verifier = FakeOfferVerifier(DEFAULT_CONTEXT, signature=False)
        result = make_result(page, catalog, verifier=verifier)
        self.assertEqual(result['offers_verified'], 100)
        self.assertEqual(result['offers_valid'], 0)
        self.assertEqual(result['counts']['INVALID_SIGNATURE'], 100)
        self.assertEqual(result['purchase_plan']['status'], 'BLOCKED_NO_CANDIDATES')
        self.assertTrue(all(o['status'] == 'INVALID_SIGNATURE' for o in result['offers']))

    def test_nonce_replay(self):
        page = load_page()
        catalog = load_catalog()
        verifier = FakeOfferVerifier(DEFAULT_CONTEXT, nonce_used=True)
        result = make_result(page, catalog, verifier=verifier)
        self.assertEqual(result['offers_verified'], 100)
        self.assertEqual(result['counts']['UNKNOWN'], 100)
        reasons = {r for o in result['offers'] for r in o['reasons']}
        self.assertIn('OFFER_NONCE_ALREADY_USED', reasons)
        self.assertEqual(result['purchase_plan']['status'], 'BLOCKED_NO_CANDIDATES')

    def test_nonce_check_unavailable(self):
        page = load_page()
        catalog = load_catalog()
        verifier = FakeOfferVerifier(DEFAULT_CONTEXT, nonce_error='QUERY_FAILED')
        result = make_result(page, catalog, verifier=verifier)
        self.assertEqual(result['counts']['UNKNOWN'], 100)
        reasons = {r for o in result['offers'] for r in o['reasons']}
        self.assertIn('NONCE_CHECK_UNAVAILABLE', reasons)

    def test_wrong_genesis(self):
        page = load_page()
        catalog = load_catalog()
        context = ChainContext(
            genesis='0x' + '00' * 32,
            finalized_hash='0x' + '11' * 32, finalized_block=792000,
            fee_profile=1, fee_status='Ready', max_turns=1024,
            verifier='fake-test-double',
        )
        result = make_result(page, catalog, context=context)
        self.assertEqual(result['status'], 'WRONG_GENESIS')
        self.assertEqual(result['offers'], [])
        self.assertFalse(result['check_complete'])

    def test_verifier_unavailable(self):
        page = load_page()
        catalog = load_catalog()

        class RaisingVerifier:
            def context(self):
                raise VerifierUnavailable('NO_HELPER')

            def assess(self, candidate_offers):
                raise VerifierUnavailable('NO_HELPER')

        result = discover_offers(
            reader=FakeReader(page), catalog=catalog, verifier=RaisingVerifier(),
            now=NOW, budget_raw=10 ** 27, pages=1, offset=0,
        )
        self.assertEqual(result['status'], 'VERIFIER_UNAVAILABLE')
        self.assertEqual(result['offers'], [])
        self.assertFalse(result['check_complete'])


class PaginationAndTransportTests(unittest.TestCase):
    def test_full_pagination(self):
        page = load_page()
        catalog = load_catalog()
        rows = []
        for i in range(250):
            row = copy.deepcopy(page['data'][0])
            row['offer']['nonce'] = str(10 ** 18 + i)
            row['offer']['expiry'] = '793172'
            rows.append(row)
        pages = []
        for index in range(3):
            chunk = rows[index * 100:(index + 1) * 100]
            pages.append({
                'data': chunk,
                'pagination': {
                    'total': 250, 'limit': 100, 'offset': index * 100,
                    'hasMore': index < 2,
                },
            })

        result = make_result(pages, catalog, pages=3, offset=0)
        self.assertEqual(result['offers_received'], 250)
        self.assertEqual(len(result['offers']), 250)
        self.assertEqual(result['offers_verified'], 250)
        self.assertEqual(result['pagination']['total'], 250)
        self.assertFalse(result['pagination']['has_more'])
        self.assertEqual(result['pagination']['pages_read'], 3)
        self.assertEqual(result['pagination']['coverage'], 'COMPLETE')
        self.assertTrue(result['check_complete'])
        self.assertEqual(result['status'], 'OK')
        self.assertEqual(result['counts']['PRICE_UNVERIFIED'], 250)
        self.assertEqual(result['purchase_plan']['status'], 'BLOCKED_PRICE_UNVERIFIED')

    def test_empty_page_is_not_an_error(self):
        page = {
            'data': [],
            'pagination': {'total': 0, 'limit': 100, 'offset': 0, 'hasMore': False},
        }
        catalog = load_catalog()
        result = make_result(page, catalog)
        self.assertEqual(result['status'], 'OK')
        self.assertEqual(result['offers'], [])
        self.assertEqual(result['offers_received'], 0)
        self.assertTrue(result['check_complete'])
        self.assertEqual(result['purchase_plan']['status'], 'BLOCKED_NO_CANDIDATES')

    def test_http_404_is_endpoint_unsupported_not_no_offers(self):
        page = load_page()
        catalog = load_catalog()

        class BoomReader:
            def read(self, url, timeout=offers.TIMEOUT):
                raise DiscoveryError('HTTP_ERROR', 404)

        result = discover_offers(
            reader=BoomReader(), catalog=catalog, verifier=FakeOfferVerifier(DEFAULT_CONTEXT),
            now=NOW, budget_raw=10 ** 27, pages=1, offset=0,
        )
        self.assertEqual(result['status'], 'ENDPOINT_UNSUPPORTED')
        self.assertEqual(result['offers'], [])
        self.assertFalse(result['check_complete'])
        self.assertEqual(result['error']['http_status'], 404)

    def test_http_500_is_unavailable(self):
        page = load_page()
        catalog = load_catalog()

        class BoomReader:
            def read(self, url, timeout=offers.TIMEOUT):
                raise DiscoveryError('HTTP_ERROR', 500)

        result = discover_offers(
            reader=BoomReader(), catalog=catalog, verifier=FakeOfferVerifier(DEFAULT_CONTEXT),
            now=NOW, budget_raw=10 ** 27, pages=1, offset=0,
        )
        self.assertEqual(result['status'], 'UNAVAILABLE')
        self.assertEqual(result['offers'], [])
        self.assertFalse(result['check_complete'])

    def test_invalid_json_is_schema_invalid(self):
        catalog = load_catalog()

        class JunkReader:
            def read(self, url, timeout=offers.TIMEOUT):
                return {'body': '<html>not json</html>', 'status': 200, 'headers': {}}

        result = discover_offers(
            reader=JunkReader(), catalog=catalog, verifier=FakeOfferVerifier(DEFAULT_CONTEXT),
            now=NOW, budget_raw=10 ** 27, pages=1, offset=0,
        )
        self.assertEqual(result['status'], 'SCHEMA_INVALID')
        self.assertEqual(result['offers'], [])
        self.assertFalse(result['check_complete'])


class CatalogTests(unittest.TestCase):
    def test_catalog_is_metadata_only(self):
        catalog = load_catalog()
        self.assertEqual(catalog.status, 'OK')
        self.assertEqual(catalog.coverage, 'RETURNED_PAGE')
        self.assertEqual(len(catalog.models), 2)
        qwen = next(m for m in catalog.models if '4f8f' in m.model_hash)
        self.assertIn('Qwen3-14B', qwen.as_dict().get('registry_model', ''))
        self.assertEqual(qwen.price_status, 'UNVERIFIED_DEVNET_NOMINAL_EXPIRED')
        self.assertTrue(qwen.price_sources)
        self.assertTrue(qwen.as_dict()['model_id'].startswith('qwen/qwen3-14b'))


class PricedForwardOfferTests(unittest.TestCase):
    def _forward_page(self):
        page = load_page()
        row = copy.deepcopy(page['data'][0])
        row['offer'].pop('feeProfile', None)
        row['offer']['nonce'] = '123456789012345678901234567890'
        row['offer']['minEscrow'] = '1000000000000000000'
        row['offer']['maxTurns'] = 8
        row['offer']['forward'] = {
            'startBlock': 793000,
            'endBlock': 793010,
            'durationSeconds': 10,
            'quotaTotal': '1000',
            'pricePerGn': '1000',
            'bond': '1000000000000000000',
            'backup': None,
        }
        return one_page(row, total=1, limit=1)

    def test_signed_forward_offer_is_planned_not_executed(self):
        page = load_page()
        catalog = load_catalog()
        context = ChainContext(
            genesis=GENESIS, finalized_hash='0x' + '11' * 32, finalized_block=792000,
            fee_profile=None, fee_status='Ready', max_turns=1024,
            verifier='fake-test-double',
        )
        verifier = FakeOfferVerifier(context)
        result = make_result(self._forward_page(), catalog, context=context, verifier=verifier)

        self.assertEqual(result['status'], 'OK')
        self.assertEqual(result['offers_verified'], 1)
        self.assertEqual(result['offers_valid'], 1)
        self.assertEqual(result['counts']['VALID'], 1)
        offer = result['offers'][0]['offer']
        self.assertEqual(result['offers'][0]['price'], 'OFFER_FIELD_FORWARD')
        self.assertEqual(str(offer['forward']['quotaTotal']), '1000')
        self.assertEqual(str(offer['forward']['pricePerGn']), '1000')
        self.assertTrue(result['offers'][0]['ready_for_purchase'])

        plan = result['purchase_plan']
        self.assertEqual(plan['status'], 'PLAN_ONLY')
        self.assertIsNotNone(plan['selected_offer'])
        self.assertEqual(plan['selected_offer']['contract_payment'], 1000000)
        self.assertEqual(plan['price_basis'], 'OFFER_FIELD_FORWARD')
        self.assertEqual(plan['estimated_cost'], 1000000)
        self.assertEqual(plan['execution'], 'EXECUTION_DISABLED')
        self.assertFalse(plan['can_execute'])
        self.assertTrue(plan['owner_approval_required'])
        self.assertEqual(plan['gaps'], [])

    def test_forward_offer_encoding_v3(self):
        page = load_page()
        row = copy.deepcopy(page['data'][0])
        row['offer'].pop('feeProfile', None)
        row['offer']['forward'] = {
            'startBlock': 793000, 'endBlock': 793010, 'durationSeconds': 10,
            'quotaTotal': '1000', 'pricePerGn': '1000',
            'bond': '1000000000000000000', 'backup': None,
        }
        offer = parse_offer_row(row)
        encoded = encode_offer_message(offer)
        self.assertTrue(encoded.startswith(b'flop-session-offer-v3'))
        self.assertGreater(len(encoded), 195)


class StoreAndSurfaceTests(unittest.TestCase):
    def test_discovery_recorded_in_existing_store(self):
        page = load_page()
        catalog = load_catalog()
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'state.sqlite', create=True)
            result = make_result(page, catalog, store=store)
            self.assertTrue(result['history']['recorded'])
            rows = store.db.execute(
                "SELECT kind FROM events WHERE kind='gateway_offer_discovery'"
            ).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(store.diagnose()['sqlite'], 'ok')
            self.assertGreaterEqual(store.diagnose()['events_verified'], 1)
            store.close()

    def test_no_execution_surface_in_discovery_api(self):
        page = load_page()
        catalog = load_catalog()
        params = set(inspect.signature(discover_offers).parameters)
        forbidden = {'wallet', 'signer', 'private_key', 'seed', 'execute', 'open_session',
                     'send', 'buy', 'purchase'}
        self.assertFalse(params & forbidden)
        result = make_result(page, catalog)
        self.assertEqual(result['execution'], 'EXECUTION_DISABLED')
        self.assertFalse(result['can_execute'])
        self.assertEqual(result['purchase_plan']['execution'], 'EXECUTION_DISABLED')
        self.assertFalse(result['purchase_plan']['can_execute'])


class OfficialSdkTests(unittest.TestCase):
    def test_real_page_verified_with_official_sdk_if_available(self):
        sdk_path = os.environ.get('FLOP_SDK_PATH')
        if not sdk_path or not (Path(sdk_path) / 'node_modules' / '@flop-labs' / 'sdk').exists():
            self.skipTest('FLOP_SDK_PATH/@flop-labs/sdk not available; skipping live chain check')
        page = load_page()
        catalog = load_catalog()
        verifier = OfficialOfferVerifier(
            node_path=os.path.join(sdk_path, 'node_modules'),
        )
        result = discover_offers(
            reader=FakeReader(page), catalog=catalog, verifier=verifier,
            now=NOW, budget_raw=10 ** 27, pages=1, offset=0,
        )
        self.assertEqual(result['chain']['genesis'], GENESIS)
        self.assertEqual(result['offers_received'], 100)
        self.assertEqual(len(result['offers']), 100)
        self.assertEqual(sum(result['counts'].values()), 100)
        for item in result['offers']:
            if item['offer'] is not None:
                self.assertEqual(item['signature'], 'VALID')


if __name__ == '__main__':
    unittest.main()