-- SADALLAR PostgreSQL 16 schema/reference-data snapshot
-- Generated: 2026-09-28 (Asia/Seoul)
-- Source: origin/Dev @ 84417fa2f45bcc5e4a9bff37b8570ea7220d681e
--
-- This is a submission/recovery artifact created by concatenating every schema
-- migration in Flyway version order. It contains no production users, account
-- credentials, chats, messages, orders, tokens, or other personal data.
--
-- Restore ONLY into a new, empty PostgreSQL 16 database:
--   psql -X --set ON_ERROR_STOP=1 -d <DATABASE_URL> -f exec/03_DB_덤프.sql
-- Normal application deployment must continue to use the repository's Flyway
-- image and GitLab database-migrate job, not this snapshot.

BEGIN;

-- ============================================================================
-- BEGIN database/migrations/V1__initial_schema.sql
-- ============================================================================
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
-- END database/migrations/V1__initial_schema.sql

-- ============================================================================
-- BEGIN database/migrations/V2__align_ibs_with_entity.sql
-- ============================================================================
-- Requires an empty ibs table: existing rows need an explicit code mapping first.
-- Preserve ib_id and accounts foreign keys; ib_id participates in credential AAD.
-- Broker seed rows and stable IDs are managed separately.

ALTER TABLE ibs
    ALTER COLUMN ib_name TYPE VARCHAR(20),
    ADD COLUMN ib_code VARCHAR(20) NOT NULL,
    ADD CONSTRAINT uk_ibs_code UNIQUE (ib_code),
    ADD CONSTRAINT ck_ibs_code CHECK (ib_code IN ('KIS', 'KIWOOM'));
-- END database/migrations/V2__align_ibs_with_entity.sql

-- ============================================================================
-- BEGIN database/migrations/V3__rename_account_credential_columns.sql
-- ============================================================================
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
-- END database/migrations/V3__rename_account_credential_columns.sql

-- ============================================================================
-- BEGIN database/migrations/V202609111255__create_chats.sql
-- ============================================================================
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
-- END database/migrations/V202609111255__create_chats.sql

-- ============================================================================
-- BEGIN database/migrations/V202609171015__create_messages.sql
-- ============================================================================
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
-- END database/migrations/V202609171015__create_messages.sql

-- ============================================================================
-- BEGIN database/migrations/V202609180957__add_thread_id_to_chats.sql
-- ============================================================================
ALTER TABLE chats ADD COLUMN thread_id VARCHAR(64);
-- END database/migrations/V202609180957__add_thread_id_to_chats.sql

-- ============================================================================
-- BEGIN database/migrations/V202609181216__create_ai_chat_async_core.sql
-- ============================================================================
-- AI chat asynchronous workflow core schema
-- Flyway: V202609181216__create_ai_chat_async_core.sql
-- PostgreSQL 16
-- Existing migrations and Java time mappings use TIMESTAMP without time zone;
-- keep the async workflow timestamps on that project-wide convention.
--
-- Design invariants:
-- 1) At most one active AI job (REQUESTED/PROCESSING) per chat.
-- 2) PostgreSQL owns business state. Kafka/SSE are transport/notification layers.
-- 3) ai_job_events is append-only and event_id provides exact-event dedup within retention.
-- 4) Outbox publication is at-least-once; consumers must remain idempotent.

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

    CONSTRAINT fk_ai_jobs_chat
        FOREIGN KEY (chat_id)
        REFERENCES chats(chat_id)
        ON DELETE CASCADE,

    CONSTRAINT fk_ai_jobs_user_message
        FOREIGN KEY (user_message_id)
        REFERENCES messages(message_id),

    CONSTRAINT fk_ai_jobs_assistant_message
        FOREIGN KEY (assistant_message_id)
        REFERENCES messages(message_id),

    CONSTRAINT uk_ai_jobs_user_message
        UNIQUE (user_message_id),

    CONSTRAINT uk_ai_jobs_assistant_message
        UNIQUE (assistant_message_id),

    CONSTRAINT uk_ai_jobs_request_event
        UNIQUE (request_event_id),

    CONSTRAINT ck_ai_jobs_status
        CHECK (
            status IN (
                'REQUESTED',
                'PROCESSING',
                'COMPLETED',
                'FAILED',
                'CANCELLED'
            )
        ),

    CONSTRAINT ck_ai_jobs_deadline
        CHECK (deadline_at > created_at),

    CONSTRAINT ck_ai_jobs_started_at
        CHECK (
            started_at IS NULL
            OR started_at >= created_at
        ),

    CONSTRAINT ck_ai_jobs_finished_at
        CHECK (
            finished_at IS NULL
            OR finished_at >= created_at
        ),

    CONSTRAINT ck_ai_jobs_processing_started
        CHECK (
            status <> 'PROCESSING'
            OR started_at IS NOT NULL
        ),

    CONSTRAINT ck_ai_jobs_state_shape
        CHECK (
            (
                status IN ('REQUESTED', 'PROCESSING')
                AND assistant_message_id IS NULL
                AND finished_at IS NULL
                AND terminal_code IS NULL
            )
            OR
            (
                status = 'COMPLETED'
                AND assistant_message_id IS NOT NULL
                AND finished_at IS NOT NULL
                AND terminal_code IS NULL
            )
            OR
            (
                status IN ('FAILED', 'CANCELLED')
                AND assistant_message_id IS NULL
                AND finished_at IS NOT NULL
                AND terminal_code IS NOT NULL
            )
        )
);

