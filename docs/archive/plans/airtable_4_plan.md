# Airtable task 4: app → Airtable, one way — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkboxes.
> STATUS: approved by Ari on 2027-01-01, built, not deployed. "Changes after approval" wins over the older text. Branch `airtable-4-sync`, from `main` @ `2537ec7`.

**Goal:** Every service, its sale and its goods appear in Airtable by themselves, once, with the same amounts as in the app.

**Architecture:** A separate container compares our database with what it sent before, every 10 minutes. Only changed
services go to Airtable. Our database is the master; the web app never talks to Airtable and does not know the token.

**Tech Stack:** Python 3.11, psycopg, PostgreSQL 16, `urllib`, pytest. No new packages.

**Spec:** the private plan (outside git), sections 4, 7.2 and 7.3, plus Ari's rules of 2027-01-01, which win.

## Global Constraints

- One way only. The code never deletes a record in Airtable and never creates a company or a product there.
- No live server, database, `.env` or Airtable for Claude. Ari creates the token and runs the deploy.
- No token, base ID, real plate, phone, name or money total in git. The repository is public.
- Logs hold counts only. Details (plates, names, amounts) appear only on Ari's screen.
- No service is changed or deleted in our database. No change on the phone screens.

## Changes after approval (Ari, 2027-01-01)

1. The base is on the **Team** plan, so the timer stays at 10 minutes.
2. The app may empty a field in Airtable only when the value there is exactly what the app sent last. Otherwise it
   stays and is listed. «Буцаах»: «Төлсөн дүн» becomes 0 and «Төлсөн огноо» is cleared, if both came from the app.
3. The sale's total follows the service's «Үнэ» by itself, also for old sales, and is 0 with a warning while «Үнэ» is
   empty. So decision 9 and "To check in Airtable" need nothing.
4. The API refuses an oil code as a filter.
5. Token scopes: `data.records:read`, `data.records:write`, `schema.bases:read`. The code has no delete request.
6. All field IDs and choices are given (`backend/airtable/fields.py`). «Нэр» of a customer is written only when it is empty.
   New trucks get «Эх сурвалж» = «Апп». No other field is written, no new choice is ever created.
7. «Тос» has three choices. Another grade is not written and is listed, like its missing oil row.

Decided while building:

8. "What the app itself sent" is taken literally: a value that was already in Airtable and only equal to ours is not ours.
   So «Буцаах» on one of the 64 imported services keeps the payment in Airtable and lists it.
9. A service saved before the payer question has no payer: its payer, company and, if the sale exists, buyer type are not touched.
10. A record with another «Апп ID» than ours is never taken over; the service is held back and listed.
11. A record we know that was deleted in Airtable is not made again: the service is held back and listed.

## What differs from the private plan

| Private plan | This plan | Why |
|---|---|---|
| Price without filters; no sale | Total; one «Борлуулалт» per service | Ari's new rules |
| Fields by name | Fields by ID | Renaming a column would stop the sync, or write to the wrong one |
| `typecast: true` | `false` | A misspelled choice must be an error, not a guess |
| Only a hash per service is kept | Airtable record IDs of every row are kept | A changed plate or date must update the same record |
| Writes without looking | Reads the same records first, writes only fields that differ | Rule "never replace a filled value with an empty one", and a dry run that shows the truth |
| `08..22:00/10` | `08..21:00/10` and `22:00` | The old line also runs until 22:50 |
| Token in the `api` container | Own container `airtable-sync` | Ari's rule |

## Decisions (approving the plan approves these)

| # | Decision | Why |
|---|---|---|
| 1 | **«Төлсөн» taken back with «Буцаах»:** if the app itself sent that payment, «Төлсөн дүн» becomes **0**, not empty. «Төлсөн огноо» stays and the case is listed. If the payment was typed in Airtable, nothing is changed, only listed. | Otherwise Airtable would show a debt as paid forever. 0 follows the rule "no empty over a filled value" |
| 2 | The first real sync is started by hand with the number of services that should be new: `--first --new 2`. Another number: it stops before writing. The timer does nothing until then. | A wrong key would make copies of old services |
| 3 | Before a value is overwritten, the old one is kept in our database. `--undo <run>` puts the old values back. | Airtable restores a snapshot only as a **new** base, never in place |
| 4 | The write token also gets `schema.bases:read`. `--check` then verifies every field, its type and its choices before anything is sent. | It reads the structure only, no data |
| 5 | Trucks without a plate (fleet numbers) are not sent; they are counted and listed. | The keys in Airtable are made from the plate |
| 6 | A customer is created only from a phone that can be called (`phone_problem`). A filler like 99999999 is listed. | Otherwise different people become one customer |
| 7 | An oil grade without a product («Бусад») sends the service and the sale, but no oil row; it is listed. | No guess about the stock |
| 8 | A company that pays is searched by name (capitals and spaces ignored). Not found, or found twice: the service is sent without the company link, listed, and searched again once a day. | Our database has no «Регистр». Companies are never created |
| 9 | If a price or filter of one of the 64 old services is changed later, «Үнэ» is updated, the sale is not, and the case is listed. | Ari's rule: «Ажлын хөлс» and «Нэгж үнэ» of old sales are not written |

