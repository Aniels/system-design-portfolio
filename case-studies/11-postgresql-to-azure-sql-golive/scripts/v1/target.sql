CREATE TABLE dbo.accounts(id bigint NOT NULL PRIMARY KEY, balance bigint NOT NULL);
CREATE TABLE dbo.journal(id bigint NOT NULL PRIMARY KEY, amount bigint NOT NULL);
CREATE TABLE dbo.cdc_ledger(commit_lsn varchar(32) NOT NULL PRIMARY KEY, source_xid bigint NOT NULL, change_count int NOT NULL, applied_at datetime2 NOT NULL DEFAULT SYSUTCDATETIME());
CREATE TABLE dbo.app_probe(id int NOT NULL PRIMARY KEY, created_at datetime2 NOT NULL DEFAULT SYSUTCDATETIME());
