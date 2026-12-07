package com.ssafy._dollars.domain.order.repository;

import com.ssafy._dollars.domain.order.entity.OrderNotificationOutbox;
import jakarta.persistence.EntityManager;
import jakarta.persistence.PersistenceContext;

import java.time.Instant;
import java.util.List;

public class OrderNotificationOutboxClaimRepositoryImpl implements OrderNotificationOutboxClaimRepository {

    private static final String CLAIMABLE_SQL = """
            SELECT *
            FROM order_notification_outbox
            WHERE (
                    status = 'PENDING'
                    AND next_attempt_at <= :now
                )
                OR (
                    status = 'PUBLISHING'
                    AND locked_until IS NOT NULL
                    AND locked_until < :now
                )
            ORDER BY next_attempt_at, order_notification_outbox_id
            FOR UPDATE SKIP LOCKED
            """;

    @PersistenceContext
    private EntityManager entityManager;

    @Override
    @SuppressWarnings("unchecked")
    public List<OrderNotificationOutbox> findClaimableForUpdate(Instant now, int batchSize) {
        if (now == null) {
            throw new IllegalArgumentException("now is required");
        }
        if (batchSize <= 0) {
            throw new IllegalArgumentException("batchSize must be positive");
        }
        return entityManager.createNativeQuery(CLAIMABLE_SQL, OrderNotificationOutbox.class)
                .setParameter("now", now)
                .setMaxResults(batchSize)
                .getResultList();
    }
}
