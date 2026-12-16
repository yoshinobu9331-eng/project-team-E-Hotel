-- =============================================================================
-- 002_app_user_grants.sql
--
-- Place at: backend/migrations/002_app_user_grants.sql
-- Run AFTER 001_initial_schema.sql, as the Cloud SQL admin user.
--
-- Step 1 (NOT in this file, so no password is ever committed):
--   Create the user 'buffet_app' in the Cloud SQL console
--   (Instance -> Users -> Add user account) with a long random password.
--   The password goes only into backend/.env on the server (DB_PASSWORD).
--
-- Step 2: run the statements below.
--
-- Principle of least privilege:
--   * No DELETE anywhere (foods are soft-deleted, history is append-only).
--   * No DDL (CREATE / ALTER / DROP), no GRANT OPTION, no access to other
--     databases.
--   * Append-only tables get SELECT + INSERT only.
--   * devices: SELECT, plus UPDATE on only the columns the running app changes.
--     The app can never change a device's token or max weight, or add devices.
--     New devices and token changes use scripts/register_device.py with a
--     temporary account (see 003_provisioning_user_grants.sql).
--   * '%' is the normal host for Cloud SQL. Network access is restricted by
--     the instance's private IP and VPC, not by this host value.
-- =============================================================================

-- Accounts and dishes
GRANT SELECT, INSERT, UPDATE ON buffet_system.users            TO 'buffet_app'@'%';
GRANT SELECT, INSERT, UPDATE ON buffet_system.foods            TO 'buffet_app'@'%';

-- Devices: read, and update only the columns the app is allowed to change
GRANT SELECT ON buffet_system.devices TO 'buffet_app'@'%';
GRANT UPDATE (last_sequence, last_seen_at, food_id, tray_tare_g)
  ON buffet_system.devices TO 'buffet_app'@'%';

-- Append-only history
GRANT SELECT, INSERT         ON buffet_system.weight_records       TO 'buffet_app'@'%';
GRANT SELECT, INSERT         ON buffet_system.preparation_records  TO 'buffet_app'@'%';
GRANT SELECT, INSERT         ON buffet_system.waste_records        TO 'buffet_app'@'%';
GRANT SELECT, INSERT         ON buffet_system.customer_events      TO 'buffet_app'@'%';
GRANT SELECT, INSERT         ON buffet_system.audit_logs           TO 'buffet_app'@'%';

-- Reservations change status; customer_state is the single locked counter row
GRANT SELECT, INSERT, UPDATE ON buffet_system.reservations     TO 'buffet_app'@'%';
GRANT SELECT, UPDATE         ON buffet_system.customer_state   TO 'buffet_app'@'%';

-- Verify:
--   SHOW GRANTS FOR 'buffet_app'@'%';
