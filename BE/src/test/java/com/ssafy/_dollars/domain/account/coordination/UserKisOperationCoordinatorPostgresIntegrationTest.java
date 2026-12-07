package com.ssafy._dollars.domain.account.coordination;

import static org.assertj.core.api.Assertions.assertThat;

import java.sql.Connection;
import java.sql.PreparedStatement;

import javax.sql.DataSource;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.ApplicationContext;
import org.springframework.test.context.ActiveProfiles;

import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;

@SpringBootTest
@ActiveProfiles("postgres-smoke")
@EnabledIfEnvironmentVariable(named = "TEST_POSTGRES_URL", matches = ".+")
class UserKisOperationCoordinatorPostgresIntegrationTest {

    @Autowired
    DataSource dataSource;

    @Autowired
    UserKisOperationCoordinator coordinator;

    @Autowired
    ApplicationContext applicationContext;

    @Test
    void coordinationPoolIsNotRegisteredAsAnotherSpringDataSourceBean() {
        assertThat(applicationContext.getBeansOfType(DataSource.class)).hasSize(1);
    }

    @Test
    void advisoryLockIsSessionScopedAndReleasedOnSameConnection() throws Exception {
        try (Connection holder = dataSource.getConnection()) {
            try (PreparedStatement lock = holder.prepareStatement("SELECT pg_try_advisory_lock(?)")) {
                lock.setLong(1, 2001L);
                try (var result = lock.executeQuery()) {
                    result.next();
                    assertThat(result.getBoolean(1)).isTrue();
                }
            }

            assertThat(coordinator.tryExecute(2001L, () -> "blocked")).isEmpty();

            try (PreparedStatement unlock = holder.prepareStatement("SELECT pg_advisory_unlock(?)")) {
                unlock.setLong(1, 2001L);
                unlock.executeQuery();
            }
        }

        assertThat(coordinator.tryExecute(2001L, () -> "acquired")).contains("acquired");
    }
}
