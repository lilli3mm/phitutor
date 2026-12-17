# GEMINI.md — Bộ não Điều phối Trung tâm & Nội quy PhiTutor

Tài liệu này kế thừa **Global Engineering Rules**, đóng vai trò điều phối cho **PhiTutor — Gia sư Vật lý AI (Lớp 6–12, SGK Cánh Diều)**.

## 0. Quy trình Duyệt 2 Pha (mặc định, trừ khi người dùng ghi "sửa luôn không cần xem trước")
- **Phân tầng xem trước để tránh lãng phí token và tránh vỡ bố cục:**
  - **Mức 1 (sửa Python/backend nhỏ, đổi 1–2 chữ):** trình bày bảng `TRƯỚC → SAU` ngắn ngay trên chat.
  - **Mức 2 (dọn menu, bỏ nút, chỉnh nhãn trên giao diện sẵn có):** dùng **ảnh chụp thật + bảng `Xóa / Sửa / Giữ nguyên`** ngay trên chat (không cắt ghép lại HTML rời dễ rớt thẻ bố cục).
  - **Mức 3 (luồng mới, nhiều tab, form lớn, biểu đồ):** xuất 1 tệp HTML tương tác offline tại `storage/reports/preview_*.html` theo chi tiết trong `.agent/workflows/wf-03-feature-ui.md`.
- **Pha 1 (chỉ đọc):** không sửa code/dữ liệu, không chạy Git; nếu có xuất file xem trước thì **phải tự chụp ảnh và soi bố cục** trước khi gửi; dừng hẳn chờ lệnh **`OK sửa`**.
- **Pha 2 (chỉ chạy sau `OK sửa`):** sao lưu → sửa đúng mục `#` đã duyệt → **khởi động lại máy chủ Python nếu có sửa `.py`** → kiểm thử thật trên server + chụp ảnh đối chiếu.

## 1. Kiến trúc, Dữ liệu & Phạm vi
- **Ngăn xếp:** Flask (`app.py`), Luyện tập & SQLite (`quiz_service.py`), Phòng thi (`teacher_service.py`), Đồng bộ Admin (`admin_data_service.py`), Lõi RAG 5 cổng (`rag_engine.py`), PWA (`index.html`, `sw.js`, `manifest.json`), Kiểm định (`verify_system_gates.py`).
- **Chương trình:** 7 khối `6–12` theo SGK **Cánh Diều** (KHTN mạch Vật lý 6–9; Vật lý 10–12) + chế độ mở rộng `uni` (6–12). Cô lập theo khối lớp, chặn nội dung thuần Hóa học / Sinh học.
- **RAG & System Prompt:** Runtime chỉ nạp **Phần A** của `prompts/tutor_system.md`. Mặc định: `OUT_OF_SCOPE_THRESHOLD = 0.55`, `RAG_TOP_K = 5`, `RAG_TEMPERATURE = 0.20`.
- **Quyền ghi dữ liệu & ảnh:**
  - `textbooks/` (7 PDF SGK gốc), `mmkg_dataset.json`, `chroma_db/`: bất khả xâm phạm; câu hỏi mới chỉ nhập từ nguồn Excel/Google Sheet qua `import_excel_to_dataset.py` hoặc `admin_data_service.sync_dataset()`.
  - `images/`: lọc chuẩn `STT*_anh.png` và `_crop_`; không xóa/đổi tên hàng loạt.
  - `storage/phitutor.sqlite3`: cấm xóa hoặc ghi đè dữ liệu người dùng thật; được phép **thêm bảng mới (`CREATE TABLE IF NOT EXISTS`) hoặc cột mới có mặc định an toàn** sau khi đã sao lưu vào `storage/backups/data/`.
  - **Lưu ý OneDrive:** dự án đang nằm trong thư mục đồng bộ OneDrive, dễ gây khóa tệp SQLite khi nhiều máy ghi đồng thời — không chạy nhiều tiến trình ghi song song và nên tách tệp SQLite/ChromaDB khỏi OneDrive khi vận hành thật.
- **Quy tắc giao diện cốt lõi:** 3 chế độ `thcs` (6–9), `thpt` (10–12), `uni` (6–12); không cho nộp bài hoặc báo "Xuất sắc" khi `0` câu đã làm. Chi tiết màu sắc, logo, chuyển động và duyệt UI nằm trong `.agent/workflows/wf-03-feature-ui.md`.

