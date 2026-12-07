package com.ssafy._dollars.domain.user.dto.response;

import com.ssafy._dollars.domain.user.entity.User;

/**
 * 마이페이지 프로필 카드에 필요한 값만 내려준다.
 *
 * <p>{@code providerUserId}·{@code role}·{@code deleted} 는 내부 식별·권한 정보라
 * 응답에 싣지 않는다. 프론트가 쓸 일이 없고, 나가면 되돌릴 수 없다.</p>
 */
public record UserProfileResponse(
        Long userId,
        String name,
        String email,
        String profileImg,
        String provider
) {

    public static UserProfileResponse from(User user) {
        return new UserProfileResponse(
                user.getId(),
                user.getName(),
                user.getEmail(),
                user.getProfileImg(),
                user.getProvider().name()
        );
    }
}
