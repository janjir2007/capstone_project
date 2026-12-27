# Airtable task 2: broken and replaced odometers — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkboxes.
> STATUS: approved by Ari 2026-12-27, built, deployed the same day (`0459abd`). Cleanup done: 7 km, 2 prices, 19 plates.

**Goal:** A truck whose odometer does not work is saved with an honest tick, still gets a reminder by days, and
km per day is never calculated across a replaced odometer.

**Architecture:** Two flags on `service_records`. All pace rules stay in `backend/api/pace.py` and
`backend/api/history.py`; the other files stop reading "no km" as "mine truck". Same branch and pull request
as task 1; both are deployed together.

**Tech Stack:** Python 3.11, FastAPI, SQLAlchemy, PostgreSQL 16, Streamlit, pytest. No new packages.

**Spec:** Ari's "Апп-ын засвар ба Airtable холболт", section 2 (outside git: it holds real plates), plus Ari's
additions of 2026-12-27 (`odometer_replaced`; cleanup right after the deploy, backup first).

## Global Constraints

- No live server, no live database, no `.env`. Ari runs the deploy and the cleanup.
- Real plates never enter git (public repo). Tests use synthetic plates.
- Mongolian label exactly: «Спидометр ажиллахгүй».
- A broken odometer has no km: reminder by days only (`REMINDER_DAYS`, 75), never a «Км шалгах» message.
- Mine trucks (engine hours, not broken) behave exactly as today.

## Different from the spec

1. `airtable_sync` moves from migration 014 to task 4. Task 7.3 needs Airtable record IDs in it, which the
   spec's table does not have, and nothing uses the table before task 4.
2. Migration 014 also gets `odometer_replaced`.
3. Two places the spec does not list also block broken trucks: the Messenger reminder
   (`routers/messenger.py`) and the km form on the truck card.
4. The cleanup stops by itself when the counts are not 7 and 2, instead of a person comparing numbers.

## Review Focus

1. A broken truck is repaired: the tick is removed, a km is typed, and it is compared with the last real km.
2. Broken AND engine hours given: still a reminder by days.
3. Replaced meter, then the next normal service: pace counts from the replacement, not from the old meter.
4. A driver sends a km by Messenger for a broken truck: nothing is saved, he gets «манай ажилтан шалгаад холбогдоно».
5. The tick is set after a wrong km was typed: the hidden km is not sent and does not block the save.

## Every place that reads an empty km as a mine truck

Checked on `airtable-1-input-checks` @ `fe47c23`. The first group must change; the second is safe as it is.

| File and line | Today, with no km | Change |
|---|---|---|
| `backend/database/schema.sql:77` (rule in the live database) | refused without engine hours | migration 014 allows a broken odometer |
| `backend/api/schemas.py:119` | 422 without engine hours | allowed when broken |
| `backend/api/schemas.py:507` | `DueReminder.odometer_km` must be a number | may be null |
| `backend/api/history.py:86-88` (`meter`) | reads engine hours; crashes when they are empty too | never called for a broken service without hours |
| `backend/api/history.py:104` (`schedule_of`) | mine truck: no reminder | broken: reminder on day 75, no km check |
| `backend/api/history.py:113` (`service_reading`) | crashes when hours are empty | no reading row |
| `backend/api/routers/services.py:213` + the `service_reading` call below it | no interval (right), then the crash above | skip the reading |
| `backend/api/routers/readings.py:66` | crashes when hours are empty | 422 with a clear Mongolian text |
| `backend/api/routers/reminders.py:100` | left out of the reminder list | broken stays in |
| `backend/api/routers/reminders.py:159` | «Илгээсэн» refused | broken allowed |
| `backend/api/routers/messenger.py:171` | Messenger reminder refused | broken allowed |
| `frontend/logic.py:146-151` (`service_meter_text`) | shows «—» | shows «Спидометр ажиллахгүй» |
| `frontend/logic.py:829` | error: give km or hours | no error when ticked |
| `frontend/views/card.py:101` (km form) | offers to type a km the API refuses | explains instead |
| `frontend/views/dashboard.py:433-438` | meter text of the history | gets the new text from `service_meter_text` |

Safe: `backend/api/pace.py:129` (not reached for a broken truck), `backend/api/messenger/refs.py:27` and
`backend/api/routers/km_checks.py:70,120` (no km question: right for a broken odometer),
`backend/api/messenger/flow.py:171` (the refusal happens earlier), `backend/api/prediction.py:144` (empty km
is allowed), `frontend/common.py:651`, `frontend/logic.py:1052`, `frontend/views/record.py:404,508` and
`frontend/views/dashboard.py:398` (no target km is shown: right).

## Task 1: migration 014 and the model

**Files:** create `backend/database/migrations/014_odometer_flags.{up,down}.sql`, `tests/test_migration_014.py`;
modify `backend/api/models.py` and the migration lists in `tests/test_api_data.py`, `tests/test_seed_demo.py`

**Produces:** `ServiceRecord.odometer_broken: bool`, `ServiceRecord.odometer_replaced: bool` (default false)

