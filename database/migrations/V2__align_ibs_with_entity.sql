-- Requires an empty ibs table: existing rows need an explicit code mapping first.
-- Preserve ib_id and accounts foreign keys; ib_id participates in credential AAD.
-- Broker seed rows and stable IDs are managed separately.

ALTER TABLE ibs
    ALTER COLUMN ib_name TYPE VARCHAR(20),
    ADD COLUMN ib_code VARCHAR(20) NOT NULL,
    ADD CONSTRAINT uk_ibs_code UNIQUE (ib_code),
    ADD CONSTRAINT ck_ibs_code CHECK (ib_code IN ('KIS', 'KIWOOM'));
