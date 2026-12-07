package com.ssafy._dollars.domain.order.controller;

import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
import com.ssafy._dollars.domain.order.dto.response.OrderExecutionResponse;
import com.ssafy._dollars.domain.order.dto.response.OrderSnapshotResponse;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.service.OrderApprovalService;
import com.ssafy._dollars.domain.order.service.OrderExecutionService;
import com.ssafy._dollars.domain.order.service.OrderSnapshotService;
import com.ssafy._dollars.domain.user.entity.Role;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import java.nio.charset.StandardCharsets;
import java.util.Date;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

@SpringBootTest
@ActiveProfiles("test")
@AutoConfigureMockMvc
class OrderControllerSecurityTest {

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private JwtProvider jwtProvider;

    @Value("${jwt.secret}")
    private String jwtSecret;

    @MockitoBean
    private OrderApprovalService orderApprovalService;

    @MockitoBean
    private OrderExecutionService orderExecutionService;

    @MockitoBean
    private OrderSnapshotService orderSnapshotService;

    @Test
    void missingJwtReturns401WithoutCallingService() throws Exception {
        mockMvc.perform(post("/api/v1/orders")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"approvalId\":\"approval-1\"}"))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(orderApprovalService);
    }

    @Test
    void invalidJwtReturns401WithoutCallingService() throws Exception {
        mockMvc.perform(post("/api/v1/orders")
                        .header("Authorization", "Bearer invalid-token")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"approvalId\":\"approval-1\"}"))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(orderApprovalService);
    }

    @Test
    void expiredAccessTokenReturns401WithoutCallingService() throws Exception {
        mockMvc.perform(post("/api/v1/orders")
                        .header("Authorization", "Bearer " + expiredAccessToken())
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"approvalId\":\"approval-1\"}"))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(orderApprovalService);
    }

    @Test
    void refreshTokenCannotApproveOrder() throws Exception {
        mockMvc.perform(post("/api/v1/orders")
                        .header("Authorization", "Bearer " + jwtProvider.createRefreshToken(42L))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"approvalId\":\"approval-1\"}"))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(orderApprovalService);
    }

    @Test
    void validAccessTokenUsesJwtSubjectAndReturnsApprovedState() throws Exception {
        given(orderApprovalService.approve(42L, "approval-1"))
                .willReturn(null);
        given(orderExecutionService.execute(42L, "approval-1"))
                .willReturn(executionResponse());

        mockMvc.perform(post("/api/v1/orders")
                        .header("Authorization", "Bearer "
                                + jwtProvider.createAccessToken(42L, Role.USER))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"approvalId\":\"approval-1\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(true))
                .andExpect(jsonPath("$.data.approvalId").value("approval-1"))
                .andExpect(jsonPath("$.data.status").value("SUBMITTED"));

        verify(orderApprovalService).approve(eq(42L), eq("approval-1"));
    }

    @Test
    void bodyUserIdCannotOverrideJwtSubject() throws Exception {
        given(orderApprovalService.approve(42L, "approval-1"))
                .willReturn(null);
        given(orderExecutionService.execute(42L, "approval-1"))
                .willReturn(executionResponse());

        mockMvc.perform(post("/api/v1/orders")
                        .header("Authorization", "Bearer "
                                + jwtProvider.createAccessToken(42L, Role.USER))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"approvalId\":\"approval-1\",\"userId\":999}"))
                .andExpect(status().isOk());

        verify(orderApprovalService).approve(eq(42L), eq("approval-1"));
    }

    @Test
    void rejectWithoutJwtReturns401WithoutCallingService() throws Exception {
        mockMvc.perform(post("/api/v1/orders/approval-1/reject"))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(orderApprovalService, orderExecutionService);
    }

    @Test
    void rejectDeclinesAsJwtSubjectWithoutPlacingOrder() throws Exception {
        mockMvc.perform(post("/api/v1/orders/approval-1/reject")
                        .header("Authorization", "Bearer "
                                + jwtProvider.createAccessToken(42L, Role.USER)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(true));

        verify(orderApprovalService).decline(eq(42L), eq("approval-1"));
        verifyNoInteractions(orderExecutionService);
    }

    @Test
    void statusWithoutJwtReturns401WithoutCallingService() throws Exception {
        mockMvc.perform(get("/api/v1/orders/approval-1/status"))
                .andExpect(status().isUnauthorized());

        verifyNoInteractions(orderSnapshotService);
    }

    @Test
    void authenticatedUserCanReadOwnOrderSnapshot() throws Exception {
        given(orderSnapshotService.getByApprovalId(42L, "approval-1"))
                .willReturn(new OrderSnapshotResponse(
                        12L, "approval-1", OrderStatus.FILLED, 3L,
                        OrderSide.BUY, OrderType.MARKET, 2L, 2L, 0L, null,
                        2374L, new java.math.BigDecimal("1187.0000"),
                        null, null, null
                ));

        mockMvc.perform(get("/api/v1/orders/approval-1/status")
                        .header("Authorization", "Bearer "
                                + jwtProvider.createAccessToken(42L, Role.USER)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.approvalId").value("approval-1"))
                .andExpect(jsonPath("$.data.status").value("FILLED"))
                .andExpect(jsonPath("$.data.stateVersion").value(3));

        verify(orderSnapshotService).getByApprovalId(42L, "approval-1");
    }

    private OrderExecutionResponse executionResponse() {
        return new OrderExecutionResponse(
                "approval-1",
                "execution-1",
                com.ssafy._dollars.domain.order.entity.OrderExecutionStatus.SUBMITTED,
                "broker-order-1",
                null
        );
    }

    private String expiredAccessToken() {
        byte[] secret = jwtSecret.getBytes(StandardCharsets.UTF_8);
        Date issuedAt = new Date(System.currentTimeMillis() - 120_000);
        Date expiration = new Date(System.currentTimeMillis() - 60_000);
        return Jwts.builder()
                .subject("42")
                .id("expired-order-approval-test")
                .claim("role", "USER")
                .claim("type", "access")
                .issuedAt(issuedAt)
                .expiration(expiration)
                .signWith(Keys.hmacShaKeyFor(secret))
                .compact();
    }
}
