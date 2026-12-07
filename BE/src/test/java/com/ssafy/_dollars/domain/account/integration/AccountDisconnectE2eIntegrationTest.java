package com.ssafy._dollars.domain.account.integration;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.verify;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.time.Duration;
import java.util.HashSet;
import java.util.Set;
import java.util.UUID;
import java.util.function.Supplier;

import javax.sql.DataSource;

import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheCleanupExecutionResult;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheExecutionResult;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheResilienceExecutor;
import com.ssafy._dollars.domain.account.service.AccountDisconnectResult;
import com.ssafy._dollars.domain.account.service.AccountDisconnectService;
import com.ssafy._dollars.domain.account.service.KisTokenRefreshService;
import com.ssafy._dollars.domain.account.token.KisTokenCacheReadResult;
import com.ssafy._dollars.domain.account.token.KisTokenCacheWriteResult;
import com.ssafy._dollars.domain.account.token.KisTokenStore;
import com.ssafy._dollars.domain.investment_bank.entity.IbCode;
import com.ssafy._dollars.domain.investment_bank.entity.Ibs;
import com.ssafy._dollars.domain.investment_bank.repository.IbsRepository;
import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
import com.ssafy._dollars.domain.user.entity.Provider;
import com.ssafy._dollars.domain.user.entity.Role;
import com.ssafy._dollars.domain.user.entity.User;
import com.ssafy._dollars.domain.user.repository.UserRepository;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("postgres-smoke")
@Tag("integration")
@EnabledIfEnvironmentVariable(named = "RUN_ACCOUNT_CONNECTION_E2E", matches = "true")
class AccountDisconnectE2eIntegrationTest {

    private static final KisStubServer KIS_STUB = KisStubServer.start();
    private static final String ENVIRONMENT = "real";
    private static final String APP_KEY = "E2E_DISCONNECT_APP_KEY";
    private static final String SECRET_KEY = "E2E_DISCONNECT_SECRET_KEY";
    private static final String ACCOUNT_NUMBER = "00987654";
    private static final String PRODUCT_CODE = "01";
    private static final String PUBLIC_ACCOUNT_NUMBER = ACCOUNT_NUMBER + '-' + PRODUCT_CODE;
    private static final String OLD_TOKEN = "OLD_ORPHAN_TOKEN";

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private JwtProvider jwtProvider;

    @Autowired
    private UserRepository userRepository;

    @Autowired
    private IbsRepository ibsRepository;

    @Autowired
    private AccountRepository accountRepository;

    @Autowired
    private AccountDisconnectService accountDisconnectService;

    @Autowired
    private KisTokenRefreshService tokenRefreshService;

    @Autowired
    private KisTokenStore tokenStore;

    @Autowired
    private StringRedisTemplate redisTemplate;

    @Autowired
    private DataSource dataSource;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @MockitoBean
    private RedisTokenCacheResilienceExecutor redisResilience;

    private Long userId;
    private Integer kisId;
    private boolean insertedKisFixture;
    private final Set<String> redisKeys = new HashSet<>();

    @DynamicPropertySource
    static void kisStubProperties(DynamicPropertyRegistry registry) {
        registry.add("ib.kis.base-url", KIS_STUB::baseUrl);
    }

    @BeforeEach
    void setUp() {
        KIS_STUB.reset();
        configureRedisResilienceDelegates();
        User user = userRepository.saveAndFlush(User.builder()
                .provider(Provider.GOOGLE)
                .providerUserId("disconnect-e2e-" + UUID.randomUUID())
                .email("disconnect-e2e-" + UUID.randomUUID() + "@example.test")
                .name("Disconnect E2E User")
                .role(Role.USER)
                .build());
        userId = user.getId();
        kisId = findOrCreateKisId();
        redisKeys.clear();
    }

    @AfterEach
    void tearDown() {
        for (String key : redisKeys) {
            redisTemplate.delete(key);
        }
        if (userId != null) {
            accountRepository.findByUserId(userId).ifPresent(account -> {
                redisTemplate.delete(redisKey(account.getAccountId()));
                accountRepository.delete(account);
                accountRepository.flush();
            });
            userRepository.findById(userId).ifPresent(user -> {
                userRepository.delete(user);
                userRepository.flush();
            });
        }
        if (insertedKisFixture && kisId != null) {
            jdbcTemplate.update("DELETE FROM ibs WHERE ib_id = ?", kisId);
        }
        redisKeys.clear();
        userId = null;
        kisId = null;
        insertedKisFixture = false;
    }

    @AfterAll
    static void closeStub() {
        KIS_STUB.close();
    }

