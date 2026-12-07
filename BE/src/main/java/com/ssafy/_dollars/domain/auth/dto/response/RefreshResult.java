package com.ssafy._dollars.domain.auth.dto.response;

public record RefreshResult(String accessToken, String refreshToken) {
    public RefreshResponse toResponse() {
        return new RefreshResponse(accessToken);
    }
}
