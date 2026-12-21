# PhiTutor — Gia sư AI Vật lý Đa phương thức (SGK Cánh Diều, Lớp 6–12)

Hệ thống Gia sư AI, Luyện tập & Tổ chức Phòng thi môn Vật lý theo Chương trình GDPT 2018 — Bộ SGK **Cánh Diều**, xây dựng trên kiến trúc **Flask + Single-HTML PWA + ChromaDB + SQLite**.

---

## 1. Cấu trúc Dự án

```text
phitutor/
├── GEMINI.md                     # Bộ định tuyến điều phối trung tâm (Orchestrator)
├── ARCHITECTURE.md               # Kiến trúc kỹ thuật & điều phối 4 tầng
├── FEATURE_MAP.md                # Bản đồ tính năng kiểm thử đầu–cuối
├── TONE_EXAMPLES.md              # Mẫu giọng điệu sư phạm ("tôi – bạn")
├── LIVE_PROGRESS.md              # Bảng tiến độ đa phiên hợp nhất
├── .agent/                       # Khung điều phối (TEAM_CHARTER.md, 5 agents, 7 skills, 7 workflows)
├── prompts/
│   └── tutor_system.md           # Nguồn System Instruction duy nhất (Phần A runtime, Phần B spec)
├── app.py                        # Máy chủ Flask (serve /, /chat, /teacher, /admin, /exam/<exam_code_id>, /api/*)
├── rag_engine.py                 # Pipeline RAG 5 cổng (ChromaDB gemini-embedding-001 / fallback, PDF offset, Guardrails)
├── quiz_service.py               # Luyện tập 3 dạng, ôn câu sai, phản hồi, lịch sử chat & Auth SQLite
├── teacher_service.py            # Ma trận đề Giáo viên, trộn mã đề, phòng thi Azota & xuất Word/Excel
├── admin_data_service.py         # Đồng bộ dữ liệu Sheets/Excel (Dry Run) & quản trị dữ liệu Admin
├── eval_benchmark.py             # Đánh giá Hit Rate@5, MRR, Semantic, AI Judge & xuất Excel
├── build_db.py                   # Lập chỉ mục dữ liệu vào chroma_db/
├── audit_dataset.py              # Kiểm toán mmkg_dataset.json, 7 khối lớp, LaTeX & ảnh
├── verify_system_gates.py        # Cổng kiểm định tự động chỉ đọc (--quick mặc định, đủ 18 cổng khi phát hành)
├── index.html                    # Giao diện đơn trang 5 khung tách biệt (#authGate, Học sinh, Giáo viên, Admin, Phòng thi) + KaTeX
├── sw.js                         # Service Worker PWA (Network-First, CACHE_NAME phitutor-v29)
├── manifest.json                 # Cấu hình PWA
├── PhiTutor_App.bat              # Trình khởi chạy PWA 1-Click trên Windows (cổng 8000)
├── start_app.bat                 # Trình chạy 1-Click trên Windows (cổng 8000 + mở trình duyệt)
├── mmkg_dataset.json             # Kho tri thức (2.780 nodes) & tập kiểm thử (2.286 eval_samples)
├── tests/                        # Bộ kịch bản kiểm thử tương tác chat & RAG tách biệt
│   ├── rag_edge_cases.json       # 18 tình huống bẫy/biên (greeting, OOS, thiếu dữ kiện, cô lập lớp, ảnh, MCQ)
│   └── golden_chat_tests.json    # 21 câu hỏi chuẩn mực phủ đủ 7 khối lớp 6–12
├── chroma_db/                    # Vector store ChromaDB cục bộ (vat_ly_canh_dieu_gemini / vat_ly_canh_dieu)
├── images/                       # Ảnh SGK gốc và ảnh vùng cắt chi tiết (ASCII slug)
├── textbooks/                    # 7 PDF SGK Cánh Diều (SGK KHTN 6..9 CD.pdf, SGK VL 10..12 CD.pdf)
├── storage/
│   ├── phitutor.sqlite3          # CSDL SQLite (tài khoản, sessions, chat_logs, phòng thi, system_settings)
│   ├── pdf_page_offsets.json     # Bảng bù trang sách in -> trang PDF cho 7 SGK
│   ├── raw_data/                 # Cổng tiếp nhận file Excel/CSV chuẩn CT GDPT 2018
│   ├── exports/                  # Báo cáo xuất (.xlsx, .doc, evaluation_report.xlsx)
│   └── reports/                  # Báo cáo kiểm thử/thẩm định PDF A4
├── .env.example                  # Mẫu cấu hình biến môi trường (không chứa key thật)
└── requirements.txt
```

---

## 2. Yêu cầu & Cài đặt

