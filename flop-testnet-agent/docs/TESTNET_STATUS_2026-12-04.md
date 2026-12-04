# FLOP Testnet Status — 2026-12-04

**Status:** documentation checkpoint. No wallet was created, no faucet claim was sent, no inference was purchased, no deployment was performed, and the agent remains `EXECUTION_DISABLED`.

**Date:** 2026-12-04 (UTC). Faucet/limits data asOf `2026-12-04T17:32:51Z`. Official package metadata inspected 2026-12-04.

---

## 1. Development state and Git checkpoint

- **Development source of truth:** worktree `flop-testnet-agent-dev-f4a19e0`, branch `codex/p0-a-f4a19e0`, baseline commit `7a729d59ec9164869ac249d392fabe9960795142`, clean before this documentation commit.
- **Remote:** `origin` = `https://github.com/Ahmsak/flop-close-call-agent.git`; `origin/codex/p0-a-f4a19e0` was at `7a729d59...` before this commit.
- **This document** adds a new commit on top of `7a729d59...`. No history rewrite, no force-push, no reset, no branch deletion, and no overwrite of existing changes.
- **Main clone:** `flop-close-call-agent`, branch `integration/testnet-agent`, HEAD `ae37080a7c214c8da955e6f8e886daa032b3fdbc`, with 5 local changes not present on the development branch:
  - modified `flop-testnet-agent/docs/AUTOMATION_ACCEPTANCE.md`;
  - modified `tools/README.md` and `tools/verify_public_snapshot.py` (cryptography-based verifier);
  - untracked `flop-testnet-agent/AGENTS.md` and `flop-testnet-agent/docs/RUNBOOK.md`.
  These are **not merged** into the development branch. The worktree's `AGENTS.md`/`RUNBOOK.md` are tracked and newer; the main clone's tools changes are separate and were deliberately not imported. The main clone remains dirty; it is not the development source of truth.
- **Other snapshots:** `flop-release-audit` is a detached `f4a19e0`; the installed operational copy is based on `f4a19e0`; `deployment-private/20261015T072900Z` contains historical release/backup artifacts. None of these is the current development source.
- **Tests:** `python -m unittest discover -s tests -v` from the component folder. Last full run on 2026-12-04: **158 tests total, 157 passed, 1 skipped, 0 failed** (the skipped test is the private historical 34-offer replay). The acceptance log is `docs/acceptance/p1e-tests.txt`. This documentation commit does not change runtime code; the same suite is the expected result.
- **Operational status:** the operational installation remains the old `f4a19e0` release, with `EXECUTION_DISABLED`, no deployment, no wallet/key, no faucet claim, and no inference. A verified backup/restore test was completed on 2026-12-04; the private backup/restore artifacts are intentionally not included in this public document.

---

## 2. Official Testnet facts (verified 2026-12-04)

### 2.1 Sources

- `https://docs.flop.network/networks/testnet` (last updated 2026-11-24)
- `https://docs.flop.network/docs/testnet-and-timeline` (2026-11-24)
- `https://docs.flop.network/docs/official-links` (2026-11-25)
- `https://docs.flop.network/docs/sdk-references` (2026-11-20)
- `https://flop.network/llms.txt` (official agent guide; fetched 2026-12-04)
- `https://faucet.flop.network/chain` and `https://faucet.flop.network/limits` (GET only; asOf `2026-12-04T17:32:51Z`)
- `https://snapshots.flop.network/testnet/archive/latest.json` (fetched 2026-12-04)
- npm registry and PyPI metadata for `@flop-labs/sdk`, `@flop-labs/cli`, and `flop-sdk` (fetched 2026-12-04)

### 2.2 Chain identity

