package com.ssafy._dollars.domain.account.controller;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.MediaType;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import java.nio.charset.StandardCharsets;
import java.util.Date;
import java.util.stream.Stream;

import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;

import com.ssafy._dollars.domain.account.service.AccountConnectionCommand;
import com.ssafy._dollars.domain.account.service.AccountConnectionResult;
import com.ssafy._dollars.domain.account.service.AccountConnectionService;
import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
import com.ssafy._dollars.domain.account.service.AccountDisconnectResult;
import com.ssafy._dollars.domain.account.service.AccountDisconnectService;
import com.ssafy._dollars.domain.account.service.AccountQueryService;
import com.ssafy._dollars.domain.account.service.ConnectedAccountInfo;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheCleanupExecutionResult;
import com.ssafy._dollars.domain.user.entity.Role;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

@SpringBootTest
@ActiveProfiles("test")
@AutoConfigureMockMvc
class AccountControllerSecurityTest {

    private static final String VALID_BODY = """
            {
              "ibId": 1,
              "tradingEnvironment": "real",
              "accountNumber": "12345678-01",
              "appKey": "APP",
              "secretKey": "SECRET"
            }
            """;

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private JwtProvider jwtProvider;

    @Value("${jwt.secret}")
    private String jwtSecret;

    @MockitoBean
    private AccountConnectionService accountConnectionService;

    @MockitoBean
    private AccountDisconnectService accountDisconnectService;

    @MockitoBean
    private AccountQueryService accountQueryService;

    @Test
    void missingJwtCannotDisconnectAccount() throws Exception {
        mockMvc.perform(delete("/api/v1/accounts"))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(accountDisconnectService);
    }

    @Test
    void invalidJwtCannotDisconnectAccount() throws Exception {
        mockMvc.perform(delete("/api/v1/accounts")
                        .header("Authorization", "Bearer invalid-token"))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(accountDisconnectService);
    }

    @Test
    void expiredAccessTokenCannotDisconnectAccount() throws Exception {
        mockMvc.perform(delete("/api/v1/accounts")
                        .header("Authorization", "Bearer " + expiredAccessToken()))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(accountDisconnectService);
    }

    @Test
    void refreshTokenCannotDisconnectAccount() throws Exception {
        mockMvc.perform(delete("/api/v1/accounts")
                        .header("Authorization", "Bearer " + jwtProvider.createRefreshToken(42L)))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(accountDisconnectService);
    }

    @Test
    void validAccessTokenForwardsPrincipalAndReturns204WithoutBody() throws Exception {
        given(accountDisconnectService.disconnect(42L))
                .willReturn(AccountDisconnectResult.alreadyDisconnected());

        mockMvc.perform(delete("/api/v1/accounts")
                        .header("Authorization", "Bearer " + jwtProvider.createAccessToken(42L, Role.USER)))
                .andExpect(status().isNoContent())
                .andExpect(result -> org.assertj.core.api.Assertions.assertThat(
                        result.getResponse().getContentAsString()).isEmpty());

        verify(accountDisconnectService).disconnect(42L);
    }

    @Test
    void redisCleanupDegradedResultStillReturns204() throws Exception {
        given(accountDisconnectService.disconnect(42L))
                .willReturn(AccountDisconnectResult.disconnected(
                        RedisTokenCacheCleanupExecutionResult.RETRY_EXHAUSTED));

        mockMvc.perform(delete("/api/v1/accounts")
                        .header("Authorization", "Bearer " + jwtProvider.createAccessToken(42L, Role.USER)))
                .andExpect(status().isNoContent())
                .andExpect(result -> org.assertj.core.api.Assertions.assertThat(
                        result.getResponse().getContentAsString()).isEmpty());
    }

    @Test
    void accountOperationInProgressUses409() throws Exception {
        given(accountDisconnectService.disconnect(42L))
                .willThrow(new BusinessException(ErrorCode.ACCOUNT_OPERATION_IN_PROGRESS));

        mockMvc.perform(delete("/api/v1/accounts")
                        .header("Authorization", "Bearer " + jwtProvider.createAccessToken(42L, Role.USER)))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.error.code").value("ACCOUNT_OPERATION_IN_PROGRESS"));
    }

    @Test
    void coordinationUnavailableUses503() throws Exception {
        given(accountDisconnectService.disconnect(42L))
                .willThrow(new BusinessException(ErrorCode.SERVICE_UNAVAILABLE));

        mockMvc.perform(delete("/api/v1/accounts")
                        .header("Authorization", "Bearer " + jwtProvider.createAccessToken(42L, Role.USER)))
                .andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.error.code").value("SERVICE_UNAVAILABLE"));
    }

