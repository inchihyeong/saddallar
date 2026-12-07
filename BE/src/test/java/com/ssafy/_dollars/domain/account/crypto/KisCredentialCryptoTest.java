package com.ssafy._dollars.domain.account.crypto;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.Base64;
import java.util.HexFormat;
import java.util.Arrays;

import org.junit.jupiter.api.Test;

class KisCredentialCryptoTest {

    private static final byte[] KEY = Base64.getDecoder().decode(
            "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="
    );
    private static final String AAD_PREFIX = "kis-credentials|1|2001|1|demo|01|v1|";

    private final KisCredentialCrypto crypto = new KisCredentialCrypto();

    @Test
    void publicEncryptBuildsAadFromMetadata() {
        byte[] encrypted = crypto.encrypt(
                KEY,
                "TEST_APP_KEY",
                2001,
                1,
                "demo",
                "01",
                "v1",
                CredentialField.APP_KEY
        );

        assertThat(encrypted).hasSize(12 + "TEST_APP_KEY".length() + 16);
    }

    @Test
    void appKeyVectorMatchesPython() {
        String aad = crypto.buildAad(2001, 1, "demo", "01", "v1", CredentialField.APP_KEY);
        assertThat(aad).isEqualTo(AAD_PREFIX + "app_key");

        byte[] encrypted = crypto.encryptWithIv(
                KEY,
                "TEST_APP_KEY",
                crypto.buildAadBytes(2001, 1, "demo", "01", "v1", CredentialField.APP_KEY),
                HexFormat.of().parseHex("000102030405060708090a0b")
        );

        assertThat(Base64.getEncoder().encodeToString(encrypted))
                .isEqualTo("AAECAwQFBgcICQoLE0eFT5qkkkvSCtLSSm7XkaQKtuODsqIB4gC/jA==");
    }

    @Test
    void secretKeyVectorMatchesPython() {
        String aad = crypto.buildAad(2001, 1, "demo", "01", "v1", CredentialField.SECRET_KEY);
        assertThat(aad).isEqualTo(AAD_PREFIX + "secret_key");

        byte[] encrypted = crypto.encryptWithIv(
                KEY,
                "TEST_SECRET_KEY",
                crypto.buildAadBytes(2001, 1, "demo", "01", "v1", CredentialField.SECRET_KEY),
                HexFormat.of().parseHex("0c0d0e0f1011121314151617")
        );

        assertThat(Base64.getEncoder().encodeToString(encrypted))
                .isEqualTo("DA0ODxAREhMUFRYXzLs6jCAluRBlbxyK2s5/7LAYRO6VwP8rN7X9XQIbUQ==");
    }

    @Test
    void accountNumberVectorMatchesPython() {
        String aad = crypto.buildAad(2001, 1, "demo", "01", "v1", CredentialField.ACCOUNT_NUMBER);
        assertThat(aad).isEqualTo(AAD_PREFIX + "cano_enc");

        byte[] encrypted = crypto.encryptWithIv(
                KEY,
                "01234567",
                crypto.buildAadBytes(2001, 1, "demo", "01", "v1", CredentialField.ACCOUNT_NUMBER),
                HexFormat.of().parseHex("18191a1b1c1d1e1f20212223")
        );

        assertThat(Base64.getEncoder().encodeToString(encrypted))
                .isEqualTo("GBkaGxwdHh8gISIjIy5yI+98U3hDdV2+RAI3NTqOnp4QxFsM");
    }

