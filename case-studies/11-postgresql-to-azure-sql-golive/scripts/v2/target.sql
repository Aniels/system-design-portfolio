CREATE SCHEMA r2c;
CREATE TABLE r2c.accounts(id bigint PRIMARY KEY,balance bigint NOT NULL);
CREATE TABLE r2c.journal(id bigint PRIMARY KEY,amount bigint NOT NULL);
CREATE TABLE r2c.cdc_ledger(commit_lsn varchar(32) PRIMARY KEY,source_xid bigint NOT NULL,change_count int NOT NULL,applied_at datetime2 NOT NULL DEFAULT SYSUTCDATETIME());