package com.ssafy._dollars.domain.account.coordination;

import java.util.Objects;

public class UserKisCoordinationException extends RuntimeException {

    private final UserKisCoordinationFailureReason reason;

    public UserKisCoordinationException(UserKisCoordinationFailureReason reason, Throwable cause) {
        super("user KIS coordination is unavailable", cause);
        this.reason = Objects.requireNonNull(reason, "reason must not be null");
    }

    public UserKisCoordinationFailureReason reason() {
        return reason;
    }
}
