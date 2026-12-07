package com.ssafy._dollars.global.observability.logging;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.util.concurrent.TimeUnit;

@Slf4j
@Component
@Order(Ordered.HIGHEST_PRECEDENCE + 2)
public class HttpRequestLoggingFilter extends OncePerRequestFilter {

    private static final String HEALTH_ENDPOINT = "/actuator/health";
    private static final String SSE_SUBSCRIBE_ENDPOINT = "/api/v1/sse/subscribe";

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        String uri = request.getRequestURI();
        return HEALTH_ENDPOINT.equals(uri)
                || uri.startsWith(HEALTH_ENDPOINT + "/")
                || SSE_SUBSCRIBE_ENDPOINT.equals(uri);
    }

    @Override
    protected void doFilterInternal(
            HttpServletRequest request,
            HttpServletResponse response,
            FilterChain filterChain
    ) throws ServletException, IOException {
        long startedAt = System.nanoTime();
        Throwable failure = null;

        try {
            filterChain.doFilter(request, response);
        } catch (ServletException | IOException | RuntimeException e) {
            failure = e;
            throw e;
        } finally {
            long elapsedMs = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - startedAt);
            int status = response.getStatus();
            if (failure != null && status < HttpServletResponse.SC_BAD_REQUEST) {
                status = HttpServletResponse.SC_INTERNAL_SERVER_ERROR;
            }

            log.atInfo()
                    .addKeyValue("event", "http_request_completed")
                    .addKeyValue("method", request.getMethod())
                    .addKeyValue("uri", request.getRequestURI())
                    .addKeyValue("status", status)
                    .addKeyValue("elapsedMs", elapsedMs)
                    .log(
                            "event=http_request_completed method={} uri={} status={} elapsedMs={}",
                            request.getMethod(),
                            request.getRequestURI(),
                            status,
                            elapsedMs
                    );
        }
    }
}
