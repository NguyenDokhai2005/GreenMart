# Kiểm chứng #533

## Phạm vi

POS dùng khách đã tồn tại hoặc tạo khách bằng tên và số điện thoại hợp lệ. Hai trường được yêu cầu cùng nhau khi tạo khách. Có thể bán cho khách lẻ khi không gắn khách. Hóa đơn dùng thông tin khách liên kết từ API. Khách ngừng hoạt động không được gắn hoặc thanh toán.

## Kiểm tra

- Typecheck, lint, test và build frontend.
- Test tích hợp `tests/integration/posCustomerInvoice.integration.tsx` chạy với API thật trên stack demo cô lập. Đã kiểm tra tạo khách, bán cho khách mới, khách có sẵn và khách lẻ, đối chiếu thông tin trên hóa đơn hoàn tất và API đọc lại đơn.
- Test đơn vị kiểm tra lỗi số điện thoại, trùng số, khách ngừng hoạt động, giữ giỏ khi khách bị vô hiệu hóa và thao tác in.

Chạy trên stack demo cô lập với `GREENMART_TEST_API_ORIGIN`, `GREENMART_DEMO_PASSWORD` và `GREENMART_ALLOW_ISOLATED_WRITES=1`, sau đó chạy từ frontend

```sh
npx vitest run --config vitest.integration.config.ts tests/integration/posCustomerInvoice.integration.tsx
```

Test tạo khách và đơn hàng. Không chạy trên database dùng chung.
