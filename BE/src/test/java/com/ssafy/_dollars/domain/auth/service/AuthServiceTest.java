package com.ssafy._dollars.domain.auth.service;

import com.ssafy._dollars.domain.account.service.AccountService;
import com.ssafy._dollars.domain.auth.client.GoogleOAuthClient;
import com.ssafy._dollars.domain.auth.dto.response.GoogleTokenResponse;
import com.ssafy._dollars.domain.auth.dto.response.GoogleUserInfo;
import com.ssafy._dollars.domain.auth.dto.response.LoginResult;
import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
import com.ssafy._dollars.domain.auth.repository.RefreshTokenRepository;
import com.ssafy._dollars.domain.user.entity.Provider;
import com.ssafy._dollars.domain.user.entity.Role;
import com.ssafy._dollars.domain.user.entity.User;
import com.ssafy._dollars.domain.user.repository.UserRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.client.HttpClientErrorException;

import java.time.Clock;
import java.util.Optional;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.BDDMockito.given;
import static org.mockito.BDDMockito.then;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class AuthServiceTest {

    @Mock
    GoogleOAuthClient googleOAuthClient;
    @Mock
    UserRepository userRepository;
    @Mock
    JwtProvider jwtProvider;
    @Mock
    RefreshTokenRepository refreshTokenRepository;   // 없으면 @InjectMocks 가 null 을 넣어 issueRefreshToken 에서 NPE
    @Mock
    AccountService accountService;

    private AuthService authService;

    private static final String CODE = "auth-code";
    private static final GoogleTokenResponse TOKEN =
            new GoogleTokenResponse("google-access", 3600, null, "openid email profile", "Bearer");

    @BeforeEach
    void stubGoogle() {
        authService = new AuthService(
                googleOAuthClient,
                userRepository,
                refreshTokenRepository,
                jwtProvider,
                Clock.systemUTC(),
                accountService
        );
        given(googleOAuthClient.getAccessToken(CODE)).willReturn(TOKEN);
        lenient().when(jwtProvider.createAccessToken(any(), any())).thenReturn("our-access");
        lenient().when(jwtProvider.createRefreshToken(any())).thenReturn("our-refresh");
    }

    @Test
    @DisplayName("처음 로그인한 사용자는 저장되고 토큰이 발급된다")
    void firstLogin_savesUser() {
        GoogleUserInfo info = new GoogleUserInfo("sub-1", "aaa@gmail.com", "아무개", "http://img");
        given(googleOAuthClient.getUserInfo("google-access")).willReturn(info);
        given(userRepository.findByProviderAndProviderUserId(Provider.GOOGLE, "sub-1"))
                .willReturn(Optional.empty());
        given(userRepository.save(any(User.class))).willAnswer(inv -> withId(inv.getArgument(0), 1L));
        given(accountService.isConnected(1L)).willReturn(false);

        LoginResult result = authService.loginWithGoogle(CODE);

        then(userRepository).should().save(any(User.class));
        assertThat(result.accessToken()).isEqualTo("our-access");
        assertThat(result.refreshToken()).isEqualTo("our-refresh");
        assertThat(result.user().getName()).isEqualTo("아무개");
        assertThat(result.user().getProviderUserId()).isEqualTo("sub-1");
        assertThat(result.user().getRole()).isEqualTo(Role.USER);
        assertThat(result.accountConnected()).isFalse();
        assertThat(result.toResponse().user().isAccountConnected()).isFalse();
        then(accountService).should().isConnected(1L);
    }

    @Test
    @DisplayName("기존 사용자는 저장하지 않고 토큰만 발급한다")
    void existingUser_doesNotSave() {
        GoogleUserInfo info = new GoogleUserInfo("sub-1", "aaa@gmail.com", "아무개", null);
        User existing = withId(User.builder()
                .provider(Provider.GOOGLE).providerUserId("sub-1").name("기존이름").build(), 7L);
        given(googleOAuthClient.getUserInfo("google-access")).willReturn(info);
        given(userRepository.findByProviderAndProviderUserId(Provider.GOOGLE, "sub-1"))
                .willReturn(Optional.of(existing));
        given(accountService.isConnected(7L)).willReturn(true);

        LoginResult result = authService.loginWithGoogle(CODE);

        then(userRepository).should(never()).save(any());
        then(jwtProvider).should().createAccessToken(7L, Role.USER);
        assertThat(result.user().getName()).isEqualTo("기존이름");   // 구글 이름으로 덮어쓰지 않음
        assertThat(result.accountConnected()).isTrue();
        assertThat(result.toResponse().user().isAccountConnected()).isTrue();
    }

    @Test
    @DisplayName("탈퇴한 사용자가 같은 구글 계정으로 다시 오면 행을 되살리고 개인정보를 다시 채운다")
    void deletedUser_isReactivated() {
        // UNIQUE(provider, provider_user_id) 라 새 행을 만들 수 없다. 탈퇴 때 지운 이메일·이름·사진을
        // 구글이 지금 준 값으로 채운다.
        GoogleUserInfo info = new GoogleUserInfo("sub-1", "back@gmail.com", "돌아온이", "http://img/new");
        User withdrawn = withId(User.builder()
                .provider(Provider.GOOGLE).providerUserId("sub-1").name("옛이름").email("old@gmail.com").build(), 7L);
        withdrawn.withdraw();
        given(googleOAuthClient.getUserInfo("google-access")).willReturn(info);
        given(userRepository.findByProviderAndProviderUserId(Provider.GOOGLE, "sub-1"))
                .willReturn(Optional.of(withdrawn));

        LoginResult result = authService.loginWithGoogle(CODE);

        then(userRepository).should(never()).save(any());
        assertThat(result.user().isDeleted()).isFalse();
        assertThat(result.user().getName()).isEqualTo("돌아온이");
        assertThat(result.user().getEmail()).isEqualTo("back@gmail.com");
        assertThat(result.user().getProfileImg()).isEqualTo("http://img/new");
        then(jwtProvider).should().createAccessToken(7L, Role.USER);
    }

    @Test
    @DisplayName("구글이 이름을 주지 않으면 이메일 앞부분을 이름으로 쓴다")
    void nameFallback_fromEmail() {
        GoogleUserInfo info = new GoogleUserInfo("sub-2", "hong@ssafy.com", null, null);
        given(googleOAuthClient.getUserInfo("google-access")).willReturn(info);
        given(userRepository.findByProviderAndProviderUserId(any(), any())).willReturn(Optional.empty());
        given(userRepository.save(any(User.class))).willAnswer(inv -> withId(inv.getArgument(0), 1L));

        LoginResult result = authService.loginWithGoogle(CODE);

        assertThat(result.user().getName()).isEqualTo("hong");
    }

    @Test
    @DisplayName("이름도 이메일도 없으면 기본 이름을 쓴다")
    void nameFallback_default() {
        GoogleUserInfo info = new GoogleUserInfo("sub-3", null, null, null);
        given(googleOAuthClient.getUserInfo("google-access")).willReturn(info);
        given(userRepository.findByProviderAndProviderUserId(any(), any())).willReturn(Optional.empty());
        given(userRepository.save(any(User.class))).willAnswer(inv -> withId(inv.getArgument(0), 1L));

        LoginResult result = authService.loginWithGoogle(CODE);

        assertThat(result.user().getName()).isEqualTo("사용자");
    }

    @Test
    @DisplayName("구글 토큰 교환이 실패하면 예외가 전파되고 사용자 조회는 일어나지 않는다")
    void googleFails_propagates() {
        reset(googleOAuthClient);
        given(googleOAuthClient.getAccessToken(CODE))
                .willThrow(HttpClientErrorException.create(HttpStatus.BAD_REQUEST, "invalid_grant",
                        HttpHeaders.EMPTY, null, null));

        assertThatThrownBy(() -> authService.loginWithGoogle(CODE))
                .isInstanceOf(HttpClientErrorException.class);
        then(userRepository).shouldHaveNoInteractions();
    }

    /** JPA 가 채워줄 id 를 테스트에서 흉내낸다 */
    private static User withId(User user, Long id) {
        ReflectionTestUtils.setField(user, "id", id);
        return user;
    }
}