-- Core business invariant: one active AI job per chat.
CREATE UNIQUE INDEX uk_ai_jobs_chat_active
    ON ai_jobs(chat_id)
    WHERE status IN ('REQUESTED', 'PROCESSING');

CREATE INDEX idx_ai_jobs_chat_latest
    ON ai_jobs(chat_id, ai_job_id DESC);

CREATE INDEX idx_ai_jobs_active_deadline
    ON ai_jobs(deadline_at, ai_job_id)
    WHERE status IN ('REQUESTED', 'PROCESSING');


CREATE TABLE ai_job_events (
    ai_job_event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    event_id UUID NOT NULL,
    ai_job_id BIGINT NOT NULL,

    -- Nullable because backend-generated events such as AI_JOB_TIMED_OUT /
    -- AI_JOB_CANCELLED may not belong to a Python execution.
    execution_id UUID,

    event_type VARCHAR(64) NOT NULL,
    event_version SMALLINT NOT NULL,
    producer VARCHAR(32) NOT NULL,

    -- Nullable for backend-generated lifecycle events.
    -- Python-produced execution events must provide this at the application-contract layer.
    sequence_no INTEGER,

    tool_call_id UUID,
    tool_code VARCHAR(100),
    public_message VARCHAR(500),

    payload JSONB NOT NULL DEFAULT '{}'::jsonb,

    occurred_at TIMESTAMP NOT NULL,
    recorded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_ai_job_events_job
        FOREIGN KEY (ai_job_id)
        REFERENCES ai_jobs(ai_job_id)
        ON DELETE CASCADE,

    CONSTRAINT uk_ai_job_events_event
        UNIQUE (event_id),

    CONSTRAINT ck_ai_job_events_version
        CHECK (event_version > 0),

    CONSTRAINT ck_ai_job_events_sequence
        CHECK (
            sequence_no IS NULL
            OR sequence_no > 0
        )
);

