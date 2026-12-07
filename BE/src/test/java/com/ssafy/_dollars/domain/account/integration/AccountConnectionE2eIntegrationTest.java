package com.ssafy._dollars.domain.account.integration;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import javax.sql.DataSource;

import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.ResultActions;

import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
import com.ssafy._dollars.domain.investment_bank.entity.IbCode;
import com.ssafy._dollars.domain.investment_bank.entity.Ibs;
import com.ssafy._dollars.domain.investment_bank.repository.IbsRepository;
import com.ssafy._dollars.domain.user.entity.Provider;
import com.ssafy._dollars.domain.user.entity.Role;
import com.ssafy._dollars.domain.user.entity.User;
import com.ssafy._dollars.domain.user.repository.UserRepository;

@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("postgres-smoke")
@Tag("integration")
@EnabledIfEnvironmentVariable(named = "RUN_ACCOUNT_CONNECTION_E2E", matches = "true")
class AccountConnectionE2eIntegrationTest {

    private static final KisStubServer KIS_STUB = KisStubServer.start();
    private static final String ENVIRONMENT = "real";
    private static final String APP_KEY = "E2E_APP_KEY";
    private static final String SECRET_KEY = "E2E_SECRET_KEY";
    private static final String ACCOUNT_NUMBER = "00123456";
    private static final String PRODUCT_CODE = "01";
    private static final String PUBLIC_ACCOUNT_NUMBER = ACCOUNT_NUMBER + '-' + PRODUCT_CODE;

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
    private StringRedisTemplate redisTemplate;

    @Autowired
    private CredentialEncryptionKeyRegistry keyRegistry;

    @Autowired
    private KisCredentialCrypto crypto;

    @Autowired
    private DataSource dataSource;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    private Long userId;
    private Integer kisId;
    private boolean insertedKisFixture;

    @DynamicPropertySource
    static void kisStubProperties(DynamicPropertyRegistry registry) {
        registry.add("ib.kis.base-url", KIS_STUB::baseUrl);
    }

    @BeforeEach
    void setUp() {
        KIS_STUB.reset();
        User user = userRepository.saveAndFlush(User.builder()
                .provider(Provider.GOOGLE)
                .providerUserId("e2e-" + UUID.randomUUID())
                .email("e2e-" + UUID.randomUUID() + "@example.test")
                .name("E2E User")
                .role(Role.USER)
                .build());
        userId = user.getId();
        kisId = findOrCreateKisId();
    }

    @AfterEach
    void tearDown() {
        KIS_STUB.releaseToken();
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
        userId = null;
        kisId = null;
        insertedKisFixture = false;
    }

    @AfterAll
    static void closeStub() {
        KIS_STUB.close();
    }

    @Test
    void happyPathUsesRealBeansAndPersistsEncryptedAccountAndToken() throws Exception {
        MvcResult result = performConnect(accessToken(), requestBody()).andExpect(status().isCreated())
                .andExpect(jsonPath("$.success").value(true))
                .andExpect(jsonPath("$.data.accountId").isNumber())
                .andExpect(jsonPath("$.data.ibId").value(kisId))
                .andExpect(jsonPath("$.data.tradingEnvironment").value(ENVIRONMENT))
                .andReturn();

        assertThat(result.getResponse().getContentAsString())
                .doesNotContain(APP_KEY, SECRET_KEY, PUBLIC_ACCOUNT_NUMBER, KIS_STUB.accessToken());
        assertThat(KIS_STUB.tokenRequestCount()).isEqualTo(1);
        assertThat(KIS_STUB.balanceRequestCount()).isEqualTo(1);

        KisStubServer.RequestSnapshot tokenRequest = KIS_STUB.lastTokenRequest();
        assertThat(tokenRequest.method()).isEqualTo("POST");
        assertThat(tokenRequest.path()).isEqualTo("/oauth2/tokenP");
        assertThat(tokenRequest.body()).contains("\"appkey\":\"" + APP_KEY + "\"");
        assertThat(tokenRequest.body()).contains("\"appsecret\":\"" + SECRET_KEY + "\"");

        KisStubServer.RequestSnapshot balanceRequest = KIS_STUB.lastBalanceRequest();
        assertThat(balanceRequest.method()).isEqualTo("GET");
        assertThat(balanceRequest.query()).contains("CANO=00123456", "ACNT_PRDT_CD=01");
        assertThat(balanceRequest.header("authorization")).isEqualTo("Bearer " + KIS_STUB.accessToken());
        assertThat(balanceRequest.header("appkey")).isEqualTo(APP_KEY);
        assertThat(balanceRequest.header("appsecret")).isEqualTo(SECRET_KEY);
        assertThat(balanceRequest.header("tr_id")).isEqualTo("TTTC8434R");
        assertThat(balanceRequest.header("custtype")).isEqualTo("P");

        Account account = accountRepository.findByUserId(userId).orElseThrow();
        assertThat(account.getIbId()).isEqualTo(kisId);
        assertThat(account.getTradingEnvironment()).isEqualTo(ENVIRONMENT);
        assertThat(account.getAccountProductCode()).isEqualTo(PRODUCT_CODE);
        assertThat(account.getEncryptionFormatVersion()).isEqualTo((short) 1);
        assertThat(account.getEncryptionKeyId()).isEqualTo(keyRegistry.currentKeyId());
        assertThat(account.getEncryptedAppKey()).isNotEqualTo(APP_KEY.getBytes(StandardCharsets.UTF_8));
        assertThat(account.getEncryptedSecretKey()).isNotEqualTo(SECRET_KEY.getBytes(StandardCharsets.UTF_8));
        assertThat(account.getEncryptedAccountNumber()).hasSize(ACCOUNT_NUMBER.length() + 12 + 16);
        assertThat(account.getEncryptedAccountNumber())
                .isNotEqualTo(ACCOUNT_NUMBER.getBytes(StandardCharsets.UTF_8));
        assertDecrypted(account);

        String redisKey = redisKey(account.getAccountId());
        assertThat(redisTemplate.opsForValue().get(redisKey)).isEqualTo(KIS_STUB.accessToken());
        assertThat(redisTemplate.getExpire(redisKey, TimeUnit.SECONDS))
                .isBetween(Duration.ofMinutes(54).toSeconds(), Duration.ofMinutes(56).toSeconds());
        assertLockReleased();
    }

