package vn.greenmart.sales.controller;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.security.autoconfigure.SecurityAutoConfiguration;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.test.context.ContextConfiguration;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import vn.greenmart.common.config.WebMvcConfig;
import vn.greenmart.common.exception.GlobalExceptionHandler;
import vn.greenmart.sales.domain.OrderStatus;
import vn.greenmart.sales.domain.PaymentMethod;
import vn.greenmart.sales.domain.PaymentSimulation;
import vn.greenmart.sales.dto.*;
import vn.greenmart.sales.service.PosIdempotencyService;
import vn.greenmart.sales.service.PosOrderService;
import vn.greenmart.sales.service.QuoteService;

import java.time.Instant;
import java.util.Collections;
import java.util.List;
import java.util.UUID;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@WebMvcTest(controllers = OrderController.class, excludeAutoConfiguration = {SecurityAutoConfiguration.class,
        org.springframework.boot.security.autoconfigure.UserDetailsServiceAutoConfiguration.class})
@AutoConfigureMockMvc(addFilters = false)
@ContextConfiguration(classes = {
    OrderController.class,
    GlobalExceptionHandler.class
})
@Import(WebMvcConfig.class)
@DisplayName("OrderController - WebMvc Tests")
class OrderControllerTest {

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @MockitoBean
    private QuoteService quoteService;

    @MockitoBean
    private PosOrderService posOrderService;

    @MockitoBean
    private PosIdempotencyService posIdempotencyService;

    @Test
    @DisplayName("POST /api/v1/orders/quote thành công trả về HTTP 200")
    void testQuoteOrder_Success_Returns200() throws Exception {
        QuoteRequest request = new QuoteRequest(
                1L,
                125L,
                List.of(new OrderLineRequest(101L, 1)),
                null
        );

        Quote mockQuote = new Quote(
                1L,
                125L,
                Collections.emptyList(),
                null,
                180000L,
                15000L,
                0L,
                0L,
                15000L,
                165000L,
                true
        );

        when(quoteService.calculateQuote(any(QuoteRequest.class))).thenReturn(mockQuote);

        mockMvc.perform(post("/api/v1/orders/quote")
                .contentType(MediaType.APPLICATION_JSON)
                .content(objectMapper.writeValueAsString(request)))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.subtotal").value(180000))
            .andExpect(jsonPath("$.total").value(165000))
            .andExpect(jsonPath("$.canComplete").value(true));
    }

    @Test
    @DisplayName("POST /api/v1/orders/quote thiếu branchId trả về HTTP 400")
    void testQuoteOrder_MissingBranchId_Returns400() throws Exception {
        QuoteRequest request = new QuoteRequest(
                null,
                125L,
                List.of(new OrderLineRequest(101L, 1)),
                null
        );

        mockMvc.perform(post("/api/v1/orders/quote")
                .contentType(MediaType.APPLICATION_JSON)
                .content(objectMapper.writeValueAsString(request)))
            .andExpect(status().isBadRequest())
            .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"));
    }

    @Test
    @DisplayName("POST /api/v1/orders/pos lần đầu thành công -> Trả về HTTP 201 Created")
    void testCreatePosOrder_Success_Returns201() throws Exception {
        String key = UUID.randomUUID().toString();
        PosOrderRequest request = new PosOrderRequest(
                1L, null,
                List.of(new OrderLineRequest(101L, 1)),
                null,
                new PaymentRequest(PaymentMethod.CASH, 200000L, PaymentSimulation.SUCCESS),
                180000L
        );

        OrderResponse mockRes = new OrderResponse(
                500L, "POS-GM001-20261105-0042", "POS", null,
                new BranchRef(1L, "GM-001", "GreenMart Q1"), null,
                OrderStatus.COMPLETED, 1, 180000L,
                Instant.now(), Instant.now(), null,
                Collections.emptyList(), null, null,
                180000L, 0L, 0L, 0L, 0L, 0L,
                Collections.emptyList(), null, null, null
        );

        when(posIdempotencyService.execute(eq(key), any(), any()))
                .thenReturn(new IdempotencyResult(true, mockRes));

        mockMvc.perform(post("/api/v1/orders/pos")
                .header("Idempotency-Key", key)
                .contentType(MediaType.APPLICATION_JSON)
                .content(objectMapper.writeValueAsString(request)))
            .andExpect(status().isCreated())
            .andExpect(jsonPath("$.id").value(500))
            .andExpect(jsonPath("$.code").value("POS-GM001-20261105-0042"))
            .andExpect(jsonPath("$.status").value("COMPLETED"));
    }

