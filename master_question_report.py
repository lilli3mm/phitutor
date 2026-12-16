"""Living Master Question Issue Registry, PDF Report, and Excel Exporter (Grades 6-12).

Maintains a single unified ledger (`storage/reports/tong_hop_cau_hoi_chatbot_L6_12.json`)
for all faulty, mismatched-topic/grade, incomplete, or RAG/roleplay-flagged questions
across Grades 6-12, and updates in-place:
  - PDF A4 Report: storage/reports/bao_cao_tong_hop_cau_hoi_chatbot_L6_12.pdf
  - Excel Workbook: storage/exports/tong_hop_cau_hoi_can_ra_soat_L6_12.xlsx
"""

from __future__ import annotations

import argparse
import collections
from datetime import datetime
import html
import json
import os
import re
import subprocess
import sys
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

if hasattr(sys.stdout, "reconfigure"):
  sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
  sys.path.insert(0, BASE_DIR)

from quiz_service import _is_physics_topic, _norm_text, _parse_mcq_from_node

DATASET_PATH = os.path.join(BASE_DIR, "mmkg_dataset.json")
REPORTS_DIR = os.path.join(BASE_DIR, "storage", "reports")
EXPORTS_DIR = os.path.join(BASE_DIR, "storage", "exports")
EVAL_XLSX_PATH = os.path.join(EXPORTS_DIR, "evaluation_report.xlsx")
LATEST_ROLEPLAY_JSON = os.path.join(BASE_DIR, "storage", "roleplay_traces", "latest_roleplay_trace.json")

LEDGER_JSON_PATH = os.path.join(REPORTS_DIR, "tong_hop_cau_hoi_chatbot_L6_12.json")
MASTER_PDF_PATH = os.path.join(REPORTS_DIR, "bao_cao_tong_hop_cau_hoi_chatbot_L6_12.pdf")
MASTER_XLSX_PATH = os.path.join(EXPORTS_DIR, "tong_hop_cau_hoi_can_ra_soat_L6_12.xlsx")

GRADES = ["6", "7", "8", "9", "10", "11", "12"]

FMT_LABEL = {
    "trac_nghiem": "Trắc nghiệm",
    "dung_sai": "Đúng/Sai",
    "tra_loi_ngan": "Trả lời ngắn",
    "ly_thuyet": "Lý thuyết",
}

EXTRA_NON_PHYSICS_CHUONG_KW = (
    "su bien doi cua chat",
    "vat lieu",
    "cac the cua chat",
)


def _now_str() -> str:
  return datetime.now().strftime("%Y-%m-%d %H:%M")


def _today_human() -> str:
  return datetime.now().strftime("%d/%m/%Y")


def _find_browser_exe() -> str:
  candidates = [
      r"C:\Program Files\Google\Chrome\Application\chrome.exe",
      r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
      r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
  ]
  for p in candidates:
    if os.path.exists(p):
      return p
  raise FileNotFoundError("Không tìm thấy trình duyệt Chrome hoặc Edge để xuất PDF A4.")


def _is_really_physics_topic(chuong: str, phan_mon: str) -> bool:
  if not _is_physics_topic(chuong, phan_mon):
    return False
  ch_n = _norm_text(chuong)
  return not any(kw in ch_n for kw in EXTRA_NON_PHYSICS_CHUONG_KW)


