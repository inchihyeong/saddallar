package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.entity.OrderReconciliationJob;
import com.ssafy._dollars.domain.order.repository.OrderReconciliationJobRepository;
import jakarta.persistence.EntityNotFoundException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.Locale;
import java.util.Objects;

/** Applies expected inquiry outcomes only while the caller still owns the durable claim. */
@Service
public class OrderReconciliationFailureTransactionService {

    private final OrderReconciliationJobRepository jobRepository;
    private final OrderReconciliationBackoffPolicy backoffPolicy;

    public OrderReconciliationFailureTransactionService(
            OrderReconciliationJobRepository jobRepository,
            OrderReconciliationBackoffPolicy backoffPolicy
    ) {
        this.jobRepository = jobRepository;
        this.backoffPolicy = backoffPolicy;
    }

    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public FencedReconciliationFailureResult retry(
            ClaimedReconciliationJob claim, String errorCode, boolean rateLimited, Instant now
    ) {
        Objects.requireNonNull(now, "now");
        OrderReconciliationJob job = lockCurrentJob(claim);
        if (job == null) {
            return new FencedReconciliationFailureResult.StaleClaim(claim.orderId());
        }
        int nextFailureCount = job.getConsecutiveFailureCount() + 1;
        Instant retryAt = now.plus(backoffPolicy.retryDelay(nextFailureCount, rateLimited));
        int recordedCount = job.retryClaim(claim.claimToken(), safeCode(errorCode), retryAt, retryAt, now,
                claim.claimedTriggerReason());
        return new FencedReconciliationFailureResult.RetryScheduled(safeCode(errorCode), recordedCount, retryAt, retryAt);
    }

    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public FencedReconciliationFailureResult deferNotFound(ClaimedReconciliationJob claim, Instant now) {
        Objects.requireNonNull(now, "now");
        OrderReconciliationJob job = lockCurrentJob(claim);
        if (job == null) {
            return new FencedReconciliationFailureResult.StaleClaim(claim.orderId());
        }
        Instant retryAt = now.plus(backoffPolicy.notFoundDelay());
        job.deferNotFound(claim.claimToken(), retryAt, now, claim.claimedTriggerReason());
        return new FencedReconciliationFailureResult.NotFoundDeferred(retryAt);
    }

    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public FencedReconciliationFailureResult suspend(
            ClaimedReconciliationJob claim, String reason, Instant now
    ) {
        Objects.requireNonNull(now, "now");
        String safeReason = safeCode(reason);
        OrderReconciliationJob job = lockCurrentJob(claim);
        if (job == null) {
            return new FencedReconciliationFailureResult.StaleClaim(claim.orderId());
        }
        job.suspendClaimWithError(claim.claimToken(), safeReason, safeReason, now);
        return new FencedReconciliationFailureResult.Suspended(safeReason);
    }

    private OrderReconciliationJob lockCurrentJob(ClaimedReconciliationJob claim) {
        OrderReconciliationJob job = jobRepository.findByOrderIdForUpdate(claim.orderId())
                .orElseThrow(() -> new EntityNotFoundException("reconciliation job not found"));
        return job.isClaimedBy(claim.claimToken()) ? job : null;
    }

    private static String safeCode(String value) {
        if (value == null || value.isBlank()) {
            return "INQUIRY_FAILURE";
        }
        String safe = value.toUpperCase(Locale.ROOT).replaceAll("[^A-Z0-9_]", "_");
        if (safe.length() > 64) {
            safe = safe.substring(0, 64);
        }
        return safe.isBlank() ? "INQUIRY_FAILURE" : safe;
    }
}
