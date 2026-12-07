package com.ssafy._dollars.global.config;

import com.fasterxml.jackson.databind.json.JsonMapper;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * Hibernate 7's JSON JDBC type currently materializes the entity JSON node
 * with Jackson 2, while Spring Boot 4 exposes its MVC mapper as Jackson 3.
 * This mapper is only the managed bridge used to persist that JSON node.
 */
@Configuration
public class AiJsonConfig {

    @Bean
    public com.fasterxml.jackson.databind.ObjectMapper hibernateJsonMapper() {
        return JsonMapper.builder().findAndAddModules().build();
    }
}
