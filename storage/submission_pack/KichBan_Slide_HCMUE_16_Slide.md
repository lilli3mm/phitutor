# KỊCH BẢN THUYẾT TRÌNH 16 SLIDE — ĐỒ ÁN KHAI PHÁ DỮ LIỆU (`2611PHYS1814`)

- **Đề tài:** Xây dựng hệ thống Gia sư Vật lý AI **PhiTutor** hỗ trợ dạy và học theo bộ SGK Cánh Diều (Lớp 6–12)
- **Nhóm thực hiện:** `KPDL_Nhom[CẦN BỔ SUNG: <số>]_VatLi_CanhDieu`
- **Tổng thời lượng trình bày:** **10 phút 00 giây (10:00)** — Phần hỏi đáp (Q&A): **5 phút**
- **Quy chuẩn hình ảnh (HCMUE — QĐ `2399/QĐ-ĐHSP`):** Nền sáng sạch, phong cách phẳng học thuật (flat academic), **2 màu chủ đạo Xanh Cerulean (`#007BA7`) & Đỏ Jasper (`#D73B3E`)**, tỷ lệ `16:9`, không nhồi chữ tiếng Việt dài vào ảnh.
- **Lưu ý mẫu PowerPoint:** Máy hiện có `python-pptx` nhưng chưa có tệp mẫu `HCMUE_PPT Template.pptx` nên xuất kịch bản chi tiết tại tệp Markdown này để nhóm ghép trực tiếp vào template của Trường.

---

## SLIDE 1 — Trang bìa
- **Tiêu đề & Người trình bày:** **TRANG BÌA: GIA SƯ VẬT LÝ AI PHITUTOR (SGK CÁNH DIỀU 6–12)** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 1]` (Trưởng nhóm)
- **Nội dung cô đọng trên slide:**
  - TRƯỜNG ĐẠI HỌC SƯ PHẠM TP. HỒ CHÍ MINH — KHOA VẬT LÝ
  - Học phần: **Khai phá dữ liệu (`2611PHYS1814`)**
  - Đề tài: **PhiTutor — Gia sư Vật lý AI & Công cụ Hỗ trợ Dạy–Học SGK Cánh Diều (Lớp 6–12)**
  - Nhóm: `KPDL_Nhom[CẦN BỔ SUNG: <số>]_VatLi_CanhDieu` | Năm học `2026–2027`
- **Lời dẫn thuyết trình (Speaker Notes) `[0:00 – 0:30 | 30 giây]`:**
  > Kính chào Quý Thầy/Cô và các bạn. Hôm nay, nhóm chúng em xin trình bày đồ án học phần Khai phá dữ liệu với đề tài: **Xây dựng hệ thống Gia sư Vật lý AI PhiTutor** bám sát bộ sách giáo khoa Cánh Diều từ lớp 6 đến lớp 12. Bài trình bày gồm 4 phần chính trong 10 phút: Bối cảnh & Kiến trúc, Dữ liệu & Tiền xử lý, Lõi RAG & Đánh giá định lượng, và Giao diện thực tế cùng kế hoạch Demo.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic vector illustration, 16:9 aspect ratio, clean off-white background, minimalist physics icons (atom orbit, prism light ray, pendulum, open textbook) seamlessly connected to an AI neural network node, strictly using Cerulean Blue (#007BA7) as primary color and Jasper Red (#D73B3E) as accent color, crisp modern geometric style, zero text, no words, no Vietnamese letters.`

---

