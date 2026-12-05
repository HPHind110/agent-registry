# Cài đặt và vận hành Agent Registry

[README](../README.md) · [Kiểm thử](verification.md)

## 1. Môi trường

| Thành phần | Cấu hình |
|---|---|
| Runtime | Python 3.11+, FastAPI/Uvicorn |
| VPS | Ubuntu, systemd, Caddy |
| Source | /home/registryadmin/agent-registry |
| Database | /var/lib/agent-registry/registry.db |
| Loopback | http://127.0.0.1:8000 |
| Public | https://103-180-134-53.sslip.io |

Local chạy theo README, dùng database độc lập. Các bước dưới dành cho quản trị viên VPS; điều chỉnh đường dẫn và tài khoản theo môi trường.

## 2. Cài đặt VPS mới

Chuẩn bị Git, Python 3.11+ (venv), sqlite3, Caddy và tài khoản service. Clone repo bằng tài khoản service, tạo virtualenv và cài dependencies:

```bash
git clone https://github.com/HPHind110/agent-registry.git
cd agent-registry
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
sudo install -d -o registryadmin -g registryadmin -m 750 /var/lib/agent-registry
```

Tạo `/etc/systemd/system/agent-registry.service`:

```ini
[Unit]
Description=Agent Registry
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=registryadmin
Group=registryadmin
WorkingDirectory=/home/registryadmin/agent-registry
Environment="REGISTRY_DATABASE_URL=sqlite:////var/lib/agent-registry/registry.db"
ExecStart=/home/registryadmin/agent-registry/.venv/bin/python -m uvicorn registry.main:app --host 127.0.0.1 --port 8000
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
```

Caddyfile:

```caddyfile
103-180-134-53.sslip.io {
    reverse_proxy 127.0.0.1:8000
}
```

DNS phải trỏ đúng VPS và Caddy phải có thể cấp chứng chỉ HTTPS. Không mở cổng Uvicorn ra Internet. Không cấu hình log ghi header hoặc body chứa khóa.

## 3. Admission

Tạo file root-only riêng cho Join Token (chỉ khởi tạo lần đầu):

```bash
sudo install -d -m 700 /etc/agent-registry
sudo python3 - <<'PY'
import os, secrets
path = "/etc/agent-registry/admission.env"
fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
with os.fdopen(fd, "w") as out:
    out.write("REGISTRY_ALLOW_OPEN_REGISTRATION=0\n")
    out.write("REGISTRY_JOIN_TOKEN=" + secrets.token_urlsafe(32) + "\n")
PY
```

Tạo drop-in `override.conf` trong thư mục `/etc/systemd/system/agent-registry.service.d/`:

```ini
[Service]
EnvironmentFile=-/etc/agent-registry/admission.env
```

Phân phối token qua kênh riêng. Khi cần rotate, thay giá trị bằng token mạnh mới trong file bảo mật rồi restart; ownership của Agent cũ không thay đổi. Không in token trong log hoặc history.

## Identity auto-provisioning

Identity mặc định tắt. Khi bật, cần Join Token, Identity HTTPS origin, service client và grant `identity:provision` cho audience `urn:mi4304:staging:identity`. Xác nhận thông tin với quản trị Identity trước khi cấu hình.

Tạo `/etc/agent-registry/identity.env` với owner root:root, mode 600; nếu file đã có thì chỉnh bằng sudoedit thay vì ghi đè:

```ini
REGISTRY_IDENTITY_PROVISIONING=1
REGISTRY_ALLOW_OPEN_REGISTRATION=0
IDENTITY_URL=https://identity.truongson.dev
REGISTRY_IDENTITY_CLIENT_ID=registry
REGISTRY_IDENTITY_CLIENT_SECRET="<service-secret>"
```

Thay placeholder bằng secret thật qua editor bảo mật. Escape đúng cú pháp EnvironmentFile nếu secret chứa dấu nháy hoặc backslash. Không đưa secret vào Git, command line hoặc output.

