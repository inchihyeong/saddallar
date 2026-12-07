package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.entity.OrderReconciliationJob;
import com.ssafy._dollars.domain.order.repository.OrderReconciliationJobRepository;
import jakarta.persistence.EntityManager;
import jakarta.persistence.Query;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

/** PostgreSQL-backed claim primitive. It deliberately does not perform broker I/O. */
@Service
public class OrderReconciliationClaimService {

    private static final String CLAIMABLE_JOBS_SQL = """
            SELECT order_id
              FROM order_reconciliation_jobs
             WHERE status = 'PENDING'
               AND (next_attempt_at IS NULL OR next_attempt_at <= :now)
               AND (backoff_until IS NULL OR backoff_until <= :now)
             ORDER BY next_attempt_at NULLS FIRST, order_id
             LIMIT :batchSize
             FOR UPDATE SKIP LOCKED
            """;

    private final EntityManager entityManager;
    private final OrderReconciliationJobRepository jobRepository;
    private final Duration leaseDuration;

    public OrderReconciliationClaimService(
            EntityManager entityManager,
            OrderReconciliationJobRepository jobRepository,
            @Value("${ib.kis.order-reconciliation.lease-duration}") Duration leaseDuration
    ) {
        this.entityManager = entityManager;
        this.jobRepository = jobRepository;
        if (leaseDuration == null || leaseDuration.isZero() || leaseDuration.isNegative()) {
            throw new IllegalArgumentException("reconciliation lease duration must be positive");
        }
        this.leaseDuration = leaseDuration;
    }

    /**
     * Locks and marks a bounded set of due jobs. The surrounding Spring transaction commits before
     * the returned claim list reaches the caller, so a returned token is safe to use for external work.
     */
    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public List<ClaimedReconciliationJob> claimDue(int batchSize, Instant now) {
        if (batchSize <= 0) {
            throw new IllegalArgumentException("batchSize must be positive");
        }
        if (now == null) {
            throw new IllegalArgumentException("now is required");
        }

        Query query = entityManager.createNativeQuery(CLAIMABLE_JOBS_SQL)
                .setParameter("now", now)
                .setParameter("batchSize", batchSize);
        @SuppressWarnings("unchecked")
        List<Number> orderIds = query.getResultList();
        Instant leaseUntil = now.plus(leaseDuration);
        List<ClaimedReconciliationJob> claims = new ArrayList<>(orderIds.size());
        for (Number rawOrderId : orderIds) {
            Long orderId = rawOrderId.longValue();
            OrderReconciliationJob job = jobRepository.findById(orderId)
                    .orElseThrow(() -> new IllegalStateException("locked reconciliation job disappeared"));
            String claimedTriggerReason = job.getLastTriggerReason();
            UUID token = UUID.randomUUID();
            job.claim(token, leaseUntil, now);
            claims.add(new ClaimedReconciliationJob(
                    orderId, token, job.getClaimGeneration(), job.getLeaseUntil(), claimedTriggerReason));
        }
        entityManager.flush();
        return List.copyOf(claims);
    }
}