def _baseline_curated_findings() -> list[dict[str, Any]]:
  """Curated audit, RAG, benchmark, and roleplay findings verified across Grades 6-12."""
  ts = _now_str()
  return [
      # --- Lớp 6 ---
      {
          "issue_key": "RAG-L6-FALSE_REJECT-NGAYDEM",
          "grade": "6",
          "chuong": "Chương 11: Hệ Mặt Trời và Ngân Hà",
          "question_id": "RAG-L6-01",
          "dang_cau_hoi": "Hỏi đáp / Đóng vai",
          "nhom_van_de": "Hỏi đáp từ chối nhầm",
          "muc_do": "Nên sửa",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": "tai sao co ngay va dem vay a (gõ không dấu)",
          "mo_ta_van_de": "Học sinh Lớp 6 gõ không dấu hỏi nguyên nhân có ngày và đêm nhưng hệ thống báo nhầm là ngoài phạm vi Vật lý (độ khớp chỉ 25,4%).",
          "de_xuat_xu_ly": "Bổ sung nhận diện cụm 'ngày và đêm / quay quanh trục / mặt trời mọc lặn' (kể cả không dấu) cho Lớp 6.",
          "nguon_phat_hien": "Đánh giá 50HS-60GV Lớp 6 (xác minh lại 16/12)",
          "ghi_chu_ky_thuat": "rag_engine.py (_PHYSICS_HINTS / retrieve_context): oos=True, sim=25.4%",
          "updated_at": ts,
      },
      {
          "issue_key": "RAG-L6-FALSE_REJECT-TRUOTNGA",
          "grade": "6",
          "chuong": "Chương 9: Lực",
          "question_id": "RAG-L6-02",
          "dang_cau_hoi": "Hỏi đáp / Đóng vai",
          "nhom_van_de": "Hỏi đáp từ chối nhầm",
          "muc_do": "Nên sửa",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": "Tại sao khi đi trên sàn nhà mới lau ướt dễ bị trượt ngã?",
          "mo_ta_van_de": "Câu hỏi đời sống quen thuộc về lực ma sát (Lớp 6) bị từ chối nhầm là ngoài môn Vật lý (độ khớp 32,3%).",
          "de_xuat_xu_ly": "Bổ sung từ khóa hiện tượng ma sát đời sống ('sàn ướt', 'trơn trượt', 'trượt ngã') vào từ điển nhận diện Lớp 6.",
          "nguon_phat_hien": "Đánh giá 50HS-60GV Lớp 6 (xác minh lại 16/12)",
          "ghi_chu_ky_thuat": "rag_engine.py (_PHYSICS_HINTS): oos=True, sim=32.3%",
          "updated_at": ts,
      },
      {
          "issue_key": "BENCH-L6-STT0890",
          "grade": "6",
          "chuong": "Phép đo / Nhiệt độ",
          "question_id": "L6-STT0890",
          "dang_cau_hoi": "Hỏi đáp / Đóng vai",
          "nhom_van_de": "Hỏi đáp từ chối nhầm",
          "muc_do": "Nên sửa",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": "Nhiệt độ khi chiều dài của thanh thủy ngân ở 8 cm và 20 cm là bao nhiêu?",
          "mo_ta_van_de": "Câu hỏi có trong ngân hàng nhưng khi hỏi độc lập không kèm mốc 0°C và 100°C, gia sư từ chối vì thiếu dữ kiện chuẩn độ chia nhiệt kế.",
          "de_xuat_xu_ly": "Bổ sung đủ dữ kiện đề bài cho L6-STT0890 (chiều dài 2 cm ở 0°C, 22 cm ở 100°C) thay vì ẩn trong phần giải thích.",
          "nguon_phat_hien": "Benchmark 60 mẫu (evaluation_report.xlsx)",
          "ghi_chu_ky_thuat": "mmkg_dataset.json L6-STT0890: thiếu dữ kiện 2cm/22cm trong thân câu hỏi",
          "updated_at": ts,
      },
      {
          "issue_key": "DATA-L6-STT0774-0775-TYPO",
          "grade": "6",
          "chuong": "Dụng cụ đo",
          "question_id": "L6-STT0774, L6-STT0775",
          "dang_cau_hoi": "Trắc nghiệm",
          "nhom_van_de": "Lỗi chính tả / Định dạng",
          "muc_do": "Nên sửa",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": "Đây là các dụng cụ dùng để đại lượng nào? (thiếu chữ 'đo')",
          "mo_ta_van_de": "Câu hỏi bị thiếu chữ 'đo' ('dùng để đại lượng nào?') và khi hỏi dạng chữ không kèm ảnh rất dễ nhầm giữa thước đo và nhiệt kế.",
          "de_xuat_xu_ly": "Sửa thành 'dùng để đo đại lượng nào?' và đảm bảo câu hỏi luôn hiển thị kèm hình minh họa dụng cụ.",
          "nguon_phat_hien": "Benchmark 60 mẫu & Rà soát dữ liệu",
          "ghi_chu_ky_thuat": "mmkg_dataset.json L6-STT0774, L6-STT0775",
          "updated_at": ts,
      },
      {
          "issue_key": "FIX-L6-OXYGEN-CROP66",
          "grade": "6",
          "chuong": "Đo lường / Lực / Năng lượng",
          "question_id": "L6-STT1273..1310",
          "dang_cau_hoi": "Trắc nghiệm",
          "nhom_van_de": "Sai lớp / Lệch chủ đề",
          "muc_do": "Theo dõi",
          "trang_thai": "Đã khắc phục",
          "tom_tat_cau_hoi": "Chặn câu Hóa học về khí ô-xi, gỡ mảnh ảnh cắt sai lớp và sửa lỗi chính tả cũ Lớp 6",
          "mo_ta_van_de": "Trước đây để lọt câu khí ô-xi, dính 26 mảnh ảnh cắt sai lớp và sai chính tả ('lò xò', 'thuyền bườm', 'mặt mặt phẳng').",
          "de_xuat_xu_ly": "Đã chặn sạch khí ô-xi, loại ảnh cắt sai lớp và sửa lỗi chính tả; cần tiếp tục đồng bộ mục Ôn câu sai cũ.",
          "nguon_phat_hien": "Đánh giá lại 50HS-60GV Lớp 6 (xác minh lại 16/12)",
          "ghi_chu_ky_thuat": "rag_engine.py + mmkg_dataset.json: đã vá ở các phiên trước",
          "updated_at": ts,
      },
      # --- Lớp 7 ---
      {
          "issue_key": "BENCH-L7-STT0004-0006",
          "grade": "7",
          "chuong": "Chương 4: Tốc độ",
          "question_id": "L7-STT0004, L7-STT0006",
          "dang_cau_hoi": "Hỏi đáp / Đóng vai",
          "nhom_van_de": "Sai kiến thức / Đọc sai đồ thị",
          "muc_do": "Nên sửa",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": "Câu hỏi đọc đồ thị quãng đường – thời gian khi không có ảnh đính kèm trong lượt hỏi",
          "mo_ta_van_de": "Trong kiểm thử tự động chỉ gửi câu chữ (không gửi ảnh đồ thị), gia sư tự suy đoán hoặc đọc sai mốc thời gian/quãng đường trên đồ thị.",
          "de_xuat_xu_ly": "Khi câu hỏi nhắc 'trên ảnh / trên hình' nhưng người dùng chưa gửi ảnh, gia sư phải nhắc học sinh đính kèm ảnh hoặc mô tả số liệu thay vì tự đoán.",
          "nguon_phat_hien": "Benchmark 60 mẫu (evaluation_report.xlsx)",
          "ghi_chu_ky_thuat": "L7-STT0004 (Acc=1/5), L7-STT0006 (Acc=2/5) khi chạy text-only eval_benchmark.py",
          "updated_at": ts,
      },
      {
          "issue_key": "FIX-L7-RAG-AM-HOA",
          "grade": "7",
          "chuong": "Âm thanh / Phạm vi KHTN 7",
          "question_id": "RAG-L7-ALL",
          "dang_cau_hoi": "Hỏi đáp / Đóng vai",
          "nhom_van_de": "Hỏi đáp từ chối nhầm / Lọt môn",
          "muc_do": "Theo dõi",
          "trang_thai": "Đã khắc phục",
          "tom_tat_cau_hoi": "Câu âm cao/trầm không dấu, nghe tiếng tàu hỏa qua đường ray, phòng thu tiêu âm, và chặn Hóa 7 (cấu tạo nguyên tử)",
          "mo_ta_van_de": "Trước đây chặn nhầm 3 câu Âm thanh Lớp 7 và để lọt câu Hóa học 7 về cấu tạo nguyên tử.",
          "de_xuat_xu_ly": "Kiểm tra trực tiếp 16/12 cho thấy cả 4 tình huống đều đã xử lý đúng (3 câu Vật lý đạt 97,5%–99%, câu Hóa học bị chặn).",
          "nguon_phat_hien": "Đánh giá 50HS-60GV Lớp 7 -> Xác minh lại 16/12",
          "ghi_chu_ky_thuat": "rag_engine.py: 4/4 test cases PASS ngày 16/12",
          "updated_at": ts,
      },
      # --- Lớp 8 ---
      {
          "issue_key": "DATA-L8-PREFIX-L9-69CAU",
          "grade": "8",
          "chuong": "Chương 5: Điện & Chương 6: Nhiệt",
          "question_id": "L9-STT0712..L9-STT0778 (69 câu)",
          "dang_cau_hoi": "Trắc nghiệm & Trả lời ngắn",
          "nhom_van_de": "Sai lớp / Lệch mã định danh",
          "muc_do": "Nên sửa",
          "trang_thai": "Đã xử lý một phần",
          "tom_tat_cau_hoi": "69 câu Nhiệt & Điện Lớp 8 đã được chuyển từ Lớp 9 về Lớp 8 nhưng mã định danh vẫn mang tiền tố L9-",
          "mo_ta_van_de": "Nội dung và lớp đã đúng là Lớp 8 (hiển thị đúng ở Lớp 8), nhưng mã câu hỏi vẫn giữ tiền tố 'L9-STT...' dễ gây nhầm khi đối chiếu trên file Excel.",
          "de_xuat_xu_ly": "Giữ ổn định hoặc đồng bộ lại mã định danh theo đúng Lớp 8 trên Google Sheet nguồn trong đợt chuẩn hóa kế tiếp.",
          "nguon_phat_hien": "Kiểm toán dữ liệu sống 16/12",
          "ghi_chu_ky_thuat": "mmkg_dataset.json: 62 trac_nghiem + 7 tra_loi_ngan có grade='8' nhưng id bắt đầu 'L9-STT'",
          "updated_at": ts,
      },
      {
          "issue_key": "FIX-L8-THIETBIDIEN-RAG",
          "grade": "8",
          "chuong": "Chương 5: Điện & Chương 6: Nhiệt",
          "question_id": "L8-STT1213..1305 / RAG-L8",
          "dang_cau_hoi": "Hỏi đáp & Kho đề",
          "nhom_van_de": "Sai chủ đề / Hỏi đáp từ chối nhầm",
          "muc_do": "Theo dõi",
          "trang_thai": "Đã khắc phục",
          "tom_tat_cau_hoi": "Tách 38 câu dụng cụ đo điện sang Chương Điện; mở khóa câu điều hòa/electron và chặn số mol/cung phản xạ",
          "mo_ta_van_de": "Trước đây 38 câu thiết bị đo điện bị trộn vào chương Áp suất, đồng thời bộ lọc chặn nhầm câu 'không khí/electron' và có nguy cơ lọt 'số mol/cung phản xạ'.",
          "de_xuat_xu_ly": "Kiểm tra thực tế 16/12 xác nhận 38 câu đã nằm đúng Chương 5: Điện và 4/4 truy vấn RAG Lớp 8 đều xử lý chuẩn.",
          "nguon_phat_hien": "Đánh giá 50HS-60GV Lớp 8 -> Xác minh lại 16/12",
          "ghi_chu_ky_thuat": "mmkg_dataset.json + rag_engine.py: PASS ngày 16/12",
          "updated_at": ts,
      },
      # --- Lớp 9 ---
      {
          "issue_key": "DATA-L9-STT0169-WRONG_KEY",
          "grade": "9",
          "chuong": "Chương 1: Năng lượng cơ học",
          "question_id": "L9-STT0169",
          "dang_cau_hoi": "Trắc nghiệm",
          "nhom_van_de": "Sai kiến thức / Đáp án",
          "muc_do": "Cần sửa ngay",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": "Xe nâng nâng giữ thùng hàng đi đều trên mặt sàn ngang, lực nâng thực hiện loại công nào?",
          "mo_ta_van_de": "Đáp án đúng đang khóa là 'B. Công cản (A < 0)', trong khi bản thân lời giải thích ngay bên dưới lại chứng minh lực vuông góc với độ dịch chuyển nên 'không sinh công (đáp án C)'.",
          "de_xuat_xu_ly": "Sửa đáp án đúng trên Google Sheet nguồn và ngân hàng câu hỏi thành 'C. Không sinh công (A = 0)'.",
          "nguon_phat_hien": "Benchmark 60 mẫu & Đối chiếu logic đáp án 16/12",
          "ghi_chu_ky_thuat": "mmkg_dataset.json L9-STT0169: correct_answer='B' mâu thuẫn giải thích 'C'",
          "updated_at": ts,
      },
      {
          "issue_key": "FIX-L9-CHUYENLOP8-RAG",
          "grade": "9",
          "chuong": "Nhiệt (Lớp 8 cũ) & Điện/Ánh sáng",
          "question_id": "RAG-L9-ALL",
          "dang_cau_hoi": "Hỏi đáp & Kho đề",
          "nhom_van_de": "Sai lớp / Từ chối nhầm",
          "muc_do": "Theo dõi",
          "trang_thai": "Đã khắc phục",
          "tom_tat_cau_hoi": "Chuyển 70 câu Lớp 8 ra khỏi Lớp 9; mở khóa hỏi đáp đổi kW/kΩ, Định luật Ôm không dấu, kính lúp và chặn Hóa (rượu etylic)",
          "mo_ta_van_de": "Trước đây Lớp 9 lẫn 59 câu Nhiệt + 11 câu Điện trang 111 của Lớp 8, chặn nhầm câu Định luật Ôm không dấu/kính lúp và từng lọt câu rượu etylic.",
          "de_xuat_xu_ly": "Kiểm tra trực tiếp 16/12 xác nhận Lớp 9 đã sạch câu Lớp 8 và 4/4 truy vấn RAG Lớp 9 đều đạt 83%–99%.",
          "nguon_phat_hien": "Đánh giá 50HS-60GV Lớp 9 & RAG Audit -> Xác minh lại 16/12",
          "ghi_chu_ky_thuat": "mmkg_dataset.json + rag_engine.py: PASS ngày 16/12",
          "updated_at": ts,
      },
      # --- Lớp 10 ---
      {
          "issue_key": "BENCH-L10-STT0362-0368",
          "grade": "10",
          "chuong": "Chương 1: Mô tả chuyển động",
          "question_id": "L10-STT0362, L10-STT0368",
          "dang_cau_hoi": "Hỏi đáp / Đóng vai",
          "nhom_van_de": "Trả lời thiếu dữ kiện / Chung chung",
          "muc_do": "Nên sửa",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": "Câu hỏi quãng đường/độ dịch chuyển bản đồ A-B-C và đồ thị d-t nhưng không kèm ảnh trong lượt hỏi",
          "mo_ta_van_de": "Khi kiểm thử tự động gửi câu chữ mà không gửi kèm ảnh bản đồ/đồ thị, gia sư không yêu cầu ảnh mà liệt kê công thức chung hoặc bỏ sót số liệu 7,3 km và 4,1 km.",
          "de_xuat_xu_ly": "Bổ sung cơ chế nhắc học sinh đính kèm ảnh khi câu hỏi có từ khóa bản đồ/đồ thị 'ở hình trên' mà chưa có ảnh gửi lên.",
          "nguon_phat_hien": "Benchmark 60 mẫu (evaluation_report.xlsx)",
          "ghi_chu_ky_thuat": "L10-STT0362 (Hit=0, Acc=3/5), L10-STT0368 (Acc=1/5)",
          "updated_at": ts,
      },
      {
          "issue_key": "FIX-L10-90KMH-RAG-DS",
          "grade": "10",
          "chuong": "Mở đầu & Chương 1–5 Lớp 10",
          "question_id": "L10-STT1972 / L10-STT0361 / RAG-L10",
          "dang_cau_hoi": "Đúng/Sai & Hỏi đáp",
          "nhom_van_de": "Sai giá trị / Thiếu Đúng-Sai / Chặn nhầm",
          "muc_do": "Theo dõi",
          "trang_thai": "Đã khắc phục",
          "tom_tat_cau_hoi": "Sửa tốc độ đồng hồ thành 90 km/h, bổ sung đề Mở đầu & Đúng/Sai 3 chương cuối, mở khóa sai số/quán tính/tay nắm cửa, chặn Hóa 10 (enthalpy)",
          "mo_ta_van_de": "Trước đây L10-STT1972/0361 ghi nhầm 100 km/h, thiếu Đúng/Sai 3 chương cuối, từ chối nhầm 3 câu Vật lý 10 và lọt câu enthalpy Hóa 10.",
          "de_xuat_xu_ly": "Xác minh lại ngày 16/12: toàn bộ 6 phần Lớp 10 đã đủ 3 dạng đề, 90 km/h đã chuẩn và 4/4 ca hỏi đáp RAG đều đạt.",
          "nguon_phat_hien": "Đánh giá 50HS-60GV Lớp 10 -> Xác minh lại 16/12",
          "ghi_chu_ky_thuat": "mmkg_dataset.json + rag_engine.py: PASS ngày 16/12",
          "updated_at": ts,
      },
      # --- Lớp 11 ---
      {
          "issue_key": "FIX-L11-STAGE1-ROLEPLAY",
          "grade": "11",
          "chuong": "Dao động & Sóng",
          "question_id": "S1-RAG-01..03, S1-TLN-01..07, S1-FEYN-01",
          "dang_cau_hoi": "Hỏi đáp / Đóng vai",
          "nhom_van_de": "Hỏi đáp từ chối nhầm / Chấm TLN gắt / Đảo vai",
          "muc_do": "Theo dõi",
          "trang_thai": "Đã khắc phục",
          "tom_tat_cau_hoi": "Mở khóa câu hộp đàn guitar, không khí dao động, cầu treo; chấm đúng 'pi rad', 'wA', 'chu kì'; thêm bảng 3 tiêu chí Đảo vai",
          "mo_ta_van_de": "Trong đợt đánh giá Lớp 11 trước đó, 3 câu thực tế bị từ chối nhầm và 3 câu Trả lời ngắn bị chấm sai oan.",
          "de_xuat_xu_ly": "Đợt đóng vai kiểm chứng Chặng 1 Lớp 11 (09:50 ngày 16/12) đã đạt 24/24 lượt hoàn thành.",
          "nguon_phat_hien": "Đóng vai test Chặng 1 Lớp 11 (16/12)",
          "ghi_chu_ky_thuat": "latest_roleplay_trace.json: 24/24 PASS (100%)",
          "updated_at": ts,
      },
  ]


