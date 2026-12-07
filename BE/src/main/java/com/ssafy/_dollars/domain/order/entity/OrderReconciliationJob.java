package com.ssafy._dollars.domain.order.entity;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;
import org.hibernate.annotations.JdbcTypeCode;
import org.hibernate.type.SqlTypes;

import java.time.Instant;
import java.util.Objects;
import java.util.UUID;

@Entity
@Table(name = "order_reconciliation_jobs")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class OrderReconciliationJob {

    @Id
    @Column(name = "order_id")
    private Long orderId;

    @Enumerated(EnumType.STRING)
    @Column(name = "status", nullable = false, length = 16)
    private ReconciliationJobStatus status;

    @Column(name = "dirty", nullable = false)
    private Boolean dirty;

    @Column(name = "claim_token")
    private UUID claimToken;

    @Column(name = "claim_generation", nullable = false)
    private Long claimGeneration;

    @Column(name = "lease_until")
    private Instant leaseUntil;

    @Column(name = "consecutive_failure_count", nullable = false)
    private Integer consecutiveFailureCount;

    @Column(name = "settle_probe_count", nullable = false)
    private Integer settleProbeCount;

    @Column(name = "next_attempt_at")
    private Instant nextAttemptAt;

    @Column(name = "backoff_until")
    private Instant backoffUntil;

    @Column(name = "last_trigger_reason", length = 32)
    private String lastTriggerReason;

    @Column(name = "trigger_count", nullable = false)
    private Long triggerCount;

    @Column(name = "last_error_code", length = 64)
    private String lastErrorCode;

    @Column(name = "suspend_reason", length = 64)
    private String suspendReason;

    @Column(name = "last_discrepancy_code", length = 64)
    private String lastDiscrepancyCode;

    @JdbcTypeCode(SqlTypes.JSON)
    @Column(name = "last_discrepancy_snapshot", columnDefinition = "jsonb")
    private JsonNode lastDiscrepancySnapshot;

    @Column(name = "last_discrepancy_at")
    private Instant lastDiscrepancyAt;

    @Column(name = "last_triggered_at")
    private Instant lastTriggeredAt;

    @Column(name = "last_started_at")
    private Instant lastStartedAt;

    @Column(name = "last_completed_at")
    private Instant lastCompletedAt;

    @Column(name = "created_at", nullable = false, updatable = false)
    private Instant createdAt;

    @Column(name = "updated_at", nullable = false)
    private Instant updatedAt;

    public static OrderReconciliationJob idleFor(Long orderId, Instant now) {
        OrderReconciliationJob job = new OrderReconciliationJob();
        job.orderId = orderId;
        job.status = ReconciliationJobStatus.IDLE;
        job.dirty = false;
        job.claimGeneration = 0L;
        job.consecutiveFailureCount = 0;
        job.settleProbeCount = 0;
        job.triggerCount = 0L;
        job.createdAt = now;
        job.updatedAt = now;
        return job;
    }

    public boolean trigger(ReconciliationTriggerReason reason, Instant now) {
        Objects.requireNonNull(reason, "reason");
        if (status == ReconciliationJobStatus.SUSPENDED) {
            return false;
        }
        if (status == ReconciliationJobStatus.PENDING
                && !Boolean.TRUE.equals(dirty)
                && reason.name().equals(lastTriggerReason)
                && nextAttemptAt != null
                && !nextAttemptAt.isAfter(now)) {
            return false;
        }
        if (status == ReconciliationJobStatus.RUNNING && Boolean.TRUE.equals(dirty)
                && reason.name().equals(lastTriggerReason)) {
            return false;
        }

        if (status == ReconciliationJobStatus.IDLE) {
            status = ReconciliationJobStatus.PENDING;
            dirty = false;
            backoffUntil = null;
            nextAttemptAt = now;
        } else if (status == ReconciliationJobStatus.PENDING) {
            if (nextAttemptAt == null || nextAttemptAt.isAfter(now)) {
                nextAttemptAt = now;
            }
        } else if (status == ReconciliationJobStatus.RUNNING) {
            dirty = true;
        }
        lastTriggerReason = reason.name();
        lastTriggeredAt = now;
        triggerCount = triggerCount == null ? 1L : triggerCount + 1L;
        updatedAt = now;
        return true;
    }

    /** Clears the current automatic reconciliation obligation while retaining its audit history. */
    public boolean stopAutomaticReconciliation(Instant now) {
        if (status == ReconciliationJobStatus.IDLE
                && Boolean.FALSE.equals(dirty)
                && claimToken == null
                && leaseUntil == null
                && nextAttemptAt == null
                && backoffUntil == null) {
            return false;
        }
        status = ReconciliationJobStatus.IDLE;
        dirty = false;
        claimToken = null;
        leaseUntil = null;
        nextAttemptAt = null;
        backoffUntil = null;
        updatedAt = now;
        return true;
    }

    public void claim(UUID token, Instant claimedLeaseUntil, Instant now) {
        Objects.requireNonNull(token, "token");
        Objects.requireNonNull(claimedLeaseUntil, "leaseUntil");
        Objects.requireNonNull(now, "now");
        if (status != ReconciliationJobStatus.PENDING) {
            throw new IllegalStateException("only PENDING reconciliation jobs can be claimed");
        }
        status = ReconciliationJobStatus.RUNNING;
        dirty = false;
        claimToken = token;
        claimGeneration = (claimGeneration == null ? 0L : claimGeneration) + 1L;
        leaseUntil = claimedLeaseUntil;
        lastStartedAt = now;
        updatedAt = now;
    }

    public boolean isClaimedBy(UUID token) {
        return status == ReconciliationJobStatus.RUNNING
                && token != null
                && token.equals(claimToken);
    }

    /** A typed Found response ends a consecutive transport/API failure streak even if facts mismatch. */
    public void recordSuccessfulBrokerRead(UUID token, Instant now) {
        requireCurrentClaim(token);
        consecutiveFailureCount = 0;
        lastErrorCode = null;
        updatedAt = now;
    }

    /** Completes only the caller's live claim, preserving a trigger received while it was running. */
    public void completeClaim(UUID token, Instant now) {
        requireCurrentClaim(token);
        consecutiveFailureCount = 0;
        // This is an operational "current/last failure" field, not an audit log; a successful
        // broker snapshot must not continue presenting an already recovered failure as active.
        lastErrorCode = null;
        claimToken = null;
        leaseUntil = null;
        lastCompletedAt = now;
        if (Boolean.TRUE.equals(dirty)) {
            status = ReconciliationJobStatus.PENDING;
            dirty = false;
            nextAttemptAt = now;
            // A backoff window is intentionally retained.
        } else {
            status = ReconciliationJobStatus.IDLE;
            dirty = false;
            nextAttemptAt = null;
            backoffUntil = null;
        }
        updatedAt = now;
    }

    /** Completes a successful read while retaining the new obligation observed during the claim. */
    public void completeAfterDirtyTrigger(UUID token, Instant now) {
        requireCurrentClaim(token);
        consecutiveFailureCount = 0;
        lastErrorCode = null;
        status = ReconciliationJobStatus.PENDING;
        dirty = false;
        claimToken = null;
        leaseUntil = null;
        nextAttemptAt = now;
        lastCompletedAt = now;
        // Keep backoffUntil: a concurrent trigger must not bypass a hard rate-limit window.
        updatedAt = now;
    }

    /** Advances only the bounded settle-probe cycle owned by this claim. */
    public int incrementSettleProbeCount(UUID token, Instant now) {
        requireCurrentClaim(token);
        settleProbeCount = (settleProbeCount == null ? 0 : settleProbeCount) + 1;
        updatedAt = now;
        return settleProbeCount;
    }

    public void resetSettleProbeCount(UUID token, Instant now) {
        requireCurrentClaim(token);
        if (settleProbeCount != null && settleProbeCount != 0) {
            settleProbeCount = 0;
            updatedAt = now;
        }
    }

    /** Schedules a bounded follow-up probe without clearing a pre-existing hard backoff. */
    public void scheduleProbe(
            UUID token, ReconciliationTriggerReason reason, Instant retryAt, Instant now
    ) {
        requireCurrentClaim(token);
        if (reason != ReconciliationTriggerReason.SETTLE_PROBE
                && reason != ReconciliationTriggerReason.FINAL_PROBE) {
            throw new IllegalArgumentException("only probe reasons can be scheduled as probes");
        }
        Objects.requireNonNull(retryAt, "retryAt");
        status = ReconciliationJobStatus.PENDING;
        dirty = false;
        claimToken = null;
        leaseUntil = null;
        nextAttemptAt = retryAt;
        lastTriggerReason = reason.name();
        lastTriggeredAt = now;
        triggerCount = triggerCount == null ? 1L : triggerCount + 1L;
        lastCompletedAt = now;
        // A successful probe does not erase a hard backoff that is still in force.
        updatedAt = now;
    }

    /** Ends a current successful claim when no durable follow-up obligation remains. */
    public void completeWithoutObligation(UUID token, Instant now) {
        requireCurrentClaim(token);
        completeClaim(token, now);
    }

    /** Repairs only an IDLE job; unlike a generic trigger this never clears a hard backoff. */
    public boolean scheduleRepair(ReconciliationTriggerReason reason, Instant dueAt, Instant now) {
        Objects.requireNonNull(reason, "reason");
        Objects.requireNonNull(dueAt, "dueAt");
        if (status != ReconciliationJobStatus.IDLE) {
            return false;
        }
        if (reason != ReconciliationTriggerReason.REPAIR
                && reason != ReconciliationTriggerReason.FINAL_PROBE) {
            throw new IllegalArgumentException("repair scheduling requires REPAIR or FINAL_PROBE");
        }
        status = ReconciliationJobStatus.PENDING;
        dirty = false;
        claimToken = null;
        leaseUntil = null;
        nextAttemptAt = dueAt;
        lastTriggerReason = reason.name();
        lastTriggeredAt = now;
        triggerCount = triggerCount == null ? 1L : triggerCount + 1L;
        updatedAt = now;
        return true;
    }

    /** Schedules a retry for a retryable broker/API failure owned by the current claim. */
    public int retryClaim(UUID token, String errorCode, Instant retryAt, Instant retryBackoffUntil, Instant now) {
        return retryClaim(token, errorCode, retryAt, retryBackoffUntil, now, null);
    }

    /** Retains an in-flight probe obligation across retry even if a concurrent trigger changed the reason. */
    public int retryClaim(
            UUID token, String errorCode, Instant retryAt, Instant retryBackoffUntil,
            Instant now, String claimedTriggerReason
    ) {
        requireCurrentClaim(token);
        consecutiveFailureCount = consecutiveFailureCount == null ? 1 : consecutiveFailureCount + 1;
        releaseClaimForPending(retryAt, now);
        backoffUntil = retryBackoffUntil;
        preserveProbeReason(claimedTriggerReason);
        lastErrorCode = requireReason(errorCode);
        lastCompletedAt = now;
        updatedAt = now;
        return consecutiveFailureCount;
    }

    /** Defers a normal broker NotFound without counting it as a transport/API failure. */
    public void deferNotFound(UUID token, Instant retryAt, Instant now) {
        deferNotFound(token, retryAt, now, null);
    }

    /** A successful-but-not-found probe keeps its probe obligation without counting as transport failure. */
    public void deferNotFound(UUID token, Instant retryAt, Instant now, String claimedTriggerReason) {
        requireCurrentClaim(token);
        releaseClaimForPending(retryAt, now);
        preserveProbeReason(claimedTriggerReason);
        lastErrorCode = "NOT_FOUND";
        lastCompletedAt = now;
        updatedAt = now;
        // Existing hard backoff is intentionally retained; NotFound never creates one.
    }

    /** Returns an expired RUNNING lease to PENDING without changing the failure counter. */
    public void recoverExpiredClaim(Instant now) {
        Objects.requireNonNull(now, "now");
        if (status != ReconciliationJobStatus.RUNNING || leaseUntil == null || !leaseUntil.isBefore(now)) {
            throw new IllegalStateException("only expired RUNNING claims can be recovered");
        }
        releaseClaimForPending(now, now);
        lastErrorCode = "CLAIM_LEASE_EXPIRED";
        updatedAt = now;
        // This is recovery, not a successful completion or broker failure.
    }

    public void suspendClaim(UUID token, String reason, Instant now) {
        requireCurrentClaim(token);
        status = ReconciliationJobStatus.SUSPENDED;
        dirty = false;
        claimToken = null;
        leaseUntil = null;
        nextAttemptAt = null;
        suspendReason = requireReason(reason);
        lastCompletedAt = now;
        updatedAt = now;
    }

    /** Suspends a current claim and stores a bounded, non-sensitive diagnostic code. */
    public void suspendClaimWithError(UUID token, String reason, String errorCode, Instant now) {
        suspendClaim(token, reason, now);
        lastErrorCode = requireReason(errorCode);
        updatedAt = now;
    }

    public void suspendClaimForDiscrepancy(UUID token, String code, JsonNode evidence, Instant now) {
        requireCurrentClaim(token);
        String safeCode = requireReason(code);
        status = ReconciliationJobStatus.SUSPENDED;
        dirty = false;
        claimToken = null;
        leaseUntil = null;
        nextAttemptAt = null;
        suspendReason = safeCode;
        lastDiscrepancyCode = safeCode;
        lastDiscrepancySnapshot = evidence;
        lastDiscrepancyAt = now;
        lastCompletedAt = now;
        updatedAt = now;
    }

    private void requireCurrentClaim(UUID token) {
        if (!isClaimedBy(token)) {
            throw new IllegalStateException("reconciliation claim is no longer current");
        }
    }

    private void releaseClaimForPending(Instant retryAt, Instant now) {
        status = ReconciliationJobStatus.PENDING;
        dirty = false;
        claimToken = null;
        leaseUntil = null;
        nextAttemptAt = Objects.requireNonNull(retryAt, "retryAt");
        updatedAt = now;
    }

    private static String requireReason(String reason) {
        if (reason == null || reason.isBlank() || reason.length() > 64) {
            throw new IllegalArgumentException("reconciliation reason must be nonblank and at most 64 characters");
        }
        return reason;
    }

    private void preserveProbeReason(String claimedTriggerReason) {
        if (ReconciliationTriggerReason.SETTLE_PROBE.name().equals(claimedTriggerReason)
                || ReconciliationTriggerReason.FINAL_PROBE.name().equals(claimedTriggerReason)) {
            lastTriggerReason = claimedTriggerReason;
        }
    }

}
