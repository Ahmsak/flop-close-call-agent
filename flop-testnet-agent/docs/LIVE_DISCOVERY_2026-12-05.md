# FLOP Testnet — Live Discovery, Price and Catalog Findings (2026-12-05)

Scope: read-only discovery/verification and plan-only preparation for the
existing `flop-close-call-agent` development worktree on branch
`codex/wallet-integration-preparation`, based on published checkpoint
`0dcc088`. This report supersedes the older "catalog unavailable" note in
`OFFER_DISCOVERY_2026-12-05.md`; it does not replace that file's history.

Execution mode for every run below: `EXECUTION_DISABLED`, `can_execute: false`.
No wallet, key, seed, faucet claim, session open, purchase, settlement or real
Telegram send was performed. The only external calls are read-only public
indexer/catalog HTTP and finalized-chain RPC reads through the official SDK
helper.

## 1. Corrections made in this iteration

1. **Catalog endpoint.** The previous URL
   `https://api.testnet.flop.network/v1/models?network=testnet` was not the
   official catalog route. The SDK's `fetchCatalog(gateway, ...)` uses
   `<gateway>/v1/models`; for Testnet that is
   `https://gateway.testnet.flop.network/v1/models`. The code now uses the
   gateway URL and no synthetic `network` query. The old endpoint was the cause
   of the prior `CATALOG_UNAVAILABLE` result.