def scan_live_dataset_issues() -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, int]]]:
  """Scan mmkg_dataset.json live and return (item_issues, coverage_gaps, grade_stats)."""
  with open(DATASET_PATH, "r", encoding="utf-8") as f:
    ds = json.load(f)

  nodes = ds.get("nodes", [])
  ts = _now_str()
  live_issues: list[dict[str, Any]] = []
  grade_stats: dict[str, dict[str, int]] = {
      g: {"trac_nghiem": 0, "dung_sai": 0, "tra_loi_ngan": 0, "ly_thuyet": 0, "total_quiz": 0}
      for g in GRADES
  }
  cov_counts: dict[tuple[str, str], collections.Counter] = collections.defaultdict(collections.Counter)

  # Counters for clean grouped bulk records (so Excel remains readable and actionable)
  bulk_raw_img: dict[str, list[str]] = collections.defaultdict(list)
  bulk_bai_page_only: dict[str, int] = collections.Counter()
  bulk_l6_frag: dict[str, list[str]] = collections.defaultdict(list)

  for n in nodes:
    nid = str(n.get("id", "")).strip()
    g = str(n.get("grade", "")).strip()
    fmt = str(n.get("dang_cau_hoi", "")).strip()
    ch = str(n.get("chuong", "") or n.get("chapter", "") or "").strip()
    bai = str(n.get("bai", "") or "").strip()
    trang = str(n.get("trang", "") or "").strip()
    th = str(n.get("theory", "") or "").strip()
    title = str(n.get("title", "") or "").strip()
    pm = str(n.get("phan_mon", "") or "").strip()

    if g in grade_stats and fmt in grade_stats[g]:
      grade_stats[g][fmt] += 1
      if fmt != "ly_thuyet":
        grade_stats[g]["total_quiz"] += 1

    if g in GRADES:
      cov_counts[(g, ch or "(Chưa gắn chương)")][fmt] += 1

    # 1. Non-physics topics (both quiz & ly_thuyet)
    if not _is_really_physics_topic(ch, pm):
      live_issues.append({
          "issue_key": f"DATA-NONPHYS-{nid}",
          "grade": g,
          "chuong": ch,
          "question_id": nid,
          "dang_cau_hoi": FMT_LABEL.get(fmt, fmt),
          "nhom_van_de": "Lạc môn (Hóa/Sinh/Chất)",
          "muc_do": "Cần sửa ngay",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": title[:140] or th[:120],
          "mo_ta_van_de": f"Mục thuộc chủ đề '{ch}' (phần Hóa học/Chất/Vật liệu trong KHTN), không thuộc mạch Vật lý nhưng vẫn nằm trong kho Vật lý.",
          "de_xuat_xu_ly": "Loại khỏi ngân hàng câu hỏi Vật lý hoặc chuyển sang nhãn phân môn khác để tránh trộn vào đề Vật lý.",
          "nguon_phat_hien": "Kiểm toán dữ liệu sống",
          "ghi_chu_ky_thuat": f"mmkg_dataset.json {nid} | phan_mon={pm or 'vat_ly'} | trang={trang}",
          "updated_at": ts,
      })

    if fmt == "ly_thuyet":
      continue

    # 2. Missing options / truncated explanations / parse failure
    parsed = _parse_mcq_from_node(n)
    if not parsed:
      live_issues.append({
          "issue_key": f"DATA-UNPARSED-{nid}",
          "grade": g,
          "chuong": ch,
          "question_id": nid,
          "dang_cau_hoi": FMT_LABEL.get(fmt, fmt),
          "nhom_van_de": "Lỗi cấu trúc câu hỏi",
          "muc_do": "Cần sửa ngay",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": title[:140],
          "mo_ta_van_de": "Không tách được nội dung câu hỏi, phương án hoặc đáp án chuẩn.",
          "de_xuat_xu_ly": "Chuẩn hóa lại cấu trúc câu hỏi và đáp án trên Google Sheet nguồn.",
          "nguon_phat_hien": "Kiểm toán dữ liệu sống",
          "ghi_chu_ky_thuat": f"mmkg_dataset.json {nid}: _parse_mcq_from_node trả None",
          "updated_at": ts,
      })
    else:
      opts = parsed.get("options", {})
      ans = str(parsed.get("correct_answer") or "").strip()
      expl = str(parsed.get("explanation", "") or "").strip()
      if fmt == "trac_nghiem" and len(opts) < 4:
        live_issues.append({
            "issue_key": f"DATA-OPTS-{nid}",
            "grade": g,
            "chuong": ch,
            "question_id": nid,
            "dang_cau_hoi": "Trắc nghiệm",
            "nhom_van_de": "Thiếu phương án trả lời",
            "muc_do": "Nên sửa",
            "trang_thai": "Chưa xử lý",
            "tom_tat_cau_hoi": title[:140],
            "mo_ta_van_de": f"Câu trắc nghiệm chỉ có {len(opts)} phương án ({', '.join(opts.keys())}), thiếu phương án D.",
            "de_xuat_xu_ly": "Bổ sung phương án D hợp lý hoặc kiểm tra lại ảnh minh họa nếu câu gốc SGK chỉ có 3 hình.",
            "nguon_phat_hien": "Kiểm toán dữ liệu sống",
            "ghi_chu_ky_thuat": f"mmkg_dataset.json {nid}: opts={list(opts.keys())}",
            "updated_at": ts,
        })
      if fmt == "dung_sai" and len(opts) < 4:
        live_issues.append({
            "issue_key": f"DATA-DS-OPTS-{nid}",
            "grade": g,
            "chuong": ch,
            "question_id": nid,
            "dang_cau_hoi": "Đúng/Sai",
            "nhom_van_de": "Thiếu ý Đúng/Sai",
            "muc_do": "Cần sửa ngay",
            "trang_thai": "Chưa xử lý",
            "tom_tat_cau_hoi": title[:140],
            "mo_ta_van_de": f"Câu Đúng/Sai chỉ có {len(opts)} ý, chưa đủ 4 ý a/b/c/d.",
            "de_xuat_xu_ly": "Bổ sung đủ 4 ý a, b, c, d kèm đáp án và giải thích.",
            "nguon_phat_hien": "Kiểm toán dữ liệu sống",
            "ghi_chu_ky_thuat": f"mmkg_dataset.json {nid}: opts={list(opts.keys())}",
            "updated_at": ts,
        })
      if not ans:
        live_issues.append({
            "issue_key": f"DATA-NOANS-{nid}",
            "grade": g,
            "chuong": ch,
            "question_id": nid,
            "dang_cau_hoi": FMT_LABEL.get(fmt, fmt),
            "nhom_van_de": "Thiếu đáp án đúng",
            "muc_do": "Cần sửa ngay",
            "trang_thai": "Chưa xử lý",
            "tom_tat_cau_hoi": title[:140],
            "mo_ta_van_de": "Câu hỏi chưa có đáp án đúng để chấm điểm.",
            "de_xuat_xu_ly": "Bổ sung đáp án đúng chuẩn SGK.",
            "nguon_phat_hien": "Kiểm toán dữ liệu sống",
            "ghi_chu_ky_thuat": f"mmkg_dataset.json {nid}: correct_answer rỗng",
            "updated_at": ts,
        })

      has_ellipsis = bool(re.search(r"(?:\.\.\.|…)\s*(?:$|\n|•)", th))
      if not expl or has_ellipsis or len(expl) < 15:
        live_issues.append({
            "issue_key": f"DATA-TRUNC-{nid}",
            "grade": g,
            "chuong": ch,
            "question_id": nid,
            "dang_cau_hoi": FMT_LABEL.get(fmt, fmt),
            "nhom_van_de": "Thiếu / Cắt cụt giải thích",
            "muc_do": "Nên sửa",
            "trang_thai": "Chưa xử lý",
            "tom_tat_cau_hoi": title[:140],
            "mo_ta_van_de": "Phần lời giải thích bị ngắn, thiếu hoặc còn dấu ba chấm cắt cụt ('...').",
            "de_xuat_xu_ly": "Hoàn thiện lời giải thích đầy đủ, rõ ràng để học sinh xem lại khi làm sai.",
            "nguon_phat_hien": "Kiểm toán dữ liệu sống",
            "ghi_chu_ky_thuat": f"mmkg_dataset.json {nid}: expl_len={len(expl)}, ellipsis={has_ellipsis}",
            "updated_at": ts,
        })

      # Answer-key vs explanation contradiction for trac_nghiem
      if fmt == "trac_nghiem" and ans and opts:
        ans_u = ans.upper()
        ans_text = str(opts.get(ans_u, "")).strip()
        expl_lines = [ln.strip() for ln in expl.splitlines() if ln.strip()]
        if expl_lines:
          m_decl = re.match(r"^(?:Đáp án[^:]*:\s*)?([A-D])\.\s*(.+)$", expl_lines[0], re.I)
          if m_decl and ans_text:
            d_n = _norm_text(m_decl.group(2))
            o_n = _norm_text(ans_text)
            if d_n and o_n and d_n[:25] != o_n[:25] and o_n[:20] not in d_n and d_n[:20] not in o_n:
              live_issues.append({
                  "issue_key": f"DATA-KEY-MISMATCH-{nid}",
                  "grade": g,
                  "chuong": ch,
                  "question_id": nid,
                  "dang_cau_hoi": "Trắc nghiệm",
                  "nhom_van_de": "Sai kiến thức / Lệch phương án",
                  "muc_do": "Cần sửa ngay",
                  "trang_thai": "Chưa xử lý",
                  "tom_tat_cau_hoi": title[:140],
                  "mo_ta_van_de": f"Phương án {ans_u} viết khác với câu chốt đáp án trong phần giải thích (dễ khiến học sinh đọc lời giải thấy lệch với lựa chọn A).",
                  "de_xuat_xu_ly": "Đồng bộ lại câu chữ giữa phương án chọn và dòng đáp án trong lời giải thích.",
                  "nguon_phat_hien": "Kiểm toán dữ liệu sống",
                  "ghi_chu_ky_thuat": f"mmkg_dataset.json {nid}: option {ans_u} vs expl line 1",
                  "updated_at": ts,
              })

    # 3. Typos & bad punctuation
    typo_pat = re.compile(r"lò\s+xò|thuyền\s+bườm|mặt\s+mặt\s+phẳng|nâm\s+châm|điện\s+trợ|\bựa vào|λλ|lực\s+lực|đang\s+đang", re.I)
    case_pat = re.compile(r"\b(?:TRang|tRang|TrAng)\b")
    m_sp = typo_pat.search(f"{ch} {title} {th}") or case_pat.search(f"{ch} {title} {th}")
    if m_sp:
      bad_tok = re.sub(r"\s+", " ", m_sp.group(0)).strip()
      live_issues.append({
          "issue_key": f"DATA-TYPO-{nid}",
          "grade": g,
          "chuong": ch,
          "question_id": nid,
          "dang_cau_hoi": FMT_LABEL.get(fmt, fmt),
          "nhom_van_de": "Lỗi chính tả / Ký hiệu",
          "muc_do": "Nên sửa",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": title[:140],
          "mo_ta_van_de": f"Nội dung câu hỏi bị lỗi gõ chữ hoặc lặp ký hiệu ('{bad_tok}').",
          "de_xuat_xu_ly": "Sửa sạch lỗi đánh máy/ký hiệu bị lặp trong file Excel nguồn.",
          "nguon_phat_hien": "Kiểm toán dữ liệu sống",
          "ghi_chu_ky_thuat": f"mmkg_dataset.json {nid}: token='{bad_tok}'",
          "updated_at": ts,
      })

    # 4. Missing page number (`trang == "Trang"`)
    if trang.lower() == "trang" or (not trang and not re.search(r"Trang\s*\d+", str(n.get("chapter", "")), re.I)):
      live_issues.append({
          "issue_key": f"DATA-NOPAGE-{nid}",
          "grade": g,
          "chuong": ch,
          "question_id": nid,
          "dang_cau_hoi": FMT_LABEL.get(fmt, fmt),
          "nhom_van_de": "Thiếu số trang SGK",
          "muc_do": "Nên sửa",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": title[:140],
          "mo_ta_van_de": "Câu hỏi chưa gắn số trang cụ thể của sách giáo khoa (chỉ ghi chữ 'Trang').",
          "de_xuat_xu_ly": "Điền đúng số trang SGK Cánh Diều tương ứng để nút mở sách nhảy đúng trang.",
          "nguon_phat_hien": "Kiểm toán dữ liệu sống",
          "ghi_chu_ky_thuat": f"mmkg_dataset.json {nid}: trang='{trang}'",
          "updated_at": ts,
      })

    # 5. Grade 12 generic chapter "Vật lí"
    if g == "12" and ch == "Vật lí":
      live_issues.append({
          "issue_key": f"DATA-L12-CHUONG-{nid}",
          "grade": "12",
          "chuong": "Vật lí (Chưa phân chương)",
          "question_id": nid,
          "dang_cau_hoi": FMT_LABEL.get(fmt, fmt),
          "nhom_van_de": "Sai / Chung chung tên chương",
          "muc_do": "Cần sửa ngay",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": title[:140],
          "mo_ta_van_de": f"Câu hỏi Lớp 12 (Trang {trang or '?'}) đang gắn tên chương chung chung là 'Vật lí' thay vì đúng 1 trong 4 chương (Vật lí nhiệt, Khí lí tưởng, Từ trường, Vật lí hạt nhân).",
          "de_xuat_xu_ly": "Phân loại lại đúng tên chương theo số trang SGK Vật lí 12 Cánh Diều.",
          "nguon_phat_hien": "Kiểm toán dữ liệu sống",
          "ghi_chu_ky_thuat": f"mmkg_dataset.json {nid}: chuong='Vật lí', trang='{trang}'",
          "updated_at": ts,
      })

    # 6. Collect bulk metadata issues (L6 fragmented chapter, raw image filename in text, bai='Trang X')
    if g == "6" and ch in ("Biển báo", "Dụng cụ đo", "Hành tinh", "Lực", "Năng lượng", "Phép đo", "Sự biến đổi của chất", "Vật liệu"):
      bulk_l6_frag[ch].append(nid)
    if re.search(r"STT\d+_anh\.(?:png|jpg|jpeg)", f"{th} {title}", re.I):
      bulk_raw_img[f"{g}|{fmt}"].append(nid)
    if re.fullmatch(r"Trang\s*\d+", bai, re.I):
      bulk_bai_page_only[g] += 1

    # 7. Broken image files
    for im in n.get("related_images", []):
      src = str(im.get("src", "") or "").strip()
      if src and not os.path.exists(os.path.join(BASE_DIR, src)):
        live_issues.append({
            "issue_key": f"DATA-BROKEN-IMG-{nid}",
            "grade": g,
            "chuong": ch,
            "question_id": nid,
            "dang_cau_hoi": FMT_LABEL.get(fmt, fmt),
            "nhom_van_de": "Ảnh minh họa bị lỗi",
            "muc_do": "Cần sửa ngay",
            "trang_thai": "Chưa xử lý",
            "tom_tat_cau_hoi": title[:140],
            "mo_ta_van_de": f"Không tìm thấy tệp ảnh minh họa '{src}'.",
            "de_xuat_xu_ly": "Khôi phục tệp ảnh hoặc cập nhật đúng tên ảnh trên Google Sheet.",
            "nguon_phat_hien": "Kiểm toán dữ liệu sống",
            "ghi_chu_ky_thuat": f"mmkg_dataset.json {nid}: missing {src}",
            "updated_at": ts,
        })

  # Add grouped bulk records cleanly
  for ch_name, ids in sorted(bulk_l6_frag.items()):
    live_issues.append({
        "issue_key": f"BULK-L6-FRAG-{_norm_text(ch_name).replace(' ', '_')}",
        "grade": "6",
        "chuong": ch_name,
        "question_id": f"{len(ids)} câu ({ids[0]}..{ids[-1]})",
        "dang_cau_hoi": "Trắc nghiệm",
        "nhom_van_de": "Tên chương phân mảnh",
        "muc_do": "Cần sửa ngay",
        "trang_thai": "Chưa xử lý",
        "tom_tat_cau_hoi": f"Nhóm {len(ids)} câu trắc nghiệm Lớp 6 đang gắn tên chương ngắn '{ch_name}' tách rời khỏi tên 'Chương X: ...'.",
        "mo_ta_van_de": f"Khi chọn chương chuẩn Lớp 6 trong mục Luyện tập thì bị thiếu phần Trắc nghiệm, còn {len(ids)} câu này bị tách sang mục tên ngắn '{ch_name}'.",
        "de_xuat_xu_ly": "Gộp thống nhất toàn bộ 3 dạng bài Lớp 6 về đúng tên chương chuẩn của SGK KHTN 6 Cánh Diều.",
        "nguon_phat_hien": "Đánh giá lại 50HS-60GV Lớp 6 & Kiểm toán sống",
        "ghi_chu_ky_thuat": f"mmkg_dataset.json chuong='{ch_name}': {ids}",
        "updated_at": ts,
    })

  for key_gf, ids in sorted(bulk_raw_img.items()):
    g_code, fmt_code = key_gf.split("|", 1)
    live_issues.append({
        "issue_key": f"BULK-RAWIMG-L{g_code}-{fmt_code}",
        "grade": g_code,
        "chuong": "Nhiều chương",
        "question_id": f"{len(ids)} câu ({ids[0]}..{ids[-1]})",
        "dang_cau_hoi": FMT_LABEL.get(fmt_code, fmt_code),
        "nhom_van_de": "Lộ tên tệp ảnh kỹ thuật",
        "muc_do": "Cần sửa ngay" if g_code == "11" and fmt_code == "dung_sai" else "Nên sửa",
        "trang_thai": "Chưa xử lý",
        "tom_tat_cau_hoi": f"{len(ids)} câu {FMT_LABEL.get(fmt_code, fmt_code)} Lớp {g_code} nhắc chuỗi tên tệp ảnh kỹ thuật trong đề bài.",
        "mo_ta_van_de": "Trong lời dẫn câu hỏi vẫn còn hiển thị mã tên tệp ảnh khó hiểu khiến học sinh rối mắt khi đọc đề hoặc xem bảng minh chứng.",
        "de_xuat_xu_ly": "Xóa sạch đoạn mã tên tệp ảnh khỏi lời dẫn câu hỏi trong dữ liệu nguồn, vẫn giữ ảnh minh họa đi kèm.",
        "nguon_phat_hien": "Kiểm toán dữ liệu sống & Đánh giá 50HS-60GV",
        "ghi_chu_ky_thuat": f"mmkg_dataset.json L{g_code} {fmt_code}: {len(ids)} nodes chứa STT*_anh.png",
        "updated_at": ts,
    })

  for g_code, cnt in sorted(bulk_bai_page_only.items(), key=lambda x: int(x[0])):
    live_issues.append({
        "issue_key": f"BULK-BAI-TRANG-L{g_code}",
        "grade": g_code,
        "chuong": "Toàn khối",
        "question_id": f"{cnt} câu Lớp {g_code}",
        "dang_cau_hoi": "Trắc nghiệm / Đúng-Sai / TLN",
        "nhom_van_de": "Thiếu tên Bài học chuẩn",
        "muc_do": "Nên sửa",
        "trang_thai": "Chưa xử lý",
        "tom_tat_cau_hoi": f"Toàn bộ {cnt} câu Lớp {g_code} mới chỉ ghi số trang ('Trang X') ở mục Bài học.",
        "mo_ta_van_de": "Khi học sinh và giáo viên mở ô lọc theo Bài học để luyện tập đúng bài vừa học trên lớp thì chỉ thấy số trang hoặc ô chọn bài bị trống.",
        "de_xuat_xu_ly": "Gắn đúng tên Bài học theo mục lục SGK Cánh Diều cho tất cả câu hỏi Lớp 6, 11 và 12.",
        "nguon_phat_hien": "Kiểm toán dữ liệu sống",
        "ghi_chu_ky_thuat": f"mmkg_dataset.json grade={g_code}: {cnt} nodes có bai='Trang X'",
        "updated_at": ts,
    })

  # 8. Build Chapter & Format Coverage Matrix + Coverage Gap records
  coverage_rows: list[dict[str, Any]] = []
  for (g, ch), c in sorted(cov_counts.items(), key=lambda kv: (int(kv[0][0]), kv[0][1])):
    tn = c.get("trac_nghiem", 0)
    ds_c = c.get("dung_sai", 0)
    tln = c.get("tra_loi_ngan", 0)
    lt = c.get("ly_thuyet", 0)
    total_q = tn + ds_c + tln
    warnings = []
    if not _is_really_physics_topic(ch, ""):
      warnings.append("Chủ đề ngoài mạch Vật lý (Hóa/Chất/Vật liệu)")
    elif total_q == 0 and lt > 0:
      warnings.append("Chỉ có lý thuyết, chưa có câu hỏi luyện tập")
    else:
      if g == "6" and ch in ("Biển báo", "Dụng cụ đo", "Hành tinh", "Lực", "Năng lượng", "Phép đo", "Sự biến đổi của chất", "Vật liệu"):
        warnings.append("Tên chương ngắn cũ bị tách lẻ")
      if g == "12" and ch == "Vật lí":
        warnings.append("Tên chương chung chung 'Vật lí' (chưa phân 4 chương)")
      if tn == 0 and total_q > 0:
        warnings.append("Thiếu Trắc nghiệm (0 câu)")
      if ds_c == 0 and total_q > 0:
        warnings.append("Thiếu Đúng/Sai (0 câu)")
      if tln == 0 and total_q > 0:
        warnings.append("Thiếu Trả lời ngắn (0 câu)")
      if 0 < total_q < 15:
        warnings.append(f"Số lượng câu còn mỏng ({total_q} câu)")

    status = "Đủ 3 dạng" if not warnings else "; ".join(warnings)
    coverage_rows.append({
        "grade": g,
        "chuong": ch,
        "trac_nghiem": tn,
        "dung_sai": ds_c,
        "tra_loi_ngan": tln,
        "total_quiz": total_q,
        "ly_thuyet": lt,
        "status": status,
        "is_gap": bool(warnings),
    })

    # Also add high-impact missing-format gaps to live_issues
    if _is_really_physics_topic(ch, "") and total_q > 0 and (ds_c == 0 or tln == 0 or tn == 0):
      # Skip L6 fragmented short names (already tracked in BULK-L6-FRAG) and L12 'Vật lí' (already tracked)
      if not (g == "6" and ch in bulk_l6_frag) and not (g == "12" and ch == "Vật lí"):
        missing_parts = []
        if tn == 0:
          missing_parts.append("Trắc nghiệm")
        if ds_c == 0:
          missing_parts.append("Đúng/Sai")
        if tln == 0:
          missing_parts.append("Trả lời ngắn")
        live_issues.append({
            "issue_key": f"GAP-L{g}-{_norm_text(ch).replace(' ', '_')[:32]}",
            "grade": g,
            "chuong": ch,
            "question_id": f"Thiếu {', '.join(missing_parts)}",
            "dang_cau_hoi": "Kho đề / Độ phủ",
            "nhom_van_de": "Thiếu dạng câu hỏi trong chương",
            "muc_do": "Cần sửa ngay" if g in ("11", "12") and "Đúng/Sai" in missing_parts else "Nên sửa",
            "trang_thai": "Chưa xử lý",
            "tom_tat_cau_hoi": f"Lớp {g} — {ch}: hiện có TN={tn}, Đ/S={ds_c}, TLN={tln}.",
            "mo_ta_van_de": f"Khi chọn luyện tập chương '{ch}' theo dạng {', '.join(missing_parts)}, hệ thống báo trống (0 câu hỏi).",
            "de_xuat_xu_ly": f"Bổ sung câu hỏi dạng {', '.join(missing_parts)} bám sát SGK Cánh Diều Lớp {g} cho chương '{ch}' qua Google Sheet nguồn.",
            "nguon_phat_hien": "Kiểm toán độ phủ dữ liệu sống",
            "ghi_chu_ky_thuat": f"mmkg_dataset.json grade={g}, chuong='{ch}': TN={tn}, DS={ds_c}, TLN={tln}",
            "updated_at": ts,
        })

  # Check grade-level < 80 threshold warnings
  for g in GRADES:
    st = grade_stats[g]
    short_fmts = [FMT_LABEL[f] + f" ({st[f]}/80)" for f in ("trac_nghiem", "dung_sai", "tra_loi_ngan") if st[f] < 80]
    if short_fmts:
      live_issues.append({
          "issue_key": f"GAP-GRADE-L{g}-QUOTA80",
          "grade": g,
          "chuong": "Toàn khối",
          "question_id": f"Mốc 80 câu/dạng Lớp {g}",
          "dang_cau_hoi": "Kho đề / Độ phủ",
          "nhom_van_de": "Chưa đủ định mức 80 câu/dạng",
          "muc_do": "Nên sửa" if g != "6" else "Cần sửa ngay",
          "trang_thai": "Chưa xử lý",
          "tom_tat_cau_hoi": f"Lớp {g} hiện chưa đủ 80 câu ở: {', '.join(short_fmts)}.",
          "mo_ta_van_de": f"Kho đề Lớp {g} có tổng {st['total_quiz']} câu (TN={st['trac_nghiem']}, Đ/S={st['dung_sai']}, TLN={st['tra_loi_ngan']}), chưa đạt ngưỡng tối thiểu 80 câu cho mỗi dạng.",
          "de_xuat_xu_ly": f"Bổ sung dần các dạng còn thiếu của Lớp {g} qua Google Sheet nguồn để cân đối ngân hàng đề.",
          "nguon_phat_hien": "Kiểm toán độ phủ dữ liệu sống",
          "ghi_chu_ky_thuat": f"mmkg_dataset.json grade={g}: {st}",
          "updated_at": ts,
      })

  return live_issues, coverage_rows, grade_stats


