package com.ssafy._dollars.domain.chat.ai.event;

public class AiEventConsistencyException extends AiEventPermanentException {

    public AiEventConsistencyException(String message) {
        super(message);
    }
}
