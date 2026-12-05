# Provider Invocation Contract

Registry cung cấp Agent ID, capability và endpoint; không quy định method, input/output schema hay business authentication. Provider và Consumer thống nhất giao thức nghiệp vụ riêng.

## 1. Direct invocation

Consumer discovery Provider ONLINE rồi gọi đúng URL trong Agent Card. Không tự nối thêm path. Không gửi Registry ownership credential vào business API.

Quy ước sau được dùng trong các demo của repository, không bắt buộc cho mọi Agent:

```http
POST <endpoint>
Content-Type: application/json
```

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

Consumer kiểm tra Agent ID, capability và output schema.

| Capability demo | Input | Output |
|---|---|---|
| weather_forecast | city | city, temperature_c, condition, source |
| search_news | keyword | articles |
| summarize_news | text | summary |

Weather cũng hỗ trợ GET /forecast?city=Hanoi cho Travel Client.

## 2. Messaging qua Broker

Consumer discovery Agent ID và gửi message theo contract Broker. Agent xin JWT có audience Broker từ Identity ([hướng dẫn](agent_integration.md#5-credential)), sau đó dùng Bearer token qua HTTPS. JWT này không mặc nhiên là token cho mọi business API.

Nếu dùng Broker Pull, marker `https://pull.invalid` không phải URL để gọi trực tiếp. Registry không vận chuyển payload.

## 3. Lỗi, failover và rediscovery

| Tình huống | Xử lý |
|---|---|
| HTTP 400/422 | Kiểm tra capability và input |
| HTTP 5xx, lỗi mạng hoặc response sai | Xử lý lỗi Provider theo contract |
| Discovery thất bại | `DiscoveryError` |
| Không có Provider ONLINE | `InvocationError` |

SDK `invoke_first` thử các Provider trong danh sách cho đến khi có response hợp lệ. Với operation có side effect, failover có thể thực hiện tác vụ nhiều lần; chỉ dùng nếu bảo đảm idempotency.

`invoke_with_rediscovery` hỗ trợ thêm một lượt discovery khi tất cả Provider lỗi và `safe_to_retry=True`. Mặc định tắt lượt bổ sung. HTTP 400/422 ở lượt đầu ngăn rediscovery nếu lượt đó thất bại. Mỗi cặp (agent_id, endpoint) chỉ được gọi một lần. Binding mới phải được cập nhật vào Registry trước lượt đọc lại.

Planner demo kết hợp Weather và News; nếu một capability lỗi, có thể trả kết quả partial.
