# Kiểm chứng #534

## Quyết định phạm vi

Tổng hợp từ chi tiết hóa đơn POS theo ID khách. Hiển thị hóa đơn POS hoàn tất hoặc đã trả hàng tại chi nhánh đang chọn, trong toàn bộ thời gian. Tổng là giá trị gốc của các hóa đơn đó, chưa trừ tiền trả hàng. Hóa đơn đã trả vẫn có thể mở để đối chiếu. Đơn online và hóa đơn ở chi nhánh khác không thuộc tổng này.

API lịch sử khách áp dụng quyền chi nhánh của người dùng. Giao diện lọc thêm chi nhánh POS đang chọn. Khi phân trang API thay đổi trong lúc tải, giao diện yêu cầu tải lại để tránh hiển thị tổng thiếu.

## Kiểm tra

- Typecheck, lint, test và build frontend.
- Test đơn vị kiểm tra nhiều trang, lọc chi nhánh và kênh, lỗi API, khách lẻ và điều hướng về hóa đơn.
- Test tích hợp `tests/integration/customerReceiptSummary.integration.tsx` chạy với API thật trên stack demo cô lập. Đã mở hóa đơn, xem tổng hợp và mở lại đúng hóa đơn.

Chạy từ frontend với `GREENMART_TEST_API_ORIGIN` và `GREENMART_DEMO_PASSWORD` trỏ tới stack demo

```sh
npx vitest run --config vitest.integration.config.ts tests/integration/customerReceiptSummary.integration.tsx
```

Giao diện dùng component và token GreenMart hiện có theo quyết định được giao quyền. Chưa có frame Figma riêng cho màn tổng hợp.
