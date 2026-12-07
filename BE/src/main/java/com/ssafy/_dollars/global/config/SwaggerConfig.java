package com.ssafy._dollars.global.config;


import io.swagger.v3.oas.models.Components;
import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.info.Info;
import io.swagger.v3.oas.models.security.SecurityRequirement;
import io.swagger.v3.oas.models.security.SecurityScheme;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class SwaggerConfig {

    /**
     * Swagger UI 의 Authorize 버튼에 대응하는 스킴 이름.
     *
     * <p>access token 은 {@code Authorization: Bearer <token>} 헤더로만 읽는다
     * ({@code JwtProvider.resolveToken}). 이 스킴이 없으면 Swagger 에 토큰을 넣을 곳이
     * 없어서 인증이 필요한 API 는 전부 401 로만 보인다.</p>
     */
    private static final String BEARER_AUTH = "bearerAuth";

    @Bean
    public OpenAPI openAPI() {
        return new OpenAPI()
                .info(new Info()
                        .title("4dollars API")
                        .version("1.0")
                        .description("증권사 계좌 연동 기반 주식 챗봇 서비스 API"))
                .components(new Components().addSecuritySchemes(
                        BEARER_AUTH,
                        new SecurityScheme()
                                .type(SecurityScheme.Type.HTTP)
                                .scheme("bearer")
                                .bearerFormat("JWT")
                                .description("POST /api/v1/auth/google 응답의 accessToken")))
                // 전 API 에 기본 적용. 인증이 필요 없는 엔드포인트는 SecurityConfig 의
                // PUBLIC_URLS 가 결정하고, 여기서는 UI 에 자물쇠만 그린다.
                .addSecurityItem(new SecurityRequirement().addList(BEARER_AUTH));
    }
}
