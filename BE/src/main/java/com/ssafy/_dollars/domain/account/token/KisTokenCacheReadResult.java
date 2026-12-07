package com.ssafy._dollars.domain.account.token;

import java.util.Objects;

public final class KisTokenCacheReadResult {

    public enum Status { HIT, MISS, UNAVAILABLE }

    private final Status status;
    private final String accessToken;

    private KisTokenCacheReadResult(Status status, String accessToken) {
        this.status = Objects.requireNonNull(status, "status must not be null");
        this.accessToken = accessToken;
    }

    public static KisTokenCacheReadResult hit(String accessToken) {
        if (accessToken == null || accessToken.isBlank()) {
            throw new IllegalArgumentException("access token must not be blank");
        }
        return new KisTokenCacheReadResult(Status.HIT, accessToken);
    }

    public static KisTokenCacheReadResult miss() {
        return new KisTokenCacheReadResult(Status.MISS, null);
    }

    public static KisTokenCacheReadResult unavailable() {
        return new KisTokenCacheReadResult(Status.UNAVAILABLE, null);
    }

    public Status status() {
        return status;
    }

    public String accessToken() {
        return accessToken;
    }

    @Override
    public String toString() {
        return "KisTokenCacheReadResult[status=" + status
                + ", accessToken=" + (status == Status.HIT ? "<redacted>" : "<none>") + ']';
    }
}
