package com.ssafy._dollars.domain.investment_bank.dto.response;

import com.fasterxml.jackson.annotation.JsonFormat;
import com.fasterxml.jackson.annotation.JsonProperty;

import java.time.LocalDateTime;

public record KisIbTokenResponse(
        @JsonProperty("access_token") String accessToken,
        @JsonProperty("token_type") String tokenType,
        @JsonProperty("expires_in") int expiresIn,
        @JsonProperty("access_token_token_expired")
        @JsonFormat(pattern = "yyyy-MM-dd HH:mm:ss")
        LocalDateTime accessTokenExpired
) {}