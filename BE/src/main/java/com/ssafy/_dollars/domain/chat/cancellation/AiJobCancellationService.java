package com.ssafy._dollars.domain.chat.cancellation;

import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import lombok.RequiredArgsConstructor;

@Service
@RequiredArgsConstructor
public class AiJobCancellationService {

    private final ChatRepository chatRepository;
    private final AiJobRepository aiJobRepository;
    private final AiJobCancellationExecutor cancellationExecutor;

    @Transactional
    public AiJobCancellationOutcome cancelByUser(
            Long userId,
            Long chatId,
            Long userMessageId
    ) {
        Chat chat = chatRepository.findOwnedActiveByIdForUpdate(chatId, userId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        AiJob job = aiJobRepository.findByChatIdAndUserMessageIdForUpdate(chatId, userMessageId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));

        return cancellationExecutor.cancel(
                chat,
                job,
                AiJobCancellationReason.USER_CANCELLED
        );
    }
}
