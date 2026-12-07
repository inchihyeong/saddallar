package com.ssafy._dollars.domain.account.entity;

import java.util.Arrays;

import com.ssafy._dollars.global.entity.BaseTimeEntity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;

@Entity
@Table(name = "accounts")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class Account extends BaseTimeEntity {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "account_id")
    private Integer accountId;

    @Column(name = "user_id", nullable = false)
    private Long userId;

    @Column(name = "ib_id", nullable = false)
    private Integer ibId;

    @Column(name = "trading_environment", nullable = false, length = 4)
    private String tradingEnvironment;

    @Column(name = "account_product_code", nullable = false, length = 2)
    private String accountProductCode;

    @Column(name = "encrypted_app_key", nullable = false)
    private byte[] encryptedAppKey;

    @Column(name = "encrypted_secret_key", nullable = false)
    private byte[] encryptedSecretKey;

    @Column(name = "encrypted_account_number", nullable = false)
    private byte[] encryptedAccountNumber;

    @Column(name = "encryption_format_version", nullable = false)
    private Short encryptionFormatVersion;

    @Column(name = "encryption_key_id", nullable = false, length = 32)
    private String encryptionKeyId;

    private Account(
            Long userId,
            Integer ibId,
            String tradingEnvironment,
            String accountProductCode,
            byte[] encryptedAppKey,
            byte[] encryptedSecretKey,
            byte[] encryptedAccountNumber,
            Short encryptionFormatVersion,
            String encryptionKeyId
    ) {
        this.userId = userId;
        this.ibId = ibId;
        this.tradingEnvironment = tradingEnvironment;
        this.accountProductCode = accountProductCode;
        this.encryptedAppKey = copy(encryptedAppKey);
        this.encryptedSecretKey = copy(encryptedSecretKey);
        this.encryptedAccountNumber = copy(encryptedAccountNumber);
        this.encryptionFormatVersion = encryptionFormatVersion;
        this.encryptionKeyId = encryptionKeyId;
    }

    public static Account create(
            Long userId,
            Integer ibId,
            String tradingEnvironment,
            String accountProductCode,
            byte[] encryptedAppKey,
            byte[] encryptedSecretKey,
            byte[] encryptedAccountNumber,
            Short encryptionFormatVersion,
            String encryptionKeyId
    ) {
        return new Account(
                userId,
                ibId,
                tradingEnvironment,
                accountProductCode,
                encryptedAppKey,
                encryptedSecretKey,
                encryptedAccountNumber,
                encryptionFormatVersion,
                encryptionKeyId
        );
    }

    public byte[] getEncryptedAppKey() {
        return copy(encryptedAppKey);
    }

    public byte[] getEncryptedSecretKey() {
        return copy(encryptedSecretKey);
    }

    public byte[] getEncryptedAccountNumber() {
        return copy(encryptedAccountNumber);
    }

    private static byte[] copy(byte[] value) {
        return value == null ? null : Arrays.copyOf(value, value.length);
    }
}