-- Not UNIQUE: sequence_no is observability/ordering metadata, not a correctness identity.
CREATE INDEX idx_ai_job_events_job_order
    ON ai_job_events(
        ai_job_id,
        execution_id,
        sequence_no,
        recorded_at,
        ai_job_event_id
    );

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

    -- Contains the fully materialized immutable Kafka envelope, including
    -- the AI request context snapshot. Relay must not reconstruct it later.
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

    CONSTRAINT uk_outbox_events_event
        UNIQUE (event_id),

    CONSTRAINT ck_outbox_events_status
        CHECK (
            status IN (
                'PENDING',
                'PUBLISHING',
                'PUBLISHED',
                'FAILED'
            )
        ),

    CONSTRAINT ck_outbox_events_attempt_count
        CHECK (attempt_count >= 0),

    CONSTRAINT ck_outbox_events_event_version
        CHECK (event_version > 0),

    CONSTRAINT ck_outbox_events_message_key
        CHECK (length(message_key) > 0),

    CONSTRAINT ck_outbox_events_state_shape
        CHECK (
            (
                status = 'PENDING'
                AND locked_by IS NULL
                AND locked_until IS NULL
                AND published_at IS NULL
                AND failed_at IS NULL
            )
            OR
            (
                status = 'PUBLISHING'
                AND locked_by IS NOT NULL
                AND locked_until IS NOT NULL
                AND published_at IS NULL
                AND failed_at IS NULL
            )
            OR
            (
                status = 'PUBLISHED'
                AND locked_by IS NULL
                AND locked_until IS NULL
                AND published_at IS NOT NULL
                AND failed_at IS NULL
            )
            OR
            (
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


-- Supports existing message pagination and bounded recent-context reads.
CREATE INDEX IF NOT EXISTS idx_messages_chat_active_latest
    ON messages(chat_id, message_id DESC)
    WHERE is_deleted = FALSE;
-- END database/migrations/V202609181216__create_ai_chat_async_core.sql

-- ============================================================================
-- BEGIN database/migrations/V202609181253__create_order_approvals.sql
-- ============================================================================
CREATE TABLE order_approvals (
    order_approval_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    approval_id VARCHAR(64) NOT NULL UNIQUE,
    user_id BIGINT NOT NULL,
    chat_id BIGINT NOT NULL,
    message_id BIGINT NOT NULL,
    environment VARCHAR(8) NOT NULL,
    symbol VARCHAR(20) NOT NULL,
    stock_name VARCHAR(50) NOT NULL,
    side VARCHAR(8) NOT NULL,
    quantity INT NOT NULL,
    order_type VARCHAR(8) NOT NULL,
    price BIGINT,
    estimated_amount BIGINT NOT NULL,
    is_estimate BOOLEAN NOT NULL DEFAULT FALSE,
    reference_price BIGINT,
    worst_case_amount BIGINT,
    is_full_sell BOOLEAN NOT NULL DEFAULT FALSE,
    profit_loss BIGINT,
    profit_loss_rate NUMERIC(10, 4),
    warnings TEXT NOT NULL DEFAULT '[]',
    expires_at TIMESTAMP NOT NULL,
    status VARCHAR(20) NOT NULL,
    broker_order_id VARCHAR(40),
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    CONSTRAINT fk_order_approvals_message FOREIGN KEY (message_id) REFERENCES messages (message_id)
        ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE INDEX idx_order_approvals_message ON order_approvals (message_id);
CREATE INDEX idx_order_approvals_chat ON order_approvals (chat_id, status);
-- END database/migrations/V202609181253__create_order_approvals.sql

-- ============================================================================
-- BEGIN database/migrations/V202609211230__create_order_executions.sql
-- ============================================================================
CREATE TABLE order_executions (
    order_execution_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    execution_id VARCHAR(36) NOT NULL UNIQUE,
    approval_id VARCHAR(64) NOT NULL UNIQUE,
    user_id BIGINT NOT NULL,
    account_id INTEGER NOT NULL,
    environment VARCHAR(8) NOT NULL,
    broker_code VARCHAR(20) NOT NULL,
    status VARCHAR(16) NOT NULL,
    external_order_id VARCHAR(40),
    failure_code VARCHAR(64),
    requested_at TIMESTAMP NOT NULL,
    submitted_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    CONSTRAINT ck_order_executions_status
        CHECK (status IN ('REQUESTED', 'EXECUTING', 'SUBMITTED', 'REJECTED', 'UNKNOWN')),
    CONSTRAINT fk_order_executions_approval FOREIGN KEY (approval_id)
        REFERENCES order_approvals (approval_id)
        ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT fk_order_executions_user FOREIGN KEY (user_id)
        REFERENCES users (user_id)
        ON DELETE RESTRICT ON UPDATE CASCADE
);

CREATE INDEX idx_order_executions_user ON order_executions (user_id);
CREATE INDEX idx_order_executions_status ON order_executions (status);
-- account_id is an immutable account identifier snapshot from execution time.
-- It intentionally has no foreign key so account disconnect can remove the
-- current account row without deleting or blocking historical executions.
CREATE INDEX idx_order_executions_account ON order_executions (account_id);
-- END database/migrations/V202609211230__create_order_executions.sql

-- ============================================================================
-- BEGIN database/migrations/V202609211530__seed_kis_investment_bank.sql
-- ============================================================================
INSERT INTO ibs (ib_name, ib_code)
VALUES ('한국투자증권', 'KIS')
ON CONFLICT (ib_code)
DO UPDATE SET ib_name = EXCLUDED.ib_name;
-- END database/migrations/V202609211530__seed_kis_investment_bank.sql

-- ============================================================================
-- BEGIN database/migrations/V202609221900__expand_order_lifecycle_compatibility.sql
-- ============================================================================
-- Flyway expand migration for Order Lifecycle v3.1
-- PostgreSQL 16
--
-- This migration is intentionally additive / compatibility-first.
-- Do NOT backfill new enum values here.
-- Do NOT rewrite legacy timestamps or order_approvals.broker_order_id here.
--
-- Safe rollout:
--   1) apply this expand migration
--   2) deploy readers that understand legacy + new enum/source values to every Pod
--   3) only then enable new writes

