-- GuardBank database schema (MySQL 8 / MariaDB 10.5+)
-- Load it with:  mysql -u root -p < schema.sql
-- WARNING: this drops and recreates the guardbank tables.

CREATE DATABASE IF NOT EXISTS guardbank
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE guardbank;

-- Drop children first, then parents (because of the foreign keys)
DROP TABLE IF EXISTS admin_actions;
DROP TABLE IF EXISTS fx_holdings;
DROP TABLE IF EXISTS fx_rates;
DROP TABLE IF EXISTS bill_shares;
DROP TABLE IF EXISTS bills;
DROP TABLE IF EXISTS loan_emis;
DROP TABLE IF EXISTS loans;
DROP TABLE IF EXISTS fixed_deposits;
DROP TABLE IF EXISTS audit_log;
DROP TABLE IF EXISTS ledger_entries;
DROP TABLE IF EXISTS transactions;
DROP TABLE IF EXISTS accounts;
DROP TABLE IF EXISTS users;

-- 1. users: one row per customer (or admin), with basic KYC fields
CREATE TABLE users (
    id             INT AUTO_INCREMENT PRIMARY KEY,
    full_name      VARCHAR(100) NOT NULL,
    email          VARCHAR(120) NOT NULL UNIQUE,
    phone          VARCHAR(15)  NOT NULL UNIQUE,
    password_hash  VARCHAR(255) NOT NULL,          -- never the plain password
    txn_pin_hash   VARCHAR(255) NULL,              -- transaction PIN, added later
    role           ENUM('customer', 'admin') NOT NULL DEFAULT 'customer',
    -- KYC (know your customer) fields
    date_of_birth  DATE NULL,
    pan_number     CHAR(10) NULL UNIQUE,           -- format like ABCDE1234F
    address        VARCHAR(255) NULL,
    kyc_status     ENUM('PENDING', 'VERIFIED', 'REJECTED') NOT NULL DEFAULT 'PENDING',
    created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- 2. accounts: a user can own one or more bank accounts
CREATE TABLE accounts (
    id              INT AUTO_INCREMENT PRIMARY KEY,
    user_id         INT NOT NULL,
    account_number  CHAR(12) NOT NULL UNIQUE,
    account_type    ENUM('SAVINGS', 'CURRENT') NOT NULL DEFAULT 'SAVINGS',
    upi_id          VARCHAR(60) NOT NULL UNIQUE,   -- e.g. priya@guardbank
    balance         DECIMAL(15, 2) NOT NULL DEFAULT 0.00,
    daily_limit     DECIMAL(15, 2) NOT NULL DEFAULT 50000.00,
    status          ENUM('ACTIVE', 'FROZEN', 'CLOSED') NOT NULL DEFAULT 'ACTIVE',
    created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_accounts_user FOREIGN KEY (user_id) REFERENCES users (id),
    CONSTRAINT chk_balance_not_negative CHECK (balance >= 0)
) ENGINE=InnoDB;

-- 3. transactions: one row per money movement (the "what happened")
CREATE TABLE transactions (
    id               INT AUTO_INCREMENT PRIMARY KEY,
    reference        CHAR(16) NOT NULL UNIQUE,     -- shown to the customer
    txn_type         ENUM('DEPOSIT', 'TRANSFER', 'UPI', 'FD_OPEN', 'FD_PAYOUT', 'LOAN', 'EMI', 'FX_BUY', 'FX_SELL', 'REVERSAL') NOT NULL,
    from_account_id  INT NULL,
    to_account_id    INT NULL,
    amount           DECIMAL(15, 2) NOT NULL,
    status           ENUM('PENDING', 'SUCCESS', 'FAILED', 'FLAGGED', 'REVERSED') NOT NULL DEFAULT 'PENDING',
    description      VARCHAR(140) NULL,
    flag_reason      VARCHAR(255) NULL,             -- the fraud rules this payment matched
    risk_score       TINYINT UNSIGNED NULL,         -- 0 to 100, set on transfers and UPI payments
    reviewed_by      INT NULL,                      -- the admin who approved or reversed it
    reviewed_at      DATETIME NULL,
    created_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_txn_from FOREIGN KEY (from_account_id) REFERENCES accounts (id),
    CONSTRAINT fk_txn_to   FOREIGN KEY (to_account_id)   REFERENCES accounts (id),
    CONSTRAINT fk_txn_reviewer FOREIGN KEY (reviewed_by) REFERENCES users (id),
    CONSTRAINT chk_amount_positive CHECK (amount > 0),
    CONSTRAINT chk_risk_score CHECK (risk_score <= 100),
    INDEX idx_txn_from (from_account_id, created_at),
    INDEX idx_txn_to   (to_account_id, created_at),
    INDEX idx_txn_status (status, created_at)
) ENGINE=InnoDB;

-- 4. ledger_entries: double-entry bookkeeping (the "how the money moved")
-- Every successful transaction writes exactly two rows here:
-- a DEBIT on the account the money leaves and a CREDIT on the account it enters.
CREATE TABLE ledger_entries (
    id              INT AUTO_INCREMENT PRIMARY KEY,
    transaction_id  INT NOT NULL,
    account_id      INT NOT NULL,
    entry_type      ENUM('DEBIT', 'CREDIT') NOT NULL,
    amount          DECIMAL(15, 2) NOT NULL,
    balance_after   DECIMAL(15, 2) NOT NULL,       -- account balance right after this entry
    created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_ledger_txn     FOREIGN KEY (transaction_id) REFERENCES transactions (id),
    CONSTRAINT fk_ledger_account FOREIGN KEY (account_id)     REFERENCES accounts (id),
    CONSTRAINT chk_ledger_amount CHECK (amount > 0),
    INDEX idx_ledger_account (account_id, created_at)
) ENGINE=InnoDB;

-- 5. audit_log: security-relevant events (logins, registrations, transfers)
CREATE TABLE audit_log (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    user_id     INT NULL,                          -- NULL when no one is logged in
    action      VARCHAR(50) NOT NULL,              -- e.g. LOGIN_SUCCESS
    details     VARCHAR(255) NULL,
    ip_address  VARCHAR(45) NULL,                  -- 45 chars fits IPv6
    created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_audit_user FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE SET NULL,
    INDEX idx_audit_user (user_id, created_at)
) ENGINE=InnoDB;

-- 6. fixed_deposits: money locked in for a term, earning interest
CREATE TABLE fixed_deposits (
    id               INT AUTO_INCREMENT PRIMARY KEY,
    user_id          INT NOT NULL,
    account_id       INT NOT NULL,                  -- account the money comes from and returns to
    principal        DECIMAL(15, 2) NOT NULL,
    interest_rate    DECIMAL(5, 2) NOT NULL,        -- annual rate in percent, e.g. 6.50
    interest_type    ENUM('SIMPLE', 'COMPOUND') NOT NULL,
    tenure_months    INT NOT NULL,
    maturity_amount  DECIMAL(15, 2) NOT NULL,       -- worked out when the FD is opened
    opened_on        DATE NOT NULL,
    maturity_date    DATE NOT NULL,
    status           ENUM('ACTIVE', 'MATURED') NOT NULL DEFAULT 'ACTIVE',
    created_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_fd_user    FOREIGN KEY (user_id)    REFERENCES users (id),
    CONSTRAINT fk_fd_account FOREIGN KEY (account_id) REFERENCES accounts (id),
    CONSTRAINT chk_fd_principal CHECK (principal > 0),
    INDEX idx_fd_user (user_id)
) ENGINE=InnoDB;

-- 7. loans: a borrowed sum repaid in equal monthly instalments (EMIs)
CREATE TABLE loans (
    id               INT AUTO_INCREMENT PRIMARY KEY,
    user_id          INT NOT NULL,
    account_id       INT NOT NULL,                  -- account the loan is paid into and EMIs come from
    principal        DECIMAL(15, 2) NOT NULL,
    interest_rate    DECIMAL(5, 2) NOT NULL,        -- annual rate in percent
    tenure_months    INT NOT NULL,
    emi_amount       DECIMAL(15, 2) NOT NULL,
    outstanding      DECIMAL(15, 2) NOT NULL,       -- principal still owed
    status           ENUM('ACTIVE', 'CLOSED') NOT NULL DEFAULT 'ACTIVE',
    opened_on        DATE NOT NULL,
    created_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_loan_user    FOREIGN KEY (user_id)    REFERENCES users (id),
    CONSTRAINT fk_loan_account FOREIGN KEY (account_id) REFERENCES accounts (id),
    CONSTRAINT chk_loan_principal CHECK (principal > 0),
    INDEX idx_loan_user (user_id)
) ENGINE=InnoDB;

-- 8. loan_emis: the repayment schedule, one row per month
CREATE TABLE loan_emis (
    id              INT AUTO_INCREMENT PRIMARY KEY,
    loan_id         INT NOT NULL,
    emi_no          INT NOT NULL,
    due_date        DATE NOT NULL,
    amount          DECIMAL(15, 2) NOT NULL,
    principal_part  DECIMAL(15, 2) NOT NULL,
    interest_part   DECIMAL(15, 2) NOT NULL,
    status          ENUM('PENDING', 'PAID') NOT NULL DEFAULT 'PENDING',
    paid_at         DATETIME NULL,
    CONSTRAINT fk_emi_loan FOREIGN KEY (loan_id) REFERENCES loans (id) ON DELETE CASCADE,
    UNIQUE KEY uq_emi (loan_id, emi_no)
) ENGINE=InnoDB;

-- 9. bills: an expense one user splits with others (split bills feature)
CREATE TABLE bills (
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

-- 10. bill_shares: what each other person owes on a bill, and whether they have paid
CREATE TABLE bill_shares (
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

-- 11. fx_rates: reference exchange rates, INR per 1 unit of each currency (currency exchange)
CREATE TABLE fx_rates (
    id              INT AUTO_INCREMENT PRIMARY KEY,
    code            CHAR(3) NOT NULL UNIQUE,           -- USD, EUR, GBP, ...
    name            VARCHAR(40) NOT NULL,
    rate_inr        DECIMAL(12, 4) NOT NULL,           -- mid rate: INR for 1 unit of this currency
    margin_percent  DECIMAL(5, 2) NOT NULL DEFAULT 1.00,  -- the bank's spread, added on buy and taken off on sell
    updated_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT chk_fx_rate CHECK (rate_inr > 0)
) ENGINE=InnoDB;

-- 12. fx_holdings: how many units of a foreign currency each user holds
CREATE TABLE fx_holdings (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    user_id     INT NOT NULL,
    code        CHAR(3) NOT NULL,
    units       DECIMAL(18, 4) NOT NULL DEFAULT 0.0000,
    CONSTRAINT fk_fx_user FOREIGN KEY (user_id) REFERENCES users (id),
    CONSTRAINT fk_fx_code FOREIGN KEY (code)    REFERENCES fx_rates (code),
    CONSTRAINT chk_fx_units CHECK (units >= 0),
    UNIQUE KEY uq_fx_holding (user_id, code)
) ENGINE=InnoDB;

-- 13. admin_actions: every action an admin takes (who, what, on which record, when).
-- The app only ever inserts here, it never updates or deletes a row.
CREATE TABLE admin_actions (
    id           INT AUTO_INCREMENT PRIMARY KEY,
    admin_id     INT NOT NULL,
    action       VARCHAR(40) NOT NULL,              -- e.g. REVERSE_TXN, FREEZE_ACCOUNT
    target_type  ENUM('TRANSACTION', 'ACCOUNT', 'USER', 'SESSION') NOT NULL,
    target_id    INT NULL,
    note         VARCHAR(255) NULL,                 -- the reason the admin typed
    ip_address   VARCHAR(45) NULL,
    created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_action_admin FOREIGN KEY (admin_id) REFERENCES users (id),
    INDEX idx_action_time (created_at)
) ENGINE=InnoDB;
