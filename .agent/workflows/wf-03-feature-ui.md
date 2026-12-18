# WORKFLOW 03: Nâng cấp Giao diện, Phân quyền & Đồng bộ PWA
**Phụ trách:** `03_senior_frontend_engineer` + `01_principal_backend_architect` + `05_data_qa_gatekeeper`
**Tham chiếu:** `strict_engineering_cycle.md` (Quy tắc 2, 4, 5), `skill-frontend-edtech.md`, `skill-pwa-sync-engineering.md`, `wf-06-automated-security-and-e2e-gate.md`, `skill-qa-barem.md`.

## Các bước thực hiện
1. **Kiểm tra phân quyền & cô lập 5 workspace:** Áp dụng quy tắc `#authGate` và cách ly DOM theo `skill-frontend-edtech.md` và `skill-backend-architecture.md` (chỉ hiển thị 1 workspace tại một thời điểm, không lộ lối vào/nút Admin).
2. **Hoàn thiện UI & Văn phong sạch:** Xác nhận render `KaTeX` + `marked`, lịch sử hội thoại, 3 gợi ý tiếp theo, feedback `👍/👎`, Canvas trắc nghiệm trong chat, luyện tập 3 dạng, ôn câu sai và responsive (`<= 960px`); rà soát loại bỏ chữ nội bộ thô.
3. **Áp dụng đồng bộ PWA:** Thực hiện quy chuẩn `Network-First`, tăng phiên bản `CACHE_NAME` trong `sw.js`, chuẩn hóa đường dẫn gốc `/` và chặn giao thức `file:///` theo `skill-pwa-sync-engineering.md`.
4. **Kiểm định & Nghiệm thu:** Chạy kiểm tự động nhanh qua `wf-06-automated-security-and-e2e-gate.md` (`--quick`) và nghiệm thu đầy đủ trên cổng `8000` theo `skill-qa-barem.md`.

---

## Quy chuẩn 3 Giao diện (`thcs` / `thpt` / `uni`)
- **Logo & Thành tích:** Giữ **logo sạch** (không gắn nút `×` đè lên logo, và **không để vòng nền trắng/kem chói sau logo khi bật chế độ tối** — dùng khung tối thanh lịch với ánh viền xanh dương nhẹ). *(Ghi chú: đã chốt bỏ mục `Thành tích học tập` trên giao diện Học sinh, hiện trên `index.html` vẫn còn `#studentProgressModal` / `navLabel-progress` — chưa triển khai xóa trên code.)*
- **Nhãn & Nút thống nhất:** Bỏ các nhãn/chức năng thừa **Đảo vai / Đồng hành**; không lặp nút `Tra cứu nhanh` trong khu vực Luyện tập; thống nhất tên gọi `Luyện tập & Sửa lỗi` (THCS) và `Luyện tập & Ôn tập` (THPT / Sinh viên).
- **Sắc xanh PhiTutor & phân hóa 3 độ tuổi (cả nền sáng & nền tối):**
  - `thcs` (Lớp 6–9): Tươi sáng, thân thiện (`#0284C7` nền sáng / `#38BDF8` nền tối), bo góc mềm mại, lời chào gần gũi, dùng **`Chủ đề`** / **`Tất cả bài trong chủ đề`**, nhãn **`Kho kiến thức (6–9)`**.
  - `thpt` (Lớp 10–12): Trưởng thành, sắc nét (`#1D4ED8` nền sáng / `#60A5FA` nền tối — tuyệt đối không dùng màu xám xịt nhợt nhạt), văn phong chững chạc, dùng **`Chương`** / **`Tất cả bài trong chương`**, nhãn **`Kho kiến thức (10–12)`**.
  - `uni` (Sinh viên 6–12): Hiện đại, tinh gọn (`#3730A3` nền sáng / `#818CF8` nền tối), văn phong học thuật, nhãn **`Kho kiến thức (6–12)`**.
