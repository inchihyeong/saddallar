package com.ssafy._dollars.domain.account.crypto;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.SecureRandom;

import javax.crypto.Cipher;
import javax.crypto.AEADBadTagException;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

import org.springframework.stereotype.Component;

/**
 * AES-256-GCM encryption for KIS credential values.
 *
 * <p>The returned value is stored as {@code IV || ciphertext || tag}.</p>
 */
@Component
public final class KisCredentialCrypto {

    private static final String AES_TRANSFORMATION = "AES/GCM/NoPadding";
    private static final String AES_ALGORITHM = "AES";
    private static final int AES_KEY_LENGTH_BYTES = 32;
    private static final int GCM_IV_LENGTH_BYTES = 12;
    private static final int GCM_TAG_LENGTH_BITS = 128;
    private static final int MAX_CREDENTIAL_PLAINTEXT_BYTES = 4096;
    private static final String AAD_PREFIX = "kis-credentials|1|";

    private static final String ENVIRONMENT_REAL = "real";
    private static final String ENVIRONMENT_DEMO = "demo";

    private final SecureRandom secureRandom = new SecureRandom();

    /**
     * Builds the UTF-8 AAD contract shared with the Python MCP.
     */
    public String buildAad(
            long userId,
            int ibId,
            String tradingEnvironment,
            String accountProductCode,
            String encryptionKeyId,
            CredentialField field
    ) {
        validateMetadata(userId, ibId, tradingEnvironment, accountProductCode, encryptionKeyId, field);
        return AAD_PREFIX
                + userId + '|'
                + ibId + '|'
                + tradingEnvironment + '|'
                + accountProductCode + '|'
                + encryptionKeyId + '|'
                + field.aadValue();
    }

    /**
     * Builds the same AAD contract encoded as UTF-8 bytes for Cipher.updateAAD.
     */
    public byte[] buildAadBytes(
            long userId,
            int ibId,
            String tradingEnvironment,
            String accountProductCode,
            String encryptionKeyId,
            CredentialField field
    ) {
        return buildAad(userId, ibId, tradingEnvironment, accountProductCode, encryptionKeyId, field)
                .getBytes(StandardCharsets.UTF_8);
    }

    /**
     * Encrypts UTF-8 plaintext using the canonical AAD for the credential field
     * and a fresh cryptographically secure IV.
     */
    public byte[] encrypt(
            byte[] key,
            String plaintext,
            long userId,
            int ibId,
            String tradingEnvironment,
            String accountProductCode,
            String encryptionKeyId,
            CredentialField field
    ) {
        validatePlaintext(plaintext, field);
        byte[] aad = buildAadBytes(
                userId,
                ibId,
                tradingEnvironment,
                accountProductCode,
                encryptionKeyId,
                field
        );
        byte[] iv = new byte[GCM_IV_LENGTH_BYTES];
        secureRandom.nextBytes(iv);
        return encryptWithIv(key, plaintext, aad, iv);
    }

    /**
     * Test-vector-only encryption path. It is package-private so production callers
     * outside this crypto package cannot provide a fixed IV.
     */
    byte[] encryptWithIv(byte[] key, String plaintext, byte[] aad, byte[] iv) {
        validateKey(key);
        if (plaintext == null) {
            throw new IllegalArgumentException("plaintext must not be null");
        }
        if (aad == null) {
            throw new IllegalArgumentException("aad must not be null");
        }
        if (iv == null || iv.length != GCM_IV_LENGTH_BYTES) {
            throw new IllegalArgumentException("iv must be exactly 12 bytes");
        }

        try {
            Cipher cipher = Cipher.getInstance(AES_TRANSFORMATION);
            cipher.init(
                    Cipher.ENCRYPT_MODE,
                    new SecretKeySpec(key, AES_ALGORITHM),
                    new GCMParameterSpec(GCM_TAG_LENGTH_BITS, iv)
            );
            cipher.updateAAD(aad);
            byte[] ciphertextAndTag = cipher.doFinal(plaintext.getBytes(StandardCharsets.UTF_8));

            byte[] stored = new byte[iv.length + ciphertextAndTag.length];
            System.arraycopy(iv, 0, stored, 0, iv.length);
            System.arraycopy(ciphertextAndTag, 0, stored, iv.length, ciphertextAndTag.length);
            return stored;
        } catch (GeneralSecurityException exception) {
            throw new IllegalStateException("AES-GCM encryption failed", exception);
        }
    }

