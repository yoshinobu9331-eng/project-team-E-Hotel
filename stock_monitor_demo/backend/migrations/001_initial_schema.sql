-- =============================================================================
-- 001_initial_schema.sql
-- Buffet Food Remaining Weight Management System
--
-- Place at: backend/migrations/001_initial_schema.sql
-- Target:   MySQL 8.0.16+ (Cloud SQL for MySQL 8.0), InnoDB, utf8mb4
--
-- Conventions
--   * All DATETIME values are stored in UTC. The app connects with
--     time_zone = '+00:00' and converts to Asia/Tokyo (JST) for display
--     and for daily/monthly grouping in reports.
--   * Nothing is ever deleted. Foods are soft-deleted (deleted_at), users and
--     devices are deactivated (is_active). All foreign keys use RESTRICT so
--     history can never disappear by accident.
--   * Append-only tables (never UPDATE or DELETE rows):
--       weight_records, preparation_records, waste_records,
--       customer_events, audit_logs
--   * Never put passwords, tokens, or other secrets into audit_logs.details.
-- =============================================================================

CREATE DATABASE IF NOT EXISTS buffet_system
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;

USE buffet_system;

SET NAMES utf8mb4;

-- -----------------------------------------------------------------------------
-- users: chef and manager accounts. Role comes from this table only.
-- login_id is case-insensitive unique (collation utf8mb4_0900_ai_ci).
-- password_hash holds an Argon2id hash. Plaintext is never stored.
-- failed_login_count / locked_until support per-account lockout.
-- -----------------------------------------------------------------------------
CREATE TABLE users (
  id                  BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  login_id            VARCHAR(50)     NOT NULL,
  password_hash       VARCHAR(255)    NOT NULL,
  role                ENUM('chef', 'manager') NOT NULL,
  is_active           TINYINT(1)      NOT NULL DEFAULT 1,
  failed_login_count  INT UNSIGNED    NOT NULL DEFAULT 0,
  locked_until        DATETIME(3)     NULL,
  last_login_at       DATETIME(3)     NULL,
  created_at          DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at          DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
                                      ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uq_users_login_id (login_id),
  CONSTRAINT chk_users_login_id_len CHECK (CHAR_LENGTH(login_id) >= 3)
) ENGINE = InnoDB;

-- -----------------------------------------------------------------------------
-- foods: one row per registered dish.
-- current_baseline_g = net food weight (tray not included) that currently counts
-- as 100%. The chef sets it when registering the dish and again at every refill
-- (based on customers expected and closing time), so it can change over time.
-- It is always updated in the same transaction that inserts the matching
-- preparation_records row, which keeps the history of every baseline.
-- Status rule used by the app:
--   percent >  low_threshold_percent      -> Normal
--   percent >  refill_threshold_percent   -> Low
--   percent <= refill_threshold_percent   -> Refill Required
-- Delete button = soft delete (sets deleted_at); history stays intact.
-- active_name makes the name unique among NON-deleted foods only.
-- -----------------------------------------------------------------------------
CREATE TABLE foods (
  id                        BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  name                      VARCHAR(100)    NOT NULL,
  current_baseline_g          DECIMAL(10, 2)  NOT NULL,
  low_threshold_percent     DECIMAL(5, 2)   NOT NULL DEFAULT 50.00,
  refill_threshold_percent  DECIMAL(5, 2)   NOT NULL DEFAULT 30.00,
  created_by                BIGINT UNSIGNED NOT NULL,
  deleted_at                DATETIME(3)     NULL,
  deleted_by                BIGINT UNSIGNED NULL,
  active_name               VARCHAR(100)
                            GENERATED ALWAYS AS (IF(deleted_at IS NULL, name, NULL)) VIRTUAL,
  created_at                DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at                DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
                                            ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uq_foods_active_name (active_name),
  CONSTRAINT fk_foods_created_by FOREIGN KEY (created_by) REFERENCES users (id),
  CONSTRAINT fk_foods_deleted_by FOREIGN KEY (deleted_by) REFERENCES users (id),
  CONSTRAINT chk_foods_name_len CHECK (CHAR_LENGTH(TRIM(name)) >= 1),
  CONSTRAINT chk_foods_baseline CHECK (current_baseline_g > 0 AND current_baseline_g <= 100000),
  CONSTRAINT chk_foods_thresholds CHECK (
    refill_threshold_percent > 0
    AND refill_threshold_percent < low_threshold_percent
    AND low_threshold_percent <= 100
  )
) ENGINE = InnoDB;

