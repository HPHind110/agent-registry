# Deployment & Operations — Local và HTTPS VPS

[README](../README.md) · [Architecture](architecture.md) · [Agent Integration](agent_integration.md) · [Verification](verification.md)

Tài liệu này phân biệt **chạy Registry** (process/backend/database) với **truy cập Registry** (browser, CLI, HTTPS và REST API). Ví dụ dùng Ubuntu 24.04 và Windows PowerShell. Đường dẫn, username, IP và port phải được điều chỉnh theo môi trường thực tế.

## Trạng thái VPS (05/12/2026)

Commit ứng dụng `62e8b3c` (PR #8) đã triển khai, provisioning ON, open registration OFF, admission qua Join Token. SQLite production: `/var/lib/agent-registry/registry.db`. Không copy DB local lên VPS. Caddy và loopback giữ nguyên. Hai file môi trường root:root, kiểm soát quyền truy cập; `identity.env` đã xác nhận 600. Drop-in đang dùng: `override.conf` nạp admission.env, `zz-identity.conf` nạp identity.env sau đó; không còn UnsetEnvironment cho Join Token. Không tạo lại các file đã có theo ví dụ bên dưới.

Đã thử trên bản sao DB trước rollout, chạy 156 Python test trên Ubuntu, backup nhất quán trước đổi commit và giữ nguyên 8 ownership hash; sau đăng ký thử qua HTTPS có 9 Agent, integrity ok, 0 reservation, Agent cũ heartbeat 200 liên tục. Agent mới xin JWT thành công; Broker end-to-end chưa nghiệm thu.

**Rollout lần sau:** pin commit đã review, snapshot bằng SQLite Backup API, preflight trên bản sao, triển khai khi có thể restart. Đóng admission nếu provisioning OFF trong giai đoạn chuyển tiếp. Nếu nhiều EnvironmentFile gán cùng biến, file sau ghi đè file trước; để đóng admission chắc chắn có thể dùng `UnsetEnvironment=REGISTRY_JOIN_TOKEN` cùng open registration OFF. Gỡ drop-in tạm thời trước khi bật Identity; kiểm tra runtime chỉ in boolean, không in /proc environ hay service secret. Khi rollback cấu hình, phục hồi drop-in Phase A và giữ database hiện hành. Không restore snapshot nếu chỉ rollback cấu hình.

**Kết nối Identity:** lần thử urllib từ VPS trả HTTP 403, HTTPX trả 200; nguyên nhân chính xác chưa xác định. Dùng HTTPX cùng cấu hình Registry để kiểm tra service JWT trước restart, không in token; không vô hiệu TLS hay bypass bảo vệ. Nếu 403 tái diễn, phối hợp nhóm Identity bằng mã HTTP/CF-Ray (không gửi header bí mật). Secret từng bị lộ phải được rotate trước sử dụng; Join Token từng chia sẻ trong bài đăng lớp cũng cần rotate và phân phối riêng.

## Identity auto-provisioning

**Chuẩn bị trên staging.** Xác nhận với nhóm Identity đúng issuer, tài khoản service `registry`, grant `identity:provision` cho audience `urn:mi4304:staging:identity`. Lấy service secret qua kênh riêng. Code chỉ gửi HTTPS tới origin cấu hình, dùng CA tin cậy mặc định và timeout mạng 4 giây theo từng thao tác HTTP. JWT được cache trong RAM theo từng process tới 30 giây trước khi hết hạn. Mặc định provisioning tắt.

**Kích hoạt trên Ubuntu sau khi PR được duyệt.**

1. Ghi SHA bản đang chạy, backup SQLite và kiểm tra snapshot theo mục sao lưu bên dưới. Đảm bảo mọi worker dùng cùng phiên bản Registry và cùng cấu hình admission khi mở đăng ký.
2. Tạo file riêng trong thư mục được bảo vệ hiện có, bằng `sudo touch /etc/agent-registry/identity.env`, `sudo chmod 600 /etc/agent-registry/identity.env` và `sudoedit /etc/agent-registry/identity.env`. Điền bốn dòng dưới đây, thay giá trị trong ngoặc bằng secret thật trong editor. Giữ file ngoài Git và giữ bộ lọc log cho cả header lẫn body.

~~~ini
REGISTRY_IDENTITY_PROVISIONING=1
IDENTITY_URL=https://identity.truongson.dev
REGISTRY_IDENTITY_CLIENT_ID=registry
REGISTRY_IDENTITY_CLIENT_SECRET=<service-secret-do-nhom-Identity-cap>
~~~

Khi bật tính năng, Registry cũng yêu cầu `REGISTRY_JOIN_TOKEN` có giá trị ngay lúc khởi động, kể cả nếu cấu hình local cho phép đăng ký mở.

3. Trong drop-in của `sudo systemctl edit agent-registry`, thêm `EnvironmentFile=/etc/agent-registry/identity.env` trong phần `[Service]`, giữ dòng nạp admission hiện có. Cập nhật checkout tới commit đã duyệt theo quy trình bên dưới. Chạy `sudo systemctl daemon-reload`, `sudo systemctl restart agent-registry`, `systemctl is-active agent-registry` và kiểm tra `/v1/health`. Việc đổi environment chỉ cần restart Registry. Cấu hình sai cú pháp hoặc thiếu biến bắt buộc khi bật sẽ khiến Registry từ chối khởi động. Service secret/grant sai chỉ được phát hiện khi gọi Identity.
4. Trên **Registry và Identity staging** đã được cấp quyền, tạo một ID thử mới qua Dashboard, tải JSON và hai khóa riêng, xác minh re-register và heartbeat bằng ownership. Dùng Identity secret xin JWT Broker theo hướng dẫn tích hợp, xác minh audience/scope trên Broker staging. Quan sát một Agent cũ tiếp tục gửi heartbeat. Một GET health thành công chỉ xác nhận kết nối Registry/DB.
5. Để kiểm tra local với DB tạm và HTTP giả, chạy `python -m pytest tests/test_identity.py -q` và `node --test tests/dashboard.test.cjs`. Các test tự tạo service credential cho fixture.

**Đối soát khi Registry trả lỗi “reconciliation”.** SQLite có thêm bảng `identity_reservations(agent_id, attempt, started_at)`. Mỗi dòng giữ một ID trước cuộc gọi mạng. Pending có thể là request đang chạy, process đã dừng hoặc Identity đã tạo client. Bảng chỉ lưu metadata, không lưu JWT, Agent secret hay ownership plaintext.

1. Đợi request đang chạy hoàn tất. Kiểm tra card qua lookup và đọc bảng bằng `sqlite3 -readonly "$db" 'SELECT agent_id,attempt,started_at FROM identity_reservations;'`, với `db` là đường dẫn DB thật. Ghi lại ID, attempt, thời điểm UTC và mã HTTP. Chỉ trao đổi các dữ liệu này với nhóm Identity.
2. Nếu card đã tồn tại nhưng người dùng mất response 201, xác minh chủ sở hữu qua kênh quản trị. Hai secret đã phát hành không thể đọc lại từ Registry. Nếu Identity đã có client mà Registry chưa có card, giữ nguyên reservation, kiểm tra chủ sở hữu và xử lý cùng Identity. Khi không thể khôi phục quyền dùng ID, có thể thống nhất ID mới với Provider. Không tự động xóa tài khoản hay đổi khóa của bên đang dùng ID.
3. **Chỉ khi Identity xác nhận ID chưa có client, mọi yêu cầu tạo liên quan đã kết thúc, và Registry chưa có card**, dừng toàn bộ writer Registry, backup DB, đối chiếu lại ID và attempt. Trong sqlite3 dùng một transaction ngắn như dưới, thay hai placeholder bằng giá trị đã đối chiếu. Nếu `changes()` khác 1, dùng `ROLLBACK` và điều tra lại. Khi đúng 1, `COMMIT`, khởi động lại Registry và yêu cầu Provider đăng ký đúng một lần.

~~~sql
BEGIN IMMEDIATE;
DELETE FROM identity_reservations
 WHERE agent_id = '<verified-id>' AND attempt = '<verified-attempt>'
   AND NOT EXISTS (SELECT 1 FROM agents WHERE agent_id = '<verified-id>');
SELECT changes();
~~~

**Agent cũ.** Xác minh ownership với nhóm Provider và Identity. Với ID hợp lệ chưa có Identity client, quản trị Identity cấp client/grants cho đúng ID và gửi secret riêng cho chủ sở hữu. Với ID ngoài định dạng Identity, thống nhất identity mới với hai nhóm trước khi tích hợp Broker. Card Registry cũ và lịch heartbeat vẫn dùng được.

**Rollback.** Để dừng cấp Identity cho các ID mới trên bản code này, đặt `REGISTRY_IDENTITY_PROVISIONING=0` rồi restart Registry. Các ID đang giữ chỗ vẫn bị chặn. ID mới khác sẽ chỉ nhận ownership credential nên cần thông báo cho Provider hoặc tạm đóng admission. Nếu quay lại binary trước PR, trước tiên phải đóng admission cho ID mới trên mọi worker và đối soát toàn bộ reservation vì binary cũ không biết bảng này. Giữ DB hiện tại, bao gồm card và ownership đã phát sinh sau rollout. Rollback code không hoàn tác các client Identity đã cấp.

## Rollout HTTPS và join token

Địa chỉ Dashboard do nhóm cung cấp là [https://103-180-134-53.sslip.io](https://103-180-134-53.sslip.io). Browser, Provider và Consumer dùng cùng HTTPS origin cho API Registry. Trên Ubuntu, Caddy nhận HTTPS, chuyển tiếp tới Uvicorn trên loopback. systemd quản lý ứng dụng; SQLite nằm ngoài checkout. Phần này là quy trình cho người vận hành. Registry đã được xác minh thủ công bằng HTTPS và loopback health check trên VPS ngày 24/11/2026; điều đó không thay thế kiểm thử tất cả API hoặc tải production.

### 1. Kiểm tra trước khi cập nhật

Chạy trên VPS. Đối chiếu đường dẫn thật nếu cách cài khác ví dụ. Kiểm tra thông tin agent trước/sau bằng cùng một ID hiện có. GET không gia hạn lease.

~~~bash
cd /home/registryadmin/agent-registry
git status --short --branch
git rev-parse HEAD
systemctl is-active caddy agent-registry
systemctl show agent-registry -p User -p WorkingDirectory -p FragmentPath
sudo ss -lntp
sudo caddy validate --config /etc/caddy/Caddyfile
curl -fsS http://127.0.0.1:8000/v1/health
curl -fsS https://103-180-134-53.sslip.io/v1/health
~~~

Caddyfile cho site đang phục vụ cần có upstream tương đương đoạn dưới. Giữ các tùy chỉnh hiện hữu. Caddy tự xin và gia hạn chứng chỉ khi DNS trỏ đúng VPS, ACME có thể xác minh hostname và thư mục dữ liệu Caddy ghi được. Giữ cổng Uvicorn trên loopback. Không bật log header/body, trace hoặc access log ghi custom request headers cho site này. Nếu hệ thống đã có access logging, kiểm tra redaction của cả `X-Registry-Join-Token` và `Authorization` ở mọi proxy/APM trước rollout. [Caddy Automatic HTTPS](https://caddyserver.com/docs/automatic-https).

~~~caddyfile
103-180-134-53.sslip.io {
    reverse_proxy 127.0.0.1:8000
}
~~~

### 2. Sao lưu SQLite và kiểm tra khả năng đọc

Trên Ubuntu có CLI `sqlite3`. Chạy với tài khoản service có quyền đọc DB (ví dụ registryadmin). Xác nhận DB nguồn là file đang dùng. Online Backup API chụp snapshot nhất quán kể cả khi có WAL. Bảo vệ bản sao vì nó giữ metadata và hash ownership. [SQLite Backup](https://sqlite.org/backup.html).

~~~bash
set -e
umask 077
db=/var/lib/agent-registry/registry.db
test -f "$db"
mkdir -p "$HOME/registry-backups"
snapshot=$(mktemp "$HOME/registry-backups/registry-XXXXXXXX.db")
sqlite3 -readonly "$db" ".backup '$snapshot'"
test "$(sqlite3 -readonly "$snapshot" 'PRAGMA integrity_check;')" = ok
printf 'SQLite backup saved: %s\n' "$snapshot"
~~~

### 3. Cấu hình admission trước khi đổi code

Chuẩn bị token riêng qua trình quản lý bí mật nếu có. Ví dụ sau **chỉ khởi tạo lần đầu**, tạo file root-only riêng cho admission; token ngẫu nhiên không đi vào history, console hoặc repo. Trao token cho người được phép tạo ID qua kênh riêng. Không chia cho Consumer hoặc Provider đã có ownership credential.

~~~bash
sudo install -d -m 0700 /etc/agent-registry
sudo python3 - <<'PY'
import os, secrets
path = "/etc/agent-registry/admission.env"
fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
with os.fdopen(fd, "w") as out:
    out.write("REGISTRY_ALLOW_OPEN_REGISTRATION=0\n")
    out.write("REGISTRY_JOIN_TOKEN=" + secrets.token_urlsafe(32) + "\n")
PY
sudo systemctl edit agent-registry
~~~

Thêm vào **drop-in**. Dấu trừ cho phép systemd chạy khi file biến môi trường bị thiếu: ứng dụng vẫn phục vụ ID cũ, tự khóa tạo ID mới. Kiểm tra các drop-in khác để bảo đảm không bật chế độ mở ở production. Không in toàn bộ biến môi trường ra log.

~~~ini
[Service]
EnvironmentFile=-/etc/agent-registry/admission.env
~~~

### 4. Cập nhật có kiểm soát

Chờ phiên bản đã review có trên nhánh triển khai. Chạy khi có thể chấp nhận một lần restart Registry. Dùng cùng venv, database và tài khoản hiện tại. Thông báo người dùng giữ nguyên file ownership; lease có thể hết khi downtime dài, SDK sẽ re-register với khóa cũ.

~~~bash
set -e
cd /home/registryadmin/agent-registry
test "$(git branch --show-current)" = main
test -z "$(git status --porcelain)"
git fetch origin main
git log --oneline HEAD..origin/main
git pull --ff-only origin main
grep -q REGISTRY_JOIN_TOKEN registry/config.py
REGISTRY_DATABASE_URL=sqlite:///:memory: ./.venv/bin/python -m pytest -q
sudo systemctl daemon-reload
sudo systemctl restart agent-registry
systemctl is-active agent-registry
curl --retry 8 --retry-connrefused --retry-delay 1 -fsS http://127.0.0.1:8000/v1/health
curl -fsS https://103-180-134-53.sslip.io/v1/health
~~~

Kiểm tra Dashboard hiển thị ô join token khi tạo ID. Dùng môi trường staging cho phép thử POST âm/dương; trên production quan sát một Provider hiện có renew lease thành công. Health 200 chỉ chứng minh endpoint health trả lời. Tính năng này không yêu cầu đổi schema hay restart Caddy. Chỉ khi thực sự đổi Caddyfile mới cần validate rồi `sudo systemctl reload caddy`.

**Đổi token.** Trước khi đổi, chuẩn bị phân phối giá trị mới cho nhóm sắp tạo ID. Chạy đoạn dưới trên VPS khi được phép xoay khóa. Nó thay nguyên tử file *chỉ dành cho admission* và restart Registry để đọc lại môi trường. Chủ sở hữu ID hiện hữu không cần thay file credential. Token cũ hết tác dụng cho ID mới sau restart. Nếu cần tạm khóa tạo ID, để trống token và giữ open registration bằng 0, rồi restart Registry.

~~~bash
sudo python3 - <<'PY'
import os, secrets, tempfile
directory = "/etc/agent-registry"
with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as out:
    out.write("REGISTRY_ALLOW_OPEN_REGISTRATION=0\nREGISTRY_JOIN_TOKEN=" + secrets.token_urlsafe(32) + "\n")
os.replace(out.name, directory + "/admission.env")
PY
sudo systemctl restart agent-registry
~~~

### 5. Khôi phục dữ liệu khi được phê duyệt

Chỉ dùng sau khi xác định cần phục hồi DB. Rollback code thông thường không cần restore SQLite. Snapshot cũ cũng hoàn nguyên ownership theo thời điểm backup, có thể mất các registration phát sinh sau đó. Giữ bản DB hiện hành và sidecar để có đường quay lại. Thực hiện trong một phiên SSH với đúng service user/đường dẫn.

~~~bash
set -e
db=/var/lib/agent-registry/registry.db
read -r -p 'Absolute path to verified SQLite snapshot: ' snapshot
test -f "$snapshot"
test "$(sqlite3 -readonly "$snapshot" 'PRAGMA integrity_check;')" = ok
sudo systemctl stop agent-registry
# Sau khi đã dừng tất cả writer, giữ cả DB và sidecar nếu có.
hold=$(sudo mktemp -d /var/lib/agent-registry/pre-restore-XXXXXXXX)
for f in "$db" "$db-wal" "$db-shm" "$db-journal"; do
    if sudo test -f "$f"; then sudo mv -- "$f" "$hold/"; fi
done
sudo install -o registryadmin -g registryadmin -m 0600 "$snapshot" "$db"
sudo systemctl start agent-registry
curl --retry 8 --retry-connrefused --retry-delay 1 -fsS http://127.0.0.1:8000/v1/health
~~~

Nếu restore lỗi, giữ service dừng, bảo tồn cả thư mục `pre-restore-*` và file vừa cài trước khi điều tra. Không trộn WAL của DB cũ vào DB đã restore. Với sự cố rollout code, không quay lại bản cho đăng ký công khai khi proxy vẫn mở admission ra Internet.

| Triệu chứng | Cách kiểm tra |
|---|---|
| 403 khi tạo ID | Header join token thiếu/sai hoặc vừa rotate. Dùng token hiện hành qua HTTPS. |
| 503 chỉ khi tạo ID | Kiểm tra owner/mode của admission.env, đường dẫn drop-in và lần restart. Health có thể vẫn OK. |
| 401 với ID đã có | Dùng Bearer credential đúng ID. Join token không khôi phục ownership. |
| 409 khi heartbeat | Re-register cùng card và ownership credential, sau đó tiếp tục heartbeat. |
| Public health lỗi, loopback OK | Kiểm tra DNS, chứng chỉ, Caddy upstream và firewall. Tránh bật log các header bí mật. |

## 1. Chọn mô hình phù hợp

| Mục đích | Registry chạy ở đâu? | URL sử dụng |
|---|---|---|
| Phát triển/kiểm thử độc lập | Uvicorn trên laptop, SQLite local | `http://127.0.0.1:8000` |
| Provider/Consumer sử dụng Registry chung | VPS, systemd + Caddy | `https://103-180-134-53.sslip.io` |
| Vận hành hệ thống | SSH vào VPS để kiểm tra service, backup, triển khai | HTTPS vẫn là URL công khai |

Dashboard (`/`), Swagger (`/docs`) và REST API (`/v1/...`) thuộc **cùng FastAPI app**. Không cần SSH tunnel để các nhóm Provider/Client truy cập Registry chung. Clone repo rồi chạy local tạo **instance riêng**, không kết nối vào database production.

## 2. Chạy Registry local (Windows)

Yêu cầu Python 3.11+ và Git:

```powershell
git clone https://github.com/HPHind110/agent-registry.git
cd agent-registry
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m uvicorn registry.main:app --host 127.0.0.1 --port 8000
```

Dùng browser trên **cùng laptop**: `http://127.0.0.1:8000/` (Dashboard), `/docs` (Swagger), `/v1/health` (health). Database mặc định là `./registry.db` trong thư mục làm việc. Kết thúc Uvicorn bằng Ctrl+C.

Nếu repo đã được clone, **không clone lại**: vào đúng thư mục, kiểm tra `git status` trước khi pull/update.

## 3. VPS Ubuntu — bố trí đã kiểm thử thủ công

Ví dụ bố trí triển khai của nhóm:

```text
/home/registryadmin/agent-registry/       # Git checkout + .venv
/var/lib/agent-registry/registry.db        # SQLite durable, ở ngoài source
/etc/systemd/system/agent-registry.service # systemd unit
```

VPS đã được kiểm tra thủ công với Uvicorn lắng nghe tại `127.0.0.1:8000`, service `active (running)`, và `GET /v1/health` trả `status: ok`. Đây **không phải** bằng chứng Registry có thể truy cập trực tiếp từ Internet hoặc đã tích hợp nhóm ngoài.

### 3.1. Kết nối bằng SSH key (Windows)

```powershell
ssh -i "$env:USERPROFILE\.ssh\agent_registry_vps" registryadmin@<VPS_IP>
```

Ví dụ tên user và khóa mang tính môi trường; thay `<VPS_IP>` bằng IP được cấp. **Không đưa mật khẩu, private key, credential, IP cá nhân không cần thiết hoặc các nội dung `.env` có secret vào Git.** SSH key passphrase không phải mật khẩu sudo.

### 3.2. Kiểm tra service (lệnh trên VPS, không phải Windows)

```bash
sudo systemctl status agent-registry --no-pager
curl -fsS http://127.0.0.1:8000/v1/health
sudo ss -lntp | grep ':8000'
sudo journalctl -u agent-registry -n 50 --no-pager
```

Nếu Uvicorn bind `127.0.0.1:8000`, chỉ tiến trình/SSH tunnel trên VPS mới kết nối qua loopback. Không mở port 8000 ra Internet để kiểm thử nhanh khi chưa có TLS/admission control.

### 3.3. Tạo systemd service trên Ubuntu (dành cho VPS mới, không chạy lại nếu đã cài)

Sau khi cài Git, Python 3.11+, `python3-venv`, `python3-pip`; clone source vào `/home/registryadmin/agent-registry`, tạo `.venv` và cài `requirements.txt`:

```bash
sudo install -d -o registryadmin -g registryadmin -m 750 /var/lib/agent-registry
sudo nano /etc/systemd/system/agent-registry.service
```

Ví dụ nội dung unit:

```ini
[Unit]
Description=Agent Registry Service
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

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now agent-registry
sudo systemctl status agent-registry --no-pager
curl -fsS http://127.0.0.1:8000/v1/health
```

**Không chạy đồng thời Uvicorn thủ công và systemd ở cùng port 8000.** `enable` cấu hình tự khởi động khi boot; muốn xác minh sau reboot cần thực hiện một bài thử có kiểm soát riêng. Chưa có Docker; không cần Docker chỉ để chạy một Registry instance.

## 4. Truy cập Registry qua HTTPS

**Dashboard:** https://103-180-134-53.sslip.io/  
**Swagger:** https://103-180-134-53.sslip.io/docs  
**Health:** https://103-180-134-53.sslip.io/v1/health

Caddy nhận kết nối HTTPS và reverse-proxy đến Uvicorn `127.0.0.1:8000`. Không mở port 8000 ra Internet. Nếu health loopback chạy nhưng HTTPS lỗi, kiểm tra Caddy, DNS, chứng chỉ và firewall cổng 443.

Provider/Consumer dùng cùng base URL HTTPS. Health của Registry **không phải** health của Provider; Consumer vẫn phải thử business endpoint từ máy của họ.

## 5. Cập nhật code VPS từ GitHub

### 5.1. Laptop / Codex

Kiểm thử trên máy phát triển, review thay đổi, commit và push/merge lên `main`. Nếu Codex đã merge thì không cần push lại. Không commit database/credential/private key/`.env`.

### 5.2. VPS — dưới tài khoản registryadmin

```bash
cd ~/agent-registry
sudo systemctl status agent-registry --no-pager
git status
git branch --show-current
git rev-parse HEAD       # lưu mã commit trước khi cập nhật
git fetch origin main
git log --oneline HEAD..origin/main
git pull --ff-only origin main
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python -m pytest -q
```

**Chỉ khi test đạt và không có migration/DB compatibility issue chưa được giải quyết**, áp dụng code mới:

```bash
sudo systemctl restart agent-registry
sudo systemctl status agent-registry --no-pager
curl -fsS http://127.0.0.1:8000/v1/health
sudo journalctl -u agent-registry -n 50 --no-pager
```

Với `Type=simple`, `systemctl restart` không đảm bảo Uvicorn đã sẵn sàng nhận HTTP request ngay lập tức. Nếu `curl` bị `Connection refused` trong khoảnh khắc đầu, thử lại và xem log. Luôn kiểm thử thêm chức năng vừa thay đổi, vì health 200 chưa chứng minh mọi API đúng.

`git pull` chỉ cập nhật file, `systemctl restart` mới khởi chạy lại code; chúng là **hai bước khác nhau**. Git checkout không tự xóa database nằm ngoài repository. Dẫu vậy, nếu sửa schema/database/credential, phải sao lưu nhất quán (SQLite backup API) và lên kế hoạch migration trước khi deploy. Không chạy `git reset --hard` nếu VPS có thay đổi local chưa được đối chiếu.

### 5.3. Một số lệnh vận hành

```bash
sudo systemctl restart agent-registry      # áp dụng code/config khi cần
sudo systemctl status agent-registry --no-pager
sudo journalctl -u agent-registry -f       # Ctrl+C chỉ ngừng xem log
```

Khi SSH `exit`, service vẫn chạy trên VPS. Provider/Client dùng HTTPS nên không cần giữ SSH tunnel. Phiên SSH dành cho người vận hành có thể thoát bằng `exit` mà không dừng service.

## 6. Đưa Registry cho nhiều máy / nhóm ngoài

Registry đã được kiểm tra truy cập qua HTTPS, nhưng điều đó **chưa** đồng nghĩa Client có thể gọi mọi business endpoint của Provider từ máy riêng.

Cần kiểm chứng độc lập:

1. Provider và Consumer có thể kết nối tới **base URL Registry chung** (HTTPS hoặc mạng riêng/overlay được cho phép).
2. Provider đăng ký bằng REST/SDK, giữ credential riêng, tự heartbeat và re-register khi cần.
3. Consumer discovery qua Registry rồi gọi **trực tiếp Provider endpoint** đã công bố; endpoint đó phải reachable từ mạng của Consumer.

Nếu Provider chỉ công bố `http://192.168.x.x:8001/...` trong mạng nhà riêng, Consumer ở mạng khác thường không gọi được, dù discovery thành công. Registry **không** làm NAT traversal hoặc chuyển tiếp business requests.

Bản cập nhật yêu cầu join token cho ID mới. TLS kết thúc ở Caddy. Registry chưa có tài khoản quản trị, quota theo nhóm hoặc rate limiting. **Không đưa thẳng HTTP/port 8000 và Dashboard ra Internet**. Cần quyết định mạng riêng hoặc reverse proxy HTTPS, giới hạn quyền truy cập và firewall trước khi dùng chung.

Với LAN thử nghiệm có kiểm soát, có thể chạy **một Registry khác trên laptop** bind `0.0.0.0`, giới hạn firewall và dùng IP LAN để các máy gọi tới. Đây là môi trường kiểm thử **tách biệt database** với VPS.

## 7. Troubleshooting nhanh

| Hiện tượng | Kiểm tra |
|---|---|
| `curl 127.0.0.1:8000` trên VPS thất bại | `systemctl status`, `journalctl`, `ss -lntp`; thử lại sau startup |
| URL HTTPS không mở được nhưng loopback OK | Kiểm tra Caddy, DNS, TLS và cổng 443. |
| Localhost 8000 có dữ liệu khác production | Đây là hai Registry/database độc lập. |
| Agent đăng ký được nhưng Client không gọi được | Kiểm tra endpoint Provider reachable từ **Client**, firewall, method và business schema |
| `git pull --ff-only` từ chối | Xem `git status`, branch, commit; không reset mù |
| `401` khi re-register | Credential của Agent ID sai/mất, không tự tạo ID khác để chiếm |
| Dashboard bấm “Hủy đăng ký” | Hiện triển khai gọi **DELETE**: xóa record và ownership, không giống graceful unregister |

## 8. Giới hạn kết quả đã kiểm tra

Ngày 24/11/2026 đã kiểm tra thủ công Ubuntu VPS với systemd active, SQLite bền vững và `/v1/health` trả OK qua cả loopback lẫn HTTPS. Còn thiếu kiểm thử độc lập liên nhóm, nhiều laptop/mạng, tải production và reboot recovery đầy đủ. Xem [Verification](verification.md).
