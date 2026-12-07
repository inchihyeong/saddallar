package com.ssafy._dollars.domain.account.crypto;

public enum CredentialField {

    APP_KEY("app_key"),
    SECRET_KEY("secret_key"),
    ACCOUNT_NUMBER("cano_enc");

    private final String aadValue;

    CredentialField(String aadValue) {
        this.aadValue = aadValue;
    }

    public String aadValue() {
        return aadValue;
    }
}
