# Airtable task 1: km, price and plate checks — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (or subagent-driven-development).
> Steps use checkboxes. STATUS: approved by Ari 2026-12-27, built. Deployed with task 2 on 2026-12-27 (`0459abd`).

**Goal:** A made-up km, a price without its last zeros and a Latin plate are caught before they are saved.

**Architecture:** The rules are pure functions in `backend/common/input_checks.py`. The Streamlit form asks
the oil changer; `POST /services` checks the km again, so no client can skip it. No migration.

**Tech Stack:** Python 3.11, FastAPI, Streamlit, pytest. No new packages.

**Spec:** Ari's "Апп-ын засвар ба Airtable холболт", section 1 (kept outside git: it holds real plates).

## Global Constraints

- Only synthetic plates and phones in code, tests and docs (the GitHub repo is public).
- Do not change `PLATE_LETTERS`: `ml/vision/char_cnn.py` builds the trained model's 31 classes from it.
- Plate normalization stays only in `backend/common/plates.py`; `clean_plate` calls it.
- Price rule: replaced on 2026-12-27, see the last section.
- Constants: `MAX_REAL_KM = 3_000_000`, `LOW_PRICE_MNT = 100_000`, `TYPED_LETTERS = PLATE_LETTERS | {З, И, Л, Я}`.
- Mongolian texts exactly as in the spec. No live server, no live database, no `.env`.

## Review Focus

1. A real second service on the same day with the same km: saved after «Ингээд хадгалах» (1, 2).
2. «Тоолуур солисон» confirmed, then the km is edited: the confirmation no longer counts (3).
3. «Тоолуур солисон» together with 1111111: still refused (1, 2).
4. The last service has engine hours only: compare with the newest earlier service that has a km (2).
5. The UI container starts: its image has no `backend/common` today (3).

## Task 1: pure checks

**Files:** create `backend/common/input_checks.py`, `tests/test_input_checks.py`

**Produces:**
- `odometer_problem(km: int, previous_km: int | None = None, same_day: bool = False) -> str | None`
- `price_suggestion(price: int | None) -> int | None`
- `clean_plate(raw: str) -> tuple[str, bool]` (blank -> `ValueError`, from `normalize_plate`)

Code as in the spec, plus `same_day`: an equal km is allowed when the previous service is from that day.

- [x] Write the tests, run `.venv/bin/python -m pytest tests/test_input_checks.py -v`, see them fail:

| Call | Expected |
|---|---|
| `odometer_problem` 1111111 / 11111 / 3_000_001 | a text |
| `odometer_problem` 1111 / 0 / 3_000_000 | None |
| `odometer_problem(200000, 200000)` / `(199999, 200000)` | text with «200 000» |
| `odometer_problem(200000, 200000, same_day=True)` | None |
| `odometer_problem(199999, 200000, same_day=True)` | a text |
| `price_suggestion` 1224 / 100 / 10000 | 1224000 / 100000 / 10000000 |
| `price_suggestion` None / 0 / 99 / 10001 / 85000 / 100000 | None |
| `clean_plate("1234 yba")` | `("1234УВА", True)` |
| `clean_plate("1234ЗАВ")` | `("1234ЗАВ", True)` |
| `clean_plate("HAA")` | `("НАА", False)` |

- [x] Implement, run again, all pass. `tests/test_plates.py` still passes unchanged.

## Task 2: API

**Files:** `backend/api/schemas.py`, `backend/api/routers/services.py`, `docs/api_contract.md` (v0.23),
`tests/test_api_data.py`

**Consumes:** `odometer_problem`, `clean_plate`. **Produces:** `ServiceCreate.odometer_replaced: bool = False`.

- The check runs in `create_service` after the same-day duplicate check (a double tap still gets its 409).
  A problem -> 422 with the Mongolian text, nothing saved.
- Previous km = newest service on or before `service_date` that has a km. `odometer_replaced=true` skips
  only this comparison. The flag is not stored: the pace engine already flags the lower km `not_higher`
  and falls back to the 75-day reminder.
- `create_vehicle` stores the clean plate in `identifier`. Fleet numbers stay as typed; old rows are task 2's cleanup.