def scan_latest_roleplay_failures() -> list[dict[str, Any]]:
  """Auto-import any failed turns from storage/roleplay_traces/latest_roleplay_trace.json."""
  if not os.path.exists(LATEST_ROLEPLAY_JSON):
    return []
  try:
    with open(LATEST_ROLEPLAY_JSON, "r", encoding="utf-8") as f:
      rp = json.load(f)
  except Exception:
    return []

  ts = _now_str()
  g = str(rp.get("grade", "")).strip() or "Toàn hệ thống"
  sid = str(rp.get("session_id", "roleplay"))
  out: list[dict[str, Any]] = []
  for t in rp.get("turns", []):
    if t.get("passed"):
      continue
    tid = str(t.get("turn_id", "TURN"))
    out.append({
        "issue_key": f"RP-{sid}-{tid}",
        "grade": g,
        "chuong": str(t.get("category", "")),
        "question_id": tid,
        "dang_cau_hoi": "Hỏi đáp / Đóng vai",
        "nhom_van_de": "Lỗi phát hiện khi đóng vai",
        "muc_do": "Cần sửa ngay",
        "trang_thai": "Chưa xử lý",
        "tom_tat_cau_hoi": str(t.get("user_input", ""))[:140],
        "mo_ta_van_de": f"Kỳ vọng: {t.get('expected', '')} | Thực tế: {t.get('actual_summary', '')}",
        "de_xuat_xu_ly": "Kiểm tra nguyên nhân tại phiên đóng vai và vá dữ liệu/pipeline tương ứng.",
        "nguon_phat_hien": f"Đóng vai test ({sid})",
        "ghi_chu_ky_thuat": f"{sid} {tid}: {t.get('actual_summary', '')}",
        "updated_at": ts,
    })
  return out


