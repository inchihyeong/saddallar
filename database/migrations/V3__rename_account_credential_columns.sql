-- Rename only: AES-256-GCM BYTEA values remain IV(12) || ciphertext || tag(16).
-- The AAD field discriminators remain app_key, secret_key, and cano_enc.

ALTER TABLE accounts
    RENAME COLUMN environment TO trading_environment;

ALTER TABLE accounts
    RENAME COLUMN acnt_prdt_cd TO account_product_code;

ALTER TABLE accounts
    RENAME COLUMN app_key TO encrypted_app_key;

ALTER TABLE accounts
    RENAME COLUMN secret_key TO encrypted_secret_key;

ALTER TABLE accounts
    RENAME COLUMN cano_enc TO encrypted_account_number;

ALTER TABLE accounts
    RENAME COLUMN crypto_version TO encryption_format_version;

ALTER TABLE accounts
    RENAME COLUMN key_id TO encryption_key_id;

ALTER TABLE accounts
    ADD CONSTRAINT uk_accounts_user UNIQUE (user_id);

DROP INDEX idx_accounts_user;
