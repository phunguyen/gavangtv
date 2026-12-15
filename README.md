# gavangtv-crawler

Lấy lịch trận (hôm nay + mai) trên GavangTV + link stream HLS (`.m3u8`),
sinh `all.m3u`, chạy định kỳ trên máy (launchd) và publish lên GitHub Pages.

## Cách hoạt động

Một API JSON trả cả lịch trận lẫn link stream của từng BLV:

```
https://gavangtv-api.adviceme.io/api/v1/matches?webType=gavang
```

`main.py` gọi thẳng API bằng HTTP (pure stdlib, **không cần trình duyệt**).

> ⚠️ **(Ghi chú của API cũ `json.vnres.co`, chưa kiểm tra lại với API mới)** API cũ chặn
> theo **quốc gia** (Cloudflare error 1009) — chỉ cho IP trong khu vực (VN). Runner
> GitHub (IP Mỹ) và cả Cloudflare Worker đều bị chặn. Máy bạn ở VN thì gọi được.
> Nên crawl chạy trên Mac; GitHub chỉ dùng để **host** file qua Pages.

## Chạy thử

```bash
python3 main.py            # → output/all.m3u  (+ index.html)
```

Không cần cài gì (chỉ thư viện chuẩn Python 3). Mở `output/all.m3u` bằng
VLC / IINA / OTT Navigator.

## Chạy tự động bằng GitHub Actions (khuyên dùng)

API mới không chặn IP nước ngoài (đã check từ 40 node ở nhiều nước), nên không
cần máy local. `.github/workflows/publish.yml` chạy mỗi 5 phút: crawl → force-push
`all.m3u` + `index.html` (+ `logos/`) thành 1 commit duy nhất lên nhánh `pages`.

1. Push repo lên GitHub.
2. Actions → **publish** → **Run workflow** (lần đầu, để tạo nhánh `pages`).
3. Settings → Pages → **Deploy from a branch** → **`pages`** / **`/ (root)`**.

→ `https://<user>.github.io/<repo>/all.m3u`. Crawl lỗi thì job fail, không đẩy
gì, playlist cũ giữ nguyên.

## Cài đặt chạy tự động (local + GitHub Pages)

**1. Tạo nhánh `pages` + worktree (chạy 1 lần):**
```bash
bash setup-local.sh
```

**2. Bật GitHub Pages từ nhánh `pages`:**
Settings → Pages → Source: **Deploy from a branch** → Branch: **`pages`** / **`/ (root)`**.

**3. Chạy thử deploy 1 lần:**
```bash
bash deploy.sh          # crawl → push lên nhánh pages
```
→ mở `https://<user>.github.io/<repo>/all.m3u`

**4. Cài launchd chạy mỗi 5 phút:**
```bash
cp com.gavangtv.crawler.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.gavangtv.crawler.plist
```
Gỡ: `launchctl unload ~/Library/LaunchAgents/com.gavangtv.crawler.plist`
Log chạy: `deploy.log` trong thư mục repo.

> `deploy.sh` push **1 commit cuộn** (force-push, `--amend`) lên nhánh `pages` nên
> lịch sử không phình dù chạy 5 phút/lần. Nếu crawl fail (API chặn/đổi), `main.py`
> exit ≠ 0 → `deploy.sh` dừng, **không ghi đè** playlist cũ đang publish.

## Biến môi trường

| Biến | Mặc định | Ý nghĩa |
|------|----------|---------|
| `GAVANGTV_API` | `https://gavangtv-api.adviceme.io/api/v1/matches?webType=gavang` | URL API lịch trận. |
| `GAVANGTV_REF` | – | Referer gửi kèm + ghi vào m3u, chỉ khi host stream đòi. |
| `GAVANGTV_OUT` | `output` | Thư mục xuất (`deploy.sh` dùng `public`). |
| `GAVANGTV_INSECURE` | – | `1` = bỏ verify TLS (chỉ khi máy có proxy MITM). |

## Lưu ý

- Yêu cầu: máy phải **bật** lúc muốn cập nhật; đang ở **khu vực không bị chặn** (VN).
- Cần cấu hình SSH push sẵn (đã push tay được là ổn). launchd chạy dưới user của
  bạn; nếu push lỗi auth, thêm `UseKeychain yes` + `AddKeysToAgent yes` vào `~/.ssh/config`.
- Link `.m3u8` có `auth_key`/`txSecret` hết hạn sau ~vài giờ → cần chạy định kỳ.
- 0 trận đang live không phải lỗi (exit 0) — chỉ là hiện không có trận nào phát.
