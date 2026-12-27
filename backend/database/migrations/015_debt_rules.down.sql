-- =====================================================================
-- Migration 015 DOWN — undo 015_debt_rules.up.sql (Airtable task 3). NO service is deleted.
--
-- Every service, price, payment and driver phone stays. Payers, approvers and contracts wait in
-- debt_rules_undo and company_contracts_undo; 015 UP reads them and puts them back. Do not drop those tables.
-- payer_changes (the corrections made by hand) stays as it is.
-- The app before 015 shows a company's debt as the truck's debt.
--
-- Run (docs/deploy.md §17: the schema_migrations row must go in the same transaction).
-- =====================================================================

CREATE TABLE debt_rules_undo AS
SELECT id AS service_id, payer, payer_company_id, approved_by_name, approved_by_position, approved_by_phone
FROM service_records
WHERE payer IS NOT NULL;
ALTER TABLE debt_rules_undo
    ADD PRIMARY KEY (service_id),
    ADD FOREIGN KEY (service_id) REFERENCES service_records (id) ON DELETE CASCADE;

CREATE TABLE company_contracts_undo AS
SELECT id AS company_id, contract_end FROM companies WHERE has_contract;
ALTER TABLE company_contracts_undo
    ADD PRIMARY KEY (company_id),
    ADD FOREIGN KEY (company_id) REFERENCES companies (id) ON DELETE CASCADE;

ALTER TABLE service_records
    DROP CONSTRAINT service_records_company_payer,
    DROP CONSTRAINT service_records_debt_has_phone,
    DROP COLUMN approved_by_phone,
    DROP COLUMN approved_by_position,
    DROP COLUMN approved_by_name,
    DROP COLUMN payer_company_id,
    DROP COLUMN payer;
ALTER TABLE companies
    DROP COLUMN contract_end,
    DROP COLUMN has_contract;
