package com.ssafy._dollars.domain.auth.service;

import com.ssafy._dollars.domain.auth.client.GoogleOAuthClient;
import com.ssafy._dollars.domain.auth.dto.response.GoogleTokenResponse;
import com.ssafy._dollars.domain.auth.dto.response.GoogleUserInfo;
import com.ssafy._dollars.domain.auth.dto.response.LoginResult;
import com.ssafy._dollars.domain.auth.entity.RefreshToken;
import com.ssafy._dollars.domain.auth.repository.RefreshTokenRepository;
import com.ssafy._dollars.domain.user.repository.UserRepository;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import jakarta.servlet.http.Cookie;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.mockito.BDDMockito.given;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest
@ActiveProfiles("test")
@AutoConfigureMockMvc
class AuthServiceIntegrationTest {

    @Autowired
    private AuthService authService;

    @Autowired
    private RefreshTokenRepository refreshTokenRepository;

    @Autowired
    private UserRepository userRepository;

    @Autowired
    private MockMvc mockMvc;

    @MockitoBean
    private GoogleOAuthClient googleOAuthClient;

    @AfterEach
    void cleanUp() {
        refreshTokenRepository.deleteAll();
        userRepository.deleteAll();
    }

    @Test
    void loginStoresRefreshTokenAndLogoutRevokesIt() {
        given(googleOAuthClient.getAccessToken("google-authorization-code"))
                .willReturn(new GoogleTokenResponse("google-access-token", 3600, null, "openid", "Bearer"));
        given(googleOAuthClient.getUserInfo("google-access-token"))
                .willReturn(new GoogleUserInfo("google-user-id", "user@example.com", "테스트 사용자", null));

        LoginResult login = authService.loginWithGoogle("google-authorization-code");

        assertThat(login.accessToken()).isNotBlank();
        assertThat(login.refreshToken()).isNotBlank();
        assertThat(login.accountConnected()).isFalse();
        assertThat(userRepository.count()).isEqualTo(1);
        assertThat(refreshTokenRepository.count()).isEqualTo(1);

        authService.logout(login.refreshToken());

        RefreshToken storedToken = refreshTokenRepository.findAll().get(0);
        assertThat(storedToken.isRevoked()).isTrue();
    }

    @Test
    void loginAndLogoutEndpointsIssueAndDeleteRefreshCookie() throws Exception {
        given(googleOAuthClient.getAccessToken("google-authorization-code"))
                .willReturn(new GoogleTokenResponse("google-access-token", 3600, null, "openid", "Bearer"));
        given(googleOAuthClient.getUserInfo("google-access-token"))
                .willReturn(new GoogleUserInfo("google-user-id", "user@example.com", "테스트 사용자", null));

        String refreshToken = mockMvc.perform(post("/api/v1/auth/google")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"code\":\"google-authorization-code\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.user.isAccountConnected").value(false))
                .andReturn()
                .getResponse()
                .getCookie("refreshToken")
                .getValue();

        mockMvc.perform(post("/api/v1/auth/logout")
                        .cookie(new Cookie("refreshToken", refreshToken)))
                .andExpect(status().isNoContent())
                .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.header()
                        .string(HttpHeaders.SET_COOKIE, containsString("Max-Age=0")));

        RefreshToken storedToken = refreshTokenRepository.findAll().get(0);
        assertThat(storedToken.isRevoked()).isTrue();
    }
}
