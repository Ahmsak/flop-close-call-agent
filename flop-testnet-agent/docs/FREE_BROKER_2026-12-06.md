# FLOP Free Broker — практическая итерация 2026-12-06

**Статус:** `PREPARED / NOT EXECUTED`. API key `FLOP_BROKER_KEY` — **`NOT_SET`** в консольном/CLI-процессе. Реальный chat-запрос **не отправлялся**. Не создан кошелёк, не сгенерирован/не импортирован ключ, не сделан faucet claim, нет покупки/escrow/session/settlement/voucher. Агент остаётся `EXECUTION_DISABLED`; новый модуль — только free-broker клиент и job, без прямого miner-исполнения.

**Важно про вложение:** присланный mission-файл обрывается на пункте 3.2.8 (`Проверь, нужно ли перезапустить только`). **Раздел 4 с финансовыми границами и остальные пункты отсутствуют.** Поэтому выполнена только безопасная подготовка: проверка состояния, публичный каталог, код/тесты механизма, инструкции. Ничего финансового/proof/сессионного не запускалось. Перед реальным chat/покупкой нужны **раздел 4 и остаток файла** от владельца.

**Время проверок:** 2026-12-06, 05:47–05:56 UTC. Каталог broker **живой и меняется**: одни и те же минуты давали 2, затем 8, затем 7 моделей; ниже — компактный снимок `docs/FREE_BROKER_CATALOG_2026-12-06.json` на 05:55:29Z. Для актуального списка использовать `python flop_broker.py models`, а не снимок.

---

## 1. Актуальный каталог broker

Публичный `GET https://broker.testnet.flop.network/v1/models` (без ключа) работает. Последний компактный снимок: **7 моделей**, выбрана базовая `qwen/qwen3-8b` (по `DEFAULT_MODEL`).

Модели в снимке:

| Model ID | Context | Pricing | Precision | Price sources |
|---|---:|---|---:|---:|
| `qwen/qwen2.5-14b-instruct` | 32768 | 0/0 | 2 | 9, `chain:905399`, 05:55:21–05:57:21Z |
| `qwen/qwen2.5-7b-instruct` | 32768 | 0/0 | 2 | 24, `chain:905399`, 05:55:21–05:57:21Z |
| `qwen/qwen3-1.7b` | 40960 | 0/0 | 2 | 30, `chain:905399`, 05:55:21–05:57:21Z |
| `qwen/qwen3-14b` | 40960 | 0/0 | 2 | 106, `chain:905399`, 05:55:21–05:57:21Z |
| `qwen/qwen3-32b-fp8` | 16384 | 0/0 | 2 | 26, `chain:905399`, 05:55:21–05:57:21Z |
| `qwen/qwen3-4b` | 40960 | 0/0 | 2 | 57, `chain:905399`, 05:55:21–05:57:21Z |
| `qwen/qwen3-8b` | 40960 | 0/0 | 2 | 135, `chain:905399`, 05:55:21–05:57:21Z |

Подробности (model_hash, price_source_count, версии/время) — в `docs/FREE_BROKER_CATALOG_2026-12-06.json`. Это **снимок**, не постоянная константа: broker отдаёт разный набор/версию price sources; код всегда читает каталог живым запросом. `pricing` 0 означает, что broker показывает бесплатный/без-USD price; `x-flop.price_sources` — каталожные метаданные (`testnet-no-usd-value`, `flop_usd: 0`), а не подписанная цена direct offer и не гарантия цены конкретного chat-запроса. Ранее 2- и 8-модельные ответы были транзиентными; актуальный снимок — 7.

`/openapi.json` на broker отдаёт **404**; точная JSON-схема `/v1/chat/completions` в этой итерации не подтверждена. Код использует минимальный OpenAI-compatible body (`model`, `messages`, `max_tokens`, `temperature`) из предыдущей отчётной схемы; первый реальный запрос с ключом обязан валидировать схему. Код не делает повторных запросов: один `chat()` = один HTTP POST.

---

## 2. Ключ: статус и безопасная установка

- `FLOP_BROKER_KEY` в текущем консольном/CLI-процессе: **`NOT_SET`**.
- Ключ не выводится, не пишется в отчёт/лог/Git/Telegram/SQLite, не передаётся в командную строку открытым значением. Код читает только `os.environ["FLOP_BROKER_KEY"]`; `key_status()` возвращает `SET`/`NOT_SET`.
- Ветка B (ключ отсутствует): официальный browser UI/Turnstile для генерации бесплатного API key; по документации broker без кошелька; key не является финансовым кошельком. **CAPTCHA я не решаю** — это действие пользователя в браузере.
- Ключ нужно получить в браузере и **установить в том процессе, который запускает CLI/job** (консольный Hermes/CLI), не в чате. Пункт 3.2.8 обрывается ровно на вопросе о перезапуске/окружении; точные требования (user/system variable, PowerShell, запущенный процесс, нужен ли restart) — в отсутствующем остатке. Пока не подтверждено, не рекомендуется останавливать Hermes Desktop/console gateway; безопасный вариант — запустить CLI/job из процесса, где переменная задана, без вставки ключа в чат.
- Код при `NOT_SET` печатает `KEY_NOT_SET` и возвращает exit 2 **без сетевого запроса**; `jobs.free_broker_chat` записывает событие `free_broker_key_not_set` в существующий `Store`.

