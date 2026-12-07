package com.ssafy._dollars.domain.auth.client;


import com.ssafy._dollars.domain.auth.dto.response.GoogleTokenResponse;
import com.ssafy._dollars.domain.auth.dto.response.GoogleUserInfo;
import com.ssafy._dollars.global.config.GoogleOauthProperties;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.util.MultiValueMap;
import org.springframework.web.client.RestClient;

@Component
public class GoogleOAuthClient {

    private final GoogleOauthProperties props;
    private final RestClient restClient = RestClient.create();

    public GoogleOAuthClient(GoogleOauthProperties props) {
        this.props = props;
    }

    public GoogleTokenResponse getAccessToken(String code) {
        MultiValueMap<String, String> form = new LinkedMultiValueMap<>();
        form.add("code", code);
        form.add("client_id", props.clientId());
        form.add("client_secret", props.clientSecret());
        form.add("redirect_uri", props.redirectUri());
        form.add("grant_type", "authorization_code");

        return restClient.post()
                .uri(props.tokenUri())
                .contentType(MediaType.APPLICATION_FORM_URLENCODED)
                .body(form)
                .retrieve()
                .body(GoogleTokenResponse.class);
    }

    public GoogleUserInfo getUserInfo(String accessToken) {
        return restClient.get()
                .uri(props.userInfoUri())
                .header(HttpHeaders.AUTHORIZATION, "Bearer " + accessToken)
                .retrieve()
                .body(GoogleUserInfo.class);
    }
}