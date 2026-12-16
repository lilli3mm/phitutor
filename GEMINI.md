# GEMINI.md — Bộ não Điều phối Trung tâm & Nội quy PhiTutor

Tài liệu này kế thừa **Global Engineering Rules**, đóng vai trò **Orchestrator trung tâm** cho hệ thống **PhiTutor — Gia sư Vật lý AI (Lớp 6–12, SGK Cánh Diều)**.

---

## 1. Kiến trúc, Dữ liệu & Ảnh
- **Ngăn xếp:** Flask (`app.py`), Luyện tập & SQLite (`quiz_service.py`), Phòng thi (`teacher_service.py`), Đồng bộ Admin (`admin_data_service.py`), Lõi RAG 5 cổng (`rag_engine.py`), PWA (`index.html`, `sw.js`, `manifest.json`), Kiểm định (`verify_system_gates.py`).
- **Phạm vi chương trình:** Đủ **7 khối lớp `6–12`** theo SGK **Cánh Diều** (KHTN mạch Vật lý 6–9; Vật lý 10–12) + chế độ mở rộng `uni`. Cô lập theo khối lớp, chặn tuyệt đối thuần Hóa học / Sinh học.
- **System Instruction & Tham số RAG:** Runtime chỉ nạp **Phần A** của [prompts/tutor_system.md](file:///c:/Users/maita/OneDrive/File/DuAn_VatLy_RAG/phitutor/prompts/tutor_system.md). Mặc định: `OUT_OF_SCOPE_THRESHOLD = 0.55`, `RAG_TOP_K = 5`, `RAG_TEMPERATURE = 0.20`.
- **Sơ đồ dữ liệu & ảnh:**
  - `textbooks/`: 7 tệp PDF SGK gốc (bất khả xâm phạm).
  - `images/`: Kho ảnh SGK, lọc sạch theo chuẩn `STT*_anh.png` và `_crop_` (không xóa/đổi tên hàng loạt).
  - `mmkg_dataset.json`, `chroma_db/`, `storage/phitutor.sqlite3`: Bất khả xâm phạm; mọi câu hỏi mới chỉ đi qua Google Sheet/Excel nguồn rồi đồng bộ qua `import_excel_to_dataset.py` hoặc `admin_data_service.sync_dataset()`.
- **Quy chuẩn 3 giao diện (`thcs` / `thpt` / `uni`):**
  - Thống nhất mục **Thành tích học tập** giữa các khối; giữ **logo sạch** (không gắn nút `×` đè lên logo, và **không để vòng nền trắng/kem chói sau logo khi bật chế độ tối** — dùng khung tối thanh lịch với ánh viền xanh dương nhẹ).
  - Bỏ các nhãn/chức năng thừa **Đảo vai / Đồng hành**; không lặp nút `Tra cứu nhanh` trong khu vực Luyện tập; thống nhất tên gọi `Luyện tập & Sửa lỗi` (THCS) và `Luyện tập & Ôn tập` (THPT / Sinh viên).
  - **Sắc xanh PhiTutor & phân hóa 3 độ tuổi (cả nền sáng & nền tối):**
    - `thcs` (Lớp 6–9): Tươi sáng, thân thiện (`#0284C7` nền sáng / `#38BDF8` nền tối), bo góc mềm mại, lời chào gần gũi, dùng **`Chủ đề`** / **`Tất cả bài trong chủ đề`**, nhãn **`Kho kiến thức (6–9)`**.
    - `thpt` (Lớp 10–12): Trưởng thành, sắc nét (`#1D4ED8` nền sáng / `#60A5FA` nền tối — tuyệt đối không dùng màu xám xịt nhợt nhạt), văn phong chững chạc, dùng **`Chương`** / **`Tất cả bài trong chương`**, nhãn **`Kho kiến thức (10–12)`**.
    - `uni` (Sinh viên 6–12): Hiện đại, tinh gọn (`#3730A3` nền sáng / `#818CF8` nền tối), văn phong học thuật, nhãn **`Kho kiến thức (6–12)`**.
  - **Bảng đơn vị/hằng số & Chống nộp bài trống:** Bảng `Đổi đơn vị hay nhầm` & `Hằng số Vật lý chuẩn` lọc đúng theo lớp đang chọn; khung công thức tự xuống dòng gọn gàng không tràn ngang; **không bao giờ** cho nộp bài hoặc báo *"Xuất sắc"* khi học sinh chưa trả lời câu nào (`0` câu đã làm).

---

## 2. 4 Luật Chống Lặp & An Toàn (BẮT BUỘC)

1. **Auto-Backup:** Luôn copy tệp gốc vào `storage/backups/` kèm timestamp trước khi ghi đè bất kỳ tệp mã nguồn hoặc cấu hình nào.
2. **Đọc theo Mỏ neo (Anchor-First):** Cấm đọc cả tệp lớn (`index.html`, `rag_engine.py`, `quiz_service.py`, `app.py`). Chỉ nạp `GEMINI.md` + tra cứu tọa độ trong [CODE_MAP.md](file:///c:/Users/maita/OneDrive/File/DuAn_VatLy_RAG/phitutor/CODE_MAP.md), dùng `grep_search` tìm đúng dòng hiện tại và đọc trọn phạm vi hàm/khối mục tiêu rồi mới sửa. **KHÔNG** tự động mở đọc lại `ARCHITECTURE.md`, `FEATURE_MAP.md` hay `LIVE_PROGRESS.md` trừ khi người dùng yêu cầu.
3. **Phân tầng Gate (CẤM chạy 17 gates bừa bãi):**
   - Tuyệt đối **KHÔNG** chạy `python -u verify_system_gates.py` (17 gates) sau các lượt sửa giao diện, CSS/JS, sửa 1–2 hàm nhỏ, chỉnh prompt hay cập nhật tài liệu.
   - **Mặc định bắt buộc:** Mọi lượt sửa thông thường chỉ chạy `python -u verify_system_gates.py --quick` (~1,1 giây).
   - **Chỉ được chạy đủ 17 gates** ở đúng 3 trường hợp: (a) sau khi tách `index.html` thành nhiều tệp, (b) sau khi thay đổi lớn lõi RAG/SQLite, hoặc (c) khi người dùng viết rõ trong prompt *"chạy đủ 17 gates"*.
4. **Quy chuẩn Báo cáo (Không tự xuất PDF):**
   - Báo cáo **$\le 15$ dòng**: in thẳng lên khung chat, **không tạo tệp mới**.
   - Báo cáo **$> 15$ dòng**: lưu vào `storage/reports/<ten>_YYYYMMDD_HHMM.md` và chỉ tóm tắt tối đa 8–10 dòng trên chat kèm đường dẫn tệp. Tuyệt đối **không** tự chạy script chuyển `.md` sang `.pdf` trừ khi người dùng yêu cầu xuất PDF.

---

## 3. Bảng Định tuyến Điều phối (Tác vụ → Workflow → Agent → Skill)

| Nhóm tác vụ | Workflow (`.agent/workflows/`) | Agent (`.agent/agents/`) | Skill (`.agent/skills/`) |
| :--- | :--- | :--- | :--- |
| Sửa dữ liệu, PDF offset, ảnh, ChromaDB | `wf-01-data-sync.md` | `02_staff_ai_rag_engineer.md` | `skill-data-rag.md`, `skill-qa-barem.md` |
| Chạy Benchmark & xuất Excel | `wf-02-eval-benchmark.md` | `02_staff_ai_rag_engineer.md` | `skill-eval-metrics.md` |
| Sửa UI, RBAC, đồng bộ cache PWA | `wf-03-feature-ui.md` | `03_senior_frontend_engineer.md` + `01` | `skill-frontend-edtech.md`, `skill-pwa-sync-engineering.md` |
| Sửa pipeline RAG / `prompts/tutor_system.md` | `wf-04-rag-guardrails-audit.md` | `02_staff_ai_rag_engineer.md` + `04` | `skill-rag-guardrails.md`, `skill-data-rag.md` |
| Sửa đề thi Giáo viên / phòng thi | `wf-05-teacher-exam-pipeline.md` | `01_principal_backend_architect.md` + `03` | `skill-backend-architecture.md`, `skill-frontend-edtech.md` |
| Kiểm định & nghiệm thu bàn giao | `wf-06-automated-security-and-e2e-gate.md` | `05_data_qa_gatekeeper.md` | `skill-qa-barem.md` |
| Cập nhật bản đồ tọa độ `CODE_MAP.md` | `sync-map.md` | `05_data_qa_gatekeeper.md` | `skill-backend-architecture.md` |

---

## 4. Điều phối Đa phiên & Đồng bộ Liên hoàn

- **`LIVE_PROGRESS.md`:** Luôn giữ nguyên các khối `## Phiên: ...` đang `[Đang làm]` của phiên khác; chỉ thêm/cập nhật khối của mình. Không tranh chấp cổng `8000` hay ghi đè đồng thời vào dữ liệu gốc.
- **Proactive Ripple-Effect Sync:** Khi đổi tham số, tên tệp, số cổng hoặc kiến trúc, chủ động rà và đồng bộ các tệp tài liệu liên quan, rồi ghi mục **Rà soát ảnh hưởng chéo** ở cuối báo cáo.
- **Sổ cái câu hỏi lỗi L6–12:** Mọi câu hỏi lỗi phát hiện khi kiểm tra đều nối tiếp vào [tong_hop_cau_hoi_chatbot_L6_12.json](file:///c:/Users/maita/OneDrive/File/DuAn_VatLy_RAG/phitutor/storage/reports/tong_hop_cau_hoi_chatbot_L6_12.json) và chạy `python -u master_question_report.py`.

---

## QUY CHUẨN NGÔN NGỮ BÁO CÁO TRÊN KHUNG CHAT (BẮT BUỘC)
Khi trả lời hoặc báo cáo kết quả trực tiếp trên khung chat cho người dùng, BẮT BUỘC dùng **tiếng Việt đời thường, dễ hiểu**:
1. **Cấm dùng thuật ngữ lập trình trên khung chat:** Không chèn tên hàm, tên biến, tên lớp (như `_make_genai_client`, `retrieve_context`, `is_test_simulation`) hay từ viết tắt kỹ thuật (`E2E`, `LLM`, `cold-start`, `gap`, `cache`, `token`, `payload`, `fallback`). Hãy diễn đạt bằng ngôn ngữ bình thường (ví dụ: "khâu tìm sách giáo khoa", "giữ sẵn kết nối", "lần chạy đầu tiên", "phần thời gian chênh lệch").
2. **Đơn vị dễ đọc:** Luôn đổi thời gian sang **giây** làm tròn 1 chữ số thập phân (ví dụ `3,3 giây` thay vì `3307.3 ms`).
3. **Trình bày gọn 3 ý:** (1) Đã làm xong việc gì, (2) Kết quả thực tế người dùng thấy được, (3) Điểm cần lưu ý (nếu có).
4. **Tách riêng chi tiết kỹ thuật:** Nếu cần ghi lại tên hàm, dải dòng code, tên tệp sao lưu để phục vụ lập trình sau này, chỉ ghi vào mục **"Phụ lục kỹ thuật"** ở cuối tệp báo cáo trong `storage/reports/` hoặc trong `CODE_MAP.md`, không đưa lên khung chat (trừ khi người dùng hỏi thẳng tên tệp/dòng code).

---

## QUY CHUẨN TỰ ĐỘNG ĐỒNG BỘ SAU MỌI THAY ĐỔI (BẮT BUỘC)
Trước khi kết thúc bất kỳ lượt chỉnh sửa nào và gửi báo cáo cho người dùng, BẮT BUỘC tự kiểm tra và hoàn tất đủ 4 mục đồng bộ sau (không để thay đổi một chỗ mà bỏ sót chỗ liên quan):
1. **Đồng bộ Bản đồ (`CODE_MAP.md`):** Nếu thêm/xóa hàm, route, hoặc làm dịch chuyển đáng kể dải dòng ở tệp đã lập chỉ mục, bắt buộc cập nhật lại ngay tọa độ tương ứng trong `CODE_MAP.md`.
2. **Đồng bộ Nội quy & Quy trình (`GEMINI.md`, `.agent/*`):** Nếu người dùng thay đổi quy tắc làm việc hoặc cách báo cáo, bắt buộc rà soát và cập nhật đồng loạt cả `GEMINI.md` lẫn các tệp quy trình liên quan trong `.agent/` để không còn luật cũ đá luật mới.
3. **Đồng bộ Liên kết chéo (Backend ↔ Prompt ↔ Frontend ↔ PWA):** Khi sửa tên trường dữ liệu, nhãn hiển thị, đường dẫn tài nguyên hoặc danh sách tệp tách rời, bắt buộc kiểm tra các đầu nối liên quan (`app.py`, `prompts/`, `sw.js`, `verify_system_gates.py`) xem có cần khớp theo hay không; nếu nằm ngoài phạm vi lượt sửa hiện tại thì phải cảnh báo rõ trong báo cáo.
4. **Dọn sạch & Kiểm chứng nhanh:** Xóa toàn bộ script chạy thử tạm, xác nhận dữ liệu gốc không đổi và chạy `python -u verify_system_gates.py --quick` trước khi chốt lượt.
