package com.ssafy._dollars.domain.account.dto;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.Set;

import org.junit.jupiter.api.Test;

import com.ssafy._dollars.domain.account.dto.request.AccountConnectRequest;

import jakarta.validation.ConstraintViolation;
import jakarta.validation.Validation;
import jakarta.validation.Validator;

class AccountConnectRequestTest {

    private final Validator validator = Validation.buildDefaultValidatorFactory().getValidator();

    @Test
    void validRequestHasNoViolations() {
        assertThat(validator.validate(validRequest())).isEmpty();
    }

    @Test
    void rejectsInvalidRequestFields() {
        AccountConnectRequest request = new AccountConnectRequest(
                0,
                "REAL",
                "1234567801",
                "",
                ""
        );

        Set<ConstraintViolation<AccountConnectRequest>> violations = validator.validate(request);

        assertThat(violations).hasSizeGreaterThanOrEqualTo(5);
    }

    @Test
    void rejectsOversizedCredentials() {
        String oversized = "a".repeat(4097);
        AccountConnectRequest request = new AccountConnectRequest(
                1,
                "real",
                "12345678-01",
                oversized,
                oversized
        );

        assertThat(validator.validate(request))
                .extracting(ConstraintViolation::getPropertyPath)
                .extracting(Object::toString)
                .containsExactlyInAnyOrder("appKey", "secretKey");
    }

    @Test
    void toStringDoesNotExposeCredentialsOrAccountNumber() {
        AccountConnectRequest request = new AccountConnectRequest(
                1,
                "real",
                "12345678-01",
                "SUPER_SECRET_APP_KEY",
                "SUPER_SECRET_SECRET"
        );

        String text = request.toString();

        assertThat(text)
                .doesNotContain("12345678-01", "SUPER_SECRET_APP_KEY", "SUPER_SECRET_SECRET")
                .contains("<redacted>");
    }

    private AccountConnectRequest validRequest() {
        return new AccountConnectRequest(
                1,
                "real",
                "12345678-01",
                "TEST_APP_KEY",
                "TEST_SECRET_KEY"
        );
    }
}
