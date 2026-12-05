# FLOP Testnet Offer Discovery, Verification and Purchase Planning

Date: 2026-12-05
Status: READY FOR READ-ONLY DISCOVERY, VERIFICATION AND PLANNING
Execution: `EXECUTION_DISABLED` — no wallet, no signer key, no faucet, no purchase,
no session opening, no settlement.

> 2026-12-05 live correction (supersedes the catalog-unavailable result below):
> the official catalog route is
> `https://gateway.testnet.flop.network/v1/models` (the old
> `api.testnet.flop.network/v1/models?network=testnet` URL was wrong), and the
> official helper now uses `connectFlopApi` with a 15 s readiness bound and a
> genesis pin instead of the unbounded `connectToFlopNetwork`. The live catalog
> is `CATALOG_AVAILABLE` (9 models, 1191 price sources, 200/200 sampled offers
> matched); the live verified run is documented in
> `LIVE_DISCOVERY_2026-12-05.md`. The old URL/status and the unbounded helper
> are historical and should not be used for a new run.

## 1. Scope

This layer implements the read-only half of the consumer agent:

1. discover direct-session offers from the official Testnet indexer;
2. read the model catalog (metadata only);
3. parse, validate and de-duplicate offer rows;
4. verify miner signatures and offer nonces with the official
   `@flop-labs/sdk` + `@polkadot/util-crypto` helper (Sr25519, chain context);
5. classify each offer into an explicit rejection/valid state;
6. build model intelligence without treating catalog prices as offer prices;
7. produce a budget-checked, owner-approval-gated purchase plan;
8. record one `gateway_offer_discovery` event in the existing `Store`.

It does not implement a second ledger, a second executor, wallet creation, key
generation, faucet claims, session opening, inference purchase, result retrieval
or settlement.  The purchase plan is plan-only; the execution surface is absent
by design until an owner-approved signer and a separate explicit execution path
exist.

## 2. Pipeline

```
indexer page(s) -> strict JSON/schema -> parse offer -> dedupe by offer_id
   -> verifier.context() (genesis, finalized block/hash, fee profile, max turns)
   -> verifier.assess(offers) (Sr25519 signature + used-offer-nonce)
   -> per-offer classification (VALID/EXPIRED/INVALID_SIGNATURE/...)
   -> catalog model map (metadata, no price confirmation)
   -> model intelligence (offer counts, min/max escrow, matched/unmatched hashes)
   -> budget/escrow/owner-approval plan
   -> Store event (one append-only event, no second ledger)
```

The default discovery read is bounded: `MAX_ROWS = 100`, `MAX_PAGES = 1`
(page 1 of the indexer).  The result reports `PARTIAL` / `PAGE_1_OF_MANY` and
`check_complete = false` when more pages exist.  The caller may pass `pages=N`
for a larger read-only window; the response always reports the pagination
state, never a silent “complete” for a partial read.

Data sources (all read-only):

- indexer: `https://mailbox.testnet.flop.network/api/session-offers`
- catalog: `https://api.testnet.flop.network/v1/models?network=testnet`
- chain: `wss://testnet.flop.network` through the official SDK helper

The official helper is `tools/flop_offer_helper.js`.  It uses
`@polkadot/util-crypto` `sr25519Verify`/`decodeAddress` and
`@flop-labs/sdk` `connectToFlopNetwork('testnet')`.  It sends the already
encoded official offer preimage plus the public miner SS58, nonce and 64-byte
signature; it does not implement its own cryptography.  It performs no writes,
keys or faucet calls.

## 3. Classification matrix

| Status | Meaning | Enters purchase plan? |
|---|---|---|
| `VALID` | signed, unexpired, matching miner/model/precision, capacity/escrow within budget | candidate only; still plan-only |
| `EXPIRED` | expiry <= finalized block | no |
| `INVALID_SIGNATURE` | Sr25519 verification failed | no |
| `WRONG_GENESIS` | chain genesis mismatch | no, whole run fails closed |
| `WRONG_MINER` | does not match the requested miner filter | no |
| `WRONG_MODEL` | does not match the requested model hash | no |
| `UNSUPPORTED_PRECISION` | precision outside 0–5 or not the requested precision | no |
| `INSUFFICIENT_CAPACITY` | min escrow or budget exceeds the available amount | no |
| `PRICE_UNVERIFIED` | signed, but no signed offer price is present | no |
| `INVALID_ESCROW` | malformed/non-numeric/min-escrow parse error | no |
| `UNKNOWN` | nonce query unavailable, nonce already used, max turns > runtime, stale or other unresolved reason | no |

`PRICE_UNVERIFIED` is the important Testnet state for the current snapshot:
the offers are validly signed, but they carry no offer-side price.  Catalog
`x-flop.price_sources` are metadata (devnet nominal / expired), never a
confirmed Testnet price.  The plan therefore reports
`price_basis = UNVERIFIED` and `estimated_cost = UNKNOWN` rather than inventing
a price.

### Plan comparison, owner approval and recovery

`purchase_plan` now has an explicit comparison, recommendation and approval
gate:

- `comparison`: the top 10 candidates with `rank`, model status, precision,
  escrow, turns/duration/capacity/expiry, price status, `estimated_cost`,
  `ready_for_purchase` and `purchase_ready`.
- `recommended_offer_id`: the selected affordable signed forward offer when one
  exists, otherwise the best non-price candidate.  For an unpriced page the
  recommendation is a comparison aid only; `purchase_ready` is false and
  `selected_offer` is null.
- `recommendation_basis`: the deterministic ranking basis (model match, lower
  escrow, higher turns/duration/capacity, later expiry; no price assumed).
