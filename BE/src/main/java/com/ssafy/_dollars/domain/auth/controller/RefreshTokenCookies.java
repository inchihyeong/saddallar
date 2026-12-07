package com.ssafy._dollars.domain.auth.controller;

import java.time.Duration;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.ResponseCookie;
import org.springframework.stereotype.Component;

import com.ssafy._dollars.domain.auth.jwt.JwtProvider;

/**
 * 리프레시 토큰 쿠키 한 곳. 로그인·갱신은 만들고, 로그아웃·탈퇴는 지운다.
 *
 * <p>지우는 쿠키는 만든 쿠키와 {@code path}·{@code secure}·{@code sameSite} 가 같아야
 * 브라우저가 같은 쿠키로 본다. 두 컨트롤러가 각자 만들면 하나만 고쳐서 어긋난다.</p>
 */
@Component
public class RefreshTokenCookies {

    public static final String NAME = "refreshToken";
    private static final String PATH = "/api/v1/auth";

    private final JwtProvider jwtProvider;
    private final boolean secure;

    public RefreshTokenCookies(JwtProvider jwtProvider, @Value("${cookie.secure}") boolean secure) {
        this.jwtProvider = jwtProvider;
        this.secure = secure;
    }

    public ResponseCookie create(String refreshToken) {
        return base(refreshToken)
                .maxAge(Duration.ofMillis(jwtProvider.getRefreshExpMs()))
                .build();
    }

    public ResponseCookie delete() {
        return base("").maxAge(Duration.ZERO).build();
    }

    private ResponseCookie.ResponseCookieBuilder base(String value) {
        return ResponseCookie.from(NAME, value)
                .httpOnly(true)
                .secure(secure)
                .sameSite("Lax")
                .path(PATH);
    }
}