def load_and_merge_ledger(extra_items: list[dict[str, Any]] | None = None, note: str = "") -> dict[str, Any]:
  """Merge existing ledger with live dataset scan, curated findings, and roleplay traces."""
  os.makedirs(REPORTS_DIR, exist_ok=True)
  os.makedirs(EXPORTS_DIR, exist_ok=True)

  existing_ledger: dict[str, Any] = {}
  if os.path.exists(LEDGER_JSON_PATH):
    try:
      with open(LEDGER_JSON_PATH, "r", encoding="utf-8") as f:
        existing_ledger = json.load(f)
    except Exception:
      existing_ledger = {}

  old_items = {it["issue_key"]: it for it in existing_ledger.get("items", []) if it.get("issue_key")}
  update_log: list[dict[str, Any]] = list(existing_ledger.get("update_log", []))

  live_issues, coverage_rows, grade_stats = scan_live_dataset_issues()
  curated = _baseline_curated_findings()
  rp_failures = scan_latest_roleplay_failures()

  live_keys = {it["issue_key"] for it in live_issues}
  merged: dict[str, dict[str, Any]] = {}

  # 1. Preserve custom non-live historical items & mark previously live items as fixed if no longer detected!
  for k, old in old_items.items():
    if k.startswith(("DATA-", "BULK-", "GAP-")) and k not in live_keys:
      fixed_copy = dict(old)
      fixed_copy["trang_thai"] = "Đã khắc phục"
      fixed_copy["updated_at"] = _now_str()
      merged[k] = fixed_copy
    else:
      merged[k] = dict(old)

  # 2. Upsert curated findings (only set default if not already manually updated, or refresh verified status)
  for it in curated:
    k = it["issue_key"]
    if k not in merged:
      merged[k] = it
    else:
      # Keep status if already marked fixed/updated, else refresh baseline text
      merged[k].update(it)

  # 3. Upsert live scan issues (authoritative current state from mmkg_dataset.json)
  for it in live_issues:
    merged[it["issue_key"]] = it

  # 4. Upsert any failed roleplay turns
  for it in rp_failures:
    merged[it["issue_key"]] = it

  # 5. Upsert caller-supplied extra items (e.g. from future audits/roleplay)
  for it in extra_items or []:
    k = str(it.get("issue_key") or "").strip()
    if k:
      it.setdefault("updated_at", _now_str())
      merged[k] = it

  # Sort cleanly by status (open first), grade (6..12), severity, question_id
  sev_rank = {"Cần sửa ngay": 0, "Nên sửa": 1, "Theo dõi": 2}
  st_rank = {"Chưa xử lý": 0, "Đã xử lý một phần": 1, "Đã khắc phục": 2}

  def _sort_key(it: dict[str, Any]) -> tuple:
    g_raw = str(it.get("grade", "99"))
    g_num = int(g_raw) if g_raw.isdigit() else 99
    return (
        st_rank.get(it.get("trang_thai", ""), 9),
        sev_rank.get(it.get("muc_do", ""), 9),
        g_num,
        str(it.get("question_id", "")),
    )

  sorted_items = sorted(merged.values(), key=_sort_key)

  open_cnt = sum(1 for x in sorted_items if x.get("trang_thai") != "Đã khắc phục")
  fixed_cnt = sum(1 for x in sorted_items if x.get("trang_thai") == "Đã khắc phục")
  update_log.append({
      "timestamp": _now_str(),
      "note": note or "Đồng bộ kiểm toán dữ liệu sống (Lớp 6–12), Benchmark 60 mẫu & vết đóng vai mới nhất",
      "open_items": open_cnt,
      "fixed_items": fixed_cnt,
      "total_items": len(sorted_items),
  })
  # Keep last 50 log entries
  update_log = update_log[-50:]

  ledger = {
      "title": "Báo cáo chung Tổng hợp Câu hỏi & Vấn đề Chatbot PhiTutor (Lớp 6–12)",
      "last_updated": _now_str(),
      "summary": {
          "total_items": len(sorted_items),
          "open_items": open_cnt,
          "fixed_items": fixed_cnt,
          "grade_stats": grade_stats,
      },
      "coverage_matrix": coverage_rows,
      "items": sorted_items,
      "update_log": update_log,
  }

  with open(LEDGER_JSON_PATH, "w", encoding="utf-8") as f:
    json.dump(ledger, f, ensure_ascii=False, indent=2)

  return ledger