    @Test
    void unexpectedDisconnectFailureUsesExisting500Handler() throws Exception {
        given(accountDisconnectService.disconnect(42L)).willThrow(new IllegalStateException("unexpected"));

        mockMvc.perform(delete("/api/v1/accounts")
                        .header("Authorization", "Bearer " + jwtProvider.createAccessToken(42L, Role.USER)))
                .andExpect(status().isInternalServerError())
                .andExpect(jsonPath("$.error.code").value("INTERNAL_ERROR"));
    }

    @Test
    void missingJwtCannotQueryConnectedAccount() throws Exception {
        mockMvc.perform(get("/api/v1/accounts"))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(accountQueryService);
    }

    @Test
    void invalidJwtCannotQueryConnectedAccount() throws Exception {
        mockMvc.perform(get("/api/v1/accounts")
                        .header("Authorization", "Bearer invalid-token"))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(accountQueryService);
    }

    @Test
    void expiredAccessTokenCannotQueryConnectedAccount() throws Exception {
        mockMvc.perform(get("/api/v1/accounts")
                        .header("Authorization", "Bearer " + expiredAccessToken()))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(accountQueryService);
    }

    @Test
    void refreshTokenCannotQueryConnectedAccount() throws Exception {
        mockMvc.perform(get("/api/v1/accounts")
                        .header("Authorization", "Bearer " + jwtProvider.createRefreshToken(42L)))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(accountQueryService);
    }

    @Test
    void validAccessTokenForwardsPrincipalAndReturnsConnectedAccountMetadata() throws Exception {
        given(accountQueryService.getConnectedAccount(42L))
                .willReturn(new ConnectedAccountInfo(
                        100, 1, "한국투자증권", "KIS", "real", "****5678-01"
                ));

        mockMvc.perform(get("/api/v1/accounts")
                        .header("Authorization", "Bearer " + jwtProvider.createAccessToken(42L, Role.USER)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(true))
                .andExpect(jsonPath("$.data.accountId").value(100))
                .andExpect(jsonPath("$.data.ibId").value(1))
                .andExpect(jsonPath("$.data.ibName").value("한국투자증권"))
                .andExpect(jsonPath("$.data.ibCode").value("KIS"))
                .andExpect(jsonPath("$.data.tradingEnvironment").value("real"))
                .andExpect(jsonPath("$.data.maskedAccountNumber").value("****5678-01"))
                .andExpect(jsonPath("$.data.appKey").doesNotExist())
                .andExpect(jsonPath("$.data.secretKey").doesNotExist());

        verify(accountQueryService).getConnectedAccount(42L);
    }

    @Test
    void missingConnectedAccountUses404() throws Exception {
        given(accountQueryService.getConnectedAccount(42L))
                .willThrow(new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));

        mockMvc.perform(get("/api/v1/accounts")
                        .header("Authorization", "Bearer " + jwtProvider.createAccessToken(42L, Role.USER)))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.error.code").value("RESOURCE_NOT_FOUND"));
    }

    @Test
    void missingJwtReturns401WithoutCallingService() throws Exception {
        mockMvc.perform(post("/api/v1/accounts")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(VALID_BODY))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(accountConnectionService);
    }

    @Test
    void invalidJwtReturns401WithoutCallingService() throws Exception {
        mockMvc.perform(post("/api/v1/accounts")
                        .header("Authorization", "Bearer invalid-token")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(VALID_BODY))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(accountConnectionService);
    }

    @Test
    void expiredAccessTokenReturns401WithoutCallingService() throws Exception {
        mockMvc.perform(post("/api/v1/accounts")
                        .header("Authorization", "Bearer " + expiredAccessToken())
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(VALID_BODY))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(accountConnectionService);
    }

