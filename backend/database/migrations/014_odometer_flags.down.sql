-- =====================================================================
-- Migration 014 DOWN — undo 014_odometer_flags.up.sql (Airtable task 2). NO service is deleted.
--
-- The app before 014 cannot open a service with neither a km nor engine hours, and its rule refuses one.
-- So a «Спидометр ажиллахгүй» service without hours gets engine_hours = 0: the old app shows it as a mine
-- truck («0 мц»), WITHOUT a reminder, and no km is made up. Everything else on it (oil, price, payment,
-- driver) is untouched. Which services had a tick is kept in odometer_flags_undo; 014 UP reads it, puts
-- the ticks back and removes the 0. Do not drop that table.
--
-- Run (docs/deploy.md §16: the schema_migrations row must go in the same transaction):
--   docker compose exec -T db psql -U oil -d oil_change --single-transaction -v ON_ERROR_STOP=1 \
--       -f /sql/migrations/014_odometer_flags.down.sql \
--       -c "DELETE FROM schema_migrations WHERE version = '014'"
-- =====================================================================

CREATE TABLE odometer_flags_undo AS
SELECT id AS service_id, odometer_broken, odometer_replaced,
       (odometer_broken AND engine_hours IS NULL) AS hours_filled
FROM service_records
WHERE odometer_broken OR odometer_replaced;
ALTER TABLE odometer_flags_undo
    ADD PRIMARY KEY (service_id),
    ADD FOREIGN KEY (service_id) REFERENCES service_records (id) ON DELETE CASCADE;

UPDATE service_records SET engine_hours = 0 WHERE odometer_broken AND engine_hours IS NULL;

ALTER TABLE service_records
    DROP CONSTRAINT service_records_replaced_has_km,
    DROP CONSTRAINT service_records_broken_has_no_km,
    DROP CONSTRAINT service_records_has_meter,
    DROP COLUMN odometer_replaced,
    DROP COLUMN odometer_broken;
ALTER TABLE service_records
    ADD CONSTRAINT service_records_has_meter CHECK (odometer_km IS NOT NULL OR engine_hours IS NOT NULL);
