package com.ssafy._dollars.domain.auth.dto.response;

import com.fasterxml.jackson.annotation.JsonProperty;

public record GoogleTokenResponse(
        @JsonProperty("access_token") String accessToken,
        @JsonProperty("expires_in") int expiresIn,
        @JsonProperty("id_token") String idToken,
        String scope,
        @JsonProperty("token_type") String tokenType) {}
