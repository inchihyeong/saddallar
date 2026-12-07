package com.ssafy._dollars.domain.auth.dto.response;

import com.ssafy._dollars.domain.user.entity.User;

public record LoginResult(
        String accessToken,
        String refreshToken,
        User user,
        boolean accountConnected
) {
    public LoginResponse toResponse() {
        return new LoginResponse(
                accessToken,
                LoginResponse.UserSummary.from(user, accountConnected)
        );
    }
}