    @Test
    void getConnectedAccountReturnsMaskedMetadataWithoutKisOrRedisDependency() throws Exception {
        performConnect(accessToken(), requestBody()).andExpect(status().isCreated());
        Account account = accountRepository.findByUserId(userId).orElseThrow();
        Ibs ibs = ibsRepository.findById(kisId).orElseThrow();
        String key = redisKey(account.getAccountId());
        String tokenBefore = redisTemplate.opsForValue().get(key);
        Long ttlBefore = redisTemplate.getExpire(key, TimeUnit.SECONDS);
        int tokenCalls = KIS_STUB.tokenRequestCount();
        int balanceCalls = KIS_STUB.balanceRequestCount();

        MvcResult result = mockMvc.perform(get("/api/v1/accounts")
                        .header("Authorization", "Bearer " + accessToken()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(true))
                .andExpect(jsonPath("$.data.accountId").value(account.getAccountId()))
                .andExpect(jsonPath("$.data.ibId").value(kisId))
                .andExpect(jsonPath("$.data.ibName").value(ibs.getName()))
                .andExpect(jsonPath("$.data.ibCode").value("KIS"))
                .andExpect(jsonPath("$.data.tradingEnvironment").value(ENVIRONMENT))
                .andExpect(jsonPath("$.data.maskedAccountNumber").value("****3456-01"))
                .andExpect(jsonPath("$.data.appKey").doesNotExist())
                .andExpect(jsonPath("$.data.secretKey").doesNotExist())
                .andReturn();

        assertThat(result.getResponse().getContentAsString())
                .doesNotContain(APP_KEY, SECRET_KEY, ACCOUNT_NUMBER, KIS_STUB.accessToken());
        assertThat(KIS_STUB.tokenRequestCount()).isEqualTo(tokenCalls);
        assertThat(KIS_STUB.balanceRequestCount()).isEqualTo(balanceCalls);
        assertThat(redisTemplate.opsForValue().get(key)).isEqualTo(tokenBefore);
        assertThat(redisTemplate.getExpire(key, TimeUnit.SECONDS)).isLessThanOrEqualTo(ttlBefore);
    }

    @Test
    void getConnectedAccountReturns404WhenUserHasNoAccount() throws Exception {
        mockMvc.perform(get("/api/v1/accounts")
                        .header("Authorization", "Bearer " + accessToken()))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.error.code").value("RESOURCE_NOT_FOUND"));

        assertThat(KIS_STUB.tokenRequestCount()).isZero();
        assertThat(KIS_STUB.balanceRequestCount()).isZero();
    }

    @Test
    void invalidKisCredentialHasNoPersistenceOrBalanceSideEffect() throws Exception {
        KIS_STUB.rejectTokenRequests();

        MvcResult result = performConnect(accessToken(), requestBody()).andExpect(status().isBadRequest()).andReturn();

        assertThat(result.getResponse().getContentAsString()).contains("INVALID_IB_CREDENTIALS");
        assertThat(KIS_STUB.tokenRequestCount()).isEqualTo(1);
        assertThat(KIS_STUB.balanceRequestCount()).isZero();
        assertThat(accountRepository.findByUserId(userId)).isEmpty();
        assertThat(redisTemplate.keys("kis:token:real:" + userId + ":*")).isEmpty();
    }

    @Test
    void sequentialDuplicateDoesNotCallKisAgain() throws Exception {
        performConnect(accessToken(), requestBody()).andExpect(status().isCreated());
        performConnect(accessToken(), requestBody())
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.error.code").value("ACCOUNT_ALREADY_CONNECTED"));

        assertThat(KIS_STUB.tokenRequestCount()).isEqualTo(1);
        assertThat(KIS_STUB.balanceRequestCount()).isEqualTo(1);
        assertThat(accountRepository.findByUserId(userId)).isPresent();
        Account account = accountRepository.findByUserId(userId).orElseThrow();
        assertThat(redisTemplate.opsForValue().get(redisKey(account.getAccountId())))
                .isEqualTo(KIS_STUB.accessToken());
    }

    @Test
    void concurrentSameUserConnectionHasOneWinnerAndOneInProgressResponse() throws Exception {
        KIS_STUB.blockTokenRequests();
        ExecutorService executor = Executors.newSingleThreadExecutor();
        try {
            Future<MvcResult> winner = executor.submit(() -> performConnect(accessToken(), requestBody()).andReturn());
            assertThat(KIS_STUB.awaitTokenEntered(5, TimeUnit.SECONDS)).isTrue();

            performConnect(accessToken(), requestBody())
                    .andExpect(status().isConflict())
                    .andExpect(jsonPath("$.error.code").value("ACCOUNT_CONNECTION_IN_PROGRESS"));
            assertThat(KIS_STUB.tokenRequestCount()).isEqualTo(1);
            assertThat(KIS_STUB.balanceRequestCount()).isZero();

            KIS_STUB.releaseToken();
            assertThat(winner.get(10, TimeUnit.SECONDS).getResponse().getStatus()).isEqualTo(201);
        } finally {
            KIS_STUB.releaseToken();
            executor.shutdownNow();
        }

        assertThat(KIS_STUB.tokenRequestCount()).isEqualTo(1);
        assertThat(KIS_STUB.balanceRequestCount()).isEqualTo(1);
        assertThat(accountRepository.findByUserId(userId)).isPresent();
        Account account = accountRepository.findByUserId(userId).orElseThrow();
        assertThat(redisTemplate.opsForValue().get(redisKey(account.getAccountId())))
                .isEqualTo(KIS_STUB.accessToken());
    }

    private ResultActions performConnect(String token, String body) throws Exception {
        return mockMvc.perform(post("/api/v1/accounts")
                        .header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body));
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

    private void assertDecrypted(Account account) {
        byte[] key = keyRegistry.getKey(account.getEncryptionKeyId());
        assertThat(crypto.decrypt(key, account.getEncryptedAppKey(), userId, kisId, ENVIRONMENT,
                PRODUCT_CODE, account.getEncryptionKeyId(), CredentialField.APP_KEY)).isEqualTo(APP_KEY);
        assertThat(crypto.decrypt(key, account.getEncryptedSecretKey(), userId, kisId, ENVIRONMENT,
                PRODUCT_CODE, account.getEncryptionKeyId(), CredentialField.SECRET_KEY)).isEqualTo(SECRET_KEY);
        assertThat(crypto.decrypt(key, account.getEncryptedAccountNumber(), userId, kisId, ENVIRONMENT,
                PRODUCT_CODE, account.getEncryptionKeyId(), CredentialField.ACCOUNT_NUMBER)).isEqualTo(ACCOUNT_NUMBER);
    }

    private void assertLockReleased() throws Exception {
        try (Connection connection = dataSource.getConnection();
                PreparedStatement lock = connection.prepareStatement("SELECT pg_try_advisory_lock(?)")) {
            lock.setLong(1, userId);
            try (ResultSet result = lock.executeQuery()) {
                assertThat(result.next()).isTrue();
                assertThat(result.getBoolean(1)).isTrue();
            }
            try (PreparedStatement unlock = connection.prepareStatement("SELECT pg_advisory_unlock(?)")) {
                unlock.setLong(1, userId);
                try (ResultSet result = unlock.executeQuery()) {
                    assertThat(result.next()).isTrue();
                    assertThat(result.getBoolean(1)).isTrue();
                }
            }
        }
    }
}
