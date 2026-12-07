package com.ssafy._dollars.domain.account.crypto;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.Base64;
import java.util.HashMap;
import java.util.Map;

import org.junit.jupiter.api.Test;

class CredentialEncryptionKeyRegistryTest {

    private static final String KEY_V1 = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=";
    private static final String KEY_V2 = "ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8=";

    @Test
    void loadsCurrentKeyAndSupportsMultipleVersions() {
        CredentialEncryptionKeyRegistry registry = new CredentialEncryptionKeyRegistry(environment(
                "v2", KEY_V1, KEY_V2
        ));

        assertThat(registry.currentKeyId()).isEqualTo("v2");
        assertThat(registry.currentKey()).containsExactly(Base64.getDecoder().decode(KEY_V2));
        assertThat(registry.getKey("v1")).containsExactly(Base64.getDecoder().decode(KEY_V1));
    }

    @Test
    void rejectsInvalidCurrentKeyId() {
        for (String invalidKeyId : new String[]{null, "", "V1", "v01", "v0", " v1", "v1 "}) {
            Map<String, String> environment = environment("v1", KEY_V1, null);
            environment.put("APPKEY_ENC_CURRENT_KEY_ID", invalidKeyId);

            assertThatThrownBy(() -> new CredentialEncryptionKeyRegistry(environment))
                    .isInstanceOf(IllegalStateException.class);
        }
    }

    @Test
    void rejectsMissingCurrentKey() {
        Map<String, String> environment = new HashMap<>();
        environment.put("APPKEY_ENC_CURRENT_KEY_ID", "v1");

        assertThatThrownBy(() -> new CredentialEncryptionKeyRegistry(environment))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("APPKEY_ENC_KEY_V1");
    }

    @Test
    void rejectsMalformedBase64() {
        assertInvalidKeyValue("!!!!");
    }

    @Test
    void rejectsWrongKeyLength() {
        assertInvalidKeyValue(Base64.getEncoder().encodeToString(new byte[16]));
        assertInvalidKeyValue(Base64.getEncoder().encodeToString(new byte[31]));
        assertInvalidKeyValue(Base64.getEncoder().encodeToString(new byte[33]));
    }

    @Test
    void rejectsNonCanonicalBase64() {
        assertInvalidKeyValue(KEY_V1.substring(0, KEY_V1.length() - 1));
        assertInvalidKeyValue(KEY_V1 + "\n");
        assertInvalidKeyValue(" " + KEY_V1);
    }

    @Test
    void returnsDefensiveCopies() {
        CredentialEncryptionKeyRegistry registry = new CredentialEncryptionKeyRegistry(
                environment("v1", KEY_V1, null)
        );

        byte[] first = registry.currentKey();
        first[0] ^= 0x01;

        byte[] second = registry.currentKey();

        assertThat(second).containsExactly(Base64.getDecoder().decode(KEY_V1));
        assertThat(second).isNotSameAs(first);
    }

    @Test
    void rejectsUnknownKeyIdWithoutFallback() {
        CredentialEncryptionKeyRegistry registry = new CredentialEncryptionKeyRegistry(
                environment("v1", KEY_V1, null)
        );

        assertThatThrownBy(() -> registry.getKey("v999"))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("v999");
    }

    @Test
    void rejectsInvalidDiscoveredKeyEnvironmentName() {
        Map<String, String> environment = environment("v1", KEY_V1, null);
        environment.put("APPKEY_ENC_KEY_V01", KEY_V1);

        assertThatThrownBy(() -> new CredentialEncryptionKeyRegistry(environment))
                .isInstanceOf(IllegalStateException.class);
    }

    private static void assertInvalidKeyValue(String value) {
        assertThatThrownBy(() -> new CredentialEncryptionKeyRegistry(environment("v1", value, null)))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("APPKEY_ENC_KEY_V1");
    }

    private static Map<String, String> environment(String currentKeyId, String keyV1, String keyV2) {
        Map<String, String> environment = new HashMap<>();
        environment.put("APPKEY_ENC_CURRENT_KEY_ID", currentKeyId);
        if (keyV1 != null) {
            environment.put("APPKEY_ENC_KEY_V1", keyV1);
        }
        if (keyV2 != null) {
            environment.put("APPKEY_ENC_KEY_V2", keyV2);
        }
        return environment;
    }
}
