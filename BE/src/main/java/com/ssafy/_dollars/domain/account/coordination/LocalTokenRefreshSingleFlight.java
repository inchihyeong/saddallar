package com.ssafy._dollars.domain.account.coordination;

import java.util.Objects;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.Supplier;

import org.springframework.stereotype.Component;

import lombok.extern.slf4j.Slf4j;

@Component
@Slf4j
public class LocalTokenRefreshSingleFlight {

    private final ConcurrentHashMap<Long, CompletableFuture<String>> flights = new ConcurrentHashMap<>();

    public String execute(Long userId, Supplier<String> action) {
        if (userId == null || userId <= 0) {
            throw new IllegalArgumentException("userId must be positive");
        }
        Objects.requireNonNull(action, "action must not be null");

        CompletableFuture<String> mine = new CompletableFuture<>();
        CompletableFuture<String> existing = flights.putIfAbsent(userId, mine);
        if (existing != null) {
            log.atDebug().addKeyValue("event", "token_refresh_local_join")
                    .log("Joined local token refresh");
            return join(existing);
        }

        log.atDebug().addKeyValue("event", "token_refresh_local_leader")
                .log("Became local token refresh leader");
        try {
            String result = action.get();
            mine.complete(result);
            return result;
        } catch (RuntimeException | Error exception) {
            mine.completeExceptionally(exception);
            throw exception;
        } finally {
            flights.remove(userId, mine);
        }
    }

    private static String join(CompletableFuture<String> future) {
        try {
            return future.join();
        } catch (CompletionException exception) {
            Throwable cause = exception.getCause();
            if (cause instanceof RuntimeException runtimeException) {
                throw runtimeException;
            }
            if (cause instanceof Error error) {
                throw error;
            }
            throw exception;
        }
    }

    int inFlightCount() {
        return flights.size();
    }
}
