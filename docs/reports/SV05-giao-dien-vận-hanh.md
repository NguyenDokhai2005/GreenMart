# Chương giao diện vận hành — SV05

**Tài khoản thực hiện:** `@TranVanVu2502` · **Mốc tổng hợp:** 04/12/2026 · **Phạm vi:** khu Operations/Admin, kho, dashboard, dự báo và quản trị của GreenMart DT03.

## 1. Yêu cầu và nguồn thiết kế

- Frontend Operations sử dụng SRS, hợp đồng `docs/api/openapi.yaml` và các issue thiết kế Figma #169, #173, #175, #177, #178, #180 đã được Lead duyệt.
- Các yêu cầu chính: AUTH-02, BR-11, INV-01..06, DASH-01..03, AI-04, UC-07, AC-06 và NFR-12.
- Frontend dùng React/TypeScript, React Router và kiểu API sinh từ OpenAPI. Nghiêm túc phân biệt dữ liệu API thật, dữ liệu mock và placeholder.
- Phạm vi truy cập cuối cùng do backend và route policy kiểm tra; frontend lọc menu chỉ để cải thiện trải nghiệm.

## 2. Tổ chức khu Operations và Admin

`OperationsLayout` đặt sau `AuthBoundary` và `BranchBoundary`; `OperationsScopeProvider` cung cấp phạm vi chi nhánh cho các màn. Menu chung tại `menuConfig.ts` lọc mục theo vai trò và route policy.

| Vai trò        | Màn hình chính                                                             |
| -------------- | -------------------------------------------------------------------------- |
| OWNER          | Tổng quan, dashboard, báo cáo, kho, đơn hàng, dự báo, chi nhánh và nhật ký |
| BRANCH_MANAGER | POS, đơn hàng, sản phẩm, khách hàng, kho, dự báo, báo cáo                  |
| STOREKEEPER    | Tồn kho, phiếu kho, chuyển kho, sổ giao dịch, kiểm kê và gợi ý nhập        |
| ADMIN          | Sản phẩm, chi nhánh, nhân sự, trạng thái đồng bộ kênh và tài khoản khóa    |

Màn chung có trạng thái tải, rỗng, lỗi trong khối, trang 403/404/500 và Toast theo quy ước của component dùng chung. Bộ thay đổi URL, phạm vi chi nhánh và bộ lọc không được dùng sai dữ liệu giữa các trang.

## 3. Tồn kho và chứng từ

- **Tồn kho:** hiển thị tồn thực, giữ chỗ, khả dụng và trạng thái hết hàng/tồn thấp. Bộ lọc phải chỉ hiển thị dòng phù hợp trạng thái và không báo hết hàng khi kết quả nằm ngoài trang hiện tại.
- **Phiếu nhập:** thủ kho tạo và lưu phiếu `DRAFT`; quản lý chi nhánh duyệt để tồn tăng. Người lập không thấy hoặc không được gọi thao tác Duyệt.
- **Phiếu xuất hủy:** bắt buộc lý do, giới hạn số lượng theo khả dụng và hiển thị lỗi 409 kèm số tối đa có thể hủy.
- **Sổ giao dịch:** xem dòng biến động và mở chứng từ gốc qua `refCode`.
- **Chuyển kho:** tạo phiếu, duyệt, chuyển `IN_TRANSIT`, nhập số lượng nhận và hiển thị chênh lệch âm khi hàng nhận thiếu.
- **Kiểm kê:** xem phiếu, nhập số thực tế, duyệt và đối chiếu chênh lệch kho.

Form phiếu kho validate thiếu giá nhập, chi nhánh nguồn/đích trùng, trùng sản phẩm, số lượng và giới hạn trước khi gửi API. Lỗi 400 hiển thị cạnh trường; lỗi 409/422 dùng hộp thoại hoặc Toast và giữ dữ liệu đang nhập.

## 4. Dashboard, cảnh báo và dự báo

Dashboard tổng hợp thẻ số, doanh thu 30 ngày, top sản phẩm và dữ liệu theo chi nhánh/kênh. Thư viện Recharts được dùng cho biểu đồ và tooltip số VND.

