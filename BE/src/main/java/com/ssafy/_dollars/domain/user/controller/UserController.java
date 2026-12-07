package com.ssafy._dollars.domain.user.controller;

import jakarta.validation.Valid;

import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import com.ssafy._dollars.domain.auth.controller.RefreshTokenCookies;
import com.ssafy._dollars.domain.notification.service.SseEmitterRegistry;
import com.ssafy._dollars.domain.user.dto.request.UserProfileUpdateRequest;
import com.ssafy._dollars.domain.user.dto.response.UserProfileResponse;
import com.ssafy._dollars.domain.user.service.UserProfileService;
import com.ssafy._dollars.domain.user.service.UserWithdrawalService;
import com.ssafy._dollars.global.response.ApiResponse;
import com.ssafy._dollars.global.security.AuthenticatedUser;

import lombok.RequiredArgsConstructor;

/**
 * 마이페이지 — 내 프로필.
 *
 * <p>경로가 {@code /me} 인 이유: 사용자 식별자는 인증 정보에서만 온다. URL 에
 * {@code /users/{id}} 를 두면 다른 사람의 id 를 넣어 보는 경로가 생긴다.</p>
 */
@RestController
@RequiredArgsConstructor
@RequestMapping(value = "/api/v1/users", produces = MediaType.APPLICATION_JSON_VALUE)
public class UserController {

    private final UserProfileService userProfileService;
    private final UserWithdrawalService userWithdrawalService;
    private final RefreshTokenCookies refreshTokenCookies;
    private final SseEmitterRegistry sseEmitterRegistry;

    @GetMapping("/me")
    public ResponseEntity<ApiResponse<UserProfileResponse>> getMyProfile(Authentication authentication) {
        Long userId = AuthenticatedUser.id(authentication);
        return ResponseEntity.ok(ApiResponse.ok(UserProfileResponse.from(userProfileService.getProfile(userId))));
    }

    @PatchMapping("/me")
    public ResponseEntity<ApiResponse<UserProfileResponse>> updateMyProfile(
            Authentication authentication,
            @Valid @RequestBody UserProfileUpdateRequest request
    ) {
        Long userId = AuthenticatedUser.id(authentication);
        return ResponseEntity.ok(
                ApiResponse.ok(UserProfileResponse.from(userProfileService.updateProfile(userId, request)))
        );
    }

    /**
     * 회원 탈퇴. soft delete — 계좌 연결 해제, 리프레시 토큰 폐기, 개인정보 삭제.
     *
     * <p>로그아웃과 같이 리프레시 쿠키를 지우고 SSE 연결을 끊는다. 쿠키는 서버에서 이미
     * 폐기했지만 브라우저에 남으면 다음 {@code /auth/refresh} 에서 401 을 만들어 프론트를
     * 헷갈리게 한다.</p>
     */
    @DeleteMapping("/me")
    public ResponseEntity<Void> withdraw(Authentication authentication) {
        Long userId = AuthenticatedUser.id(authentication);
        userWithdrawalService.withdraw(userId);
        sseEmitterRegistry.disconnect(userId);
        return ResponseEntity.noContent()
                .header(HttpHeaders.SET_COOKIE, refreshTokenCookies.delete().toString())
                .build();
    }
}
