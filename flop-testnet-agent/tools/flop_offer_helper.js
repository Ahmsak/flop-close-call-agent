// Official read-only verifier for Testnet direct-session offers.
//
// This helper deliberately does NOT implement Sr25519 or the chain queries.
// It uses:
//   - @polkadot/util-crypto's sr25519Verify / decodeAddress (the same primitive
//     the official SDK's compute-channel crypto uses), and
//   - @flop-labs/sdk's connectToFlopNetwork (official testnet runtime types).
//
// The Python side sends the already-encoded official offer preimage plus the
// public miner SS58, nonce and 64-byte signature. It receives the finalized
// block, fee profile, max turns and per-offer signature/nonce results.
//
// No keys, wallets, faucet calls, transactions or execution are performed.
const fs = require('fs');
const { cryptoWaitReady, sr25519Verify, decodeAddress } = require('@polkadot/util-crypto');
const { connectFlopApi, NETWORK_ENDPOINTS } = require('@flop-labs/sdk');

const input = JSON.parse(fs.readFileSync(0, 'utf8'));

function output(value) {
  process.stdout.write(JSON.stringify(value));
}

(async () => {
  await cryptoWaitReady();
  let api;
  try {
    api = await connectFlopApi(NETWORK_ENDPOINTS.testnet, undefined, {
      expectedGenesisHash: String(input.genesis),
      timeoutMs: 15000,
    });
    const genesis = api.genesisHash.toHex().toLowerCase();
    if (genesis !== String(input.genesis).toLowerCase()) {
      output({status: 'WRONG_GENESIS', observed_genesis: genesis,
              expected_genesis: String(input.genesis).toLowerCase()});
      return;
    }
    const head = await api.rpc.chain.getFinalizedHead();
    const header = await api.rpc.chain.getHeader(head);
    const finalizedBlock = BigInt(header.number.toString());
    const fee = await api.query.validators.inferenceFeeStatus();
    const feeStatus = fee ? (fee.type ?? fee.toString()) : 'UNKNOWN';
    const feeProfile = feeStatus === 'Ready' ? 1 : null;
    const maxTurns = Number((await api.consts.computeChannel.maxSettlementTurns.toString()));
    const results = [];
    for (const item of input.offers || []) {
      let signatureOk = false;
      try {
        const message = Buffer.from(item.message, 'hex');
        const signature = Buffer.from(String(item.signature).replace(/^0x/i, ''), 'hex');
        const publicKey = decodeAddress(item.miner);
        signatureOk = sr25519Verify(message, signature, publicKey) === true;
      } catch (error) {
        signatureOk = false;
      }
      let nonceUsed = null;
      let nonceError = null;
      try {
        const used = await api.query.computeChannel.usedOfferNonces(
          item.miner, BigInt(item.nonce));
        nonceUsed = used && used.isSome === true;
      } catch (error) {
        nonceError = 'NONCE_QUERY_FAILED';
      }
      results.push({index: Number(item.index), signature_ok: signatureOk,
                    nonce_used: nonceUsed, nonce_error: nonceError});
    }
    output({
      status: 'OK', genesis, finalizedHash: head.toHex(),
      finalizedBlock: finalizedBlock.toString(), feeStatus, feeProfile,
      maxTurns, results,
    });
  } catch (error) {
    output({status: 'UNAVAILABLE', reason: 'CHAIN_OR_SDK_UNAVAILABLE',
            detail: String(error && error.message ? error.message : error).slice(0, 300)});
  } finally {
    if (api) {
      try { await api.disconnect(); } catch (error) { /* best effort */ }
    }
  }
})();