## SLIDE 2 — Bối cảnh & Bài toán thực tế
- **Tiêu đề & Người trình bày:** **BỐI CẢNH & BÀI TOÁN THỰC TẾ TRONG DẠY–HỌC VẬT LÍ** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 1]`
- **Nội dung cô đọng trên slide:**
  - **Ảo giác & vượt cấp:** LLM phổ thông hay dùng công thức lớp trên cho lớp dưới (vd: dùng $g = 9{,}8\text{ m/s}^2$ cho Lớp 6) hoặc bịa số trang SGK.
  - **Đề thi GDPT 2018 mới:** Kết hợp 3 dạng câu hỏi (Trắc nghiệm, Đúng/Sai 4 ý, Trả lời ngắn) và nhiều hình vẽ/đồ thị.
  - **Áp lực của Giáo viên:** Cần quy trình khép kín từ quản lý lớp, tạo đề, tổ chức thi đến xuất bảng điểm.
- **Lời dẫn thuyết trình (Speaker Notes) `[0:30 – 1:05 | 35 giây]`:**
  > Trong thực tế, các chatbot AI tổng quát thường mắc lỗi vượt cấp, chẳng hạn mang kiến thức lớp 8 hoặc lớp 10 để giải cho học sinh lớp 6, hoặc tự bịa số trang sách giáo khoa. Đồng thời, chương trình GDPT 2018 đòi hỏi học sinh luyện đủ 3 dạng đề mới và giáo viên phải tốn nhiều thời gian cho khâu tạo đề, chấm bài. Đó là lý do nhóm xây dựng PhiTutor để giải quyết đồng bộ cả hai phía: Học sinh và Giáo viên.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic editorial illustration, 16:9 aspect ratio, clean light background, split comparison visual: left side shows tangled question marks and mismatched physics formulas in Jasper Red (#D73B3E), right side shows structured physics textbook layers and clean checkmark badge in Cerulean Blue (#007BA7), minimal geometric style, no text.`

---

## SLIDE 3 — Mục tiêu & 3 Trụ cột chức năng
- **Tiêu đề & Người trình bày:** **MỤC TIÊU ĐỀ TÀI & 3 TRỤ CỘT CHỨC NĂNG** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 1]`
- **Nội dung cô đọng trên slide:**
  - **1. Hỏi–đáp có trích dẫn (RAG Grounding):** Bám sát SGK Cánh Diều 6–12, nhận diện ảnh bài tập, chống giải hộ, chế độ Feynman.
  - **2. Luyện tập & Tạo đề 3×3:** 3 dạng câu (*TN A/B/C/D, Đúng/Sai, Trả lời ngắn*) × 3 mức độ (*NB, TH, VD*).
  - **3. Hỗ trợ toàn diện GV & HS:** Phòng thi trực tuyến, BTVN cho nộp trễ, Trợ lý AI Giáo viên tách biệt.
- **Lời dẫn thuyết trình (Speaker Notes) `[1:05 – 1:40 | 35 giây]`:**
  > Hệ thống PhiTutor tập trung vào 3 trụ cột chức năng: Thứ nhất là Hỏi–đáp Gia sư AI có trích dẫn rõ bài và trang SGK, kiên quyết từ chối ngoài phạm vi và không giải hộ bài tập về nhà. Thứ hai là ngân hàng luyện tập 3 dạng câu hỏi và 3 mức độ theo đúng chuẩn đề mới. Thứ ba là bộ công cụ 4 tab dành riêng cho giáo viên kèm một Trợ lý AI vận hành tách biệt.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic infographic illustration, 16:9 aspect ratio, clean white background, three vertical architectural pillars supporting a glowing geometric dome: pillar 1 with book and magnifying glass, pillar 2 with quiz checklist, pillar 3 with teacher dashboard icon, using Cerulean Blue (#007BA7) and Jasper Red (#D73B3E) palette, no text.`

---

