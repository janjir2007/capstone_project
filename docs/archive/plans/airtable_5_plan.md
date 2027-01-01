# Airtable task 5: filters with their own price — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkboxes.
> STATUS: approved by Ari on 2026-12-27, built and live (PR #5, server on `2537ec7`). "Changes after approval" wins over the older text. Branch `airtable-5-filters`, from `main` @ `b046cb3`.

**Goal:** Every service says which filters we supplied and what they cost, and every place that shows or checks
money uses service price + filters.

**Architecture:** Filters are rows of their own. The database adds up the total in one column, so the form, card,
dashboard, debts and Excel cannot disagree. The filter list is copied from Airtable once a day by a separate
container; the app only reads our own copy.

**Tech Stack:** Python 3.11, FastAPI, SQLAlchemy, PostgreSQL 16, Streamlit, pytest. No new packages (Airtable is
read with Python's own `urllib`, like Artlab).

**Spec:** the private plan (outside git), section 5, plus Ari's rules of 2026-12-27, which win.

## Global Constraints

- No live server, database, `.env` or Airtable for Claude. Ari creates the token and runs the deploy.
- Only made-up plates, product codes and names in git. The Airtable base ID and token only in `.env`.
- The app never writes to Airtable in this task. Sending data is task 4.
- Nobody types a filter by hand: it is chosen from the list.
- No service is deleted, also not by the undo.

## Changes after approval (Ari, 2026-12-27)

1. The Airtable table has no «Манайд байдаг» column: it already holds only what we stock. The app takes the rows
   with «Ангилал» = «Фильтр» (77 today). Columns are read by field ID, so renaming one in Airtable breaks nothing.
2. The key is «Дотоод код». The crew searches by «Код» (the maker's code) or by name.
3. The old list stays, with an error in the log, when Airtable sends no filters or **fewer than 3/4** of the last
   number. A large change made on purpose: `--force`.
4. No service price + filters = the total is unknown. The screens say that the price is missing; the filter sum is
   never shown as the total, and the debt list counts the service under «Үнэ оруулаагүй». «Төлсөн» stays blocked.
5. Going back and forward never counts filters twice, also when the price was changed in the old app. Tested.
6. A mistake is corrected to quantity 0. The row is never deleted.

While building: «Тоо» is a list (1–50), not a typed number, so a quantity cannot get lost when «Хадгалах» is pressed at
once. The 1–999₮ question starts with the filter's name, because a service can have several.

The table and field IDs are in the code (they open nothing without a token). Token and base ID are only in `.env`.

## What differs from section 5 of the private plan

| Section 5 | This plan | Why |
|---|---|---|
| Paths `src/…`, migration 015 | `backend/…`, `frontend/…`, migration **016** | Folders moved; 015 is live |
| Filters have a quantity only | Quantity and price per piece | Ari's new rule |
| Its code reads every product by column name | Only «Ангилал» = «Фильтр», by field ID | See above |
| Token inside the `api` container | A separate container that only runs for the daily copy | The web app never holds the token |
| Saving with an unknown list is not described | See decision 8 | |

## Decisions (approving the plan approves these)

| # | Decision | Why |
|---|---|---|
| 1 | New required question «Фильтр»: «Солиогүй / өөрийнх нь» or «Манайхаас». Nothing is chosen in advance. | A forgotten filter is noticed. Cost: one more tap |
| 2 | «Нийт үнэ (₮)» is renamed «Үйлчилгээний үнэ (₮)» with the note «Фильтр орохгүй». Its ×1 000 rule stays; the filter price is never multiplied. | Otherwise staff keep typing the price *with* filters, and filters are counted twice |
| 3 | A filter price of 1–999₮ is asked about: «Нэг ширхэг нь 45₮ зөв үү?». It is never changed. | The two price fields work differently, so `45` for 45 000 will happen |
| 4 | No service price = the total is not known yet: «Үнэ оруулаагүй · фильтр 90 000₮», and no «Төлсөн». The debt list counts it under «Үнэ оруулаагүй». | Task 3 rule; a part is never shown as the total |
| 5 | "Free" now means **total** 0. Service price 0 with a 90 000₮ filter is a debt and needs a phone. | Ari: task 3 uses the total |
| 6 | Filters can be corrected after saving («Фильтр засах», latest service). One taken off becomes quantity 0, it is not deleted. | Task 4 must send the 0, so the filter goes back into stock |
| 7 | If the service is already «Төлсөн», a correction that changes the total is refused: press «Буцаах» first. Changing the filter without changing the total is fine. | Otherwise 90 000₮ more would count as paid without being paid |
| 8 | If the list is empty (never copied), «Манайхаас» says so and cannot be saved. «Солиогүй / өөрийнх нь» works. | No made-up codes. The deploy copies the list before staff get the new form |
| 9 | Services saved before this task have no filter answer. Their total = their old price, and filters cannot be added to them. | Ari: old services keep their amounts |

Limits: at most 20 different filters, 1–50 pieces each, 0–10 000 000₮ per piece, total at most 100 000 000₮.

Not in this task: oil by package, labour, discount, part payment, direct sales (task 7); sending to Airtable (task 4).

## Money: one rule

`total_mnt = price_mnt + filters_mnt` (service price empty → total empty)

| Case | Service | Filters | Total | Result |
|---|---|---|---|---|
| Normal | 555 000 | 2 × 45 000 | 645 000 | «Төлсөн» or debt of 645 000 |
| Filters free | 555 000 | 1 × 0 | 555 000 | as today |
| Only a filter is charged | 0 | 1 × 45 000 | 45 000 | payment is asked, phone rule applies |
| All free | 0 | none, or × 0 | 0 | payment is not asked |
| Price not known | empty | 2 × 45 000 | empty | «Төлсөн» asks for the price first |
| Old service | 80 000 | not asked | 80 000 | as today |

## Migration 016 (`016_service_filters`)

**Up**

- `products`: `code` (key, «Дотоод код»), `maker_code` («Код»), `name`, `category`, `filter_type`, `airtable_id`, `active`, `updated_at`.
- `service_items`: `service_id`, `product_code`, `quantity` (whole, ≥ 0), `unit_price_mnt` (whole, ≥ 0, **required**).
  Key = service + product, so one filter is never listed twice.
- `service_records.filters_supplied` (true / false; empty = saved before this task).
- `service_records.filters_mnt`: sum of the lines, default 0. Written only by `save_items()`.
- `service_records.total_mnt`: calculated by the database itself (`GENERATED`), so code can never set it wrong.
- The phone rule of 015 (`service_records_debt_has_phone`) is replaced: "price 0" becomes "total 0".

Every existing service: filters 0, total = old price.

**Down**

- `products` and `service_items` stay (the old app ignores them). Every service stays.
- The old app knows one price only. So a service with filters gets **price = total** (555 000 → 645 000), and
  what was added is kept in `service_filters_undo`. The debt shown stays right. An empty price stays empty.
- The new columns go, the phone rule of 015 comes back.

**Up again** takes the filters out of the price again (645 000 → 555 000 + 90 000). If somebody changed the price in the
old app, that new price is the total; if it is smaller than the filters, the filters come back with price 0. The amount
owed is never changed by going back or forward.

## API (contract v0.26)

| Endpoint | Change |
|---|---|
| `GET /products/filters` | New: `{updated_at, filters: [{code, maker_code, name, filter_type}]}`, only active filters, by name |
| `POST /services` | New `items: [{code, quantity, unit_price_mnt}]`. `[]` = none from us; left out = not asked. Unknown code, same code twice, no price: 422, nothing saved |
| `PUT /services/{id}/items` | New: `{items, driver_phone?}`. 422 `paid_amount` (decision 7), 422 `phone_needed` (a free job became a debt), 409 `no_filters` (old service) |
| `POST …/payment`, `PUT …/price` | Same rules, on the total |
| Every service answer | New `items` (code, name, quantity, unit price, line total), `filters_supplied`, `filters_mnt`, `total_mnt`. `amount_due` = total |
| `GET /payments/receivables` | `amount_mnt` and `total_mnt` include filters; without a service price it adds 0 and is counted in `count_no_price` |

A filter that left the list while the form was open is still accepted: it was really used.

## Filter list from Airtable

`backend/airtable/products.py`, run as `python -m backend.airtable.products [--check | --force]`:

- Only `GET`, only the one table. The code has no function that writes.
- `--check` reads Airtable, prints counts and stops. It does not touch the database.
- Copies every filter that has a «Дотоод код» and a name; the others are counted and skipped.
- One transaction. A product that disappeared becomes inactive, because old services point at it.
- **The old list stays** when Airtable is down, answers with an error, or sends no filters or far fewer. The command then ends with an error; the app does not notice.
- "Too many requests" (429): waits 31 seconds and tries once more.
- Prints counts only. The token is never printed, also not in an error.
- Daily at 07:30 (`ocp-airtable-products.timer`): 2–3 requests a day. Airtable's free plan allows 1 000 a month.
- If the list is more than 3 days old, the form shows under the filters: «Жагсаалт 2026-12-24-нийх».

Containers: new `airtable-products` in `docker-compose.prod.yml`, same image as `api`, profile `sync` (never started by
`up -d`), like `artlab-sync`. Only this one gets the Airtable settings.

## Screens

| Screen | Change |
|---|---|
| Service form (both layouts) | After the litres: «Фильтр»: «Солиогүй / өөрийнх нь» / «Манайхаас». «Манайхаас» opens «Ямар фильтр» (search by code or name); each chosen filter gets «Тоо» and «Нэг ширхгийн үнэ (₮)» with the hint «45000 гэж бүтнээр», and shows «2 × 45 000₮ = 90 000₮» |
| Under the prices | «Үйлчилгээ 555 000₮ + фильтр 90 000₮» and, large, «Нийт 645 000₮» |
| Line above «Хадгалах» | Uses the total: «Жолооч төлнө · 9911 0001 · 645 000₮» |
| Success screen | «Нийт: 645 000₮ (фильтр 90 000₮) · Төлсөн» |
| Truck card | Payment block: total, below it the split and the filters («Тест фильтр А × 2»), and «Фильтр засах». History: total and filters |
| Dashboard | Same block; «Авлага» tiles, table and list use the total |
| Plate screen, unpaid box | Total. «Төлсөн» without a price asks for the service price and shows the total |
| Excel | «Үнэ (₮)» becomes «Үйлчилгээний үнэ (₮)»; new «Фильтр», «Фильтрийн үнэ (₮)», «Нийт (₮)». Still one row per service |

Messages: «Фильтр манайхаас орсон эсэхийг сонгоно уу.» · «Орсон фильтрээ сонгоно уу.» · «Фильтр бүрийн нэг ширхгийн үнийг
оруулна уу. Үнэгүй бол 0.» · «Нэг ширхэг нь 45₮ зөв үү?» («Тийм, 45₮» / «Үнэ засах») · «Фильтрийн жагсаалт хоосон байна.» ·
«Төлсөн үйлчилгээний дүн өөрчлөгдөнө. Эхлээд «Буцаах» дарна уу.»

## Review Focus

1. Filter price typed and «Хадгалах» pressed at once: the price is saved, not lost.
2. Filters chosen, then «Солиогүй / өөрийнх нь»: they are not sent and not in the total.
3. The next truck starts empty: no filter, quantity or price of the truck before it.
4. A quick tap while the page redraws does not clear a choice, and a value set by the app reaches the browser (both
   were real bugs in task 3; checked in a real browser, because AppTest cannot see them).
5. Service price 0 + a priced filter, saved without a phone: refused by the form, the API and the database.

## Build steps (tests first in each, commit after each)

- [x] **1. Migration + models.** `016_service_filters.{up,down}.sql`, `backend/api/models.py`, `tests/test_migration_016.py`.
  Tests: every old total = old price; total follows price and filters; price 0 + priced filter without a phone
  refused; line without a price refused; down keeps every row and folds the price; up again splits it; the three
  "changed in the old app" cases keep the amount owed; empty price stays empty.
- [x] **2. Filter list.** `backend/airtable/{__init__,products}.py`, `tests/test_airtable_products.py` (a fake Airtable, no
  network). Tests: two pages; other categories ignored; disappeared = inactive; down, 401, 422, empty answer, no
  filter and far fewer filters keep the old list; 429 waits and retries; `--check` changes nothing; the token is in no output; only `GET`.
- [x] **3. Rules + API.** `backend/common/input_checks.py`, `backend/api/{payments,schemas}.py`, new `routers/products.py`,
  `routers/services.py`, `backend/tools/fix_payer.py`, new `tests/test_filters_api.py`. Tests: every row of the money
  table through the API; nothing saved after a refusal (no truck, no company); each code of `PUT …/items`; quantity 0
  instead of deleting; every task 3 rule again with filters; debts with filters; old services unchanged.
- [x] **4. Form.** `frontend/logic.py`, `api_client.py`, `views/record.py` + UI tests: both layouts, Review Focus 1–4, the
  1–999₮ question, empty and old list, answers survive «Км зөв үү?» and the second-service question.
- [x] **5. Card, dashboard, plate screen, Excel.** `frontend/common.py`, `export.py`, `views/{card,dashboard,record}.py` +
  UI tests. One test compares the total of the same service in all of these places.
- [x] **6. Server parts.** `docker-compose.prod.yml`, `.env.example` (names only), `deploy/systemd/ocp-airtable-products.*`.
  Test: only `airtable-products` gets the Airtable settings, not `api` or `ui`.
- [x] **7. Finish.** `docs/api_contract.md`, `data_dictionary.md`, `deploy.md` section 18, `local/phone.sh` (made-up filters, no
  token). Full `pytest -v`, phone-size browser run, rehearsal on a made-up copy: old app → up → new app → down → old
  app → up. Handoff report, push, CI green.

## Phone test (`bash local/phone.sh`, made-up trucks and filters, no Airtable)

| # | Do this | You should see |
|---|---|---|
| 1 | `1234УБА`, km `212000`, price `555`, «Төлөөгүй», save without a filter answer | «Фильтр манайхаас орсон эсэхийг сонгоно уу.» |
| 2 | «Манайхаас», choose «Тест фильтр А», quantity 2, save without its price | The price is required |
| 3 | Price `45` | «Нэг ширхэг нь 45₮ зөв үү?» when saving; press «Үнэ засах» |
| 4 | Price `45000` | 2 × 45 000₮ = 90 000₮, total 645 000₮ (not 45 000 000) |
| 5 | «Хадгалах» at once | Saved; success screen and card say 645 000₮ |
| 6 | Card: «Фильтр засах», quantity 1 | 600 000₮ |
| 7 | «Төлсөн», then «Фильтр засах», quantity 2 | Refused: «Буцаах» first |
| 8 | New truck, price `0`, filter A for `45000` | Payment is asked, phone required, total 45 000₮ |
| 9 | New truck, price `0`, filter A for `0` | Payment is not asked, «Төлсөн» |
| 10 | New truck, no price, filter A for `45000`, «Төлөөгүй». On its card «Төлсөн» | Asks for the service price, then «Төлсөн» with the total |
| 11 | Dashboard: press «Авлага» on one of them, look at the debts and the Excel file | The same total everywhere |
| 12 | Old truck `5678УБА` | 80 000₮ as before, no filters, no «Фильтр засах» |

## Create the token (Ari, about when deploying)

1. Open https://airtable.com/create/tokens → «Create new token». Name: `oil app read only`.
2. Scopes: add **only** `data.records:read`. Do not add any scope with `write`.
3. Access: add **only** the base «ГЭ CRM V2», not "all workspaces".
4. Create it. It is shown once. Copy it straight into the server's `.env` (next part), nowhere else: not in chat, not in
   a photo, not in a note. Lost or seen by somebody: delete it on the same page and create a new one.

Task 4 needs writing. It gets its own, second token later; this one stays read-only.

## Deploy (Ari runs it; not 03:00-04:00)

`dc` = `docker compose -f docker-compose.prod.yml`, in `~/oil-change-predictor`. The full text goes into deploy.md section 18.

| # | Who | Do | You should see |
|---|---|---|---|
| 1 | Ari | `git status -sb; git rev-parse --short HEAD`; count services and sum of prices | `## main`; write down `<old commit>` and both numbers |
| 2 | Ari | Backup and `deploy/scripts/restore_test.sh` | `backup: OK`, `restore_test: OK` |
| 3 | Claude, after Ari says "merge" | Merge the pull request | CI on `main` green |
| 4 | Ari | `git pull && dc build`, then migrate `--dry-run` | Only `would apply 016_service_filters.up.sql` |
| 5 | Ari | `nano .env`: add `AIRTABLE_READ_TOKEN=` and `AIRTABLE_BASE_ID=` (the id is in the private plan). Then `awk -F= '/^AIRTABLE/{print $1, length($2)}' .env` | Two names with lengths, not the values |
| 6 | Ari | `dc --profile sync run --rm --no-deps airtable-products python -m backend.airtable.products --check` | Counts of products and active filters. An error here: nothing has changed yet, fix it first |
| 7 | Ari | Test the migration on a copy of the live database (as in section 17, step 5) | Same count and sum in all four lines |
| 8 | Ari | `dc stop ui api`, migrate | `applied 016_service_filters.up.sql` |
| 9 | Ari | Copy the list: the command of step 6 without `--check`; then `dc up -d; dc ps` | `products: …, filters: …`; every container `Up` |
| 10 | Ari | Install and start `ocp-airtable-products.timer`; run the service once | `Finished`; next run 07:30 |
| 11 | Ari | Phone, without saving: the filter question and the right filters appear; an old truck shows its old amount. Backup again | |

The app is off from step 8 to 9, about 2 minutes. Airtable down in step 9: run `dc up -d` anyway; staff can save services
without our filters, and step 9 is repeated later.

**Undo**

- Before step 8: `git checkout <old commit> && dc build && dc up -d`. The database has not changed.
- After step 8, without losing a service (do not restore the backup, it deletes newer services):

```bash
systemctl disable --now ocp-airtable-products.timer
systemctl start ocp-backup.service
dc stop ui api
(cat backend/database/migrations/016_service_filters.down.sql;
 echo "DELETE FROM schema_migrations WHERE version = '016';") \
  | dc exec -T db psql -U oil -d oil_change --single-transaction -v ON_ERROR_STOP=1
git checkout <old commit> && dc build && dc up -d
```

You should see `DELETE 1` and no error before `git checkout`. The old app shows the total as the price. Forward again:
`git checkout main`, then steps 4 and 8 to 10.
- Token no longer needed or leaked: delete it at airtable.com/create/tokens. The app keeps working with the last list.

## To check, not yet verified

- The real Airtable answer (I have no access). `--check` proves it before anything changes: expect about 77 filters.
- Whether Airtable tokens expire: not found in the documentation. If it happens, the daily copy fails, the app keeps the
  old list and shows its date.

Sources: [tokens](https://airtable.com/developers/web/guides/personal-access-tokens),
[scopes](https://airtable.com/developers/web/api/scopes), [rate limits](https://airtable.com/developers/web/api/rate-limits),
[monthly limits](https://support.airtable.com/docs/managing-api-call-limits-in-airtable).
