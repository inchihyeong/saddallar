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
