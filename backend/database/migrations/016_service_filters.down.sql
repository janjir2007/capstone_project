-- =====================================================================
-- Migration 016 DOWN — undo 016_service_filters.up.sql (Airtable task 5). NO service is deleted.
--
-- The app before 016 knows one price. So price_mnt becomes the TOTAL (service + filters) and the debts it
-- shows stay right. An empty price stays empty. What was added waits in service_filters_undo; 016 UP reads it
-- and takes it out again. Do not drop that table. products and service_items stay as they are.
--
-- Run (docs/deploy.md §18: the schema_migrations row must go in the same transaction).
-- =====================================================================

CREATE TABLE service_filters_undo AS
SELECT id AS service_id, filters_supplied, filters_mnt FROM service_records WHERE filters_supplied IS NOT NULL;
ALTER TABLE service_filters_undo
    ADD PRIMARY KEY (service_id),
    ADD FOREIGN KEY (service_id) REFERENCES service_records (id) ON DELETE CASCADE;

ALTER TABLE service_records DROP CONSTRAINT service_records_debt_has_phone;
ALTER TABLE service_records DROP COLUMN total_mnt;
UPDATE service_records SET price_mnt = price_mnt + filters_mnt WHERE filters_mnt > 0;
ALTER TABLE service_records
    DROP COLUMN filters_mnt,
    DROP COLUMN filters_supplied,
    ADD CONSTRAINT service_records_debt_has_phone
        CHECK (payer IS NULL OR paid_at IS NOT NULL OR price_mnt IS NOT DISTINCT FROM 0 OR driver_phone IS NOT NULL);