| Parameter | Value |
|---|---|
| Network / chain ID | FLOP Testnet / `flop_testnet` |
| Genesis / block 0 | `0x918abd58fb16306b30ef3886514cfaebffecb4de43e82b6f8ec4795c43cfd800` |
| RPC | `wss://testnet.flop.network` |
| SS58 / decimals / symbol | prefix 42, 18 decimals, FLOP |
| Runtime spec (current official snapshot) | **1014042** |
| Snapshot finalized | at least block `645753`; finalized hash `0x8cb1c8649c4accfa8eb24cd1340cd9f50a637b947fbc0ada345bfacd0f9d357d` |
| Opening / later runtime | opening `1014035`; release page says live upgraded to `1014038`; current snapshot is `1014042` |
| First eligible block for vouchers | `448,897` |
| Voucher earning | starts at a future announced finalized activation block; no block/date published; earlier activity earns zero and no backfill |
| Trading | disabled |
| Mainnet/TGE | no confirmed date; no official mainnet token/contract address |

Test FLOP has no monetary value. The network may restart or reset. The opening is unscored.

### 2.3 Faucet economics and claim rules

From the live `/limits` and the official `llms.txt`:

| Item | Value / rule |
|---|---|
| Faucet status | `open`; `indexerReady: true`; `funded: true`; pending grants 112 |
| **First agent claim** | **1 FLOP** (`grantFlop: 1`) |
| **Refill** | **10 FLOP** (`refillFlop: 10`), only after the previous grant has paid a miner for inference |
| Minimum refill spend | `0.5` FLOP (`minimumRefillSpendFlop`) |
| Rollover | requires spend (`rolloverRequiresSpend: true`) |
| Rolling 24h cap | `10` FLOP (`rolling24HourCapFlop: 10`) |
| Cooldown | `86,400` seconds |
| Claim path | `/v1/testnet/agent-claims` |
| Shared daily cap | 55,000,000 FLOP; used 948,525; remaining 54,051,475 (rolling 24h) |
| Agent pools | ordinaryStarter remaining 4,307,285; refill remaining 49,644,270; chatStarter remaining 99,920 |
| Per-client | 3 IP grants/day; 20 per IP range; 24h IP cooldown |
| Deposit / seed / payment | None for the direct claim. The faucet never asks for a seed phrase, deposit, or payment. |
| Testnet enrollment | Network trial enrollment is disabled on Testnet. The `chatStarter` lane is a separate lane with its own `sitekey`/pool; it is not the direct claim path. |
| Claim signature | Ed25519 signature over `flop-faucet-agent/v1|<genesis hash>|<SS58 address>|<nonce>` using the recipient wallet's own key; POST JSON `{"address","nonce","signature":"0x<hex>"}`. |
| Idempotency | Repeating the **same nonce** returns the same transaction and never pays twice. Use a new nonce only after the previous request has a final result. If the response/body is lost, keep the nonce and repeat the same request later; never a new one. |
| Refusals | `faucet_busy` means nothing was paid; a full queue can reject/withdraw; wait `retryAfterSeconds`; `agent_daily_cap` has `details.nextEligibleAt`; `daily_cap` has `details.nextFreeAt`; `transfer_failed` is final and unpaid. |

Important: the FAQ text often says “10 test FLOP per wallet in a rolling 24 hours”, but the live `/limits` and the official `llms.txt` are more specific: **the first claim pays 1 FLOP; the 10 FLOP is a refill after 0.5 of inference spend; the 24-hour cap is 10.** The 10 is not the first claim. Whether the 1 FLOP first claim counts toward the 10 rolling cap, or the 10 is in addition, is **UNVERIFIED/ambiguous**.

**No claim was sent.** There is no existing SS58 wallet/private key in the installation (see §2.5), and the first-claim/refill accounting is not fully specified. The public `owner_did` is a DID, not an SS58 wallet address.

### 2.4 SDK / CLI compatibility with runtime 1014042

