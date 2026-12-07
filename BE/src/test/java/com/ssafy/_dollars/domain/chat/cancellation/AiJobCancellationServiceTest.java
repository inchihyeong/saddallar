package com.ssafy._dollars.domain.chat.cancellation;

import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.BDDMockito.given;

import java.time.LocalDateTime;
import java.util.Optional;
import java.util.UUID;

import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;

@ExtendWith(MockitoExtension.class)
class AiJobCancellationServiceTest {

    @Mock
    private ChatRepository chatRepository;

    @Mock
    private AiJobRepository aiJobRepository;

    @Mock
    private AiJobCancellationExecutor cancellationExecutor;

    private AiJobCancellationService service;
    private Chat chat;
    private AiJob job;

    @BeforeEach
    void setUp() {
        service = new AiJobCancellationService(
                chatRepository,
                aiJobRepository,
                cancellationExecutor
        );
        chat = Chat.builder().userId(42L).title("chat").build();
        ReflectionTestUtils.setField(chat, "id", 10L);
        job = AiJob.requested(
                10L, 20L, UUID.randomUUID(),
                LocalDateTime.of(2026, 9, 18, 13, 0),
                LocalDateTime.of(2026, 9, 18, 12, 0)
        );
        ReflectionTestUtils.setField(job, "aiJobId", 30L);
        given(chatRepository.findOwnedActiveByIdForUpdate(10L, 42L))
                .willReturn(Optional.of(chat));
        given(aiJobRepository.findByChatIdAndUserMessageIdForUpdate(10L, 20L))
                .willReturn(Optional.of(job));
    }

    @Test
    void forwardsOnlyOwnedMatchingTargetToExecutor() {
        service.cancelByUser(42L, 10L, 20L);

        verify(cancellationExecutor).cancel(
                chat, job, AiJobCancellationReason.USER_CANCELLED);
    }

    @Test
    void rejectsJobFromAnotherChatBeforeCancellation() {
        given(aiJobRepository.findByChatIdAndUserMessageIdForUpdate(10L, 20L))
                .willReturn(Optional.empty());

        assertThatThrownBy(() -> service.cancelByUser(42L, 10L, 20L))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        org.assertj.core.api.Assertions.assertThat(exception.getErrorCode())
                                .isEqualTo(ErrorCode.RESOURCE_NOT_FOUND));

        verify(cancellationExecutor, never()).cancel(any(), any(), any());
    }
}