-- -----------------------------------------------------------------------------
-- devices: the Raspberry Pi (one now, more possible later).
-- token_hash   = SHA-256 hex of the device's random token. The token itself is
--                stored only on the Pi.
-- tray_tare_g  = weight of the empty tray, subtracted from the gross reading.
-- max_weight_g = highest GROSS weight (tray + food) the server accepts from this
--                device. Set it from the load cell's rated capacity when the device
--                is registered. It protects data quality, not the metal: keep real
--                loads well below the cell's rated capacity.
-- food_id      = the dish currently on this device's tray. Changing it does not
--                alter history, because every weight_record stores its own food_id.
-- last_sequence = highest accepted sequence number (replay protection).
-- -----------------------------------------------------------------------------
CREATE TABLE devices (
  id             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  device_code    VARCHAR(64)     NOT NULL,
  token_hash     CHAR(64)        NOT NULL,
  tray_tare_g    DECIMAL(10, 2)  NOT NULL DEFAULT 0.00,
  max_weight_g   DECIMAL(10, 2)  NOT NULL,
  food_id        BIGINT UNSIGNED NULL,
  is_active      TINYINT(1)      NOT NULL DEFAULT 1,
  last_sequence  BIGINT UNSIGNED NOT NULL DEFAULT 0,
  last_seen_at   DATETIME(3)     NULL,
  created_at     DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at     DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
                                 ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uq_devices_device_code (device_code),
  UNIQUE KEY uq_devices_token_hash (token_hash),
  KEY idx_devices_food_id (food_id),
  CONSTRAINT fk_devices_food FOREIGN KEY (food_id) REFERENCES foods (id),
  CONSTRAINT chk_devices_max_weight CHECK (max_weight_g > 0 AND max_weight_g <= 100000),
  CONSTRAINT chk_devices_tare CHECK (tray_tare_g >= 0 AND tray_tare_g < max_weight_g)
) ENGINE = InnoDB;

-- -----------------------------------------------------------------------------
-- weight_records: append-only measurement history.
-- gross_weight_g    = calibrated reading from the Pi (food + tray)
-- net_weight_g      = gross - tray tare, never below 0 (computed by the service)
-- remaining_percent = net / foods.current_baseline_g * 100 at the time of receipt
--                     (NULL if the device had no food assigned)
-- is_heartbeat      = 1 when sent by the periodic heartbeat, 0 when sent
--                     because the weight changed
-- measured_at       = time on the Pi (UTC); received_at = server time (UTC)
-- UNIQUE (device_id, sequence_number) is the database-level replay guard.
-- -----------------------------------------------------------------------------
CREATE TABLE weight_records (
  id                 BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  device_id          BIGINT UNSIGNED NOT NULL,
  food_id            BIGINT UNSIGNED NULL,
  sequence_number    BIGINT UNSIGNED NOT NULL,
  gross_weight_g     DECIMAL(10, 2)  NOT NULL,
  net_weight_g       DECIMAL(10, 2)  NULL,
  remaining_percent  DECIMAL(6, 2)   NULL,
  is_heartbeat       TINYINT(1)      NOT NULL DEFAULT 0,
  measured_at        DATETIME(3)     NOT NULL,
  received_at        DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uq_weight_device_sequence (device_id, sequence_number),
  KEY idx_weight_food_measured (food_id, measured_at),
  KEY idx_weight_measured (measured_at),
  CONSTRAINT fk_weight_device FOREIGN KEY (device_id) REFERENCES devices (id),
  CONSTRAINT fk_weight_food FOREIGN KEY (food_id) REFERENCES foods (id),
  CONSTRAINT chk_weight_gross CHECK (gross_weight_g >= 0 AND gross_weight_g <= 100000),
  CONSTRAINT chk_weight_net CHECK (net_weight_g IS NULL OR net_weight_g >= 0),
  CONSTRAINT chk_weight_percent CHECK (remaining_percent IS NULL OR remaining_percent >= 0)
) ENGINE = InnoDB;