## SLIDE 4 — Kiến trúc tổng thể hệ thống PhiTutor
- **Tiêu đề & Người trình bày:** **KIẾN TRÚC TỔNG THỂ HỆ THỐNG PHITUTOR** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 1]`
- **Nội dung cô đọng trên slide:**
  - **Frontend PWA:** `index.html` (16.436 dòng), `sw.js` (`phitutor-v37`), Responsive Desktop & Mobile.
  - **Backend API:** Flask (`app.py`), phân quyền RBAC (Học sinh / Giáo viên / Admin), bảo vệ `/static/`.
  - **Lõi AI & Lưu trữ:** Pipeline RAG 5 cổng (`rag_engine.py`), `ChromaDB`, `mmkg_dataset.json`, `SQLite` (21 bảng).
- **Lời dẫn thuyết trình (Speaker Notes) `[1:40 – 2:20 | 40 giây]`:**
  > Về kiến trúc, PhiTutor chạy trên nền tảng Web/PWA tối ưu cho cả máy tính lẫn điện thoại. Tầng Backend sử dụng Flask điều phối 3 luồng chính: Lõi RAG 5 cổng truy xuất tri thức từ ChromaDB; Hệ thống Luyện tập & Phòng thi kết nối cơ sở dữ liệu SQLite gồm 21 bảng; và mô-đun Trợ lý AI Giáo viên chạy trên một luồng tách biệt hoàn toàn để đảm bảo an toàn dữ liệu.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat technical system architecture diagram illustration, 16:9 aspect ratio, clean light background, layered modular blocks showing User Device at top, API Gateway in middle, Vector Database cylinder and SQLite database at bottom connected by clean directional arrows, strictly Cerulean Blue (#007BA7) and Jasper Red (#D73B3E), minimalist flat icons, no text.`

---

## SLIDE 5 — Nguồn dữ liệu & Quy trình thu thập (SGK Cánh Diều 6–12)
- **Tiêu đề & Người trình bày:** **NGUỒN DỮ LIỆU & QUY TRÌNH THU THẬP (6–12)** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 2]`
- **Nội dung cô đọng trên slide:**
  - **7/7 SGK Cánh Diều gốc (`textbooks/`):** KHTN 6–9 (mạch Vật lí) & Vật lí 10–12 + `pdf_page_offsets.json`.
  - **Nguồn câu hỏi chuẩn hóa:** Nhập liệu qua Google Sheets / Excel → đồng bộ vào `mmkg_dataset.json`.
  - **Cấu trúc tệp tri thức:** Gồm `nodes` (lý thuyết & câu hỏi), `eval_samples` (2.281) và `unanswerable_samples` (18).
- **Lời dẫn thuyết trình (Speaker Notes) `[2:20 – 2:55 | 35 giây]`:**
  > Tiếp theo là phần dữ liệu — trọng tâm của đồ án Khai phá dữ liệu. Toàn bộ nguồn tri thức được trích xuất trực tiếp từ 7 cuốn SGK Cánh Diều từ lớp 6 đến lớp 12 kèm bảng ánh xạ số trang chính xác. Dữ liệu câu hỏi và lý thuyết được nhóm tổng hợp qua bảng tính cộng tác, sau đó đồng bộ tự động vào kho tri thức trung tâm `mmkg_dataset.json`.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic data pipeline illustration, 16:9 aspect ratio, clean white background, 7 neatly stacked textbooks on the left flowing through a spreadsheet grid into a structured JSON cube on the right, Cerulean Blue (#007BA7) and Jasper Red (#D73B3E) color scheme, crisp vector style, no text.`

---

## SLIDE 6 — Tiền xử lý, làm sạch Unicode, công thức & chuẩn hóa ảnh crop
- **Tiêu đề & Người trình bày:** **TIỀN XỬ LÝ DỮ LIỆU, LATEX & CHUẨN HÓA ẢNH CROP** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 2]`
- **Nội dung cô đọng trên slide:**
  - **Unicode NFC sạch 100%:** `0` bản ghi lỗi tách dấu NFD trên toàn bộ `2.451` câu hỏi.
  - **Chuẩn hóa LaTeX:** Bọc công thức và đơn vị trong `$...$` / `$$...$$`, kiểm tra đóng/mở cặp thẻ.
  - **Ảnh minh họa (`images/`):** `2.391` ảnh `.png` (`180,04 MB`), `1.393` ảnh `_crop_`, **0 link gãy** (`4.448 / 4.448` khớp tệp thật).
- **Lời dẫn thuyết trình (Speaker Notes) `[2:55 – 3:35 | 40 giây]`:**
  > Ở bước tiền xử lý, nhóm tập trung vào ba điểm: Thứ nhất, chuẩn hóa 100% văn bản tiếng Việt sang mã dựng sẵn NFC để không bị lỗi tìm kiếm. Thứ hai, đưa toàn bộ công thức vật lí về chuẩn LaTeX đồng nhất. Thứ ba, cắt gọn gần 1.400 hình vẽ, đồ thị từ SGK thành các tệp PNG không dấu và gắn bằng đường dẫn tương đối—kiểm tra thực tế đạt 0 đường dẫn gãy.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic illustration of data cleaning, 16:9 aspect ratio, clean light background, a funnel transforming messy raw text and crooked image frames into clean mathematical symbols, tidy physics graph cards, and checkmark badges, Cerulean Blue (#007BA7) and Jasper Red (#D73B3E), no text.`

