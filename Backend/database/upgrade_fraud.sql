-- GuardBank: add the fraud analysis tables and columns to a database that already has
-- the earlier schema (and upgrade.sql) loaded. Keeps your existing data.
-- Run it once:  mysql -u <user> -p < Backend/database/upgrade_fraud.sql
-- or paste this whole file into your hosted database's SQL editor.

USE guardbank;

-- 1. reversal as a transaction type, and REVERSED as a status
ALTER TABLE transactions
  MODIFY COLUMN txn_type
  ENUM('DEPOSIT', 'TRANSFER', 'UPI', 'FD_OPEN', 'FD_PAYOUT', 'LOAN', 'EMI', 'FX_BUY', 'FX_SELL', 'REVERSAL') NOT NULL;
ALTER TABLE transactions
  MODIFY COLUMN status
  ENUM('PENDING', 'SUCCESS', 'FAILED', 'FLAGGED', 'REVERSED') NOT NULL DEFAULT 'PENDING';

-- 2. risk score and review columns
ALTER TABLE transactions ADD COLUMN risk_score TINYINT UNSIGNED NULL AFTER flag_reason;
ALTER TABLE transactions ADD COLUMN reviewed_by INT NULL AFTER risk_score;
ALTER TABLE transactions ADD COLUMN reviewed_at DATETIME NULL AFTER reviewed_by;
ALTER TABLE transactions ADD INDEX idx_txn_status (status, created_at);

-- 3. the admin action log
CREATE TABLE IF NOT EXISTS admin_actions (
    id           INT AUTO_INCREMENT PRIMARY KEY,
    admin_id     INT NOT NULL,
    action       VARCHAR(40) NOT NULL,
    target_type  ENUM('TRANSACTION', 'ACCOUNT', 'USER', 'SESSION') NOT NULL,
    target_id    INT NULL,
    note         VARCHAR(255) NULL,
    ip_address   VARCHAR(45) NULL,
    created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_action_admin FOREIGN KEY (admin_id) REFERENCES users (id),
    INDEX idx_action_time (created_at)
) ENGINE=InnoDB;

-- 4. give older transfers a score from the rules they already matched
UPDATE transactions
SET risk_score = LEAST(100,
      40 * (COALESCE(flag_reason, '') LIKE '%large amount%')
    + 30 * (COALESCE(flag_reason, '') LIKE '%new payee%')
    + 25 * (COALESCE(flag_reason, '') LIKE '%rapid transfers%')
    + 15 * (COALESCE(flag_reason, '') LIKE '%late night%'))
WHERE txn_type IN ('TRANSFER', 'UPI') AND risk_score IS NULL;
