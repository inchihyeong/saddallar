package com.ssafy._dollars.domain.account.coordination;

import java.sql.Connection;
import java.sql.SQLException;
import java.sql.SQLNonTransientConnectionException;
import java.time.Duration;
import java.util.Objects;
import java.util.concurrent.Executor;
import java.util.concurrent.atomic.AtomicBoolean;

import org.springframework.boot.jdbc.autoconfigure.DataSourceProperties;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;

import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import jakarta.annotation.PreDestroy;

/**
 * Owns a small, non-Spring-DataSource Hikari pool for PostgreSQL session locks only.
 */
@Component
public class UserKisLockConnectionPool {

    private static final String POOL_NAME = "kis-coordination";
    private static final Duration HIKARI_MINIMUM_CONNECTION_TIMEOUT = Duration.ofMillis(250);
    private static final Executor DIRECT_EXECUTOR = Runnable::run;

    private final HikariDataSource pool;
    private final int maximumSize;
    private final AtomicBoolean healthy = new AtomicBoolean(true);

    @Autowired
    public UserKisLockConnectionPool(
            DataSourceProperties dataSourceProperties,
            UserKisCoordinationPoolProperties properties,
            MeterRegistry meterRegistry
    ) {
        Objects.requireNonNull(dataSourceProperties, "dataSourceProperties must not be null");
        Objects.requireNonNull(properties, "properties must not be null");
        Objects.requireNonNull(meterRegistry, "meterRegistry must not be null");
        validate(properties);

        HikariConfig config = new HikariConfig();
        config.setPoolName(POOL_NAME);
        config.setJdbcUrl(dataSourceProperties.determineUrl());
        config.setUsername(dataSourceProperties.determineUsername());
        config.setPassword(dataSourceProperties.determinePassword());
        config.setDriverClassName(dataSourceProperties.determineDriverClassName());
        config.setMaximumPoolSize(properties.getMaximumSize());
        config.setMinimumIdle(properties.getMinimumIdle());
        config.setConnectionTimeout(properties.getConnectionTimeout().toMillis());
        config.setAutoCommit(true);

        this.maximumSize = properties.getMaximumSize();
        this.pool = new HikariDataSource(config);
        registerGauges(meterRegistry);
    }

    UserKisLockConnectionPool(HikariDataSource pool, int maximumSize, MeterRegistry meterRegistry) {
        this.pool = Objects.requireNonNull(pool, "pool must not be null");
        if (maximumSize < 1) {
            throw new IllegalArgumentException("maximumSize must be positive");
        }
        this.maximumSize = maximumSize;
        registerGauges(Objects.requireNonNull(meterRegistry, "meterRegistry must not be null"));
    }

    public Connection getConnection() throws SQLException {
        if (!healthy.get()) {
            throw new SQLNonTransientConnectionException("KIS coordination pool is unhealthy");
        }
        return pool.getConnection();
    }

    public void evict(Connection connection) {
        pool.evictConnection(Objects.requireNonNull(connection, "connection must not be null"));
    }

    public void abort(Connection connection) throws SQLException {
        Objects.requireNonNull(connection, "connection must not be null").abort(DIRECT_EXECUTOR);
    }

    public boolean isSaturated() {
        return activeConnections() >= maximumSize;
    }

    public boolean isHealthy() {
        return healthy.get();
    }

    /**
     * A poisoned pool remains unavailable for the current pod lifecycle.
     *
     * @return {@code true} only for the first healthy-to-unhealthy transition
     */
    public boolean markUnhealthy() {
        return healthy.compareAndSet(true, false);
    }

    int activeConnections() {
        return pool.getHikariPoolMXBean() == null ? 0 : pool.getHikariPoolMXBean().getActiveConnections();
    }

    int idleConnections() {
        return pool.getHikariPoolMXBean() == null ? 0 : pool.getHikariPoolMXBean().getIdleConnections();
    }

    int pendingThreads() {
        return pool.getHikariPoolMXBean() == null ? 0 : pool.getHikariPoolMXBean().getThreadsAwaitingConnection();
    }

    int totalConnections() {
        return pool.getHikariPoolMXBean() == null ? 0 : pool.getHikariPoolMXBean().getTotalConnections();
    }

    @PreDestroy
    public void close() {
        if (!pool.isClosed()) {
            pool.close();
        }
    }

    private void registerGauges(MeterRegistry meterRegistry) {
        Gauge.builder("kis.coordination.pool.active", this, UserKisLockConnectionPool::activeConnections)
                .register(meterRegistry);
        Gauge.builder("kis.coordination.pool.idle", this, UserKisLockConnectionPool::idleConnections)
                .register(meterRegistry);
        Gauge.builder("kis.coordination.pool.pending", this, UserKisLockConnectionPool::pendingThreads)
                .register(meterRegistry);
        Gauge.builder("kis.coordination.pool.total", this, UserKisLockConnectionPool::totalConnections)
                .register(meterRegistry);
        Gauge.builder("kis.coordination.pool.healthy", healthy, state -> state.get() ? 1 : 0)
                .register(meterRegistry);
    }

    private static void validate(UserKisCoordinationPoolProperties properties) {
        int maximumSize = properties.getMaximumSize();
        int minimumIdle = properties.getMinimumIdle();
        Duration connectionTimeout = properties.getConnectionTimeout();
        if (maximumSize < 1) {
            throw new IllegalArgumentException("coordination pool maximum size must be positive");
        }
        if (minimumIdle < 0 || minimumIdle > maximumSize) {
            throw new IllegalArgumentException("coordination pool minimum idle is invalid");
        }
        if (connectionTimeout == null || connectionTimeout.compareTo(HIKARI_MINIMUM_CONNECTION_TIMEOUT) < 0) {
            throw new IllegalArgumentException("coordination pool connection timeout must be at least 250ms");
        }
    }
}
