package vn.greenmart.reporting;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import vn.greenmart.inventory.PostgresTestImage;

import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.util.stream.StreamSupport;

import static org.hamcrest.Matchers.*;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.user;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;
import vn.greenmart.reporting.repository.ReportQueryRepository;

@SpringBootTest(properties = {
        "spring.autoconfigure.exclude=org.springframework.boot.data.redis.autoconfigure.RedisAutoConfiguration,"
                + "org.springframework.boot.amqp.autoconfigure.RabbitAutoConfiguration",
        "management.endpoint.health.group.readiness.include=readinessState,db"
})
@AutoConfigureMockMvc
@Testcontainers
class ReportApiIntegrationTest {

    @Container
    static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>(PostgresTestImage.IMAGE);

    @DynamicPropertySource
    static void database(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", POSTGRES::getJdbcUrl);
        registry.add("spring.datasource.username", POSTGRES::getUsername);
        registry.add("spring.datasource.password", POSTGRES::getPassword);
        registry.add("spring.flyway.placeholders.forecast_user", () -> "forecast_ro");
    }

    @Autowired MockMvc mvc;
    @Autowired JdbcTemplate jdbc;
    @Autowired ObjectMapper mapper;

    @BeforeEach
    void setupFixtures() {
        jdbc.execute("TRUNCATE branch, category, app_user CASCADE");

        // Branches
        jdbc.update("INSERT INTO branch(id, code, name) VALUES (1, 'B01', 'Chi nhánh 1'), (2, 'B02', 'Chi nhánh 2')");

        // Category & Products
        jdbc.update("INSERT INTO category(id, name) VALUES (1, 'Thực phẩm')");
        jdbc.update("INSERT INTO product(id, sku, name, unit, category_id, sale_price, cost_price, is_active) VALUES "
                + "(1, 'SKU-01', 'Sản phẩm 1', 'cái', 1, 100000, 50000, true),"
                + "(2, 'SKU-02', 'Sản phẩm 2', 'cái', 1, 50000, 25000, true),"
                + "(3, 'SKU-03', 'Sản phẩm 3', 'cái', 1, 20000, 10000, true),"
                + "(4, 'SKU-04', 'Sản phẩm 4', 'cái', 1, 10000, 5000, true)");

        // Users
        jdbc.update("INSERT INTO app_user(id, username, password_hash, full_name, role) VALUES "
                + "(10, 'owner', 'hash', 'Chủ Chuỗi', 'OWNER'),"
                + "(11, 'manager1', 'hash', 'Quản Lý CN1', 'BRANCH_MANAGER'),"
                + "(12, 'manager2', 'hash', 'Quản Lý CN2', 'BRANCH_MANAGER'),"
                + "(13, 'cashier', 'hash', 'Thu Ngân', 'CASHIER')");

        // Branch mapping for manager 1 (branch 1) & manager 2 (branch 2)
        jdbc.update("INSERT INTO user_branch(user_id, branch_id) VALUES (11, 1), (12, 2)");

        // Sales Channel
        jdbc.update("INSERT INTO sales_channel(id, code, name) VALUES (1, 'POS', 'Bán tại quầy'), (2, 'WEB', 'Website')");
    }

    @Test
    @DisplayName("AC-1: Báo cáo doanh thu tính theo ngày hoàn tất, trừ trả hàng theo ngày trả (BR-18)")
    void shouldCalculateRevenueAccordingToBR18() throws Exception {
        // Đơn 1: CN 1, COMPLETED ngày 2026-11-01, total 500.000
        jdbc.update("INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total, created_at, completed_at) VALUES "
                + "(101, 'ORD-101', 1, 1, 'COMPLETED', 500000, 0, 500000, '2026-11-01T08:00:00+07:00', '2026-11-01T09:00:00+07:00')");
        jdbc.update("INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total) VALUES "
                + "(1001, 101, 1, 5, 100000, 0, 500000)");

        // Đơn 2: CN 1, COMPLETED ngày 2026-11-01, total 300.000
        jdbc.update("INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total, created_at, completed_at) VALUES "
                + "(102, 'ORD-102', 1, 1, 'COMPLETED', 300000, 0, 300000, '2026-11-01T10:00:00+07:00', '2026-11-01T11:00:00+07:00')");
        jdbc.update("INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total) VALUES "
                + "(1002, 102, 2, 6, 50000, 0, 300000)");

        // Đơn 3: CANCELLED ngày 2026-11-02 -> BR-18: Không được tính!
        jdbc.update("INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total, created_at, completed_at) VALUES "
                + "(103, 'ORD-103', 1, 1, 'CANCELLED', 400000, 0, 400000, '2026-11-02T08:00:00+07:00', '2026-11-02T09:00:00+07:00')");

        // Đơn 4: CN 1, COMPLETED ngày 2026-11-03, total 200.000
        jdbc.update("INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total, created_at, completed_at) VALUES "
                + "(104, 'ORD-104', 1, 1, 'COMPLETED', 200000, 0, 200000, '2026-11-03T08:00:00+07:00', '2026-11-03T09:00:00+07:00')");
        jdbc.update("INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total) VALUES "
                + "(1004, 104, 2, 4, 50000, 0, 200000)");

        // Trả hàng 1: trả đơn 101, duyệt ngày 2026-11-03, refund 100.000 -> trừ vào ngày trả (BR-18)
        jdbc.update("INSERT INTO return_document(id, code, order_id, branch_id, reason, refund_amount, status, created_by, approved_by, created_at, approved_at) VALUES "
                + "(201, 'RET-201', 101, 1, 'Hàng lỗi', 100000, 'APPROVED', 11, 10, '2026-11-02T10:00:00+07:00', '2026-11-03T14:00:00+07:00')");
        jdbc.update("INSERT INTO return_item(id, return_id, order_item_id, quantity, condition) VALUES "
                + "(2001, 201, 1001, 1, 'DAMAGED')");

        // Trả hàng 2: DRAFT (chưa duyệt) -> không được tính
        jdbc.update("INSERT INTO return_document(id, code, order_id, branch_id, reason, refund_amount, status, created_by, created_at) VALUES "
                + "(202, 'RET-202', 102, 1, 'Khách đổi ý', 50000, 'DRAFT', 11, '2026-11-03T15:00:00+07:00')");

        mvc.perform(get("/api/v1/reports/revenue")
                        .with(user("10").roles("OWNER"))
                        .param("from", "2026-11-01")
                        .param("to", "2026-11-03")
                        .param("groupBy", "day")
                        .contentType(MediaType.APPLICATION_JSON))
                .andExpect(status().isOk())
                // Summary
                .andExpect(jsonPath("$.summary.totalGrossRevenue").value(1000000))
                .andExpect(jsonPath("$.summary.totalReturnAmount").value(100000))
                .andExpect(jsonPath("$.summary.totalNetRevenue").value(900000))
                .andExpect(jsonPath("$.summary.totalOrders").value(3))
                .andExpect(jsonPath("$.summary.totalReturns").value(1))
                // Point 1: 2026-11-01
                .andExpect(jsonPath("$.points[0].date").value("2026-11-01"))
                .andExpect(jsonPath("$.points[0].grossRevenue").value(800000))
                .andExpect(jsonPath("$.points[0].returnAmount").value(0))
                .andExpect(jsonPath("$.points[0].revenue").value(800000))
                .andExpect(jsonPath("$.points[0].orderCount").value(2))
                .andExpect(jsonPath("$.points[0].returnCount").value(0))
                // Point 2: 2026-11-02 (zero-fill)
                .andExpect(jsonPath("$.points[1].date").value("2026-11-02"))
                .andExpect(jsonPath("$.points[1].grossRevenue").value(0))
                .andExpect(jsonPath("$.points[1].returnAmount").value(0))
                .andExpect(jsonPath("$.points[1].revenue").value(0))
                // Point 3: 2026-11-03
                .andExpect(jsonPath("$.points[2].date").value("2026-11-03"))
                .andExpect(jsonPath("$.points[2].grossRevenue").value(200000))
                .andExpect(jsonPath("$.points[2].returnAmount").value(100000))
                .andExpect(jsonPath("$.points[2].revenue").value(100000))
                .andExpect(jsonPath("$.points[2].orderCount").value(1))
                .andExpect(jsonPath("$.points[2].returnCount").value(1));
    }

