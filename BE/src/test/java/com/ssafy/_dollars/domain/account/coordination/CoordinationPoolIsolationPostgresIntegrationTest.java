package com.ssafy._dollars.domain.account.coordination;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.Statement;
import java.time.Duration;
import java.util.Optional;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import javax.sql.DataSource;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;

@SpringBootTest(properties = {
        "account.coordination.pool.maximum-size=1",
        "account.coordination.pool.minimum-idle=0",
        "account.coordination.pool.connection-timeout=250ms"
})
@ActiveProfiles("postgres-smoke")
@EnabledIfEnvironmentVariable(named = "TEST_POSTGRES_URL", matches = ".+")
class CoordinationPoolIsolationPostgresIntegrationTest {

    private static final long FIRST_USER_ID = 8_600_001L;
    private static final long SECOND_USER_ID = 8_600_002L;

    @Autowired
    DataSource mainDataSource;

    @Autowired
    UserKisOperationCoordinator coordinator;

    @Autowired
    UserKisLockConnectionPool coordinationPool;

    private final ExecutorService executor = Executors.newSingleThreadExecutor();

    @AfterEach
    void tearDown() {
        executor.shutdownNow();
    }

    @Test
    void heldCoordinationConnectionDoesNotBlockMainDataSourceAndSaturationIsDistinct() throws Exception {
        CountDownLatch enteredCriticalSection = new CountDownLatch(1);
        CountDownLatch releaseCriticalSection = new CountDownLatch(1);
        Future<Optional<String>> holder = executor.submit(() -> coordinator.tryExecute(FIRST_USER_ID, () -> {
            enteredCriticalSection.countDown();
            await(releaseCriticalSection);
            return "completed";
        }));

        assertThat(enteredCriticalSection.await(5, TimeUnit.SECONDS)).isTrue();
        assertThat(coordinationPool.activeConnections()).isEqualTo(1);

        assertMainDataSourceIsUsable();

        assertThatThrownBy(() -> coordinator.tryExecute(SECOND_USER_ID, () -> "must-not-run"))
                .isInstanceOfSatisfying(UserKisCoordinationException.class, exception ->
                        assertThat(exception.reason()).isEqualTo(UserKisCoordinationFailureReason.POOL_EXHAUSTED));

        assertMainDataSourceIsUsable();
        releaseCriticalSection.countDown();
        assertThat(holder.get(5, TimeUnit.SECONDS)).contains("completed");
    }

    @Test
    void evictingCoordinationSessionReleasesItsPostgresqlAdvisoryLock() throws Exception {
        Connection connection = coordinationPool.getConnection();
        try {
            assertThat(tryLock(connection, FIRST_USER_ID)).isTrue();

            coordinationPool.evict(connection);
        } finally {
            connection.close();
        }

        assertThat(coordinator.tryExecute(FIRST_USER_ID, () -> "acquired-after-eviction"))
                .contains("acquired-after-eviction");
    }

    @Test
    void abortingCoordinationConnectionAlsoReleasesItsPostgresqlAdvisoryLock() throws Exception {
        Connection connection = coordinationPool.getConnection();
        try {
            assertThat(tryLock(connection, SECOND_USER_ID)).isTrue();

            connection.abort(Runnable::run);
        } finally {
            try {
                connection.close();
            } catch (java.sql.SQLException ignored) {
                // Hikari marks the aborted physical PostgreSQL connection as broken while closing its proxy.
            }
        }

        assertThat(coordinator.tryExecute(SECOND_USER_ID, () -> "acquired-after-abort"))
                .contains("acquired-after-abort");
    }

    private void assertMainDataSourceIsUsable() throws Exception {
        try (Connection connection = mainDataSource.getConnection();
             Statement statement = connection.createStatement();
             ResultSet resultSet = statement.executeQuery("SELECT 1")) {
            assertThat(resultSet.next()).isTrue();
            assertThat(resultSet.getInt(1)).isEqualTo(1);
        }
    }

    private static boolean tryLock(Connection connection, long userId) throws Exception {
        try (PreparedStatement statement = connection.prepareStatement("SELECT pg_try_advisory_lock(?)")) {
            statement.setLong(1, userId);
            try (ResultSet resultSet = statement.executeQuery()) {
                resultSet.next();
                return resultSet.getBoolean(1);
            }
        }
    }

    private static void await(CountDownLatch latch) {
        try {
            if (!latch.await(Duration.ofSeconds(10).toMillis(), TimeUnit.MILLISECONDS)) {
                throw new IllegalStateException("critical section did not receive release signal");
            }
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("critical section interrupted", exception);
        }
    }
}
