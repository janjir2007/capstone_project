-- =====================================================================
-- Migration 017 DOWN — undo 017_airtable_sync.up.sql (Airtable task 4). No service changes, nothing is deleted.
--
-- The record IDs wait in airtable_sync_undo and airtable_changes_undo; 017 UP takes them back. Do not drop these
-- tables: without the IDs, a plate or date changed meanwhile would make a second copy in Airtable.
-- Turn the timer off first. Run (docs/deploy.md §19: the schema_migrations row must go in the same transaction).
-- =====================================================================

ALTER TABLE airtable_sync RENAME TO airtable_sync_undo;
ALTER TABLE airtable_changes RENAME TO airtable_changes_undo;