## Needed from Ari before building

1. **Which Airtable plan is the base on?** From Airtable's own help pages:

   | | Free | Team |
   |---|---|---|
   | API calls a month, whole workspace | 1 000, then blocked until the next month (30 days of grace, once) | 100 000, then slower |
   | Records in the whole base | 1 000 | 50 000 |

   A run without changes makes 0 calls. A run with changes makes up to about 11 (5 reads, 6 writes), for up to 10
   services together. With 6 such runs a day that is about 2 000 a month: **too many for Free.** Every service also
   adds at least 3 records. On Free, the timer should be every 2 hours (at most 8 runs a day, still about the limit).
2. **Field IDs and types** of the fields below. In Airtable: open the table → field manager → «Manage fields» → column
   «Field ID». The names come from the private plan; the exact spelling of choices matters too.

| Table | Fields |
|---|---|
| Харилцагч `tbldL2nomIifGnyal` | Утасны түлхүүр · Утас · Нэр |
| Машин `tbljpzSPoKPKqg91y` | Улсын дугаар · Спидометр ажиллахгүй · Одоогийн харилцагч |
| Үйлчилгээ `tblVoiy3BDa3mBbnd` | Апп ID · Үйлчилгээ · Огноо · Хэд дэх үйлчилгээ · Тос · Литр · Гүйлт (км) · Спидометр ажиллахгүй · Тоолуур солисон (`fld2nW2Rqz6SiD9hl`) · Үнэ · Төлсөн дүн · Төлсөн огноо · Төлбөр хянах · Жолооч (тухайн үеийн) · Утас (тухайн үеийн) · Машин · Харилцагч · Төлбөр хариуцагч · Төлөх компани · Компаниас баталсан хүн |
| Борлуулалт `tblAYUhQ9e35Nh0mp` | Түлхүүр · Огноо · Худалдан авагчийн төрөл · Харилцагч · Компани · Үйлчилгээ · Ажлын хөлс · Эх сурвалж |
| Барааны хөдөлгөөн `tbl2Q1OyfV7giWVlN` | Мөр · Төрөл · Огноо · Бараа · Тоо хэмжээ · Нэгж · Нэгж үнэ · Үйлчилгээ · Борлуулалт |
| Компани `tblaaB70ce51qegV6` (only read) | the name |

The five keys («Утасны түлхүүр», «Улсын дугаар», «Үйлчилгээ», «Түлхүүр», «Мөр») must be typed fields, not formulas:
Airtable cannot match on a formula.

## What is written

Order: customer → truck → service → sale → goods. Each step uses the record IDs of the one before.

| Table | Values |
|---|---|
| Customer (key: phone) | Phone; name from the newest service with that phone |
| Truck (key: plate) | From its **newest** service only: «Спидометр ажиллахгүй» (unticked when that service has a km again) and the current customer |
| Service (key: `plate · date`, the second one that day `plate · date · 2`) | «Үнэ» = `total_mnt`. «Төлсөн дүн» = `total_mnt` when paid, or when the total is 0 (0 is sent as 0); otherwise not sent. «Төлсөн огноо» = the day of `paid_at` in Ulaanbaatar. km empty with a broken odometer. «Тоолуур солисон» = `odometer_replaced`. Payer fields only when our service has a payer; the approver as one text: name, position, phone |
| Sale (key: the service key) | Date, customer, service, «Ажлын хөлс» = `price_mnt`, «Эх сурвалж» = «Апп», buyer type «Эцсийн хэрэглэгч» or, when a company pays, «Гэрээт компани (B2B)» with the company. **Never «Төлсөн дүн»** |
| Goods, oil (key: `service key · TOS-015`) | Litres, «л», «Нэгж үнэ» = 0, type «Үйлчилгээ», linked to the service **and** the sale |
| Goods, filter (key: `service key · FLT-901`) | Pieces, «ш», «Нэгж үнэ» = price of one piece, linked to both |

