# Tích hợp Agent với Registry

[README](../README.md) · [REST API](api_contract.md) · [Companion](companion_onboarding.md)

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
5. Chạy [Lifecycle Companion](companion_onboarding.md) hoặc SDK/REST để gửi heartbeat.

Không chạy nhiều lifecycle manager cho cùng một ID. Khi Agent đã hết lease, re-register bằng ownership cũ trước khi tiếp tục heartbeat.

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

Agent đã có trước khi bật provisioning giữ nguyên ownership. Nếu cần Identity, quản trị Identity xác minh chủ sở hữu và cấp client phù hợp; re-register không tự cấp lại khóa.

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

Consumer chọn Provider ONLINE rồi gọi đúng endpoint và contract nghiệp vụ. Không tự nối thêm path vào endpoint. Nếu sử dụng Broker, gửi message theo contract Broker thay vì gọi marker Pull.

Với các Provider dùng convention demo, SDK có helper `discover`, `invoke_first` và `invoke_with_rediscovery`. Xem [Invocation Contract](invocation_contract.md) để hiểu failover và điều kiện retry.

## 7. Đổi endpoint và xử lý lỗi

Dừng lifecycle manager, cập nhật Agent Card bằng ownership, đồng bộ JSON/cấu hình rồi chạy lại. Không đổi ID chỉ vì địa chỉ thay đổi.

| Hiện tượng | Xử lý |
|---|---|
| Tạo ID trả 403 | Kiểm tra Join Token |
| Re-register trả 401 | Kiểm tra ownership đúng ID |
| Heartbeat trả 409 | Re-register bằng ownership cũ |
| Tạo ID trả 409/502/503 | Kiểm tra thông báo; nếu cần đối soát Identity, không retry liên tục |
| Agent UNREACHABLE | Kiểm tra process, health và lifecycle manager |
| ONLINE nhưng gọi nghiệp vụ lỗi | Kiểm tra mạng, endpoint và contract từ máy gọi |

Chi tiết lỗi API: [REST API](api_contract.md).