---

## SLIDE 7 — Thống kê bộ dữ liệu thực tế
- **Tiêu đề & Người trình bày:** **THỐNG KÊ BỘ DỮ LIỆU THỰC TẾ (`mmkg_dataset.json`)** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 2]`
- **Nội dung cô đọng trên slide:**
  - **Tổng quy mô:** **2.780** nút sạch (**`0` trùng lặp** sau khi loại 33 bản sao Lớp 7, 8, 11; gồm **329** lý thuyết + **2.451** câu hỏi).
  - **Phân bố từng lớp (tổng nút):** L6 (`183`) · L7 (`348`) · L8 (`561`) · L9 (`468`) · L10 (`448`) · L11 (`421`) · L12 (`351`); **7/7 lớp đều >= 80 câu hỏi**.
  - **Phân bố 3 dạng & 3 mức độ:** TN `1.310` (53,4%) · ĐS `675` (27,5%) · TLN `466` (19,0%) | NB `1.243` · TH `586` · VD `622`.
- **Lời dẫn thuyết trình (Speaker Notes) `[3:35 – 4:15 | 40 giây]`:**
  > Trên màn hình là số liệu thống kê thật từ hệ thống: chúng em có tổng cộng 2.780 nút tri thức sạch (0 trùng lặp), trong đó 2.451 câu hỏi—gấp hơn 4 lần ngưỡng 600 câu của đề bài. Cả 7 khối lớp từ 6 đến 12 đều vượt xa mốc 80 câu mỗi lớp, phân bổ cân đối cả 3 dạng câu hỏi mới và 3 mức độ nhận thức từ Nhận biết đến Vận dụng.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic data visualization illustration, 16:9 aspect ratio, clean white background, clean bar chart with 7 ascending bars and a donut chart beside it representing dataset distribution, strictly Cerulean Blue (#007BA7) and Jasper Red (#D73B3E), crisp minimalist flat vector, no numbers or text.`

---

## SLIDE 8 — Khó khăn khi xử lý dữ liệu & Cách giải quyết *(Câu 3c)*
- **Tiêu đề & Người trình bày:** **KHÓ KHĂN XỬ LÝ DỮ LIỆU & CÁCH GIẢI QUYẾT** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 2]`
- **Nội dung cô đọng trên slide:**
  - **Chuẩn hóa nhãn `Chương / Chủ đề`:** Đã gộp các nhãn tách lẻ Lớp 6 (`Dụng cụ đo`, `Biển báo`, `Phép đo`, `Hành tinh`, `Lực`, `Năng lượng`...) về đúng tên chương SGK Cánh Diều ở cả `mmkg_dataset.json` lẫn `vatly_cd_2000.xlsx`.
  - **Loại trùng lặp & lỗi cấu trúc:** Loại bỏ `33` bản sao trùng lặp ở Lớp 7, 8, 11 (còn `2.780` nút sạch), khôi phục `36` câu Lớp 11 thiếu metadata và tách dòng `80` câu Đúng/Sai Lớp 9.
  - **Ảnh mồ côi & thiếu ảnh:** `4` câu nhắc đồ thị thiếu ảnh + `1.409` ảnh chưa gắn → Lập danh sách đối chiếu SGK & script lọc ảnh.
- **Lời dẫn thuyết trình (Speaker Notes) `[4:15 – 4:55 | 40 giây]`:**
  > Trong quá trình xử lý dữ liệu, nhóm gặp 3 khó khăn lớn: Một là sự bất đồng bộ giữa nhãn 'Chủ đề' ở THCS và 'Chương' ở THPT. Hai là phát hiện 36 câu lớp 11 khuyết siêu dữ liệu và 80 câu Đúng/Sai lớp 9 bị dính liền 4 ý a/b/c/d—nhóm đã viết script chuẩn hóa tự động xử lý dứt điểm. Ba là còn 4 câu hỏi nhắc đồ thị chưa gắn ảnh đang được lập danh sách đối chiếu thủ công với SGK.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic problem-solving illustration, 16:9 aspect ratio, clean light background, magnifying glass inspecting puzzle pieces and repairing a broken link with a wrench icon, Jasper Red (#D73B3E) highlighting warning triangle and Cerulean Blue (#007BA7) showing fixed green-equivalent check badge, no text.`