- 10W-40 = TOS-013, 15W-40 = TOS-015, 20W-50 = TOS-011. Grade corrected later: the old oil row gets quantity 0.
- A removed filter gets quantity 0. No goods row is ever deleted.
- **The 64 old services** are recognised by their sale: «Эх сурвалж» = «Өмнөх бүртгэл». For them source, «Ажлын хөлс» and
  «Нэгж үнэ» are never written. This is remembered, so it also holds later.
- An empty price, payment, phone, name, customer or company is never sent over a filled one: listed instead.

**To check in Airtable:** a service with filters but no service price has an empty «Үнэ», but the sale can still add up
the filters by its own formula. If it does, the sale shows a part as the total. That formula is on the Airtable side.

## Migration 017 (`017_airtable_sync`)

**Up**, two new tables; nothing changes in the existing ones:

- `airtable_sync`: one row per Airtable record. `kind` (customer, truck, service, sale, goods, company), `app_key` (phone,
  vehicle id, service id, service id + product code, company id), `record_id` (unique), `name` (the key text), `sent_hash`,
  `sent` (the last values the app sent, needed for decision 1), `old_sale`, `failed_at`, `sent_at`. No foreign keys: the
  row must stay when a service is deleted in the app, so that it can be listed.
- `airtable_changes`: run number, record ID, field, value before, value after. For `--undo`.

Both hold personal data (names, phones), like the rest of our database. They are in the normal backup.

**Down** renames them to `airtable_sync_undo` and `airtable_changes_undo`; **up again** takes them back. Without the
record IDs, a plate or date changed meanwhile would make a second copy.

## How a run works

1. Lock, so that two runs never work together. Read our services; compare with `sent_hash`. Nothing new: stop, **0 calls**.
2. Read the touched records in Airtable: by record ID when known, otherwise by key. A key found twice: that service is
   listed and not sent.
3. Work out creates and changes, **only fields that differ**. `--dry-run` uses exactly this step and prints it.
4. Save the old values, then write: at most 10 records a request, at most 4 requests a second, 31 seconds wait after a 429.
   New record IDs are saved at once. New rows use upsert on the key, so a lost answer cannot make a second copy.
5. A service is marked as sent only when **all** its steps worked. Otherwise everything of that service is checked
   again in the next run.
6. Airtable refuses one record in a group of 10: the group is sent again one by one, so one bad service does not stop
   the others. A refused service is tried again once an hour, so it does not use up the API calls.

Airtable down: the run ends with an error in the log, the app does not notice, the next run continues.

| Command (`python -m backend.airtable.sync …`) | Does |
|---|---|
| `--check` | Token, tables, fields, types, choices. Writes nothing |
| `--dry-run` | Compares **all** services with Airtable: counts, the totals of both sides (services, total, paid, debt, litres; old and new services apart), each create and change field by field, and the list below. Works only in a terminal, so it cannot end up in a log |
| `--first --new N` | The first real sync (decision 2) |
| no option | Normal run, used by the timer. Log: `airtable sync: 2 services sent, 0 failed, 1 to look at` |
| `--undo <run>` | Puts the old values of that run back where Airtable still has ours. Records created by the run are listed, not deleted |

**List "to look at"** (in `--dry-run`): an empty value over a filled one · deleted in the app · company not found · phone
that cannot be called · oil without a product · no plate · key found twice · old service whose sale no longer fits ·
payment taken back.

## Products (the 07:30 copy)

- `products.py` also copies TOS-013, TOS-015 and TOS-011, by «Дотоод код». It keeps the read-only token.
- The picker already shows only the category «Фильтр». **To fix:** `unknown_codes` in `backend/api/items.py` accepts every
  product, so the API would take oil as a filter. It must accept only filters.
- "Far fewer than last time" counts filters only. If an oil is missing, the filters are copied as usual, the command
  ends with an error, and the sync sends nothing until all three are there.

## Containers and timer

`airtable-sync` in `docker-compose.prod.yml`: image `ocp-api:prod`, profile `sync`. Only it gets `AIRTABLE_WRITE_TOKEN`; it does not get
the read token. `airtable-products` does not get the write token. `api` and `ui` get neither.
`ocp-airtable-sync.timer`: 08:00–22:00 Asia/Ulaanbaatar, every 10 minutes.

## Review Focus

1. Airtable accepted a new record, but the answer was lost: the next run finds it by key, no second copy.
2. Two services on one day, and the first one gets another date: both keep their own record.
3. Somebody filled a phone or payment in Airtable that is empty in the app: it stays.
4. The newest service is deleted or gets an older date: the truck follows the service that is newest now.
5. The same phone with two different names, and a phone corrected on a service: the right customer is linked, no name lost.

