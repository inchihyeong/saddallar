package com.ssafy._dollars.domain.auth.jwt;


import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties(prefix = "jwt")
public record JwtProperties(String secret, long accessExpMs, long refreshExpMs) {
}