2. **Official helper readiness bound.** The helper previously used
   `connectToFlopNetwork('testnet')`, which has no overall readiness bound and
   can hang. It now uses the SDK's `connectFlopApi(
   NETWORK_ENDPOINTS.testnet, ..., expectedGenesisHash=GENESIS, timeoutMs=15000)`,
   so a wrong genesis or an unreachable RPC fails closed in 15 seconds instead
   of hanging. The live run succeeded.
3. **Catalog diagnostics.** `Catalog` now carries an explicit `diagnostic`:
   `CATALOG_AVAILABLE`, `CATALOG_EMPTY`, `CATALOG_INVALID` or
   `CATALOG_UNAVAILABLE`, in addition to the internal `status`. The four paths
   are covered by unit tests.
4. **Plan evidence and non-purchase semantics.** Plan candidates and the
   selected offer now include signed-offer evidence (`offer_id`, miner, nonce,
   signature, exact message hex, encoding), price evidence (signed forward
   price vs catalog metadata), `max_spend_raw`, `escrow_requirement_raw`,
   `escrow_min_raw`, model/precision, expiry, nonce, network and genesis.
   The plan has `recommendation_is_purchase_permission: false`,
   `purchase_permission: false`, and owner approval has
   `approval_kind: PLAN_BINDING_ONLY`,
   `approval_is_confirmation: false`, `confirmation: null`,
   `signature: null`, `verified: false`. The `approval_id` is a plan-binding
   hash, not an owner confirmation.
5. **Report preparation.** `report_offer_discovery(result)` is a pure
   formatting/preparation function. It returns a `PENDING` Telegram draft with
   `delivery: NOT_ATTEMPTED`, `send_attempted: false`, `grant_required: true`,
   and the required diagnostics. It does not call the outbox sender. A real
   send still requires the existing owner-gated `Durable` task/grant flow.
6. **Restart read path.** `load_offer_discovery` only reads existing
   `gateway_offer_discovery` events; it does not write. `jobs.discover_offers`
   records the full `gateway_offer_discovery` event plus a compact
   `discovery_decision` summary in the existing store; the summary now includes
   `price_basis_detail`, `price_source` and `catalog_diagnostic`.

## 2. Live verified sample (pages 1–2)

Command shape: `discover_offers(pages=2, offset=0, limit=100,
budget_raw=10**27, verifier=OfficialOfferVerifier(...), catalog=live)`,
with the official helper against the live Testnet. The run was read-only:
`store=None`, so no event was written to any ledger. The full 81.7 MB response
was retained outside the repository; the committed compact summary is
`LIVE_DISCOVERY_2026-12-05.json`.

| Diagnostic | Result |
|---|---|
| Status / coverage | `PARTIAL` / `PAGE_1_OF_MANY` |
| Pages fetched / limit | 2 / 100 |
| Indexer total at run time | 3576 |
| `has_more` | true |
| Offers received / unique / verified | 200 / 200 / 200 |
| Malformed records | 0 |
| Duplicate rows | 0 |
| Signatures checked / valid / invalid | 200 / 200 / 0 |
| Nonce used / unavailable | 0 / 0 |
| Expired / wrong genesis / unknown status | 0 / 0 / 0 |
| Catalog diagnostic | `CATALOG_AVAILABLE` |
| Catalog models / matched / unmatched offers | 9 / 200 / 0 |
| Catalog price sources (all models) | 1191 |
| Forward offers / signed offer prices | 0 / 0 |
| Spot offers / `PRICE_UNVERIFIED` | 200 / 200 |
| Catalog-metadata-only price evidence | 200 |
| Purchase-ready offers / candidates | 0 / 0 |
| Plan status | `BLOCKED_PRICE_UNVERIFIED` |
| Plan price source / basis detail | `NONE_OR_CATALOG_METADATA_ONLY` / `UNVERIFIED_NO_SIGNED_OFFER_PRICE` |
| Plan gaps | `TESTNET_PRICE_SOURCE_REQUIRED` |
| Selected offer / estimated cost | none / `UNKNOWN` |
| Owner approval | `PENDING`, `approved=false`, not a confirmation |
| Finalized block / fee profile / max turns | 806089 / 1 / 1024 |
| Genesis | `0x918abd58fb16306b30ef3886514cfaebffecb4de43e82b6f8ec4795c43cfd800` |
| Indexer request pages / elapsed | 2 / 95.88 s |
| History | `NO_STORE` (read-only; no event written) |

The exact Telegram draft text is in `LIVE_DISCOVERY_2026-12-05.json`. Its key
lines:

```text
Status: PARTIAL | Catalog: CATALOG_AVAILABLE | Execution: EXECUTION_DISABLED
Gateways: 1 offer indexer | Catalog sources: 1
Offers received: 200 | unique: 200 | verified: 200 | malformed: 0
Signatures: checked 200 | valid 200 | invalid 0
Expired: 0 | used nonces: 0 | nonce unavailable: 0 | wrong genesis: 0 | unknown status: 0
Prices: confirmed 0 | unverified 200 | catalog metadata only: 200
Models: matched 200 | unmatched 0 | catalog models 9
Purchase candidates: 0 | selected: NONE
Plan: BLOCKED_PRICE_UNVERIFIED | price source: NONE_OR_CATALOG_METADATA_ONLY
Gaps: TESTNET_PRICE_SOURCE_REQUIRED
Recommendation: 384bcf35f6dafec563ff4d54 (not a purchase permission)
Pages: 2/2 | total: 3576 | has_more: True | coverage: PAGE_1_OF_MANY
Duplicates: 0 | Check complete: False
No wallet, signer, faucet, session, purchase, settlement or execution; no Telegram message sent.
```

### Secondary 10-page metadata probe (not a signature-verified full sweep)

A separate metadata-only probe fetched 10 indexer pages (1000 rows) with the
same `limit=100` and offset pagination. It found 872 unique offers, 128
duplicates caused by the live indexer's shifting offsets/new entries, 0
malformed records, 0 forward offers and 872 spot offers. It then received
`HTTP 503 Service Unavailable` on page 11 and was stopped rather than hammering
the indexer. This probe did **not** verify signatures and is not mixed into the
200-offer verified statistics above. It is a separate data point: no forward
offer appeared in the first 872 unique live metadata rows. The primary
verified sample remains pages 1–2 (200 offers, 200 valid signatures, 0 forward).
A full sweep is the next operational step when the indexer is healthy, but it is
not required to establish the current price blocker.

## 3. Price discovery: what the protocol actually says

The previous "catalog price is not offer price" conclusion was investigated
against the current `@flop-labs/sdk` 0.15.0 source and the official offer
encoding, not assumed.

### 3.1 Spot offers have no signed per-GN price

The SDK's `SessionOffer`/spot offer object contains model identity, precision,
enclave key, `minEscrow`, SLA (`maxTurns`, `maxDuration`, `reattestEvery`),
`capacityHint`, `expiry`, `nonce`, and an optional `forward`. It has **no
price field**. The signed spot preimage binds the miner, model hash, precision,
enclave key, `minEscrow`, SLA, expiry and nonce. `minEscrow` is escrow/collateral,
not the inference price. A spot offer therefore has no signed per-GN amount to
check against the miner's signature; its price is a metering/fee question, not
a single offer field.

### 3.2 Forward offers carry the only signed per-GN price

A forward offer carries `forward: {startBlock, endBlock, durationSeconds,
quotaTotal, pricePerGn, bond, backup}`. The signed preimage includes the forward
fields. The contract payment is exactly:

```text
contract_payment = quotaTotal * pricePerGn
```

The SDK's `openChannelWithOffer` requires the opening escrow to equal the
contract payment for a forward offer; `minEscrow` remains the offer's minimum
escrow. The `bond` is the forward bond, not the buyer's inference price. If the
forward fields are changed after signing, the signed preimage changes and the
old miner signature no longer verifies; a substituted price is therefore
rejected by signature verification, not by a separate price field.

The code now encodes this in `price_evidence`:
`SIGNED_OFFER_FORWARD_PRICE` with the signed forward, `contract_payment`, and
an explicit note that `minEscrow` is not the price. The plan sets
`max_spend_raw = contract_payment`, `escrow_requirement_raw = contract_payment`
for a forward, and `max_spend_raw = None` for a spot offer.

### 3.3 Catalog `x-flop.price_sources` are metering/fee metadata

The live catalog (`gateway.testnet.flop.network/v1/models`) returned 9 models
and 1191 per-miner/per-model price sources. Each source contains:
`miner_address`, `source` (for example `testnet-no-usd-value`), `effective_at`,
`expires_at`, `flop_per_gn`, `gn_per_prompt_token`,
`gn_per_completion_token`, `flop_usd`, `rounding`, `is_devnet_nominal`,
`is_expired`, and `trust: CATALOG_METADATA_NOT_OFFER`.

The live sample source was:
`flop_per_gn = 0.00000002`, `gn_per_prompt_token = 30`,
`gn_per_completion_token = 30`, `flop_usd = 0`,
`source = testnet-no-usd-value`, effective/expires a 2-minute window,
`is_devnet_nominal = false`, `is_expired = false` at fetch time.

These are **not** part of the miner's signed spot offer. The SDK's
`directModelFromCatalog` requires a unique effective price source for the
specific miner/model and uses the token rates (`gn_per_prompt_token`,
`gn_per_completion_token`) with `worstCaseTurnGn` to estimate worst-case G_n;
the catalog `flop_per_gn` is the per-G_n FLOP rate for that metering/fee model.
The catalog can therefore support an estimate or a fee calculation, but it
cannot make a spot offer `ready_for_purchase` and cannot be presented as the
signed offer price. `flop_usd = 0` and `source = testnet-no-usd-value` mean no
USD conversion is available; they are not zero inference cost. A devnet-nominal
source is labeled by `is_devnet_nominal` / `source = devnet-nominal` and was
the old fixture's situation; it is not a Testnet offer price.

### 3.4 Fee profile is separate from price

The chain `validators.inferenceFeeStatus` must be `Ready` for new offers; the
SDK `newSessionOfferFeeProfile` returns fee profile 1 only in that case. A v4
offer carries the fee profile; a v1/v3 offer has no profile. The code checks
offer profile vs chain profile and returns `FEE_PROFILE_MISMATCH`,
`FEE_PROFILE_MISSING` or `FEE_PROFILE_NOT_READY` without treating the offer as
valid. The fee profile selects the fee schedule; it is not a price. A test with
`feeProfile = 2` against the chain's profile 1 is rejected and excluded from the
plan.

### 3.5 How a signed price is checked, and what max spend needs

- Forward: the official helper recomputes the exact signed preimage and verifies
  Sr25519. The contract payment is computed from the signed `quotaTotal` and
  `pricePerGn`. There is no separate "price field" to tamper with: changing
  either value changes the preimage and fails signature verification. The code
  also checks the chain fee profile, nonce, expiry, miner/model/precision and
  escrow/budget before selecting a forward offer.
- Spot: there is no signed price to check. The catalog source is not signed by
  the miner and cannot be validated against the offer; the code keeps
  `PRICE_UNVERIFIED`, `max_spend_raw = None`, `estimated_cost = UNKNOWN`, and
  blocks the purchase plan. It does not treat missing price as zero and does
  not use `minEscrow` as price.
- Maximum spend for a forward: signed `quotaTotal` and `pricePerGn`, the opening
  escrow requirement (equal to contract payment for a forward per the SDK),
  `minEscrow`, `bond`, `maxTurns`, `maxDuration`, `expiry`, `nonce`, model
  identity/precision and the budget. The plan exposes these and refuses a
  purchase without a budget/signer/owner approval.
- Maximum spend for a spot: a unique, effective catalog price source for the
  exact miner/model (token rates plus `flop_per_gn`), the worst-case token
  counts/max output, the metering/fee model, the escrow/minEscrow, the budget
  and actual metered usage. Without a signed price or a metering commitment,
  the maximum spend is unknown. The code does not invent one.

### 3.6 Live result and exact blocker

Pages 1–2 contained 200 offers, all spot and all validly signed; none were
forward offers and none had a signed per-GN price. The 10-page metadata probe
also found 0 forward offers among 872 unique live rows. The exact current
blocker is therefore:

`NO_PURCHASE_CANDIDATE_PRICE_UNVERIFIED` / gap `TESTNET_PRICE_SOURCE_REQUIRED`.

The catalog is available and the offers are validly signed, but the available
current offers are not priced offers in the protocol sense. A purchase plan
must remain blocked until either (a) a forward offer with a signed
`quotaTotal`/`pricePerGn` appears and verifies, or (b) an authoritative
metering/price commitment is defined and the spot offer's maximum spend can be
proven. Catalog metadata, `minEscrow`, or a zero price must not be substituted.

## 4. Catalog result and diagnostics

The live catalog is `CATALOG_AVAILABLE`:
`https://gateway.testnet.flop.network/v1/models`, 9 models, 1191 price sources,
200/200 offers matched, 0 unmatched model hashes, `model_intelligence.status =
OK`. The old `api.testnet.flop.network` endpoint returned no usable catalog
and is no longer used. The code distinguishes `CATALOG_AVAILABLE`,
`CATALOG_EMPTY`, `CATALOG_INVALID` and `CATALOG_UNAVAILABLE` and has unit tests
for each. Catalog models are used for identity/precision/miner metadata and
matching; their price sources are never used as offer prices.

