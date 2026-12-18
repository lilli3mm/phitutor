# ARCHITECTURE — PHITUTOR (Flask + Single-HTML PWA + ChromaDB + Multi-Agent Governance)

Tài liệu mô tả kiến trúc kỹ thuật thực tế của **PhiTutor — Gia sư Vật lý AI (Lớp 6–12, SGK Cánh Diều)** và kiến trúc điều phối 4 tầng trong `.agent/` bọc quanh mã nguồn đang vận hành ổn định.

---

## 1. Cây thư mục thực tế

```text
phitutor/
├── GEMINI.md                                   # Bộ định tuyến điều phối trung tâm (Orchestrator)
├── ARCHITECTURE.md                             # Tài liệu kiến trúc hệ thống hiện hành
├── FEATURE_MAP.md                              # Bản đồ tính năng kiểm thử người dùng cuối
├── TONE_EXAMPLES.md                            # Ví dụ mẫu chuẩn giọng điệu sư phạm ("tôi – bạn")
├── LIVE_PROGRESS.md                            # Bảng tiến độ đa phiên hợp nhất (mỗi phiên 1 khối)
├── .agent/                                     # Hệ thống điều phối kỹ thuật (5 Agents, 7 Skills, 7 Workflows)
│   ├── TEAM_CHARTER.md                         # Hiến chương phân công 5 chuyên gia & khóa đa phiên
│   ├── agents/
│   │   ├── 01_principal_backend_architect.md
│   │   ├── 02_staff_ai_rag_engineer.md
│   │   ├── 03_senior_frontend_engineer.md
│   │   ├── 04_physics_curriculum_professor.md
│   │   └── 05_data_qa_gatekeeper.md
│   ├── skills/
│   │   ├── skill-backend-architecture.md
│   │   ├── skill-data-rag.md
│   │   ├── skill-eval-metrics.md
│   │   ├── skill-frontend-edtech.md
│   │   ├── skill-pwa-sync-engineering.md
│   │   ├── skill-qa-barem.md
│   │   └── skill-rag-guardrails.md
│   └── workflows/
│       ├── strict_engineering_cycle.md         # 5 Quy tắc Bất di bất dịch & chu trình 5 bước
│       ├── wf-01-data-sync.md
│       ├── wf-02-eval-benchmark.md
│       ├── wf-03-feature-ui.md
│       ├── wf-04-rag-guardrails-audit.md
│       ├── wf-05-teacher-exam-pipeline.md
│       └── wf-06-automated-security-and-e2e-gate.md
├── prompts/
│   └── tutor_system.md                         # Nguồn System Instruction duy nhất (Phần A runtime, Phần B spec)
├── app.py                                      # Máy chủ Flask (/ , /chat, /teacher, /admin, /exam/<exam_code_id>, /api/*)
├── quiz_service.py                             # Luyện tập 3 dạng, ôn câu sai, auth/session SQLite, system_settings
├── teacher_service.py                          # Ma trận đề Giáo viên, trộn mã đề, phòng thi Azota & xuất Word/Excel
├── admin_data_service.py                       # Đồng bộ dữ liệu Sheets/Excel (Dry Run), quản trị dữ liệu Admin
├── rag_engine.py                               # Pipeline RAG 5 cổng (ask_physics_bot), ChromaDB, offline fallback
├── build_db.py                                 # Lập chỉ mục ChromaDB (vat_ly_canh_dieu_gemini / vat_ly_canh_dieu)
├── eval_benchmark.py                           # Chạy benchmark định lượng 5 chỉ số & xuất báo cáo Excel
├── audit_dataset.py                            # Kiểm toán mmkg_dataset.json, 7 lớp, LaTeX & ảnh
├── verify_system_gates.py                      # Cổng kiểm định tự động chỉ đọc (18 cổng PASS/FAIL)
├── import_excel_to_dataset.py                  # Công cụ nạp/chuyển đổi Excel vào dataset
├── xlsx_reader.py                              # Bộ đọc tệp Excel phục vụ nạp dữ liệu
├── index.html                                  # Giao diện đơn trang 5 không gian tách biệt + KaTeX + marked
├── sw.js                                       # Service Worker PWA (Network-First, CACHE_NAME phitutor-v29)
├── manifest.json                               # Cấu hình PWA
├── logo-phitutor.png                           # Logo ứng dụng
├── static/                                     # Icon & tài nguyên tĩnh PWA (icon-192.png, icon-512.png, .ico)
├── PhiTutor_App.bat                            # Trình khởi chạy App PWA trên Windows (cổng 8000)
├── start_app.bat                               # Trình khởi chạy server & trình duyệt trên Windows
├── mmkg_dataset.json                           # Kho tri thức & câu hỏi (2.668 nodes, 2.286 eval_samples)
├── tests/                                      # Bộ kịch bản kiểm thử tương tác chat & RAG tách biệt
│   ├── rag_edge_cases.json                     # 18 tình huống bẫy/biên (greeting, OOS, thiếu dữ kiện, cô lập lớp, ảnh, MCQ)
│   └── golden_chat_tests.json                  # 21 câu hỏi chuẩn mực phủ đủ 7 khối lớp 6–12
├── chroma_db/                                  # Kho vector cục bộ (chroma.sqlite3)
├── images/                                     # Ảnh SGK gốc và ảnh crop ASCII slug
├── textbooks/                                  # 7 PDF SGK Cánh Diều (SGK KHTN 6..9 CD.pdf, SGK VL 10..12 CD.pdf)
├── storage/
│   ├── phitutor.sqlite3                        # CSDL SQLite (tài khoản, sessions, chat_logs, bài thi, system_settings)
│   ├── pdf_page_offsets.json                   # Bảng bù trang sách in -> trang PDF cho 7 SGK
│   ├── raw_data/                               # Tệp dữ liệu thô Excel/CSV đầu vào
│   ├── exports/                                # Báo cáo xuất (.xlsx, .doc, evaluation_report.xlsx, latest_eval_summary.json)
│   ├── reports/                                # Báo cáo kiểm thử/thẩm định PDF A4
│   └── backups/                                # Bản sao lưu phục hồi an toàn
├── .env.example                                # Mẫu biến môi trường (không chứa key thật)
├── requirements.txt                            # Danh sách thư viện Python
└── README.md                                   # Tài liệu giới thiệu dự án
```