    @Test
    void rejectsInvalidAesKeyLength() {
        assertThatThrownBy(() -> crypto.encrypt(
                new byte[31], "plaintext", 2001, 1, "demo", "01", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void rejectsInvalidIvLength() {
        assertThatThrownBy(() -> crypto.encryptWithIv(
                KEY, "plaintext", new byte[0], new byte[11]))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void rejectsInvalidAadMetadata() {
        assertThatThrownBy(() -> crypto.buildAad(0, 1, "demo", "01", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.buildAad(1, 0, "demo", "01", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.buildAad(1, 1, "prod", "01", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.buildAad(1, 1, "REAL", "01", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.buildAad(1, 1, "demo", "1", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.buildAad(1, 1, "demo", "abc", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.buildAad(1, 1, "demo", "01", "V1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.buildAad(1, 1, "demo", "01", "v01", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.buildAad(1, 1, "demo", "01", "v1", null))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void rejectsInvalidAccountNumberPlaintext() {
        assertThatThrownBy(() -> crypto.encrypt(
                KEY, "123", 2001, 1, "demo", "01", "v1", CredentialField.ACCOUNT_NUMBER))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.encrypt(
                KEY, "123456789", 2001, 1, "demo", "01", "v1", CredentialField.ACCOUNT_NUMBER))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.encrypt(
                KEY, "1234567a", 2001, 1, "demo", "01", "v1", CredentialField.ACCOUNT_NUMBER))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.encrypt(
                KEY, null, 2001, 1, "demo", "01", "v1", CredentialField.ACCOUNT_NUMBER))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void preservesLeadingZeroInValidAccountNumber() {
        byte[] encrypted = crypto.encrypt(
                KEY,
                "01234567",
                2001,
                1,
                "demo",
                "01",
                "v1",
                CredentialField.ACCOUNT_NUMBER
        );

        assertThat(encrypted).hasSize(36);
    }

    @Test
    void rejectsEmptyAppKeyAndSecretKey() {
        assertThatThrownBy(() -> crypto.encrypt(
                KEY, "", 2001, 1, "demo", "01", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.encrypt(
                KEY, "", 2001, 1, "demo", "01", "v1", CredentialField.SECRET_KEY))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void rejectsCredentialPlaintextOverUtf8Limit() {
        String tooLong = "가".repeat(1366); // 4,098 UTF-8 bytes

        assertThatThrownBy(() -> crypto.encrypt(
                KEY, tooLong, 2001, 1, "demo", "01", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void pythonVectorsDecryptInJava() {
        assertThat(crypto.decrypt(KEY, Base64.getDecoder().decode(
                "AAECAwQFBgcICQoLE0eFT5qkkkvSCtLSSm7XkaQKtuODsqIB4gC/jA=="),
                2001, 1, "demo", "01", "v1", CredentialField.APP_KEY))
                .isEqualTo("TEST_APP_KEY");
        assertThat(crypto.decrypt(KEY, Base64.getDecoder().decode(
                "DA0ODxAREhMUFRYXzLs6jCAluRBlbxyK2s5/7LAYRO6VwP8rN7X9XQIbUQ=="),
                2001, 1, "demo", "01", "v1", CredentialField.SECRET_KEY))
                .isEqualTo("TEST_SECRET_KEY");
        assertThat(crypto.decrypt(KEY, Base64.getDecoder().decode(
                "GBkaGxwdHh8gISIjIy5yI+98U3hDdV2+RAI3NTqOnp4QxFsM"),
                2001, 1, "demo", "01", "v1", CredentialField.ACCOUNT_NUMBER))
                .isEqualTo("01234567");
    }

    @Test
    void rejectsWrongKeyMetadataAndTamperedPayload() {
        byte[] encrypted = Base64.getDecoder().decode(
                "AAECAwQFBgcICQoLE0eFT5qkkkvSCtLSSm7XkaQKtuODsqIB4gC/jA==");
        assertThatThrownBy(() -> crypto.decrypt(new byte[32], encrypted, 2001, 1,
                "demo", "01", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> crypto.decrypt(KEY, encrypted, 2002, 1,
                "demo", "01", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
        byte[] tampered = Arrays.copyOf(encrypted, encrypted.length);
        tampered[tampered.length - 1] ^= 1;
        assertThatThrownBy(() -> crypto.decrypt(KEY, tampered, 2001, 1,
                "demo", "01", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void rejectsTooShortPayload() {
        assertThatThrownBy(() -> crypto.decrypt(KEY, new byte[27], 2001, 1,
                "demo", "01", "v1", CredentialField.APP_KEY))
                .isInstanceOf(IllegalArgumentException.class);
    }
}