    @Test
    @DisplayName("AC-2: Top sản phẩm bán chạy và bán chậm theo số lượng ròng (DASH-02)")
    void shouldReturnTopSellingAndSlowSellingProductsByNetQuantity() throws Exception {
        // Đơn hoàn tất trong tháng 11/2026
        jdbc.update("INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total, created_at, completed_at) VALUES "
                + "(110, 'ORD-110', 1, 1, 'COMPLETED', 1000000, 0, 1000000, '2026-11-05T08:00:00+07:00', '2026-11-05T09:00:00+07:00')");

        // P1: bán 10
        jdbc.update("INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total) VALUES "
                + "(1101, 110, 1, 10, 100000, 0, 1000000)");

        // P2: bán 25
        jdbc.update("INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total, created_at, completed_at) VALUES "
                + "(111, 'ORD-111', 1, 1, 'COMPLETED', 1250000, 0, 1250000, '2026-11-06T08:00:00+07:00', '2026-11-06T09:00:00+07:00')");
        jdbc.update("INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total) VALUES "
                + "(1102, 111, 2, 25, 50000, 0, 1250000)");

        // P3: bán 5
        jdbc.update("INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total, created_at, completed_at) VALUES "
                + "(112, 'ORD-112', 1, 1, 'COMPLETED', 100000, 0, 100000, '2026-11-07T08:00:00+07:00', '2026-11-07T09:00:00+07:00')");
        jdbc.update("INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total) VALUES "
                + "(1103, 112, 3, 5, 20000, 0, 100000)");

        // P4: Không bán được cái nào -> net_quantity = 0

        // Trả hàng: Trả 2 cái P1 (duyệt ngày 10/11/2026) -> netQuantity P1 = 10 - 2 = 8
        jdbc.update("INSERT INTO return_document(id, code, order_id, branch_id, reason, refund_amount, status, created_by, approved_by, created_at, approved_at) VALUES "
                + "(210, 'RET-210', 110, 1, 'Lỗi', 200000, 'APPROVED', 11, 10, '2026-11-09T10:00:00+07:00', '2026-11-10T11:00:00+07:00')");
        jdbc.update("INSERT INTO return_item(id, return_id, order_item_id, quantity, condition) VALUES "
                + "(2101, 210, 1101, 2, 'DAMAGED')");

        mvc.perform(get("/api/v1/reports/top-products")
                        .with(user("10").roles("OWNER"))
                        .param("month", "2026-11")
                        .param("limit", "2")
                        .contentType(MediaType.APPLICATION_JSON))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.period.from").value("2026-11-01"))
                .andExpect(jsonPath("$.period.to").value("2026-11-30"))
                // Top Selling (limit 2): P2 (net 25), P1 (net 8)
                .andExpect(jsonPath("$.topSelling", hasSize(2)))
                .andExpect(jsonPath("$.topSelling[0].productId").value(2))
                .andExpect(jsonPath("$.topSelling[0].netQuantity").value(25))
                .andExpect(jsonPath("$.topSelling[1].productId").value(1))
                .andExpect(jsonPath("$.topSelling[1].netQuantity").value(8))
                .andExpect(jsonPath("$.topSelling[1].soldQuantity").value(10))
                .andExpect(jsonPath("$.topSelling[1].returnedQuantity").value(2))
                // Slow Selling (limit 2): P4 (net 0), P3 (net 5)
                .andExpect(jsonPath("$.slowSelling", hasSize(2)))
                .andExpect(jsonPath("$.slowSelling[0].productId").value(4))
                .andExpect(jsonPath("$.slowSelling[0].netQuantity").value(0))
                .andExpect(jsonPath("$.slowSelling[1].productId").value(3))
                .andExpect(jsonPath("$.slowSelling[1].netQuantity").value(5));
    }