---

## SLIDE 9 — Chiến lược Chunking, Metadata & ChromaDB
- **Tiêu đề & Người trình bày:** **CHUNKING THEO CẤU TRÚC SÁCH, METADATA & CHROMADB** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 3]`
- **Nội dung cô đọng trên slide:**
  - **Structural Chunking:** Chia theo từng mục lý thuyết & từng nút câu hỏi trọn vẹn (không cắt ngang công thức).
  - **Bộ Metadata đầy đủ:** `mon`, `bo_sach`, `lop`, `chuong`, `bai`, `trang`, `dang_cau_hoi`, `muc_do`, `duong_dan_anh`.
  - **ChromaDB 2 tầng:** Đích `vat_ly_canh_dieu_gemini` (`gemini-embedding-001`, `768d`, đã nạp `420` vector) & dự phòng `vat_ly_canh_dieu` (`2.720` vector, `384d`).
- **Lời dẫn thuyết trình (Speaker Notes) `[4:55 – 5:35 | 40 giây]`:**
  > Thay vì cắt văn bản theo số ký tự dễ làm đứt công thức, chúng em chia chunk theo cấu trúc bài học của SGK, đi kèm bộ siêu dữ liệu đầy đủ để lọc cứng theo từng khối lớp. Về kho vector ChromaDB, hệ thống thiết kế embedding tiếng Việt `gemini-embedding-001` 768 chiều kèm cơ chế dự phòng tự động sang collection 384 chiều để đảm bảo luôn truy xuất ổn định.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat technical illustration of vector database and chunking, 16:9 aspect ratio, clean light background, book pages neatly sliced into uniform knowledge cards with small tag badges entering a 3D-style flat cylinder database, Cerulean Blue (#007BA7) and Jasper Red (#D73B3E), no text.`

---

## SLIDE 10 — Pipeline RAG, Chống ảo giác & Trích dẫn nguồn
- **Tiêu đề & Người trình bày:** **PIPELINE RAG 5 CỔNG, CHỐNG ẢO GIÁC & TRÍCH DẪN NGUỒN** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 3]`
- **Nội dung cô đọng trên slide:**
  - **5 Cổng kiểm soát:** Lọc lớp/môn → Truy xuất ChromaDB + Keyword → Ngưỡng `0,55` (`guardrail-blocked`) → Prompt Phần A → Hậu kiểm đầu ra.
  - **Chống ảo giác & vượt cấp:** Chỉ dùng công thức đúng lớp (vd: Lớp 6 chỉ dùng $P = 10 \cdot m$).
  - **Trích nguồn chuẩn & Sư phạm:** `[Nguồn: Tên sách/Lớp - Bài/Trang]`, chống giải hộ bài tập.
- **Lời dẫn thuyết trình (Speaker Notes) `[5:35 – 6:15 | 40 giây]`:**
  > Điểm cốt lõi giúp PhiTutor hạn chế ảo giác là quy trình RAG 5 cổng. Trước khi gọi mô hình sinh ngôn ngữ `gemini-3.5-flash-lite`, hệ thống lọc cứng theo khối lớp và kiểm tra ngưỡng tương đồng `0,55`; nếu hỏi thuần Hóa hay Sinh học sẽ bị chặn ngay lập tức. Khi trả lời, gia sư luôn trích dẫn tên bài, số trang SGK và từ chối in sẵn đáp số nếu học sinh đòi chép.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic flowchart illustration, 16:9 aspect ratio, clean white background, 5 sequential shield gates filtering a glowing query beam from left to right, blocking off-topic arrows in Jasper Red (#D73B3E) and passing verified cited answers in Cerulean Blue (#007BA7), no text.`

