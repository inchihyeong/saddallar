-- PostgreSQL 16 baseline for the shared Java BE / Agent / MCP database.
-- Flyway records this migration in flyway_schema_history; do not make this file idempotent.

CREATE TABLE users (
    user_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider VARCHAR(20) NOT NULL,
    provider_user_id VARCHAR(255) NOT NULL,
    user_email VARCHAR(255),
    user_name VARCHAR(50) NOT NULL,
    profile_img VARCHAR(500),
    role VARCHAR(10) NOT NULL DEFAULT 'USER',
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uk_users_provider UNIQUE (provider, provider_user_id),
    CONSTRAINT ck_users_role CHECK (role IN ('USER', 'ADMIN'))
);

CREATE UNIQUE INDEX uk_users_email_active
    ON users (user_email)
    WHERE is_deleted = FALSE AND user_email IS NOT NULL;

CREATE TABLE ibs (
    ib_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ib_name VARCHAR(10) NOT NULL
);

CREATE TABLE refresh_tokens (
    refresh_token_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL,
    token_hash VARCHAR(255) NOT NULL,
    expires_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP NOT NULL,
    revoked_at TIMESTAMP,
    CONSTRAINT uk_refresh_token_hash UNIQUE (token_hash),
    CONSTRAINT fk_refresh_user FOREIGN KEY (user_id) REFERENCES users (user_id)
        ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE INDEX idx_refresh_user ON refresh_tokens (user_id);

-- AES-256-GCM credentials are stored as IV(12) || ciphertext || tag(16) in each BYTEA column.
-- account_id is intentionally excluded from the AAD; see database/docs/schema-audit.md.
CREATE TABLE accounts (
    account_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL,
    ib_id INTEGER NOT NULL,
    environment VARCHAR(4) NOT NULL,
    acnt_prdt_cd VARCHAR(2) NOT NULL,
    app_key BYTEA NOT NULL,
    secret_key BYTEA NOT NULL,
    cano_enc BYTEA NOT NULL,
    crypto_version SMALLINT NOT NULL DEFAULT 1,
    key_id VARCHAR(32) NOT NULL,
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    CONSTRAINT ck_accounts_positive_ids CHECK (user_id > 0 AND ib_id > 0),
    CONSTRAINT ck_accounts_environment CHECK (environment IN ('real', 'demo')),
    CONSTRAINT ck_accounts_acnt_prdt_cd CHECK (acnt_prdt_cd ~ '^[0-9]{2}$'),
    CONSTRAINT ck_accounts_crypto_version CHECK (crypto_version = 1),
    CONSTRAINT ck_accounts_key_id CHECK (key_id ~ '^v[1-9][0-9]{0,30}$'),
    CONSTRAINT ck_accounts_app_key_length CHECK (octet_length(app_key) BETWEEN 29 AND 4124),
    CONSTRAINT ck_accounts_secret_key_length CHECK (octet_length(secret_key) BETWEEN 29 AND 4124),
    CONSTRAINT ck_accounts_cano_length CHECK (octet_length(cano_enc) = 36),
    CONSTRAINT fk_accounts_user FOREIGN KEY (user_id) REFERENCES users (user_id)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_accounts_ib FOREIGN KEY (ib_id) REFERENCES ibs (ib_id)
        ON DELETE RESTRICT ON UPDATE CASCADE
);

CREATE INDEX idx_accounts_user ON accounts (user_id);
CREATE INDEX idx_accounts_ib ON accounts (ib_id);
