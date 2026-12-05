# Registry REST API

Base URL: `https://103-180-134-53.sslip.io` · [Swagger / OpenAPI](https://103-180-134-53.sslip.io/docs).

## 1. Agent Card

```json
{
  "agent_id": "weather-team-a",
  "name": "Weather Agent",
  "domain": "weather",
  "description": "Forecast provider",
  "capabilities": ["weather_forecast"],
  "endpoint": "http://192.168.1.20:8001/forecast",
  "version": "1.0"
}
```

Domain và capability được chuẩn hóa về chữ thường; khoảng trắng và dấu gạch ngang chuyển thành dấu gạch dưới. Endpoint là URL nghiệp vụ đầy đủ; Registry không kiểm tra reachability khi đăng ký.

## 2. Endpoints

| Method | Path | Xác thực |
|---|---|---|
| POST | /v1/agents | Join Token (ID mới) hoặc ownership (ID cũ) |
| GET | /v1/agents | Không |
| GET | /v1/agents/{agent_id} | Không |
| GET | /v1/agents/{agent_id}/status | Không |
| POST | /v1/agents/{agent_id}/heartbeat | Ownership |
| PATCH | /v1/agents/{agent_id} | Ownership |
| POST | /v1/agents/{agent_id}/unregister | Ownership |
| DELETE | /v1/agents/{agent_id} | Ownership |
| GET | /v1/health | Không |

Ownership gửi bằng header `Authorization: Bearer <credential>`. Join Token gửi bằng `X-Registry-Join-Token: <join-token>`. Không đưa khóa vào URL, card hoặc log.

## 3. Register và re-register

### Tạo ID mới

Gửi POST /v1/agents với Agent Card đầy đủ, Content-Type application/json và Join Token. Registry trả HTTP 201, Agent ONLINE và trường `credential`.

Khi `REGISTRY_IDENTITY_PROVISIONING=1`, ID mới phải khớp `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`. Registry cấp Identity client và trả thêm `identity_client_secret`. Lưu hai khóa ngay; chúng không được cấp lại qua GET hoặc re-register. Response đăng ký có `Cache-Control: no-store`.

Khi provisioning tắt, chỉ có ownership credential. Local có thể bật open registration một cách rõ ràng; không dùng chế độ đó trên Registry công khai.

### Re-register

Gửi POST /v1/agents với card đầy đủ và ownership Bearer của ID hiện hữu. Response HTTP 200 cập nhật card và lease, giữ ID và ownership, đưa Agent về ONLINE. Không cấp lại Identity hoặc ownership secret.

Join Token không thay ownership. Các ID cũ vẫn được phép re-register ngay cả khi không khớp định dạng ID mới của Identity.

Join Token chỉ cấp quyền tạo ID mới. API re-register không trả khóa mới. Nếu mất ownership, chủ Agent liên hệ quản trị Registry để xác minh và cấp lại ngoài API. [Hướng dẫn cho chủ Agent](agent_integration.md#5-credential).

## 4. Discovery và lookup

```http
GET /v1/agents?domain=weather&capability=weather_forecast
GET /v1/agents?active_only=false
GET /v1/agents/weather-team-a
GET /v1/agents/weather-team-a/status
```

Domain/capability là bộ lọc tùy chọn. Discovery mặc định chỉ trả ONLINE; `active_only=false` gồm cả trạng thái khác. Không có kết quả trả mảng rỗng. Lookup theo ID không phụ thuộc trạng thái ONLINE.

Status gồm `ONLINE`, `SUSPECT`, `UNREACHABLE`, `UNREGISTERED`. Các response đọc không chứa credential.

## 5. Lifecycle và mutation

- Heartbeat: gia hạn lease; nếu lease hết hoặc đã unregister, trả 409 và Agent cần re-register.
- PATCH: cập nhật các trường card (không đổi ID), ví dụ `{"endpoint":"http://192.168.1.20:9005/forecast"}`. PATCH không gia hạn lease.
- Unregister: chuyển Agent sang UNREGISTERED, giữ card và ownership.
- DELETE: xóa registration và ownership, không thu hồi Identity client. Tạo lại ID có thể gặp xung đột Identity. Nút Hủy đăng ký trên Dashboard gọi DELETE; không dùng để dừng Agent thông thường.
- GET /v1/health: kiểm tra Registry và database, không kiểm tra sức khỏe Provider.

## 6. Mã lỗi

| HTTP | Trường hợp |
|---|---|
| 401 | Ownership thiếu hoặc sai |
| 403 | Join Token thiếu hoặc sai |
| 404 | Không tìm thấy Agent |
| 409 | Lease hết/đã unregister; ID đang giữ chỗ hoặc đã có Identity client |
| 422 | Dữ liệu không hợp lệ hoặc Identity từ chối payload |
| 502 | Identity credential/grant hoặc response không hợp lệ |
| 503 | Admission tạm khóa; lỗi mạng, dịch vụ hoặc database |

Nếu tạo ID gặp lỗi cần đối soát, không retry liên tục: Identity có thể đã tạo client nhưng Registry chưa lưu card. Reservation không xuất hiện trong discovery. Xem [Deployment](deployment.md#identity-auto-provisioning).

Xem [Architecture](architecture.md) về lease và provisioning, [Agent Integration](agent_integration.md) về sử dụng API và Identity.
