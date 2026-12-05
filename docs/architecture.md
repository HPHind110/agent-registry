# Kiến trúc Agent Registry

[REST API](api_contract.md) · [Deployment](deployment.md)

## 1. Thành phần

```mermaid
flowchart LR
    UI[Dashboard] --> API[FastAPI]
    P[Provider SDK / Companion] --> API
    C[Consumer] -->|Discovery| API
    API --> S[RegistryService]
    S --> D[(SQLite)]
    S --> L[Lease logic]
    S --> IC[IdentityClient]
    IC -->|HTTPS| I[Identity Server]
    B[Broker] -->|Lookup| API
```

| Thành phần | Trách nhiệm |
|---|---|
| Registry | Agent Card, ownership, discovery, lease và cấp Identity cho ID mới |
| Identity | Tài khoản client, grants, client secret và JWT |
| Broker | Định tuyến message, xác thực và phân quyền messaging |
| Provider | API nghiệp vụ và health URL |
| Consumer | Discovery, invocation và xử lý kết quả |

Registry không proxy business request. Companion chạy cạnh Provider, kiểm tra health và quản lý registration; không khởi động Provider hay cấp JWT.

## 2. Mô hình dữ liệu

SQLite lưu Agent Card (ID, tên, domain, capability, endpoint, version, mô tả), timestamp đăng ký/cập nhật, last heartbeat, lease expiry, withdrawn và ownership hash.

Status được suy ra khi đọc, không lưu thành cột. Observer ghi log chuyển trạng thái, không probe Provider. API công khai không trả ownership hash. Bảng `identity_reservations` lưu ID, attempt và thời điểm giữ chỗ khi provisioning; không lưu khóa Identity hoặc JWT.

## 3. Đăng ký và Identity

```mermaid
sequenceDiagram
    participant P as Agent
    participant R as Registry
    participant D as SQLite
    participant I as Identity
    P->>R: Agent Card + Join Token
    R->>D: Reserve ID
    R->>I: Request service JWT
    R->>I: Provision client
    I-->>R: Client secret
    R->>D: Commit Agent Card and ownership hash
    R-->>P: 201 + ownership + Identity secret
```

Khi provisioning tắt, Registry chỉ cấp ownership. Khi bật, Registry kiểm tra admission trước khi giữ chỗ và gọi Identity. Identity quyết định grants. Service JWT được cache trong bộ nhớ; SQLite transaction không được giữ trong lúc gọi mạng.

Reservation ngăn tạo trùng khi kết quả bên Identity chưa rõ. Khi tạo thành công, Registry ghi card và xóa reservation. Nếu trạng thái không nhất quán, cần [đối soát](deployment.md#identity-auto-provisioning).

Re-register xác thực ownership, cập nhật card và gia hạn lease; không tạo Identity client lần nữa.

Công cụ quản trị chạy cục bộ với quyền truy cập SQLite của tài khoản vận hành. Người vận hành xác minh chủ sở hữu qua kênh độc lập trước khi thay ownership hoặc cấp Identity cho Agent cũ. Khi thay ownership, cùng một transaction cập nhật hash và đưa Agent về UNREGISTERED. Khi cấp Identity, reservation tồn tại qua restart và chỉ được giải phóng sau khi khóa đã ghi bền vững hoặc đã xác nhận phía Identity từ chối tạo. [Quy trình vận hành](deployment.md#operator-tools).

## 4. Lifecycle

```mermaid
stateDiagram-v2
    [*] --> ONLINE: register
    ONLINE --> SUSPECT: heartbeat late
    SUSPECT --> ONLINE: heartbeat
    SUSPECT --> UNREACHABLE: lease expired
    ONLINE --> UNREGISTERED: unregister
    UNREACHABLE --> ONLINE: re-register
    UNREGISTERED --> ONLINE: re-register
```

| Trạng thái | Ý nghĩa |
|---|---|
| ONLINE | Heartbeat còn mới |
| SUSPECT | Heartbeat trễ, lease chưa hết |
| UNREACHABLE | Lease hết hạn |
| UNREGISTERED | Agent chủ động rút đăng ký |

Mặc định heartbeat 10 giây, suspect 20 giây, TTL 30 giây. Cấu hình phải thỏa interval < suspect < TTL. GET và PATCH không gia hạn lease. Heartbeat sau khi hết lease cần re-register. Graceful unregister giữ ownership; DELETE xóa card và ownership nhưng không xóa Identity client.

## 5. Discovery và invocation

Consumer tìm theo domain/capability; Registry trả các Agent ONLINE theo mặc định. Consumer chọn Provider và gọi đúng endpoint theo contract hoặc sử dụng Broker. Lookup theo ID có thể trả Agent không ONLINE. Discovery thành công không chứng minh endpoint reachable.

Agent xin JWT từ Identity bằng client secret; Broker kiểm tra chữ ký, audience, scope và danh tính theo hợp đồng messaging. Ownership chỉ dành cho Registry.

## 6. Giới hạn thiết kế

Registry dùng SQLite và một instance, chưa có replication/consensus hay instance fencing. Mỗi ID chỉ nên có một lifecycle manager. Agent Card không mô tả đầy đủ business protocol/schema. Health local và lease không thay thế kiểm tra reachability từ Consumer.
