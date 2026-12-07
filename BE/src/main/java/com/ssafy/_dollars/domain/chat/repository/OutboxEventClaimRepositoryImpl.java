package com.ssafy._dollars.domain.chat.repository;

import com.ssafy._dollars.domain.chat.entity.OutboxEvent;
import jakarta.persistence.EntityManager;
import jakarta.persistence.PersistenceContext;

import java.time.LocalDateTime;
import java.util.List;

public class OutboxEventClaimRepositoryImpl implements OutboxEventClaimRepository {

    private static final String CLAIMABLE_SQL = """
            SELECT *
            FROM outbox_events
            WHERE (
                    status = 'PENDING'
                    AND available_at <= :now
                )
                OR (
                    status = 'PUBLISHING'
                    AND locked_until <= :now
                )
            ORDER BY outbox_id
            FOR UPDATE SKIP LOCKED
            """;

    @PersistenceContext
    private EntityManager entityManager;

    @Override
    @SuppressWarnings("unchecked")
    public List<OutboxEvent> findClaimableForUpdate(
            LocalDateTime now,
            int batchSize
    ) {
        if (now == null) {
            throw new IllegalArgumentException("now is required");
        }
        if (batchSize <= 0) {
            throw new IllegalArgumentException("batchSize must be positive");
        }

        return entityManager.createNativeQuery(CLAIMABLE_SQL, OutboxEvent.class)
                .setParameter("now", now)
                .setMaxResults(batchSize)
                .getResultList();
    }
}
