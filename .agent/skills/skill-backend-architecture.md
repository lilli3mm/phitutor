# SKILL: Backend, Bảo mật Phân quyền & SQLite (`app.py`)

## 1. Phạm vi tệp áp dụng
- `app.py`, `quiz_service.py`, `teacher_service.py`, `admin_data_service.py`
- Cơ sở dữ liệu & tài liệu tĩnh phục vụ bởi backend: `storage/phitutor.sqlite3`, `textbooks/`, `storage/exports/`.

## 2. Quy tắc & Điều kiện bắt buộc
- **Chuẩn REST API & SQLite:**
  - Mọi endpoint `/api/*` trả JSON UTF-8 (`ensure_ascii=False`) kèm `"status"` (`"ok"` | `"error"` | `"empty"` | `"out_of_scope"`) và HTTP code chuẩn (`200`, `400`, `401`, `403`, `404`, `409`, `500`).
  - `/api/chat` đo và ghi nhận `latency_ms` thực tế vào bảng `chat_logs`.
  - Chỉ chạy `init_sqlite()` **1 lần duy nhất** khi khởi động tiến trình (dùng `PRAGMA user_version` cho migration và `PRAGMA journal_mode=WAL`). **Cảnh báo OneDrive:** vì SQLite chạy ở chế độ `WAL`, cần **tạm dừng đồng bộ OneDrive** khi chạy server/ghi dữ liệu để tránh khóa tệp hoặc xung đột `.sqlite3-wal`/`.sqlite3-shm`.
- **Phân quyền 3 Vai trò (`student` / `teacher` / `admin`) & Bảo mật Auth:**
  - Băm mật khẩu bằng `PBKDF2-HMAC-SHA256` (16-byte salt, `120_000` vòng), đối chiếu qua `hmac.compare_digest`; tách session theo `auth_sessions`, `teacher_sessions`, `admin_sessions`.
  - Bắt buộc gắn `@require_admin` (`401`/`403`) cho mọi route `/api/admin/*`, `/api/benchmark/run`, `GET /api/feedback`; gắn `@require_teacher_or_admin` cho mọi route `/api/teacher/*`.
  - `GET /api/exams/public` chỉ trả thông tin tối giản (`exam_code_id`, `title`, thông số phòng cơ bản), không chứa mảng `submissions`.
  - Bắt buộc xác thực token/OTP phía server cho `/api/auth/reset-password` và chữ ký JWT cho `/api/auth/google`.
  - `/api/exam/<exam_code>/submit` và `/result` kiểm tra `show_score_mode` + `scores_released` phía server; khi `hide_all`, payload JSON không chứa `score_10`, `correct_count` hay `details`.
- **Quản trị, Tham số RAG Chuẩn & Phục vụ PDF:**
  - `/api/admin/users` (`GET`/`POST`/`PATCH`/`DELETE`) vô hiệu hóa session cũ ngay khi đổi vai trò hoặc xóa tài khoản.
  - `/api/admin/settings` lưu bền vững trong `system_settings` và áp dụng ngay không cần khởi động lại theo bộ giá trị chuẩn duy nhất:
    - `OUT_OF_SCOPE_THRESHOLD`: mặc định `0.55` (phạm vi `0.30–0.85`)
    - `RAG_TOP_K`: mặc định `5` (phạm vi `2–8`)
    - `RAG_TEMPERATURE`: mặc định `0.20` (phạm vi `0.0–0.5`)
    - `AI_GENERATOR_MODEL`: mặc định `gemini-3.5-flash-lite` (fallback: `gemini-3.8-flash`, `gemini-3.6-flash`, `gemini-3.1-flash-lite`)
  - `GET /textbooks/<path:filename>` phục vụ 7 PDF SGK trong `textbooks/` với `Content-Type: application/pdf` và `Content-Disposition: inline` để nhảy tới `#page=<pdf_page>`.

## 3. Điều cấm
- Tuyệt đối không trả `GEMINI_API_KEY` / `OPENROUTER_API_KEY` thô về client (chỉ trả boolean hoặc chuỗi mask).
- Cấm chạy lặp `CREATE`/`ALTER TABLE` trên từng HTTP request.
- Cấm tin `{email}` thô từ client ở `/api/auth/google` hoặc lộ `submissions` / điểm thi khi phòng thi bật `hide_all`.
- Cấm tự ý chỉnh sửa giao diện `index.html` hoặc dữ liệu gốc `mmkg_dataset.json` trong phạm vi backend.