## 5. Telegram report preparation

`report_offer_discovery(result)` produces a pure, owner-gated draft. It
separates formation from sending: it returns a `PENDING` notification with
`delivery: NOT_ATTEMPTED`, `send_attempted: false`,
`delivery_attempted: false`, `grant_required: true`, `can_execute: false`, and
the report fields (gateways, offers, signatures, expired, used nonces, price
confirmed/unverified, catalog metadata-only, models matched/unmatched,
purchase candidates, plan status, selected ID, recommendation, gaps, blocked
reason, pagination and chain context). The draft is deterministic for the same
result.

No outbox row was written in this iteration. The existing `Durable` outbox is
owner-gated: a real send requires a completed task, an exact one-shot grant and
valid Telegram credentials. There was no owner grant or live credentials in this
read-only iteration, so invoking the outbox/sender would either be impossible or
would bypass the intended gate. The preparation and the "no send" behavior are
covered by `test_report_prepares_owner_gated_telegram_draft`; the full draft is
committed as `LIVE_DISCOVERY_2026-12-05.json`. If the owner wants the draft
delivered, the next step is an explicit owner-granted task/grant through the
existing outbox, not a new sender.

## 6. Restart, hash chain, jobs and duplicate protection

- `load_offer_discovery(store, limit=...)` reads the newest
  `gateway_offer_discovery` events only. It never inserts. A new test records
  one discovery, reopens the store, calls the loader twice, and asserts the
  event count and `store.diagnose()['events_verified']` are unchanged and the
  loaded evidence is identical.
