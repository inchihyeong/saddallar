package com.ssafy._dollars.global.security;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;

import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

class AuthenticatedUserTest {

    @Test
    void returnsPrincipalWhenItIsLong() {
        var authentication = new UsernamePasswordAuthenticationToken(42L, null, List.of());

        assertThat(AuthenticatedUser.id(authentication)).isEqualTo(42L);
    }

    @Test
    void rejectsNullAuthenticationAs401() {
        assertThatThrownBy(() -> AuthenticatedUser.id(null))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.UNAUTHORIZED);
    }

    @Test
    void rejectsStringPrincipalAs401() {
        // JwtAuthenticationFilter 는 Long 을 넣는다. 문자열이 오면 필터를 거치지 않은 요청이다.
        // parseLong(getName()) 으로 읽으면 여기서 통과해 버린다 — 그 관용을 막는 테스트다.
        var authentication = new UsernamePasswordAuthenticationToken("42", null, List.of());

        assertThatThrownBy(() -> AuthenticatedUser.id(authentication))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.UNAUTHORIZED);
    }
}