    @Test
    void disconnectRemovesAccountAndAccountScopedTokenWithoutKisCall() throws Exception {
        Account account = connectAccount();
        int tokenCalls = KIS_STUB.tokenRequestCount();
        int balanceCalls = KIS_STUB.balanceRequestCount();

        AccountDisconnectResult result = accountDisconnectService.disconnect(userId);

        assertThat(result.status()).isEqualTo(AccountDisconnectResult.Status.DISCONNECTED);
        assertThat(accountRepository.findByUserId(userId)).isEmpty();
        assertThat(redisTemplate.hasKey(redisKey(account.getAccountId()))).isFalse();
        assertThat(KIS_STUB.tokenRequestCount()).isEqualTo(tokenCalls);
        assertThat(KIS_STUB.balanceRequestCount()).isEqualTo(balanceCalls);
        mockMvc.perform(get("/api/v1/accounts")
                        .header("Authorization", "Bearer " + accessToken()))
                .andExpect(status().isNotFound())
                .andExpect(response -> assertThat(response.getResponse().getContentAsString())
                        .contains("RESOURCE_NOT_FOUND"));
        assertLockReleased();
    }

    @Test
    void httpDeleteRemovesAccountAndAccountScopedTokenWithoutKisCall() throws Exception {
        Account account = connectAccount();
        int tokenCalls = KIS_STUB.tokenRequestCount();
        int balanceCalls = KIS_STUB.balanceRequestCount();

        mockMvc.perform(delete("/api/v1/accounts")
                        .header("Authorization", "Bearer " + accessToken()))
                .andExpect(status().isNoContent())
                .andExpect(result -> assertThat(result.getResponse().getContentAsString()).isEmpty());

        assertThat(accountRepository.findByUserId(userId)).isEmpty();
        assertThat(redisTemplate.hasKey(redisKey(account.getAccountId()))).isFalse();
        assertThat(KIS_STUB.tokenRequestCount()).isEqualTo(tokenCalls);
        assertThat(KIS_STUB.balanceRequestCount()).isEqualTo(balanceCalls);
        assertLockReleased();
    }

    @Test
    void httpDeleteIsIdempotentAndReturns204WhenAccountAlreadyAbsent() throws Exception {
        Account account = connectAccount();
        int tokenCalls = KIS_STUB.tokenRequestCount();
        int balanceCalls = KIS_STUB.balanceRequestCount();

        mockMvc.perform(delete("/api/v1/accounts")
                        .header("Authorization", "Bearer " + accessToken()))
                .andExpect(status().isNoContent())
                .andExpect(result -> assertThat(result.getResponse().getContentAsString()).isEmpty());
        mockMvc.perform(delete("/api/v1/accounts")
                        .header("Authorization", "Bearer " + accessToken()))
                .andExpect(status().isNoContent())
                .andExpect(result -> assertThat(result.getResponse().getContentAsString()).isEmpty());

        assertThat(accountRepository.findByUserId(userId)).isEmpty();
        assertThat(redisTemplate.hasKey(redisKey(account.getAccountId()))).isFalse();
        assertThat(KIS_STUB.tokenRequestCount()).isEqualTo(tokenCalls);
        assertThat(KIS_STUB.balanceRequestCount()).isEqualTo(balanceCalls);
        assertLockReleased();
    }

    @Test
    void httpDeleteKeeps204WhenRedisCleanupFailsAfterDatabaseCommit() throws Exception {
        Account account = connectAccount();
        String oldKey = redisKey(account.getAccountId());
        redisTemplate.opsForValue().set(oldKey, OLD_TOKEN, Duration.ofHours(1));
        forceRedisDeleteFailure();

        mockMvc.perform(delete("/api/v1/accounts")
                        .header("Authorization", "Bearer " + accessToken()))
                .andExpect(status().isNoContent())
                .andExpect(result -> assertThat(result.getResponse().getContentAsString()).isEmpty());

        assertThat(accountRepository.findByUserId(userId)).isEmpty();
        assertThat(redisTemplate.opsForValue().get(oldKey)).isEqualTo(OLD_TOKEN);
        assertLockReleased();
    }

    @Test
    void httpDeleteWithoutJwtReturns401AndDoesNotDeleteAccount() throws Exception {
        Account account = connectAccount();

        mockMvc.perform(delete("/api/v1/accounts"))
                .andExpect(status().isUnauthorized());

        assertThat(accountRepository.findByUserId(userId))
                .get()
                .extracting(Account::getAccountId)
                .isEqualTo(account.getAccountId());
        assertThat(redisTemplate.hasKey(redisKey(account.getAccountId()))).isTrue();
    }

