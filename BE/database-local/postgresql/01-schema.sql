-- Local PostgreSQL bootstrap mirror of database/migrations.
--
-- Flyway remains the canonical schema owner. This file is only for tools that
-- explicitly bootstrap a local database from one SQL script. Keep it aligned
-- with the latest migrations and do not use it against shared environments.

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
    ib_name VARCHAR(20) NOT NULL,
    ib_code VARCHAR(20) NOT NULL,
    CONSTRAINT uk_ibs_code UNIQUE (ib_code),
    CONSTRAINT ck_ibs_code CHECK (ib_code IN ('KIS', 'KIWOOM'))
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

CREATE TABLE accounts (
    account_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL,
    ib_id INTEGER NOT NULL,
    trading_environment VARCHAR(4) NOT NULL,
    account_product_code VARCHAR(2) NOT NULL,
    encrypted_app_key BYTEA NOT NULL,
    encrypted_secret_key BYTEA NOT NULL,
    encrypted_account_number BYTEA NOT NULL,
    encryption_format_version SMALLINT NOT NULL DEFAULT 1,
    encryption_key_id VARCHAR(32) NOT NULL,
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    CONSTRAINT ck_accounts_positive_ids CHECK (user_id > 0 AND ib_id > 0),
    CONSTRAINT ck_accounts_environment CHECK (trading_environment IN ('real', 'demo')),
    CONSTRAINT ck_accounts_account_product_code CHECK (account_product_code ~ '^[0-9]{2}$'),
    CONSTRAINT ck_accounts_encryption_format_version CHECK (encryption_format_version = 1),
    CONSTRAINT ck_accounts_encryption_key_id CHECK (encryption_key_id ~ '^v[1-9][0-9]{0,30}$'),
    CONSTRAINT ck_accounts_encrypted_app_key_length CHECK (octet_length(encrypted_app_key) BETWEEN 29 AND 4124),
    CONSTRAINT ck_accounts_encrypted_secret_key_length CHECK (octet_length(encrypted_secret_key) BETWEEN 29 AND 4124),
    CONSTRAINT ck_accounts_encrypted_account_number_length CHECK (octet_length(encrypted_account_number) = 36),
    CONSTRAINT fk_accounts_user FOREIGN KEY (user_id) REFERENCES users (user_id)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_accounts_ib FOREIGN KEY (ib_id) REFERENCES ibs (ib_id)
        ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT uk_accounts_user UNIQUE (user_id)
);

CREATE INDEX idx_accounts_ib ON accounts (ib_id);