-- ---------------------------------------------------------------------------
-- 1. order_executions: allow new lifecycle states and add dispatch metadata.
-- ---------------------------------------------------------------------------

ALTER TABLE order_executions
    DROP CONSTRAINT ck_order_executions_status;

ALTER TABLE order_executions
    ALTER COLUMN status TYPE VARCHAR(32);

ALTER TABLE order_executions
    ADD CONSTRAINT ck_order_executions_status
        CHECK (
            status IN (
                'REQUESTED',
                'EXECUTING',
                'SUBMITTED',
                'PRECONDITION_FAILED',
                'BROKER_REJECTED',
                'REJECTED',
                'UNKNOWN'
            )
        );

ALTER TABLE order_executions
    ADD COLUMN dispatch_authorized_at TIMESTAMPTZ,
    ADD COLUMN resolved_at TIMESTAMPTZ,
    ADD COLUMN resolution_source VARCHAR(32),
    ADD COLUMN resolution_reason VARCHAR(64);

ALTER TABLE order_executions
    ADD CONSTRAINT ck_order_executions_resolution_source
        CHECK (
            resolution_source IS NULL
            OR resolution_source IN (
                'HTTP',
                'RECONCILIATION',
                'RECOVERY',
                'OPERATOR'
            )
        );

-- Existing requested_at/submitted_at TIMESTAMP columns are legacy and are
-- intentionally left unchanged in this migration.

-- ---------------------------------------------------------------------------
-- 2. messages: distinguish AI messages from backend-generated order messages.
-- ---------------------------------------------------------------------------

ALTER TABLE messages
    ADD COLUMN source VARCHAR(20),
    ADD COLUMN business_key VARCHAR(128);

ALTER TABLE messages
    ADD CONSTRAINT ck_messages_source
        CHECK (
            source IS NULL
            OR source IN ('USER', 'AI', 'ORDER_SYSTEM')
        );

CREATE UNIQUE INDEX uk_messages_business_key
    ON messages(business_key)
    WHERE business_key IS NOT NULL;

-- Supports:
--   WHERE chat_id = ?
--     AND is_deleted = FALSE
--     AND (source IS NULL OR source <> 'ORDER_SYSTEM')
--   ORDER BY message_id DESC
--   LIMIT ?
--
-- source=NULL legacy rows intentionally remain eligible for AI context.
CREATE INDEX idx_messages_chat_ai_context
    ON messages(chat_id, message_id DESC)
    WHERE is_deleted = FALSE
      AND (source IS NULL OR source <> 'ORDER_SYSTEM');

-- order_approvals.broker_order_id is a legacy compatibility field.
-- It is intentionally not dropped or modified here.
-- END database/migrations/V202609221900__expand_order_lifecycle_compatibility.sql

-- ============================================================================
-- BEGIN database/migrations/V202609221910__create_order_lifecycle_core.sql
-- ============================================================================
-- Flyway migration: durable Order Lifecycle v3.1 persistence model
-- PostgreSQL 16
--
-- New lifecycle timestamps use TIMESTAMPTZ / Java Instant.
-- Existing legacy TIMESTAMP columns are intentionally not rewritten.
--
-- Important conventions:
-- - order_approvals.broker_order_id remains legacy-only.
-- - order_executions.external_order_id records the submission-attempt ODNO.
-- - orders.external_order_id is the aggregate broker identity.
-- - accounts FK is intentionally NOT added to orders/broker_order_events.
-- - existing outbox_events remains AI/Kafka-only.

-- ===========================================================================
-- 1. orders
-- ===========================================================================