- `service_records_has_meter`: km OR engine hours OR `odometer_broken`.
- `service_records_broken_has_no_km`: NOT (`odometer_broken` AND km is set).
- `service_records_replaced_has_km`: NOT `odometer_replaced` OR km is set.
- Down: puts the old rule back; it fails while a service without any meter exists (written in the file).

- [ ] Tests first: up, down, up again; existing rows get false/false; each rule refuses a wrong row; down fails
  with a broken service. See them fail, implement, see them pass, commit.

## Task 2: API, pace and reminders

**Files:** `backend/api/schemas.py`, `history.py`, `routers/{services,reminders,messenger,readings}.py`,
`backend/common/features.py`, `backend/api/prediction.py`, `docs/api_contract.md` (v0.24), and their tests

**Produces:** `ServiceCreate.odometer_broken: bool = False`; both flags in `ServiceOut`;
`DueReminder.odometer_km: int | None`; `gets_reminder(service: ServiceRecord) -> bool` in `history.py`
(has a km, or is broken), used by the reminder list, «Илгээсэн» and the Messenger reminder.

- `schedule_of`: latest service broken -> no pace, no km check, reminder on service day + 75.
  Latest service replaced -> the previous service is ignored. Driver km after the replacement still count.
- `service_reading`: replaced -> no comparison with the old meter, so it is not flagged. Broken without
  hours -> no reading row is saved.
- `readings.py`: a km for a broken truck -> 422 with a Mongolian message.
- `features.py`: optional column `odometer_replaced`; km per day and late share start again at the last
  replacement. Without the column (training data) the result is identical, so no retraining.

- [ ] Tests first, see them fail:
  - broken without km -> 201; broken with km -> 422; replaced without km -> 422; no meter, no tick -> 422.
  - broken: not in the reminder list on day 74, in it on day 75; «Илгээсэн» works; never in the km-check list.
  - broken with a driver phone that asked to stop -> no reminder. Mine truck -> still no reminder.
  - 200 000 -> replaced 5 000 -> no pace; next service 15 000 after 50 days -> 200 km/day.
  - replaced 5 000, driver sends 8 000 after 10 days -> 300 km/day.
  - 200 000 -> broken -> 199 000 without «Тоолуур солисон» -> 422.
  - Messenger km for a broken truck -> not saved, «staff will check» reply.
  - features: same table as before without the column; no negative km per day with it.
- [ ] Implement, run the API tests with Postgres, commit.

## Task 3: form and card

**Files:** `frontend/logic.py`, `frontend/views/record.py`, `frontend/views/card.py`, `tests/test_ui_logic.py`,
`tests/test_ui_app.py`

- Tick «Спидометр ажиллахгүй» under the km field in both layouts. Ticked -> the km field is disabled and the
  payload has `odometer_broken: true` and no km. Pre-ticked when the truck's last service was broken.
- Card, history and «Өмнөх удаа» show «Спидометр ажиллахгүй» where the km would be. No target km.
  The card's km form explains instead of showing an API error.

- [ ] Tests first, see them fail:
  - tick, save -> posted without km; tick after typing 1111111 -> saved, no error.
  - last service broken -> pre-ticked; untick and type a lower km than the last real one -> asked.
  - card and history of a broken truck open without an error and show the text.
- [ ] Implement, phone-size browser check, commit.

## Task 4: cleanup file and hand over

**Files:** `docs/plans/airtable_2_cleanup.sql` (**git-ignored**, real plates); `docs/deploy.md` (steps, no plates)

- One transaction: the 7 made-up km -> broken, km and target emptied, their 'service' readings deleted; the 2
  prices 1224 -> 1 224 000; plates in capital Cyrillic. It counts the rows it changed. Not exactly 7 and 2 ->
  error, everything undone.
- Tried on the throwaway database with synthetic rows: right counts -> saved; one row missing -> nothing changed;
  second run -> nothing changed.

Order on the server (Ari runs it, I give exact commands):

1. Backup: `systemctl start ocp-backup.service`, check «backup: OK».
2. Merge the pull request, `git pull`, build, migrate (014), start.
3. Try one tick and one price on the phone.
4. Backup again, then run the cleanup file.
5. Check three of the seven trucks on the card.

- [ ] Full suite with Postgres, UI image and CI green, handoff report.

## Not in this task

Airtable (task 4), «Авлага» protection (task 3), changing 75 days for broken trucks.
A replaced meter that shows a HIGHER km than the old one is not noticed: the form only asks when the km is lower.

## Added by Ari with the approval (2026-12-27)

1. Km per day is never calculated across a broken odometer either: it starts again from the first real km
   after the repair (`countable_previous` in `history.py`, `_restarts` in `features.py`).
2. The pre-filled tick can be unticked. The km is compared with the last REAL km: broken visits and made-up
   values (an old 1111111) are skipped, in the API and in the form.
3. Going back loses no service: 014 down keeps every row and remembers the ticks in `odometer_flags_undo`.
   Steps and effects: `docs/deploy.md` §16.

The ML model is not retrained or replaced.
4. More than 1 500 km a day since the last real km -> the form asks «Км зөв үү?» (`fast_km_question` in
   `frontend/logic.py`). A question only, the API accepts the km. Not asked right after a broken visit (point 1).