    /**
     * Decrypts a stored {@code IV || ciphertext || tag} value using the canonical
     * AAD for the credential field.
     */
    public String decrypt(
            byte[] key,
            byte[] stored,
            long userId,
            int ibId,
            String tradingEnvironment,
            String accountProductCode,
            String encryptionKeyId,
            CredentialField field
    ) {
        validateKey(key);
        if (stored == null || stored.length < GCM_IV_LENGTH_BYTES + (GCM_TAG_LENGTH_BITS / 8)) {
            throw new IllegalArgumentException("encrypted credential payload is too short");
        }

        byte[] aad = buildAadBytes(
                userId,
                ibId,
                tradingEnvironment,
                accountProductCode,
                encryptionKeyId,
                field
        );
        byte[] iv = java.util.Arrays.copyOf(stored, GCM_IV_LENGTH_BYTES);
        byte[] ciphertextAndTag = java.util.Arrays.copyOfRange(stored, GCM_IV_LENGTH_BYTES, stored.length);

        try {
            Cipher cipher = Cipher.getInstance(AES_TRANSFORMATION);
            cipher.init(
                    Cipher.DECRYPT_MODE,
                    new SecretKeySpec(key, AES_ALGORITHM),
                    new GCMParameterSpec(GCM_TAG_LENGTH_BITS, iv)
            );
            cipher.updateAAD(aad);
            String plaintext = new String(cipher.doFinal(ciphertextAndTag), StandardCharsets.UTF_8);
            validatePlaintext(plaintext, field);
            return plaintext;
        } catch (AEADBadTagException exception) {
            throw new IllegalArgumentException("encrypted credential authentication failed");
        } catch (GeneralSecurityException exception) {
            throw new IllegalStateException("AES-GCM decryption failed", exception);
        }
    }

    private static void validateKey(byte[] key) {
        if (key == null || key.length != AES_KEY_LENGTH_BYTES) {
            throw new IllegalArgumentException("AES key must be exactly 32 bytes");
        }
    }

    private static void validatePlaintext(String plaintext, CredentialField field) {
        if (plaintext == null) {
            throw new IllegalArgumentException("credential plaintext must not be null");
        }
        if (field == null) {
            throw new IllegalArgumentException("credential field must not be null");
        }

        switch (field) {
            case ACCOUNT_NUMBER -> {
                if (!plaintext.matches("[0-9]{8}")) {
                    throw new IllegalArgumentException("account number must contain exactly 8 ASCII digits");
                }
            }
            case APP_KEY, SECRET_KEY -> {
                int plaintextBytes = plaintext.getBytes(StandardCharsets.UTF_8).length;
                if (plaintextBytes < 1 || plaintextBytes > MAX_CREDENTIAL_PLAINTEXT_BYTES) {
                    throw new IllegalArgumentException("credential must be between 1 and 4096 UTF-8 bytes");
                }
            }
        }
    }

    private static void validateMetadata(
            long userId,
            int ibId,
            String tradingEnvironment,
            String accountProductCode,
            String encryptionKeyId,
            CredentialField field
    ) {
        if (userId <= 0) {
            throw new IllegalArgumentException("userId must be positive");
        }
        if (ibId <= 0) {
            throw new IllegalArgumentException("ibId must be positive");
        }
        if (!ENVIRONMENT_REAL.equals(tradingEnvironment) && !ENVIRONMENT_DEMO.equals(tradingEnvironment)) {
            throw new IllegalArgumentException("trading environment must be real or demo");
        }
        if (accountProductCode == null || !accountProductCode.matches("[0-9]{2}")) {
            throw new IllegalArgumentException("account product code must contain exactly 2 ASCII digits");
        }
        if (encryptionKeyId == null || !encryptionKeyId.matches("v[1-9][0-9]{0,30}")) {
            throw new IllegalArgumentException("encryption key id has an invalid format");
        }
        if (field == null) {
            throw new IllegalArgumentException("credential field must not be null");
        }
    }
}