- `owner_approval`: `{required: true, status: "PENDING", approved: false,
  approval_id, scope: "PLAN_ONLY_NO_EXECUTION"}`.  The `approval_id` is a
  SHA-256 binding of the plan status, recommended/selected offer, budget,
  finalized block and candidate IDs.  It is a plan-binding record, not an
  execution permission; the plan remains `EXECUTION_DISABLED` /
  `can_execute: false`.
- `selected_offer` is populated only for an affordable signed forward offer
  with an exact contract payment; the plan is still plan-only.

For restart/history, `load_offer_discovery(store, limit=1)` reads the newest
`gateway_offer_discovery` events from the existing append-only `Store`.  The
caller should also call `store.diagnose()` to verify the hash chain.  The job
entry point `jobs.discover_offers(reader, store, ...)` runs the same pipeline,
records the full `gateway_offer_discovery` event plus a compact
`discovery_decision` summary for the existing mission/ops flow, and returns the
full result.  It does not add a second ledger or executor.

## 4. Live read-only run (2026-12-05)

Command shape: `discover_offers(verifier=OfficialOfferVerifier(...), pages=1, offset=0,
budget_raw=10**27)`, official SDK helper against the live Testnet, no wallet/keys.

Observed:

- offers received/verified: **100 / 100**
- valid: **0**; purchase-ready: **0**
- invalid signature: **0**; expired: **0**; unknown: **0**
- price-unverified: **100** (real current offers, validly signed, no offer price)
- chain: genesis `0x918abd58…cfd800`, finalized block **795381**, fee profile
  **1 / Ready**, max turns **1024**
- pagination: total **3839**, page 1 of many, `check_complete=false`
- catalog: **UNAVAILABLE** at that moment (read-only fetch failed), so model
  matching shows 0 matched / 100 unmatched; the offer verification still passed
- plan: `BLOCKED_PRICE_UNVERIFIED`, `price_basis=UNVERIFIED`,
  `estimated_cost=UNKNOWN`, execution disabled; `recommended_offer_id` points
  at the best non-price candidate, `comparison` is ranked, and
  `owner_approval` is `PENDING` / not approved; `selected_offer` is null.

This is the strongest evidence of the pipeline: live current offers were fetched,
all 100 official signatures verified, and the fail-closed plan correctly refused
to invent a price or execute.

## 5. Offline fixture run (deterministic)

`tests/fixtures/offers-real.json` is a page-1 snapshot from the same indexer
(100 rows, total 4050, published 2026-12-04T21:03:18–29Z).  With a fake chain
context at finalized block 792000, fee 1 and max turns 1024, the run reports:

- 100 received / 100 verified / 0 valid / 0 purchase-ready
- 100 `PRICE_UNVERIFIED`; 46 offers matched to the 2-model catalog, 54 unmatched,
  7 unmatched model hashes
- pagination: total 4050, page 1 of many, `check_complete=false`
- plan: `BLOCKED_PRICE_UNVERIFIED`, estimated cost `UNKNOWN`
- catalog: `OK`, 2 models; catalog price sources are not used as offer prices

The official SDK re-run of the same fixture against the live chain (2026-12-05)
reported: finalized block 795236, fee 1 / Ready, max turns 1024,
**100/100 signatures valid**, 0 invalid signatures, 98 `EXPIRED` and
2 `UNKNOWN` with reason `OFFER_NONCE_ALREADY_USED`, 0 valid, 0 purchase-ready.
The fixture is a 2026-12-04 snapshot, so its expiries are behind the live block;
that is expected and is exactly why the classifier reports expiry instead of
accepting a signature alone.

## 6. Tests and commands

New tests: `tests/test_flop_offers.py` (28 tests) covering the known official
preimage, the real page, the rejection matrix (expired/wrong miner/wrong model/
precision/escrow/signature/nonce replay/nonce error/wrong genesis/verifier
unavailable), pagination, empty page, HTTP 404/500, invalid JSON, catalog
metadata, plan-only forward offers, plan comparison/recommendation/owner
approval, restart reload via `load_offer_discovery`, the `jobs.discover_offers`
decision record, Store history and the absence of an execution surface.

Default suite (no network/keys):

```bash
python -m unittest discover -s tests
# Ran 211 tests ... OK (skipped=2)
```

Official-SDK live check (requires `@flop-labs/sdk` 0.15.0 and `node`):

```bash
FLOP_SDK_PATH="/path/to/flop-sdk" \
  python -m unittest tests.test_flop_offers.OfficialSdkTests \
      -v
# test_real_page_verified_with_official_sdk_if_available ... OK
```

The official test takes roughly 50–60 seconds because it queries the used-offer
nonce for each of the 100 offers through the official chain.  The live page-1
run above used the same helper and completed in about 56 seconds.

## 7. Limitations and next steps

- Execution, session opening, inference, result retrieval and settlement are
  intentionally not implemented here.  They require an owner-approved signer,
  the first Testnet FLOP, and a separate explicit execution path with its own
  budget/lease/fencing/outbox controls.  This layer stops at a plan.
- The default read is page 1 only (`MAX_PAGES=1`); the live total was 3839
  offers, so a full sweep requires an explicit larger `pages` value and should
  be treated as a larger read-only cost.
- The live catalog fetch was unavailable during the 2026-12-05 run; the catalog
  parser, fixture and model-intelligence paths are tested offline.  A retry or
  a documented catalog fallback is the next operational step.
- The official helper queries one nonce per offer; for large sweeps, batch or
  cache nonce reads would reduce the ~50–60 s per 100-offer run.
- The plan does not open a session, spend FLOP, or write an execution order.
  Any future execution path must reuse the existing `Store`/outbox/recovery
  primitives, not add a second ledger or executor.