- `jobs.discover_offers` records one `gateway_offer_discovery` full result and
  one compact `discovery_decision` summary in the existing store. The test
  asserts exactly one of each and that the summary carries the plan status,
  recommended ID, price basis/source and catalog diagnostic. There is no second
  ledger, executor or recovery system.
- The existing leases, fencing, deduplication, `Store.diagnose()` hash-chain
  verification and operations are unchanged and continue to be exercised by
  the full suite.

## 7. Tests and full-suite result

- `tests/test_flop_offers.py`: 36 tests, 35 pass, 1 skip. The skip is the
  optional live-chain test whose `FLOP_SDK_PATH` Windows path is not set; the
  live run itself used the same official helper successfully (200/200 valid
  signatures). The new tests cover catalog diagnostics, an incorrect fee
  profile, a substituted forward price inside the signed preimage, full
  forward-plan evidence, no purchase permission, restart read-only loading,
  duplicate event protection, the jobs record, and the report draft.
- Full suite: `python -m unittest discover -s tests` -> **219 tests, 217 pass,
  2 skip, 0 failures**, exit 0. The skips are optional live/permission tests,
  not failures.
- `git diff --check` and secret/path scans are part of the final commit
  checklist; no runtime SQLite, backup, key, seed or secret is included.

## 8. Exact first-purchase blocker and next steps

