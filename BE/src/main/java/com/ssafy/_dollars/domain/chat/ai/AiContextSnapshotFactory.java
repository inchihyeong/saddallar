package com.ssafy._dollars.domain.chat.ai;

import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.data.domain.PageRequest;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

@Component
@RequiredArgsConstructor
public class AiContextSnapshotFactory {

    public static final int RECENT_CONTEXT_MESSAGE_LIMIT = 10;

    private final MessageRepository messageRepository;

    public AiContextSnapshot create(Long chatId, Message currentMessage) {
        List<Message> recent = messageRepository.findRecentForContext(
                chatId,
                currentMessage.getId(),
                PageRequest.of(0, RECENT_CONTEXT_MESSAGE_LIMIT)
        );

        List<Message> chronological = new ArrayList<>(recent);
        Collections.reverse(chronological);

        List<AiContextMessage> recentMessages = chronological.stream()
                .map(AiContextSnapshotFactory::toContextMessage)
                .toList();

        return new AiContextSnapshot(
                null,
                recentMessages,
                toContextMessage(currentMessage)
        );
    }

    private static AiContextMessage toContextMessage(Message message) {
        return new AiContextMessage(
                message.getId(),
                message.getRole().name(),
                message.getContent()
        );
    }
}