CREATE TABLE chats (
    chat_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL,
    chat_title VARCHAR(50) NOT NULL,
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_chats_user FOREIGN KEY (user_id) REFERENCES users (user_id)
        ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE INDEX idx_chats_user ON chats (user_id);

CREATE TABLE messages (
    message_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    chat_id BIGINT NOT NULL,
    role VARCHAR(16) NOT NULL,
    content TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_messages_chat FOREIGN KEY (chat_id) REFERENCES chats (chat_id)
        ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE INDEX idx_messages_chat ON messages (chat_id, message_id DESC);

CREATE TABLE ai_jobs (
    ai_job_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    chat_id BIGINT NOT NULL,
    user_message_id BIGINT NOT NULL,
    assistant_message_id BIGINT,
    request_event_id UUID NOT NULL,
    status VARCHAR(20) NOT NULL,
    deadline_at TIMESTAMP NOT NULL,
    started_at TIMESTAMP,
    last_activity_at TIMESTAMP NOT NULL,
    finished_at TIMESTAMP,
    terminal_code VARCHAR(64),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_ai_jobs_chat FOREIGN KEY (chat_id) REFERENCES chats(chat_id) ON DELETE CASCADE,
    CONSTRAINT fk_ai_jobs_user_message FOREIGN KEY (user_message_id) REFERENCES messages(message_id),
    CONSTRAINT fk_ai_jobs_assistant_message FOREIGN KEY (assistant_message_id) REFERENCES messages(message_id),
    CONSTRAINT uk_ai_jobs_user_message UNIQUE (user_message_id),
    CONSTRAINT uk_ai_jobs_assistant_message UNIQUE (assistant_message_id),
    CONSTRAINT uk_ai_jobs_request_event UNIQUE (request_event_id),
    CONSTRAINT ck_ai_jobs_status CHECK (status IN ('REQUESTED', 'PROCESSING', 'COMPLETED', 'FAILED', 'CANCELLED')),
    CONSTRAINT ck_ai_jobs_deadline CHECK (deadline_at > created_at),
    CONSTRAINT ck_ai_jobs_started_at CHECK (started_at IS NULL OR started_at >= created_at),
    CONSTRAINT ck_ai_jobs_finished_at CHECK (finished_at IS NULL OR finished_at >= created_at),
    CONSTRAINT ck_ai_jobs_processing_started CHECK (status <> 'PROCESSING' OR started_at IS NOT NULL),
    CONSTRAINT ck_ai_jobs_state_shape CHECK (
        (
            status IN ('REQUESTED', 'PROCESSING')
            AND assistant_message_id IS NULL
            AND finished_at IS NULL
            AND terminal_code IS NULL
        )
        OR (
            status = 'COMPLETED'
            AND assistant_message_id IS NOT NULL
            AND finished_at IS NOT NULL
            AND terminal_code IS NULL
        )
        OR (
            status IN ('FAILED', 'CANCELLED')
            AND assistant_message_id IS NULL
            AND finished_at IS NOT NULL
            AND terminal_code IS NOT NULL
        )
    )
);

CREATE UNIQUE INDEX uk_ai_jobs_chat_active
    ON ai_jobs(chat_id)
    WHERE status IN ('REQUESTED', 'PROCESSING');

CREATE INDEX idx_ai_jobs_chat_latest
    ON ai_jobs(chat_id, ai_job_id DESC);

CREATE INDEX idx_ai_jobs_active_deadline
    ON ai_jobs(deadline_at, ai_job_id)
    WHERE status IN ('REQUESTED', 'PROCESSING');

CREATE INDEX idx_messages_chat_active_latest
    ON messages(chat_id, message_id DESC)
    WHERE is_deleted = FALSE;

CREATE TABLE ai_job_events (
    ai_job_event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id UUID NOT NULL,
    ai_job_id BIGINT NOT NULL,
    execution_id UUID,
    event_type VARCHAR(64) NOT NULL,
    event_version SMALLINT NOT NULL,
    producer VARCHAR(32) NOT NULL,
    sequence_no INTEGER,
    tool_call_id UUID,
    tool_code VARCHAR(100),
    public_message VARCHAR(500),
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at TIMESTAMP NOT NULL,
    recorded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_ai_job_events_job FOREIGN KEY (ai_job_id) REFERENCES ai_jobs(ai_job_id) ON DELETE CASCADE,
    CONSTRAINT uk_ai_job_events_event UNIQUE (event_id),
    CONSTRAINT ck_ai_job_events_version CHECK (event_version > 0),
    CONSTRAINT ck_ai_job_events_sequence CHECK (sequence_no IS NULL OR sequence_no > 0)
);

CREATE INDEX idx_ai_job_events_job_order
    ON ai_job_events(ai_job_id, execution_id, sequence_no, recorded_at, ai_job_event_id);

CREATE INDEX idx_ai_job_events_recorded_at
    ON ai_job_events(recorded_at, ai_job_event_id);

CREATE TABLE outbox_events (
    outbox_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id UUID NOT NULL,
    aggregate_type VARCHAR(50) NOT NULL,
    aggregate_id BIGINT NOT NULL,
    topic VARCHAR(100) NOT NULL,
    message_key VARCHAR(100) NOT NULL,
    event_type VARCHAR(64) NOT NULL,
    event_version SMALLINT NOT NULL,
    event_body JSONB NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    available_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    locked_by VARCHAR(128),
    locked_until TIMESTAMP,
    last_error_code VARCHAR(64),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    published_at TIMESTAMP,
    failed_at TIMESTAMP,
    CONSTRAINT uk_outbox_events_event UNIQUE (event_id),
    CONSTRAINT ck_outbox_events_status CHECK (status IN ('PENDING', 'PUBLISHING', 'PUBLISHED', 'FAILED')),
    CONSTRAINT ck_outbox_events_attempt_count CHECK (attempt_count >= 0),
    CONSTRAINT ck_outbox_events_event_version CHECK (event_version > 0),
    CONSTRAINT ck_outbox_events_message_key CHECK (length(message_key) > 0),
    CONSTRAINT ck_outbox_events_state_shape CHECK (
        (
            status = 'PENDING'
            AND locked_by IS NULL
            AND locked_until IS NULL
            AND published_at IS NULL
            AND failed_at IS NULL
        )
        OR (
            status = 'PUBLISHING'
            AND locked_by IS NOT NULL
            AND locked_until IS NOT NULL
            AND published_at IS NULL
            AND failed_at IS NULL
        )
        OR (
            status = 'PUBLISHED'
            AND locked_by IS NULL
            AND locked_until IS NULL
            AND published_at IS NOT NULL
            AND failed_at IS NULL
        )
        OR (
            status = 'FAILED'
            AND locked_by IS NULL
            AND locked_until IS NULL
            AND published_at IS NULL
            AND failed_at IS NOT NULL
        )
    )
);

CREATE INDEX idx_outbox_events_dispatch
    ON outbox_events(available_at, outbox_id)
    WHERE status = 'PENDING';

CREATE INDEX idx_outbox_events_expired_lease
    ON outbox_events(locked_until, outbox_id)
    WHERE status = 'PUBLISHING';

CREATE INDEX idx_outbox_events_published
    ON outbox_events(published_at, outbox_id)
    WHERE status = 'PUBLISHED';
