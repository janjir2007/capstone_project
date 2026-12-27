-- =====================================================================
-- Migration 014 UP — broken / replaced odometer (Airtable task 2, plan docs/archive/plans/airtable_2_plan.md)
--
-- odometer_broken    «Спидометр ажиллахгүй»: the km could not be read. An honest tick instead of a made-up
--                    1111111. Such a service has no km (engine hours may still be given).
-- odometer_replaced  «Тоолуур солисон»: the km starts again from this service.
-- Km per day is never calculated across either of them (backend/api/history.py, backend/common/features.py).
--
-- Applied again after an undo, it puts the ticks back from odometer_flags_undo (see 014 down).
--
-- Run (the runner provides the transaction):  python -m backend.database.migrate
-- Undo: 014_odometer_flags.down.sql (no service is lost); steps in docs/deploy.md §16
-- =====================================================================

ALTER TABLE service_records
    ADD COLUMN odometer_broken   BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN odometer_replaced BOOLEAN NOT NULL DEFAULT false;

ALTER TABLE service_records DROP CONSTRAINT service_records_has_meter;

DO $$
BEGIN
    IF to_regclass('odometer_flags_undo') IS NOT NULL THEN
        UPDATE service_records s
        SET odometer_broken   = u.odometer_broken,
            odometer_replaced = u.odometer_replaced,
            engine_hours      = CASE WHEN u.hours_filled THEN NULL ELSE s.engine_hours END
        FROM odometer_flags_undo u
        WHERE u.service_id = s.id;
        DROP TABLE odometer_flags_undo;
    END IF;
END $$;

ALTER TABLE service_records
    ADD CONSTRAINT service_records_has_meter
        CHECK (odometer_km IS NOT NULL OR engine_hours IS NOT NULL OR odometer_broken),
    ADD CONSTRAINT service_records_broken_has_no_km CHECK (NOT (odometer_broken AND odometer_km IS NOT NULL)),
    ADD CONSTRAINT service_records_replaced_has_km  CHECK (NOT odometer_replaced OR odometer_km IS NOT NULL);
