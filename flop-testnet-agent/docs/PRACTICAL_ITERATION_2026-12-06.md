# FLOP Testnet — практическая итерация 2026-12-06

**Статус:** READ-ONLY LIVE CHECKS; `EXECUTION_DISABLED`.
Ничего не покупалось, не резервировалось, не регистрировалось, не выплачивалось. Не создан кошелёк, не сгенерирован/не импортирован ключ, не отправлен faucet claim, не открыта inference-сессия, нет settlement и voucher. Операционная установка, её SQLite/backup/runtime state и конфигурация Hermes не трогали.

**Ветка:** `codex/wallet-integration-preparation`. Базовый коммит: `8cde7adfaf46d3c9346aca7d5db9610badd5a82e` (на момент проверки HEAD и remote совпадали; рабочее дерево было чистым).
**Время проверок:** 2026-12-06, 05:21–05:33 UTC. Источники: живые Testnet API/RPC, официальный SDK/runtime, каталог/документация.
**Файлы:** `docs/LIVE_ENDPOINT_AD_2026-12-06.json`, `docs/LIVE_OFFERS_2026-12-06.json`, этот отчёт.

---

## 1. Free broker: путь бесплатный по документации, но нужен API key (без key — 401)

Проверено:

- `https://broker.testnet.flop.network` отдаёт OpenAPI/docs; `/v1/models` отдаёт 9 моделей (проверка 2026-12-05; в этой итерации повторный запрос не выполнялся из-за ограничения по времени/сети).
- `POST /v1/chat/completions` без `Authorization` возвращает HTTP 401 `{"error":"unauthorized"}`.
- Ключ API генерируется через браузерную страницу с Turnstile (`/auth/generate-key`). Я **не** решаю CAPTCHA и не пытаюсь обходить ограничения; это требует действий пользователя в браузере.
- Документация broker: бесплатный API key, без кошелька, без voucher; sponsored inference не начисляет voucher.
- Вывод: финансовый/кошельный путь не требуется по документации, но **реальный chat-запрос не отправлялся**, потому что нет API key. Это не подтверждение «бесплатно на практике» для конкретного model request — это подтверждение схемы и требования key. Если broker попросит оплату, кошелёк или депозит — остановиться, не обходить.

**Минимальный следующий шаг (пользователь):**
1. В браузере сгенерировать **свежий** API key на `https://broker.testnet.flopnetwork` (точная страница — из broker docs; не использовать старый/использованный ключ).
2. Выполните запрос сами (или задайте `FLOP_BROKER_KEY` в окружении, не в чате, и скажите — я выполню команду). Ключ не отправляйте/не коммитьте; не попадайте в Git/логи/ответ.
3. Один запрос, без массовых вызовов:

```bash
curl -sS -X POST https://broker.testnet.flop.network/v1/chat/completions \
  -H "Authorization: Bearer <FRESH_BROKER_KEY>" \
  -H "Content-Type: application/json" \
  -d '{"model":"<MODEL_ID_FROM_/v1/models>","messages":[{"role":"user","content":"Reply with exactly: FLOP TESTNET INFERENCE OK"}],"max_tokens":32}'
```

Сохранить: время, endpoint, model, HTTP status, request/session ID, фактический ответ, miner ID (если есть), usage, response metadata, ошибки/задержку. Если ответ показывает плату/кошелёк/депозит — остановиться.

**Voucher от broker:** нет. Документация broker прямо говорит, что sponsored inference не начисляет voucher. Это отдельный путь, не прямой miner-сессия.

---

## 2. Прямые Testnet-майнеры: 38 endpoint-ad, 38/38 подписи, 61 offer от 36/38 майнеров, price UNVERIFIED

### 2.1 Endpoint-ad и info-proof

Источник: `https://flop.tensormesh.app/api/endpoint-ad` (updatedAt `2026-12-06T05:21:53Z`).

- **38 endpoint-ad**, **38/38 подписи `verifyMinerEndpointAd` валидны**.
- **35/38 info-proof валидны** на 05:32:08Z; 3 проблемы доступности: 2×HTTP 502 (edge-08, edge-23) и 1×timeout (edge-31). Это не ошибки подписи/модели. На 05:23 retry других endpoint (edge-01/33/34) дали 3/3 валидных proof — 502/timeout временные.
- 2 model identity hash: `2dc476dabd...` (qwen3-8b) и `4f8fcb1427...` (qwen3-14b); precision 2. Image: 0.1.537 (edge-24 — 0.1.544, edge-37 — 0.1.575).
- Info-proof подтверждает, что endpoint живой, модель соответствует ad и майнер в состоянии `ready`; он **не содержит** цены/escrow.

