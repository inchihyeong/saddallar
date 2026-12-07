package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderReconciliationJob;
import com.ssafy._dollars.domain.order.entity.ReconciliationJobStatus;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.ReconciliationTriggerReason;
import com.ssafy._dollars.domain.order.repository.OrderReconciliationJobRepository;
import com.ssafy._dollars.domain.order.repository.OrderRepository;
import jakarta.persistence.EntityManager;
import jakarta.persistence.Query;
import jakarta.persistence.EntityNotFoundException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

/** Bounded durable obligation repair primitive. It is deliberately not scheduled. */
@Service
public class OrderReconciliationRepairService {

    private static final String REPAIR_CANDIDATES_SQL = """
            SELECT j.order_id
              FROM order_reconciliation_jobs j
              JOIN orders o ON o.order_id = j.order_id
             WHERE j.status = 'IDLE'
               AND (
                    (o.status IN ('SUBMITTED', 'PARTIALLY_FILLED', 'UNKNOWN')
                     AND o.external_order_id IS NOT NULL)
                    OR (o.status IN ('FILLED', 'CANCELED') AND o.finalized_at IS NULL)
               )
             ORDER BY j.order_id
             LIMIT :batchSize
             FOR UPDATE OF j SKIP LOCKED
            """;

    private final EntityManager entityManager;
    private final OrderReconciliationJobRepository jobRepository;
    private final OrderRepository orderRepository;
    private final Duration finalProbeDelay;

    public OrderReconciliationRepairService(
            EntityManager entityManager,
            OrderReconciliationJobRepository jobRepository,
            OrderRepository orderRepository,
            @Value("${ib.kis.order-reconciliation.final-probe-delay:5s}") Duration finalProbeDelay
    ) {
        this.entityManager = entityManager;
        this.jobRepository = jobRepository;
        this.orderRepository = orderRepository;
        if (finalProbeDelay == null || finalProbeDelay.isZero() || finalProbeDelay.isNegative()) {
            throw new IllegalArgumentException("final probe delay must be positive");
        }
        this.finalProbeDelay = finalProbeDelay;
    }

    /**
     * Locks candidate Job rows first with SKIP LOCKED, then reloads each Order under lock and
     * rechecks the obligation before scheduling it. Repaired IDs are returned for bounded metrics.
     */
    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public List<Long> repairBatch(int batchSize, Instant now) {
        if (batchSize <= 0) {
            throw new IllegalArgumentException("batchSize must be positive");
        }
        Objects.requireNonNull(now, "now");
        Query query = entityManager.createNativeQuery(REPAIR_CANDIDATES_SQL)
                .setParameter("batchSize", batchSize);
        @SuppressWarnings("unchecked")
        List<Number> orderIds = query.getResultList();
        List<Long> repaired = new ArrayList<>(orderIds.size());

        for (Number rawOrderId : orderIds) {
            Long orderId = rawOrderId.longValue();
            // The candidate query already owns this row lock. Reacquiring it through the repository
            // preserves a clear Job -> Order lock order for reviewers and subsequent mutations.
            OrderReconciliationJob job = jobRepository.findByOrderIdForUpdate(orderId)
                    .orElseThrow(() -> new EntityNotFoundException("reconciliation job not found"));
            if (job.getStatus() != ReconciliationJobStatus.IDLE) {
                continue;
            }
            Order order = orderRepository.findByIdForUpdate(orderId)
                    .orElseThrow(() -> new EntityNotFoundException("order not found"));

            if (isActiveRepairCandidate(order)) {
                if (job.scheduleRepair(ReconciliationTriggerReason.REPAIR, now, now)) {
                    repaired.add(orderId);
                }
                continue;
            }
            if (isUnfinalizedTerminal(order)) {
                Instant dueAt = order.getLastReconciledAt() == null
                        ? now.plus(finalProbeDelay)
                        : max(now, order.getLastReconciledAt().plus(finalProbeDelay));
                if (job.scheduleRepair(ReconciliationTriggerReason.FINAL_PROBE, dueAt, now)) {
                    repaired.add(orderId);
                }
            }
        }
        entityManager.flush();
        return List.copyOf(repaired);
    }

    private static boolean isActiveRepairCandidate(Order order) {
        return order.getExternalOrderId() != null
                && (order.getStatus() == OrderStatus.SUBMITTED
                || order.getStatus() == OrderStatus.PARTIALLY_FILLED
                || order.getStatus() == OrderStatus.UNKNOWN);
    }

    private static boolean isUnfinalizedTerminal(Order order) {
        return order.getFinalizedAt() == null
                && (order.getStatus() == OrderStatus.FILLED || order.getStatus() == OrderStatus.CANCELED);
    }

    private static Instant max(Instant left, Instant right) {
        return left.isAfter(right) ? left : right;
    }
}