    @Test
    @DisplayName("POST /api/v1/orders/pos gửi lại cùng Idempotency-Key trong 24h -> Trả về HTTP 200 OK")
    void testCreatePosOrder_DuplicateKey_Returns200() throws Exception {
        String key = UUID.randomUUID().toString();
        PosOrderRequest request = new PosOrderRequest(
                1L, null,
                List.of(new OrderLineRequest(101L, 1)),
                null,
                new PaymentRequest(PaymentMethod.CASH, 200000L, PaymentSimulation.SUCCESS),
                180000L
        );

        OrderResponse mockRes = new OrderResponse(
                500L, "POS-GM001-20261105-0042", "POS", null,
                new BranchRef(1L, "GM-001", "GreenMart Q1"), null,
                OrderStatus.COMPLETED, 1, 180000L,
                Instant.now(), Instant.now(), null,
                Collections.emptyList(), null, null,
                180000L, 0L, 0L, 0L, 0L, 0L,
                Collections.emptyList(), null, null, null
        );

        when(posIdempotencyService.execute(eq(key), any(), any()))
                .thenReturn(new IdempotencyResult(false, mockRes));

        mockMvc.perform(post("/api/v1/orders/pos")
                .header("Idempotency-Key", key)
                .contentType(MediaType.APPLICATION_JSON)
                .content(objectMapper.writeValueAsString(request)))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.id").value(500))
            .andExpect(jsonPath("$.code").value("POS-GM001-20261105-0042"));
    }

    @Test
    @DisplayName("POST /api/v1/orders/pos thiếu Idempotency-Key trả về HTTP 400")
    void testCreatePosOrder_MissingIdempotencyKey_Returns400() throws Exception {
        PosOrderRequest request = new PosOrderRequest(
                1L, null,
                List.of(new OrderLineRequest(101L, 1)),
                null,
                new PaymentRequest(PaymentMethod.CASH, 200000L, PaymentSimulation.SUCCESS),
                180000L
        );

        mockMvc.perform(post("/api/v1/orders/pos")
                .contentType(MediaType.APPLICATION_JSON)
                .content(objectMapper.writeValueAsString(request)))
            .andExpect(status().isBadRequest());
    }

    @Test
    @DisplayName("POST /api/v1/orders/pos gửi simulate sai giá trị -> trả về HTTP 400 VALIDATION_ERROR")
    void testCreatePosOrder_InvalidSimulate_Returns400() throws Exception {
        String invalidJson = """
            {
              "branchId": 1,
              "items": [{"productId": 101, "quantity": 1}],
              "payment": {
                "method": "CARD",
                "simulate": "INVALID_VALUE"
              },
              "expectedTotal": 180000
            }
            """;

        mockMvc.perform(post("/api/v1/orders/pos")
                .header("Idempotency-Key", UUID.randomUUID().toString())
                .contentType(MediaType.APPLICATION_JSON)
                .content(invalidJson))
            .andExpect(status().isBadRequest())
            .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"));
    }


    @Test
    @DisplayName("POST /api/v1/orders/quote gửi items chứa phần tử null -> trả về HTTP 400 VALIDATION_ERROR (#316)")
    void testQuoteOrder_NullItemInList_Returns400ValidationError() throws Exception {
        String invalidJson = """
            {
              "branchId": 1,
              "items": [null]
            }
            """;

        mockMvc.perform(post("/api/v1/orders/quote")
                .contentType(MediaType.APPLICATION_JSON)
                .content(invalidJson))
            .andExpect(status().isBadRequest())
            .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"));
    }

    @Test
    @DisplayName("POST /api/v1/orders/pos gửi items chứa phần tử null -> trả về HTTP 400 VALIDATION_ERROR (#316)")
    void testCreatePosOrder_NullItemInList_Returns400ValidationError() throws Exception {
        String invalidJson = """
            {
              "branchId": 1,
              "items": [null],
              "payment": {
                "method": "CASH",
                "cashReceived": 100000,
                "simulate": "SUCCESS"
              },
              "expectedTotal": 100000
            }
            """;

        mockMvc.perform(post("/api/v1/orders/pos")
                .header("Idempotency-Key", UUID.randomUUID().toString())
                .contentType(MediaType.APPLICATION_JSON)
                .content(invalidJson))
            .andExpect(status().isBadRequest())
            .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"));
    }
}