## 2. Luật An toàn, Tiết kiệm Token & Báo cáo
1. **Sao lưu xoay vòng (1 quy tắc duy nhất):** Trước khi ghi đè tệp code/cấu hình, sao lưu vào `storage/backups/` (giữ tối đa **3 bản mới nhất mỗi tệp**, không tạo `.bak` lẻ ngoài gốc). Tệp dữ liệu ngoài Git sao lưu vào `storage/backups/data/` (tối đa **5 bản**).
2. **Đọc theo mỏ neo:** Cấm đọc nguyên tệp lớn (`index.html`, `rag_engine.py`, `quiz_service.py`, `app.py`). Tra `CODE_MAP.md` + tìm dòng bằng `grep_search`, chỉ đọc đúng hàm/khối cần sửa. Không tự mở `ARCHITECTURE.md`, `FEATURE_MAP.md`, `LIVE_PROGRESS.md` trừ khi người dùng yêu cầu.
3. **Phân tầng kiểm định:** Mặc định chỉ chạy `python -u verify_system_gates.py --quick`. Chỉ chạy đủ **17 gates** khi: (a) tách `index.html` thành nhiều tệp, (b) đổi lớn lõi RAG/SQLite, hoặc (c) người dùng yêu cầu rõ *"chạy đủ 17 gates"*.
4. **Báo cáo trên khung chat:**
   - Dùng **tiếng Việt đời thường, dễ hiểu**, đổi thời gian sang **giây** (1 chữ số thập phân, ví dụ `3,3 giây`); tránh thả thuật ngữ lập trình không cần thiết (chỉ nêu tên tệp/dòng code khi truy nguyên lỗi hoặc người dùng hỏi thẳng).
   - Pha 1: tối đa **8 dòng** (nguyên nhân/hiện trạng + đường dẫn nếu có + điểm cần chốt) và chờ `OK sửa`.
   - Báo cáo ≤ 15 dòng: in thẳng lên chat. Báo cáo > 15 dòng: lưu `storage/reports/<ten>_YYYYMMDD_HHMM.md` và tóm tắt ≤ 8–10 dòng kèm đường dẫn. Không tự xuất PDF trừ khi người dùng yêu cầu.
5. **Bảo mật thông tin đăng nhập & nhật ký chat:** Tuyệt đối **KHÔNG** ghi mật khẩu thô, token/session, hay lịch sử hội thoại người dùng thật vào tệp Excel/báo cáo trong `storage/reports/` (đặc biệt do thư mục nằm trong OneDrive). Khi kiểm thử bằng tài khoản **test giả lập tạm**, chỉ được ghi tên tài khoản test, vai trò và kết quả đạt/lỗi (không lưu mật khẩu thật) và phải dọn tài khoản test sau khi xong.

## 3. Bảng Định tuyến Điều phối

| Nhóm tác vụ | Workflow (`.agent/workflows/`) | Agent (`.agent/agents/`) | Skill (`.agent/skills/`) |
| :--- | :--- | :--- | :--- |
| Sửa dữ liệu, PDF offset, ảnh, ChromaDB | `wf-01-data-sync.md` | `02_staff_ai_rag_engineer.md` | `skill-data-rag.md`, `skill-qa-barem.md` |
| Chạy Benchmark & xuất Excel | `wf-02-eval-benchmark.md` | `02_staff_ai_rag_engineer.md` | `skill-eval-metrics.md` |
| Sửa UI, RBAC, đồng bộ cache PWA | `wf-03-feature-ui.md` | `03_senior_frontend_engineer.md` + `01` | `skill-frontend-edtech.md`, `skill-pwa-sync-engineering.md` |
| Sửa pipeline RAG / `prompts/tutor_system.md` | `wf-04-rag-guardrails-audit.md` | `02_staff_ai_rag_engineer.md` + `04` | `skill-rag-guardrails.md`, `skill-data-rag.md` |
| Sửa đề thi Giáo viên / phòng thi | `wf-05-teacher-exam-pipeline.md` | `01_principal_backend_architect.md` + `03` | `skill-backend-architecture.md`, `skill-frontend-edtech.md` |
| Kiểm định & nghiệm thu bàn giao | `wf-06-automated-security-and-e2e-gate.md` | `05_data_qa_gatekeeper.md` | `skill-qa-barem.md` |
| Cập nhật bản đồ tọa độ `CODE_MAP.md` | `sync-map.md` | `05_data_qa_gatekeeper.md` | `skill-backend-architecture.md` |

## 4. Điều phối Đa phiên & Đồng bộ sau sửa
- **`LIVE_PROGRESS.md`:** Giữ nguyên các khối `[Đang làm]` của phiên khác; chỉ cập nhật khối của mình; không tranh chấp cổng `8000`.
- **Sổ cái câu hỏi lỗi L6–12:** Mọi câu hỏi lỗi phát hiện khi kiểm tra nối tiếp vào `storage/reports/tong_hop_cau_hoi_chatbot_L6_12.json` và chạy `python -u master_question_report.py`.
- **Đồng bộ bắt buộc cuối lượt sửa:** (1) cập nhật `CODE_MAP.md` nếu thêm/xóa hàm, route hoặc dời nhiều dòng; (2) rà ảnh hưởng chéo (`app.py`, `prompts/`, `sw.js`, `verify_system_gates.py`); (3) đồng bộ lại `.agent/` nếu đổi quy tắc; (4) xóa script chạy thử tạm và chạy `--quick` trước khi chốt.
