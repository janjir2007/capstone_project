# Airtable task 3: debt rules (who pays, and how we reach them) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkboxes.
> STATUS: approved and built on 2026-12-27, not merged, not deployed. "Changes after approval" below wins over the
> older text of this plan. Deploy steps: docs/deploy.md section 17. Branch `airtable-3-debt-rules`, from `main` @ `0459abd`.

**Goal:** Nobody can save a new unpaid service without a phone to call, and a company can only owe money if it
has a contract and a named person approved it.

**Architecture:** One function holds the rules and is used by the form and the API. The database refuses the
same mistakes as a last guard. Services saved before this task are marked as such and are never checked.

**Tech Stack:** Python 3.11, FastAPI, SQLAlchemy, PostgreSQL 16, Streamlit, pytest. No new packages.

**Spec:** Ari's "Апп-ын засвар ба Airtable холболт", section 3 (outside git), plus Ari's message of 2026-12-27.

## Changes after approval (Ari, 2026-12-27)

1. Partly paid counts as «Төлөөгүй»: the phone is required. The form says so under the choice.
2. Price 0: payment is not asked. No price: «Төлсөн» cannot be chosen, on the form and in the API.
3. A phone must be able to be called: 8 digits, first digit 5–9, not 8 equal digits. Longer prefix lists
   disagree with each other, so only the first digit is checked.
4. Contracts have an optional last day (`companies.contract_end`, `company_contract on "<company>" --until
   YYYY-MM-DD`). After it: no new debt; old debts stay and can be marked paid.
5. One line above «Хадгалах» says who pays and how much. A wrong payer is corrected on the server with
   `backend.tools.fix_payer`: it only previews without `--yes`, and keeps the old values in `payer_changes`.

6. (Added after the review.) A new service without a price cannot be marked «Төлсөн» later either: the card, the
   dashboard and the plate screen ask for the price first, and the API refuses it (`price_needed`). The price of a
   paid service cannot be cleared, or the rule could be walked around. Old services keep today's behaviour.

Also different from the text below: the endpoint is `GET /companies/with-contract`.
Found in a real browser: the chosen «Жолооч» did not reach the browser (AppTest cannot see this); fixed with a test.

## Global Constraints

- No live server, no live database, no `.env`. Ari runs the deploy.
- Only made-up plates, phones and company names in code, tests and docs (public repo).
- No service is ever deleted, also not by the undo.
- The 24-hour rule does not change: not paid -> «Хүлээгдэж байна» -> «Авлага» after `PAYMENT_DUE_HOURS`.
- Payment stays "in full or not at all". Part payments are task 7.6.

## What is missing today

1. The form never asks whether the customer paid. Every service is saved as not paid, and «Төлсөн» is pressed
   later. So "not fully paid when saved" needs a new question on the form.
2. There is no way to say that a company has a contract, and no list of companies in the API.
3. New trucks with a plate all get the company «Тодорхойгүй», so the contract companies are probably not in
   the database yet. They must be added first.

## Decisions (approving the plan approves these)

| # | Decision | Why |
|---|---|---|
| 1 | New required choice on the form: «Төлсөн» / «Төлөөгүй». Nothing is chosen in advance. | A ready-made answer gets saved by mistake. Cost: one more tap |
| 2 | Not paid = «Төлөөгүй» and the price is not 0. An empty price still counts as not paid. | Price 0 already means nothing is owed |
| 3 | The driver's phone is required for every unpaid service, also when a company pays. | Ari's rule; task 7.1 says the same |
| 4 | Contracts are switched on by a command on the server, not by a button in the app. | Everyone uses one password, so a button would let anyone give a company credit |
| 5 | Any company with a contract can pay, not only the truck's own company. | Most trucks have the company «Тодорхойгүй» |
| 6 | The phone rule also holds later: «Авлага», «Буцаах» or a changed price cannot create a debt without a phone. The app then asks for the phone in the same place. | Otherwise «Төлсөн» first and «Буцаах» after would get around the rule |
| 7 | Ending a contract keeps the company's old debts. Only new ones are refused. | The debt is still real |

Not in this task: changing the payer after saving, part payments, Excel columns (task 7), Airtable (task 4).

## The rules in one place

`backend/common/input_checks.py`:

`debt_problems(*, paid: bool, price_mnt: int | None, driver_phone: str | None, payer: str, payer_company_id: int | None, approved_by_name: str | None, approved_by_position: str | None, approved_by_phone: str | None) -> list[str]`

| Case | Text on the screen |
|---|---|
| Nothing chosen (form only) | «Төлбөр төлсөн эсэхийг сонгоно уу.» |
| Not paid, no driver phone | «Төлбөр төлөөгүй тул жолоочийн утас заавал. Утасгүй бол хадгалахгүй.» |
| «Компани», no company chosen | «Төлөх компаниа сонгоно уу.» |
| «Компани», approver not complete | «Компаниас баталсан хүний нэр, албан тушаал, утсыг оруулна уу.» |
| Company without a contract (API) | «Энэ компани гэрээгүй тул авлага бичих боломжгүй.» |

