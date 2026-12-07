package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.entity.OrderReconciliationJob;
import com.ssafy._dollars.domain.order.repository.OrderReconciliationJobRepository;
import jakarta.persistence.EntityManager;
import jakarta.persistence.Query;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;

/** Bounded primitive for reclaiming expired leases; deliberately not scheduled. */
@Service
public class OrderReconciliationLeaseRecoveryService {

    private static final String EXPIRED_CLAIMS_SQL = """
            SELECT order_id
              FROM order_reconciliation_jobs
             WHERE status = 'RUNNING'
               AND lease_until IS NOT NULL
               AND lease_until < :now
             ORDER BY lease_until, order_id
             LIMIT :batchSize
             FOR UPDATE SKIP LOCKED
            """;

    private final EntityManager entityManager;
    private final OrderReconciliationJobRepository jobRepository;

    public OrderReconciliationLeaseRecoveryService(
            EntityManager entityManager,
            OrderReconciliationJobRepository jobRepository
    ) {
        this.entityManager = entityManager;
        this.jobRepository = jobRepository;
    }

    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public List<Long> recoverExpiredClaims(int batchSize, Instant now) {
        if (batchSize <= 0) {
            throw new IllegalArgumentException("batchSize must be positive");
        }
        Query query = entityManager.createNativeQuery(EXPIRED_CLAIMS_SQL)
                .setParameter("now", now)
                .setParameter("batchSize", batchSize);
        @SuppressWarnings("unchecked")
        List<Number> orderIds = query.getResultList();
        List<Long> recovered = new ArrayList<>(orderIds.size());
        for (Number rawOrderId : orderIds) {
            Long orderId = rawOrderId.longValue();
            OrderReconciliationJob job = jobRepository.findById(orderId)
                    .orElseThrow(() -> new IllegalStateException("locked reconciliation job disappeared"));
            job.recoverExpiredClaim(now);
            recovered.add(orderId);
        }
        entityManager.flush();
        return List.copyOf(recovered);
    }
}
