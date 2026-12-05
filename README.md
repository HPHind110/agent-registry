# Agent Registry

Agent Registry là dịch vụ đăng ký, khám phá và quản lý vòng đời Agent trong hệ thống phân tán. Provider công bố chức năng và địa chỉ truy cập qua Agent Card; Consumer tra cứu Agent phù hợp trước khi thực hiện nghiệp vụ.

Dự án sử dụng Python, FastAPI, SQLAlchemy và SQLite.

**[Dashboard](https://103-180-134-53.sslip.io/) · [REST API / Swagger](https://103-180-134-53.sslip.io/docs) · [Lifecycle Companion](https://github.com/HPHind110/agent-registry/releases/tag/companion-v1.0.0)**

## Chức năng

- Registration và ownership: đăng ký và quản lý Agent Card.
- Discovery: tìm Agent theo domain, capability và trạng thái.
- Lifecycle: heartbeat, lease và khôi phục registration.
- Identity Auto-provisioning: cấp Identity client khi tạo Agent ID mới.
- Web Dashboard, REST API, Python SDK và Lifecycle Companion.

```mermaid
flowchart LR
    P[Provider] -->|Registration / heartbeat| R[Registry]
    C[Consumer] -->|Discovery| R
    R --> D[(SQLite)]
    R -->|Provision client| I[Identity]
    C -->|Direct invocation| P
    C -->|Messaging| B[Broker]
    B -->|Lookup| R
```

Registry quản lý danh bạ và vòng đời, không chuyển tiếp request nghiệp vụ. Identity cấp danh tính và JWT; Broker vận chuyển thông điệp.

## Bắt đầu sử dụng

### Provider

1. Khởi động Agent và kiểm tra health URL.
2. Mở [Dashboard](https://103-180-134-53.sslip.io/), điền Agent Card và Join Token được cấp riêng.
3. Khi tạo ID mới trên Registry chung, tải JSON cấu hình, file `.credential` và file `.identity-secret`. Lưu ngoài Git; hai khóa chỉ được cấp một lần.
4. Tải và chạy [Lifecycle Companion](docs/companion_onboarding.md) để duy trì heartbeat. Có thể dùng SDK hoặc REST thay thế.
5. Nếu sử dụng Broker, dùng Identity secret để [xin JWT](docs/agent_integration.md#5-credential).

Agent đã đăng ký dùng ownership credential cũ để re-register. Nếu chưa có Identity, liên hệ quản trị Identity để cấp riêng; không xóa Agent để lấy lại khóa.

### Consumer

Discovery không cần Join Token hoặc ownership credential:

```powershell
$registry = "https://103-180-134-53.sslip.io"
Invoke-RestMethod "$registry/v1/agents?capability=weather_forecast"
```

Mặc định Registry trả các Agent ONLINE. Consumer gọi endpoint theo contract của Provider hoặc sử dụng Broker theo giao thức messaging. Xem [Invocation Contract](docs/invocation_contract.md).

## Chạy Registry local

Yêu cầu Python 3.11+ và Git. Ví dụ Windows PowerShell:

```powershell
git clone https://github.com/HPHind110/agent-registry.git
cd agent-registry
py -3 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:REGISTRY_ALLOW_OPEN_REGISTRATION = "1"
.\.venv\Scripts\python -m uvicorn registry.main:app --host 127.0.0.1 --port 8000
```

Mở [Dashboard local](http://127.0.0.1:8000/). Dữ liệu mặc định ở `./registry.db`, độc lập với VPS; Identity mặc định tắt. Chỉ bật open registration trong môi trường local khép kín.

## Tài liệu

| Tài liệu | Nội dung |
|---|---|
| [Agent Integration](docs/agent_integration.md) | Tích hợp Provider, Consumer, Identity và SDK |
| [Companion](docs/companion_onboarding.md) | Duy trì lifecycle không cần sửa source Agent |
| [REST API](docs/api_contract.md) | Endpoint, authentication và mã lỗi |
| [Architecture](docs/architecture.md) | Kiến trúc, dữ liệu và luồng xử lý |
| [Invocation Contract](docs/invocation_contract.md) | Giao tiếp nghiệp vụ |
| [Deployment](docs/deployment.md) | Cài đặt và vận hành Registry |
| [Verification](docs/verification.md) | Kiểm thử |

Source chính nằm tại `registry/`, SDK tại `agent_registry_client/`, Companion tại `companion/` và các ví dụ tại `demo/`. Không cần clone repository để sử dụng Registry chung.