    @Test
    void refreshTokenCannotAuthenticateAccountConnection() throws Exception {
        String refreshToken = jwtProvider.createRefreshToken(42L);

        mockMvc.perform(post("/api/v1/accounts")
                        .header("Authorization", "Bearer " + refreshToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(VALID_BODY))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(accountConnectionService);
    }

    @Test
    void accessTokenSubjectBecomesCommandUserId() throws Exception {
        String accessToken = jwtProvider.createAccessToken(42L, Role.USER);
        given(accountConnectionService.connect(any(AccountConnectionCommand.class)))
                .willReturn(new AccountConnectionResult(10, 1, "real"));

        mockMvc.perform(post("/api/v1/accounts")
                .header("Authorization", "Bearer " + accessToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(VALID_BODY))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.data.appKey").doesNotExist())
                .andExpect(jsonPath("$.data.secretKey").doesNotExist())
                .andExpect(jsonPath("$.data.accountNumber").doesNotExist());

        org.mockito.ArgumentCaptor<AccountConnectionCommand> captor =
                org.mockito.ArgumentCaptor.forClass(AccountConnectionCommand.class);
        verify(accountConnectionService).connect(captor.capture());
        org.assertj.core.api.Assertions.assertThat(captor.getValue().userId()).isEqualTo(42L);
    }

    @Test
    void bodyUserIdCannotOverrideAuthenticatedPrincipal() throws Exception {
        String accessToken = jwtProvider.createAccessToken(42L, Role.USER);
        given(accountConnectionService.connect(any(AccountConnectionCommand.class)))
                .willReturn(new AccountConnectionResult(10, 1, "real"));

        mockMvc.perform(post("/api/v1/accounts")
                        .header("Authorization", "Bearer " + accessToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {
                                  "userId": 999,
                                  "ibId": 1,
                                  "tradingEnvironment": "real",
                                  "accountNumber": "12345678-01",
                                  "appKey": "APP",
                                  "secretKey": "SECRET"
                                }
                                """))
                .andExpect(status().isCreated());

        org.mockito.ArgumentCaptor<AccountConnectionCommand> captor =
                org.mockito.ArgumentCaptor.forClass(AccountConnectionCommand.class);
        verify(accountConnectionService).connect(captor.capture());
        org.assertj.core.api.Assertions.assertThat(captor.getValue().userId()).isEqualTo(42L);
    }

    @Test
    void invalidBodyReturns400WithoutCallingService() throws Exception {
        String accessToken = jwtProvider.createAccessToken(42L, Role.USER);

        mockMvc.perform(post("/api/v1/accounts")
                        .header("Authorization", "Bearer " + accessToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {
                                  "ibId": 0,
                                  "tradingEnvironment": "prod",
                                  "accountNumber": "1234567801",
                                  "appKey": "VERY_SECRET_APP_KEY",
                                  "secretKey": "VERY_SECRET_SECRET"
                                }
                                """))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value(ErrorCode.INVALID_INPUT.name()))
                .andExpect(result -> {
                    String body = result.getResponse().getContentAsString();
                    org.assertj.core.api.Assertions.assertThat(body)
                            .doesNotContain("VERY_SECRET_APP_KEY", "VERY_SECRET_SECRET", "1234567801");
                });

        verifyNoInteractions(accountConnectionService);
    }

    @ParameterizedTest
    @MethodSource("businessErrorMappings")
    void businessErrorsUseExistingErrorCodeStatus(ErrorCode errorCode, int expectedStatus) throws Exception {
        String accessToken = jwtProvider.createAccessToken(42L, Role.USER);
        given(accountConnectionService.connect(any(AccountConnectionCommand.class)))
                .willThrow(new BusinessException(errorCode));

        mockMvc.perform(post("/api/v1/accounts")
                        .header("Authorization", "Bearer " + accessToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(VALID_BODY))
                .andExpect(status().is(expectedStatus))
                .andExpect(jsonPath("$.error.code").value(errorCode.name()));
    }

    private static Stream<Arguments> businessErrorMappings() {
        return Stream.of(
                Arguments.of(ErrorCode.ACCOUNT_ALREADY_CONNECTED, 409),
                Arguments.of(ErrorCode.ACCOUNT_CONNECTION_IN_PROGRESS, 409),
                Arguments.of(ErrorCode.INVALID_IB_CREDENTIALS, 400),
                Arguments.of(ErrorCode.INVALID_IB_ACCOUNT, 400),
                Arguments.of(ErrorCode.UNSUPPORTED_IB, 400),
                Arguments.of(ErrorCode.IB_RATE_LIMITED, 429),
                Arguments.of(ErrorCode.IB_UNAVAILABLE, 502),
                Arguments.of(ErrorCode.SERVICE_UNAVAILABLE, 503)
        );
    }

    private String expiredAccessToken() {
        byte[] secret = jwtSecret.getBytes(StandardCharsets.UTF_8);
        Date issuedAt = new Date(System.currentTimeMillis() - 120_000);
        Date expiration = new Date(System.currentTimeMillis() - 60_000);
        return Jwts.builder()
                .subject("42")
                .id("expired-test-token")
                .claim("role", "USER")
                .claim("type", "access")
                .issuedAt(issuedAt)
                .expiration(expiration)
                .signWith(Keys.hmacShaKeyFor(secret))
                .compact();
    }
}