A phone that is not 8 digits keeps today's text. Ari checks the Mongolian texts when approving.

## Migration 015 (`015_debt_rules`)

**Up**

- `companies.has_contract` BOOLEAN NOT NULL DEFAULT false.
- `service_records`: `payer` (`driver` / `company`), `payer_company_id` (-> companies), `approved_by_name`,
  `approved_by_position`, `approved_by_phone` (8 digits).
- `payer` is added empty and only then gets the default `driver`. So **every old service has an empty payer**
  and every new one has `driver`. Empty means "saved before these rules". (Migration 013 did the same.)
- Rule `service_records_debt_has_phone`: payer empty, OR paid, OR price is 0, OR a driver phone. The price test
  is `price_mnt IS NOT DISTINCT FROM 0`: with `= 0`, an empty price would silently pass the rule.
- Rule `service_records_company_payer`: `company` needs the company and all three approver fields; `driver` or
  empty has none of them.
- The contract itself is checked by the API, not by a table rule, because a contract may end later (decision 7).

**Down**

- Copies payer, company and approver to `debt_rules_undo`, and the contracts to `company_contracts_undo`; then
  drops the rules and columns. Every service, price, payment and phone stays.
- **Up again** puts them back. A service that the old app changed so that it breaks a rule keeps an empty payer.

## API (contract v0.25)

| Endpoint | Change |
|---|---|
| `POST /services` | New optional fields: `paid` (default false), `payer` (default `driver`), `payer_company_id`, `approved_by_name`, `approved_by_position`, `approved_by_phone`. Breaking a rule: 422, nothing saved. `paid: true` sets `paid_at` in the same save |
| `POST /services/{id}/payment` | `unpaid` / `undo_paid` that would leave a debt without a phone: 422 `phone_needed`. Optional `driver_phone` fills it. `paid` always works |
| `PUT /services/{id}/price` | Same phone rule, for a price changed from 0 |
| `GET /companies?has_contract=true` | New: id and name, for the list on the form |
| Service answers | New: `payer` (null = old service), `payer_company`, the three approver fields |
| `GET /payments/receivables` | New per truck: the paying companies, and the newest approver's name and phone |

Old services (empty payer) skip every new rule in all of these, so they open and can be marked paid.

Contracts, on the server: `python -m backend.tools.company_contract list | on "<name>" | off "<name>"`. `on` adds
the company if it is new, matches names like the app does (`find_company`), and refuses «Тодорхойгүй».

## Screens that change

| Screen | Change |
|---|---|
| Service form (both layouts) | Under the price: «Төлбөр»: «Төлсөн» / «Төлөөгүй». With «Төлөөгүй»: «Утас» right there, then «Төлөгч»: «Жолооч» (chosen) / «Компани». «Компани» appears only if a contract company exists; it opens the company list and «Нэр», «Албан тушаал», «Утас» |
| Known truck from a photo | The phone moves out of the closed «Тос, жолооч өөрчлөх» part when unpaid, with the note that it comes from the last visit. Otherwise an old driver's number would be saved unseen |
| Success screen | «Үнэ: 85 000₮ · Төлсөн», or who pays |
| Truck card, dashboard history | «Төлөгч: Компани · <name>» and the approver. Old services look as today |
| Payment block (card, dashboard) | A phone field when «Авлага» / «Буцаах» / the price needs one |
| Plate screen, unpaid box | Adds the company name when a company pays |
| Dashboard «Авлагатай машинууд» | Company name, and a second «Залгах» for the approver |

All new text fields send their value while typing (`live="100ms"`), so a quick «Хадгалах» cannot lose the
phone the way it lost the price.

## Review Focus

1. Phone typed and «Хадгалах» pressed at once: the phone is saved, no false error.
2. «Компани» filled in, then changed back to «Жолооч» or «Төлсөн»: the hidden company fields are not sent.
3. The contract ends while the form is open: the API refuses, the form keeps what was typed.
4. An old unpaid service without a phone: opens, gets a price, gets «Төлсөн» and «Буцаах».
5. «Км зөв үү?» or the second-service question appears: the payment answers survive it.

## Build steps (tests first in each, commit after each)

- [x] **1. Migration + models.** `015_debt_rules.{up,down}.sql`, `backend/api/models.py`, `tests/test_migration_015.py`.
  Tests: old rows get an empty payer and `has_contract` false; an old unpaid row without a phone can still be
  changed; new unpaid row without a phone refused, also with an empty price; paid or price 0 accepted; company
  without approver refused; down keeps every row; up again restores; a row that breaks a rule stays empty.