CREATE TABLE orders (
    order_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    order_approval_id BIGINT NOT NULL,
    order_execution_id BIGINT NOT NULL,

    user_id BIGINT NOT NULL,
    -- Immutable account connection identifier snapshot from reservation time.
    -- Intentionally no FK to accounts so historical orders survive disconnect.
    account_id INTEGER NOT NULL,

    -- Stored in the same lower-case convention currently used by
    -- order_executions and accounts.trading_environment.
    environment VARCHAR(8) NOT NULL,
    broker_code VARCHAR(20) NOT NULL,
    trade_date DATE,

    external_order_id VARCHAR(40),

    symbol VARCHAR(20) NOT NULL,
    stock_name VARCHAR(50) NOT NULL,
    side VARCHAR(8) NOT NULL,
    order_type VARCHAR(8) NOT NULL,

    requested_quantity BIGINT NOT NULL,
    -- Integer KRW price; MARKET orders use NULL.
    requested_price BIGINT,

    filled_quantity BIGINT NOT NULL DEFAULT 0,
    -- Integer KRW accumulated execution notional.
    filled_notional BIGINT NOT NULL DEFAULT 0,
    -- Broker-reported/calculated average may be fractional.
    average_fill_price NUMERIC(24, 4),

    -- Authoritative broker-confirmed active remainder; NULL before confirmed.
    broker_remaining_quantity BIGINT,

    status VARCHAR(24) NOT NULL,

    -- User-facing state version; separate from JPA optimistic lock version.
    state_version BIGINT NOT NULL DEFAULT 0,
    jpa_version BIGINT NOT NULL DEFAULT 0,

    submitted_at TIMESTAMPTZ,
    filled_at TIMESTAMPTZ,
    fill_confirmed_at TIMESTAMPTZ,
    canceled_at TIMESTAMPTZ,
    last_reconciled_at TIMESTAMPTZ,

    -- "No more automatic verification is currently required" marker.
    finalized_at TIMESTAMPTZ,
    finalization_reason VARCHAR(32),

    -- NULL for legacy/backfilled orders until the first silent baseline.
    notification_baselined_at TIMESTAMPTZ,

    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uk_orders_approval UNIQUE (order_approval_id),
    CONSTRAINT uk_orders_execution UNIQUE (order_execution_id),

    CONSTRAINT fk_orders_approval
        FOREIGN KEY (order_approval_id)
        REFERENCES order_approvals(order_approval_id)
        ON DELETE RESTRICT ON UPDATE CASCADE,

    CONSTRAINT fk_orders_execution
        FOREIGN KEY (order_execution_id)
        REFERENCES order_executions(order_execution_id)
        ON DELETE RESTRICT ON UPDATE CASCADE,

    CONSTRAINT fk_orders_user
        FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE RESTRICT ON UPDATE CASCADE,

    CONSTRAINT ck_orders_environment
        CHECK (environment IN ('real', 'demo')),

    CONSTRAINT ck_orders_side
        CHECK (side IN ('BUY', 'SELL')),

    CONSTRAINT ck_orders_order_type
        CHECK (order_type IN ('LIMIT', 'MARKET')),

    CONSTRAINT ck_orders_requested_quantity
        CHECK (requested_quantity > 0),

    CONSTRAINT ck_orders_filled_quantity
        CHECK (
            filled_quantity >= 0
            AND filled_quantity <= requested_quantity
        ),

    CONSTRAINT ck_orders_filled_notional
        CHECK (filled_notional >= 0),

    CONSTRAINT ck_orders_average_fill_price
        CHECK (
            average_fill_price IS NULL
            OR average_fill_price >= 0
        ),

    CONSTRAINT ck_orders_broker_remaining_quantity
        CHECK (
            broker_remaining_quantity IS NULL
            OR (
                broker_remaining_quantity >= 0
                AND broker_remaining_quantity <= requested_quantity
            )
        ),

    CONSTRAINT ck_orders_requested_price
        CHECK (
            (order_type = 'MARKET' AND requested_price IS NULL)
            OR
            (order_type = 'LIMIT' AND requested_price IS NOT NULL AND requested_price > 0)
        ),

    CONSTRAINT ck_orders_status
        CHECK (
            status IN (
                'SUBMITTING',
                'SUBMITTED',
                'PARTIALLY_FILLED',
                'FILLED',
                'CANCELED',
                'REJECTED',
                'FAILED',
                'UNKNOWN'
            )
        ),

    CONSTRAINT ck_orders_state_version
        CHECK (state_version >= 0),

    CONSTRAINT ck_orders_jpa_version
        CHECK (jpa_version >= 0),

    CONSTRAINT ck_orders_finalization_reason
        CHECK (
            finalization_reason IS NULL
            OR finalization_reason IN (
                'NO_EXTERNAL_CALL',
                'BROKER_REJECTED',
                'BROKER_SNAPSHOT_STABLE',
                'LEGACY_UNVERIFIABLE',
                'OPERATOR_CONFIRMED'
            )
        ),

    CONSTRAINT ck_orders_finalization_shape
        CHECK (
            (finalized_at IS NULL AND finalization_reason IS NULL)
            OR
            (
                finalized_at IS NOT NULL
                AND finalization_reason IS NOT NULL
                AND status IN ('FILLED', 'CANCELED', 'REJECTED', 'FAILED')
            )
        )
);

