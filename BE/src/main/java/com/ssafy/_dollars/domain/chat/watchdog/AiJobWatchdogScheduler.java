package com.ssafy._dollars.domain.chat.watchdog;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import lombok.RequiredArgsConstructor;

@Component
@RequiredArgsConstructor
@ConditionalOnProperty(
        prefix = "ai.job-watchdog",
        name = "enabled",
        havingValue = "true"
)
public class AiJobWatchdogScheduler {

    private final AiJobWatchdogScanner scanner;

    @Scheduled(fixedDelayString = "${ai.job-watchdog.fixed-delay-ms:5000}")
    public void scan() {
        scanner.scan();
    }
}
