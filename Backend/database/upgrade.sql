-- GuardBank: add the split bills and currency exchange features to a database that
-- already has the earlier schema loaded. Safe to run more than once, and it keeps your
-- existing data (unlike schema.sql, which drops the tables).
--   mysql -u <user> -p < database/upgrade.sql
-- or paste this whole file into your hosted database's SQL editor.

USE guardbank;

-- 1. allow the two currency-exchange transaction types on the existing table
ALTER TABLE transactions
  MODIFY COLUMN txn_type
  ENUM('DEPOSIT', 'TRANSFER', 'UPI', 'FD_OPEN', 'FD_PAYOUT', 'LOAN', 'EMI', 'FX_BUY', 'FX_SELL') NOT NULL;

-- 2. new tables for split bills and currency exchange
CREATE TABLE IF NOT EXISTS bills (
    id                  INT AUTO_INCREMENT PRIMARY KEY,
    creator_user_id     INT NOT NULL,
    receive_account_id  INT NOT NULL,                  -- the creator's account that collects the shares
    description         VARCHAR(140) NOT NULL,
    total_amount        DECIMAL(15, 2) NOT NULL,
    status              ENUM('OPEN', 'SETTLED') NOT NULL DEFAULT 'OPEN',
    created_at          DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_bill_creator FOREIGN KEY (creator_user_id)    REFERENCES users (id),
    CONSTRAINT fk_bill_account FOREIGN KEY (receive_account_id) REFERENCES accounts (id),
    CONSTRAINT chk_bill_total CHECK (total_amount > 0),
    INDEX idx_bill_creator (creator_user_id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS bill_shares (
    id              INT AUTO_INCREMENT PRIMARY KEY,
    bill_id         INT NOT NULL,
    debtor_user_id  INT NOT NULL,
    amount          DECIMAL(15, 2) NOT NULL,
    status          ENUM('UNPAID', 'PAID') NOT NULL DEFAULT 'UNPAID',
    reference       CHAR(16) NULL,                     -- the transfer reference once this share is paid
    reminded_at     DATETIME NULL,                     -- when the creator last nudged this person
    reminder_count  INT NOT NULL DEFAULT 0,
    paid_at         DATETIME NULL,
    CONSTRAINT fk_share_bill   FOREIGN KEY (bill_id)        REFERENCES bills (id) ON DELETE CASCADE,
    CONSTRAINT fk_share_debtor FOREIGN KEY (debtor_user_id) REFERENCES users (id),
    CONSTRAINT chk_share_amount CHECK (amount > 0),
    INDEX idx_share_debtor (debtor_user_id, status)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS fx_rates (
    id              INT AUTO_INCREMENT PRIMARY KEY,
    code            CHAR(3) NOT NULL UNIQUE,           -- USD, EUR, GBP, ...
    name            VARCHAR(40) NOT NULL,
    rate_inr        DECIMAL(12, 4) NOT NULL,           -- mid rate: INR for 1 unit of this currency
    margin_percent  DECIMAL(5, 2) NOT NULL DEFAULT 1.00,  -- the bank's spread, added on buy and taken off on sell
    updated_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT chk_fx_rate CHECK (rate_inr > 0)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS fx_holdings (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    user_id     INT NOT NULL,
    code        CHAR(3) NOT NULL,
    units       DECIMAL(18, 4) NOT NULL DEFAULT 0.0000,
    CONSTRAINT fk_fx_user FOREIGN KEY (user_id) REFERENCES users (id),
    CONSTRAINT fk_fx_code FOREIGN KEY (code)    REFERENCES fx_rates (code),
    CONSTRAINT chk_fx_units CHECK (units >= 0),
    UNIQUE KEY uq_fx_holding (user_id, code)
) ENGINE=InnoDB;

-- 3. sample reference exchange rates (INR per 1 unit); INSERT IGNORE so re-running is safe
INSERT IGNORE INTO fx_rates (code, name, rate_inr, margin_percent) VALUES
  ('USD', 'United States dollar', 83.5000, 1.00),
  ('EUR', 'Euro', 90.2000, 1.00),
  ('GBP', 'British pound', 105.7500, 1.00),
  ('AED', 'UAE dirham', 22.7500, 1.00),
  ('SGD', 'Singapore dollar', 62.3000, 1.00),
  ('AUD', 'Australian dollar', 55.1000, 1.00),
  ('CAD', 'Canadian dollar', 61.4000, 1.00),
  ('JPY', 'Japanese yen', 0.5600, 1.00);