CREATE INDEX idx_orders_user_created
    ON orders(user_id, order_id DESC);

CREATE INDEX idx_orders_account_status
    ON orders(account_id, status, order_id);

CREATE INDEX idx_orders_external_lookup
    ON orders(
        account_id,
        environment,
        trade_date,
        external_order_id
    )
    WHERE external_order_id IS NOT NULL
      AND trade_date IS NOT NULL;

CREATE INDEX idx_orders_reconciliation_required
    ON orders(status, order_id)
    WHERE status IN ('SUBMITTED', 'PARTIALLY_FILLED', 'UNKNOWN')
       OR (
            status IN ('FILLED', 'CANCELED')
            AND finalized_at IS NULL
       );

-- NOTE:
-- Do not make the broker lookup index UNIQUE until KIS ODNO uniqueness scope
-- (including ord_gno_brno / branch semantics) is explicitly verified.

-- ===========================================================================
-- 2. order_reconciliation_jobs
-- ===========================================================================

CREATE TABLE order_reconciliation_jobs (
    order_id BIGINT PRIMARY KEY,

    status VARCHAR(16) NOT NULL DEFAULT 'IDLE',
    dirty BOOLEAN NOT NULL DEFAULT FALSE,

    claim_token UUID,
    claim_generation BIGINT NOT NULL DEFAULT 0,
    lease_until TIMESTAMPTZ,

    consecutive_failure_count INTEGER NOT NULL DEFAULT 0,
    settle_probe_count INTEGER NOT NULL DEFAULT 0,

    next_attempt_at TIMESTAMPTZ,
    backoff_until TIMESTAMPTZ,

    last_trigger_reason VARCHAR(32),
    trigger_count BIGINT NOT NULL DEFAULT 0,

    last_error_code VARCHAR(64),
    suspend_reason VARCHAR(64),

    last_discrepancy_code VARCHAR(64),
    last_discrepancy_snapshot JSONB,
    last_discrepancy_at TIMESTAMPTZ,

    last_triggered_at TIMESTAMPTZ,
    last_started_at TIMESTAMPTZ,
    last_completed_at TIMESTAMPTZ,

    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_order_reconciliation_jobs_order
        FOREIGN KEY (order_id)
        REFERENCES orders(order_id)
        ON DELETE CASCADE,

    CONSTRAINT ck_order_reconciliation_jobs_status
        CHECK (status IN ('IDLE', 'PENDING', 'RUNNING', 'SUSPENDED')),

    CONSTRAINT ck_order_reconciliation_jobs_claim_generation
        CHECK (claim_generation >= 0),

    CONSTRAINT ck_order_reconciliation_jobs_failure_count
        CHECK (consecutive_failure_count >= 0),

    CONSTRAINT ck_order_reconciliation_jobs_settle_probe_count
        CHECK (settle_probe_count >= 0),

    CONSTRAINT ck_order_reconciliation_jobs_trigger_count
        CHECK (trigger_count >= 0),

    -- Only RUNNING owns a live claim. A stale RUNNING row is recovered by lease.
    CONSTRAINT ck_order_reconciliation_jobs_claim_shape
        CHECK (
            (
                status = 'RUNNING'
                AND claim_token IS NOT NULL
                AND lease_until IS NOT NULL
            )
            OR
            (
                status <> 'RUNNING'
                AND claim_token IS NULL
                AND lease_until IS NULL
            )
        )
);

