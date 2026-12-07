package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.notification.service.OrderNotificationRedisSubscriber;
import com.ssafy._dollars.domain.notification.service.SseEmitterRegistry;
import com.ssafy._dollars.global.config.OrderNotificationRedisConfig;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.boot.env.YamlPropertySourceLoader;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.beans.factory.config.BeanPostProcessor;
import org.springframework.core.io.ClassPathResource;
import org.springframework.core.env.PropertySource;
import org.springframework.data.redis.connection.RedisConnection;
import org.springframework.data.redis.connection.RedisConnectionFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.listener.RedisMessageListenerContainer;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.io.IOException;
import java.io.UncheckedIOException;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class OrderNotificationFeatureFlagTest {

    @Test
    void relayAndSubscriberAreBothDisabledByDefault() {
        relayRunner().withPropertyValues(
                "ib.kis.order-notification.relay-enabled=false",
                "ib.kis.order-notification.subscriber-enabled=false"
        ).run(context -> {
            assertThat(context).doesNotHaveBean(OrderNotificationOutboxRelayScheduler.class);
            assertThat(context).doesNotHaveBean("orderNotificationTaskScheduler");
            assertThat(context).doesNotHaveBean(OrderNotificationRedisPublisher.class);
            assertThat(context).doesNotHaveBean(OrderNotificationRedisSubscriber.class);
            assertThat(context).doesNotHaveBean("orderNotificationRedisMessageListenerContainer");
        });
    }

    @Test
    void relayCanBeEnabledWithoutSubscriber() {
        relayRunner().withPropertyValues(
                "ib.kis.order-notification.relay-enabled=true",
                "ib.kis.order-notification.subscriber-enabled=false"
        ).run(context -> {
            assertThat(context).hasSingleBean(OrderNotificationOutboxRelayScheduler.class);
            assertThat(context).hasBean("orderNotificationTaskScheduler");
            assertThat(context).hasSingleBean(OrderNotificationRedisPublisher.class);
            assertThat(context).doesNotHaveBean(OrderNotificationRedisSubscriber.class);
            assertThat(context).doesNotHaveBean("orderNotificationRedisMessageListenerContainer");
        });
    }

    @Test
    void subscriberCanBeEnabledWithoutRelay() {
        subscriberRunner().withPropertyValues(
                "ib.kis.order-notification.relay-enabled=false",
                "ib.kis.order-notification.subscriber-enabled=true"
        ).run(context -> {
            assertThat(context).doesNotHaveBean(OrderNotificationOutboxRelayScheduler.class);
            assertThat(context).doesNotHaveBean("orderNotificationTaskScheduler");
            assertThat(context).doesNotHaveBean(OrderNotificationRedisPublisher.class);
            assertThat(context).hasSingleBean(OrderNotificationRedisSubscriber.class);
            assertThat(context).hasBean("orderNotificationRedisMessageListenerContainer");
        });
    }

    @Test
    void legacyPublisherFlagCanBeMappedToBothFlagsByDeploymentConfiguration() {
        // application.yaml maps ORDER_NOTIFICATION_PUBLISHER_ENABLED to both new flags.
        OrderNotificationPublisherProperties properties = new OrderNotificationPublisherProperties(
                true, true, true, "pod-a", "order.notifications", "order-state-event", 500, 50,
                Duration.ofSeconds(30), 10, Duration.ofSeconds(1), Duration.ofSeconds(30)
        );

        assertThat(properties.publisherEnabled()).isTrue();
        assertThat(properties.relayEnabled()).isTrue();
        assertThat(properties.subscriberEnabled()).isTrue();
    }

    @Test
    void legacyPublisherEnvironmentFlagBindsThroughApplicationYamlFallback() {
        applicationYamlRunner().withPropertyValues(
                "ORDER_NOTIFICATION_PUBLISHER_ENABLED=true"
        ).run(context -> {
            OrderNotificationPublisherProperties properties = context.getBean(OrderNotificationPublisherProperties.class);
            assertThat(properties.publisherEnabled()).isTrue();
            assertThat(properties.relayEnabled()).isTrue();
            assertThat(properties.subscriberEnabled()).isTrue();
        });
    }

    @Test
    void explicitRelayOverrideWinsOverLegacyPublisherFallback() {
        applicationYamlRunner().withPropertyValues(
                "ORDER_NOTIFICATION_PUBLISHER_ENABLED=true",
                "ORDER_NOTIFICATION_RELAY_ENABLED=false"
        ).run(context -> {
            OrderNotificationPublisherProperties properties = context.getBean(OrderNotificationPublisherProperties.class);
            assertThat(properties.publisherEnabled()).isTrue();
            assertThat(properties.relayEnabled()).isFalse();
            assertThat(properties.subscriberEnabled()).isTrue();
        });
    }

    private ApplicationContextRunner relayRunner() {
        return new ApplicationContextRunner()
                .withUserConfiguration(RelayConfiguration.class,
                        OrderNotificationOutboxRelayScheduler.class,
                        OrderNotificationTaskSchedulerConfig.class,
                        OrderNotificationRedisPublisher.class);
    }

    private ApplicationContextRunner subscriberRunner() {
        return new ApplicationContextRunner()
                .withUserConfiguration(SubscriberConfiguration.class,
                        OrderNotificationRedisConfig.class,
                        OrderNotificationRedisSubscriber.class);
    }

    private ApplicationContextRunner applicationYamlRunner() {
        return new ApplicationContextRunner()
                .withInitializer(context -> {
                    try {
                        for (PropertySource<?> source : new YamlPropertySourceLoader()
                                .load("application", new ClassPathResource("application.yaml"))) {
                            context.getEnvironment().getPropertySources().addLast(source);
                        }
                    } catch (IOException exception) {
                        throw new UncheckedIOException(exception);
                    }
                })
                .withUserConfiguration(ConfigurationPropertiesConfiguration.class);
    }

    @Configuration(proxyBeanMethods = false)
    @EnableConfigurationProperties(OrderNotificationPublisherProperties.class)
    static class ConfigurationPropertiesConfiguration {
    }

    @Configuration(proxyBeanMethods = false)
    static class RelayConfiguration {
        @Bean
        OrderNotificationPublisherProperties properties() {
            return new OrderNotificationPublisherProperties(
                    false, false, false, "pod-a", "order.notifications", "order-state-event",
                    500, 50, Duration.ofSeconds(30), 10,
                    Duration.ofSeconds(1), Duration.ofSeconds(30));
        }

        @Bean
        MeterRegistry meterRegistry() {
            return new SimpleMeterRegistry();
        }

        @Bean
        OrderNotificationOutboxClaimService claimService() {
            return mock(OrderNotificationOutboxClaimService.class);
        }

        @Bean
        OrderNotificationOutboxStateService stateService() {
            return mock(OrderNotificationOutboxStateService.class);
        }

        @Bean
        StringRedisTemplate stringRedisTemplate() {
            return mock(StringRedisTemplate.class);
        }
    }

    @Configuration(proxyBeanMethods = false)
    static class SubscriberConfiguration {
        @Bean
        OrderNotificationPublisherProperties properties() {
            return new OrderNotificationPublisherProperties(
                    false, false, false, "pod-a", "order.notifications", "order-state-event",
                    500, 50, Duration.ofSeconds(30), 10,
                    Duration.ofSeconds(1), Duration.ofSeconds(30));
        }

        @Bean
        MeterRegistry meterRegistry() {
            return new SimpleMeterRegistry();
        }

        @Bean
        ObjectMapper objectMapper() {
            return new ObjectMapper();
        }

        @Bean
        SseEmitterRegistry sseEmitterRegistry() {
            return mock(SseEmitterRegistry.class);
        }

        @Bean
        RedisConnectionFactory redisConnectionFactory() {
            RedisConnectionFactory factory = mock(RedisConnectionFactory.class);
            RedisConnection connection = mock(RedisConnection.class);
            when(factory.getConnection()).thenReturn(connection);
            return factory;
        }

        @Bean
        BeanPostProcessor disableRedisListenerStartupForTest() {
            return new BeanPostProcessor() {
                @Override
                public Object postProcessBeforeInitialization(Object bean, String beanName) {
                    if (bean instanceof RedisMessageListenerContainer container) {
                        container.setAutoStartup(false);
                    }
                    return bean;
                }
            };
        }
    }
}
