# Báo cáo cá nhân SV05 — Frontend Operations

**Tài khoản thực hiện:** `@TranVanVu2502` · **Mốc tổng hợp:** 04/12/2026 · **Dự án:** GreenMart DT03.

## 1. Vai trò và phạm vi

SV05 phụ trách frontend khu Operations/Admin:

- layout, menu và phạm vi chi nhánh;
- component dùng chung;
- tồn kho, phiếu nhập/xuất, chuyển kho, sổ giao dịch và kiểm kê;
- dashboard, cảnh báo tồn thấp, top sản phẩm, dự báo và gợi ý nhập hàng;
- responsive 360 px, phân quyền route và trạng thái tải/rỗng/lỗi;
- quản trị chi nhánh, nhân sự, kênh đồng bộ cho khu được giao.

Công việc đối chiếu SRS, OpenAPI, React/TypeScript, thiết kế Figma và quy tắc route policy.

## 2. Kết quả đã merge

| Nhóm issue | Kết quả                                                                          | PR tiêu biểu                  |
| ---------- | -------------------------------------------------------------------------------- | ----------------------------- |
| #87–#90    | Component dùng chung, layout/menu Operations, biểu đồ mock và hướng dẫn cho SV04 | #213, #265, #276, #293        |
| #91        | Màn tồn kho thực/giữ chỗ/khả dụng                                                | #296                          |
| #92–#93    | Phiếu nhập và phiếu xuất hủy                                                     | #382, #396                    |
| #94–#96    | Sổ giao dịch, validation phiếu và chuyển kho                                     | #405                          |
| #97–#101   | Dashboard, cảnh báo, top sản phẩm, dự báo/gợi ý nhập và responsive 360 px        | #471                          |
| #228       | Component trạng thái và trang đặc biệt loading/rỗng/lỗi                          | #213 hoặc các PR tích hợp sau |

Các issue trên là bàn giao SV05 đã đóng theo GitHub. Trạng thái merged cần tiếp tục được tái kiểm tra trên develop trước nghiệm thu; tài liệu không thay thế bằng chứng CI/API.

## 3. Công việc còn mở do SV05

| Issue | Trạng thái | Việc cần làm                                                                                                     |
| ----- | ---------- | ---------------------------------------------------------------------------------------------------------------- |
| #102  | Mở         | Kiểm tra access control, 403/404/500, khóa route sai vai trò và sửa lỗi giao diện còn phát hiện                  |
| #103  | Mở         | Viết chương giao diện vận hành; tài liệu SV05 trong thay đổi này                                                 |
| #104  | Mở         | Viết báo cáo cá nhân SV05; báo cáo trong thay đổi này                                                            |
| #528  | Mở         | Sửa Forecast: không bỏ qua gợi ý khi `forecastDemand` là `null` mà API forecast vẫn có dữ liệu; giữ 404 làm rỗng |

Issue #102 không được đóng chỉ bằng tài liệu. Cần có test route, test rollback dữ liệu, CI xanh và bằng chứng chạy trên develop. Issue #528 là bug frontend liên quan dự báo và cần test có dữ liệu 7/30 ngày nhưng `forecastDemand` null.

## 4. Bằng chứng hiện có trong repository

- Component chung và layout operations.
- Các màn Inventory, Stock Documents, Ledger, Transfers, Stocktake, Dashboard, Forecast, Promotions, Reports và Admin.
- Test frontend tại `frontend/tests/features/inventory`, `stock-documents`, `transfer`, `stocktake`, `forecast`, `dashboard`, `admin` và `layouts/operations`.
- Kịch bản kiểm thử responsive và bug hunt Operations được lưu trong `docs/testing`.
- Route policy tập trung vai trò và phạm vi chi nhánh trong `frontend/src/features/auth/routePolicy.ts`.

## 5. Kiểm tra theo issue

```bash
cd frontend
npm run typecheck
npm run lint
npm run format:check
npm test -- --run
npm run build
```

Các suite bắt buộc khi retest phần SV05:

```bash
npm test -- --run tests/features/inventory/InventoryPage.test.tsx
npm test -- --run tests/features/stock-documents/StockDocumentFlows.test.tsx
npm test -- --run tests/features/transfer
npm test -- --run tests/features/stocktake/StocktakePage.test.tsx
npm test -- --run tests/features/forecast/ForecastPage.test.tsx
npm test -- --run tests/features/dashboard
npm test -- --run tests/features/admin/AdminPages.test.tsx
npm test -- --run tests/layouts/operations
```

Kết quả chạy trên môi trường của mỗi PR phải được ghi vào PR; không ghi “pass” chỉ dựa trên tài liệu cũ.

## 6. Cách nghiệm thu

- Desktop: đối chiếu dashboard, kho, phiếu kho và chuyển kho với frame Figma đã duyệt.
- Mobile: mở dashboard và màn kho ở 360 × 780 px; kiểm tra không tràn ngang.
- API: chạy backend QA thật cho tồn kho, chứng từ, chuyển kho, dashboard, cảnh báo và dự báo.
- Phân quyền: kiểm thử OWNER, BRANCH_MANAGER, STOREKEEPER và ADMIN; truy cập route ngoài quyền phải 403.
- Dữ liệu: kiểm tra đổi chi nhánh không để hành động cũ tác động vào chi nhánh mới.

## 7. Tự đánh giá

SV05 đã hoàn thành phần lớn nền tảng frontend Operations: component chung, layout theo vai trò, tồn kho, phiếu kho, chuyển kho, dashboard, cảnh báo và dự báo. Bản hoàn thiện còn phụ thuộc đóng #102, chạy lại toàn bộ bằng API thật và sửa bug #528.

Hai issue tài liệu của SV05 (#103 và #104) được bàn giao bởi:

- [Chương giao diện vận hành — SV05](SV05-giao-dien-vận-hanh.md).
- [Báo cáo cá nhân SV05](SV05-week4.md).

Chỉ đóng #103/#104 sau khi tài liệu được merge vào `develop`, được Lead review và CI tài liệu/hoặc toàn hệ thống được xác nhận xanh.
