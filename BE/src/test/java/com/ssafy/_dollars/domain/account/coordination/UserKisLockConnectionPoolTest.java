package com.ssafy._dollars.domain.account.coordination;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;

import java.sql.SQLNonTransientConnectionException;

import org.junit.jupiter.api.Test;

import com.zaxxer.hikari.HikariDataSource;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

class UserKisLockConnectionPoolTest {

    @Test
    void poisonedPoolFailsFastWithoutBorrowingFromHikari() {
        HikariDataSource hikariDataSource = mock(HikariDataSource.class);
        SimpleMeterRegistry meterRegistry = new SimpleMeterRegistry();
        UserKisLockConnectionPool connectionPool = new UserKisLockConnectionPool(
                hikariDataSource,
                1,
                meterRegistry
        );

        assertThat(connectionPool.isHealthy()).isTrue();
        assertThat(meterRegistry.get("kis.coordination.pool.healthy").gauge().value()).isEqualTo(1.0);
        assertThat(connectionPool.markUnhealthy()).isTrue();
        assertThat(connectionPool.markUnhealthy()).isFalse();
        assertThat(connectionPool.isHealthy()).isFalse();
        assertThat(meterRegistry.get("kis.coordination.pool.healthy").gauge().value()).isZero();

        assertThatThrownBy(connectionPool::getConnection)
                .isInstanceOf(SQLNonTransientConnectionException.class)
                .hasMessage("KIS coordination pool is unhealthy");

        verifyNoInteractions(hikariDataSource);
    }
}