Tạo drop-in `zz-identity.conf` để nạp sau admission:

```ini
[Service]
EnvironmentFile=/etc/agent-registry/identity.env
```

Systemd nạp file môi trường theo thứ tự; giá trị từ file sau ghi đè file trước. Đảm bảo không còn UnsetEnvironment loại bỏ Join Token khi bật provisioning.

Kiểm tra service JWT với Identity bằng HTTPX và TLS mặc định trước khi kích hoạt. Không in JWT. Sau khi restart, kiểm tra cấu hình runtime và thử tạo ID được phép; health check không xác nhận provisioning thành công.

Agent cũ giữ ownership. Quản trị Registry có thể cấp Identity cho Agent đã xác minh theo [quy trình bảo trì](#operator-tools).

### Đối soát

Khi tạo ID lỗi, Registry có thể giữ reservation vì Identity đã tạo client nhưng card chưa được lưu.

```bash
sqlite3 -readonly /var/lib/agent-registry/registry.db \
  'SELECT agent_id,attempt,started_at FROM identity_reservations;'
```

Kiểm tra card, request đang chạy và tình trạng client bên Identity. Không xóa reservation hoặc client khi chưa xác minh.

Chỉ khi mọi request liên quan đã kết thúc, Identity xác nhận chưa có client và Registry chưa có card: dừng mọi writer, backup DB, rồi xóa đúng reservation đã xác minh trong transaction. Nếu số dòng thay đổi không bằng 1, rollback transaction.

```sql
BEGIN IMMEDIATE;
DELETE FROM identity_reservations
 WHERE agent_id = '<verified-id>' AND attempt = '<verified-attempt>'
   AND NOT EXISTS (SELECT 1 FROM agents WHERE agent_id = '<verified-id>');
SELECT changes();
```

COMMIT nếu đúng 1, sau đó khởi động Registry và đăng ký lại một lần. Nếu client đã tồn tại hoặc người dùng mất response 201, xác minh ownership và xử lý cùng Identity; Registry không đọc lại hai secret đã cấp.

## 5. Khởi động và kiểm tra

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now agent-registry
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
systemctl is-active agent-registry
curl --retry 8 --retry-connrefused --retry-delay 1 -fsS http://127.0.0.1:8000/v1/health
curl -fsS https://103-180-134-53.sslip.io/v1/health
```

Khi sửa code hoặc môi trường Registry, chỉ cần restart Registry. Chỉ reload Caddy khi thay đổi cấu hình proxy.

## 6. Backup và cập nhật

Dùng SQLite Backup API thay cho copy file DB đang hoạt động:

```bash
(
    set -eu
    umask 077
    db=/var/lib/agent-registry/registry.db
    mkdir -p "$HOME/registry-backups"
    snapshot=$(mktemp "$HOME/registry-backups/registry-XXXXXXXX.db")
    sqlite3 -readonly "$db" ".backup '$snapshot'"
    test "$(sqlite3 -readonly "$snapshot" 'PRAGMA integrity_check;')" = ok
    git -C /home/registryadmin/agent-registry rev-parse HEAD > "${snapshot}.commit"
    echo "$snapshot"
)
```

Chỉ cập nhật phiên bản đã review. Kiểm tra working tree sạch, fetch và xác nhận commit đích; chạy test và kiểm tra schema trên bản sao DB trước khi dừng service. Backup lần cuối sau khi dừng mọi writer, sau đó fast-forward đúng commit đã kiểm thử. Cập nhật dependencies nếu cần.

```bash
cd /home/registryadmin/agent-registry
git status --short --branch
git fetch origin main
git log --oneline HEAD..origin/main
```

Sau khi cập nhật, restart, kiểm tra health, ownership và lifecycle. Khi triển khai code mới với Identity tạm tắt, đóng admission để không tạo ID thiếu Identity. Chỉ dùng `UnsetEnvironment=REGISTRY_JOIN_TOKEN` khi provisioning OFF và open registration OFF; gỡ khi bật lại Identity.

## 7. Rollback và phục hồi

<a id="operator-tools"></a>

### Cấp lại ownership hoặc cấp Identity cho Agent cũ

**Chuẩn bị.** Xác minh chủ sở hữu qua kênh đã biết của nhóm đăng ký, ghi nhận phê duyệt, Agent ID, người nhận và loại thao tác. ID hay Join Token đơn lẻ không chứng minh quyền sở hữu. Nếu nhóm đã có Identity client và chỉ mất secret, chuyển yêu cầu tới quản trị Identity theo [quy trình rotate-secret](https://github.com/alaireselene/distributed-system-agentic/blob/main/docs/iris-deployment.md).

1. Hẹn cửa sổ bảo trì, yêu cầu Provider dừng lifecycle manager của Agent. Dừng Registry bằng `sudo systemctl stop agent-registry`. Phối hợp dừng các replica, job, CLI và phiên SQLite có thể ghi cùng DB. Kiểm tra tiến trình và file đang mở (kể cả WAL/SHM); trạng thái của một unit chưa xác nhận mọi writer đã dừng.
2. Đăng nhập bằng tài khoản service, ví dụ `sudo -iu registryadmin`. Chạy bước backup SQLite ở mục 6 sau khi dừng writer. Chỉ tiếp tục khi snapshot mới đọc được và `PRAGMA integrity_check` trả `ok`.
3. Chuẩn bị thư mục riêng ngoài Git trên đĩa cục bộ bền vững. Kiểm tra đường dẫn DB thực tế của service và dùng tên file đầu ra mới cho mỗi lượt đã duyệt.

~~~bash
cd /home/registryadmin/agent-registry
umask 077
db=/var/lib/agent-registry/registry.db
id=team_06_finance
keys="$HOME/registry-handoffs"
install -d -m 700 "$keys"
~~~

**Chọn đúng một thao tác.** Dry-run chỉ đọc Registry, kiểm tra ID và, với Identity, reservation hiện có. Nó không xác minh client từ xa. Đối chiếu DB, ID rồi chạy apply và nhập lại chính xác ID khi được hỏi.

~~~bash
./.venv/bin/python -m scripts.reset_ownership --database "$db" --agent-id "$id" --dry-run
./.venv/bin/python -m scripts.reset_ownership --database "$db" --agent-id "$id" \
  --secret-file "$keys/agent-$id.credential" --apply
~~~

Reset ghi khóa mới vào file riêng trước khi commit. Card và ngày đăng ký được giữ lại. Khóa cũ mất hiệu lực, lease bị thu hồi và trạng thái thành UNREGISTERED. Nếu kết quả commit chưa rõ, bảo vệ file này; trước khi bàn giao, đối chiếu hash của file với record trong phiên quản trị riêng, chỉ báo kết quả khớp/không khớp. Tránh in khóa, hash hoặc reset thêm lần nữa.

~~~bash
export IDENTITY_URL=https://identity.truongson.dev
export REGISTRY_IDENTITY_CLIENT_ID=registry
./.venv/bin/python -m scripts.provision_identity --database "$db" --agent-id "$id" --dry-run
./.venv/bin/python -m scripts.provision_identity --database "$db" --agent-id "$id" \
  --secret-file "$keys/agent-$id.identity-secret" --apply
~~~

CLI Identity đọc `REGISTRY_IDENTITY_CLIENT_SECRET` từ môi trường riêng hoặc hỏi trong terminal với ký tự được ẩn. Tránh source/eval EnvironmentFile của systemd, đưa secret vào argv hoặc dump môi trường. ID phải hợp lệ theo contract Identity. Registry giữ chỗ trong DB, giải phóng khóa ghi khi gọi mạng rồi đồng bộ file secret xuống đĩa trước khi xóa reservation. Thao tác này giữ nguyên card và lease.

**Xử lý kết quả.** Mã 0 là thành công. Mã 2 yêu cầu kiểm tra đầu vào, xác nhận, quyền file hoặc lỗi đã biết; file rỗng hay chưa hoàn chỉnh có thể còn lại. Mã 3 yêu cầu đối soát. Sau mất điện, ngắt tiến trình hoặc lỗi đĩa, luôn giữ nguyên file và kiểm tra reservation theo ID trước khi quyết định thử lại. Không giao file chưa xác minh. File đã tồn tại không bị ghi đè.

Reservation của CLI có attempt bắt đầu bằng `adm-` và thuộc về một **card đã tồn tại**. Khi gặp 409, timeout, phản hồi không hợp lệ hoặc lỗi lưu secret sau khi Identity tạo client, dừng yêu cầu tạo. Xác minh cùng quản trị Identity. Nếu client đã có và file không dùng được, Identity admin xử lý recovery/rotation. Nếu file đã lưu và ownership, client, secret đều đã xác minh, có thể hoàn tất đối soát. Nếu Identity xác nhận chưa có client và mọi request đã kết thúc, có thể giải phóng reservation để duyệt lượt mới. Trong cửa sổ bảo trì có backup, kiểm tra đúng card rồi chỉ xóa dòng khớp **cả ID và attempt đã kiểm chứng** trong transaction; commit khi đúng một dòng bị tác động. Quy trình cho registration mới ở trên dùng điều kiện khác. Không tự restore toàn DB để hoàn tác thao tác Identity.

**Bàn giao.** Thoát phiên service nếu cần quyền quản lý unit. Chạy `sudo systemctl start agent-registry` và kiểm tra `curl -fsS http://127.0.0.1:8000/v1/health`. Giao secret qua kênh mã hóa đã xác minh người nhận. Với reset ownership, Provider cập nhật file credential, bật lại manager và xác nhận re-register 200, heartbeat 200, trạng thái ONLINE. Với Identity, Provider thử xin JWT Broker qua HTTPS, đồng thời bật lại manager dùng ownership cũ. Sau khi người nhận xác nhận, xử lý bản bàn giao theo chính sách lưu giữ khóa.

### Rollback ứng dụng và cơ sở dữ liệu

Rollback cấu hình/code không mặc nhiên cần restore DB. Giữ dữ liệu hiện hành. Trước khi quay về bản code không hiểu reservation, đóng admission cho ID mới trên mọi worker và đối soát toàn bộ reservation. Nếu bản cũ không hỗ trợ admission, không đưa nó ra Internet khi chưa có cơ chế chặn đăng ký tương đương. Nếu bật lại Identity, giữ admission hợp lệ. Rollback không thu hồi các client Identity đã tạo.

Chỉ restore snapshot khi đã xác nhận cần hoàn nguyên dữ liệu và chấp nhận mất các thay đổi sau thời điểm backup. Dừng mọi writer, giữ DB hiện hành và các sidecar WAL/SHM/journal trong thư mục riêng, xác minh integrity của snapshot, cài lại DB đúng owner/mode 600 rồi khởi động. Không trộn sidecar của DB cũ với DB đã restore.

## 8. Chẩn đoán

```bash
systemctl is-active agent-registry caddy
sudo systemctl show agent-registry -p DropInPaths -p EnvironmentFiles -p UnsetEnvironment
sudo journalctl -u agent-registry -n 50 --no-pager
```

| Hiện tượng | Kiểm tra |
|---|---|
| Loopback OK, HTTPS lỗi | Caddy, DNS, TLS, firewall |
| Tạo ID trả 403 | Join Token |
| Tạo ID trả 502/503 | Cấu hình Identity, grant, mạng, database; đối soát trước retry |
| Identity trả 403 | Kiểm tra HTTP status và phản hồi proxy; phối hợp quản trị Identity, không tắt TLS |
| Service không khởi động | Drop-in, biến môi trường bắt buộc, database, log |
| Heartbeat trả 409 | Re-register bằng ownership hiện hữu |

Không in toàn bộ process environment hoặc log chứa secret. Các khóa bị lộ cần được thay mới.
