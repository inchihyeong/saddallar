package com.ssafy._dollars.domain.order.service;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;

import java.util.concurrent.ScheduledThreadPoolExecutor;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;

class OrderReconciliationSchedulerActivationTest {

    private final ApplicationContextRunner contextRunner = new ApplicationContextRunner()
            .withUserConfiguration(TestSchedulingConfiguration.class,
                    OrderReconciliationScheduler.class, OrderReconciliationTaskSchedulerConfig.class);

    @Test
    void disabledByDefaultDoesNotCreateSchedulerOrDedicatedExecutor() {
        contextRunner.run(context -> {
            assertThat(context).doesNotHaveBean(OrderReconciliationScheduler.class);
            assertThat(context).doesNotHaveBean("orderReconciliationTaskScheduler");
        });
    }

    @Test
    void enabledFlagCreatesDedicatedSchedulerWithoutMergingWithDefaultPool() {
        contextRunner.withPropertyValues(
                "ib.kis.order-reconciliation.scheduler.enabled=true",
                "ib.kis.order-reconciliation.scheduler.poll-initial-delay=1h",
                "ib.kis.order-reconciliation.scheduler.lease-recovery-initial-delay=1h",
                "ib.kis.order-reconciliation.scheduler.repair-initial-delay=1h"
        ).run(context -> {
            assertThat(context).hasSingleBean(OrderReconciliationScheduler.class);
            assertThat(context).hasBean("orderReconciliationTaskScheduler");
            assertThat(context).hasBean("taskScheduler");
            assertThat(corePoolSize(context.getBean(
                    "orderReconciliationTaskScheduler", ThreadPoolTaskScheduler.class))).isEqualTo(3);
            assertThat(corePoolSize(context.getBean("taskScheduler", ThreadPoolTaskScheduler.class))).isEqualTo(1);
        });
    }

    private static int corePoolSize(ThreadPoolTaskScheduler scheduler) {
        return ((ScheduledThreadPoolExecutor) scheduler.getScheduledExecutor()).getCorePoolSize();
    }

    @Configuration(proxyBeanMethods = false)
    @EnableScheduling
    static class TestSchedulingConfiguration {
        @Bean
        OrderReconciliationWorkerCycleService cycleService() {
            return mock(OrderReconciliationWorkerCycleService.class);
        }
    }
}
