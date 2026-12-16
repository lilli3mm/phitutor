# PHITUTOR ENGINEERING TEAM CHARTER
Hiến chương phân công 5 chuyên gia cho hệ thống **PhiTutor — Gia sư Vật lý AI (Lớp 6–12, SGK Cánh Diều)**.
- **Kiến trúc chuẩn:** Flask + SQLite (`app.py`, `quiz_service.py`, `teacher_service.py`, `admin_data_service.py`, `storage/phitutor.sqlite3`), RAG/ChromaDB (`rag_engine.py`, `eval_benchmark.py`, `build_db.py`, `chroma_db/`), Single-HTML PWA (`index.html`, `sw.js`, `manifest.json`), Tư liệu (`mmkg_dataset.json`, `images/`, `textbooks/`).
- **Quy chuẩn chung:** Mọi tác vụ kỹ thuật bắt buộc tuân thủ bảng định tuyến tại `GEMINI.md` và **5 Quy tắc Bất di bất dịch** tại `.agent/workflows/strict_engineering_cycle.md`. **Bỏ nghi thức đóng vai nhiều agent tuần tự:** Không tự tạo hội thoại qua lại giữa 5 vai trò agent; thực thi thẳng vào kỹ thuật, chỉ nạp `GEMINI.md` + tra cứu tọa độ trong `CODE_MAP.md`.

## Tổ đội 5 Chuyên gia (`.agent/agents/`)
1. **01 — Principal Backend Architect (`01_principal_backend_architect.md`):** API Flask (`/api/*`), SQLite, RBAC 3 vai trò, phòng thi Azota `/exam/<exam_code>`, phục vụ PDF/Excel tĩnh.
2. **02 — Staff AI & RAG Engineer (`02_staff_ai_rag_engineer.md`):** Pipeline RAG 5 cổng, ChromaDB (`gemini-embedding-001`), hiệu chuẩn PDF, đánh giá định lượng.
3. **03 — Senior Frontend Engineer (`03_senior_frontend_engineer.md`):** `index.html`, `KaTeX`, Canvas trắc nghiệm trong chat, UI Giáo viên/Phòng thi, đồng bộ PWA (`sw.js`).
4. **04 — Physics Curriculum Professor (`04_physics_curriculum_professor.md`):** Chuẩn kiến thức Vật lý/KHTN Cánh Diều 6–12, `prompts/tutor_system.md`, `TONE_EXAMPLES.md`, LaTeX, đơn vị SI, ma trận 3 mức độ × 3 dạng câu hỏi.
5. **05 — Data & QA Gatekeeper (`05_data_qa_gatekeeper.md`):** Kiểm toán dữ liệu thật (`mmkg_dataset.json`, `images/`, `textbooks/`), `audit_dataset.py`, `verify_system_gates.py`, đồng bộ Sheet/Excel, nghiệm thu QA.

## Điều phối Đa phiên Song song (Multi-Conversation Lock)
- **Khóa vùng theo chuyên gia:** Mỗi conversation chạy song song chỉ nhận 1 vai trò (`01`–`05`) với danh sách *Tệp sở hữu thực thi chính* tách biệt trong `.agent/agents/01..05*.md`; không tự sửa đè tệp của vai trò khác đang chạy.
- **Nhật ký đa khối trong `LIVE_PROGRESS.md`:** Không tạo thêm tệp tiến độ riêng cho từng phiên; mỗi phiên chỉ cập nhật khối `## Phiên: ...` của riêng mình trong `LIVE_PROGRESS.md` và giữ nguyên mọi khối `[Đang làm]` của phiên khác.
- **Tài nguyên dùng chung:** Không hai phiên nào cùng ghi `mmkg_dataset.json` / `chroma_db/` / `storage/phitutor.sqlite3` hoặc khởi động lại cổng `8000` cùng lúc; khi cần phối hợp đa luồng tự động, kích hoạt `/teamwork`.