    @ParameterizedTest
    @CsvSource({
            "10000, 10000, 0, 0, 2000, 2000, 9000, 9000",
            "20000, 10000, 5000, 5000, 3999, 999, 12001, 4000",
            "10000, 10000, 0, 0, 1, 0, 10000, 9999",
            "10000, 10000, 10000, 10000, 0, 0, 0, 0",
            "10000, 10000, 0, 10000, 10000, 10000, 0, 0"
    })
    void allocatesPaidOrderTotalAcrossProducts(
            int firstPrice, int secondPrice, int firstLineDiscount, int secondLineDiscount,
            int orderDiscount, int manualDiscount, int firstRevenue, int secondRevenue
    ) throws Exception {
        int subtotal = firstPrice + secondPrice;
        int discount = firstLineDiscount + secondLineDiscount + orderDiscount;
        int total = subtotal - discount;
        jdbc.update("""
                INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total,
                                        manual_discount, manual_discount_reason, created_at, completed_at)
                VALUES (130, 'ORD-130', 1, 1, 'COMPLETED', ?, ?, ?, ?,
                        CASE WHEN ? > 0 THEN 'QA manual discount' ELSE NULL END,
                        '2026-11-17T08:00:00+07:00', '2026-11-17T09:00:00+07:00')
                """, subtotal, discount, total, manualDiscount, manualDiscount);
        jdbc.update("""
                INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total)
                VALUES (1301, 130, 1, 1, ?, ?, ?),
                       (1302, 130, 2, 1, ?, ?, ?)
                """, firstPrice, firstLineDiscount, firstPrice - firstLineDiscount,
                secondPrice, secondLineDiscount, secondPrice - secondLineDiscount);

        var topProducts = mvc.perform(get("/api/v1/reports/top-products").with(user("11").roles("BRANCH_MANAGER"))
                        .param("from", "2026-11-17").param("to", "2026-11-17")
                        .param("branchId", "1").param("channelId", "1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.topSelling[?(@.productId == 1)].revenue", contains(firstRevenue)))
                .andExpect(jsonPath("$.topSelling[?(@.productId == 2)].revenue", contains(secondRevenue)))
                .andExpect(jsonPath("$.slowSelling[?(@.productId == 1)].revenue", contains(firstRevenue)))
                .andExpect(jsonPath("$.slowSelling[?(@.productId == 2)].revenue", contains(secondRevenue)))
                .andReturn();
        var revenue = mvc.perform(get("/api/v1/reports/revenue").with(user("11").roles("BRANCH_MANAGER"))
                        .param("from", "2026-11-17").param("to", "2026-11-17")
                        .param("branchId", "1").param("channelId", "1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.summary.totalNetRevenue").value(total))
                .andReturn();

        JsonNode productRows = mapper.readTree(topProducts.getResponse().getContentAsByteArray()).path("topSelling");
        long productRevenue = StreamSupport.stream(productRows.spliterator(), false)
                .mapToLong(row -> row.path("revenue").asLong()).sum();
        assertEquals(mapper.readTree(revenue.getResponse().getContentAsByteArray())
                .path("summary").path("totalNetRevenue").asLong(), productRevenue);
    }

    @Test
    void shouldAllocateActualRefundAndReconcileReportsForSamePeriod() throws Exception {
        jdbc.update("""
                INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total,
                                        created_at, completed_at)
                VALUES (120, 'ORD-120', 1, 1, 'COMPLETED', 170000, 16997, 153003,
                        '2026-11-05T08:00:00+07:00', '2026-11-05T09:00:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total)
                VALUES (1201, 120, 1, 2, 100000, 60000, 140000),
                       (1202, 120, 2, 1, 50000, 20000, 30000)
                """);
        jdbc.update("""
                INSERT INTO return_document(id, code, order_id, branch_id, reason, refund_amount, status,
                                            created_by, approved_by, created_at, approved_at)
                VALUES (220, 'RET-220', 120, 2, 'Lỗi', 90001, 'APPROVED', 12, 10,
                        '2026-11-09T18:00:00+07:00', '2026-11-10T11:00:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO return_item(id, return_id, order_item_id, quantity, condition)
                VALUES (2201, 220, 1201, 1, 'RESELLABLE'),
                       (2202, 220, 1202, 1, 'DAMAGED')
                """);

        // Use the approval day, so sales revenue does not contribute to either total.
        var revenue = mvc.perform(get("/api/v1/reports/revenue").with(user("12").roles("BRANCH_MANAGER"))
                        .param("from", "2026-11-10").param("to", "2026-11-10")
                        .param("branchId", "2").param("channelId", "1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.summary.totalGrossRevenue").value(0))
                .andExpect(jsonPath("$.summary.totalReturnAmount").value(90001))
                .andReturn();

        var topProducts = mvc.perform(get("/api/v1/reports/top-products").with(user("12").roles("BRANCH_MANAGER"))
                        .param("from", "2026-11-10").param("to", "2026-11-10")
                        .param("branchId", "2").param("channelId", "1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.topSelling", hasSize(4)))
                .andExpect(jsonPath("$.topSelling[?(@.productId == 1)].revenue", contains(-63001)))
                .andExpect(jsonPath("$.topSelling[?(@.productId == 2)].revenue", contains(-27000)))
                .andExpect(jsonPath("$.slowSelling[?(@.productId == 1)].revenue", contains(-63001)))
                .andExpect(jsonPath("$.slowSelling[?(@.productId == 2)].revenue", contains(-27000)))
                .andReturn();

        long returnAmount = mapper.readTree(revenue.getResponse().getContentAsByteArray())
                .path("summary").path("totalReturnAmount").asLong();
        JsonNode productRows = mapper.readTree(topProducts.getResponse().getContentAsByteArray()).path("topSelling");
        long productRevenue = StreamSupport.stream(productRows.spliterator(), false)
                .mapToLong(row -> row.path("revenue").asLong())
                .sum();
        assertEquals(returnAmount, -productRevenue);
    }