**Primary blocker:** the current sampled offers are spot offers with valid
signatures but no signed per-GN price; the catalog is metadata, not offer price;
no forward offers were present in the 200 verified offers or the 872 unique
metadata probe rows. The plan is `BLOCKED_PRICE_UNVERIFIED` with
`TESTNET_PRICE_SOURCE_REQUIRED`, selected offer `NONE`, estimated cost
`UNKNOWN`, and owner approval only a plan binding. There is no wallet, funds,
signer, faucet claim, session, purchase or execution path.

**Secondary operational blocker:** a full 36-page indexer sweep was not
completed because the indexer returned `HTTP 503` on page 11 of the 10-page
metadata probe. The full sweep should be retried when the indexer is healthy;
the price blocker does not depend on completing it.

Next steps, in order:

1. Retry the full indexer pagination when healthy; keep the 200-offer verified
   sample separate from any metadata-only sweep.
2. If a forward offer appears, verify it with the official helper, build a
   plan-only comparison with signed `quotaTotal * pricePerGn`, and keep
   execution disabled.
3. For spot offers, define an authoritative metering/price commitment if the
   product requires spot purchase; otherwise keep `PRICE_UNVERIFIED` and block.
4. Do not use catalog `flop_per_gn`, `minEscrow`, `flop_usd = 0`, or a zero
   price as a substitute for a signed offer price.
5. For any future purchase, require an exact owner approval/grant, a signer,
   budget checks, and the existing execution/outbox path; none of those are
   enabled here.

## 9. Files

- `LIVE_DISCOVERY_2026-12-05.json` — compact live report (counts, plan, draft
  text, pagination, chain).
- This document — corrections, verified run, protocol findings, catalog,
  report, restart, tests and blockers.
- `flop_offers.py` — catalog URL/diagnostics, signed/price evidence, plan
  fields, read-only loader, report preparation.
- `jobs.py` — job summary fields for the existing store.
- `tests/test_flop_offers.py` — new acceptance/unit coverage.
- `tools/flop_offer_helper.js` — bounded official SDK helper with genesis pin
  and 15 s readiness bound.

No runtime SQLite database, backup, key, seed or secret is part of this
change. The full 81.7 MB live response was kept outside the repository; the
committed JSON is a compact, non-sensitive summary.