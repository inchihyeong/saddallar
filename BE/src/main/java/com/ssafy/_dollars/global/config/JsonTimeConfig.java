package com.ssafy._dollars.global.config;

import org.springframework.boot.jackson.autoconfigure.JsonMapperBuilderCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import tools.jackson.core.JsonGenerator;
import tools.jackson.databind.SerializationContext;
import tools.jackson.databind.ValueSerializer;
import tools.jackson.databind.module.SimpleModule;

import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;

/**
 * 서버는 모든 시각을 UTC 로 저장한다({@link TimeConfig}). 그런데 {@code LocalDateTime} 은
 * 시간대 정보를 갖지 않아, 그대로 내려보내면 화면이 그 값을 브라우저 로컬 시각으로 읽는다.
 * 한국에서 보면 9시간 이른 시각이 표시된다.
 *
 * <p>그래서 응답에 실릴 때 UTC 오프셋을 붙여 {@code 2026-09-21T01:13:34Z} 형태로 내보낸다.
 * 화면은 이 값을 각자의 시간대로 변환하므로 서버가 어느 지역에서 돌든 결과가 같다.</p>
 */
@Configuration
public class JsonTimeConfig {

    @Bean
    public JsonMapperBuilderCustomizer utcTimestampCustomizer() {
        return builder -> builder.addModule(
                new SimpleModule().addSerializer(LocalDateTime.class, new UtcLocalDateTimeSerializer())
        );
    }

    static class UtcLocalDateTimeSerializer extends ValueSerializer<LocalDateTime> {

        @Override
        public void serialize(
                LocalDateTime value,
                JsonGenerator generator,
                SerializationContext context
        ) {
            generator.writeString(
                    value.atOffset(ZoneOffset.UTC).format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
            );
        }
    }
}