---

## 3. Подготовленный механизм

Новый `flop_broker.py`:

- `models` — публичный/авторизованный GET `/v1/models`; выбирает модель из **живого** каталога (`qwen/qwen3-8b` preferred, иначе zero-priced/first); сохраняет компактный снимок (список + безопасные metadata: id/name/context/pricing/model_hash/precision/price_source_count/versions/effective/expires; **без miner addresses и полного price_sources**).
- `chat` — ровно один POST `/v1/chat/completions`; ключ только из env; при `NOT_SET` — `KeyNotSet`, сети нет; при ошибке/401 — один результат, без retry; результат сохраняется в `runtime/free_broker/<timestamp>.json` (локально, не в Git); в результате нет ключа; есть `at`, `base_url`, `model`, `selection_reason`, `prompt`, `key_status`, `status`, `http_status`, `request_id`, `text`, `usage`, `response`, `elapsed`, `error`, `result_path`.
- `jobs.free_broker_chat(store, ...)` — интеграция в существующий `Store`/jobs: при `NOT_SET` — событие `free_broker_key_not_set`, `execution=DISABLED`; при успехе/ошибке — `free_broker_result`/`free_broker_error` с безопасным summary (status/model/request_id/result_path/usage/error), без ключа и без полного ответа в Store; полный ответ — в локальном result file. Новый ledger не создаётся.

CLI:

```bash
python flop_broker.py models --out docs/FREE_BROKER_CATALOG_2026-12-06.json
python flop_broker.py chat --prompt "Reply with exactly: FLOP TESTNET INFERENCE OK"
# при NOT_SET: печатает KEY_NOT_SET, exit 2, без запроса
# при ключе: один POST; текст/request_id/usage/result_path; результат в runtime/free_broker/
```

Агентный вызов:

```python
from ops import Store
from jobs import free_broker_chat
# store — существующий Store; функция сама решает по ключу и пишет событие
```

Новый `tests/test_flop_broker.py`: 10 тестов, все зелёные (`python -m unittest discover -s tests -p 'test_flop_broker.py' -v`): no key -> no request; catalog/selection; one request; key not in result; 401 one attempt/no retry; job key-not-set/success/error events; CLI. Полный набор `python -m unittest discover -s tests`: 229 тестов, OK (2 skipped); из них 10 — новый broker. pytest в дефолтном venv отсутствует, тесты — `unittest`.

---

## 4. Что НЕ выполнено и почему

- **Реальный ответ модели через broker — не получен:** ключ `NOT_SET`; CAPTCHA/Turnstile — пользовательское действие; я не решаю CAPTCHA и не запрашиваю ключ в чате.
- **Финансовой/сессионной операции нет:** нет кошелька, faucet claim, escrow, session, settlement, voucher. Direct miner path из `a2a1654` остаётся подготовленным, но не запущенным: 38 endpoint-ad / 35 info-proof / 61 offer / 3.5 (edge-37, 2) + 5.0 (59) / price UNVERIFIED / 1 FLOP < escrow / evidence fee 150 FLOP caller-paid / faucet 0.5 circular / 2e-8 class не endpoint-ad / voucher нет. Новые данные broker-каталога (7/8/2) не меняют direct-offer данные; новая session/purchase не выполнялась.
- **Раздел 4 и остаток mission-файла отсутствуют** (обрыв на 3.2.8). Поэтому код/снимок/инструкции — только безопасная подготовка; реальный chat/покупку не включать до получения раздела 4 и остатка. Код сам блокирует chat без ключа, но финансовые границы нужно подтвердить владельцем.

---

## 5. Минимальный следующий шаг

1. Пришлите **раздел 4 и остаток файла** (после 3.2.8), чтобы зафиксировать финансовые/окружечние границы.
2. Сгенерируйте **свежий** API key в официальном browser UI (Turnstile) — без кошелька, если это подтвердит документация/страница. Не отправляйте ключ в чат/Git/лог/Telegram; установите `FLOP_BROKER_KEY` в процессе CLI/agent.
3. Проверьте публичный каталог: `python flop_broker.py models` (без ключа; снимок обновится).
4. Если раздел 4 позволяет free broker и ключ задан: один запрос `python flop_broker.py chat --prompt "Reply with exactly: FLOP TESTNET INFERENCE OK"` (или `jobs.free_broker_chat` для agent). Код сохранит результат в `runtime/free_broker/` и запишет summary в существующий `Store`; ключ не попадёт в результат/Git/Telegram. Если broker попросит оплату/кошелёк/депозит — стоп; если схема chat не соответствует — не повторять, адаптировать по фактическому ответу.
5. Direct miner — только при отдельном финансовом разрешении: нужен подписанный price/quote, >=5.0 FLOP (или 3.5 edge-37 maxTurns 8), signer; faucet refill 0.5 circular; 2e-8 class не endpoint-ad; voucher — только после settlement. Сейчас это не выполняется.