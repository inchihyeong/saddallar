package com.ssafy._dollars.domain.auth.dto.response;

public record GoogleUserInfo(
        String sub,
        String email,
        String name,
        String picture) {}