- [x] Write the tests, see them fail:
  - 1111111 -> 422, also with `odometer_replaced=true`; no vehicle or service row is left behind.
  - lower km -> 422; the same body with `odometer_replaced=true` -> 201 and the reading is flagged `not_higher`.
  - previous service has hours only, the one before has a km -> compared with that km.
  - same day, same km, `force=true` -> 201.
  - backdated service -> compared only with services before it.
  - new plate `"1234 yba"` -> `identifier == "1234УВА"`; fleet number `"ht-12"` stays `"ht-12"`.
- [x] Implement; update existing tests that expect the typed plate back (e.g. `"4321 убд"`).
- [x] Run the API tests against a local Postgres; they SKIP without one.

## Task 3: form and UI image

**Files:** `frontend/logic.py`, `frontend/views/record.py`, `frontend/Dockerfile`, `frontend/Dockerfile.dockerignore`,
`tests/test_ui_logic.py`, `tests/test_ui_app.py`, `tests/test_deploy.py`

- **Km:** impossible km -> error, no way past it. Not higher than the last km -> the spec's text with
  «Тоолуур солисон» and «Гүйлтээ засах» (replaces «Ингээд хадгалах»). The confirmed km is remembered;
  another km asks again. Payload gets `odometer_replaced: true` only when confirmed.
  `odometer_warning` and `odometer_question` are removed.
- **Price:** the amount is shown large under the field while typing (`live="400ms"`). The field itself is no
  longer rewritten to "85 000": rewriting during typing could move the cursor. On save, a suggestion shows
  «1 224 000₮ гэж бичих гэсэн үү?»: «Тийм» puts it in the field and saves, «Үнэ засах» goes back (not «Засах»: the plate has that button),
  «Үгүй, 1 224₮ зөв» saves as typed (Q1).
- **Plate:** `_set_checked` keeps the clean plate, so the form and the success screen show it. A NEW plate of
  another shape gets the orange note «4 тоо, 3 үсэг байх ёстой»; it does not block.
- **Image:** copy `backend/common/__init__.py`, `plates.py`, `input_checks.py` (standard library only) and allow
  them in the dockerignore.

- [x] Write the tests, see them fail:
  - 1111111 -> error, nothing posted, no «Тоолуур солисон» button.
  - lower km -> question; «Тоолуур солисон» -> posted with the flag; km edited after it -> asked again.
  - 1224 -> nothing posted; «Тийм» -> 1224000; «Үнэ засах» -> nothing posted; «Үгүй…» -> 1224.
  - a lower km AND 1224: both questions, one after the other, then one post with both answers.
  - `"1234 yba"` -> form shows «1234УВА»; `"HAA"` -> orange note; a fleet number gets no note.
  - every `backend.common` module the UI imports, directly or through another, is copied by the Dockerfile.
- [x] Implement in both layouts («Машин танигдлаа» and «Үйлчилгээ бүртгэх»).

## Task 4: verify and hand over

- [x] Full test suite, with Postgres running so the database tests are not skipped.
- [ ] Build the UI image and start it; the login page opens.
- [ ] Ari tries 1111111, 1224 and "HAA" on a phone against the local app with synthetic data.
- [ ] Handoff report, `git status`, Ari's OK, then commit, push the branch and open a PR (CI runs on it).

## Not in this task

«Спидометр ажиллахгүй» (task 2), cleaning old rows (task 2), Messenger replies for plates with З/И/Л/Я.

## Added by Ari before the commit (2026-12-27)

- Same plate, same day: «Энэ машиныг өнөөдөр аль хэдийн бүртгэсэн. Энэ хоёр дахь үйлчилгээ юу?». Saved only
  after «Тийм, хоёр дахь үйлчилгээ», and the form is read again, so an edit made meanwhile is not lost.
- The pull request stays unmerged until task 2 is ready.

## New price rule (Ari, 2026-12-27; replaces every price rule above)

TOTAL service price only: new service, «Үнэ оруулах», «Үнэ засах» (truck card and dashboard share one panel).

- 1-9 999 -> x 1 000 without asking (555 -> 555 000, 1224 -> 1 224 000). 0 stays 0, empty stays empty.
- 10 000-99 999 -> kept, asked first: «Үнэ 85 000₮ зөв үү?». 100 000 and more -> kept.
- The full amount is shown large before saving.
- Converted once, in the form (`frontend/logic.py` `service_total`). A stored price nobody edited is never
  converted again. The API stores what it gets.
- Not for unit prices (per litre, per pack, filters) in task 7.
- Found on the way: a «Хадгалах» right after the last key, with the field still focused, saved no price.
  Both price fields now send their value 0.1 s after the last key.
