package com.ssafy._dollars.domain.order.service;

import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.UUID;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class OrderNotificationOutboxRelaySchedulerTest {

    @Test
    void onePublishFailureDoesNotStopTheRestOfTheClaimedBatch() {
        OrderNotificationOutboxClaimService claimService = mock(OrderNotificationOutboxClaimService.class);
        OrderNotificationRedisPublisher publisher = mock(OrderNotificationRedisPublisher.class);
        OrderNotificationOutboxStateService stateService = mock(OrderNotificationOutboxStateService.class);
        ClaimedOrderNotification first = notification(1L);
        ClaimedOrderNotification second = notification(2L);
        when(claimService.claim()).thenReturn(List.of(first, second));
        doThrow(new IllegalStateException("redis down")).when(publisher).publish(first);
        when(stateService.markPublished(second)).thenReturn(true);

        OrderNotificationOutboxRelayScheduler scheduler = new OrderNotificationOutboxRelayScheduler(
                claimService, publisher, stateService, new SimpleMeterRegistry());

        scheduler.relay();

        verify(stateService).handleFailure(any(ClaimedOrderNotification.class), any(Throwable.class));
        verify(publisher).publish(second);
        verify(stateService).markPublished(second);
    }

    @Test
    void markPublishedFailureAfterRedisPublishLeavesClaimForLeaseRecovery() {
        OrderNotificationOutboxClaimService claimService = mock(OrderNotificationOutboxClaimService.class);
        OrderNotificationRedisPublisher publisher = mock(OrderNotificationRedisPublisher.class);
        OrderNotificationOutboxStateService stateService = mock(OrderNotificationOutboxStateService.class);
        ClaimedOrderNotification notification = notification(3L);
        when(claimService.claim()).thenReturn(List.of(notification));
        doThrow(new IllegalStateException("database unavailable"))
                .when(stateService).markPublished(notification);

        OrderNotificationOutboxRelayScheduler scheduler = new OrderNotificationOutboxRelayScheduler(
                claimService, publisher, stateService, new SimpleMeterRegistry());

        scheduler.relay();

        verify(publisher).publish(notification);
        verify(stateService).markPublished(notification);
        verify(stateService, never()).handleFailure(any(ClaimedOrderNotification.class), any(Throwable.class));
    }

    private static ClaimedOrderNotification notification(long id) {
        return new ClaimedOrderNotification(
                id, UUID.randomUUID(), id, 7L, 1L, "ORDER_STATE_CHANGED", (short) 1,
                JsonNodeFactory.instance.objectNode(), UUID.randomUUID(), "pod-a", 1);
    }
}
