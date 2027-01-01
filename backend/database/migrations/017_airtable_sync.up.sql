-- =====================================================================
-- Migration 017 UP — app -> Airtable (Airtable task 4, plan docs/archive/plans/airtable_4_plan.md)
--
-- airtable_sync      one row per Airtable record the app knows. The record ID is kept, so a service whose plate
--                    or date is changed updates the same record instead of making a second one.
-- airtable_changes   every value the sync changed in Airtable, before and after, for --undo. A row without a
--                    field = the record was created by that run.
--
-- Both hold personal data (names, phones). No foreign key: when a service is deleted in the app its row must
-- stay, so the sync can list it. No existing table changes.
--
-- Run (the runner provides the transaction):  python -m backend.database.migrate
-- Undo: 017_airtable_sync.down.sql keeps both tables under other names; steps in docs/deploy.md §19
-- =====================================================================

DO $$
BEGIN
    IF to_regclass('airtable_sync_undo') IS NOT NULL THEN  -- applied again after an undo: the IDs come back
        ALTER TABLE airtable_sync_undo RENAME TO airtable_sync;
        ALTER TABLE airtable_changes_undo RENAME TO airtable_changes;
        RETURN;
    END IF;

    CREATE TABLE airtable_sync (
        kind        TEXT    NOT NULL CHECK (kind IN ('customer', 'truck', 'service', 'sale', 'goods', 'company')),
        app_key     TEXT    NOT NULL,  -- phone · vehicle id · service id · service id · service id:product · company id
        record_id   TEXT,              -- NULL = not in Airtable yet, or a company that was not found
        name        TEXT,              -- the text of its key field
        sent        JSONB   NOT NULL DEFAULT '{}',   -- {field id: value the app sent last}
        old_sale    BOOLEAN NOT NULL DEFAULT false,  -- a sale that was in Airtable before the app
        sent_hash   TEXT,              -- services only: everything of this service was sent in this state
        failed_hash TEXT,              -- services only: this state was refused ...
        failed_at   TIMESTAMPTZ,       -- ... then; tried again an hour later (a company: a day later)
        sent_at     TIMESTAMPTZ,
        PRIMARY KEY (kind, app_key)
    );
    -- One Airtable record never belongs to two rows (two spellings of one company may share it).
    CREATE UNIQUE INDEX airtable_sync_record_idx ON airtable_sync (record_id) WHERE kind <> 'company';

    CREATE TABLE airtable_changes (
        id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        run        INTEGER     NOT NULL,
        kind       TEXT        NOT NULL,
        record_id  TEXT        NOT NULL,
        field_id   TEXT,               -- NULL = record created
        before     JSONB,
        after      JSONB,
        changed_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX airtable_changes_run_idx ON airtable_changes (run);
END $$;