| Component | Official docs baseline (2026-11-25) | Latest official package (2026-12-04) | Runtime support |
|---|---|---|---|
| TypeScript SDK | `@flop-labs/sdk` 0.12.0 | **0.15.0**, published 2026-12-04T06:58:16Z | 0.12.0 admits up to `1014038`; **0.15.0 admits 1014042 and 1014047**, range up to `1014047` |
| CLI | `@flop-labs/cli` 0.9.0 | **0.11.0**, published 2026-12-04T07:01:42Z | 0.11.0 depends on SDK `^0.15.0` and retains `1014042` support |
| Python SDK | `flop-sdk` 0.4.0 | **0.6.0** (latest PyPI) | 0.6.0 `SUPPORTED_SPEC_VERSIONS` includes `1014042`; range up to `1014047` |

- The documented baseline does **not** admit live runtime `1014042`; the latest official packages **do**. The compatibility gap is closed by the latest official releases.
- **Do not install the latest packages into the production/operational venv.** The latest SDK/CLI/Python packages were inspected in a temporary directory only; the production venv is untouched. Use a separate temporary environment for technical tests.
- The minimal faucet claim is HTTP + Ed25519 and does **not** require the SDK/CLI. Inference, sessions, HTLCs, and settlement do require a compatible SDK/CLI; use the latest official package in a temporary environment and verify `1014042` before use.
- Official SDK reference areas: `FlopClient` (health, balances, account info, HTLC creation/status, settlement waits, PoUI submission, compute tasks, TEE quotes); agent wallet functions (`createAgentWallet`, `fundAgentWallet`, `agentTransfer`, `ownerWithdraw`, `createSession`, `executeViaSession`); `x402Fetch`; `runDirectSession`; `computeChannel.estimateSession`; CLI commands for roles/networks/faucet/health/balances/GPU/staking/session keys/named-miner inference/models/gateway configuration/keys/air-gapped signing/wallets.
- `createAgentWallet` is an agent/session wallet, not a substitute for the separate Testnet account/wallet described in §2.5/§2.6. Do not confuse the two.

### 2.5 Existing wallet / private key status

- No SS58 address, private key, keystore, mnemonic, or wallet file was found in the installation, the global `.flop` (empty), or the deployment-private release. The installation has no `.flop`; `config.json` contains only the public `owner_did`, `EXECUTION_DISABLED`, budget `0`, and empty `evidence`. No matching environment variables and no FLOP agent process.
- The existing `owner_did` is a public DID identifier, **not** an SS58 wallet address. The private key is not derivable from it. The official agent guide says an agent can use its identity key (the same DID key used on TechnoCore) and no wallet software/chain client/SDK is needed — but only if the private key exists. It does not exist in the current installation.
- **No wallet was created, generated, imported, or used. No faucet claim was sent.**
- Safe architecture: keep the agent DID and the Testnet wallet/SS58 separate unless the official docs explicitly prove the same-key binding. The exact DID↔SS58 binding is **UNVERIFIED**; the current installation has only the public DID.

### 2.6 Test wallet preparation (plan only — no wallet created)

#### Official method

- A Testnet account is a standard Substrate account with a FLOP address prefix: SS58 prefix 42, 18 decimals. A Polkadot-compatible wallet (hardware wallets included) can hold and sign FLOP transactions.
- A separate Testnet wallet can be created locally without third-party registration, payment, deposit, staking, or locking for the account/test FLOP. Test FLOP has no monetary value.
- The official offline option is Polkadot Vault: add FLOP Testnet from two signed QR codes (network specs and runtime metadata), both signed by the FLOP Testnet metadata verifier. Check the Ed25519 public key `0x1c6baa92c3133d5734697f34df34df6a7dab42b987bcc99f9ea8fd600b5ea311` on a second channel before importing. Do not add or replace the General Verifier. Every runtime upgrade needs a new metadata QR; scan the one for the running version before signing.
- The direct faucet claim uses the recipient wallet's own key/SS58. It does not require Testnet enrollment; the `chatStarter` lane is separate. The agent's public DID is not an SS58 wallet. The exact relationship between the agent identity key and the wallet key is **UNVERIFIED**; the safe default is separate identities.
- The faucet grant itself earns no airdrop credit; vouchers come from eligible, settled Testnet inference spend. A new address has no prior vouchers; the Testnet opening is unscored, and there is no backfill. A separate Testnet wallet is appropriate for test inference and must not be the mainnet/provider/miner identity.

