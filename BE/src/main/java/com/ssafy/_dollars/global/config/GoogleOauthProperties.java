package com.ssafy._dollars.global.config;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties(prefix = "oauth.google")
public record GoogleOauthProperties(
        String clientId, String clientSecret, String redirectUri,
        String tokenUri, String userInfoUri
)
{ }
