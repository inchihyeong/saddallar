package com.ssafy._dollars.domain.auth.dto.response;


import com.ssafy._dollars.domain.user.entity.Role;
import com.ssafy._dollars.domain.user.entity.User;

public record LoginResponse(
        String accessToken,
        UserSummary user
) {
    public record UserSummary(
            Long id,
            String name,
            String email,
            String profileImg,
            Role role,
            boolean isAccountConnected
    ) {
        public static UserSummary from(User user, boolean isAccountConnected) {
            return new UserSummary(
                    user.getId(),
                    user.getName(),
                    user.getEmail(),
                    user.getProfileImg(),
                    user.getRole(),
                    isAccountConnected
            );
        }
    }
}