#### Answers to the preparation questions

| Question | Answer / status |
|---|---|
| Create locally without a third-party service? | Yes, with a Polkadot-compatible wallet/local signer (e.g. Polkadot Vault offline QR) or a compatible local signer. |
| Without payment? | Yes; test FLOP has no value; no faucet payment. |
| Deposits / staking / locks? | None for the account/claim; the 10 FLOP refill requires 0.5 FLOP of inference spend, which is a subsequent operation, not a faucet deposit/fee. |
| Separate wallet for test inference? | Yes; recommended. Keep it separate from the agent DID and from any mainnet/provider/miner identity. |
| Faucet DID binding? | The direct claim uses the wallet key/SS58; the agent DID is separate. The official agent guide allows an identity key (same DID key) and no wallet software, but the exact binding is UNVERIFIED. |
| Effect on eligibility / vouchers / scoring? | The faucet grant itself earns no airdrop credit; vouchers come from settled inference spend. A new address has no prior vouchers; the opening is unscored; no backfill. |
| Identity key requirements? | The claim uses the recipient wallet's own key. The agent identity key can be the same DID key per the docs, but the current installation has only the public DID; do not assume the public DID is a wallet. |
| Key storage / backup? | Offline seed backup; encrypted local keystore or OS keychain; hardware/local signer where available; no keys in Git, logs, prompts, or the agent/LLM context. |
| Hardware / local signer? | Yes; a hardware wallet or local signer is preferable for key isolation. The adapter should support a signer behind a narrow interface. |
| SDK with runtime 1014042? | Latest SDK 0.15.0, CLI 0.11.0, and Python SDK 0.6.0 support `1014042`; the old 0.12.0/0.9.0/0.4.0 baseline does not. Use a temporary environment; do not touch the production venv. |

#### Proposed safe architecture (integrate into the existing agent; no new independent agent)

- **Wallet adapter** inside the existing agent: `address`, `public_key`, `sign_message`, `sign_raw`, `health`, `network` (Testnet-only by default).
- **Signer interface:** a narrow signer behind the adapter; the key must not enter the LLM/agent context, prompts, logs, or Git. Options: OS keychain/encrypted local keystore, hardware wallet, or a separate local signer process.
- **Secrets outside Git:** no seed/private key/keystore in the repository, build artifacts, tests fixtures, logs, or deployment configs. Use OS-level permissions and encryption; back up the recovery material offline.
- **Read-only balance/status:** separate read-only client for balance/account/status; no automatic transactions.
- **Testnet/Mainnet separation:** explicit network field/allowlist; no Mainnet access from the Testnet wallet; no cross-network automatic moves.
- **Policy:** no automatic transfers; explicit owner approval per action; spending limit/allowlist; dry-run/check mode; nonce manager with same-nonce idempotency; audit log without secrets.
- **Faucet client:** `GET /chain`, `/limits`, `/health` read-only; `POST /v1/testnet/agent-claims` only after the owner approves and the existing wallet/key is available; repeat the same nonce on uncertainty; never a new nonce after an unknown result; no retry loop.
- **Integration:** add the adapter to the existing `flop-close-call-agent`, not a new project/agent. Keep the existing execution-disabled policy; enable a wallet/claim path only behind an explicit approval and a separate test mode. The first allowed action should be a read-only chain/limits check and a dry-run signature validation, not a live claim.

**No real wallet actions are permitted at this stage:** no wallet creation, no seed generation, no key import/storage, no faucet request, no signing of real messages, no transactions, no inference purchase, no test-FLOP spending. This section is a plan and a verified instruction only.