### 2.2 Offers

Источник: `https://mailbox.testnet.flop.network/api/session-offers?limit=100&offset=0/100` (новые 200 записей; indexer total `3748`; finalized block `904077`).

- **61 offer от 36/38 endpoint-ad майнеров**; 139 offers от не-endpoint-ad майнеров (discovery-only, не выбирались).
- **61/61 подписи валидны**, **61/61 nonce не использован**, 0 expired, 0 forward.
- **minEscrow:** 2 offer — **3.5 FLOP** (майнер `5Fj9KLj...`, edge-37, maxTurns 8); 59 offer — **5.0 FLOP** (maxTurns 1024).
- maxDuration 1200, capacityHint 1, feeProfile 1, precision 2; 2 model hash; цена — **`UNVERIFIED`** (offer-side price отсутствует; forward 0).
- 2 endpoint-ad майнера в текущих 200 offers не имеют offer (36/38).
- 2e-8 FLOP minEscrow class — это **не endpoint-ad** offers; они не подтверждены endpoint-ad/admission и не подменяют 5.0/3.5. 139 non-endpoint-ad offers не проверялись на подписи/nonce в этом отчёте; они не кандидаты на прямой путь.

### 2.3 Ответы на ключевые утверждения

- **3.5 FLOP — это обязательный сетевой минимум?** Нет. Это `minEscrow` конкретного offer (2 offers майнера `5Fj9KLj...`, edge-37, maxTurns 8). Общий endpoint-ad minEscrow — 5.0 FLOP (59 offers). 5.0 тоже per-offer, а не сетевой константой. 3.5 — не фильтр клиента/посредника, а требование offer-а; клиент должен его покрыть.
- **0.1 FLOP за turn?** В offers нет per-turn цены; minEscrow 3.5/5.0 — escrow, не цена. Цена offer-а `UNVERIFIED`. Утверждение 0.1/turn не подтверждается найденными offers; catalog `flop_per_gn`/token rates — не signed offer price.
- **Evidence fee 1.306/2.61 FLOP, платит майнер?** Нет. Официальный runtime fee для `registerSessionEvidence` — **150 FLOP** (`150000000000000000000`), и в SDK `registerSessionEvidenceAndClose` это `payment: evidenceFee`, то есть платит **caller/client**, а не майнер. 1.306/2.61 не совпадают с runtime; 150 FLOP — отдельная стоимость от escrow 3.5/5.0. Первый grant 1 FLOP её не покрывает.
- **Есть ли endpoint-ad miner с escrow <= 1 FLOP?** Нет. Все 61 offer — 3.5/5.0. 2e-8 class не endpoint-ad. Это не заменяем тестовым объектом.
- **Сессия открыта?** Нет. Ни escrow, ни reservation, ни payment, ни session, ни settlement, ни voucher.

### 2.4 Что это означает практически

Прямой путь технически подтверждён: 38 live endpoint-ad, 38/38 подписей, 61/61 валидных offers/nonce, 2 модели, 36/38 майнеров с offer. Но он **блокирован ценой/escrow/финансированием**: 1 FLOP < 3.5/5.0; цена offer-а не подтверждена; evidence fee 150 FLOP; faucet refill 0.5 FLOP circular для этих offer-ов. Чтобы идти прямым путём, нужны: подписанный price/quote, >=5.0 FLOP (или 3.5 edge-37 maxTurns 8) и отдельный signer; агент остаётся `EXECUTION_DISABLED`. 2e-8 class не endpoint-ad — не подставлять.

---

## 3. Faucet и первый grant

Официальные правила (документация/SDK, 2026-12-04/05): первый grant — **1 FLOP**; следующий grant — **10 FLOP** после settled inference spend **>= 0.5 FLOP**. Claim не отправлялся; новый адрес/не использовались; при неопределённом результате не повторяли.

