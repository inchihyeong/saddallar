package com.ssafy._dollars.domain.account.parser;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import org.junit.jupiter.api.Test;

class KisAccountNumberParserTest {

    private final KisAccountNumberParser parser = new KisAccountNumberParser();

    @Test
    void parsesCanonicalAccountNumber() {
        KisAccountNumber parsed = parser.parse("12345678-01");

        assertThat(parsed.cano()).isEqualTo("12345678");
        assertThat(parsed.accountProductCode()).isEqualTo("01");
    }

    @Test
    void preservesLeadingZeros() {
        KisAccountNumber parsed = parser.parse("00123456-01");

        assertThat(parsed.cano()).isEqualTo("00123456");
        assertThat(parsed.accountProductCode()).isEqualTo("01");
    }

    @Test
    void rejectsNonCanonicalAccountNumbers() {
        assertThatThrownBy(() -> parser.parse(null)).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> parser.parse(" ")).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> parser.parse("1234567801")).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> parser.parse("1234-5678-01")).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> parser.parse("12345678")).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> parser.parse("ABCDEFGH-01")).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> parser.parse("12345678-A1")).isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void doesNotExposeRawAccountNumberInFailureMessage() {
        assertThatThrownBy(() -> parser.parse("12345678-A1"))
                .hasMessage("KIS account number must match NNNNNNNN-NN");
    }

    @Test
    void valueObjectToStringDoesNotExposeAccountNumber() {
        assertThat(parser.parse("12345678-01").toString())
                .doesNotContain("12345678", "01")
                .contains("<redacted>");
    }
}