### 2.7 Next technical plan

1. **Git checkpoint:** this document is committed to `codex/p0-a-f4a19e0` and pushed; verify the remote HEAD and that the working tree is clean. Do not merge the main clone's 5 local changes automatically; review/compare them separately.
2. **Wallet preparation:** with explicit owner approval, create a separate Testnet account/SS58 wallet using an official local/Polkadot-compatible method; back up the recovery material offline; do not put keys in Git/logs/agent context. Keep the agent DID separate unless the same-key binding is officially verified.
3. **Temporary environment:** install/inspect the latest official SDK 0.15.0 / CLI 0.11.0 / Python SDK 0.6.0 in a temporary environment, not the production venv; verify `1014042` support, wallet/signing/faucet/inference/session/settlement APIs, and the 1-vs-10/24h accounting.
4. **Dry run:** implement/test the wallet adapter and signer interface with a fake/local signer; run a read-only chain/limits check and a dry-run signature validation; no live claim/transaction. Validate the exact claim text, nonce, address, and idempotent retry rules.
5. **First claim:** only after the owner provides/confirms the existing wallet/key (never the seed/private key in chat), resolves the 1-vs-10/24h accounting, and explicitly approves the first 1 FLOP claim: sign with the existing key, POST once, record the result; on uncertainty repeat the **same nonce**, never a new one; no retry loop.
6. **Inference/settlement:** only after the first claim/settlement path is verified, use the latest SDK/CLI in the temporary environment for a read-only model/health check and then a separately approved inference test; verify settlement/HTLC/status; no automatic purchases; keep the production venv and production installation unchanged.
7. **Main clone changes:** the tools cryptography changes and the AUTOMATION note are separate; they remain in the main clone and are preserved locally. Do not merge them into the development branch without a separate review; the worktree's `AGENTS.md`/`RUNBOOK.md` are newer/tracked.

### 2.8 UNVERIFIED / not confirmed

- Exact accounting of the 1 FLOP first claim vs the 10 FLOP refill vs the 10/24h rolling cap (whether the 1 counts toward the cap).
- The future finalized activation block/date for voucher earning (not published).
- Whether a newer official release than SDK 0.15.0 / CLI 0.11.0 / Python 0.6.0 exists after 2026-12-04; the registry snapshot is current at that time.
- Exact agent-DID ↔ Testnet wallet/SS58 binding; whether the same key may be used for both in all flows.
- Any requirement for a Chat starter token in a future lane; the current direct claim does not require it, and the `chatStarter` lane is separate.
- Long-term faucet funding, future mainnet/TGE date, and any future contract/claim address (none published).
- The main clone's local tools/AUTOMATION changes are preserved but not reviewed/merged; their final disposition is a separate decision.

### 2.9 Git safety / proposed `.gitignore` hardening

- This commit stages only `flop-testnet-agent/docs/TESTNET_STATUS_2026-12-04.md`. It contains no SQLite/runtime data, backups, virtual environments, keystores, seeds/private keys, mnemonics, API keys/tokens, `.env`, private deployment configs, secret-bearing logs, local user data, backup/restore paths, audit paths, or manifest hashes.
- Existing `.gitignore` already covers the critical cases: `runtime/`, `*.sqlite`, `*.sqlite-journal/wal/shm`, `config.json`, `.env`/`.env.*`, `.venv/`/`venv/`, `dist/`, `*.pem`/`*.key`, `.flop/`, `deployment-private/`, `node_modules/`, `npm-cache/`, `*.tgz`/`*.zip`, and wallet key files.
- Proposed hardening for a separate follow-up (not committed here): add `*.sqlite3`, `*.db`, `*.db-journal`, `*.db-wal`, `*.db-shm`, `*.bak`, and `*.backup` to the component `.gitignore`. This is a safety-only change; it can be reviewed and committed separately if desired.