Для endpoint-ad offers это создаёт цикл: 1 FLOP не покрывает escrow 3.5/5.0; чтобы получить 10 FLOP, нужен settled spend >=0.5 FLOP, но открыть session с escrow 3.5/5.0 на 1 FLOP нельзя. 2e-8 class не endpoint-ad и не подтверждён admission; это не кандидат. Gateway wallet enrollment 404/потенциально Devnet-only — не часть прямого пути; не проверялся/не использовался. `/v1/health`, `/v1/chain`, `/v1/limits` в этой итерации повторно не читались (общая сетевая команда была blocked); правила выше — из официальной документации/SDK, не из нового claim.

**Вывод:** официального faucet-пути к >=5 FLOP для endpoint-ad offers в этом состоянии нет; практический путь к первому ответу модели — free broker (с API key), а не прямой miner с 1 FLOP.

---

## 4. Voucher

Voucher **нет**: нет purchase/settlement; broker прямо говорит, что sponsored inference не начисляет voucher; прямая session не открыта; кошелька для запроса voucher balance нет. Voucher pallet/events не exercised. Безопасного read-only пути проверить voucher на реальном wallet нет (кошелёк не создан, ключ не сгенерирован). После финансированной сессии последовательность: `inference → session ID → evidence → finalized block/event → voucher balance`; но сейчас это теоретический следующий шаг, не факт.

---

## 5. Что проверено / что не проверено / что блокирует

| Категория | Статус | Доказательство |
|---|---|---|
| 38 endpoint-ad, 38/38 подписи | Verified live | 2026-12-06 05:32 UTC, `LIVE_ENDPOINT_AD_2026-12-06.json` |
| 35/38 info-proof; 3 transient (1 timeout, 2 HTTP 502) | Verified live, transient | 05:32:08Z; 05:23 retry 3/3 valid |
| 61/61 offer signatures, 61/61 nonce unused, 0 expired/forward | Verified live | 2026-12-06 05:33 UTC, `LIVE_OFFERS_2026-12-06.json` |
| minEscrow 2×3.5 / 59×5.0; 36/38 miners; 2 models; price UNVERIFIED | Verified live | same JSON |
| 1 FLOP first grant; 10 FLOP refill after >=0.5 settled; 150 FLOP evidence fee caller-paid | Official docs/SDK/runtime | 2026-12-04/05; chain context |
| Free broker free key/no wallet/no vouchers; 401 without key | Docs + live 401 | 2026-12-05/06; no chat request |
| Actual free-broker inference | **Not sent** | нет API key; Turnstile |
| Offer price / settlement / voucher | **Not verified** | price UNVERIFIED; no purchase; no wallet |
| 0.1 FLOP/turn; 1.306/2.61 evidence fee; 3.5 network minimum | **Not supported / contradicted** | offers/runtime; 150 FLOP caller-paid; 3.5 = edge-37 offer minEscrow |
| 40 endpoint-ad | Live count 38 | 05:21:53Z; count changes |

**Блокирующие:** Turnstile/API key для broker; 1 FLOP < 3.5/5.0; price UNVERIFIED; отсутствие wallet/key для прямого пути; faucet refill circular.

---

## 6. Минимальный следующий шаг

1. **Free broker (рекомендуется сегодня):** пользователь генерирует свежий API key в браузере; я (или пользователь) выполняю один запрос с exact prompt. Если key придёт, я отправляю один request и сохраняю response/request/usage; ключ не коммитим. Если broker покажет плату/кошелёк/депозит — stop.
2. **Прямой miner (только при отдельном разрешении и финансировании):** нужен подписанный price/quote и >=5.0 FLOP (или 3.5 edge-37 maxTurns 8); faucet refill 0.5 circular; 2e-8 class не endpoint-ad. Агент остаётся `EXECUTION_DISABLED`; purchase plan — plan-only, `PENDING`/`approved=false`/`PLAN_ONLY_NO_EXECUTION`; execution только после explicit approval и signer.
3. **Код/интеграция:** текущий `flop_offers.py` даёт offers/nonce/signatures, но price отсутствует. Следующий минимальный кодовый шаг — verify signed price/quote и добавить `PRICE_UNVERIFIED` -> блок purchase; сейчас это не сделано, потому что нет source of truth для price. Не подставлять estimate.

**Artifacts:** `docs/LIVE_ENDPOINT_AD_2026-12-06.json` (38 ads/35 proofs/3 transient), `docs/LIVE_OFFERS_2026-12-06.json` (200 offers/61 endpoint-ad offers/36 miners/3.5-5.0). Отчёт закоммичен и запушен в `codex/wallet-integration-preparation`; операционная установка не изменена.