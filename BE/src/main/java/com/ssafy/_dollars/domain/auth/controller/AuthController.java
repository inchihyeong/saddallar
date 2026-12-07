package com.ssafy._dollars.domain.auth.controller;

import com.ssafy._dollars.domain.auth.dto.request.GoogleLogin;
import com.ssafy._dollars.domain.auth.dto.response.LoginResponse;
import com.ssafy._dollars.domain.auth.dto.response.LoginResult;
import com.ssafy._dollars.domain.auth.dto.response.RefreshResponse;
import com.ssafy._dollars.domain.auth.dto.response.RefreshResult;
import com.ssafy._dollars.domain.auth.service.AuthService;
import com.ssafy._dollars.domain.notification.service.SseEmitterRegistry;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.CookieValue;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Optional;

@RestController
@RequiredArgsConstructor
@RequestMapping(value = "/api/v1/auth", produces = MediaType.APPLICATION_JSON_VALUE)
public class AuthController {

    private static final String REFRESH_COOKIE = RefreshTokenCookies.NAME;

    private final AuthService authService;
    private final RefreshTokenCookies refreshTokenCookies;
    private final SseEmitterRegistry sseEmitterRegistry;

    @PostMapping("/google")
    public ResponseEntity<LoginResponse> oauthGoogle(@RequestBody @Valid GoogleLogin request) {
        LoginResult result = authService.loginWithGoogle(request.code());

        return ResponseEntity.status(HttpStatus.OK)
                .header(HttpHeaders.SET_COOKIE, refreshTokenCookies.create(result.refreshToken()).toString())
                .body(result.toResponse());
    }

    @PostMapping("/refresh")
    public ResponseEntity<RefreshResponse> refresh(
            @CookieValue(value = REFRESH_COOKIE, required = false) String refreshToken
    ) {
        RefreshResult result = authService.refresh(refreshToken);

        return ResponseEntity.ok()
                .header(HttpHeaders.SET_COOKIE, refreshTokenCookies.create(result.refreshToken()).toString())
                .body(result.toResponse());
    }

    @PostMapping("/logout")
    public ResponseEntity<Void> logout(
            @CookieValue(value = REFRESH_COOKIE, required = false) String refreshToken
    ) {
        Optional<Long> userId = authService.logout(refreshToken);
        userId.ifPresent(sseEmitterRegistry::disconnect);
        return ResponseEntity.noContent()
                .header(HttpHeaders.SET_COOKIE, refreshTokenCookies.delete().toString())
                .build();
    }
}
