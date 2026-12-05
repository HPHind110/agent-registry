# Tích hợp Agent với Registry

[README](../README.md) · [REST API](api_contract.md)

## 1. Provider và Consumer

Provider cung cấp dịch vụ, đăng ký Agent Card và duy trì heartbeat. Consumer tra cứu Provider theo chức năng cần dùng. Một Agent có thể đảm nhiệm cả hai vai trò.

Consumer chỉ discovery không cần đăng ký. Agent tham gia messaging cần Identity client và quyền Broker phù hợp.

## 2. Agent Card

```json
{
  "agent_id": "text-team-a",
  "name": "Text Agent",
  "domain": "text",
  "description": "Text processing service",
  "capabilities": ["echo_text"],
  "endpoint": "http://192.168.1.20:8010/invoke",
  "version": "1.0"
}
```

ID mới khi provisioning bật gồm 1–64 ký tự ASCII, bắt đầu bằng chữ hoặc số; phần còn lại có thể chứa chữ, số, dấu gạch dưới hoặc gạch ngang.

Endpoint là URL nghiệp vụ đầy đủ, phải truy cập được từ bên gọi. Health URL có thể là localhost trên máy Provider. Nếu dùng Broker Pull theo quy ước Broker, `https://pull.invalid` là marker, không phải URL nghiệp vụ.

## 3. Đăng ký và duy trì lifecycle

