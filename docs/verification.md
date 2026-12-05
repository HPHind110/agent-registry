# Kiểm thử

Cài dependencies theo [README](../README.md). Các test dùng database riêng; không chạy test ghi trên production.

## 1. Chạy test

```bash
python -m pytest -q
node --test tests/dashboard.test.cjs
python scripts/smoke_test.py
python -m scripts.generic_smoke_test
```

Node.js chỉ cần cho test Dashboard. Smoke test chạy process và HTTP thật trên loopback.

## 2. Phạm vi

Chạy riêng `python -m pytest tests/test_admin.py -q` để kiểm tra hai CLI quản trị. Test dùng SQLite trong thư mục tạm, file khóa dùng một lần và HTTPX MockTransport. Các ca thử gồm dry-run, xác nhận sai, lỗi ghi file, commit mất phản hồi, hai yêu cầu đồng thời, thu hồi lease và re-register bằng ownership mới.

| Bộ test | Kiểm tra |
|---|---|
| Registry API | Registration, ownership, discovery, mutation, persistence |
| Lifecycle | Heartbeat, TTL, re-register, unregister, retry |
| Identity | Provisioning, admission, lỗi OAuth, reservation và re-register |
| Dashboard | Đăng ký, xuất cấu hình và credential, thao tác ownership |
| Companion và launcher | Health, heartbeat, recovery, profile và shutdown |
| Generic integration | Discovery, failover, rediscovery và validation |
| Smoke | Các Provider/Consumer demo chạy thành process riêng |

Fake clock mô phỏng lease và MockTransport mô phỏng lỗi HTTP để test nhanh, xác định được kết quả.

### Build Companion

```bash
python scripts/build_companion.py
python -m pytest tests/test_companion.py tests/test_companion_launchers.py -q
```

Artifact được tạo trong `downloads/`.

## 3. Nghiệm thu khi triển khai

- Kiểm tra health qua loopback và HTTPS.
- So sánh Agent ID và ownership hash trước/sau cập nhật; kiểm tra SQLite integrity.
- Đăng ký ID thử được phép, xác nhận HTTP 201 và các khóa tương ứng.
- Xin JWT bằng Identity secret, kiểm tra issuer, subject, audience, scope và hạn dùng.
- Kiểm tra re-register/heartbeat bằng ownership; xác nhận Agent cũ vẫn hoạt động.
- Kiểm tra reservation tồn đọng; đối soát nếu có.
- Với messaging, kiểm tra riêng JWT verification, phân quyền và trao đổi message qua Broker.

Health check không chứng minh toàn bộ API hoạt động. Decode JWT không thay thế xác minh chữ ký. Test loopback không thay thế kiểm thử mạng thực tế hoặc benchmark tải.
