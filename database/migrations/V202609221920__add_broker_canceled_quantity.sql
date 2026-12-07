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
