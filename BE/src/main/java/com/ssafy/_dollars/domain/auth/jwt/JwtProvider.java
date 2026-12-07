package com.ssafy._dollars.domain.auth.jwt;


import com.ssafy._dollars.domain.user.entity.Role;
import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.HttpHeaders;
import org.springframework.stereotype.Component;

import javax.crypto.SecretKey;
import java.nio.charset.StandardCharsets;
import java.util.Date;
import java.util.UUID;

@Component
public class JwtProvider {

    private static final String CLAIM_ROLE = "role";
    private static final String CLAIM_TYPE = "type";
    private static final String TYPE_ACCESS = "access";
    private static final String TYPE_REFRESH = "refresh";
    private static final String BEARER = "Bearer ";


    private final SecretKey key;
    private final long accessExpMs;
    private final long refreshExpMs;

    public JwtProvider(JwtProperties props) {
        this.key = Keys.hmacShaKeyFor(props.secret().getBytes(StandardCharsets.UTF_8));
        this.accessExpMs = props.accessExpMs();
        this.refreshExpMs = props.refreshExpMs();
    }

//    엑세스 토큰 생성 메서드
    public String createAccessToken(Long userId, Role role){
        Date now = new Date();
        return Jwts.builder()
                .subject(String.valueOf(userId))
                .id(UUID.randomUUID().toString())
                .claim(CLAIM_ROLE, role.name())
                .claim(CLAIM_TYPE, TYPE_ACCESS)
                .issuedAt(now)
                .expiration(new Date(now.getTime() + accessExpMs))
                .signWith(key)
                .compact();
    }

//    리프레쉬 토큰 생성 메서드 (role 은 재발급 시 DB 에서 다시 읽으므로 넣지 않음)
    public String createRefreshToken(Long userId){
        Date now = new Date();
        return Jwts.builder()
                .subject(String.valueOf(userId))
                .id(UUID.randomUUID().toString())
                .claim(CLAIM_TYPE, TYPE_REFRESH)
                .issuedAt(now)
                .expiration(new Date(now.getTime() + refreshExpMs))
                .signWith(key)
                .compact();
    }

//    파싱 메서드
    public Claims parse(String token){
        return Jwts.parser()
                .verifyWith(key)
                .build()
                .parseSignedClaims(token)
                .getPayload();
    }

    public String resolveToken(HttpServletRequest servletRequest){
        String header = servletRequest.getHeader(HttpHeaders.AUTHORIZATION);
        if(header != null && header.startsWith(BEARER)){
            return header.substring(BEARER.length());
        }
        return null;
    }

//    검증 메서드(valid access, valid refresh)
    public boolean validAccess(String token){
        try{
            return TYPE_ACCESS.equals(parse(token).get(CLAIM_TYPE, String.class));
        } catch(JwtException | IllegalArgumentException e){
            return false;
        }
    }
    public boolean validRefresh(String token){
        try{
            return TYPE_REFRESH.equals(parse(token).get(CLAIM_TYPE, String.class));
        } catch(JwtException | IllegalArgumentException e){
            return false;
        }
    }
//    claim get 메서드 userId, role, refreshExpMs
    public Long getUserId(Claims claims){
        return Long.parseLong(claims.getSubject());
    }

    public Role getRole(Claims claims){
        return Role.valueOf(claims.get(CLAIM_ROLE, String.class));
    }

    public long getRefreshExpMs(){
        return refreshExpMs;
    }
}
