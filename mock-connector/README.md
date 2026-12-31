# Mock connector – kênh bán giả lập

Giao diện tạo đơn dùng form nhập liệu, thêm/xóa dòng hàng, tính tổng tiền và xem kết quả theo từng kênh. JSON và response kỹ thuật được thu gọn. Xem [hướng dẫn demo và đối chiếu GreenMart](../docs/operations/MOCK-CONNECTOR-DEMO.md).

Giả lập 2 kênh WEB và MARKET. Phụ trách: SV07.

- Giao diện đơn giản để bấm tạo đơn giả và gửi tới webhook `POST /api/v1/integrations/{channelCode}/orders` (ký HMAC-SHA256).
- Nhận cập nhật tồn `PUT /mock/{channelCode}/stock` và trạng thái đơn `PUT /mock/{channelCode}/orders/{id}/status`.
- Bỏ qua bản cập nhật tồn có số phiên bản cũ hơn bản đã nhận.

Hợp đồng chi tiết: mục 8.3 SRS và `docs/api/openapi.yaml`.

## Chạy và kiểm tra (#128)

Node 22. Chạy `npm ci` khi chạy ngoài Docker. Điền secrets riêng trong `.env`:

### Danh mục sản phẩm để chọn SKU

Form có tìm kiếm theo tên, SKU kênh hoặc SKU nội bộ và danh sách thả xuống toàn bộ sản phẩm đang hoạt động đã ánh xạ vào kênh đang chọn. Khi chọn, SKU và giá bán được điền từ PostgreSQL; đơn vị và mã nội bộ được hiển thị để đối chiếu. Số lượng, khách hàng, phí giao và thanh toán do người demo nhập. Không coi sản phẩm trong danh mục là bảo đảm còn tồn; backend vẫn kiểm tra khi nhận đơn.

Danh mục được đọc mới khi mở trang, đổi kênh hoặc bấm Tải lại danh mục. API local `GET /demo/WEB/catalog` và `/demo/MARKET/catalog` chỉ trả các trường sản phẩm; không thay đổi API backend. Không cấu hình hoặc mất DB thì form báo lỗi và vẫn cho nhập SKU thủ công.

Cấu hình tùy chọn `CATALOG_DB_USER`, `CATALOG_DB_PASSWORD` trong `.env`; dùng **tài khoản riêng chỉ có SELECT trên product, sales_channel, channel_product**, USAGE trên schema public và CONNECT vào database. Không dùng POSTGRES_USER chủ DB. Client bật read-only transaction; người vận hành phải giới hạn quyền của role tại database. Mặc định host postgres, database theo POSTGRES_DB trong Compose; chạy riêng có thể đặt CATALOG_DB_HOST/PORT/NAME. Không đưa mật khẩu ra frontend hay commit vào repository. Stack demo full-data-local đã được cấu hình role riêng `mock_catalog_ro` cho mục đích này.

**Bắt buộc đổi cả `CHANNEL_WEB_SECRET` và `CHANNEL_MARKET_SECRET`** sau khi sao
chép `.env.example`. Chạy lệnh sau **hai lần**, gán mỗi kết quả cho một kênh riêng:

```sh
openssl rand -hex 32
```

Nếu không có OpenSSL, có thể dùng Node 22:

```sh
node -e "console.log(require('node:crypto').randomBytes(32).toString('hex'))"
```

Không đưa secret thật lên Git/PR. Thiếu secret, để trống hoặc giữ `change-me` sẽ
làm service thoát với mã lỗi 1; log ghi rõ tên biến cần sửa và cách sinh secret.
Sau khi sửa `.env`, tạo lại container:

```powershell
docker compose up --build -d --wait mock-connector
docker compose logs --tail 20 mock-connector
```

```powershell
docker compose up --build -d --wait mock-connector
# Mở http://localhost:8090
node --test mock-connector/test/connector.test.js
```

Chọn WEB/MARKET, sửa JSON và gửi. Gửi lại cùng `externalOrderId` để kiểm tra trùng;
trang giữ mã đơn cho tới khi bấm Tạo mã đơn mới. Kết quả hiển thị nguyên mã HTTP và
JSON từ backend (202/200/409/422). SKU mẫu phải có ánh xạ tương ứng (#130).
Endpoint backend nhận đơn thuộc #132 và nghiệp vụ #40: nếu chưa có, phản hồi 404
được hiển thị đúng, không giả lập thành công phía backend.

Callback nhận `X-Signature` hex (chấp nhận cả tiền tố `sha256=`), kiểm tra HMAC trên
nguyên body trước khi cập nhật. Version cũ hoặc bằng bị bỏ qua; kiểm tra toàn bộ
batch trước khi ghi. WEB và MARKET có state/secret riêng. Trạng thái lưu vào volume
`mockdata`; khởi động lại không mất version. `GET /mock/state` phục vụ quan sát demo,
`GET /healthz` là healthcheck. Secrets chỉ ở server, không đưa ra trình duyệt/log.

Sự kiện PAID/CANCELLED dùng chữ ký envelope v1 gắn với method/path/eventId/timestamp/body,
khác chữ ký body của intake/callback. Gửi qua `POST /demo/{channel}/orders/{externalOrderId}/events`;
lưu UUID trước lần gửi đầu và truyền `X-Event-ID` để retry cùng body kể cả khi mất response.
Helper ký nằm ở `src/event-signature.js`. Xem [giao thức và chuyển đổi](../docs/operations/CHANNEL-EVENTS.md).

Chạy riêng từ thư mục `mock-connector`: đặt `CHANNEL_WEB_SECRET`,
`CHANNEL_MARKET_SECRET`, `BACKEND_URL=http://localhost:8080`,
`STATE_FILE=./data/state.json`, rồi `npm start`. Mặc định cổng 8090 khớp OpenAPI.
Chỉ mở cổng demo trên localhost; không dùng mock connector làm dịch vụ công khai.
`GET /mock/state` không yêu cầu xác thực và trả toàn bộ dữ liệu demo, gồm tên và
SĐT khách trong đơn. Chỉ dùng dữ liệu giả, giữ bind `127.0.0.1:8090`, không đổi
sang `0.0.0.0` hoặc công khai qua proxy/tunnel.

Test HTTP dùng backend fixture kiểm chứng cả hai kênh và mã phản hồi; test callback
kiểm chữ ký sai/body bị sửa, version cũ, lưu state, batch lỗi không ghi một phần,
callback trạng thái, validation và backend mất kết nối. Nghiệm thu E2E với API nhận
đơn thật thực hiện khi #132 và #40 sẵn sàng.