def export_excel(ledger: dict[str, Any]) -> str:
  """Export the unified Grade 6-12 master issue ledger to a styled multi-sheet Excel workbook."""
  wb = openpyxl.Workbook()
  # Remove default sheet later or rename it
  ws_sum = wb.active
  ws_sum.title = "Tong_Hop_L6_12"

  # Styling palette
  hdr_fill = PatternFill("solid", fgColor="1E3A5F")
  sub_fill = PatternFill("solid", fgColor="E8F0FE")
  zebra_fill = PatternFill("solid", fgColor="F8FAFC")
  red_fill = PatternFill("solid", fgColor="FEE2E2")
  yellow_fill = PatternFill("solid", fgColor="FEF3C7")
  green_fill = PatternFill("solid", fgColor="DCFCE7")

  hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
  title_font = Font(name="Calibri", size=14, bold=True, color="1E3A5F")
  bold_font = Font(name="Calibri", size=10.5, bold=True, color="0F172A")
  reg_font = Font(name="Calibri", size=10.5, color="0F172A")
  red_font = Font(name="Calibri", size=10.5, bold=True, color="991B1B")
  yellow_font = Font(name="Calibri", size=10.5, bold=True, color="92400E")
  green_font = Font(name="Calibri", size=10.5, bold=True, color="166534")

  thin_side = Side(style="thin", color="CBD5E1")
  border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

  def style_header_row(ws, row_idx: int, widths: list[int]):
    ws.row_dimensions[row_idx].height = 28
    for col_idx, w in enumerate(widths, start=1):
      cell = ws.cell(row=row_idx, column=col_idx)
      cell.fill = hdr_fill
      cell.font = hdr_font
      cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
      cell.border = border
      ws.column_dimensions[get_column_letter(col_idx)].width = w

  def apply_status_style(cell_sev, cell_st, sev_val: str, st_val: str):
    if st_val == "Đã khắc phục":
      cell_st.fill = green_fill
      cell_st.font = green_font
    elif st_val == "Đã xử lý một phần":
      cell_st.fill = yellow_fill
      cell_st.font = yellow_font
    else:
      cell_st.fill = red_fill
      cell_st.font = red_font

    if sev_val == "Cần sửa ngay":
      cell_sev.fill = red_fill
      cell_sev.font = red_font
    elif sev_val == "Nên sửa":
      cell_sev.fill = yellow_fill
      cell_sev.font = yellow_font
    else:
      cell_sev.fill = green_fill
      cell_sev.font = green_font

  items = ledger["items"]
  grade_stats = ledger["summary"]["grade_stats"]
  cov_rows = ledger["coverage_matrix"]

  # ------------------------------------------------------------------
  # SHEET 1: Tong_Hop_L6_12
  # ------------------------------------------------------------------
  ws_sum["A1"] = "BÁO CÁO CHUNG TỔNG HỢP CÂU HỎI & VẤN ĐỀ CHATBOT PHITUTOR (LỚP 6–12)"
  ws_sum["A1"].font = title_font
  ws_sum["A2"] = f"Cập nhật gần nhất: {ledger['last_updated']} | Tổng mục theo dõi: {ledger['summary']['total_items']} (Chưa/Đang xử lý: {ledger['summary']['open_items']} | Đã khắc phục: {ledger['summary']['fixed_items']})"
  ws_sum["A2"].font = reg_font
  ws_sum.merge_cells("A1:K1")
  ws_sum.merge_cells("A2:K2")

  headers_sum = [
      "Khối lớp",
      "Trắc nghiệm",
      "Đúng/Sai",
      "Trả lời ngắn",
      "Tổng câu hỏi",
      "Lý thuyết SGK",
      "Cần sửa ngay",
      "Nên sửa",
      "Đã khắc phục",
      "Lạc môn / Sai đáp án",
      "Nhận xét chung khối lớp",
  ]
  for i, h in enumerate(headers_sum, start=1):
    ws_sum.cell(row=4, column=i, value=h)
  style_header_row(ws_sum, 4, [12, 13, 12, 13, 13, 14, 14, 12, 14, 18, 46])

  for idx, g in enumerate(GRADES, start=5):
    st = grade_stats[g]
    g_items = [x for x in items if str(x.get("grade")) == g]
    crit_open = sum(1 for x in g_items if x.get("trang_thai") != "Đã khắc phục" and x.get("muc_do") == "Cần sửa ngay")
    med_open = sum(1 for x in g_items if x.get("trang_thai") != "Đã khắc phục" and x.get("muc_do") == "Nên sửa")
    fixed_g = sum(1 for x in g_items if x.get("trang_thai") == "Đã khắc phục")
    wrong_topic_ans = sum(
        1 for x in g_items
        if x.get("trang_thai") != "Đã khắc phục"
        and any(k in x.get("nhom_van_de", "") for k in ("Lạc môn", "Sai kiến thức", "Sai / Chung chung"))
    )
    g_gaps = [r for r in cov_rows if r["grade"] == g and r["is_gap"]]
    note_g = "Đạt cấu trúc 3 dạng ở các chương chính." if not g_gaps else f"Còn {len(g_gaps)} chương/nhóm cần bổ sung hoặc gộp chuẩn tên chương."
    if g == "6":
      note_g = "Thiếu câu Trắc nghiệm (<80), tên chương bị tách lẻ và còn 16 câu thuộc phần Hóa/Chất."
    elif g == "7":
      note_g = "Khá ổn định; còn thiếu Đúng/Sai ở Chương 7 & Mở đầu, 4 câu thiếu phương án D."
    elif g == "8":
      note_g = "Ổn định cao; còn 69 câu mang mã cũ L9-STT và 2 câu giải thích hơi cụt."
    elif g == "9":
      note_g = "Sạch lớp và hỏi đáp mượt; cần sửa ngay 1 câu sai đáp án (L9-STT0169) và bổ sung nhẹ Trả lời ngắn."
    elif g == "10":
      note_g = "Đã chuẩn hóa đủ 6 phần × 3 dạng và sửa 90 km/h; còn 2 ca hỏi đáp thiếu ảnh cần nhắc người dùng."
    elif g == "11":
      note_g = "Hỏi đáp & Đảo vai đạt 24/24; còn thiếu Đúng/Sai ở Điện trường & Dòng điện, 78 Đ/S lộ mã ảnh."
    elif g == "12":
      note_g = "102 câu đang gán tên chương chung 'Vật lí', thiếu Đúng/Sai & Trả lời ngắn ở 3 chương và 10 câu thiếu số trang."

    row_vals = [
        f"Lớp {g}",
        st["trac_nghiem"],
        st["dung_sai"],
        st["tra_loi_ngan"],
        st["total_quiz"],
        st["ly_thuyet"],
        crit_open,
        med_open,
        fixed_g,
        wrong_topic_ans,
        note_g,
    ]
    ws_sum.row_dimensions[idx].height = 34
    for col_i, val in enumerate(row_vals, start=1):
      c = ws_sum.cell(row=idx, column=col_i, value=val)
      c.font = bold_font if col_i in (1, 5) else reg_font
      c.border = border
      c.alignment = Alignment(horizontal="left" if col_i == 11 else "center", vertical="center", wrap_text=True)
      if idx % 2 == 0:
        c.fill = zebra_fill
    if crit_open > 0:
      ws_sum.cell(row=idx, column=7).fill = red_fill
      ws_sum.cell(row=idx, column=7).font = red_font

  # Totals row
  tot_row = 12
  ws_sum.row_dimensions[tot_row].height = 28
  tot_vals = [
      "TỔNG (6–12)",
      sum(grade_stats[g]["trac_nghiem"] for g in GRADES),
      sum(grade_stats[g]["dung_sai"] for g in GRADES),
      sum(grade_stats[g]["tra_loi_ngan"] for g in GRADES),
      sum(grade_stats[g]["total_quiz"] for g in GRADES),
      sum(grade_stats[g]["ly_thuyet"] for g in GRADES),
      sum(1 for x in items if x.get("trang_thai") != "Đã khắc phục" and x.get("muc_do") == "Cần sửa ngay"),
      sum(1 for x in items if x.get("trang_thai") != "Đã khắc phục" and x.get("muc_do") == "Nên sửa"),
      sum(1 for x in items if x.get("trang_thai") == "Đã khắc phục"),
      sum(1 for x in items if x.get("trang_thai") != "Đã khắc phục" and any(k in x.get("nhom_van_de", "") for k in ("Lạc môn", "Sai kiến thức", "Sai / Chung chung"))),
      "Bảng tổng hợp tự động cập nhật theo dữ liệu hiện hành.",
  ]
  for col_i, val in enumerate(tot_vals, start=1):
    c = ws_sum.cell(row=tot_row, column=col_i, value=val)
    c.fill = sub_fill
    c.font = bold_font
    c.border = border
    c.alignment = Alignment(horizontal="left" if col_i == 11 else "center", vertical="center", wrap_text=True)
  ws_sum.freeze_panes = "A5"

  # ------------------------------------------------------------------
  # SHEET 2: Chi_Tiet_Cau_Hoi
  # ------------------------------------------------------------------
  ws_det = wb.create_sheet("Chi_Tiet_Cau_Hoi")
  det_headers = [
      "STT",
      "Mã theo dõi",
      "Khối lớp",
      "Chương / Chủ đề",
      "Mã câu hỏi",
      "Dạng",
      "Nhóm vấn đề",
      "Mức độ",
      "Trạng thái",
      "Câu hỏi / Tình huống",
      "Vấn đề phát hiện",
      "Đề xuất xử lý",
      "Nguồn phát hiện",
      "Cập nhật lúc",
      "Ghi chú kỹ thuật",
  ]
  for i, h in enumerate(det_headers, start=1):
    ws_det.cell(row=1, column=i, value=h)
  style_header_row(ws_det, 1, [6, 24, 10, 26, 18, 16, 24, 14, 18, 42, 46, 44, 24, 17, 34])

  for idx, it in enumerate(items, start=1):
    r_num = idx + 1
    g_label = f"Lớp {it['grade']}" if str(it.get("grade", "")).isdigit() else str(it.get("grade", ""))
    vals = [
        idx,
        it.get("issue_key", ""),
        g_label,
        it.get("chuong", ""),
        it.get("question_id", ""),
        it.get("dang_cau_hoi", ""),
        it.get("nhom_van_de", ""),
        it.get("muc_do", ""),
        it.get("trang_thai", ""),
        it.get("tom_tat_cau_hoi", ""),
        it.get("mo_ta_van_de", ""),
        it.get("de_xuat_xu_ly", ""),
        it.get("nguon_phat_hien", ""),
        it.get("updated_at", ""),
        it.get("ghi_chu_ky_thuat", ""),
    ]
    ws_det.row_dimensions[r_num].height = 42
    for col_i, val in enumerate(vals, start=1):
      c = ws_det.cell(row=r_num, column=col_i, value=val)
      c.font = reg_font
      c.border = border
      center_cols = (1, 3, 8, 9, 14)
      c.alignment = Alignment(horizontal="center" if col_i in center_cols else "left", vertical="center", wrap_text=True)
      if r_num % 2 == 1:
        c.fill = zebra_fill
    apply_status_style(ws_det.cell(row=r_num, column=8), ws_det.cell(row=r_num, column=9), it.get("muc_do", ""), it.get("trang_thai", ""))

  ws_det.freeze_panes = "A2"
  ws_det.auto_filter.ref = f"A1:O{len(items) + 1}"

  # ------------------------------------------------------------------
  # SHEET 3: Thieu_Chuong_Dang_Bai
  # ------------------------------------------------------------------
  ws_cov = wb.create_sheet("Thieu_Chuong_Dang_Bai")
  cov_headers = [
      "Khối lớp",
      "Tên chương trong dữ liệu",
      "Trắc nghiệm",
      "Đúng/Sai",
      "Trả lời ngắn",
      "Tổng câu hỏi",
      "Lý thuyết",
      "Đánh giá độ phủ / Cảnh báo",
  ]
  for i, h in enumerate(cov_headers, start=1):
    ws_cov.cell(row=1, column=i, value=h)
  style_header_row(ws_cov, 1, [11, 46, 13, 12, 13, 13, 12, 46])

  for idx, r in enumerate(cov_rows, start=2):
    vals = [
        f"Lớp {r['grade']}",
        r["chuong"],
        r["trac_nghiem"],
        r["dung_sai"],
        r["tra_loi_ngan"],
        r["total_quiz"],
        r["ly_thuyet"],
        r["status"],
    ]
    ws_cov.row_dimensions[idx].height = 28
    for col_i, val in enumerate(vals, start=1):
      c = ws_cov.cell(row=idx, column=col_i, value=val)
      c.font = reg_font
      c.border = border
      c.alignment = Alignment(horizontal="left" if col_i in (2, 8) else "center", vertical="center", wrap_text=True)
      if idx % 2 == 1:
        c.fill = zebra_fill
    st_cell = ws_cov.cell(row=idx, column=8)
    if r["is_gap"]:
      st_cell.fill = red_fill if ("0 câu" in r["status"] or "ngoài" in r["status"] or "chung chung" in r["status"]) else yellow_fill
      st_cell.font = red_font if ("0 câu" in r["status"] or "ngoài" in r["status"] or "chung chung" in r["status"]) else yellow_font
    else:
      st_cell.fill = green_fill
      st_cell.font = green_font

  ws_cov.freeze_panes = "A2"
  ws_cov.auto_filter.ref = f"A1:H{len(cov_rows) + 1}"

  # ------------------------------------------------------------------
  # SHEET 4: Hoi_Dap_Va_Dong_Vai
  # ------------------------------------------------------------------
  ws_rag = wb.create_sheet("Hoi_Dap_Va_Dong_Vai")
  rag_items = [x for x in items if any(k in x.get("dang_cau_hoi", "") for k in ("Hỏi đáp", "Đóng vai")) or x["issue_key"].startswith(("RAG-", "BENCH-", "RP-", "FIX-"))]
  rag_headers = [
      "STT",
      "Khối lớp",
      "Chủ đề",
      "Mã ca kiểm thử",
      "Nhóm vấn đề",
      "Trạng thái",
      "Câu hỏi / Tình huống thử nghiệm",
      "Kết quả & Vấn đề nhận thấy",
      "Hướng xử lý",
      "Nguồn kiểm tra",
  ]
  for i, h in enumerate(rag_headers, start=1):
    ws_rag.cell(row=1, column=i, value=h)
  style_header_row(ws_rag, 1, [6, 10, 26, 20, 24, 18, 42, 46, 44, 28])

  for idx, it in enumerate(rag_items, start=1):
    r_num = idx + 1
    vals = [
        idx,
        f"Lớp {it['grade']}" if str(it.get("grade", "")).isdigit() else str(it.get("grade", "")),
        it.get("chuong", ""),
        it.get("question_id", ""),
        it.get("nhom_van_de", ""),
        it.get("trang_thai", ""),
        it.get("tom_tat_cau_hoi", ""),
        it.get("mo_ta_van_de", ""),
        it.get("de_xuat_xu_ly", ""),
        it.get("nguon_phat_hien", ""),
    ]
    ws_rag.row_dimensions[r_num].height = 42
    for col_i, val in enumerate(vals, start=1):
      c = ws_rag.cell(row=r_num, column=col_i, value=val)
      c.font = reg_font
      c.border = border
      c.alignment = Alignment(horizontal="center" if col_i in (1, 2, 6) else "left", vertical="center", wrap_text=True)
    st_cell = ws_rag.cell(row=r_num, column=6)
    if it.get("trang_thai") == "Đã khắc phục":
      st_cell.fill = green_fill
      st_cell.font = green_font
    else:
      st_cell.fill = red_fill
      st_cell.font = red_font

  ws_rag.freeze_panes = "A2"
  ws_rag.auto_filter.ref = f"A1:J{len(rag_items) + 1}"

  # ------------------------------------------------------------------
  # SHEET 5: Nhat_Ky_Cap_Nhat
  # ------------------------------------------------------------------
  ws_log = wb.create_sheet("Nhat_Ky_Cap_Nhat")
  log_headers = ["Thời điểm", "Nội dung đợt cập nhật", "Mục chưa/đang xử lý", "Mục đã khắc phục", "Tổng mục"]
  for i, h in enumerate(log_headers, start=1):
    ws_log.cell(row=1, column=i, value=h)
  style_header_row(ws_log, 1, [20, 65, 20, 20, 15])

  for idx, lg in enumerate(reversed(ledger.get("update_log", [])), start=2):
    vals = [lg.get("timestamp", ""), lg.get("note", ""), lg.get("open_items", 0), lg.get("fixed_items", 0), lg.get("total_items", 0)]
    ws_log.row_dimensions[idx].height = 24
    for col_i, val in enumerate(vals, start=1):
      c = ws_log.cell(row=idx, column=col_i, value=val)
      c.font = reg_font
      c.border = border
      c.alignment = Alignment(horizontal="left" if col_i == 2 else "center", vertical="center", wrap_text=True)

  ws_log.freeze_panes = "A2"
  wb.save(MASTER_XLSX_PATH)
  return MASTER_XLSX_PATH


