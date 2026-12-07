package com.ssafy._dollars.domain.chat.cancellation;

import static org.assertj.core.api.Assertions.assertThatCode;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.inOrder;

import java.time.Instant;
import java.util.UUID;

import com.ssafy._dollars.domain.chat.notification.AiChatNotification;
import com.ssafy._dollars.domain.chat.notification.AiChatNotificationPublisher;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InOrder;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

@ExtendWith(MockitoExtension.class)
class AiJobCancellationFacadeTest {

    @Mock
    private AiJobCancellationService cancellationService;

    @Mock
    private AiChatNotificationPublisher notificationPublisher;

    @Test
    void publishesOnlyAfterTransactionalCancellationReturnsAndSwallowsRedisFailure() {
        AiChatNotification notification = new AiChatNotification(
                UUID.randomUUID(),
                "AI_JOB_CANCELLED",
                42L,
                10L,
                20L,
                null,
                null,
                "CANCELLED",
                null,
                null,
                null,
                "USER_CANCELLED",
                "응답 생성을 취소했습니다.",
                Instant.parse("2026-09-18T12:00:00Z")
        );
        given(cancellationService.cancelByUser(42L, 10L, 30L))
                .willReturn(new AiJobCancellationOutcome(
                        AiJobCancellationResult.CANCELLED,
                        notification
                ));
        doThrow(new IllegalStateException("redis unavailable"))
                .when(notificationPublisher).publish(notification);
        AiJobCancellationFacade facade = new AiJobCancellationFacade(
                cancellationService,
                notificationPublisher
        );

        assertThatCode(() -> facade.cancelByUser(42L, 10L, 30L))
                .doesNotThrowAnyException();

        InOrder order = inOrder(cancellationService, notificationPublisher);
        order.verify(cancellationService).cancelByUser(42L, 10L, 30L);
        order.verify(notificationPublisher).publish(notification);
    }

    @Test
    void doesNotPublishForAlreadyTerminalCancellation() {
        given(cancellationService.cancelByUser(42L, 10L, 30L))
                .willReturn(new AiJobCancellationOutcome(
                        AiJobCancellationResult.ALREADY_TERMINAL,
                        null
                ));
        AiJobCancellationFacade facade = new AiJobCancellationFacade(
                cancellationService,
                notificationPublisher
        );

        facade.cancelByUser(42L, 10L, 30L);

        org.mockito.Mockito.verifyNoInteractions(notificationPublisher);
    }
}
