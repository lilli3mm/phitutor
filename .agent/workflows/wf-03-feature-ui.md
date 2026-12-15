# WORKFLOW 03: Nâng cấp Giao diện, Phân quyền & Đồng bộ PWA
**Phụ trách:** `03_senior_frontend_engineer` + `01_principal_backend_architect` + `05_data_qa_gatekeeper`
**Tham chiếu:** `strict_engineering_cycle.md` (Quy tắc 2, 4, 5), `skill-frontend-edtech.md`, `skill-pwa-sync-engineering.md`, `wf-06-automated-security-and-e2e-gate.md`, `skill-qa-barem.md`.

## Các bước thực hiện
1. **Kiểm tra phân quyền & cô lập 5 workspace:** Áp dụng quy tắc `#authGate` và cách ly DOM theo `skill-frontend-edtech.md` và `skill-backend-architecture.md` (chỉ hiển thị 1 workspace tại một thời điểm, không lộ lối vào/nút Admin).
2. **Hoàn thiện UI & Văn phong sạch:** Xác nhận render `KaTeX` + `marked`, lịch sử hội thoại, 3 gợi ý tiếp theo, feedback `👍/👎`, Canvas trắc nghiệm trong chat, luyện tập 3 dạng, ôn câu sai và responsive (`<= 960px`); rà soát loại bỏ chữ nội bộ thô.
3. **Áp dụng đồng bộ PWA:** Thực hiện quy chuẩn `Network-First`, tăng phiên bản `CACHE_NAME` trong `sw.js`, chuẩn hóa đường dẫn gốc `/` và chặn giao thức `file:///` theo `skill-pwa-sync-engineering.md`.
4. **Kiểm định & Nghiệm thu:** Chạy kiểm tự động nhanh qua `wf-06-automated-security-and-e2e-gate.md` và nghiệm thu đầy đủ trên cổng `8000` theo `skill-qa-barem.md`.
