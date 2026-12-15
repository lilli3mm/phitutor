# SKILL: Đồng bộ App PWA & Web (`sw.js`, `index.html`)

## 1. Phạm vi tệp áp dụng
- `sw.js`, `manifest.json`, `index.html`, `static/`
- Script khởi chạy & đóng gói App cục bộ: `PhiTutor_App.bat`, `start_app.bat`.

## 2. Quy tắc & Điều kiện bắt buộc
- **Chiến lược `Network-First` & Phiên bản `CACHE_NAME`:**
  - App Shell & điều hướng (`/`, `/chat`, `/teacher`, `/admin`, `/exam/*`) bắt buộc dùng `Network-First` cho tài liệu HTML/JS/CSS (`index.html`, `sw.js`, `manifest.json`) để bản App PWA và trình duyệt Web luôn đồng nhất; chỉ fallback cache khi mất mạng.
  - Dùng tiền tố thống nhất `phitutor-v<N>` (hiện tại `phitutor-v14` trong `sw.js`). Mỗi lần sửa `index.html`, `manifest.json` hoặc tài nguyên frontend, **bắt buộc tăng `N` lên `N+1`**.
  - Vòng đời Service Worker: `install` gọi `self.skipWaiting()`; `activate` xóa sạch mọi cache khác `CACHE_NAME` và gọi `self.clients.claim()`; `index.html` đăng ký `/sw.js` với `{ updateViaCache: "none" }` và lắng nghe `controllerchange`.
- **Đường dẫn gốc tuyệt đối (`/`) & Chống mở nhầm `file:///`:**
  - Toàn bộ tài nguyên tĩnh (`manifest.json`, `logo-phitutor.png`, `icon-192.png`, `icon-512.png`, `images/...`, `textbooks/...`, `static/...`) **bắt buộc bắt đầu bằng `/`** (hoặc `apiUrl(...)`).
  - Khi phát hiện `window.location.protocol === "file:"`: tự chuyển hướng sang `http://127.0.0.1:8000/` (hoặc hiện hướng dẫn mở qua `PhiTutor_App.bat` / `start_app.bat`), đồng thời `apiFetch()` chuẩn hóa origin về `http://127.0.0.1:8000`.

## 3. Điều cấm
- Cấm cache các request API thay đổi trạng thái (`POST`/`PATCH`/`DELETE`) hoặc các route nhạy cảm (`/api/auth/*`, `/api/chat`, `/api/admin/*`, `/api/teacher/*`, `/api/exam/*`).
- Cấm dùng đường dẫn tương đối `./` cho tài nguyên tĩnh (tránh lỗi 404 tại route con như `/exam/<exam_code>`).
- Cấm chỉnh sửa `index.html` hoặc `manifest.json` mà quên tăng `CACHE_NAME` trong `sw.js`.
