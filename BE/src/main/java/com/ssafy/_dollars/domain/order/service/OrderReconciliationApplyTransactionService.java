package com.ssafy._dollars.domain.order.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderExecution;
import com.ssafy._dollars.domain.order.entity.OrderReconciliationJob;
import com.ssafy._dollars.domain.order.reconciliation.BrokerOrderSnapshot;
import com.ssafy._dollars.domain.order.reconciliation.OrderReconciliationApplyResult;
import com.ssafy._dollars.domain.order.reconciliation.OrderSnapshotInterpretationResult;
import com.ssafy._dollars.domain.order.reconciliation.OrderSnapshotInterpreter;
import com.ssafy._dollars.domain.order.reconciliation.ReconciliationContext;
import com.ssafy._dollars.domain.order.reconciliation.SnapshotDiscrepancyEvidence;
import com.ssafy._dollars.domain.order.repository.OrderExecutionRepository;
import com.ssafy._dollars.domain.order.repository.OrderReconciliationJobRepository;
import com.ssafy._dollars.domain.order.repository.OrderRepository;
import jakarta.persistence.EntityNotFoundException;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.Objects;

/** Fenced TX6 primitive. It applies only snapshots from the current durable job claim. */
@Service
public class OrderReconciliationApplyTransactionService {

    private final OrderReconciliationJobRepository jobRepository;
    private final OrderRepository orderRepository;
    private final OrderExecutionRepository executionRepository;
    private final OrderSnapshotInterpreter interpreter;
    private final OrderReconciliationCompletionPolicy completionPolicy;
    private final ObjectMapper objectMapper;
    private final OrderNotificationTransactionWriter notificationWriter;

    @Autowired
    public OrderReconciliationApplyTransactionService(
            OrderReconciliationJobRepository jobRepository,
            OrderRepository orderRepository,
            OrderExecutionRepository executionRepository,
            OrderSnapshotInterpreter interpreter,
            OrderReconciliationCompletionPolicy completionPolicy,
            ObjectMapper objectMapper,
            OrderNotificationTransactionWriter notificationWriter
    ) {
        this.jobRepository = jobRepository;
        this.orderRepository = orderRepository;
        this.executionRepository = executionRepository;
        this.interpreter = interpreter;
        this.completionPolicy = completionPolicy;
        this.objectMapper = objectMapper;
        this.notificationWriter = notificationWriter;
    }

    /** Compatibility constructor for focused unit tests that do not enable notifications. */
    public OrderReconciliationApplyTransactionService(
            OrderReconciliationJobRepository jobRepository,
            OrderRepository orderRepository,
            OrderExecutionRepository executionRepository,
            OrderSnapshotInterpreter interpreter,
            OrderReconciliationCompletionPolicy completionPolicy,
            ObjectMapper objectMapper
    ) {
        this(jobRepository, orderRepository, executionRepository, interpreter,
                completionPolicy, objectMapper, null);
    }

    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public OrderReconciliationApplyResult applySnapshot(
            ClaimedReconciliationJob claim,
            BrokerOrderSnapshot snapshot,
            Instant now
    ) {
        Objects.requireNonNull(claim, "claim");
        Objects.requireNonNull(now, "now");

        // Lock ordering is deliberate: Job -> Order -> Execution.
        OrderReconciliationJob job = jobRepository.findByOrderIdForUpdate(claim.orderId())
                .orElseThrow(() -> new EntityNotFoundException("reconciliation job not found"));
        if (!job.isClaimedBy(claim.claimToken())) {
            return new OrderReconciliationApplyResult.StaleClaim(claim.orderId());
        }
        job.recordSuccessfulBrokerRead(claim.claimToken(), now);

        Order order = orderRepository.findByIdForUpdate(claim.orderId())
                .orElseThrow(() -> new EntityNotFoundException("order not found"));
        OrderExecution execution = executionRepository.findByIdForUpdate(order.getOrderExecutionId())
                .orElseThrow(() -> new EntityNotFoundException("order execution not found"));
        ReconciliationContext context = ReconciliationContext.from(order, execution);
        OrderSnapshotInterpretationResult interpretation = interpreter.interpret(context, snapshot);

        if (interpretation instanceof OrderSnapshotInterpretationResult.Interpreted valid) {
            var previousStatus = order.getStatus();
            long previousStateVersion = order.getStateVersion();
            boolean changed = order.applyReconciliation(valid.interpretation(), now);
            if (notificationWriter != null) {
                notificationWriter.write(order, previousStatus, previousStateVersion, now);
            }
            completionPolicy.completeValidRead(job, order, claim, previousStatus, changed, now);
            return new OrderReconciliationApplyResult.Applied(
                    order.getId(), order.getStatus(), order.getStateVersion(), changed);
        }
        if (interpretation instanceof OrderSnapshotInterpretationResult.Discrepancy discrepancy) {
            suspendForDiscrepancy(job, claim, discrepancy.evidence(), now);
            return new OrderReconciliationApplyResult.SuspendedDiscrepancy(
                    claim.orderId(), discrepancy.evidence().code());
        }
        if (interpretation instanceof OrderSnapshotInterpretationResult.Unsupported unsupported) {
            job.suspendClaim(claim.claimToken(), unsupported.code(), now);
            return new OrderReconciliationApplyResult.SuspendedUnsupported(claim.orderId(), unsupported.code());
        }
        OrderSnapshotInterpretationResult.InvalidSnapshot invalid =
                (OrderSnapshotInterpretationResult.InvalidSnapshot) interpretation;
        SnapshotDiscrepancyEvidence evidence = new SnapshotDiscrepancyEvidence(
                invalid.code(), invalid.field(), "valid broker snapshot", "invalid broker snapshot");
        suspendForDiscrepancy(job, claim, evidence, now);
        return new OrderReconciliationApplyResult.SuspendedDiscrepancy(claim.orderId(), invalid.code());
    }

    private void suspendForDiscrepancy(
            OrderReconciliationJob job,
            ClaimedReconciliationJob claim,
            SnapshotDiscrepancyEvidence evidence,
            Instant now
    ) {
        job.suspendClaimForDiscrepancy(
                claim.claimToken(), evidence.code(), objectMapper.valueToTree(evidence), now);
    }
}