---

## SLIDE 11 — Kết quả đánh giá `Hit Rate@5` & `MRR` + Phân tích lỗi
- **Tiêu đề & Người trình bày:** **KẾT QUẢ ĐÁNH GIÁ (`n = 60`) & PHÂN TÍCH LỖI** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 3]`
- **Nội dung cô đọng trên slide:**
  - **`retrieval_only` (`n=60`):** `Hit Rate@5 = 91,67%` | `MRR = 0,8242`.
  - **`full` (`n=60`):** `Hit Rate@5 = 90,00%` | `MRR = 0,7136` | `Tương đồng ngữ nghĩa = 84,85%` | `Trung thực SGK = 81,36%` | `Khả thi = 82,76%`.
  - **Điểm yếu cần cải thiện:** Lớp 8–9–11–12 đạt `87%–96%`, nhưng Lớp 6–7 còn thấp (`53,8%–69,6%`) do câu hỏi phụ thuộc ảnh và `vat_ly_canh_dieu_gemini` (`768d`) mới nạp `420/2.780` vector nên đang fallback sang `vat_ly_canh_dieu` (`384d`).
- **Lời dẫn thuyết trình (Speaker Notes) `[6:15 – 6:55 | 40 giây]`:**
  > Nhóm đã chạy kiểm định tự động trên 60 truy vấn phủ đều 7 khối lớp. Kết quả truy xuất đạt `Hit Rate@5` 91,67% và `MRR` 0,8242; ở chế độ đầy đủ đạt độ khả thi tổng hợp 82,76%. Phân tích sâu cho thấy khối 8 đến 12 đạt chất lượng rất cao, còn khối 6 và 7 bị kéo xuống do câu hỏi ngắn phụ thuộc đồ thị và chưa dựng xong kho vector 768 chiều—đây là ưu tiên khắc phục số 1 của nhóm.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic analytics dashboard illustration, 16:9 aspect ratio, clean white background, speedometer gauge at 90 percent in Cerulean Blue (#007BA7) alongside a grade comparison chart highlighting two lower bars in Jasper Red (#D73B3E) for error analysis, minimalist vector style, no text.`

---

## SLIDE 12 — Giao diện Học sinh
- **Tiêu đề & Người trình bày:** **GIAO DIỆN HỌC SINH: HỎI–ĐÁP, TRẮC NGHIỆM & ÔN CÂU SAI** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 3]`
- **Nội dung cô đọng trên slide:**
  - **Hỏi–đáp thông minh:** Lưu lịch sử chat, gợi ý câu tiếp theo, xem nguồn + ảnh gốc SGK, nút báo lỗi, chế độ Feynman.
  - **Trắc nghiệm 3 dạng:** Chấm điểm & giải thích ngay, chặn nộp bài `0` câu.
  - **Sổ tay ôn câu sai:** Tự động lưu câu làm sai (`wrong_questions`) để luyện lại.
- **Lời dẫn thuyết trình (Speaker Notes) `[6:55 – 7:30 | 35 giây]`:**
  > Về trải nghiệm Học sinh, giao diện hỗ trợ mượt mà trên cả máy tính và điện thoại. Khi hỏi bài, học sinh xem được nguồn trang sách và hình ảnh minh họa gốc ngay bên dưới. Ở phần luyện tập, hệ thống hỗ trợ đủ 3 dạng câu hỏi mới, giải thích chi tiết từng câu và tự động gom các câu làm sai vào mục ôn tập riêng.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat UI mockup illustration, 16:9 aspect ratio, clean light background, desktop browser frame and smartphone frame side by side showing a chat bubble interface with a physics diagram card and a multiple-choice quiz card, strictly Cerulean Blue (#007BA7) and Jasper Red (#D73B3E), no readable text.`

