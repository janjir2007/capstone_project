-- =====================================================================
-- Migration 016 UP — filters with their own price (Airtable task 5, plan docs/archive/plans/airtable_5_plan.md)
--
-- products                our copy of the filter list in Airtable (backend/airtable/products.py). A product
--                         that left the list becomes active = false, because old services point at it.
-- service_items           the filters of one service. A mistake is corrected to quantity 0 and the row stays:
--                         task 4 must send that 0, so the filter goes back into stock.
-- service_records:
--   filters_supplied      true / false = the answer on the form. NULL = saved BEFORE this migration (not asked).
--   filters_mnt           sum of quantity * unit_price_mnt. Written only by save_items (backend/api/items.py).
--   total_mnt             price_mnt + filters_mnt, calculated by PostgreSQL itself. NULL while the service
--                         price is empty: then the total is unknown, whatever the filters cost.
--
-- Services that exist now: filters 0, so total = their old price.
--
-- Applied again after an undo (016 down put the total into price_mnt), it takes the filters out of the price
-- again. What the customer owes never changes on the way, also when the price was changed in the old app:
--   price today >= filters   the price typed there was the whole amount -> service price = price - filters
--   price today <  filters   (also 0) the filters come back with price 0; their old prices go to
--                            service_items_zeroed
--   price today empty        stays empty = total unknown
--
-- Run (the runner provides the transaction):  python -m backend.database.migrate
-- Undo: 016_service_filters.down.sql (no service is lost); steps in docs/deploy.md §18
-- =====================================================================

CREATE TABLE IF NOT EXISTS products (  -- both tables survive the undo, so they may exist already
    code        TEXT        PRIMARY KEY CHECK (btrim(code) <> ''),  -- «Дотоод код»
    maker_code  TEXT,                                               -- «Код», the maker's number
    name        TEXT        NOT NULL CHECK (btrim(name) <> ''),
    category    TEXT        NOT NULL,
    filter_type TEXT,
    airtable_id TEXT        NOT NULL,
    active      BOOLEAN     NOT NULL DEFAULT true,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS service_items (
    service_id     BIGINT  NOT NULL REFERENCES service_records (id) ON DELETE CASCADE,
    product_code   TEXT    NOT NULL REFERENCES products (code),
    quantity       INTEGER NOT NULL CHECK (quantity >= 0),
    unit_price_mnt INTEGER NOT NULL CHECK (unit_price_mnt >= 0),
    PRIMARY KEY (service_id, product_code)
);

ALTER TABLE service_records
    ADD COLUMN filters_supplied BOOLEAN,
    ADD COLUMN filters_mnt      INTEGER NOT NULL DEFAULT 0 CHECK (filters_mnt >= 0);

DO $$
BEGIN
    IF to_regclass('service_filters_undo') IS NULL THEN
        RETURN;
    END IF;
    -- A price that is now smaller than its filters: the old app changed it. Keep that amount.
    CREATE TABLE IF NOT EXISTS service_items_zeroed (
        service_id BIGINT NOT NULL REFERENCES service_records (id) ON DELETE CASCADE,
        product_code TEXT NOT NULL, quantity INTEGER NOT NULL, unit_price_mnt INTEGER NOT NULL,
        zeroed_at TIMESTAMPTZ NOT NULL DEFAULT now());
    WITH zeroed AS (
        SELECT i.service_id, i.product_code, i.quantity, i.unit_price_mnt
        FROM service_items i
        JOIN service_filters_undo u ON u.service_id = i.service_id
        JOIN service_records s ON s.id = i.service_id
        WHERE s.price_mnt < u.filters_mnt AND i.unit_price_mnt > 0
    ), kept AS (
        INSERT INTO service_items_zeroed (service_id, product_code, quantity, unit_price_mnt) SELECT * FROM zeroed
    )
    UPDATE service_items i SET unit_price_mnt = 0
    FROM zeroed z WHERE (i.service_id, i.product_code) = (z.service_id, z.product_code);
    -- Every other one: the filters come out of the price, once.
    UPDATE service_records s
    SET filters_supplied = u.filters_supplied,
        filters_mnt = CASE WHEN s.price_mnt < u.filters_mnt THEN 0 ELSE u.filters_mnt END,
        price_mnt = CASE WHEN s.price_mnt < u.filters_mnt THEN s.price_mnt ELSE s.price_mnt - u.filters_mnt END
    FROM service_filters_undo u
    WHERE u.service_id = s.id;
    DROP TABLE service_filters_undo;  -- so a second run can never take them out twice
END $$;

ALTER TABLE service_records
    ADD COLUMN total_mnt INTEGER GENERATED ALWAYS AS (price_mnt + filters_mnt) STORED,
    DROP CONSTRAINT service_records_debt_has_phone;
ALTER TABLE service_records
    -- As in 015, but "nothing owed" is now total 0: service price 0 with a priced filter is a debt.
    ADD CONSTRAINT service_records_debt_has_phone
        CHECK (payer IS NULL OR paid_at IS NOT NULL OR (price_mnt + filters_mnt) IS NOT DISTINCT FROM 0
               OR driver_phone IS NOT NULL);
