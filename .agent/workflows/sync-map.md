# Workflow: Đồng bộ Bản đồ Tọa độ (`CODE_MAP.md`)

Chạy workflow này mỗi khi dự án có thay đổi lớn (tách tệp `index.html`, thêm/xóa route `app.py`, thêm/sửa hàm lớn trong `rag_engine.py`, `quiz_service.py`, `teacher_service.py`, hoặc đổi schema SQLite).

## Các bước thực thi
1. **Chạy script quét AST/Regex tạm** (đặt trong thư mục `scratch/`, bỏ qua `venv/`, `.venv/`, `__pycache__/`, `.git/`, `storage/backups/`) để lấy:
   - Tổng số dòng và dải dòng hàm/class/route của toàn bộ `*.py`.
   - Tọa độ `<style>`, `<script>`, cụm HTML/JS nếu `index.html` (hoặc các tệp tách) thay đổi.
   - `CACHE_NAME` trong `sw.js`, danh sách bảng `storage/phitutor.sqlite3` và số vector `chroma_db/`.
2. **Xóa script tạm ngay sau khi chạy xong.**
3. **Cập nhật `CODE_MAP.md`:** Chỉ sửa các bảng/dải dòng bị lệch so với thực tế.
4. **Kiểm chứng nhanh:** Chạy `python -u verify_system_gates.py --quick` và xác nhận `PASS`.
