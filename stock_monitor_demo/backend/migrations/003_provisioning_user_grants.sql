-- =============================================================================
-- 003_provisioning_user_grants.sql
--
-- Place at: backend/migrations/003_provisioning_user_grants.sql
-- Run as the Cloud SQL admin user, ONLY when you need to register a device or
-- rotate its token with scripts/register_device.py.
--
-- Why a separate account: the running web app is deliberately not allowed to
-- create devices or change a device's token (see 002_app_user_grants.sql), so
-- even a compromised web app cannot re-key a Raspberry Pi.
--
-- Step 1 (NOT in this file, so no password is ever committed):
--   Create the user 'buffet_provision' in the Cloud SQL console with a long
--   random password.
-- Step 2: run the statements below.
-- Step 3: run scripts/register_device.py (it asks for this account's password).
-- Step 4: remove the account again when you are done:
--           DROP USER 'buffet_provision'@'%';
-- =============================================================================

GRANT SELECT, INSERT, UPDATE ON buffet_system.devices    TO 'buffet_provision'@'%';
GRANT INSERT                 ON buffet_system.audit_logs TO 'buffet_provision'@'%';

-- Verify:
--   SHOW GRANTS FOR 'buffet_provision'@'%';