    @Test
    void disconnectIsIdempotentWhenAccountIsAlreadyAbsent() throws Exception {
        Account account = connectAccount();
        accountDisconnectService.disconnect(userId);
        int tokenCalls = KIS_STUB.tokenRequestCount();
        int balanceCalls = KIS_STUB.balanceRequestCount();

        AccountDisconnectResult second = accountDisconnectService.disconnect(userId);

        assertThat(second.status()).isEqualTo(AccountDisconnectResult.Status.ALREADY_DISCONNECTED);
        assertThat(accountRepository.findByUserId(userId)).isEmpty();
        assertThat(redisTemplate.hasKey(redisKey(account.getAccountId()))).isFalse();
        assertThat(KIS_STUB.tokenRequestCount()).isEqualTo(tokenCalls);
        assertThat(KIS_STUB.balanceRequestCount()).isEqualTo(balanceCalls);
        assertLockReleased();
    }

    @Test
    void reconnectAfterDisconnectUsesNewAccountGeneration() throws Exception {
        Account oldAccount = connectAccount();
        accountDisconnectService.disconnect(userId);

        Account newAccount = connectAccount();

        assertThat(newAccount.getAccountId()).isNotEqualTo(oldAccount.getAccountId());
        assertThat(redisTemplate.hasKey(redisKey(oldAccount.getAccountId()))).isFalse();
        assertThat(redisTemplate.opsForValue().get(redisKey(newAccount.getAccountId())))
                .isEqualTo(KIS_STUB.accessToken());
        assertThat(KIS_STUB.tokenRequestCount()).isEqualTo(2);
        assertThat(KIS_STUB.balanceRequestCount()).isEqualTo(2);
    }

