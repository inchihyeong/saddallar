package com.ssafy._dollars.domain.chat.ai.event;

/**
 * An event that cannot succeed by retrying the same Kafka record.
 * Consumers acknowledge these records after recording the rejection.
 */
public abstract class AiEventPermanentException extends RuntimeException {

    protected AiEventPermanentException(String message) {
        super(message);
    }

    protected AiEventPermanentException(String message, Throwable cause) {
        super(message, cause);
    }
}