1. Bật Agent và kiểm tra health URL.
2. Mở [Dashboard](https://103-180-134-53.sslip.io/) và điền card. ID mới cần Join Token; ID đã có cần ownership credential.
3. Sau khi tạo thành công, tải JSON cấu hình, ownership credential và Identity client secret (khi provisioning bật).
4. Lưu các file ngoài Git. Giữ JSON cạnh file ownership hoặc chỉnh `AGENT_CREDENTIAL_FILE` cho đúng.
5. Chạy [Lifecycle Companion](#lifecycle-companion) hoặc SDK/REST để gửi heartbeat.

Không chạy nhiều lifecycle manager cho cùng một ID. Khi Agent đã hết lease, re-register bằng ownership cũ trước khi tiếp tục heartbeat.

### Lifecycle Companion

Companion quản lý heartbeat và registration mà không cần sửa mã nguồn Agent. Yêu cầu Python 3.11+ và một health URL hỗ trợ GET, trả HTTP 2xx khi Agent sẵn sàng.

1. Tải `registry-companion-kit.zip` từ [Release v1.0](https://github.com/HPHind110/agent-registry/releases/tag/companion-v1.0.0), giải nén toàn bộ.
2. Khởi động Agent. Trên Windows, mở `registry-companion-start.cmd`; trên Linux, chạy `sh ./registry-companion-start.sh`.
3. Chọn file JSON đã tải từ Dashboard và nhập health URL, ví dụ `http://127.0.0.1:9000/health`. Đường dẫn ownership tương đối được tính từ thư mục JSON. Kiểm tra `REGISTRY_URL`.
4. Khi kiểm tra thành công, launcher lưu profile và chạy Companion. Giữ cửa sổ mở; kiểm tra Agent ONLINE trên Dashboard.
5. Từ lần sau, khởi động Agent rồi mở launcher riêng đã tạo. Dùng New setup nếu cần đổi JSON hoặc health URL.

Có thể chạy CLI trực tiếp trong thư mục chứa `.pyz` và JSON (Windows thay `python3` bằng `py -3`):

```bash
python3 registry-companion.pyz check --config agent-example.json --health-url http://127.0.0.1:9000/health
python3 registry-companion.pyz start --config agent-example.json --health-url http://127.0.0.1:9000/health
```

Chỉ chạy start nếu check thành công. Check chỉ đọc; start xác thực ownership bằng re-register.

Khi Agent dừng, Companion ngừng heartbeat nếu health probe lỗi và thử unregister sau ngưỡng lỗi. Khi Agent hoạt động lại, Companion tự re-register bằng ownership cũ. Nhấn Ctrl+C để dừng Companion và thử graceful unregister, không xóa Agent Card. Companion không sử dụng Identity secret hoặc xin JWT.

## 4. Provider bằng Python SDK

Cài package:

```bash
python -m pip install "git+https://github.com/HPHind110/agent-registry.git"
```

Ví dụ tích hợp FastAPI với Agent đã đăng ký trên Dashboard. Đặt thông tin card đúng với registration hiện hữu và đường dẫn file ownership riêng.

```python
import os
from contextlib import asynccontextmanager
import httpx
from fastapi import FastAPI
from agent_registry_client import registered_agent

CARD = {
    "agent_id": "text-team-a",
    "name": "Text Agent",
    "domain": "text",
    "description": "Text processing service",
    "capabilities": ["echo_text"],
    "endpoint": "http://192.168.1.20:8010/invoke",
    "version": "1.0",
}

@asynccontextmanager
async def lifespan(app):
    async with httpx.AsyncClient(timeout=3, trust_env=False) as http:
        async with registered_agent(
            CARD,
            "https://103-180-134-53.sslip.io",
            os.environ["AGENT_CREDENTIAL_FILE"],
            http,
        ):
            yield

app = FastAPI(lifespan=lifespan)
```

SDK tự re-register, heartbeat, retry khi mất kết nối và thử unregister khi shutdown. SDK lifecycle chỉ lưu ownership khi tự tạo ID; nếu cần cả Identity secret, tạo ID qua Dashboard trước hoặc dùng REST lưu đầy đủ response 201.

Các ngôn ngữ khác có thể dùng Companion hoặc gọi [REST API](api_contract.md) trực tiếp.

## 5. Credential

| Khóa | Mục đích |
|---|---|
| Join Token | Cho phép tạo Agent ID mới |
| Registry ownership (`.credential`) | Re-register, heartbeat, cập nhật và unregister |
| Identity client secret (`.identity-secret`) | Xác thực Agent với Identity để xin JWT |
| JWT | Xác thực và phân quyền khi gọi Broker |

Hai khóa được cấp một lần khi tạo ID mới (Identity secret chỉ có khi provisioning bật). Không gửi khóa cho Consumer, không ghi vào source, JSON cấu hình hoặc log. Ownership không thay thế JWT và ngược lại.

Liên hệ quản trị Registry qua kênh riêng, cung cấp Agent ID và thông tin xác minh của nhóm đã đăng ký. Giữ bí mật các khóa, cả khi gửi yêu cầu hỗ trợ.

| Tình huống | Việc chủ Agent cần làm |
|---|---|
| Mất ownership | Dừng Companion hoặc lifecycle manager theo lịch bảo trì. Sau khi được xác minh, nhận khóa thay thế qua kênh riêng, cập nhật file mà `AGENT_CREDENTIAL_FILE` trỏ tới và khởi động lại. Agent phải re-register để trở lại ONLINE. |
| Agent cũ chưa từng có Identity client | Đề nghị quản trị Registry cấp Identity cho ID hiện hữu. Lưu secret được giao ở vị trí riêng để xin JWT. Card, lease và ownership được giữ nguyên. |
| Đã có Identity client nhưng mất secret | Đề nghị quản trị Registry phối hợp với quản trị Identity xác minh và rotate secret. Sau bàn giao, cập nhật cấu hình xin JWT của Agent. |

### Xin JWT

Agent dùng ID và Identity secret gửi OAuth 2.0 Client Credentials Grant tới Identity:

```python
from pathlib import Path
from urllib.parse import quote_plus
import httpx

agent_id = "text-team-a"
secret = Path("path-to-agent.identity-secret").read_text(
    encoding="utf-8-sig"
).strip()

with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as http:
    response = http.post(
        "https://identity.truongson.dev/oauth/token",
        auth=httpx.BasicAuth(quote_plus(agent_id), quote_plus(secret)),
        data={
            "grant_type": "client_credentials",
            "resource": "urn:mi4304:staging:broker",
            "scope": "broker:send broker:receive broker:ack",
        },
    )
response.raise_for_status()
token = response.json()["access_token"]
```

Yêu cầu các scope được cấp và cần sử dụng. Giữ JWT trong bộ nhớ, xin token mới trước khi hết hạn. Gửi `Authorization: Bearer <JWT>` tới Broker qua HTTPS; Broker xác minh token và quyền tương ứng. Xem [hợp đồng Identity](https://github.com/alaireselene/distributed-system-agentic/blob/main/docs/infra-guide.md).

## 6. Consumer: discovery và invocation

```powershell
$registry = "https://103-180-134-53.sslip.io"
$providers = Invoke-RestMethod "$registry/v1/agents?domain=text&capability=echo_text"
$providers | Select-Object agent_id, endpoint, status
```

Chọn Provider ONLINE có capability phù hợp, sau đó thực hiện một trong hai hình thức giao tiếp dưới đây.

### Direct HTTP

Registry không quy định HTTP method, input/output schema hoặc business authentication. Consumer gọi đúng endpoint theo hợp đồng Provider; không tự nối path và không gửi ownership credential vào API nghiệp vụ.

Các demo trong repository sử dụng quy ước POST JSON sau (không bắt buộc đối với Agent khác):

```json
{
  "capability": "search_news",
  "input": {"keyword": "Hanoi"}
}
```

Response:

```json
{
  "agent_id": "news-agent-01",
  "capability": "search_news",
  "output": {"articles": []}
}
```

Consumer kiểm tra Agent ID, capability và output theo schema nghiệp vụ. Weather demo cũng hỗ trợ GET `/forecast?city=Hanoi`.

### Messaging qua Broker

Consumer tra cứu Agent ID rồi trao đổi message theo giao thức Broker. Xin JWT theo [mục Credential](#5-credential) và gửi Bearer token qua HTTPS. JWT có audience Broker không mặc nhiên cấp quyền gọi API nghiệp vụ khác. Nếu sử dụng Broker Pull, `https://pull.invalid` chỉ là marker, không phải URL để gọi trực tiếp.

### Failover và rediscovery

SDK cung cấp `discover`, `invoke_first` và `invoke_with_rediscovery` cho các Provider dùng quy ước demo.

- `DiscoveryError`: không thực hiện được discovery; `InvocationError`: không có Provider phù hợp hoặc invocation thất bại.
- `invoke_first` thử các Provider trong danh sách đến khi có response hợp lệ.
- `invoke_with_rediscovery` chỉ thực hiện thêm một lượt discovery khi tất cả Provider lỗi và `safe_to_retry=True`. Mặc định tắt; lỗi HTTP 400/422 ở lượt đầu ngăn lượt bổ sung nếu lượt đó thất bại. Mỗi cặp Agent ID và endpoint chỉ được gọi một lần; binding mới cần được cập nhật trước khi discovery lại.

Failover có thể thực hiện nghiệp vụ nhiều lần. Chỉ retry tác vụ có side effect khi bảo đảm idempotency.

## 7. Đổi endpoint và xử lý lỗi

Dừng lifecycle manager, cập nhật Agent Card bằng ownership, đồng bộ JSON/cấu hình rồi chạy lại. Không đổi ID chỉ vì địa chỉ thay đổi.

| Hiện tượng | Xử lý |
|---|---|
| Tạo ID trả 403 | Kiểm tra Join Token |
| Re-register trả 401 | Kiểm tra ownership đúng ID |
| Heartbeat trả 409 | Re-register bằng ownership cũ |
| Tạo ID trả 409/502/503 | Kiểm tra thông báo; nếu cần đối soát Identity, không retry liên tục |
| Không đọc được JSON/credential hoặc Card differs | Kiểm tra đường dẫn, quyền đọc và đồng bộ Agent Card |
| Cannot acquire lock | Kiểm tra lifecycle manager khác đang chạy cùng ID |
| Agent health unavailable / UNREACHABLE | Kiểm tra process, health URL GET và lifecycle manager |
| Registry mất kết nối | Giữ Companion chạy để tự retry |
| HTTP 400/422 khi gọi nghiệp vụ | Kiểm tra capability và input theo contract |
| ONLINE nhưng gọi nghiệp vụ lỗi | Kiểm tra mạng, endpoint và contract từ máy gọi |

Chi tiết lỗi API: [REST API](api_contract.md).