-- -----------------------------------------------------------------------------
-- preparation_records: initial preparation and every refill (append-only).
-- record_type 'initial' = first preparation, 'refill' = food added later.
-- amount_g           = how much food was added (or first prepared).
-- weight_before_g    = net weight on the tray just before the refill (NULL for 'initial').
-- baseline_weight_g  = net weight that becomes 100% after this record. The chef
--                      chooses it each time, so it can differ from refill to refill.
-- Used for the chef's refill log and the manager's "how much to prepare /
-- refill" analysis.
-- -----------------------------------------------------------------------------
CREATE TABLE preparation_records (
  id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  food_id      BIGINT UNSIGNED NOT NULL,
  record_type  ENUM('initial', 'refill') NOT NULL,
  amount_g           DECIMAL(10, 2)  NOT NULL,
  weight_before_g    DECIMAL(10, 2)  NULL,
  baseline_weight_g  DECIMAL(10, 2)  NOT NULL,
  note         VARCHAR(255)    NULL,
  recorded_by  BIGINT UNSIGNED NOT NULL,
  recorded_at  DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_prep_food_recorded (food_id, recorded_at),
  KEY idx_prep_type_recorded (record_type, recorded_at),
  CONSTRAINT fk_prep_food FOREIGN KEY (food_id) REFERENCES foods (id),
  CONSTRAINT fk_prep_user FOREIGN KEY (recorded_by) REFERENCES users (id),
  CONSTRAINT chk_prep_amount CHECK (amount_g > 0 AND amount_g <= 100000),
  CONSTRAINT chk_prep_baseline CHECK (baseline_weight_g > 0 AND baseline_weight_g <= 100000),
  CONSTRAINT chk_prep_before CHECK (weight_before_g IS NULL OR weight_before_g >= 0)
) ENGINE = InnoDB;

-- -----------------------------------------------------------------------------
-- waste_records: food loss (append-only).
-- leftover_weight_g  = how much food was left over
-- discarded_weight_g = how much of that was thrown away
-- -----------------------------------------------------------------------------
CREATE TABLE waste_records (
  id                  BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  food_id             BIGINT UNSIGNED NOT NULL,
  leftover_weight_g   DECIMAL(10, 2)  NOT NULL,
  discarded_weight_g  DECIMAL(10, 2)  NOT NULL,
  reason              ENUM('end_of_service', 'expired', 'spoiled', 'other')
                      NOT NULL DEFAULT 'end_of_service',
  note                VARCHAR(255)    NULL,
  recorded_by         BIGINT UNSIGNED NOT NULL,
  recorded_at         DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_waste_food_recorded (food_id, recorded_at),
  KEY idx_waste_recorded (recorded_at),
  CONSTRAINT fk_waste_food FOREIGN KEY (food_id) REFERENCES foods (id),
  CONSTRAINT fk_waste_user FOREIGN KEY (recorded_by) REFERENCES users (id),
  CONSTRAINT chk_waste_amounts CHECK (
    leftover_weight_g >= 0
    AND discarded_weight_g >= 0
    AND discarded_weight_g <= leftover_weight_g
    AND leftover_weight_g <= 100000
  )
) ENGINE = InnoDB;