- [x] **2. Rules + saving.** `input_checks.py`, `schemas.py`, `routers/services.py`, `docs/api_contract.md`,
  `tests/test_input_checks.py`, new `tests/test_debt_rules_api.py`. Tests: every row of the rules table through
  the API without the form; after a refusal no service, truck or company was added; unknown company id;
  company without a contract; `paid: true` gives «Төлсөн».
- [x] **3. After saving.** `/payment`, `/price`, `receivables` in `backend/api/payments.py`, `GET /companies` in new
  `routers/companies.py`. Tests: decision 6 for new services; old services keep today's behaviour; ended
  contract keeps its debt.
- [x] **4. Contract command.** `backend/tools/company_contract.py` + tests: on, off, list, new company, same name with
  other spacing, «Тодорхойгүй» refused.
- [x] **5. Screens.** `frontend/logic.py`, `common.py`, `api_client.py`, `views/{record,card,dashboard}.py`,
  `tests/test_ui_logic.py`, `tests/test_ui_app.py`, `tests/test_ui_api_client.py`. Tests: the five Review Focus
  points; both layouts; no «Компани» without contract companies.
- [x] **6. Finish.** `docs/data_dictionary.md`, `docs/deploy.md` section 17, `local/phone.sh` (its test truck is
  saved without a phone, so it must send one). Full `pytest -v`, rehearsal on a made-up database: old app ->
  up -> new app -> down -> old app -> up. Handoff report, then push after Ari's OK, and CI green.

## Phone test (`bash local/phone.sh`, truck `1234УБА`, made-up data)

The script also adds one contract company, «Тест Гэрээт ХХК».

| # | Do this | You should see |
|---|---|---|
| 1 | Fill in a service, choose nothing under «Төлбөр», save | «Төлбөр төлсөн эсэхийг сонгоно уу.» |
| 2 | «Төлөөгүй», empty the phone, save | The phone message, nothing saved |
| 3 | Type `99110001` and press «Хадгалах» at once | Saved, payer «Жолооч» |
| 4 | New service, «Төлсөн», no phone | Saved as «Төлсөн» |
| 5 | On its card press «Буцаах» | The app asks for a phone first |
| 6 | «Төлөөгүй», «Компани» | Only «Тест Гэрээт ХХК» is in the list |
| 7 | Save without the approver, then fill in all three | Refused, then saved. The card and dashboard show the company and approver |
| 8 | Open the old service (saved before the update) without a phone, press «Төлсөн» | Opens, becomes «Төлсөн» |

A second service on the same day also asks «Энэ хоёр дахь үйлчилгээ юу?»: answer «Тийм».

## Deploy (Ari runs it; not 03:00-04:00)

| # | Who | Do | You should see |
|---|---|---|---|
| 1 | Ari | `cd ~/oil-change-predictor; alias dc='docker compose -f docker-compose.prod.yml'; git status -sb; git rev-parse --short HEAD` | `## main` and a commit code: write it down as `<old commit>` |
| 2 | Ari | `systemctl start ocp-backup.service; journalctl -u ocp-backup -n 5 --no-pager; deploy/scripts/restore_test.sh` | `backup: OK`, `restore_test: OK` |
| 3 | Claude, after Ari says "merge" | Merge the pull request | CI on `main` green |
| 4 | Ari | `git pull && dc build && dc run --rm api python -m backend.database.migrate --dry-run` | Only `would apply 015_debt_rules.up.sql` |
| 5 | Ari | `dc stop ui api && dc run --rm api python -m backend.database.migrate && dc up -d && dc ps` | `applied 015_debt_rules.up.sql`, every container `Up` |
| 6 | Ari | `dc exec api python -m backend.tools.company_contract on "<company>"`, once per contract company, then `list` | The right companies |
| 7 | Ari | On the phone: open the form, tap «Төлөөгүй» and «Компани», do **not** save. Open an old unpaid truck | The new fields and the right companies; the old truck opens |

In step 5 the app is stopped first: the old app would be refused by the new table rules. It is off for about
a minute.

**Undo**

- Before step 5: `git checkout <old commit> && dc build && dc up -d`. The database has not changed.
- After step 5, without losing a service (do not restore the backup, it deletes newer services):

```bash
systemctl start ocp-backup.service
dc stop ui api
(cat backend/database/migrations/015_debt_rules.down.sql;
 echo "DELETE FROM schema_migrations WHERE version = '015';") \
  | dc exec -T db psql -U oil -d oil_change --single-transaction -v ON_ERROR_STOP=1
git checkout <old commit> && dc build && dc up -d
```

You should see `DELETE 1` and no error before `git checkout`. The old app then shows a company's debt as the
truck's debt; the company and approver wait in `debt_rules_undo`. Forward again: `git checkout main`, steps 4-5.
- One wrong contract: `dc exec api python -m backend.tools.company_contract off "<company>"`.
