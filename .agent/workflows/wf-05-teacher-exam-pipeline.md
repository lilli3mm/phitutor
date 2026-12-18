# WORKFLOW 05: Đề thi Giáo viên & Phòng thi Chuẩn Azota
**Phụ trách:** `01_principal_backend_architect` + `03_senior_frontend_engineer` + `04_physics_curriculum_professor`
**Tham chiếu:** `strict_engineering_cycle.md`, `skill-backend-architecture.md`, `skill-frontend-edtech.md`, `wf-06-automated-security-and-e2e-gate.md`, `skill-qa-barem.md`.

## Các bước thực hiện
1. **4 Tab Không gian Giáo viên (`#teacher-workspace` + `teacher_service.py`):** *(đã có trên code: `#teacherTabClasses`, `#teacherTabCompose`, `#teacherTabRoom`, `#teacherTabResults`)* Kiểm tra chọn bắt buộc 1 Khối lớp (6–12) → Chương → Bài (checkbox kèm đếm câu thật), trộn `1–24` mã đề và đối khớp tổng 3 mức độ.
2. **Phát đề & Vào thi (`/exam/<exam_code>`):** Tạo phòng qua `POST /api/teacher/exams`, kiểm tra copy link 1 chạm; thí sinh nhập Họ tên + Lớp *(đã bỏ `SBD` tự do trên form thi mặc định: `require_sbd: false` trên code)* và bắt đầu làm bài với đồng hồ đếm ngược, ghi nhận ngay trạng thái `Đang làm`.
3. **Bảo mật Hiển thị Điểm:** Kiểm tra 3 chế độ (`hide_all`, `score_only`, `score_and_answers`) và nút `Mở khóa công bố điểm cho học sinh` (`/release-scores`) đúng theo `skill-backend-architecture.md`.
4. **Xuất bản & Bảng điểm:** Kiểm tra In A4, Xuất Word (`/api/teacher/export-word`) giữ đúng công thức + ảnh SGK, và xuất `.xlsx` qua `GET /api/teacher/exams/<exam_code>/export-xlsx`.
5. **Kiểm định & Nghiệm thu:** Chạy kiểm tự động nhanh qua `wf-06-automated-security-and-e2e-gate.md`, nghiệm thu đầy đủ trên cổng `8000` theo `skill-qa-barem.md` và xóa phòng thi test tạm khỏi SQLite.
