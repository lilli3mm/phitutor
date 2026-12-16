# GEMINI.md — Bộ Định Tuyến Điều Phối Trung Tâm & Quy Ước Dự Án PhiTutor

Tài liệu này kế thừa toàn bộ **Global Engineering Rules**, đóng vai trò **Orchestrator trung tâm** và thiết lập các ràng buộc đặc thù cho hệ thống **PhiTutor — Gia sư Vật lý AI (Lớp 6–12, SGK Cánh Diều)**.

---

## 1. Bản đồ Kiến trúc & Điểm neo Cốt lõi

- **Ngăn xếp kỹ thuật:**
  - *Backend & SQLite:* Flask (`app.py`), sinh/chấm luyện tập (`quiz_service.py`), phòng thi & trộn đề (`teacher_service.py`), đồng bộ dữ liệu Admin (`admin_data_service.py`), CSDL `storage/phitutor.sqlite3`.
  - *AI & RAG Core:* Pipeline 5 cổng (`rag_engine.py`), lập chỉ mục (`build_db.py`), đánh giá định lượng (`eval_benchmark.py`), kho vector `chroma_db/` (`vat_ly_canh_dieu_gemini` / `vat_ly_canh_dieu`), bảng bù trang `storage/pdf_page_offsets.json`.
  - *Frontend & PWA:* Single-HTML (`index.html`), Service Worker (`sw.js`, `manifest.json`), tài nguyên `static/`, bộ khởi chạy (`PhiTutor_App.bat`, `start_app.bat`).
  - *Dữ liệu & Kiểm định:* `mmkg_dataset.json`, `images/`, `textbooks/`, `audit_dataset.py`, `verify_system_gates.py`.