---

## SLIDE 13 — Giao diện Giáo viên 4 Tab
- **Tiêu đề & Người trình bày:** **GIAO DIỆN GIÁO VIÊN: QUY TRÌNH KHÉP KÍN 4 TAB** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 4]`
- **Nội dung cô đọng trên slide:**
  - **Trải nghiệm mở đầu & Cá nhân hóa:** Modal **Hướng dẫn 4 thẻ khớp 4 tab** (tự lưu `onboarding_done = 1`) và **hiển thị danh xưng động** (`Thầy`/`Cô`/`Không hiển thị`).
  - **1. Lớp học & 2. Tạo đề:** Nhập Excel giữ `student_uid`; chọn lớp/chương/3 dạng/ma trận mức độ, đảo câu & đáp án chuẩn, xuất Word/PDF.
  - **3. Phòng thi & 4. Bảng điểm:** Thi tại lớp hoặc BTVN, tách riêng bài `Tự do`, phổ điểm 5 mức, xuất Excel.
- **Lời dẫn thuyết trình (Speaker Notes) `[7:30 – 8:05 | 35 giây]`:**
  > Đối với Giáo viên, toàn bộ nghiệp vụ được gom gọn trong 4 tab trực quan: Tab 1 nhập lớp từ Excel mà không lo mất điểm khi sửa tên; Tab 2 tạo đề và đảo câu, đảo đáp án xuất Word/PDF trong vài giây; Tab 3 mở phòng thi trực tuyến; và Tab 4 xem phổ điểm, xuất bảng điểm Excel chuyên nghiệp.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic UI workflow illustration, 16:9 aspect ratio, clean white background, 4 connected horizontal tab cards showing classroom roster icon, exam generator icon, live timer icon, and bar-chart gradebook icon, Cerulean Blue (#007BA7) primary with Jasper Red (#D73B3E) active tab highlight, no text.`

---

## SLIDE 14 — Điểm nhấn thiết kế: Bài về nhà & Trợ lý AI Giáo viên tách biệt
- **Tiêu đề & Người trình bày:** **ĐIỂM NHẤN: BÀI VỀ NHÀ (NỘP TRỄ) & TRỢ LÝ AI GIÁO VIÊN** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 4]`
- **Nội dung cô đọng trên slide:**
  - **Phòng thi thông minh:** Hỗ trợ `Bài tập về nhà` (mở từ/hạn nộp/cho nộp trễ/gia hạn, ghi `Nộp trễ X phút`), phân biệt `Rời tab` vs `Rớt mạng`.
  - **Trợ lý AI Giáo viên tách biệt:** Router 2 tầng, **6 intent** (`~0,1s` cho thống kê SQLite), 3 trụ cột (hướng dẫn 4 tab, tóm tắt số liệu thật, soạn tin Zalo).
  - **Khóa cứng an toàn:** Tuyệt đối **không giải bài tập Vật lí** thay GV, không tự ý sửa/xóa điểm.
- **Lời dẫn thuyết trình (Speaker Notes) `[8:05 – 8:45 | 40 giây]`:**
  > Hai điểm nhấn thiết kế nổi bật của nhóm là: Thứ nhất, chế độ Bài tập về nhà cho phép nộp trễ có ghi nhận số phút và phân biệt rõ học sinh rớt mạng với chuyển tab gian lận. Thứ hai, chúng em tách riêng một Trợ lý AI cho Giáo viên: trả lời thống kê lớp học trong 0,1 giây từ SQLite, soạn nhanh thông báo Zalo, và bị khóa cứng không bao giờ giải bài hay tự sửa điểm.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic concept illustration, 16:9 aspect ratio, clean light background, a clock with a flexible deadline badge on the left and a helpful AI assistant robot holding a clipboard and megaphone on the right behind a security shield, Cerulean Blue (#007BA7) and Jasper Red (#D73B3E), no text.`