CREATE INDEX idx_order_reconciliation_jobs_dispatch
    ON order_reconciliation_jobs(next_attempt_at, order_id)
    WHERE status = 'PENDING';

CREATE INDEX idx_order_reconciliation_jobs_backoff
    ON order_reconciliation_jobs(backoff_until, order_id)
    WHERE status = 'PENDING'
      AND backoff_until IS NOT NULL;

CREATE INDEX idx_order_reconciliation_jobs_expired_lease
    ON order_reconciliation_jobs(lease_until, order_id)
    WHERE status = 'RUNNING';

CREATE INDEX idx_order_reconciliation_jobs_suspended
    ON order_reconciliation_jobs(order_id)
    WHERE status = 'SUSPENDED';

-- ===========================================================================
-- 3. broker_order_events
-- ===========================================================================

CREATE TABLE broker_order_events (
    broker_order_event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    order_id BIGINT,

    -- Snapshot identifiers; account_id intentionally has no accounts FK.
    account_id INTEGER NOT NULL,
    environment VARCHAR(8) NOT NULL,
    broker_code VARCHAR(20) NOT NULL,
    trade_date DATE,

    external_order_id VARCHAR(40),
    original_external_order_id VARCHAR(40),

    symbol VARCHAR(20),

    tr_id VARCHAR(32),
    parser_version VARCHAR(32),

    event_type VARCHAR(64) NOT NULL,

    -- Non-sensitive broker codes retained for future parser/debug analysis.
    raw_receipt_code VARCHAR(32),
    raw_execution_code VARCHAR(32),
    raw_rejection_code VARCHAR(32),

    order_quantity BIGINT,
    fill_quantity BIGINT,
    fill_price BIGINT,

    broker_event_at TIMESTAMPTZ,

    -- Best-effort diagnostic fingerprint only. Never a correctness identity.
    event_fingerprint VARCHAR(128),

    processing_status VARCHAR(16) NOT NULL DEFAULT 'PENDING',
    processing_attempt_count INTEGER NOT NULL DEFAULT 0,
    last_error_code VARCHAR(64),

    received_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    processed_at TIMESTAMPTZ,

    CONSTRAINT fk_broker_order_events_order
        FOREIGN KEY (order_id)
        REFERENCES orders(order_id)
        ON DELETE SET NULL,

    CONSTRAINT ck_broker_order_events_environment
        CHECK (environment IN ('real', 'demo')),

    CONSTRAINT ck_broker_order_events_processing_status
        CHECK (
            processing_status IN (
                'PENDING',
                'UNMATCHED',
                'PROCESSED',
                'FAILED'
            )
        ),

    CONSTRAINT ck_broker_order_events_processing_attempt_count
        CHECK (processing_attempt_count >= 0),

    CONSTRAINT ck_broker_order_events_order_quantity
        CHECK (order_quantity IS NULL OR order_quantity >= 0),

    CONSTRAINT ck_broker_order_events_fill_quantity
        CHECK (fill_quantity IS NULL OR fill_quantity >= 0),

    CONSTRAINT ck_broker_order_events_fill_price
        CHECK (fill_price IS NULL OR fill_price >= 0),

    CONSTRAINT ck_broker_order_events_processed_shape
        CHECK (
            (processing_status = 'PROCESSED' AND processed_at IS NOT NULL)
            OR
            (processing_status <> 'PROCESSED')
        )
);

CREATE INDEX idx_broker_order_events_pending
    ON broker_order_events(received_at, broker_order_event_id)
    WHERE processing_status = 'PENDING';

CREATE INDEX idx_broker_order_events_unmatched
    ON broker_order_events(
        account_id,
        environment,
        trade_date,
        external_order_id,
        received_at,
        broker_order_event_id
    )
    WHERE processing_status = 'UNMATCHED';

CREATE INDEX idx_broker_order_events_order
    ON broker_order_events(order_id, received_at, broker_order_event_id)
    WHERE order_id IS NOT NULL;

CREATE INDEX idx_broker_order_events_external_lookup
    ON broker_order_events(
        account_id,
        environment,
        trade_date,
        external_order_id
    )
    WHERE external_order_id IS NOT NULL;

CREATE INDEX idx_broker_order_events_fingerprint
    ON broker_order_events(event_fingerprint)
    WHERE event_fingerprint IS NOT NULL;

-- ===========================================================================
-- 4. order_notification_outbox
-- ===========================================================================

