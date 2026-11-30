# Báo cáo kiểm thử GreenMart ngày 30/11/2026

**Đề xuất cho Lead: chưa nghiệm thu toàn hệ thống.** Bốn bộ tự động đạt 1.728/1.728 ca. Khi đối chiếu báo cáo doanh thu với PostgreSQL, QA tái hiện chênh lệch 30.000 đ theo quy tắc nghiệp vụ của [issue #517](https://github.com/NguyenDokhai2005/GreenMart/issues/517).

## Phiên bản và môi trường

Nhánh develop, commit [6a2df66](https://github.com/NguyenDokhai2005/GreenMart/commit/6a2df6625d6a82a726b6db3a9298ad0fcb34a457), sau khi merge PR #526. Frontend và các bộ test chạy trên snapshot này. Các phép thử HTTP và SQL dùng stack Docker QA local greenmart-rel29 và dữ liệu thử. Backend của stack cùng mã với bản nghiệm thu vì thay đổi kể từ 4a91628 chỉ thuộc Frontend.

## Kết quả theo cách kiểm tra

| Phạm vi | Đã chạy | Kết quả |
|---|---:|---|
| Backend, Maven verify | 980 ca | 980 PASS |
| Frontend, Vitest | 471 ca | 471 PASS. Typecheck, lint, format, build đạt. Sinh lại schema khớp sau khi chạy lại với kết nối tới npm. |
| Forecast, pytest | 267 ca riêng biệt | 266 PASS ngay. Ca nạp lại daily_sales bị skip vì thiếu kết nối PostgreSQL, sau đó PASS khi chạy riêng với migration và dữ liệu QA. |
| Mock Connector, Node.js | 10 ca | 10 PASS |
| Smoke HTTP | 13/70 operation OpenAPI | 13 PASS theo mã HTTP mong đợi, 57 NOT RUN trực tiếp |
| Đối soát doanh thu với DB | 1 phép đối soát | FAIL theo quy tắc nghiệp vụ #517 |

[Danh sách 1.728 ca theo tên và lớp/tệp](ca-tu-dong.csv) · [Ma trận 70 operation API](api-coverage.csv). Các con số đo những phạm vi khác nhau. Một endpoint có thể trả HTTP 200 nhưng vẫn trả số tiền sai.

Smoke dùng tài khoản OWNER để đăng nhập, đọc hồ sơ, chi nhánh, danh mục, sản phẩm, khách hàng, đơn hàng, tồn kho, khuyến mãi, phiếu kho, báo cáo doanh thu, báo cáo sản phẩm bán chạy và đăng xuất.

## Lỗi cần xử lý trước nghiệm thu doanh thu

**#517 · Reporting · Mức độ cao.** SV06 phụ trách báo cáo, cần phối hợp SV02 đối chiếu trạng thái đơn và phiếu hoàn.

1. Trên dữ liệu QA, đăng nhập OWNER và lấy báo cáo doanh thu chi nhánh 1 cho ngày 29/11/2026.
2. Trong PostgreSQL, cộng tổng tiền đơn COMPLETED và RETURNED theo ngày hoàn tất tại múi giờ Việt Nam. Tổng là 137.815.000 đ.
3. Trừ 30.000 đ tiền hoàn được duyệt trong ngày. Theo phương án nghiệp vụ ở #517, doanh thu ròng mong đợi là **137.785.000 đ**.
4. API trả HTTP 200 và **137.755.000 đ**, thấp hơn **30.000 đ**.

Đây là lỗi đã có issue. Lead cần thống nhất cách ghi nhận với hợp đồng API hiện mô tả đơn COMPLETED. Tiêu chí retest là giữ doanh thu bán tại ngày bán và trừ tiền hoàn đúng một lần tại ngày duyệt. Cần kiểm cả hai tình huống hoàn cùng ngày và khác ngày.

## Phần còn mở

57 operation chưa được gọi trực tiếp trong lượt smoke. Chưa chạy lại đầy đủ E2E theo mọi vai trò, tải kéo dài hoặc toàn bộ issue cũ trên commit này. #518 về tổng tiền vượt int64 chưa được retest ngày 30/11. Các bộ tự động xanh chưa đủ để ký nghiệm thu những phạm vi trên.
