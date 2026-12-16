# WORKFLOW 01: Đồng bộ Dữ liệu, PDF SGK & ChromaDB
**Phụ trách:** `02_staff_ai_rag_engineer` + `04_physics_curriculum_professor` + `05_data_qa_gatekeeper`
**Tham chiếu:** `strict_engineering_cycle.md` (Quy tắc 1, 3, 5), `skill-data-rag.md`, `wf-06-automated-security-and-e2e-gate.md`, `skill-qa-barem.md`.

## Các bước thực hiện
1. **Tiếp nhận nguồn dữ liệu thật (Single Source of Truth):** Tuyệt đối **không tự ý thêm/xóa câu hỏi trực tiếp trong `mmkg_dataset.json`**. Mọi câu hỏi mới chỉ được đưa vào qua Google Sheets (`/export?format=csv` qua `admin_data_service.py`) hoặc tệp `.xlsx`/`.csv` đã duyệt trong `storage/raw_data/` rồi đồng bộ bằng `import_excel_to_dataset.py` hoặc chạy **Dry Run** trước qua `POST /api/admin/sync-dataset` để kiểm tra dòng lỗi, trùng lặp và ảnh thiếu.
2. **Khử trùng lặp & Chuẩn hóa 9 Metadata:** Chuẩn hóa Unicode NFC, khử trùng lặp với `mmkg_dataset.json`, điền đủ 9 trường (`mon`, `bo_sach`, `lop` `6–12`, `chuong`, `bai`, `trang`, `dang_cau_hoi`, `muc_do`, `duong_dan_anh`).
3. **Đối chiếu & Chuẩn hóa ảnh an toàn (`images/`):** Bảo đảm ảnh mới dùng ASCII slug sạch và 100% đường dẫn `images/...` trong `mmkg_dataset.json` tồn tại thực tế; **tuyệt đối không xóa hoặc đổi tên hàng loạt ảnh crop đang được `mmkg_dataset.json` hay `_find_crop_images()` sử dụng**.
4. **Kiểm tra 7 PDF SGK & Hiệu chuẩn trang:** Bảo đảm đủ 7 tệp (`SGK KHTN 6..9 CD.pdf`, `SGK VL 10..12 CD.pdf`) trong `textbooks/`; chạy `init_textbook_page_offsets()` cập nhật `storage/pdf_page_offsets.json` cho URL `/textbooks/<file>#page=<pdf_page>`.
5. **Lập chỉ mục Vector & Kiểm toán:** Chạy `python build_db.py --sync-gemini` (khi được duyệt cập nhật chỉ mục) để nạp đủ `vat_ly_canh_dieu_gemini`, chạy `python audit_dataset.py` và nghiệm thu qua `wf-06-automated-security-and-e2e-gate.md` + `skill-qa-barem.md`.
