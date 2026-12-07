package com.ssafy._dollars.domain.user.controller;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

import java.util.List;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseCookie;
import org.springframework.http.ResponseEntity;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.Authentication;

import com.ssafy._dollars.domain.auth.controller.RefreshTokenCookies;
import com.ssafy._dollars.domain.notification.service.SseEmitterRegistry;
import com.ssafy._dollars.domain.user.dto.request.UserProfileUpdateRequest;
import com.ssafy._dollars.domain.user.dto.response.UserProfileResponse;
import com.ssafy._dollars.domain.user.entity.Provider;
import com.ssafy._dollars.domain.user.entity.User;
import com.ssafy._dollars.domain.user.service.UserProfileService;
import com.ssafy._dollars.domain.user.service.UserWithdrawalService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ApiResponse;
import com.ssafy._dollars.global.response.ErrorCode;

@ExtendWith(MockitoExtension.class)
class UserControllerTest {

    private static final Long USER_ID = 42L;

    @Mock
    UserProfileService userProfileService;

    @Mock
    UserWithdrawalService userWithdrawalService;

    @Mock
    RefreshTokenCookies refreshTokenCookies;

    @Mock
    SseEmitterRegistry sseEmitterRegistry;

    @Test
    void returnsProfileForAuthenticatedUser() {
        User user = user();
        given(userProfileService.getProfile(USER_ID)).willReturn(user);

        ResponseEntity<ApiResponse<UserProfileResponse>> response =
                controller().getMyProfile(principal(USER_ID));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.OK);
        UserProfileResponse body = response.getBody().data();
        assertThat(body.name()).isEqualTo("김투자");
        assertThat(body.email()).isEqualTo("user@example.com");
        assertThat(body.provider()).isEqualTo("GOOGLE");
    }

    @Test
    void responseDoesNotExposeInternalIdentifiers() {
        // providerUserId·role·deleted 는 응답 레코드에 필드 자체가 없어야 한다.
        assertThat(UserProfileResponse.class.getRecordComponents())
                .extracting(c -> c.getName())
                .containsExactlyInAnyOrder("userId", "name", "email", "profileImg", "provider");
    }

    @Test
    void updatesProfileAndReturnsUpdatedBody() {
        User user = user();
        given(userProfileService.updateProfile(USER_ID, new UserProfileUpdateRequest("이투자", null)))
                .willReturn(user);

        ResponseEntity<ApiResponse<UserProfileResponse>> response =
                controller().updateMyProfile(principal(USER_ID), new UserProfileUpdateRequest("이투자", null));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(response.getBody().success()).isTrue();
    }

    @Test
    void rejectsMissingAuthenticationBeforeCallingService() {
        assertThatThrownBy(() -> controller().getMyProfile(null))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.UNAUTHORIZED);
        verifyNoInteractions(userProfileService);
    }

    @Test
    void rejectsStringPrincipalBeforeCallingService() {
        var authentication = new UsernamePasswordAuthenticationToken("42", null, List.of());

        assertThatThrownBy(() -> controller().getMyProfile(authentication))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.UNAUTHORIZED);
        verifyNoInteractions(userProfileService);
    }

    @Test
    void withdrawReturnsNoContentAndClearsRefreshCookie() {
        given(refreshTokenCookies.delete())
                .willReturn(ResponseCookie.from("refreshToken", "").maxAge(0).path("/api/v1/auth").build());

        ResponseEntity<Void> response = controller().withdraw(principal(USER_ID));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.NO_CONTENT);
        assertThat(response.getHeaders().getFirst(HttpHeaders.SET_COOKIE))
                .contains("refreshToken=;")
                .contains("Max-Age=0");
        verify(userWithdrawalService).withdraw(USER_ID);
        verify(sseEmitterRegistry).disconnect(USER_ID);
    }

    @Test
    void withdrawRejectsMissingAuthenticationBeforeCallingService() {
        assertThatThrownBy(() -> controller().withdraw(null))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.UNAUTHORIZED);
        verifyNoInteractions(userWithdrawalService, sseEmitterRegistry);
    }

    private UserController controller() {
        return new UserController(userProfileService, userWithdrawalService, refreshTokenCookies, sseEmitterRegistry);
    }

    private static Authentication principal(Long userId) {
        return new UsernamePasswordAuthenticationToken(userId, null, List.of());
    }

    private static User user() {
        return User.builder()
                .provider(Provider.GOOGLE)
                .providerUserId("g-1")
                .email("user@example.com")
                .name("김투자")
                .profileImg("https://img/1.png")
                .build();
    }
}