## Build steps (tests first in each, commit after each)

- [x] **1. Migration.** `017_airtable_sync.{up,down}.sql`, `tests/test_migration_017.py`, table lists in the older tests. Tests: no
  service changes; up, down, up keeps every record ID; deleting a service keeps its row.
- [x] **2. Products.** `products.py`, `items.py`, their tests. Tests: three oils copied; never in `GET /products/filters`; refused in
  `POST /services` and `PUT …/items`; missing oil = error, filters still copied.
- [x] **3. What to send.** `backend/airtable/fields.py` (IDs), `records.py` (our row → fields, no network),
  `tests/test_airtable_records.py`. Tests: every row of "What is written"; total empty, 0 and with filters; paid, not paid, taken
  back; company; old sale; grade changed; filter removed; second service that day.
- [x] **4. Sync.** `client.py` (shared reading, writing, waiting), `sync.py`, `tests/test_airtable_sync.py` with a **fake Airtable** in memory
  that behaves like the real one: leaves out empty fields and unticked boxes, upsert with 0, 1 and 2 matches, 10
  records at most, refuses formulas and unknown choices, 429, 5xx, lost answers. Tests: second run = 0 calls; 64 old
  ones matched, none created; each step failing once, then complete without copies; plate and date changed; Review
  Focus 1–5; dry run writes nothing and equals the real run; wrong `--new` writes nothing; undo; the log holds no name,
  plate, phone, amount or token; no DELETE request exists.
- [x] **5. Server parts.** Compose, `.env.example` names, `deploy/systemd/ocp-airtable-sync.{service,timer}`. Tests: who gets which token;
  the timer's hours.
- [x] **6. Finish.** `data_dictionary.md`, `deploy.md` section 19, notes. Full `pytest -v`, rehearsal on a made-up copy with the fake Airtable
  (64 old + 2 new services; old app → up → first sync → second run → undo → down → up), push, CI green, handoff report.

Not in this task: direct sales, oil by package, opened barrels, discount, part payment (task 7); reading anything back.

## Create the write token (Ari, about when deploying)

1. https://airtable.com/create/tokens → «Create new token». Name: `oil app sync write`.
2. Scopes: `data.records:read`, `data.records:write`, `schema.bases:read`. Nothing else.
3. Access: **only** the base «ГЭ CRM V2».
4. Copy it straight into the server's `.env` as `AIRTABLE_WRITE_TOKEN`. Not in chat, a photo or a note.

With this scope a token can also delete records (Airtable has no scope without it). Our code has no function that
deletes, but the token itself must be kept like a password. The read-only token is not touched.

## Deploy and first sync (becomes `deploy.md` section 19, with exact commands)

Not at 03:00–04:00 or 07:30. Stop if a result differs.

| # | Step | You should see | Undo |
|---|---|---|---|
| 1 | Look first: version, number of services, free disk | Write them down | – |
| 2 | Backup + restore test | `OK` twice | – |
| 3 | Write token into `.env` | Count `1`, not the value | Delete the token on the Airtable page |
| 4 | Merge the pull request, CI green, `git pull`, build, migration test on a copy | The same counts in start, up, down, up | `git checkout <old commit>`, build, `up -d` |
| 5 | Migrate, `up -d`, copy the products once | 017 applied; filters and 3 oils | Migration 017 down; no service is touched |
| 6 | `--check` | Every table and field OK | – |
| 7 | **Airtable: take a snapshot** (base history → Snapshots → Take a snapshot) | It is in the list | – |
| 8 | `--dry-run` | **2** new services, 0 old ones created. Old services: 64, and total, paid, debt and litres equal to your numbers in Airtable. Each difference is a change made in the app since then: check them one by one | – |
| 9 | `--first --new 2` | `2 created`, and the number of changed ones from step 8 | `--undo <run>`; the created records are listed for deleting by hand |
| 10 | The normal command again | `0 services sent` | – |
| 11 | In Airtable: 66 services, no double key, old sales still «Өмнөх бүртгэл», the two new ones with sale, oil row and links | – | – |
| 12 | Turn on the timer | The next run time | `systemctl disable --now ocp-airtable-sync.timer` |

If services are saved between now and the deploy, the numbers 2 and 66 grow by the same number.

**Stop or go back later:** turning off the timer is enough; the app works without it and the old app ignores the new tables.
Turned on again, it sends what changed meanwhile.
