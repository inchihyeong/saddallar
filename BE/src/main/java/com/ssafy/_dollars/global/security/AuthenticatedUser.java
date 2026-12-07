package com.ssafy._dollars.global.security;

import org.springframework.security.core.Authentication;

import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

/**
 * 인증된 요청에서 userId 를 꺼낸다.
 *
 * <p>{@code JwtAuthenticationFilter} 가 principal 에 {@code Long userId} 를 넣는다.
 * 그 계약이 여기 한 곳에만 있어야 한다 — 컨트롤러마다 따로 꺼내면 어떤 곳은
 * {@code instanceof Long} 으로, 어떤 곳은 {@code parseLong(getName())} 으로 읽게 되고
 * 인증이 없을 때 한쪽은 401, 다른 쪽은 500 을 낸다.</p>
 *
 * <p>인증 정보가 없거나 principal 이 {@code Long} 이 아니면 {@link ErrorCode#UNAUTHORIZED}.
 * 사용자 식별자는 요청 본문이 아니라 여기서만 얻는다.</p>
 */
public final class AuthenticatedUser {

    private AuthenticatedUser() {
    }

    public static Long id(Authentication authentication) {
        if (authentication == null || !(authentication.getPrincipal() instanceof Long userId)) {
            throw new BusinessException(ErrorCode.UNAUTHORIZED);
        }
        return userId;
    }
}
