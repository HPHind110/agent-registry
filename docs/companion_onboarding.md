# Registry Lifecycle Companion

Companion duy trì registration và heartbeat cho HTTP Agent đã chạy, không cần sửa source Agent. Yêu cầu Python 3.11+; không cần cài SDK hay clone Registry.

## 1. Chuẩn bị

- Agent đang chạy và có health URL GET trả HTTP 2xx khi sẵn sàng, ví dụ `http://127.0.0.1:9000/health`.
- Agent Card có endpoint nghiệp vụ phù hợp với mạng của bên gọi.
- Một lifecycle manager duy nhất cho mỗi Agent ID.

## 2. Đăng ký và tải file

Mở [Dashboard](https://103-180-134-53.sslip.io/) và đăng ký Agent. ID mới cần Join Token; ID đã có dùng ownership credential.

| File | Mục đích |
|---|---|
| `agent-example.json` | Cấu hình Registry và Agent Card |
| `agent-example.credential` | Khóa ownership dùng bởi Companion |
| `agent-example.identity-secret` | Khóa xin JWT nếu provisioning bật; Companion không sử dụng |

Lưu ngoài Git. Đặt JSON cạnh ownership credential hoặc chỉnh `AGENT_CREDENTIAL_FILE`; đường dẫn tương đối tính từ thư mục JSON. Kiểm tra `REGISTRY_URL` trước khi chạy. Không lưu Identity secret trong JSON.

## 3. Chạy Companion

Tải `registry-companion-kit.zip` tại [Release v1.0](https://github.com/HPHind110/agent-registry/releases/tag/companion-v1.0.0), giải nén toàn bộ.

1. Bật HTTP Agent.
2. Windows: mở `registry-companion-start.cmd`. Linux: chạy `sh ./registry-companion-start.sh`.
3. Chọn Dashboard JSON và nhập health URL.
4. Khi kiểm tra thành công, launcher lưu profile và chạy Companion. Giữ cửa sổ mở để duy trì heartbeat.
5. Lần sau, bật Agent rồi mở launcher riêng `start-<Agent-ID>-<mã>` đã tạo. Trên Linux có thể chạy file `.sh` tương ứng.

Khi thấy registration ONLINE và heartbeat accepted, kiểm tra trạng thái trên Dashboard. Nếu cần đổi JSON hoặc health URL, dùng New setup.

### CLI trực tiếp

Trong thư mục chứa `.pyz` và config (Linux dùng `python3`, Windows dùng `py -3`):

```bash
python3 registry-companion.pyz check --config agent-example.json --health-url http://127.0.0.1:9000/health
python3 registry-companion.pyz start --config agent-example.json --health-url http://127.0.0.1:9000/health
```

Chỉ chạy start nếu check thành công. Check chỉ đọc; start xác minh ownership bằng re-register.

## 4. Dừng và phục hồi

- Dừng Agent: Companion ngừng heartbeat khi probe lỗi và thử unregister sau ngưỡng lỗi.
- Bật lại Agent: Companion re-register bằng ownership cũ và tiếp tục heartbeat.
- Ctrl+C trên Companion: thử graceful unregister, không xóa card.
- Đổi endpoint: dừng Companion, cập nhật card bằng ownership, đồng bộ JSON rồi chạy lại.

## 5. Xử lý lỗi

| Hiện tượng | Cách xử lý |
|---|---|
| Không đọc được JSON/credential | Kiểm tra tên file, đường dẫn và quyền đọc |
| Card differs | Đồng bộ card và JSON |
| Agent health unavailable | Kiểm tra process, health URL GET và HTTP 2xx |
| 401/403/404 | Kiểm tra ID, Registry URL và ownership |
| Cannot acquire lock | Kiểm tra Companion khác đang chạy cùng ID |
| Registry mất kết nối | Giữ Companion chạy để tự retry |
| ONLINE nhưng Consumer gọi lỗi | Kiểm tra endpoint từ máy Consumer |

Companion không thay thế Identity client hoặc business authentication. Xem [Agent Integration](agent_integration.md#5-credential) để xin JWT.

## 6. Build (developer)

```bash
python scripts/build_companion.py
python -m pytest tests/test_companion.py tests/test_companion_launchers.py -q
```

Artifact nằm trong `downloads/`.
