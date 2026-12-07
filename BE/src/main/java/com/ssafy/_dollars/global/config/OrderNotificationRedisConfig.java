package com.ssafy._dollars.global.config;

import com.ssafy._dollars.domain.notification.service.OrderNotificationRedisSubscriber;
import com.ssafy._dollars.domain.order.service.OrderNotificationPublisherProperties;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.data.redis.connection.RedisConnectionFactory;
import org.springframework.data.redis.listener.ChannelTopic;
import org.springframework.data.redis.listener.RedisMessageListenerContainer;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;

@Configuration(proxyBeanMethods = false)
@ConditionalOnProperty(
        prefix = "ib.kis.order-notification",
        name = "subscriber-enabled",
        havingValue = "true"
)
public class OrderNotificationRedisConfig {

    @Bean
    public ThreadPoolTaskExecutor orderNotificationRedisTaskExecutor() {
        ThreadPoolTaskExecutor executor = new ThreadPoolTaskExecutor();
        executor.setCorePoolSize(2);
        executor.setMaxPoolSize(4);
        executor.setQueueCapacity(100);
        executor.setThreadNamePrefix("order-redis-notify-");
        executor.initialize();
        return executor;
    }

    @Bean
    public RedisMessageListenerContainer orderNotificationRedisMessageListenerContainer(
            RedisConnectionFactory connectionFactory,
            OrderNotificationRedisSubscriber subscriber,
            OrderNotificationPublisherProperties properties,
            ThreadPoolTaskExecutor orderNotificationRedisTaskExecutor
    ) {
        RedisMessageListenerContainer container = new RedisMessageListenerContainer();
        container.setConnectionFactory(connectionFactory);
        container.setTaskExecutor(orderNotificationRedisTaskExecutor);
        container.setRecoveryInterval(5000L);
        container.addMessageListener(subscriber, new ChannelTopic(properties.redisChannel()));
        return container;
    }
}
