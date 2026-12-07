package com.ssafy._dollars.domain.account.coordination;

import java.time.Duration;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

import lombok.Getter;
import lombok.Setter;

@Component
@ConfigurationProperties(prefix = "account.coordination.pool")
@Getter
@Setter
public class UserKisCoordinationPoolProperties {

    private int maximumSize = 3;
    private int minimumIdle = 0;
    private Duration connectionTimeout = Duration.ofSeconds(1);
}
