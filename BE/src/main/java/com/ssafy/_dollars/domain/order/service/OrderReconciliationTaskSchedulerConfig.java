package com.ssafy._dollars.domain.order.service;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;

@Configuration(proxyBeanMethods = false)
@ConditionalOnProperty(
        prefix = "ib.kis.order-reconciliation.scheduler",
        name = "enabled",
        havingValue = "true"
)
public class OrderReconciliationTaskSchedulerConfig {

    /** Dedicated three-thread pool: polling, lease recovery, and repair do not block one another. */
    @Bean(name = "orderReconciliationTaskScheduler")
    public ThreadPoolTaskScheduler orderReconciliationTaskScheduler() {
        ThreadPoolTaskScheduler scheduler = new ThreadPoolTaskScheduler();
        scheduler.setPoolSize(3);
        scheduler.setThreadNamePrefix("order-reconciliation-");
        scheduler.setRemoveOnCancelPolicy(true);
        // Shutdown may interrupt in-flight work. Durable RUNNING leases are intentionally retained.
        scheduler.setWaitForTasksToCompleteOnShutdown(false);
        return scheduler;
    }

    /**
     * Keep existing unqualified @Scheduled work on the framework's prior single-thread model.
     * The scheduler router prefers this conventional name when multiple schedulers exist.
     */
    @Bean(name = "taskScheduler")
    public ThreadPoolTaskScheduler defaultTaskScheduler() {
        ThreadPoolTaskScheduler scheduler = new ThreadPoolTaskScheduler();
        scheduler.setPoolSize(1);
        scheduler.setThreadNamePrefix("task-scheduler-");
        scheduler.setRemoveOnCancelPolicy(true);
        scheduler.setWaitForTasksToCompleteOnShutdown(false);
        return scheduler;
    }
}