- **Phạm vi chương trình:** Đủ **7 khối lớp `6–12`** theo bộ SGK **Cánh Diều** (KHTN mạch Vật lý lớp 6–9; Vật lý lớp 10–12). Tuyệt đối cô lập theo khối lớp và từ chối thuần Hóa học / Sinh học.
- **Nguồn System Instruction duy nhất:** [prompts/tutor_system.md](file:///c:/Users/maita/OneDrive/File/DuAn_VatLy_RAG/phitutor/prompts/tutor_system.md) — runtime chỉ nạp **Phần A**; **Phần B** đặc tả quy chuẩn điều phối.
- **Tham số RAG mặc định thống nhất:** `OUT_OF_SCOPE_THRESHOLD = 0.55` (`0.30–0.85`), `RAG_TOP_K = 5` (`2–8`), `RAG_TEMPERATURE = 0.20` (`0.0–0.5`).
- **Tài nguyên bất khả xâm phạm (Cửa một chiều — Cấm sửa/xóa khi chưa có lệnh duyệt):**
  - Cơ sở dữ liệu SQLite tại `storage/` (`.sqlite3` chứa tài khoản, lịch sử chat, bài thi, điểm số).
  - 7 tệp PDF SGK gốc trong `textbooks/`.
  - Kho vector `chroma_db/` đang chạy ổn định (không tự ý lập chỉ mục ghi đè).
  - Kho ảnh `images/` (không xóa hoặc đổi tên hàng loạt ảnh crop đang được `mmkg_dataset.json` hay `_find_crop_images()` tham chiếu).

---

## 2. Bảng Định tuyến Điều phối (Tác vụ → Workflow → Agent → Skill)

- Mọi yêu cầu kỹ thuật phải tuân thủ **5 Quy tắc Bất di bất dịch** tại `.agent/workflows/strict_engineering_cycle.md`, cơ chế **Proactive Ripple-Effect Sync** (Mục 7) và định tuyến theo bảng sau:

| Nhóm tác vụ | Workflow thực thi (`.agent/workflows/`) | Agent chủ quản (`.agent/agents/`) | Skill bắt buộc (`.agent/skills/`) |
| :--- | :--- | :--- | :--- |
| Sửa dữ liệu, PDF offset, ảnh, ChromaDB | `wf-01-data-sync.md` | `02_staff_ai_rag_engineer.md` (phối hợp `04`, `05`) | `skill-data-rag.md`, `skill-qa-barem.md` |
| Chạy Benchmark & xuất báo cáo Excel | `wf-02-eval-benchmark.md` | `02_staff_ai_rag_engineer.md` (phối hợp `05`) | `skill-eval-metrics.md` |
| Sửa UI, RBAC, đồng bộ cache PWA | `wf-03-feature-ui.md` | `03_senior_frontend_engineer.md` + `01_principal_backend_architect.md` | `skill-frontend-edtech.md`, `skill-pwa-sync-engineering.md`, `skill-backend-architecture.md` |
| Sửa pipeline RAG 5 cổng / `rag_engine.py` / `prompts/tutor_system.md` | `wf-04-rag-guardrails-audit.md` | `02_staff_ai_rag_engineer.md` (phối hợp `04`) | `skill-rag-guardrails.md`, `skill-data-rag.md` |
| Sửa đề thi Giáo viên / phòng thi Azota | `wf-05-teacher-exam-pipeline.md` | `01_principal_backend_architect.md` + `03_senior_frontend_engineer.md` (phối hợp `04`) | `skill-backend-architecture.md`, `skill-frontend-edtech.md` |
| Kiểm định tự động & nghiệm thu bàn giao | `wf-06-automated-security-and-e2e-gate.md` + `strict_engineering_cycle.md` | `05_data_qa_gatekeeper.md` | `skill-qa-barem.md` |

---

## 3. Quy tắc Phối hợp Đa tầng

Khi một yêu cầu chạm nhiều tầng hệ thống, bắt buộc triển khai cuốn chiếu theo đúng thứ tự:
1. **Dữ liệu / Schema / Chuẩn sư phạm** (`05_data_qa_gatekeeper.md` / `04_physics_curriculum_professor.md`)
2. **Backend / RAG Pipeline** (`01_principal_backend_architect.md` / `02_staff_ai_rag_engineer.md`)
3. **Frontend / PWA** (`03_senior_frontend_engineer.md`, nhớ tăng `CACHE_NAME` trong `sw.js`)
4. **Kiểm định & Nghiệm thu** (`05_data_qa_gatekeeper.md` qua `.agent/workflows/wf-06-automated-security-and-e2e-gate.md` + `.agent/skills/skill-qa-barem.md`).

---

## 4. Bằng chứng Hoàn thành Bắt buộc

- Mọi lượt sửa mã nguồn ứng dụng đều phải chạy kiểm định tự động:
  ```bash
  python -u verify_system_gates.py
  ```
  và đạt đủ **15/15 cổng (`ALL 15 GATES PASSED`)** (dùng thêm `--live-llm` khi cần đối chiếu trực tiếp phản hồi Gemini thật).
- Xác nhận thực tế luồng người dùng trực tiếp trên trình duyệt (cổng `8000`, Chrome DevTools), đối chiếu với [FEATURE_MAP.md](file:///c:/Users/maita/OneDrive/File/DuAn_VatLy_RAG/phitutor/FEATURE_MAP.md) và `.agent/skills/skill-qa-barem.md`.

---

## 5. Thói quen Vận hành & Chất lượng Sư phạm

1. **Hỏi trước khi làm với yêu cầu mở (Plan-First):**
   - Nếu yêu cầu của người dùng ngắn hoặc mang tính định hướng (chưa chốt chi tiết kỹ thuật), **không viết code ngay**. Hãy hỏi tối đa 3 câu làm rõ các điểm còn mơ hồ và trình bày kế hoạch ngắn gọn (3–5 bước) để người dùng duyệt trước.
2. **Chống "Context Rot" & Bàn giao gọn cuối phiên:**
   - Giữ mỗi phiên làm việc tập trung đúng 1 mục tiêu duy nhất.
   - Cuối mỗi phiên sau khi đã đạt bằng chứng `PASS`, tự động in một khung **Tóm tắt bàn giao (5–7 dòng)** gồm: *Việc đã xong, trạng thái các cổng kiểm định (`verify_system_gates.py`), và 1 việc tiếp theo cần làm* để người dùng dán sang phiên mới.
3. **Ưu tiên Dữ liệu sạch & Gu sư phạm (Data & Taste First):**
   - Mọi chỉnh sửa đều phải ưu tiên tính chuẩn xác của dữ liệu SGK Cánh Diều (đúng lớp, đúng trang, đúng hình gốc, không trộn Hóa/Sinh) và phong cách gợi mở sư phạm trước khi tối ưu giao diện phụ.
   - Khi chỉnh giọng điệu chatbot, ưu tiên đối chiếu theo các ví dụ mẫu trong tệp [TONE_EXAMPLES.md](file:///c:/Users/maita/OneDrive/File/DuAn_VatLy_RAG/phitutor/TONE_EXAMPLES.md) thay vì tự suy diễn.

---

## 6. Điều phối Đa phiên Song song (Tránh xung đột `LIVE_PROGRESS.md` & Tệp chung)

1. **Chia nhiều khối trong một tệp `LIVE_PROGRESS.md` (không tạo thêm tệp tiến độ rời):**
   - Trước khi chỉnh sửa, luôn đọc `LIVE_PROGRESS.md` và **giữ nguyên** mọi khối `## Phiên: ...` đang còn `[Đang làm]` của các conversation khác.
   - Chỉ thêm mới hoặc cập nhật riêng khối `## Phiên: <Tên ngắn / Phạm vi>` của mình (gồm 3 mục: *Mục tiêu hiện tại*, *Danh sách công việc*, *Nhật ký mới nhất*). Chỉ dọn các khối đã xong `[x]` của phiên cũ khi cần giữ tệp gọn.
2. **Khóa vùng sở hữu tệp theo Agent (`01`–`05`):**
   - Khi mở nhiều conversation cùng lúc trên cùng thư mục dự án, mỗi phiên chỉ nhận **1 miền sở hữu tệp riêng** theo [.agent/TEAM_CHARTER.md](file:///c:/Users/maita/OneDrive/File/DuAn_VatLy_RAG/phitutor/.agent/TEAM_CHARTER.md) và 5 tệp `.agent/agents/01..05*.md`, tuyệt đối không sửa đè tệp thuộc miền của phiên khác đang chạy.
   - Nếu cần nhiều luồng sửa song song trên cùng nhóm tệp cốt lõi (`index.html`, `app.py`, `rag_engine.py`, `mmkg_dataset.json`, `verify_system_gates.py`), dùng `/teamwork` (hoặc tách nhánh/worktree) thay vì chạy đè trên cùng thư mục.
3. **Không tranh chấp cổng `8000` & kho dữ liệu dùng chung:**
   - Tại một thời điểm chỉ 1 phiên được quyền ghi `mmkg_dataset.json`, `storage/phitutor.sqlite3`, `chroma_db/` hoặc khởi động lại Flask cổng `8000`.
   - Phiên không sửa backend Python cần kiểm tra `/api/health` trước; nếu cổng `8000` đang chạy ổn định thì dùng chung, không tự ý tắt hoặc khởi động đè server của phiên khác.

---

## 7. Chủ động Rà quét & Đồng bộ Liên hoàn (Proactive Ripple-Effect Sync)

Không kết thúc lượt khi các tệp liên quan vẫn đang lệch pha. Mỗi khi thay đổi cấu trúc, tham số, tên tệp/đường dẫn, số cổng kiểm định, vai trò Agent, Skill, Workflow hoặc tài liệu kiến trúc:

1. **Tự động dò chuỗi ảnh hưởng (Ripple Scan):** Trước khi bàn giao, rà soát các tệp có liên quan trực tiếp (tham số cấu hình ↔ Skills; quyền sở hữu tệp ↔ `.agent/agents/*` & `GEMINI.md`; số cổng/tên workflow ↔ `wf-06`, `strict_engineering_cycle.md`, `GEMINI.md`; trạng thái phiên/cấu trúc ↔ `LIVE_PROGRESS.md`, `ARCHITECTURE.md`, `README.md`, `FEATURE_MAP.md`).
2. **Chủ động đồng bộ trong phạm vi cho phép:** Nếu phát hiện tệp điều phối/tài liệu nằm trong phạm vi được phép chỉnh sửa đang lệch hoặc lặp mâu thuẫn, tự cập nhật đồng bộ ngay trong cùng lượt thay vì chờ nhắc lại. Nếu chạm vùng khóa cứng (code chạy hoặc dữ liệu gốc khi prompt cấm sửa), liệt kê rõ điểm lệch và đề xuất bước xử lý tiếp theo.
3. **Báo cáo Tác động Chéo bắt buộc ở cuối lượt:** Mọi báo cáo kết quả đều phải có mục **Rà soát ảnh hưởng chéo** ghi rõ:
   - Các tệp khác đã được tự động rà/đồng bộ cùng.
   - Các điểm lệch pha/rủi ro còn tồn đọng (nếu có) và lý do chưa sửa.