---

## SLIDE 15 — Kế hoạch Demo trực tiếp & Hạn chế / Hướng phát triển
- **Tiêu đề & Người trình bày:** **KẾ HOẠCH DEMO (5–10 PHÚT) & HƯỚNG PHÁT TRIỂN** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 4]`
- **Nội dung cô đọng trên slide:**
  - **Kịch bản Demo:** (1) HS hỏi câu Lớp 6 + câu ngoài phạm vi Hóa/Sinh; (2) HS làm trắc nghiệm & ôn câu sai; (3) GV tạo đề 3 dạng + mở phòng thi + hỏi Trợ lý AI GV.
  - **Hạn chế hiện tại:** Kho vector `768d` (`vat_ly_canh_dieu_gemini`) mới nạp `420/2.780` vector; `4` câu thiếu ảnh; SQLite đặt trên OneDrive.
  - **Hướng phát triển:** Thao tác qua chat có xác nhận, giới hạn kép BTVN, nộp ảnh bài tự luận.
- **Lời dẫn thuyết trình (Speaker Notes) `[8:45 – 9:25 | 40 giây]`:**
  > Trong video và phần Demo trực tiếp, nhóm trình diễn 3 luồng: Học sinh hỏi bài có trích nguồn và bị chặn khi hỏi ngoài môn; Học sinh làm trắc nghiệm 3 dạng; và Giáo viên tạo đề, mở phòng thi cùng Trợ lý AI. Nhóm cũng thẳng thắn nhìn nhận các hạn chế như cần dựng lại kho vector 768 chiều, bổ sung 4 ảnh còn thiếu và định hướng nâng cấp nộp ảnh bài tự luận trong tương lai.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic roadmap illustration, 16:9 aspect ratio, clean white background, a curved ascending path with 3 milestone flags leading toward a glowing lightbulb and upward arrow, using Cerulean Blue (#007BA7) and Jasper Red (#D73B3E), minimalist clean vector style, no text.`

---

## SLIDE 16 — Kết luận, Phân công đóng góp & Cảm ơn / Q&A
- **Tiêu đề & Người trình bày:** **KẾT LUẬN, PHÂN CÔNG ĐÓNG GÓP & Q&A** — *Người trình bày:* `[CẦN BỔ SUNG: Thành viên 4]`
- **Nội dung cô đọng trên slide:**
  - **Kết quả đạt được:** Hệ thống hoàn chỉnh với `2.780` nút sạch (`2.451` câu hỏi), `4.448/4.448` ảnh khớp tệp thật (`0` link gãy), `Hit@5 = 90%`, giao diện GV–HS tách bạch.
  - **Phân công đóng góp (100%):** `[CẦN BỔ SUNG: TV1 (...%) · TV2 (...%) · TV3 (...%) · TV4 (...%)]`.
  - **Cảm ơn Quý Thầy/Cô & Các bạn đã lắng nghe — Mời đặt câu hỏi (Q&A: 5 phút).**
- **Lời dẫn thuyết trình (Speaker Notes) `[9:25 – 10:00 | 35 giây]`:**
  > Tổng kết lại, PhiTutor đã đáp ứng đầy đủ các tiêu chí của học phần Khai phá dữ liệu từ xây dựng kho tri thức 2.780 nút sạch (2.451 câu hỏi), thiết kế pipeline RAG chống ảo giác đến hoàn thiện ứng dụng thực tế cho cả học sinh và giáo viên. Nhóm xin chân thành cảm ơn sự hướng dẫn của Giảng viên và sự lắng nghe của cả lớp. Chúng em rất mong nhận được góp ý và câu hỏi từ Quý Thầy/Cô và các bạn.
- **Prompt tạo hình ảnh minh họa (Gemini Image):**
  > `Flat academic closing slide illustration, 16:9 aspect ratio, clean white background, minimalist podium with subtle physics wave lines and speech bubble icons for Q&A, balanced Cerulean Blue (#007BA7) and Jasper Red (#D73B3E) geometric accents, no text.`