- **Bảng đơn vị/hằng số & Chống nộp bài trống:** Bảng `Đổi đơn vị hay nhầm` & `Hằng số Vật lý chuẩn` lọc đúng theo lớp đang chọn; khung công thức tự xuống dòng gọn gàng không tràn ngang; **không bao giờ** cho nộp bài hoặc báo *"Xuất sắc"* khi học sinh chưa trả lời câu nào (`0` câu đã làm).
- **Chuyển động đóng/mở (Accordion):** Chuẩn hóa bằng `grid-template-rows: 0fr -> 1fr` + `opacity` + `transform` (tuyệt đối không bật/tắt cứng bằng `display: none` hay `<details>` thô), kèm tôn trọng `prefers-reduced-motion`.

---

## Quy chuẩn Duyệt UI Mức 3 (`storage/reports/preview_*.html`)
Áp dụng khi nâng cấp luồng mới, nhiều tab, form lớn hoặc biểu đồ (Mức 1 dùng bảng chat; Mức 2 dùng ảnh chụp thật + bảng `Xóa / Sửa / Giữ nguyên` trên chat):

1. **Xuất bản tệp xem trước độc lập:**
   - Lưu đúng 1 tệp HTML offline tại `storage/reports/preview_<ten_hang_muc>_<YYYYMMDD>.html` (đóng gói sẵn CSS/JS nội bộ chạy qua `file:///`, không phụ thuộc CDN/mạng).
   - `<title>` bắt đầu bằng **`[XEM TRƯỚC] `**; đầu trang gắn dải nhãn **`BẢN XEM TRƯỚC — CHƯA SỬA CODE THẬT`**.
   - Xoay vòng tối đa **3 tệp `preview_*.html` mới nhất** trong `storage/reports/` (tự dọn tệp cũ hơn).
   - Tự mở trực tiếp và **tự chụp ảnh soi bố cục** trước khi gửi người dùng.
2. **Bố cục `TRƯỚC → SAU` & Bảo toàn nguyên trạng (Clone-First):**
   - **Phần `TRƯỚC` (viền đỏ nhạt):** ưu tiên **ảnh chụp thật** của web đang chạy rồi vẽ lớp đánh dấu đè (gạch ngang/viền đỏ nét đứt chỗ bỏ hoặc lỗi, tô vàng chỗ đổi chữ/logic); nếu máy chủ chưa chạy thì dùng chính bản chép HTML/CSS gốc từ `index.html`, không tự vẽ lại lệch thực tế.
   - **Phần `SAU` (viền xanh lá nhạt):** lấy đúng biến màu và phông chữ từ `index.html`; gắn nút chuyển **`Sáng / Tối`** và nút co thử **`Desktop / Tablet 834px / Mobile 375px`**. Các thành phần mới phải **bấm thử được thật**.
   - Trích nguyên đoạn HTML/CSS/SVG của khu vực đang xét từ `index.html` (cô lập class/ID bao ngoài), chỉ sửa đúng phần trong phạm vi yêu cầu. Cấm viết tắt kiểu `...`, `(các nút khác)`, `(giữ nguyên)` bên trong khung `SAU`.
3. **Tách hẳn `Chữ UI` và `Ghi chú`:**
   - Bên trong khung `SAU` chỉ chứa **đúng chữ thật sẽ hiển thị trên web app** — cấm chèn ghi chú nội bộ hay mô tả hành vi vào nút, nhãn, tiêu đề hoặc ô nhập.
   - Mọi lời giải thích, lý do đổi, cảnh báo kỹ thuật đặt ở thẻ chú thích riêng **nằm ngoài khung giao diện** (hoặc hộp vàng cuối trang).
4. **Bảng kiểm & Nút `Tải PDF` chỉ thuộc công cụ xem trước:**
   - Cuối trang đặt danh sách kiểm nghiệm thu đánh số `#1, #2, #3...` và bảng kê đối chiếu **`Xóa bỏ / Sửa đổi / Giữ nguyên`** nằm ngoài khung UI.
   - Mọi nút **`Tải cả trang PDF`** / **`Tải PDF`** phải mang lớp `.preview-only .no-print` và nằm **hoàn toàn ngoài khung mockup app thật**; khi chuyển sang **Pha 2**, tuyệt đối KHÔNG chép các nút này vào `index.html`.