-- -----------------------------------------------------------------------------
-- reservations: confirmed bookings. Only a party size and an optional short
-- label (for example "Table 5"). Avoid storing personal names.
-- -----------------------------------------------------------------------------
CREATE TABLE reservations (
  id                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  party_size        SMALLINT UNSIGNED NOT NULL,
  reference_label   VARCHAR(50)     NULL,
  reservation_time  DATETIME(3)     NULL,
  status            ENUM('confirmed', 'checked_in', 'cancelled')
                    NOT NULL DEFAULT 'confirmed',
  created_by        BIGINT UNSIGNED NOT NULL,
  created_at        DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at        DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
                                    ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_reservations_status (status),
  CONSTRAINT fk_reservations_user FOREIGN KEY (created_by) REFERENCES users (id),
  CONSTRAINT chk_reservations_party CHECK (party_size BETWEEN 1 AND 500)
) ENGINE = InnoDB;

-- -----------------------------------------------------------------------------
-- customer_state: exactly one row (id = 1) holding the live counts.
-- The service locks this row (SELECT ... FOR UPDATE) inside a transaction, so
-- two staff members can never corrupt the counts. UNSIGNED columns make the
-- database refuse any change that would push a count below zero.
-- -----------------------------------------------------------------------------
CREATE TABLE customer_state (
  id              TINYINT UNSIGNED NOT NULL,
  current_count   INT UNSIGNED     NOT NULL DEFAULT 0,
  expected_count  INT UNSIGNED     NOT NULL DEFAULT 0,
  updated_at      DATETIME(3)      NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
                                   ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  CONSTRAINT chk_customer_state_singleton CHECK (id = 1)
) ENGINE = InnoDB;

INSERT INTO customer_state (id, current_count, expected_count) VALUES (1, 0, 0);

-- -----------------------------------------------------------------------------
-- customer_events: append-only ledger of every headcount change, with the
-- resulting counts. Rules applied by the service layer:
--   walk_in_arrival       current  +party_size
--   checkout              current  -party_size
--   reservation_confirmed expected +party_size
--   reservation_cancelled expected -party_size
--   reservation_check_in  expected -party_size AND current +party_size
-- Manager reports can join these rows with weight data by time.
-- -----------------------------------------------------------------------------
CREATE TABLE customer_events (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  event_type      ENUM('walk_in_arrival', 'checkout', 'reservation_confirmed',
                       'reservation_cancelled', 'reservation_check_in') NOT NULL,
  party_size      SMALLINT UNSIGNED NOT NULL,
  reservation_id  BIGINT UNSIGNED NULL,
  current_after   INT UNSIGNED    NOT NULL,
  expected_after  INT UNSIGNED    NOT NULL,
  created_by      BIGINT UNSIGNED NOT NULL,
  created_at      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_customer_events_created (created_at),
  KEY idx_customer_events_reservation (reservation_id),
  CONSTRAINT fk_customer_events_reservation FOREIGN KEY (reservation_id) REFERENCES reservations (id),
  CONSTRAINT fk_customer_events_user FOREIGN KEY (created_by) REFERENCES users (id),
  CONSTRAINT chk_customer_events_party CHECK (party_size BETWEEN 1 AND 500),
  CONSTRAINT chk_customer_events_reservation CHECK (
    (event_type IN ('reservation_confirmed', 'reservation_cancelled', 'reservation_check_in'))
    = (reservation_id IS NOT NULL)
  )
) ENGINE = InnoDB;

-- -----------------------------------------------------------------------------
-- audit_logs: important actions (logins, failed logins, account changes,
-- food add/delete, threshold changes, device assignment). Append-only.
-- user_id is NULL when the actor is unknown (for example a failed login).
-- details must never contain passwords, tokens, or other secrets.
-- -----------------------------------------------------------------------------
CREATE TABLE audit_logs (
  id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id      BIGINT UNSIGNED NULL,
  action       VARCHAR(64)     NOT NULL,
  entity_type  VARCHAR(50)     NULL,
  entity_id    BIGINT UNSIGNED NULL,
  details      JSON            NULL,
  ip_address   VARCHAR(45)     NULL,
  created_at   DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_audit_created (created_at),
  KEY idx_audit_user (user_id),
  KEY idx_audit_action (action),
  CONSTRAINT fk_audit_user FOREIGN KEY (user_id) REFERENCES users (id)
) ENGINE = InnoDB;