1. **Python 3.10+** (khuyến nghị tạo môi trường ảo `.venv`):
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
2. **Cấu hình biến môi trường:**
   - Sao chép `.env.example` thành `.env`:
     ```bash
     copy .env.example .env
     ```
   - Điền `GEMINI_API_KEY` (hoặc `GEMINI_API_KEYS` ngăn cách dấu phẩy để xoay vòng), và `OPENROUTER_API_KEY` / `QWEN_API_KEY` nếu chạy Qwen Judge (`qwen/qwen3.6-27b`; khi thiếu/lỗi hệ thống tự fallback sang Gemini Cross-Judge).
   - Tài khoản mặc định trong `.env.example`: `ADMIN_USER=admin` / `ADMIN_PASS=1234`, `TEACHER_USER=giaovien` / `TEACHER_PASS=1234` (nên đổi khi triển khai thật), cổng mặc định `PORT=8000`.
   - **Lưu ý bảo mật:** Không bao giờ commit hoặc sao chép `.env` thật hay `credentials.json` lên Google Drive / nơi công cộng; khi cài trên máy sạch, luôn tạo `.env` mới từ `.env.example` và điền `GEMINI_API_KEY` riêng.
   - **Lưu ý OneDrive:** `storage/phitutor.sqlite3` dùng chế độ `WAL` nên nếu đặt dự án trong OneDrive, hãy **tạm dừng đồng bộ OneDrive** khi chạy server để tránh khóa tệp SQLite.

---

## 3. Khởi chạy Ứng dụng & Kiểm định

> **Lưu ý khi chạy lần đầu:** Nếu giải nén từ bản nộp bài sạch chưa có sẵn thư mục `chroma_db/`, hãy chạy lệnh lập chỉ mục vector trước khi mở ứng dụng:
> ```bash
> python build_db.py --sync-gemini
> ```

### Cách 1: 1-Click trên Windows
- Bấm đúp `PhiTutor_App.bat` (mở dạng App PWA) hoặc `start_app.bat`. Hệ thống khởi động Flask tại `http://127.0.0.1:8000` và mở ứng dụng.

### Cách 2: Chạy từ dòng lệnh
```bash
python app.py
```
Mở trình duyệt tại `http://127.0.0.1:8000` (hoặc đặt biến `PORT` trong `.env` nếu muốn đổi cổng).

- **Cổng Đăng nhập (`#authGate`) & Không gian Học sinh (`/` hoặc `/chat`):**
  - Hỏi đáp Gia sư AI theo từng lớp `6–12` (hiển thị công thức `KaTeX`, bảng Markdown, Canvas trắc nghiệm trong chat, 3 gợi ý tiếp theo, nút 👍/👎 phản hồi kèm ảnh, Drawer minh chứng SGK, cửa sổ PDF gốc `#page=<pdf_page>`, lịch sử chat theo tài khoản).
  - Sổ tay công thức Lớp 6–12 & Sổ tay cá nhân.
  - Luyện tập trắc nghiệm 3 dạng (`trac_nghiem`, `dung_sai`, `tra_loi_ngan`), ôn lại câu làm sai, lịch sử điểm và tham gia phòng thi Giáo viên tại `/exam/<exam_code_id>`.
- **Không gian Giáo viên (`/teacher`):**
  - Tạo ma trận đề theo `Lớp (6–12) → Chương → Bài học`, trộn `1–24` mã đề, xuất Word (`.doc`), in PDF A4, phát link phòng thi online chuẩn Azota (`/exam/<exam_code_id>`), kiểm soát chế độ hiển thị điểm (`hide_all`, `score_only`, `score_and_answers`), theo dõi tiến độ nộp bài và xuất bảng điểm `.xlsx`.
- **Không gian Quản trị (`/admin`):**
  - Thống kê kho tri thức, đồng bộ dữ liệu & vector ChromaDB, cấu hình tham số RAG động (`0.55 / 5 / 0.20`), chạy Benchmark `eval_samples`, tải `evaluation_report.xlsx`, quản lý tài khoản và xem nhật ký lỗi/phản hồi.
- **Kiểm định hệ thống tự động (`verify_system_gates.py`):**
  ```bash
  # Kiểm tra nhanh (< 3 giây, mặc định cho mọi lượt sửa thường):
  python -u verify_system_gates.py --quick

  # Chạy đủ 18/18 cổng (khi tách index.html, đổi lớn lõi RAG/SQLite hoặc trước khi nộp/phát hành):
  python -u verify_system_gates.py

  # Chạy 18 cổng nhưng bỏ qua Chrome/Edge headless CDP (Gate 10 & Gate 11) hoặc lọc cổng / khối lớp:
  python -u verify_system_gates.py --fast
  python -u verify_system_gates.py --gates 1,2,3,4,10,11 --skip-browser
  python -u verify_system_gates.py --grade 11 --skip-browser
  python -u verify_system_gates.py --live-llm
  ```

---

## 4. Đồng bộ Vector & Chạy Đánh giá Học thuật

1. **Lập chỉ mục Vector `gemini-embedding-001` (cần `GEMINI_API_KEY` trong `.env`):**
   ```bash
   python build_db.py --sync-gemini
   ```
   *(Hoặc đồng bộ từ Google Sheets / file Excel, CSV chuẩn CT GDPT 2018 trong `storage/raw_data/` qua nút Đồng bộ trên `/admin`, chạy Dry Run trước khi ghi.)*

2. **Chạy Benchmark trên tập `eval_samples` (tối thiểu 50–60 câu) & xuất Excel:**
   ```bash
   # Chỉ đo tầng truy hồi (Hit Rate@5, MRR):
   python eval_benchmark.py --limit 60 --mode retrieval_only

   # Chạy đầy đủ (Hit Rate@5, MRR, Semantic Similarity, AI Judge, Overall Feasibility):
   python eval_benchmark.py --limit 60 --mode full
   ```
   Báo cáo được xuất tại `storage/exports/evaluation_report.xlsx` (gồm 2 sheet `Summary` và `Details`).