# SKILL: Data & RAG Core (`phitutor`)

## 1. Phạm vi tệp áp dụng
- Dữ liệu gốc & chỉ mục: `mmkg_dataset.json`, `chroma_db/`, `images/`, `textbooks/`, `storage/pdf_page_offsets.json`.
- Tệp mã nguồn dùng schema/chuẩn dữ liệu này: `build_db.py`, `rag_engine.py`, `admin_data_service.py`, `quiz_service.py` (quyền sửa từng tệp tuân thủ phân công trong `.agent/agents/01..05*.md`).

## 2. Quy tắc & Điều kiện bắt buộc
- **Dữ liệu thật, 9 Metadata & Chuẩn LaTeX (Lớp 6–12):**
  - Bao phủ đủ 7 khối lớp (`"6"`–`"12"`): KHTN (mạch Vật lý) Lớp 6–9 và Vật lý Lớp 10–12 (SGK Cánh Diều).
  - Chuẩn hóa Unicode NFC và đủ 9 trường: `mon`, `bo_sach`, `lop`, `chuong`, `bai`, `trang` (số nguyên sạch), `dang_cau_hoi` (`trac_nghiem` | `dung_sai` | `tra_loi_ngan` | `ly_thuyet`), `muc_do` (`nhan_biet` | `thong_hieu` | `van_dung`), `duong_dan_anh`. Giá trị `"ly_thuyet"` tách riêng khỏi ngân hàng câu hỏi luyện tập/đề thi.
  - Mọi lệnh LaTeX (`\frac`, `\vec`, `\Delta`, `\sqrt`, `\omega`, `\lambda`...) trong `title`, `theory`, câu hỏi, phương án và lời giải **bắt buộc bọc trong `$...$` hoặc `$$...$$`**.
  - Đặc tả parser 3 dạng (`quiz_service.py`): `trac_nghiem` (4 phương án `A/B/C/D`, đáp án 1 ký tự), `dung_sai` (4 ý `a/b/c/d`, thang `0.1 / 0.25 / 0.5 / 1.0`), `tra_loi_ngan` (đáp số ngắn kèm dung sai/đơn vị SI). Bản ghi thiếu trường đọc bù tương thích ngược từ `conditions`, `concepts`, `related_images`.
- **ChromaDB, 7 File PDF SGK (`PAGE_OFFSETS`) & Hình ảnh:**
  - Đồng bộ `vat_ly_canh_dieu_gemini` bằng `gemini-embedding-001` (768 chiều, `cosine`); giữ fallback cục bộ `vat_ly_canh_dieu` khi ngoại tuyến. Tham số truy xuất & sinh câu trả lời đọc đồng bộ theo chuẩn (`OUT_OF_SCOPE_THRESHOLD = 0.55`, `RAG_TOP_K = 5`, `RAG_TEMPERATURE = 0.20` — chi tiết pipeline xem `skill-rag-guardrails.md`).
  - Ánh xạ đủ 7 tệp PDF trong `textbooks/`: `SGK KHTN 6..9 CD.pdf` và `SGK VL 10..12 CD.pdf`.
  - `init_textbook_page_offsets()` (`storage/pdf_page_offsets.json`) tính `pdf_page = book_page + page_offset`: Lớp `6, 7, 8, 10` (`offset = 1`); Lớp `11, 12` (`offset = 2`); `SGK KHTN 9 CD.pdf` phân đoạn `trang 1..90 -> offset 1`, `trang >= 91 -> offset 2`. Link chuẩn: `/textbooks/<encoded_filename>#page=<pdf_page>`.
  - Hình minh họa chỉ lấy tối đa 1–2 ảnh thuộc bản ghi top-1/top-2 cùng khối lớp, khử trùng lặp qua `seen_images`; tệp trong `images/` dùng ASCII slug sạch.

## 3. Điều cấm
- Cấm tự ý thêm/xóa câu hỏi trực tiếp trong `mmkg_dataset.json`; mọi câu hỏi mới chỉ được đưa vào qua Google Sheet / Excel nguồn (để người dùng kiểm duyệt), sau đó đồng bộ bằng `import_excel_to_dataset.py` hoặc nút đồng bộ Sheet trong Admin (`admin_data_service.sync_dataset()`).
- Cấm tự sinh câu hỏi giả khi bộ lọc thiếu dữ liệu (trả về trạng thái rỗng kèm thông báo rõ).
- Cấm ghi đè/xóa kho vector `chroma_db/` đang ổn định hoặc sửa/xóa 7 PDF gốc trong `textbooks/` khi chưa được duyệt.
- Cấm để lệnh LaTeX trần ngoài `$...$` / `$$...$$` hoặc dùng ảnh lệch STT (`STT+66`).
