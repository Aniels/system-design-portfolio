CREATE TABLE accounts(id bigint PRIMARY KEY,balance bigint NOT NULL);
CREATE TABLE journal(id bigint PRIMARY KEY,amount bigint NOT NULL);
CREATE TABLE admission(id int PRIMARY KEY,enabled boolean NOT NULL);
INSERT INTO admission VALUES(1,true);
INSERT INTO accounts SELECT i,100000 FROM generate_series(1,10000)i;
CREATE ROLE app_golive_v2c LOGIN;
GRANT CONNECT ON DATABASE golive_v2c TO app_golive_v2c;
GRANT USAGE ON SCHEMA public TO app_golive_v2c;
GRANT SELECT,INSERT,UPDATE,DELETE ON accounts,journal TO app_golive_v2c;
GRANT SELECT ON admission TO app_golive_v2c;
CREATE FUNCTION check_admission() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
IF current_user='app_golive_v2c' AND NOT(SELECT enabled FROM admission WHERE id=1) THEN
RAISE EXCEPTION 'source fenced'; END IF; RETURN NULL; END $$;
CREATE TRIGGER gate_accounts BEFORE INSERT OR UPDATE OR DELETE ON accounts FOR EACH STATEMENT EXECUTE FUNCTION check_admission();
CREATE TRIGGER gate_journal BEFORE INSERT OR UPDATE OR DELETE ON journal FOR EACH STATEMENT EXECUTE FUNCTION check_admission();