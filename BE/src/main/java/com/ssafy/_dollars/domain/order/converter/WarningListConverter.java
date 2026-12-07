package com.ssafy._dollars.domain.order.converter;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.persistence.AttributeConverter;
import jakarta.persistence.Converter;
import lombok.extern.slf4j.Slf4j;

import java.util.List;

@Slf4j
@Converter
public class WarningListConverter implements AttributeConverter<List<String>, String> {

    private static final String EMPTY = "[]";
    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final TypeReference<List<String>> TYPE = new TypeReference<>() {
    };

    @Override
    public String convertToDatabaseColumn(List<String> attribute) {
        if (attribute == null || attribute.isEmpty()) {
            return EMPTY;
        }

        try {
            return MAPPER.writeValueAsString(attribute);
        } catch (Exception exception) {
            log.atWarn()
                    .addKeyValue("event", "order_approval_warnings_write_failed")
                    .addKeyValue("size", attribute.size())
                    .log("Falling back to an empty warning list");
            return EMPTY;
        }
    }

    @Override
    public List<String> convertToEntityAttribute(String dbData) {
        if (dbData == null || dbData.isBlank()) {
            return List.of();
        }

        try {
            return List.copyOf(MAPPER.readValue(dbData, TYPE));
        } catch (Exception exception) {
            log.atWarn()
                    .addKeyValue("event", "order_approval_warnings_read_failed")
                    .log("Falling back to an empty warning list");
            return List.of();
        }
    }
}