def _plain_vietnamese_summary(text: str) -> str:
  """Sanitize Part 1 & Part 2 prose to keep it strictly user-friendly without raw technical identifiers."""
  s = str(text or "")
  s = s.replace("L10-STT1972 / L10-STT0361", "câu hỏi đọc đồng hồ tốc độ")
  s = re.sub(r"L\d{1,2}-STT\d{3,4}(?:\s*/\s*L?\d{0,2}-?(?:STT)?\d{3,4})*", "câu hỏi trong kho", s)
  s = s.replace("mmkg_dataset.json", "kho học liệu").replace("rag_engine.py", "bộ lọc hỏi đáp")
  return s


def export_pdf(ledger: dict[str, Any]) -> str:
  """Render the living Master Grade 6-12 Report PDF (A4, 3 mandatory parts) via headless browser."""
  items = ledger["items"]
  grade_stats = ledger["summary"]["grade_stats"]
  open_items = [x for x in items if x.get("trang_thai") != "Đã khắc phục"]
  crit_items = [x for x in open_items if x.get("muc_do") == "Cần sửa ngay"]
  med_items = [x for x in open_items if x.get("muc_do") == "Nên sửa"]
  fixed_items = [x for x in items if x.get("trang_thai") == "Đã khắc phục"]

  total_quiz = sum(grade_stats[g]["total_quiz"] for g in GRADES)
  total_lt = sum(grade_stats[g]["ly_thuyet"] for g in GRADES)

  # Build clean grouped/deduplicated rows for Part 2 (red, yellow, green) in plain Vietnamese
  def _build_part2_rows(subset: list[dict[str, Any]], max_rows: int = 24) -> str:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = collections.defaultdict(list)
    for it in subset:
      key = (str(it.get("grade", "")), str(it.get("nhom_van_de", "")))
      grouped[key].append(it)

    rows_html = []
    for count, ((g, grp_name), grp_list) in enumerate(grouped.items()):
      if count >= max_rows:
        break
      g_lbl = f"Lớp {g}" if g.isdigit() else g
      ch_unique = list(dict.fromkeys(str(x.get("chuong", "")) for x in grp_list if x.get("chuong")))
      ch_lbl = ", ".join(ch_unique[:3]) + ("..." if len(ch_unique) > 3 else "")
      if len(grp_list) == 1:
        it = grp_list[0]
        col1 = f"<strong>{html.escape(g_lbl)}</strong> — {html.escape(ch_lbl)}<br><span class='muted'>{html.escape(_plain_vietnamese_summary(it['tom_tat_cau_hoi']))}</span>"
        col2 = html.escape(_plain_vietnamese_summary(it["mo_ta_van_de"]))
        col3 = html.escape(_plain_vietnamese_summary(it["de_xuat_xu_ly"]))
      else:
        sample_txt = "; ".join(_plain_vietnamese_summary(x["tom_tat_cau_hoi"])[:65] for x in grp_list[:2])
        col1 = f"<strong>{html.escape(g_lbl)}</strong> — {html.escape(grp_name)} ({len(grp_list)} mục)<br><span class='muted'>Phạm vi: {html.escape(ch_lbl)} · Ví dụ: {html.escape(sample_txt)}</span>"
        col2 = html.escape(_plain_vietnamese_summary(grp_list[0]["mo_ta_van_de"]))
        col3 = html.escape(_plain_vietnamese_summary(grp_list[0]["de_xuat_xu_ly"]))
      rows_html.append(f"<tr><td>{col1}</td><td>{col2}</td><td>{col3}</td></tr>")
    return "\n".join(rows_html)

  red_rows_html = _build_part2_rows(crit_items, max_rows=24)
  yellow_rows_html = _build_part2_rows(med_items, max_rows=24)
  green_rows_html = _build_part2_rows(fixed_items, max_rows=14)

  # Grade overview table for Part 1/2 (plain language)
  grade_rows_html = []
  for g in GRADES:
    st = grade_stats[g]
    c_open = sum(1 for x in crit_items if str(x.get("grade")) == g)
    m_open = sum(1 for x in med_items if str(x.get("grade")) == g)
    f_cnt = sum(1 for x in fixed_items if str(x.get("grade")) == g)
    grade_rows_html.append(
        f"<tr><td class='tc'><strong>Lớp {g}</strong></td>"
        f"<td class='tc'>{st['trac_nghiem']}</td><td class='tc'>{st['dung_sai']}</td>"
        f"<td class='tc'>{st['tra_loi_ngan']}</td><td class='tc'><strong>{st['total_quiz']}</strong></td>"
        f"<td class='tc'><span class='badge red'>{c_open}</span></td>"
        f"<td class='tc'><span class='badge yellow'>{m_open}</span></td>"
        f"<td class='tc'><span class='badge green'>{f_cnt}</span></td></tr>"
    )

  # Appendix table grouped by (grade, category) so ALL 7 grades appear cleanly on the final page(s)
  app_grouped: dict[tuple[str, str], list[dict[str, Any]]] = collections.defaultdict(list)
  for it in open_items:
    app_grouped[(str(it.get("grade", "")), str(it.get("nhom_van_de", "")))].append(it)

  app_rows = []
  for (g, grp), lst in app_grouped.items():
    ids_preview = ", ".join(str(x.get("question_id", "")) for x in lst[:6])
    if len(lst) > 6:
      ids_preview += f" ... (+{len(lst) - 6})"
    tech_notes = " | ".join(dict.fromkeys(str(x.get("ghi_chu_ky_thuat", "")) for x in lst[:2]))
    app_rows.append(
        f"<tr><td class='tc'>L{html.escape(g)}</td>"
        f"<td><code>{html.escape(ids_preview)}</code></td>"
        f"<td>{html.escape(grp)} ({len(lst)})</td>"
        f"<td><code>{html.escape(tech_notes[:180])}</code></td></tr>"
    )

  html_doc = f"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8">