    @Test
    void refreshAfterDisconnectCannotReturnStaleTokenWhenOldKeyRemains() throws Exception {
        Account oldAccount = connectAccount();
        String oldKey = redisKey(oldAccount.getAccountId());
        redisTemplate.opsForValue().set(oldKey, OLD_TOKEN, Duration.ofHours(1));
        forceRedisDeleteFailure();

        accountDisconnectService.disconnect(userId);

        assertThat(accountRepository.findByUserId(userId)).isEmpty();
        assertThat(redisTemplate.opsForValue().get(oldKey)).isEqualTo(OLD_TOKEN);
        assertThatThrownBy(() -> tokenRefreshService.refresh(userId))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.RESOURCE_NOT_FOUND));
        verify(redisResilience, never()).executeRead(any());
    }

    @Test
    void failedRedisCleanupKeepsDisconnectCommittedAndReconnectIsIsolated() throws Exception {
        Account oldAccount = connectAccount();
        String oldKey = redisKey(oldAccount.getAccountId());
        redisTemplate.opsForValue().set(oldKey, OLD_TOKEN, Duration.ofHours(1));
        forceRedisDeleteFailure();

        AccountDisconnectResult disconnected = accountDisconnectService.disconnect(userId);

        assertThat(disconnected.status()).isEqualTo(AccountDisconnectResult.Status.DISCONNECTED);
        assertThat(disconnected.tokenCacheCleanup())
                .isEqualTo(RedisTokenCacheCleanupExecutionResult.RETRY_EXHAUSTED);
        assertThat(accountRepository.findByUserId(userId)).isEmpty();
        assertThat(redisTemplate.opsForValue().get(oldKey)).isEqualTo(OLD_TOKEN);
        assertLockReleased();

        Account newAccount = connectAccount();
        String newKey = redisKey(newAccount.getAccountId());
        assertThat(newAccount.getAccountId()).isNotEqualTo(oldAccount.getAccountId());
        assertThat(redisTemplate.opsForValue().get(oldKey)).isEqualTo(OLD_TOKEN);
        assertThat(redisTemplate.opsForValue().get(newKey)).isEqualTo(KIS_STUB.accessToken());
        assertThat(tokenRefreshService.refresh(userId)).isEqualTo(KIS_STUB.accessToken());
    }

    @Test
    void connectCannotEnterWhilePostCommitDisconnectWindowStillOwnsUserLock() throws Exception {
        Account oldAccount = connectAccount();
        String oldKey = redisKey(oldAccount.getAccountId());

        accountRepository.delete(oldAccount);
        accountRepository.flush();
        assertThat(accountRepository.findByUserId(userId)).isEmpty();

        int tokenCalls = KIS_STUB.tokenRequestCount();
        int balanceCalls = KIS_STUB.balanceRequestCount();
        try (Connection lockConnection = dataSource.getConnection()) {
            lockUser(lockConnection);

            mockMvc.perform(post("/api/v1/accounts")
                            .header("Authorization", "Bearer " + jwtProvider.createAccessToken(userId, Role.USER))
                            .contentType(MediaType.APPLICATION_JSON)
                            .content(requestBody()))
                    .andExpect(status().isConflict())
                    .andExpect(result -> assertThat(result.getResponse().getContentAsString())
                            .contains("ACCOUNT_CONNECTION_IN_PROGRESS"));

            assertThat(KIS_STUB.tokenRequestCount()).isEqualTo(tokenCalls);
            assertThat(KIS_STUB.balanceRequestCount()).isEqualTo(balanceCalls);
            assertThat(accountRepository.findByUserId(userId)).isEmpty();
            unlockUser(lockConnection);
        }

        redisKeys.add(oldKey);
        assertLockReleased();
    }

    private void configureRedisResilienceDelegates() {
        lenient().when(redisResilience.execute(any())).thenAnswer(invocation -> {
            KisTokenCacheWriteResult result = (KisTokenCacheWriteResult) supplier(invocation, 0).get();
            return result == KisTokenCacheWriteResult.STORED
                    ? RedisTokenCacheExecutionResult.STORED
                    : RedisTokenCacheExecutionResult.SKIPPED_EXPIRED;
        });
        lenient().when(redisResilience.executeRead(any())).thenAnswer(invocation -> {
            String value = (String) supplier(invocation, 0).get();
            return value == null || value.isBlank()
                    ? KisTokenCacheReadResult.miss()
                    : KisTokenCacheReadResult.hit(value);
        });
        lenient().when(redisResilience.executeDelete(any())).thenAnswer(invocation -> {
            boolean deleted = (Boolean) supplier(invocation, 0).get();
            return deleted
                    ? RedisTokenCacheCleanupExecutionResult.DELETED
                    : RedisTokenCacheCleanupExecutionResult.ALREADY_ABSENT;
        });
    }

    private void forceRedisDeleteFailure() {
        doReturn(RedisTokenCacheCleanupExecutionResult.RETRY_EXHAUSTED)
                .when(redisResilience).executeDelete(any());
    }

    private Account connectAccount() throws Exception {
        mockMvc.perform(post("/api/v1/accounts")
                        .header("Authorization", "Bearer " + jwtProvider.createAccessToken(userId, Role.USER))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(requestBody()))
                .andExpect(status().isCreated());
        Account account = accountRepository.findByUserId(userId).orElseThrow();
        redisKeys.add(redisKey(account.getAccountId()));
        return account;
    }

    private String accessToken() {
        return jwtProvider.createAccessToken(userId, Role.USER);
    }

    private String requestBody() {
        return """
                {
                  "ibId": %d,
                  "tradingEnvironment": "real",
                  "accountNumber": "%s",
                  "appKey": "%s",
                  "secretKey": "%s"
                }
                """.formatted(kisId, PUBLIC_ACCOUNT_NUMBER, APP_KEY, SECRET_KEY);
    }

    private Integer findOrCreateKisId() {
        return ibsRepository.findAll().stream()
                .filter(ibs -> ibs.getCode() == IbCode.KIS)
                .map(Ibs::getId)
                .findFirst()
                .orElseGet(() -> {
                    jdbcTemplate.update("INSERT INTO ibs (ib_name, ib_code) VALUES (?, ?)", "KIS", "KIS");
                    insertedKisFixture = true;
                    return ibsRepository.findAll().stream()
                            .filter(ibs -> ibs.getCode() == IbCode.KIS)
                            .map(Ibs::getId)
                            .findFirst()
                            .orElseThrow();
                });
    }

    private String redisKey(Integer accountId) {
        return "kis:token:real:" + userId + ':' + accountId;
    }

    private void assertLockReleased() throws Exception {
        try (Connection connection = dataSource.getConnection();
                PreparedStatement lock = connection.prepareStatement("SELECT pg_try_advisory_lock(?)")) {
            lockUser(lock);
            unlockUser(connection);
        }
    }

    private void lockUser(Connection connection) throws Exception {
        try (PreparedStatement lock = connection.prepareStatement("SELECT pg_try_advisory_lock(?)")) {
            lockUser(lock);
        }
    }

    private void lockUser(PreparedStatement lock) throws Exception {
        lock.setLong(1, userId);
        try (ResultSet result = lock.executeQuery()) {
            assertThat(result.next()).isTrue();
            assertThat(result.getBoolean(1)).isTrue();
        }
    }

    private void unlockUser(Connection connection) throws Exception {
        try (PreparedStatement unlock = connection.prepareStatement("SELECT pg_advisory_unlock(?)")) {
            unlock.setLong(1, userId);
            try (ResultSet result = unlock.executeQuery()) {
                assertThat(result.next()).isTrue();
                assertThat(result.getBoolean(1)).isTrue();
            }
        }
    }

    @SuppressWarnings("unchecked")
    private static <T> Supplier<T> supplier(
            org.mockito.invocation.InvocationOnMock invocation,
            int argumentIndex
    ) {
        return invocation.getArgument(argumentIndex, Supplier.class);
    }
}
