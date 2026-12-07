package com.ssafy._dollars.global.config;

import com.ssafy._dollars.domain.chat.notification.AiChatNotificationRedisSubscriber;
import com.ssafy._dollars.domain.chat.notification.AiNotificationProperties;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.data.redis.connection.RedisConnectionFactory;
import org.springframework.data.redis.listener.ChannelTopic;
import org.springframework.data.redis.listener.RedisMessageListenerContainer;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;

@Configuration
public class AiNotificationRedisConfig {

    @Bean
    @ConditionalOnProperty(
            prefix = "ai.notifications",
            name = "enabled",
            havingValue = "true"
    )
    public ThreadPoolTaskExecutor aiNotificationRedisTaskExecutor() {
        ThreadPoolTaskExecutor executor = new ThreadPoolTaskExecutor();
        executor.setCorePoolSize(2);
        executor.setMaxPoolSize(4);
        executor.setQueueCapacity(100);
        executor.setThreadNamePrefix("ai-redis-notify-");
        executor.initialize();
        return executor;
    }

    @Bean
    @ConditionalOnProperty(
            prefix = "ai.notifications",
            name = "enabled",
            havingValue = "true"
    )
    public RedisMessageListenerContainer aiNotificationRedisMessageListenerContainer(
            RedisConnectionFactory connectionFactory,
            AiChatNotificationRedisSubscriber subscriber,
            AiNotificationProperties properties,
            ThreadPoolTaskExecutor aiNotificationRedisTaskExecutor
    ) {
        RedisMessageListenerContainer container = new RedisMessageListenerContainer();
        container.setConnectionFactory(connectionFactory);
        container.setTaskExecutor(aiNotificationRedisTaskExecutor);
        container.setRecoveryInterval(5000L);
        container.addMessageListener(
                subscriber,
                new ChannelTopic(properties.redisChannel())
        );
        return container;
    }
}