    @Test
    void shouldKeepReturnedQuantityWhenFullyDiscountedItemsHaveNoRefund() throws Exception {
        jdbc.update("""
                INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total,
                                        created_at, completed_at)
                VALUES (121, 'ORD-121', 1, 1, 'COMPLETED', 0, 0, 0,
                        '2026-11-05T08:00:00+07:00', '2026-11-05T09:00:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total)
                VALUES (1211, 121, 1, 1, 100000, 100000, 0)
                """);
        jdbc.update("""
                INSERT INTO return_document(id, code, order_id, branch_id, reason, refund_amount, status,
                                            created_by, approved_by, created_at, approved_at)
                VALUES (221, 'RET-221', 121, 1, 'Lỗi', 0, 'APPROVED', 11, 10,
                        '2026-11-09T18:00:00+07:00', '2026-11-10T11:00:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO return_item(id, return_id, order_item_id, quantity, condition)
                VALUES (2211, 221, 1211, 1, 'RESELLABLE')
                """);

        mvc.perform(get("/api/v1/reports/top-products").with(user("10").roles("OWNER"))
                        .param("from", "2026-11-10").param("to", "2026-11-10"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.topSelling[?(@.productId == 1)].returnedQuantity", contains(1)))
                .andExpect(jsonPath("$.topSelling[?(@.productId == 1)].revenue", contains(0)));
    }

    @Test
    void keepsProductHistoryAfterDeactivationWithinTheReportScope() throws Exception {
        jdbc.update("""
                INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total,
                                        created_at, completed_at)
                VALUES (130, 'ORD-130', 1, 1, 'COMPLETED', 210000, 0, 210000,
                        '2026-11-09T08:00:00+07:00', '2026-11-09T09:00:00+07:00'),
                       (131, 'ORD-131', 1, 1, 'COMPLETED', 50000, 0, 50000,
                        '2026-10-31T08:00:00+07:00', '2026-10-31T09:00:00+07:00'),
                       (132, 'ORD-132', 1, 2, 'COMPLETED', 20000, 0, 20000,
                        '2026-11-09T08:00:00+07:00', '2026-11-09T09:00:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total)
                VALUES (1301, 130, 1, 2, 100000, 0, 200000),
                       (1311, 131, 2, 1, 50000, 0, 50000),
                       (1321, 132, 3, 1, 20000, 0, 20000),
                       (1302, 130, 4, 1, 10000, 0, 10000)
                """);
        jdbc.update("""
                INSERT INTO return_document(id, code, order_id, branch_id, reason, refund_amount, status,
                                            created_by, approved_by, created_at, approved_at)
                VALUES (230, 'RET-230', 130, 1, 'Lỗi', 100000, 'APPROVED', 11, 10,
                        '2026-11-09T18:00:00+07:00', '2026-11-10T11:00:00+07:00'),
                       (231, 'RET-231', 131, 1, 'Lỗi', 50000, 'APPROVED', 11, 10,
                        '2026-11-01T18:00:00+07:00', '2026-11-02T11:00:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO return_item(id, return_id, order_item_id, quantity, condition)
                VALUES (2301, 230, 1301, 1, 'DAMAGED'), (2311, 231, 1311, 1, 'DAMAGED')
                """);
        jdbc.update("UPDATE product SET is_active=false WHERE id=3");

        var before = mvc.perform(get("/api/v1/reports/top-products").with(user("11").roles("BRANCH_MANAGER"))
                        .param("month", "2026-11").param("branchId", "1").param("channelId", "1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.topSelling[*].productId", contains(1, 4, 2)))
                .andExpect(jsonPath("$.topSelling[0].soldQuantity").value(2))
                .andExpect(jsonPath("$.topSelling[0].returnedQuantity").value(1))
                .andExpect(jsonPath("$.topSelling[0].netQuantity").value(1))
                .andExpect(jsonPath("$.topSelling[0].revenue").value(100000))
                .andExpect(jsonPath("$.topSelling[1].returnedQuantity").value(0))
                .andExpect(jsonPath("$.topSelling[1].revenue").value(10000))
                .andExpect(jsonPath("$.topSelling[2].soldQuantity").value(0))
                .andExpect(jsonPath("$.topSelling[2].revenue").value(-50000))
                .andReturn();

        jdbc.update("UPDATE product SET is_active=false WHERE id IN (1, 2, 4)");

        var after = mvc.perform(get("/api/v1/reports/top-products").with(user("11").roles("BRANCH_MANAGER"))
                        .param("month", "2026-11").param("branchId", "1").param("channelId", "1"))
                .andExpect(status().isOk()).andReturn();

        assertEquals(mapper.readTree(before.getResponse().getContentAsByteArray()),
                mapper.readTree(after.getResponse().getContentAsByteArray()));
    }

    @Test
    @DisplayName("Issue #517: Trả một phần rồi trả hết đơn qua HTTP giữ lịch sử bán, không trừ DRAFT/CANCELLED, net 0đ cùng kỳ")
    void shouldPreserveHistoricalSalesAcrossPartialAndFullReturnsViaHttp() throws Exception {
        LocalDate today = LocalDate.now(ReportQueryRepository.BUSINESS_ZONE);
        OffsetDateTime completedAt = today.atStartOfDay(ReportQueryRepository.BUSINESS_ZONE).toOffsetDateTime();
        String todayStr = today.toString();

        jdbc.update("INSERT INTO user_branch(user_id, branch_id) VALUES (13, 1), (13, 2)");
        jdbc.update("INSERT INTO inventory(branch_id, product_id, on_hand, reserved, version) VALUES (1, 1, 10, 0, 1), (2, 2, 6, 0, 1)");

        // Case A (CN1, có giảm tay 3.000đ): 3 × 15.000đ - 3.000đ = 42.000đ
        jdbc.update("""
                INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total,
                                        manual_discount, manual_discount_reason, created_by, created_at, completed_at)
                VALUES (5171, 'ORD-5171', 1, 1, 'COMPLETED', 45000, 3000, 42000, 3000, 'QA manual discount', 13, ?, ?)
                """, completedAt, completedAt);
        jdbc.update("""
                INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total)
                VALUES (51711, 5171, 1, 3, 15000, 0, 45000)
                """);
        jdbc.update("""
                INSERT INTO payment(order_id, method, amount, status, paid_at)
                VALUES (5171, 'CASH', 42000, 'PAID', ?)
                """, completedAt);

        // Trước khi trả: gross = 42.000, net = 42.000
        assertReconciledReport("11", "BRANCH_MANAGER", todayStr, todayStr, "1", "1",
                42000, 0, 42000, 1, 0, 1L, 3, 0, 3, 42000);

        // Tạo phiếu trả DRAFT (SL 1) -> chưa trừ
        long draftApproveId = createReturnViaHttp("13", "CASHIER", 5171L, 1L, "Khách đổi ý", 51711L, 1, "RESELLABLE");
        assertReconciledReport("11", "BRANCH_MANAGER", todayStr, todayStr, "1", "1",
                42000, 0, 42000, 1, 0, 1L, 3, 0, 3, 42000);

        // Tạo phiếu trả DRAFT khác (SL 1) rồi hủy -> CANCELLED không trừ
        long draftCancelId = createReturnViaHttp("13", "CASHIER", 5171L, 1L, "Tạo nhầm", 51711L, 1, "RESELLABLE");
        mvc.perform(post("/api/v1/returns/{returnId}/cancel", draftCancelId)
                        .with(user("11").roles("BRANCH_MANAGER")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("CANCELLED"));
        assertReconciledReport("11", "BRANCH_MANAGER", todayStr, todayStr, "1", "1",
                42000, 0, 42000, 1, 0, 1L, 3, 0, 3, 42000);

        // Duyệt trả lần 1 (SL 1, hoàn 14.000đ) -> đơn giữ COMPLETED, net = 28.000đ
        mvc.perform(post("/api/v1/returns/{returnId}/approve", draftApproveId)
                        .with(user("11").roles("BRANCH_MANAGER")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("APPROVED"))
                .andExpect(jsonPath("$.refundAmount").value(14000));
        assertEquals("COMPLETED", jdbc.queryForObject("SELECT status FROM sales_order WHERE id = 5171", String.class));
        assertReconciledReport("11", "BRANCH_MANAGER", todayStr, todayStr, "1", "1",
                42000, 14000, 28000, 1, 1, 1L, 3, 1, 2, 28000);

        // Tạo và duyệt trả nốt lần 2 (SL 2, hoàn 28.000đ) -> đơn sang RETURNED, gross giữ 42.000, refund 42.000, net = 0đ
        long secondReturnId = createReturnViaHttp("13", "CASHIER", 5171L, 1L, "Trả hết phần còn lại", 51711L, 2, "RESELLABLE");
        mvc.perform(post("/api/v1/returns/{returnId}/approve", secondReturnId)
                        .with(user("11").roles("BRANCH_MANAGER")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("APPROVED"))
                .andExpect(jsonPath("$.refundAmount").value(28000));
        assertEquals("RETURNED", jdbc.queryForObject("SELECT status FROM sales_order WHERE id = 5171", String.class));
        assertReconciledReport("11", "BRANCH_MANAGER", todayStr, todayStr, "1", "1",
                42000, 42000, 0, 1, 2, 1L, 3, 3, 0, 0);

        // Case B (CN2, không giảm giá): 2 × 11.000đ = 22.000đ -> trả lần 1 (11.000đ) -> trả lần 2 (11.000đ, RETURNED) -> net = 0đ
        jdbc.update("""
                INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total,
                                        created_by, created_at, completed_at)
                VALUES (5172, 'ORD-5172', 1, 2, 'COMPLETED', 22000, 0, 22000, 13, ?, ?)
                """, completedAt, completedAt);
        jdbc.update("""
                INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total)
                VALUES (51721, 5172, 2, 2, 11000, 0, 22000)
                """);
        jdbc.update("""
                INSERT INTO payment(order_id, method, amount, status, paid_at)
                VALUES (5172, 'CASH', 22000, 'PAID', ?)
                """, completedAt);

        long b2Ret1 = createReturnViaHttp("13", "CASHIER", 5172L, 2L, "Trả lần 1", 51721L, 1, "RESELLABLE");
        mvc.perform(post("/api/v1/returns/{returnId}/approve", b2Ret1)
                        .with(user("12").roles("BRANCH_MANAGER")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.refundAmount").value(11000));
        assertReconciledReport("12", "BRANCH_MANAGER", todayStr, todayStr, "2", "1",
                22000, 11000, 11000, 1, 1, 2L, 2, 1, 1, 11000);

        long b2Ret2 = createReturnViaHttp("13", "CASHIER", 5172L, 2L, "Trả lần 2", 51721L, 1, "RESELLABLE");
        mvc.perform(post("/api/v1/returns/{returnId}/approve", b2Ret2)
                        .with(user("12").roles("BRANCH_MANAGER")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.refundAmount").value(11000));
        assertEquals("RETURNED", jdbc.queryForObject("SELECT status FROM sales_order WHERE id = 5172", String.class));
        assertReconciledReport("12", "BRANCH_MANAGER", todayStr, todayStr, "2", "1",
                22000, 22000, 0, 1, 2, 2L, 2, 2, 0, 0);
    }

    @Test
    @DisplayName("Issue #517: Trả khác kỳ trên đơn RETURNED giữ doanh thu kỳ bán, trừ hoàn theo approved_at, loại đơn chưa hoàn tất")
    void shouldHandleCrossPeriodFullReturnAndExcludeNonCompletedOrders() throws Exception {
        // Đơn RETURNED hoàn tất 01/11, hoàn 42.000đ duyệt ngày 05/11 (created_at 02/11)
        jdbc.update("""
                INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total,
                                        manual_discount, manual_discount_reason, created_at, completed_at)
                VALUES (5173, 'ORD-5173', 1, 1, 'RETURNED', 45000, 3000, 42000, 3000, 'QA',
                        '2026-11-01T08:00:00+07:00', '2026-11-01T09:00:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total)
                VALUES (51731, 5173, 1, 3, 15000, 0, 45000)
                """);
        jdbc.update("""
                INSERT INTO return_document(id, code, order_id, branch_id, reason, refund_amount, status,
                                            created_by, approved_by, created_at, approved_at)
                VALUES (51730, 'RET-51730', 5173, 1, 'Trả hết khác kỳ', 42000, 'APPROVED', 13, 11,
                        '2026-11-02T10:00:00+07:00', '2026-11-05T14:00:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO return_item(id, return_id, order_item_id, quantity, condition)
                VALUES (517301, 51730, 51731, 3, 'RESELLABLE')
                """);

        // Các trạng thái không hoàn tất -> tuyệt đối không tính
        String[] excludedStatuses = {"NEW", "RESERVED", "CONFIRMED", "CANCELLED", "EXPIRED", "REJECTED"};
        for (int i = 0; i < excludedStatuses.length; i++) {
            long orderId = 5180L + i;
            jdbc.update("""
                    INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total, created_at, completed_at)
                    VALUES (?, ?, 1, 1, ?, 100000, 0, 100000, '2026-11-01T08:00:00+07:00', '2026-11-01T09:00:00+07:00')
                    """, orderId, "ORD-EXCL-" + i, excludedStatuses[i]);
            jdbc.update("""
                    INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total)
                    VALUES (?, ?, 1, 1, 100000, 0, 100000)
                    """, orderId * 10 + 1, orderId);
        }

        // Phiếu trả DRAFT và CANCELLED ngày 05/11 -> không trừ
        jdbc.update("""
                INSERT INTO return_document(id, code, order_id, branch_id, reason, refund_amount, status,
                                            created_by, created_at)
                VALUES (51731, 'RET-51731', 5173, 1, 'Nháp', 14000, 'DRAFT', 13, '2026-11-05T09:00:00+07:00'),
                       (51732, 'RET-51732', 5173, 1, 'Hủy', 14000, 'CANCELLED', 13, '2026-11-05T10:00:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO return_item(id, return_id, order_item_id, quantity, condition)
                VALUES (517311, 51731, 51731, 1, 'RESELLABLE'),
                       (517321, 51732, 51731, 1, 'RESELLABLE')
                """);

        // Kỳ bán 01/11: vẫn giữ nguyên doanh thu bán lịch sử +42.000đ
        assertReconciledReport("10", "OWNER", "2026-11-01", "2026-11-01", "1", "1",
                42000, 0, 42000, 1, 0, 1L, 3, 0, 3, 42000);

        // Ngày tạo phiếu trả 02/11: không trừ (phải tính theo approved_at)
        assertReconciledReport("10", "OWNER", "2026-11-02", "2026-11-02", "1", "1",
                0, 0, 0, 0, 0, 1L, 0, 0, 0, 0);

        // Kỳ trả 05/11: doanh thu âm -42.000đ hợp lệ (không ép về 0)
        assertReconciledReport("10", "OWNER", "2026-11-05", "2026-11-05", "1", "1",
                0, 42000, -42000, 0, 1, 1L, 0, 3, -3, -42000);

        // Cả khoảng 01/11..05/11: tổng đóng góp net = 0đ, đối soát revenue vs top-products
        var revenue = mvc.perform(get("/api/v1/reports/revenue")
                        .with(user("10").roles("OWNER"))
                        .param("from", "2026-11-01").param("to", "2026-11-05")
                        .param("groupBy", "day").param("branchId", "1").param("channelId", "1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.summary.totalGrossRevenue").value(42000))
                .andExpect(jsonPath("$.summary.totalReturnAmount").value(42000))
                .andExpect(jsonPath("$.summary.totalNetRevenue").value(0))
                .andExpect(jsonPath("$.summary.totalOrders").value(1))
                .andExpect(jsonPath("$.summary.totalReturns").value(1))
                .andExpect(jsonPath("$.points[0].date").value("2026-11-01"))
                .andExpect(jsonPath("$.points[0].revenue").value(42000))
                .andExpect(jsonPath("$.points[4].date").value("2026-11-05"))
                .andExpect(jsonPath("$.points[4].revenue").value(-42000))
                .andReturn();
        var topProducts = mvc.perform(get("/api/v1/reports/top-products")
                        .with(user("10").roles("OWNER"))
                        .param("from", "2026-11-01").param("to", "2026-11-05")
                        .param("branchId", "1").param("channelId", "1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.topSelling[?(@.productId == 1)].revenue", contains(0)))
                .andReturn();
        assertEquals(
                mapper.readTree(revenue.getResponse().getContentAsByteArray()).path("summary").path("totalNetRevenue").asLong(),
                sumTopSellingRevenue(topProducts.getResponse().getContentAsByteArray())
        );
    }

    @Test
    @DisplayName("Issue #517: Trả khác chi nhánh có/không giảm cấp đơn, lọc kênh và đối soát toàn chuỗi")
    void shouldReconcileCrossBranchFullReturnsWithAndWithoutOrderDiscount() throws Exception {
        // Đơn 5174 (CN1, WEB, có giảm cấp đơn 20.000đ): P1 1×100k + P2 2×50k -> total 180k (P1=90k, P2=90k)
        jdbc.update("""
                INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total, created_at, completed_at)
                VALUES (5174, 'ORD-5174', 2, 1, 'RETURNED', 200000, 20000, 180000,
                        '2026-11-10T08:00:00+07:00', '2026-11-10T09:00:00+07:00'),
                       (5175, 'ORD-5175', 2, 1, 'RETURNED', 40000, 0, 40000,
                        '2026-11-10T08:30:00+07:00', '2026-11-10T09:30:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total)
                VALUES (51741, 5174, 1, 1, 100000, 0, 100000),
                       (51742, 5174, 2, 2, 50000, 0, 100000),
                       (51751, 5175, 3, 2, 20000, 0, 40000)
                """);
        // Trả toàn bộ cả 2 đơn tại CN2 cùng ngày 10/11
        jdbc.update("""
                INSERT INTO return_document(id, code, order_id, branch_id, reason, refund_amount, status,
                                            created_by, approved_by, created_at, approved_at)
                VALUES (51740, 'RET-51740', 5174, 2, 'Trả khác CN có KM', 180000, 'APPROVED', 13, 12,
                        '2026-11-10T10:00:00+07:00', '2026-11-10T11:00:00+07:00'),
                       (51750, 'RET-51750', 5175, 2, 'Trả khác CN không KM', 40000, 'APPROVED', 13, 12,
                        '2026-11-10T10:30:00+07:00', '2026-11-10T11:30:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO return_item(id, return_id, order_item_id, quantity, condition)
                VALUES (517401, 51740, 51741, 1, 'RESELLABLE'),
                       (517402, 51740, 51742, 2, 'RESELLABLE'),
                       (517501, 51750, 51751, 2, 'RESELLABLE')
                """);

        // CN1 (bán): +220.000đ
        var b1Rev = mvc.perform(get("/api/v1/reports/revenue").with(user("11").roles("BRANCH_MANAGER"))
                        .param("from", "2026-11-10").param("to", "2026-11-10")
                        .param("branchId", "1").param("channelId", "2"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.summary.totalGrossRevenue").value(220000))
                .andExpect(jsonPath("$.summary.totalReturnAmount").value(0))
                .andExpect(jsonPath("$.summary.totalNetRevenue").value(220000))
                .andExpect(jsonPath("$.summary.totalOrders").value(2))
                .andExpect(jsonPath("$.summary.totalReturns").value(0))
                .andReturn();
        var b1Top = mvc.perform(get("/api/v1/reports/top-products").with(user("11").roles("BRANCH_MANAGER"))
                        .param("from", "2026-11-10").param("to", "2026-11-10")
                        .param("branchId", "1").param("channelId", "2"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.topSelling[?(@.productId == 1)].revenue", contains(90000)))
                .andExpect(jsonPath("$.topSelling[?(@.productId == 2)].revenue", contains(90000)))
                .andExpect(jsonPath("$.topSelling[?(@.productId == 3)].revenue", contains(40000)))
                .andReturn();
        assertEquals(220000L, sumTopSellingRevenue(b1Top.getResponse().getContentAsByteArray()));
        assertEquals(
                mapper.readTree(b1Rev.getResponse().getContentAsByteArray()).path("summary").path("totalNetRevenue").asLong(),
                sumTopSellingRevenue(b1Top.getResponse().getContentAsByteArray())
        );

        // CN2 (nhận trả): -220.000đ
        var b2Rev = mvc.perform(get("/api/v1/reports/revenue").with(user("12").roles("BRANCH_MANAGER"))
                        .param("from", "2026-11-10").param("to", "2026-11-10")
                        .param("branchId", "2").param("channelId", "2"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.summary.totalGrossRevenue").value(0))
                .andExpect(jsonPath("$.summary.totalReturnAmount").value(220000))
                .andExpect(jsonPath("$.summary.totalNetRevenue").value(-220000))
                .andExpect(jsonPath("$.summary.totalOrders").value(0))
                .andExpect(jsonPath("$.summary.totalReturns").value(2))
                .andReturn();
        var b2Top = mvc.perform(get("/api/v1/reports/top-products").with(user("12").roles("BRANCH_MANAGER"))
                        .param("from", "2026-11-10").param("to", "2026-11-10")
                        .param("branchId", "2").param("channelId", "2"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.topSelling[?(@.productId == 1)].revenue", contains(-90000)))
                .andExpect(jsonPath("$.topSelling[?(@.productId == 2)].revenue", contains(-90000)))
                .andExpect(jsonPath("$.topSelling[?(@.productId == 3)].revenue", contains(-40000)))
                .andReturn();
        assertEquals(
                mapper.readTree(b2Rev.getResponse().getContentAsByteArray()).path("summary").path("totalNetRevenue").asLong(),
                sumTopSellingRevenue(b2Top.getResponse().getContentAsByteArray())
        );

        // Toàn chuỗi (có lọc kênh WEB và không lọc kênh): net = 0đ, đối soát chính xác
        for (String channelId : new String[]{"2", null}) {
            var revReq = get("/api/v1/reports/revenue").with(user("10").roles("OWNER"))
                    .param("from", "2026-11-10").param("to", "2026-11-10");
            var topReq = get("/api/v1/reports/top-products").with(user("10").roles("OWNER"))
                    .param("from", "2026-11-10").param("to", "2026-11-10");
            if (channelId != null) {
                revReq.param("channelId", channelId);
                topReq.param("channelId", channelId);
            }
            mvc.perform(revReq)
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.summary.totalGrossRevenue").value(220000))
                    .andExpect(jsonPath("$.summary.totalReturnAmount").value(220000))
                    .andExpect(jsonPath("$.summary.totalNetRevenue").value(0))
                    .andExpect(jsonPath("$.summary.totalOrders").value(2))
                    .andExpect(jsonPath("$.summary.totalReturns").value(2));
            var chainTop = mvc.perform(topReq)
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.topSelling[?(@.productId == 1)].netQuantity", contains(0)))
                    .andExpect(jsonPath("$.topSelling[?(@.productId == 1)].revenue", contains(0)))
                    .andExpect(jsonPath("$.topSelling[?(@.productId == 2)].netQuantity", contains(0)))
                    .andExpect(jsonPath("$.topSelling[?(@.productId == 2)].revenue", contains(0)))
                    .andExpect(jsonPath("$.topSelling[?(@.productId == 3)].netQuantity", contains(0)))
                    .andExpect(jsonPath("$.topSelling[?(@.productId == 3)].revenue", contains(0)))
                    .andReturn();
            assertEquals(0L, sumTopSellingRevenue(chainTop.getResponse().getContentAsByteArray()));
        }

        // Lọc kênh POS (channelId=1) không chứa đơn/trả WEB
        assertReconciledReport("10", "OWNER", "2026-11-10", "2026-11-10", null, "1",
                0, 0, 0, 0, 0, 1L, 0, 0, 0, 0);
    }

    @Test
    @DisplayName("Issue #517: Sản phẩm ngừng bán chỉ có đơn RETURNED vẫn giữ lịch sử bán")
    void shouldKeepInactiveProductSalesHistoryWhenOnlyOrderIsReturned() throws Exception {
        jdbc.update("""
                INSERT INTO sales_order(id, code, channel_id, branch_id, status, subtotal, discount, total, created_at, completed_at)
                VALUES (5176, 'ORD-5176', 1, 1, 'RETURNED', 100000, 0, 100000,
                        '2026-11-01T08:00:00+07:00', '2026-11-01T09:00:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO order_item(id, order_id, product_id, quantity, unit_price, discount, line_total)
                VALUES (51761, 5176, 1, 1, 100000, 0, 100000)
                """);
        jdbc.update("""
                INSERT INTO return_document(id, code, order_id, branch_id, reason, refund_amount, status,
                                            created_by, approved_by, created_at, approved_at)
                VALUES (51760, 'RET-51760', 5176, 1, 'Trả hết', 100000, 'APPROVED', 13, 11,
                        '2026-11-04T10:00:00+07:00', '2026-11-05T10:00:00+07:00')
                """);
        jdbc.update("""
                INSERT INTO return_item(id, return_id, order_item_id, quantity, condition)
                VALUES (517601, 51760, 51761, 1, 'DAMAGED')
                """);
        jdbc.update("UPDATE product SET is_active = false WHERE id = 1");

        assertReconciledReport("10", "OWNER", "2026-11-01", "2026-11-01", "1", "1",
                100000, 0, 100000, 1, 0, 1L, 1, 0, 1, 100000);
    }

    private long createReturnViaHttp(
            String userId, String role, long orderId, long branchId, String reason,
            long orderItemId, int quantity, String condition
    ) throws Exception {
        String body = """
                {
                  "orderId": %d,
                  "branchId": %d,
                  "reason": "%s",
                  "items": [{"orderItemId": %d, "quantity": %d, "condition": "%s"}]
                }
                """.formatted(orderId, branchId, reason, orderItemId, quantity, condition);
        var result = mvc.perform(post("/api/v1/returns")
                        .with(user(userId).roles(role))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.status").value("DRAFT"))
                .andReturn();
        return mapper.readTree(result.getResponse().getContentAsByteArray()).path("id").asLong();
    }

    private void assertReconciledReport(
            String userId, String role, String from, String to, String branchId, String channelId,
            long gross, long retAmt, long net, long orders, long returns,
            long productId, long soldQty, long retQty, long netQty, long productNetRev
    ) throws Exception {
        var revReq = get("/api/v1/reports/revenue").with(user(userId).roles(role))
                .param("from", from).param("to", to);
        var topReq = get("/api/v1/reports/top-products").with(user(userId).roles(role))
                .param("from", from).param("to", to);
        if (branchId != null) {
            revReq.param("branchId", branchId);
            topReq.param("branchId", branchId);
        }
        if (channelId != null) {
            revReq.param("channelId", channelId);
            topReq.param("channelId", channelId);
        }

        var revRes = mvc.perform(revReq)
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.summary.totalGrossRevenue").value(gross))
                .andExpect(jsonPath("$.summary.totalReturnAmount").value(retAmt))
                .andExpect(jsonPath("$.summary.totalNetRevenue").value(net))
                .andExpect(jsonPath("$.summary.totalOrders").value(orders))
                .andExpect(jsonPath("$.summary.totalReturns").value(returns))
                .andReturn();
        var topRes = mvc.perform(topReq)
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.topSelling[?(@.productId == " + productId + ")].soldQuantity", contains((int) soldQty)))
                .andExpect(jsonPath("$.topSelling[?(@.productId == " + productId + ")].returnedQuantity", contains((int) retQty)))
                .andExpect(jsonPath("$.topSelling[?(@.productId == " + productId + ")].netQuantity", contains((int) netQty)))
                .andExpect(jsonPath("$.topSelling[?(@.productId == " + productId + ")].revenue", contains((int) productNetRev)))
                .andReturn();

        long summaryNet = mapper.readTree(revRes.getResponse().getContentAsByteArray())
                .path("summary").path("totalNetRevenue").asLong();
        assertEquals(summaryNet, sumTopSellingRevenue(topRes.getResponse().getContentAsByteArray()));
    }

    private long sumTopSellingRevenue(byte[] content) throws Exception {
        JsonNode productRows = mapper.readTree(content).path("topSelling");
        return StreamSupport.stream(productRows.spliterator(), false)
                .mapToLong(row -> row.path("revenue").asLong())
                .sum();
    }

    @Test
    @DisplayName("AC-3: Phân quyền RBAC và cách ly chi nhánh (AUTH-01, AUTH-02)")
    void shouldEnforceRbacAndBranchIsolation() throws Exception {
        // 1. OWNER xem chi nhánh 1 -> 200 OK
        mvc.perform(get("/api/v1/reports/revenue")
                        .with(user("10").roles("OWNER"))
                        .param("branchId", "1"))
                .andExpect(status().isOk());

        // 2. BRANCH_MANAGER xem chi nhánh 1 của mình -> 200 OK
        mvc.perform(get("/api/v1/reports/revenue")
                        .with(user("11").roles("BRANCH_MANAGER"))
                        .param("branchId", "1"))
                .andExpect(status().isOk());

        // 3. BRANCH_MANAGER xem chi nhánh 2 (không được gán) -> 403 BRANCH_FORBIDDEN
        mvc.perform(get("/api/v1/reports/revenue")
                        .with(user("11").roles("BRANCH_MANAGER"))
                        .param("branchId", "2"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("BRANCH_FORBIDDEN"));

        // 4. CASHIER truy cập -> 403 FORBIDDEN
        mvc.perform(get("/api/v1/reports/revenue")
                        .with(user("13").roles("CASHIER")))
                .andExpect(status().isForbidden());

        // 5. Chưa đăng nhập -> 401 UNAUTHORIZED
        mvc.perform(get("/api/v1/reports/revenue"))
                .andExpect(status().isUnauthorized());
    }

    @Test
    @DisplayName("Validation: Báo lỗi khi tham số không hợp lệ")
    void shouldReturnValidationErrorOnInvalidParams() throws Exception {
        // from sau to
        mvc.perform(get("/api/v1/reports/revenue")
                        .with(user("10").roles("OWNER"))
                        .param("from", "2026-11-10")
                        .param("to", "2026-11-01"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"));

        // groupBy không hợp lệ
        mvc.perform(get("/api/v1/reports/revenue")
                        .with(user("10").roles("OWNER"))
                        .param("groupBy", "year"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"));

        // month sai format
        mvc.perform(get("/api/v1/reports/top-products")
                        .with(user("10").roles("OWNER"))
                        .param("month", "2026/11"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"));

        // limit ngoài khoảng 1..100
        mvc.perform(get("/api/v1/reports/top-products")
                        .with(user("10").roles("OWNER"))
                        .param("limit", "150"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"));
    }

    @ParameterizedTest
    @CsvSource({
            "day, 2023-03-01, 2024-02-29, 2024-03-01, 366",
            "week, 2020-02-29, 2025-02-27, 2025-02-28, 262",
            "month, 2021-01-01, 2025-12-31, 2026-01-01, 60"
    })
    void revenueAcceptsInclusiveLimitAndRejectsOneDayOver(
            String groupBy, String from, String lastAllowedDate, String firstRejectedDate, int points
    ) throws Exception {
        mvc.perform(get("/api/v1/reports/revenue").with(user("10").roles("OWNER"))
                        .param("groupBy", groupBy).param("from", from).param("to", lastAllowedDate))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.points", hasSize(points)));

        mvc.perform(get("/api/v1/reports/revenue").with(user("10").roles("OWNER"))
                        .param("groupBy", groupBy).param("from", from).param("to", firstRejectedDate))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"revenue", "top-products"})
    void rejectsQaDateRangeBeforeBuildingReport(String report) throws Exception {
        mvc.perform(get("/api/v1/reports/" + report).with(user("11").roles("BRANCH_MANAGER"))
                        .param("from", "0001-01-01").param("to", "2026-10-31"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"));
    }

    @Test
    void dailyRevenueRejectsDatesOutsideSupportedYears() throws Exception {
        mvc.perform(get("/api/v1/reports/revenue").with(user("10").roles("OWNER"))
                        .param("to", "+999999999-12-31"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"));
    }

    @Test
    void topProductsAcceptsInclusiveLimitAndRejectsOneDayOver() throws Exception {
        mvc.perform(get("/api/v1/reports/top-products").with(user("10").roles("OWNER"))
                        .param("from", "2023-03-01").param("to", "2024-02-29"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.period.from").value("2023-03-01"))
                .andExpect(jsonPath("$.period.to").value("2024-02-29"));

        mvc.perform(get("/api/v1/reports/top-products").with(user("10").roles("OWNER"))
                        .param("from", "2023-03-01").param("to", "2024-03-01"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"));
    }

    @Test
    void topProductsValidatesEffectiveMonthInsteadOfIgnoredDateRange() throws Exception {
        mvc.perform(get("/api/v1/reports/top-products").with(user("10").roles("OWNER"))
                        .param("month", "2024-02")
                        .param("from", "0001-01-01").param("to", "2026-10-31"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.period.from").value("2024-02-01"))
                .andExpect(jsonPath("$.period.to").value("2024-02-29"));
    }
}
