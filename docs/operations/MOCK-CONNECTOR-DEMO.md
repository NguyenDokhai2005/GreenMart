# Demo kênh bán trên giao diện

## Chuẩn bị

Chạy stack có backend, PostgreSQL, Redis, RabbitMQ và mock connector. Giao diện dùng API thật; không tạo kết quả thành công giả. Chỉ sử dụng dữ liệu khách giả và giữ cổng mock trên localhost.

Giao diện mặc định tại http://localhost:8090, GreenMart tại http://localhost:3000. Stack demo riêng có thể dùng cổng khác. Link Mở GreenMart mặc định suy ra cổng ngay trước mock; có thể chỉ định `?appPort=28681`.

SKU phải có trong `channel_product` của kênh đã chọn; sản phẩm đang hoạt động, kênh có chi nhánh phục vụ và đủ tồn. Giao diện có thể lấy SKU đầu tiên từ bản cập nhật tồn đã nhận. Đây là dữ liệu callback, không phải tra cứu catalog hay xác nhận ánh xạ hiện tại. Nếu chưa có callback, sửa SKU mẫu theo môi trường. Có thể cấu hình mẫu bằng `?webSku=W-DEMO&marketSku=M-DEMO`.

## Thao tác

1. Chọn WEB hoặc MARKET, nhập tên và số điện thoại giả.
2. Nhập SKU kênh, số lượng, đơn giá; thêm hoặc xóa dòng hàng nếu cần. Giới hạn 100 dòng, ít nhất một dòng. Tổng tiền là tổng số lượng nhân đơn giá cộng phí giao hàng; không phải báo giá khuyến mại từ backend.
3. Chọn COD hoặc ONLINE, bấm Gửi đơn hàng. Nội dung gửi và chữ ký không đổi so với hợp đồng cũ; chữ ký chỉ được tạo trên server.
4. Xem mã GreenMart, trạng thái và chi nhánh. Mở Chi tiết kỹ thuật khi cần HTTP, lỗi hoặc payload. Nút Gửi lại cùng đơn gửi nguyên bản request trước, kể cả thời gian đặt hàng.
5. Bấm Đơn mới để lấy mã mới trước khi sửa nội dung. Trường nhập được giữ để tạo đơn tiếp thuận tiện.
6. Chọn đơn trong Đơn gần đây để xem callback mới nhất. Chỉ request vừa gửi trong phiên hiện tại có thể gửi lại; refresh trang không tự gửi đơn.
7. Bấm Làm mới để nhận tồn và trạng thái callback. Không có callback thì hiển thị trạng thái rỗng; không tự coi là tồn bằng 0.

## Đối chiếu trên GreenMart

Ví dụ fixture demo SV07:

| Kênh | SKU ngoài kênh | ID sản phẩm | SKU nội bộ |
| --- | --- | --- | --- |
| WEB | W-SV07-MILK-1L | 90001 | SV07-MILK-1L |
| MARKET | M-SV07-MILK-1L | 90001 | SV07-MILK-1L |

Hai mã kênh cùng ánh xạ đến sản phẩm Sữa demo SV07 1L. Backend dùng kênh và SKU ngoài để tìm sản phẩm, chọn chi nhánh và tạo đơn. Mã đơn ngoài và mã GreenMart là hai mã khác nhau.

Mở GreenMart, đăng nhập bằng vai trò có quyền xem đơn online và chọn đúng chi nhánh. Trong Đơn hàng tại `/operations/orders`, lọc kênh và tìm mã GreenMart. Nút Xem đơn trên GreenMart mở `/operations/orders/{orderId}`; vẫn phải qua xác thực và phân quyền, không cấp quyền mới cho người dùng mock.

Trên đơn, đối chiếu kênh, khách, sản phẩm, số lượng, đơn giá và trạng thái. Có thể chọn COD để demo luồng tự xác nhận theo nghiệp vụ hiện tại; ONLINE có thể ở trạng thái giữ chỗ chờ thanh toán. Không giả định mọi đơn mới có cùng trạng thái.

Kiểm tra tồn tại giao diện tồn kho của đúng chi nhánh: giữ chỗ làm tăng reserved, giảm khả dụng, chưa nhất thiết giảm on_hand. Khi hoàn tất mới đối chiếu thay đổi tồn thực. Callback stock có thể đã trừ safety stock của kênh, nên không mặc định bằng on_hand trừ reserved; chờ worker gửi callback rồi làm mới mock.

## Kiểm tra đã thực hiện

- 8 test HTTP hiện có của mock connector đạt.
- Tạo một đơn WEB COD số lượng 1 qua form thật; phản hồi 202, mã WEB-3, trạng thái CONFIRMED.
- Gửi lại nguyên request trả 200 và cùng orderId=3; PostgreSQL có một đơn với externalOrderId đó.
- on_hand giữ 50, reserved từ 7 lên 8. Callback WEB khả dụng từ 41 xuống 40, version tăng lên 3.

Các con số trên thuộc fixture demo cục bộ, không phải dữ liệu mặc định cho mọi máy.