---

## 2. Kiến trúc điều phối 4 tầng

1. **Tầng 1 — Định tuyến trung tâm ([GEMINI.md](file:///c:/Users/maita/OneDrive/File/DuAn_VatLy_RAG/phitutor/GEMINI.md)):**
   - Quy định các điểm neo bất khả xâm phạm (`storage/`, `textbooks/`, `chroma_db/`, `images/`), tham số mặc định thống nhất (`OUT_OF_SCOPE_THRESHOLD = 0.55`, `RAG_TOP_K = 5`, `RAG_TEMPERATURE = 0.20`), và bảng định tuyến **Tác vụ → Workflow → Agent → Skill**.
   - Quy định thứ tự phối hợp đa tầng bắt buộc: **Dữ liệu/Schema (`05`/`04`) → Backend/RAG (`01`/`02`) → Frontend/PWA (`03`) → Kiểm định (`05` qua `wf-06` + `skill-qa-barem.md`)**.
2. **Tầng 2 — Luật & Tiêu chuẩn kỹ thuật (`.agent/skills/`):**
   - Tách rõ luật cho Backend/RBAC (`skill-backend-architecture.md`), Dữ liệu & Offset PDF (`skill-data-rag.md`), Pipeline RAG 5 cổng (`skill-rag-guardrails.md`), Benchmark 5 chỉ số (`skill-eval-metrics.md`), UI EdTech (`skill-frontend-edtech.md`), Đồng bộ PWA (`skill-pwa-sync-engineering.md`) và Barem QA (`skill-qa-barem.md`).
3. **Tầng 3 — Phân quyền sở hữu tệp (`.agent/TEAM_CHARTER.md` & `.agent/agents/01..05*.md`):**
   - Mỗi chuyên gia (`01` Backend, `02` AI/RAG, `03` Frontend/PWA, `04` Chuyên môn Vật lý 6–12, `05` Data & QA Gatekeeper) chỉ có quyền sửa độc lập trên nhóm tệp sở hữu của mình; mọi tác động chéo tầng phải phối hợp theo giao thức, không sửa đè.
4. **Tầng 4 — Chu trình thực thi & Kiểm định (`.agent/workflows/`):**
   - Mọi thay đổi bám theo `strict_engineering_cycle.md` và nhánh công việc tương ứng (`wf-01`..`wf-05`), kiểm tra nhanh bằng `python -u verify_system_gates.py --quick` (chỉ chạy đủ 18 cổng tại `wf-06-automated-security-and-e2e-gate.md` khi tách `index.html`, đổi lớn lõi RAG/SQLite hoặc phát hành).

---

## 3. Các luồng xử lý chính

1. **Luồng Hỏi – Đáp RAG 5 cổng (`/api/chat`):**
   - Giao diện `index.html` gửi câu hỏi, khối lớp (`6–12`), ảnh đính kèm (nếu có), lịch sử hội thoại và hồ sơ học sinh tới `app.py`.
   - `rag_engine.py` (`ask_physics_bot`) thực thi 5 cổng kiểm soát: (1) Router xã giao / luyện tập / chặn phi Vật lý, (2) Khóa cứng phạm vi lớp `6–12` trên `chroma_db/` (`vat_ly_canh_dieu_gemini` / fallback `vat_ly_canh_dieu`), (3) Đọc ngưỡng động từ SQLite (`system_settings`: `0.55`, `5`, `0.20`), lọc ảnh trùng qua `seen_images` và ánh xạ `#page=<pdf_page>` qua `storage/pdf_page_offsets.json`, (4) Nạp `prompts/tutor_system.md` (chỉ Phần A) sinh phản hồi chuẩn LaTeX, (5) Hậu kiểm `check_output_guardrail()` và fallback `_build_offline_sgk_reply()` khi mất kết nối/quota.
2. **Luồng Luyện tập & Phòng thi Giáo viên chuẩn Azota:**
   - *Học sinh tự luyện:* `/api/quiz/filters`, `/api/quiz/generate`, `/api/quiz/submit`, `/api/quiz/wrong-questions` qua `quiz_service.py` với 3 dạng (`trac_nghiem`, `dung_sai`, `tra_loi_ngan`) và ôn lại câu sai (các endpoint lưu/truy vấn dữ liệu cá nhân `/api/chat/sessions`, `/api/quiz/submit`, `/api/quiz/wrong-questions` bắt buộc xác thực phiên và đối chiếu `user_id` chống IDOR).
   - *Giáo viên & Phòng thi:* `/api/teacher/exams/generate`, `/api/teacher/exams/publish`, `/api/teacher/exams`, `/api/teacher/exams/<exam_code_id>/release-scores`, xuất Word (`/api/teacher/export-word`) và Excel (`/api/teacher/exams/<exam_code_id>/export-xlsx`) qua `teacher_service.py` (lọc theo `created_by` của giáo viên đang đăng nhập, chỉ `admin` xem toàn bộ); thí sinh làm bài tại `/exam/<exam_code_id>` (`/api/exam/<exam_code_id>/*`) chỉ nhận metadata trước khi bắt đầu, chỉ nhận `paper` sau `start_published_exam_attempt()`, bắt buộc đối chiếu `attempt_token` khi nộp bài, với 3 chế độ công bố điểm (`hide_all`, `score_only`, `score_and_answers`) khóa ở server.
3. **Luồng Phân quyền 3 vai trò & Cách ly giao diện:**
   - Backend tách session (`auth_sessions`, `teacher_sessions`, `admin_sessions`), băm mật khẩu `PBKDF2-HMAC-SHA256`, khóa đăng ký công khai `/api/auth/register` chỉ cấp vai trò `student` (tài khoản `teacher` yêu cầu quyền `admin` hoặc `TEACHER_INVITE_CODE`), bảo vệ `/api/admin/*` bằng `@require_admin`, `/api/teacher/*` bằng `@require_teacher_or_admin`, và tắt `debug` mặc định theo biến môi trường `FLASK_DEBUG`.
   - Frontend `index.html` cô lập 5 container (`#authGate`, `#student-workspace`, `#teacher-workspace`, `#admin-workspace`, `#exam-workspace`), tại một thời điểm chỉ hiển thị 1 khung và đồng bộ cache qua `sw.js` (`Network-First`, định danh `phitutor-v<N>`).
4. **Luồng Đồng bộ Dữ liệu, ChromaDB & Benchmark:**
    - Dữ liệu mới từ Google Sheets hoặc `storage/raw_data/` đi qua `POST /api/admin/sync-dataset` (`admin_data_service.py`, hỗ trợ **Dry Run**) → kiểm toán bằng `audit_dataset.py` → lập chỉ mục `build_db.py` / `/api/admin/sync-vectors` → đánh giá định lượng `eval_benchmark.py` / `/api/benchmark/run` xuất `storage/exports/evaluation_report.xlsx` và kiểm chứng nhanh qua `verify_system_gates.py --quick` (hoặc đủ 18 cổng khi phát hành).
   - Các kịch bản kiểm thử tương tác chat & RAG (tình huống bẫy biên tại `tests/rag_edge_cases.json` và bộ câu chuẩn 7 khối lớp tại `tests/golden_chat_tests.json`) được tách độc lập khỏi `mmkg_dataset.json` để giữ sạch kho học liệu SGK.

---

## 4. Nguyên tắc bảo toàn

- Mọi nâng cấp tiếp theo thực hiện trực tiếp trên cấu trúc phẳng tại thư mục gốc (`app.py`, `quiz_service.py`, `teacher_service.py`, `admin_data_service.py`, `rag_engine.py`, `build_db.py`, `eval_benchmark.py`, `index.html`, `sw.js`, `manifest.json`, `mmkg_dataset.json`, `PhiTutor_App.bat`, `start_app.bat`); tuyệt đối không tự ý tách thành `backend/` và `frontend/` để giữ nguyên đường dẫn tuyệt đối `/` của PWA và kịch bản khởi chạy trên Windows.
- Bảo toàn nguyên vẹn dữ liệu gốc và các cửa một chiều (`storage/phitutor.sqlite3`, 7 PDF trong `textbooks/`, kho `chroma_db/`, ảnh crop đang tham chiếu trong `images/`).
