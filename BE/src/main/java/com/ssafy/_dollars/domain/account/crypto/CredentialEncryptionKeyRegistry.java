package com.ssafy._dollars.domain.account.crypto;

import java.util.Arrays;
import java.util.Base64;
import java.util.Collections;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.TreeMap;
import java.util.regex.Pattern;

import org.springframework.stereotype.Component;

@Component
public final class CredentialEncryptionKeyRegistry {

    private static final String CURRENT_KEY_ID_ENV = "APPKEY_ENC_CURRENT_KEY_ID";
    private static final String KEY_ENV_PREFIX = "APPKEY_ENC_KEY_";
    private static final int AES_KEY_LENGTH_BYTES = 32;

    private static final Pattern KEY_ID_PATTERN = Pattern.compile("v[1-9][0-9]{0,30}");
    private static final Pattern KEY_ENV_SUFFIX_PATTERN = Pattern.compile("V[1-9][0-9]{0,30}");

    private final String currentKeyId;
    private final Map<String, byte[]> keys;

    public CredentialEncryptionKeyRegistry() {
        this(System.getenv());
    }

    CredentialEncryptionKeyRegistry(Map<String, String> environment) {
        Objects.requireNonNull(environment, "environment must not be null");

        this.currentKeyId = readCurrentKeyId(environment.get(CURRENT_KEY_ID_ENV));
        Map<String, byte[]> loadedKeys = loadKeys(environment);

        String currentKeyEnvironmentName = keyEnvironmentName(currentKeyId);
        if (!environment.containsKey(currentKeyEnvironmentName)) {
            throw new IllegalStateException(currentKeyEnvironmentName + " is missing");
        }
        if (!loadedKeys.containsKey(currentKeyId)) {
            throw new IllegalStateException(currentKeyEnvironmentName + " is invalid");
        }

        this.keys = Collections.unmodifiableMap(loadedKeys);
    }

    public String currentKeyId() {
        return currentKeyId;
    }

    public byte[] currentKey() {
        return getKey(currentKeyId);
    }

    public byte[] getKey(String keyId) {
        validateKeyId(keyId);
        byte[] key = keys.get(keyId);
        if (key == null) {
            throw new IllegalArgumentException("unknown encryption key id: " + keyId);
        }
        return copy(key);
    }

    private static String readCurrentKeyId(String currentKeyId) {
        if (currentKeyId == null || !KEY_ID_PATTERN.matcher(currentKeyId).matches()) {
            throw new IllegalStateException(CURRENT_KEY_ID_ENV + " is missing or invalid");
        }
        return currentKeyId;
    }

    private static Map<String, byte[]> loadKeys(Map<String, String> environment) {
        Map<String, byte[]> loadedKeys = new TreeMap<>();

        for (Map.Entry<String, String> entry : environment.entrySet()) {
            String environmentName = entry.getKey();
            if (!environmentName.startsWith(KEY_ENV_PREFIX)) {
                continue;
            }

            String suffix = environmentName.substring(KEY_ENV_PREFIX.length());
            if (!KEY_ENV_SUFFIX_PATTERN.matcher(suffix).matches()) {
                throw new IllegalStateException(environmentName + " has an invalid key id suffix");
            }

            String keyId = suffix.toLowerCase(Locale.ROOT);
            byte[] decodedKey = decodeCanonicalKey(environmentName, entry.getValue());
            if (loadedKeys.put(keyId, decodedKey) != null) {
                throw new IllegalStateException("duplicate encryption key id: " + keyId);
            }
        }

        return loadedKeys;
    }

    private static byte[] decodeCanonicalKey(String environmentName, String encodedKey) {
        if (encodedKey == null) {
            throw new IllegalStateException(environmentName + " is missing");
        }

        final byte[] decodedKey;
        try {
            decodedKey = Base64.getDecoder().decode(encodedKey);
        } catch (IllegalArgumentException exception) {
            throw new IllegalStateException(environmentName + " is invalid");
        }

        if (decodedKey.length != AES_KEY_LENGTH_BYTES) {
            throw new IllegalStateException(environmentName + " must decode to 32 bytes");
        }

        String canonicalBase64 = Base64.getEncoder().encodeToString(decodedKey);
        if (!canonicalBase64.equals(encodedKey)) {
            throw new IllegalStateException(environmentName + " must be canonical standard Base64");
        }

        return decodedKey;
    }

    private static String keyEnvironmentName(String keyId) {
        return KEY_ENV_PREFIX + keyId.toUpperCase(Locale.ROOT);
    }

    private static void validateKeyId(String keyId) {
        if (keyId == null || !KEY_ID_PATTERN.matcher(keyId).matches()) {
            throw new IllegalArgumentException("invalid encryption key id");
        }
    }

    private static byte[] copy(byte[] key) {
        return Arrays.copyOf(key, key.length);
    }
}
