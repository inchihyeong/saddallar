package com.ssafy._dollars;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Clock;
import java.time.ZoneOffset;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.ApplicationContext;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;

@SpringBootTest
@ActiveProfiles("test")
@TestPropertySource(properties = {
		"ai.outbox.relay.enabled=false",
		"ib.kis.order-reconciliation.scheduler.enabled=false"
})
class ApplicationTests {

	@Autowired
	private Clock clock;

	@Autowired
	private ApplicationContext applicationContext;

	@Test
	void contextLoads() {
		assertThat(clock.getZone()).isEqualTo(ZoneOffset.UTC);
		assertThat(applicationContext.containsBean("outboxRelayScheduler")).isFalse();
		assertThat(applicationContext.containsBean("aiJobWatchdogScheduler")).isFalse();
		assertThat(applicationContext.containsBean("orderReconciliationScheduler")).isFalse();
		assertThat(applicationContext.containsBean("orderReconciliationTaskScheduler")).isFalse();
		assertThat(applicationContext.containsBean("aiNotificationRedisMessageListenerContainer")).isFalse();
		assertThat(applicationContext.containsBean("orderNotificationOutboxRelayScheduler")).isFalse();
		assertThat(applicationContext.containsBean("orderNotificationTaskScheduler")).isFalse();
		assertThat(applicationContext.containsBean("orderNotificationRedisMessageListenerContainer")).isFalse();
		assertThat(applicationContext.containsBean("orderNotificationRedisSubscriber")).isFalse();
		assertThat(applicationContext.containsBean("orderNotificationRedisPublisher")).isFalse();
	}

}