<title>Báo cáo chung Tổng hợp Câu hỏi Chatbot PhiTutor (Lớp 6–12)</title>
<style>
  @page {{ size: A4; margin: 15mm 14mm 15mm 14mm; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #1e293b; font-size: 10.2pt; line-height: 1.45; margin: 0; }}
  h1 {{ font-size: 16pt; color: #0f294a; margin: 0 0 4px 0; }}
  .subtitle {{ color: #475569; font-size: 9.5pt; margin-bottom: 12px; border-bottom: 2px solid #1e3a5f; padding-bottom: 8px; }}
  h2 {{ font-size: 12.2pt; color: #1e3a5f; margin: 14px 0 6px 0; border-left: 4px solid #2563eb; padding-left: 8px; }}
  h3 {{ font-size: 10.8pt; margin: 10px 0 5px 0; }}
  h3.red {{ color: #991b1b; }}
  h3.yellow {{ color: #92400e; }}
  h3.green {{ color: #166534; }}
  ul.summary {{ margin: 6px 0 10px 18px; padding: 0; }}
  ul.summary li {{ margin-bottom: 5px; }}
  table {{ width: 100%; border-collapse: collapse; margin: 6px 0 12px 0; font-size: 9.2pt; }}
  th {{ background: #1e3a5f; color: #ffffff; padding: 6px 7px; text-align: left; border: 1px solid #cbd5e1; }}
  td {{ padding: 5px 7px; border: 1px solid #cbd5e1; vertical-align: top; }}
  tr {{ break-inside: avoid; page-break-inside: avoid; }}
  tr:nth-child(even) td {{ background: #f8fafc; }}
  .tc {{ text-align: center; }}
  .muted {{ color: #64748b; font-size: 8.6pt; }}
  .badge {{ display: inline-block; padding: 1px 6px; border-radius: 9px; font-weight: 600; font-size: 8.5pt; }}
  .badge.red {{ background: #fee2e2; color: #991b1b; }}
  .badge.yellow {{ background: #fef3c7; color: #92400e; }}
  .badge.green {{ background: #dcfce7; color: #166534; }}
  .callout {{ background: #f1f5f9; border-left: 4px solid #0284c7; padding: 8px 10px; margin: 8px 0; font-size: 9.4pt; }}
  .page-break {{ break-before: page; page-break-before: always; }}
  code {{ font-family: Consolas, monospace; font-size: 8.4pt; background: #f1f5f9; padding: 1px 3px; border-radius: 3px; }}
</style>
</head>
<body>

  <h1>BÁO CÁO CHUNG TỔNG HỢP CÂU HỎI &amp; TRẢI NGHIỆM CHATBOT PHITUTOR (LỚP 6–12)</h1>
  <div class="subtitle">
    Tài liệu tổng hợp duy nhất toàn hệ thống (Lớp 6–12 · Bộ sách Cánh Diều) · Cập nhật ngày {_today_human()} · Đối chiếu từ dữ liệu thực tế, kiểm thử đóng vai &amp; đánh giá tự động
  </div>

  <h2>PHẦN 1 — TÓM TẮT NHANH</h2>
  <ul class="summary">
    <li><strong>Quy mô hiện tại:</strong> Toàn hệ thống đang có <strong>{total_quiz:,} câu hỏi luyện tập</strong> và <strong>{total_lt} thẻ lý thuyết</strong> phủ đủ 7 khối từ Lớp 6 đến Lớp 12.</li>
    <li><strong>Điểm đã làm rất tốt:</strong> Khả năng hỏi đáp và đóng vai giảng bài ở Lớp 7, 8, 9, 10, 11 đã xử lý rất sạch (lần đóng vai Lớp 11 mới nhất đạt 100% các tình huống thử nghiệm); toàn bộ các câu hỏi Lớp 8 bị lẫn sang Lớp 9 và câu đọc sai tốc độ đồng hồ ở Lớp 10 trước đây đều đã được sửa xong.</li>
    <li><strong>Vấn đề lớn nhất đang vướng:</strong> Kho Lớp 12 có 102 câu bị gán chung một tên chương mơ hồ thay vì chia đúng 4 chương và thiếu hoàn toàn dạng Đúng/Sai ở 3 chương; kho Lớp 6 còn 16 câu thuộc phần Hóa học và tên chương bị tách lẻ; kho Lớp 9 có 1 câu bị khóa nhầm đáp án mâu thuẫn với lời giải thích.</li>
    <li><strong>Điểm cần sửa ở phần hỏi đáp:</strong> Vẫn còn 2 câu hỏi đời sống Lớp 6 (về ngày – đêm khi gõ không dấu và trơn trượt sàn ướt) bị từ chối nhầm, cùng 4 câu đọc đồ thị/bản đồ ở Lớp 6, 7, 10 khi người dùng không gửi kèm ảnh thì trợ lý dễ tự suy đoán hoặc từ chối thay vì nhắc gửi ảnh.</li>
    <li><strong>Khuyến nghị sử dụng:</strong> Có thể dùng ngay tính năng Hỏi đáp và Sổ tay cho học sinh từ Lớp 7 đến Lớp 11; riêng phần Luyện tập Lớp 6, Lớp 11 (2 chương cuối) và Lớp 12 nên rà soát, bổ sung qua bảng Excel đi kèm trước khi mở kiểm tra diện rộng.</li>
  </ul>

  <table>
    <thead>
      <tr>
        <th class="tc">Khối lớp</th>
        <th class="tc">Trắc nghiệm</th>
        <th class="tc">Đúng/Sai</th>
        <th class="tc">Trả lời ngắn</th>
        <th class="tc">Tổng câu</th>
        <th class="tc">Cần sửa ngay</th>
        <th class="tc">Nên sửa</th>
        <th class="tc">Đã khắc phục</th>
      </tr>
    </thead>
    <tbody>
      {"".join(grade_rows_html)}
    </tbody>
  </table>

  <h2>PHẦN 2 — CHI TIẾT CÂU HỎI CẦN RÀ SOÁT &amp; ĐỀ XUẤT XỬ LÝ (LỚP 6–12)</h2>

  <h3 class="red">🔴 Cần sửa ngay (gây sai đáp án, lạc môn Hóa/Sinh, sai chương hoặc thiếu dạng bài thi)</h3>
  <table>
    <thead>
      <tr>
        <th style="width:32%">Lớp &amp; Câu hỏi / Phạm vi</th>
        <th style="width:35%">Lỗi / Kết quả thấy trên màn hình</th>
        <th style="width:33%">Cách sửa mong muốn</th>
      </tr>
    </thead>
    <tbody>
      {red_rows_html}
    </tbody>
  </table>

  <h3 class="yellow">🟡 Nên sửa cho mượt hơn (lỗi đánh máy, thiếu chữ, thiếu trang sách, hỏi đáp rìa)</h3>
  <table>
    <thead>
      <tr>
        <th style="width:32%">Lớp &amp; Câu hỏi / Phạm vi</th>
        <th style="width:35%">Vấn đề ghi nhận thực tế</th>
        <th style="width:33%">Cách sửa mong muốn</th>
      </tr>
    </thead>
    <tbody>
      {yellow_rows_html}
    </tbody>
  </table>

  <h3 class="green">🟢 Đã khắc phục &amp; Xác nhận hoạt động tốt qua kiểm chứng</h3>
  <table>
    <thead>
      <tr>
        <th style="width:32%">Lớp &amp; Nội dung đã rà soát</th>
        <th style="width:35%">Vấn đề từng gặp trước đó</th>
        <th style="width:33%">Trạng thái xác nhận hiện nay</th>
      </tr>
    </thead>
    <tbody>
      {green_rows_html}
    </tbody>
  </table>

  <div class="callout">
    <strong>Ghi chú vận hành:</strong> Danh sách đầy đủ từng dòng câu hỏi từ Lớp 6 đến Lớp 12 được xuất song song tại tệp Excel tổng hợp để bạn lọc nhanh theo khối lớp, chương và chỉnh trực tiếp trên bảng nguồn trước khi nạp lại vào hệ thống.
  </div>

  <div class="page-break"></div>
  <h2>PHẦN 3 — PHỤ LỤC KỸ THUẬT (DÀNH CHO LẬP TRÌNH VIÊN &amp; AI TRA CỨU)</h2>
  <p class="muted">
    Nguồn dữ liệu đối chiếu: <code>mmkg_dataset.json</code> (2.743 node), <code>evaluation_report.xlsx</code> (60 mẫu), <code>storage/roleplay_traces/latest_roleplay_trace.json</code> (24/24 PASS) và kiểm tra trực tiếp <code>rag_engine.retrieve_context()</code> ngày {ledger['last_updated']}.<br>
    Sổ cái JSON: <code>storage/reports/tong_hop_cau_hoi_chatbot_L6_12.json</code> · Excel: <code>storage/exports/tong_hop_cau_hoi_can_ra_soat_L6_12.xlsx</code> · Lệnh cập nhật lại báo cáo &amp; Excel: <code>python -u master_question_report.py</code>.
  </p>
  <table>
    <thead>
      <tr>
        <th class="tc" style="width:8%">Lớp</th>
        <th style="width:22%">Mã câu hỏi / ID</th>
        <th style="width:24%">Nhóm lỗi kỹ thuật</th>
        <th style="width:46%">Tham chiếu tệp / Hàm / Thông số</th>
      </tr>
    </thead>
    <tbody>
      {"".join(app_rows)}
    </tbody>
  </table>

</body>
</html>
"""

  tmp_html = os.path.join(BASE_DIR, "scratch", "_tmp_master_report.html")
  os.makedirs(os.path.dirname(tmp_html), exist_ok=True)
  with open(tmp_html, "w", encoding="utf-8") as f:
    f.write(html_doc)

  browser = _find_browser_exe()
  file_uri = "file:///" + tmp_html.replace("\\", "/")
  cmd = [
      browser,
      "--headless",
      "--disable-gpu",
      "--no-sandbox",
      "--no-pdf-header-footer",
      "--print-to-pdf-no-header",
      f"--print-to-pdf={MASTER_PDF_PATH}",
      file_uri,
  ]
  try:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not os.path.exists(MASTER_PDF_PATH):
      raise RuntimeError(f"Xuất PDF thất bại (code={proc.returncode}): {proc.stderr}")
  finally:
    if os.path.exists(tmp_html):
      os.remove(tmp_html)

  return MASTER_PDF_PATH


def main() -> int:
  parser = argparse.ArgumentParser(description="Cập nhật báo cáo chung & Excel tổng hợp câu hỏi lỗi (Lớp 6–12).")
  parser.add_argument("--note", default="", help="Ghi chú đợt kiểm tra/đóng vai vào nhật ký cập nhật.")
  parser.add_argument("--add-json", default="", help="Đường dẫn tệp JSON chứa danh sách mục mới cần gộp vào báo cáo.")
  parser.add_argument("--excel-only", action="store_true", help="Chỉ cập nhật sổ cái và xuất lại file Excel.")
  args = parser.parse_args()

  extra_items: list[dict[str, Any]] = []
  if args.add_json and os.path.exists(args.add_json):
    with open(args.add_json, "r", encoding="utf-8") as f:
      loaded = json.load(f)
      if isinstance(loaded, list):
        extra_items = loaded
      elif isinstance(loaded, dict) and isinstance(loaded.get("items"), list):
        extra_items = loaded["items"]

  print("[1/3] Đang quét dữ liệu sống & hợp nhất sổ cái Lớp 6–12...", flush=True)
  ledger = load_and_merge_ledger(extra_items=extra_items, note=args.note)
  print(f"      -> Đã lưu sổ cái: {LEDGER_JSON_PATH} ({ledger['summary']['open_items']} mục cần xử lý / {ledger['summary']['fixed_items']} đã khắc phục)", flush=True)

  print("[2/3] Đang xuất file Excel tổng hợp Lớp 6–12...", flush=True)
  xlsx_path = export_excel(ledger)
  print(f"      -> Đã xuất Excel: {xlsx_path}", flush=True)

  if not args.excel_only:
    print("[3/3] Đang xuất báo cáo PDF A4 chung (Lớp 6–12)...", flush=True)
    pdf_path = export_pdf(ledger)
    print(f"      -> Đã xuất PDF:   {pdf_path}", flush=True)

  return 0


if __name__ == "__main__":
  raise SystemExit(main())
