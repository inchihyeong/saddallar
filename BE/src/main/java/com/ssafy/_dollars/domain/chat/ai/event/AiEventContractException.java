package com.ssafy._dollars.domain.chat.ai.event;

public class AiEventContractException extends AiEventPermanentException {

    public AiEventContractException(String message) {
        super(message);
    }

    public AiEventContractException(String message, Throwable cause) {
        super(message, cause);
    }
}