Trang cảnh báo tồn thấp phân loại `OUT_OF_STOCK` trước `LOW_STOCK`; sau khi nhập hoặc điều chỉnh tồn làm cảnh báo biến mất. Dashboard và cảnh báo kết nối API thật thay cho mock khi môi trường QA có dữ liệu.

Trang dự báo hiển thị 7/30 ngày, rút gọn khi thiếu dữ liệu và đưa ra gợi ý nhập hàng. Gợi ý nhập hàng không được bỏ qua chỉ vì `replenishment.forecastDemand` là `null` nếu API dự báo vẫn có dự báo hợp lệ; trường hợp API dự báo trả 404 thì giữ trạng thái trống. Việc sửa còn hiện diện trong issue #528 và chưa thuộc phạm vi đóng issue #103/#104.

## 5. Phân quyền và truy cập

Route policy kiểm tra quyền trước khi render route. ADMIN chỉ truy cập khu quản trị; OWNER xem/điều khiển khung tổng quan và Admin; BRANCH_MANAGER không xem tài khoản ADMIN; STOREKEEPER không xem Khuyến mại hay Quản trị. API vẫn là nơi quyết định quyền cuối cùng.

Nút và route không được tiếp tục gọi API sau khi đổi chi nhánh, đổi chứng từ hoặc nhận lỗi 403/409. Khi hành động cũ không còn hợp lệ, giao diện phải vô hiệu thao tác hoặc nạp lại dữ liệu thay vì áp dụng kết quả cũ cho đối tượng mới.

## 6. Responsive và khả dụng

Các màn dashboard và kho phải dùng được ở viewport 360 px:

- không tràn chiều ngang;
- sidebar chuyển sang menu mobile;
- bảng dài chuyển sang dạng thẻ/lưới nhãn trường;
- thao tác lọc, phân trang và nút Thử lại vẫn dùng được;
- skeleton chỉ hiện trong khối đang chờ sau 300 ms;
- timeout quá 15 giây chuyển sang ErrorState.

## 7. Trạng thái hoàn thành

Các issue nền móng và nhiệm vụ SV05 tuần 1–4 đã được merge hoặc có PR đóng tương ứng:

| Nhóm issue | Bàn giao                                                           |
| ---------- | ------------------------------------------------------------------ |
| #87–#90    | Component chung, layout/menu, biểu đồ thử và hướng dẫn component   |
| #91        | Tồn kho thực/giữ chỗ/khả dụng                                      |
| #92–#95    | Phiếu nhập/xuất, sổ giao dịch và validation form                   |
| #96        | Chuyển kho, nhận hàng và chênh lệch                                |
| #97–#100   | Dashboard, cảnh báo, top sản phẩm và dự báo/gợi ý nhập             |
| #101       | Responsive dashboard và màn kho                                    |
| #102       | Kiểm tra access control và sửa lỗi giao diện; hiện chưa có PR đóng |

Từ tài liệu tuần 4:

- #87–#101 đã từng có PR đã merge tại các mốc tương ứng.
- #102 vẫn mở và là task access control/SV05 riêng.
- #103 và #104 được hoàn thành bằng tài liệu trong hai PR báo cáo/curriculum; yêu cầu merge, CI xanh và review vẫn phải được thực hiện trước khi đóng.

## 8. Kiểm tra và bằng chứng

Mức kiểm chứng tối thiểu dành cho phần SV05:

```bash
cd frontend
npm run typecheck
npm run lint
npm run format:check
npm test -- --run
npm run build
```

Các suite liên quan riêng:

```bash
npm test -- --run tests/features/inventory/InventoryPage.test.tsx
npm test -- --run tests/features/stock-documents/StockDocumentFlows.test.tsx
npm test -- --run tests/features/transfer
npm test -- --run tests/features/stocktake/StocktakePage.test.tsx
npm test -- --run tests/features/forecast/ForecastPage.test.tsx
npm test -- --run tests/features/dashboard
npm test -- --run tests/features/admin/AdminPages.test.tsx
```

Bằng chứng cần đính kèm khi review/đóng #103:

- lệnh test frontend và kết quả pass;
- ảnh/record màn 360 px dashboard, tồn kho và phiếu chuyển kho;
- ảnh desktop dashboard/dự báo đối chiếu Figma;
- kết quả gọi API thật hoặc mock được ghi rõ nguồn.