CREATE TABLE order_notification_outbox (
    order_notification_outbox_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    event_id UUID NOT NULL,

    order_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,

    state_version BIGINT NOT NULL,

    event_type VARCHAR(64) NOT NULL,
    payload_version SMALLINT NOT NULL,
    payload JSONB NOT NULL,

    status VARCHAR(16) NOT NULL DEFAULT 'PENDING',

    attempt_count INTEGER NOT NULL DEFAULT 0,

    claim_token UUID,
    locked_by VARCHAR(128),
    locked_until TIMESTAMPTZ,

    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_error_code VARCHAR(64),

    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    published_at TIMESTAMPTZ,
    failed_at TIMESTAMPTZ,

    CONSTRAINT uk_order_notification_outbox_event
        UNIQUE (event_id),

    CONSTRAINT fk_order_notification_outbox_order
        FOREIGN KEY (order_id)
        REFERENCES orders(order_id)
        ON DELETE CASCADE,

    CONSTRAINT ck_order_notification_outbox_state_version
        CHECK (state_version >= 0),

    CONSTRAINT ck_order_notification_outbox_payload_version
        CHECK (payload_version > 0),

    CONSTRAINT ck_order_notification_outbox_attempt_count
        CHECK (attempt_count >= 0),

    CONSTRAINT ck_order_notification_outbox_status
        CHECK (
            status IN (
                'PENDING',
                'PUBLISHING',
                'PUBLISHED',
                'FAILED'
            )
        ),

    CONSTRAINT ck_order_notification_outbox_state_shape
        CHECK (
            (
                status = 'PENDING'
                AND claim_token IS NULL
                AND locked_by IS NULL
                AND locked_until IS NULL
                AND published_at IS NULL
                AND failed_at IS NULL
            )
            OR
            (
                status = 'PUBLISHING'
                AND claim_token IS NOT NULL
                AND locked_by IS NOT NULL
                AND locked_until IS NOT NULL
                AND published_at IS NULL
                AND failed_at IS NULL
            )
            OR
            (
                status = 'PUBLISHED'
                AND claim_token IS NULL
                AND locked_by IS NULL
                AND locked_until IS NULL
                AND published_at IS NOT NULL
                AND failed_at IS NULL
            )
            OR
            (
                status = 'FAILED'
                AND claim_token IS NULL
                AND locked_by IS NULL
                AND locked_until IS NULL
                AND published_at IS NULL
                AND failed_at IS NOT NULL
            )
        )
);

CREATE INDEX idx_order_notification_outbox_dispatch
    ON order_notification_outbox(next_attempt_at, order_notification_outbox_id)
    WHERE status = 'PENDING';

CREATE INDEX idx_order_notification_outbox_expired_lease
    ON order_notification_outbox(locked_until, order_notification_outbox_id)
    WHERE status = 'PUBLISHING';

CREATE INDEX idx_order_notification_outbox_order
    ON order_notification_outbox(order_id, state_version, order_notification_outbox_id);

CREATE INDEX idx_order_notification_outbox_published
    ON order_notification_outbox(published_at, order_notification_outbox_id)
    WHERE status = 'PUBLISHED';
-- END database/migrations/V202609221910__create_order_lifecycle_core.sql

-- ============================================================================
-- BEGIN database/migrations/V202609221920__add_broker_canceled_quantity.sql
-- ============================================================================
ALTER TABLE orders
    ADD COLUMN broker_canceled_quantity BIGINT;

ALTER TABLE orders
    ADD CONSTRAINT ck_orders_broker_canceled_quantity
        CHECK (
            broker_canceled_quantity IS NULL
            OR (
                broker_canceled_quantity >= 0
                AND broker_canceled_quantity <= requested_quantity
                AND filled_quantity + broker_canceled_quantity <= requested_quantity
            )
        );
-- END database/migrations/V202609221920__add_broker_canceled_quantity.sql

-- V202609251200__grant_monitor_read_flyway_history.sql is represented safely
-- for a schema-only restore. flyway_schema_history is owned by Flyway and is not
-- part of this data-free snapshot, so grant only when both role and table exist.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'saddallar_monitor')
       AND to_regclass('public.flyway_schema_history') IS NOT NULL THEN
        GRANT SELECT ON TABLE flyway_schema_history TO saddallar_monitor;
    END IF;
END
$$;

COMMIT;
