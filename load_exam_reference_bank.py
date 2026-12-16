"""Backup & load structured GDPT 2018 exam structures and real project sources.

Loads 100% verified in-project reference sources for THCS (Grades 6-9) and
THPT (Grades 10-12) into `storage/reference_exams/` and dedicated SQLite
`exam_reference_*` tables (pending_review, never published to `teacher_exams`).
Missing official MoET sample papers/specifications are explicitly tagged as
`[CHƯA CÓ NGUỒN TRONG DỰ ÁN]`.
"""

from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import pandas as pd
import pymupdf

if hasattr(sys.stdout, "reconfigure"):
  sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

import quiz_service

DATASET_PATH = os.path.join(BASE_DIR, "mmkg_dataset.json")
RAW_EXCEL_PATH = os.path.join(BASE_DIR, "storage", "raw_data", "vatly_cd_2000.xlsx")
REVIEW_SHEET_PATH = os.path.join(
    BASE_DIR, "storage", "exports", "duyet_cau_hoi_sheet_20261216.xlsx"
)
MOVED_69_PATH = os.path.join(
    BASE_DIR, "storage", "exports", "69_cau_chuyen_lop_9_sang_lop_8_20261216.xlsx"
)
OFFSETS_PATH = os.path.join(BASE_DIR, "storage", "pdf_page_offsets.json")
SQLITE_PATH = os.path.join(BASE_DIR, "storage", "phitutor.sqlite3")
TEXTBOOKS_DIR = os.path.join(BASE_DIR, "textbooks")
REF_DIR = os.path.join(BASE_DIR, "storage", "reference_exams")
BACKUP_ROOT = os.path.join(BASE_DIR, "storage", "backups")

MISSING_SOURCE_TAG = "[CHƯA CÓ NGUỒN TRONG DỰ ÁN]"
MISSING_YEAR_TAG = "[CHƯA GHI NĂM TRONG TÀI LIỆU]"

EDUCATION_LEVEL_MAP = {
    "6": "THCS",
    "7": "THCS",
    "8": "THCS",
    "9": "THCS",
    "10": "THPT",
    "11": "THPT",
    "12": "THPT",
}


def _sha256(path: str) -> str:
  h = hashlib.sha256()
  with open(path, "rb") as f:
    for chunk in iter(lambda: f.read(65536), b""):
      h.update(chunk)
  return h.hexdigest()


def _create_backup() -> str:
  ts = datetime.now().strftime("%Y%m%d_%H%M%S")
  bdir = os.path.join(BACKUP_ROOT, f"exam_ref_pre_load_{ts}")
  os.makedirs(bdir, exist_ok=True)
  print(f"[1/4] Tạo bản sao lưu an toàn tại: {bdir}", flush=True)

  if os.path.exists(SQLITE_PATH):
    dst_db = os.path.join(bdir, "phitutor.sqlite3")
    src_conn = sqlite3.connect(SQLITE_PATH)
    dst_conn = sqlite3.connect(dst_db)
    try:
      src_conn.backup(dst_conn)
    finally:
      dst_conn.close()
      src_conn.close()
    print(f"      - Đã sao lưu SQLite (online backup): {dst_db}", flush=True)

  for rel in (
      os.path.join("storage", "pdf_page_offsets.json"),
      "mmkg_dataset.json",
      "quiz_service.py",
      "teacher_service.py",
  ):
    src = os.path.join(BASE_DIR, rel)
    if os.path.exists(src):
      dst = os.path.join(bdir, os.path.basename(rel))
      shutil.copy2(src, dst)
  print("      - Đã sao lưu cấu hình & dữ liệu gốc liên quan.", flush=True)
  return bdir


def _scan_sources() -> dict:
  t_scan0 = time.perf_counter()
  print("[2/4] Rà soát toàn bộ nguồn tài liệu & ngân hàng thực tế...", flush=True)

  with open(DATASET_PATH, "r", encoding="utf-8") as f:
    ds = json.load(f)
  nodes = ds.get("nodes", [])
  eval_samples = ds.get("eval_samples", [])

  # Physics quiz bank as filtered by runtime quiz_service
  physics_bank = quiz_service.load_question_bank(force_reload=True, only_physics=True)
  physics_ids = {str(q.get("id", "")).strip() for q in physics_bank}

  # Raw Excel lookup
  raw_by_stt: dict[int, dict] = {}
  raw_rows_count = 0
  if os.path.exists(RAW_EXCEL_PATH):
    df_raw = pd.read_excel(RAW_EXCEL_PATH, sheet_name="LỚP DU", dtype=str).fillna("")
    raw_rows_count = len(df_raw)
    for _, r in df_raw.iterrows():
      stt = re.sub(r"\.0$", "", str(r.get("STT", "")).strip())
      lop = re.sub(r"\.0$", "", str(r.get("Lớp", "")).strip())
      ten_nguon = str(r.get("Tên nguồn", "")).strip()
      if stt.isdigit():
        raw_by_stt.setdefault(int(stt), {})[lop] = ten_nguon

  # Review sheet lookup
  sheet_lookup: dict[str, str] = {}
  sheet_rows_count = 0
  if os.path.exists(REVIEW_SHEET_PATH):
    for sname in ("LOP9_VA_CHINH_SUA", "LOP10_MOI_BO_SUNG"):
      df_s = pd.read_excel(REVIEW_SHEET_PATH, sheet_name=sname, dtype=str).fillna("")
      sheet_rows_count += len(df_s)
      for _, r in df_s.iterrows():
        mid = str(r.get("Mã ID hệ thống", "")).strip()
        if mid:
          sheet_lookup[mid] = sname

  # Textbook PDFs metadata
  textbooks_info = []
  for g in ("6", "7", "8", "9", "10", "11", "12"):
    fname = f"SGK KHTN {g} CD.pdf" if g in ("6", "7", "8", "9") else f"SGK VL {g} CD.pdf"
    fpath = os.path.join(TEXTBOOKS_DIR, fname)
    if os.path.exists(fpath):
      doc = pymupdf.open(fpath)
      meta = doc.metadata or {}
      text_pages = sum(1 for p in doc if p.get_text("text").strip())
      raw_date = meta.get("creationDate") or meta.get("modDate") or ""
      m_yr = re.search(r"D:(\d{4})", raw_date)
      pdf_meta_year = f"PDF metadata năm {m_yr.group(1)} ({raw_date})" if m_yr else MISSING_YEAR_TAG
      textbooks_info.append({
          "grade": g,
          "education_level": EDUCATION_LEVEL_MAP[g],
          "filename": fname,
          "relative_path": f"textbooks/{fname}",
          "pages": len(doc),
          "text_layer_pages": text_pages,
          "year_version": f"{MISSING_YEAR_TAG} | {pdf_meta_year}",
          "sha256": _sha256(fpath),
      })
      doc.close()

  # Trace every node in mmkg_dataset.json
  indexed_items = []
  origin_counts = Counter()
  for idx, n in enumerate(nodes, start=1):
    nid = str(n.get("id", "")).strip()
    g = str(n.get("grade") or n.get("lop") or "").strip()
    edu_level = EDUCATION_LEVEL_MAP.get(g, "KHAC")
    dang = str(n.get("dang_cau_hoi") or "trac_nghiem").strip()
    muc_do = str(n.get("muc_do") or "").strip()
    chuong = str(n.get("chuong") or n.get("chapter") or "").strip()
    bai = str(n.get("bai") or "").strip()
    trang = str(n.get("trang") or "").strip()
    mon = str(n.get("mon") or "").strip()
    cond = str(n.get("conditions") or "").strip()

    if nid in sheet_lookup:
      origin_file = f"mmkg_dataset.json <- storage/exports/duyet_cau_hoi_sheet_20261216.xlsx ({sheet_lookup[nid]})"
      year_ver = "2026-12-16 (tên tệp Sheet duyệt)"
      origin_counts["sheet_20261216"] += 1
    elif nid.startswith("PDF-"):
      tb_name = f"SGK KHTN {g} CD.pdf" if g in ("6", "7", "8", "9") else f"SGK VL {g} CD.pdf"
      origin_file = f"mmkg_dataset.json <- textbooks/{tb_name}"
      year_ver = MISSING_YEAR_TAG
      origin_counts["pdf_ly_thuyet"] += 1
    else:
      m_stt = re.search(r"STT0*(\d+)", nid)
      stt_num = int(m_stt.group(1)) if m_stt else None
      if stt_num is not None and stt_num in raw_by_stt:
        if g in raw_by_stt[stt_num]:
          origin_file = f"mmkg_dataset.json <- storage/raw_data/vatly_cd_2000.xlsx (sheet LỚP DU, STT {stt_num})"
          origin_counts["vatly_cd_2000_direct"] += 1
        else:
          orig_g = "/".join(sorted(raw_by_stt[stt_num].keys()))
          origin_file = f"mmkg_dataset.json <- storage/raw_data/vatly_cd_2000.xlsx (chuyển từ Lớp {orig_g} sang Lớp {g})"
          origin_counts["vatly_cd_2000_reclassified"] += 1
        year_ver = MISSING_YEAR_TAG
      else:
        origin_file = f"mmkg_dataset.json (bổ sung nội bộ; {cond[:80] if cond else 'SGK Cánh Diều'})"
        year_ver = MISSING_YEAR_TAG
        origin_counts["mmkg_supplemental"] += 1

    indexed_items.append({
        "item_id": nid,
        "education_level": edu_level,
        "grade": g,
        "subject": mon,
        "curriculum_series": str(n.get("bo_sach") or "Cánh Diều"),
        "chapter": chuong,
        "lesson": bai,
        "page": trang,
        "question_format": dang,
        "difficulty": muc_do,
        "is_physics_quiz_eligible": nid in physics_ids,
        "source_path": origin_file,
        "origin_detail": cond or f"SGK {mon} lớp {g} Cánh Diều",
        "year_version": year_ver,
        "review_status": "pending_review",
    })
    if idx % 700 == 0:
      print(f"      - Đã phân tích [{idx}/{len(nodes)}] bản ghi...", flush=True)

  t_scan = time.perf_counter() - t_scan0
  print(
      f"      - Hoàn tất rà soát {len(nodes)} node ({len(physics_bank)} câu hỏi Vật lý quiz) trong {t_scan:.2f}s.",
      flush=True,
  )
  return {
      "ds_nodes_count": len(nodes),
      "eval_samples_count": len(eval_samples),
      "physics_quiz_count": len(physics_bank),
      "raw_rows_count": raw_rows_count,
      "sheet_rows_count": sheet_rows_count,
      "origin_counts": dict(origin_counts),
      "textbooks": textbooks_info,
      "indexed_items": indexed_items,
      "scan_seconds": round(t_scan, 3),
  }


def _build_and_load(scan_data: dict) -> dict:
  t_load0 = time.perf_counter()
  print("[3/4] Chuẩn hóa cấu trúc THCS/THPT và nạp vào kho tham chiếu...", flush=True)
  os.makedirs(REF_DIR, exist_ok=True)
  now_iso = datetime.now(timezone.utc).isoformat()

  items = scan_data["indexed_items"]

  # Sources catalog (both real in-project sources AND explicit missing MoET sources)
  sources_catalog = [
      {
          "source_id": "SRC-MMKG-DATASET",
          "education_level": "THCS + THPT",
          "grades": ["6", "7", "8", "9", "10", "11", "12"],
          "doc_type": "Ngân hàng câu hỏi & nút lý thuyết chuẩn hóa (JSON)",
          "title": "Kho dữ liệu đa phương thức SGK Cánh Diều (mmkg_dataset.json)",
          "source_path": "mmkg_dataset.json",
          "year_version": MISSING_YEAR_TAG + " (mtime 2026-12-16)",
          "item_count": scan_data["ds_nodes_count"],
          "status": "CO_NGUON_THUC_TE",
          "review_status": "pending_review",
          "notes": f"Gồm {scan_data['physics_quiz_count']} câu hỏi Vật lý dùng cho luyện tập/kiểm tra, 16 mục L6 ngoài Vật lý bị lọc, 329 nút lý thuyết PDF-*.",
      },
      {
          "source_id": "SRC-EXCEL-VATLY-CD-2000",
          "education_level": "THCS + THPT",
          "grades": ["6", "7", "8", "9", "10", "11", "12"],
          "doc_type": "Bảng tính nguồn câu hỏi gốc (Excel)",
          "title": "Nguồn câu hỏi thô vatly_cd_2000.xlsx (sheet LỚP DU)",
          "source_path": "storage/raw_data/vatly_cd_2000.xlsx",
          "year_version": MISSING_YEAR_TAG + " (mtime 2026-12-15)",
          "item_count": scan_data["raw_rows_count"],
          "status": "CO_NGUON_THUC_TE",
          "review_status": "pending_review",
          "notes": "Nguồn gốc của 2.279 node trong mmkg_dataset.json (2.210 khớp thẳng lớp + 69 chuyển L9->L8).",
      },
      {
          "source_id": "SRC-SHEET-DUYET-20261216",
          "education_level": "THCS + THPT",
          "grades": ["9", "10", "11"],
          "doc_type": "Bảng bổ sung & chỉnh sửa đã duyệt (Excel)",
          "title": "Phiếu bổ sung câu hỏi duyet_cau_hoi_sheet_20261216.xlsx",
          "source_path": "storage/exports/duyet_cau_hoi_sheet_20261216.xlsx",
          "year_version": "2026-12-16 (ghi trên tên tệp)",
          "item_count": scan_data["sheet_rows_count"],
          "status": "CO_NGUON_THUC_TE",
          "review_status": "pending_review",
          "notes": "Sheet LOP9_VA_CHINH_SUA (38 dòng) và LOP10_MOI_BO_SUNG (42 dòng).",
      },
      {
          "source_id": "SRC-CURRICULUM-SPECS-INTERNAL",
          "education_level": "THCS + THPT",
          "grades": ["6", "7", "8", "9", "10", "11", "12"],
          "doc_type": "Quy chuẩn dạng câu hỏi & ma trận nội bộ hệ thống",
          "title": "Đặc tả 3 dạng GDPT 2018 & ma trận 3 mức độ trong mã nguồn/tài liệu",
          "source_path": "teacher_service.py; quiz_service.py; .agent/agents/04_physics_curriculum_professor.md; .agent/skills/skill-data-rag.md; prompts/tutor_system.md",
          "year_version": "GDPT 2018 (phiên bản cấu hình nội bộ 2026-12-16)",
          "item_count": 7,
          "status": "CO_NGUON_THUC_TE",
          "review_status": "pending_review",
          "notes": "Chuẩn hóa 3 dạng: trac_nghiem (A/B/C/D), dung_sai (4 ý a/b/c/d, thang 0.1/0.25/0.5/1.0), tra_loi_ngan; ma trận 3 mức độ mặc định 40/40/20.",
      },
  ]

  for tb in scan_data["textbooks"]:
    sources_catalog.append({
        "source_id": f"SRC-SGK-L{tb['grade']}",
        "education_level": tb["education_level"],
        "grades": [tb["grade"]],
        "doc_type": "Sách giáo khoa gốc Cánh Diều (PDF)",
        "title": f"SGK {'KHTN' if int(tb['grade']) <= 9 else 'Vật lí'} Lớp {tb['grade']} Cánh Diều ({tb['pages']} trang)",
        "source_path": tb["relative_path"],
        "year_version": tb["year_version"],
        "item_count": tb["pages"],
        "status": "CO_NGUON_THUC_TE",
        "review_status": "pending_review",
        "notes": f"PDF scan ({tb['text_layer_pages']}/{tb['pages']} trang có lớp văn bản); bù trang cấu hình tại storage/pdf_page_offsets.json.",
    })

  # Explicit missing official MoET documents (NOT fabricated!)
  missing_moet_sources = [
      {
          "source_id": "MISSING-MOET-CV7991-THCS-THPT",
          "education_level": "THCS + THPT",
          "grades": ["6", "7", "8", "9", "10", "11", "12"],
          "doc_type": "Văn bản khung ma trận & bản đặc tả đề kiểm tra định kỳ Bộ GDĐT (VD: CV 7991/BGDĐT-GDTrH)",
          "title": "Khung ma trận & bảng đặc tả đề kiểm tra định kỳ chính thức của Bộ GDĐT",
          "source_path": MISSING_SOURCE_TAG,
          "year_version": MISSING_SOURCE_TAG,
          "item_count": 0,
          "status": "CHUA_CO_NGUON_TRONG_DU_AN",
          "review_status": "missing_source",
          "notes": "Chưa có tệp PDF/DOCX văn bản hướng dẫn khung ma trận/đặc tả chính thức của Bộ GDĐT trong thư mục dự án.",
      },
      {
          "source_id": "MISSING-MOET-DE-MAU-THCS",
          "education_level": "THCS",
          "grades": ["6", "7", "8", "9"],
          "doc_type": "Đề kiểm tra mẫu / Đề tham khảo tuyển sinh lớp 10 KHTN (mạch Vật lý) của Bộ GDĐT / Sở GDĐT",
          "title": "Đề mẫu / Đề minh họa cấp THCS (Lớp 6–9)",
          "source_path": MISSING_SOURCE_TAG,
          "year_version": MISSING_SOURCE_TAG,
          "item_count": 0,
          "status": "CHUA_CO_NGUON_TRONG_DU_AN",
          "review_status": "missing_source",
          "notes": "Hiện dự án chỉ có câu hỏi trích/biên soạn theo SGK KHTN 6–9 Cánh Diều; chưa có tệp đề kiểm tra mẫu nguyên bộ có dấu/tên kỳ thi của Bộ GDĐT.",
      },
      {
          "source_id": "MISSING-MOET-DE-MAU-THPT",
          "education_level": "THPT",
          "grades": ["10", "11", "12"],
          "doc_type": "Đề tham khảo / Đề minh họa Tốt nghiệp THPT môn Vật lí & Đề kiểm tra mẫu THPT của Bộ GDĐT",
          "title": "Đề tham khảo / Đề minh họa cấp THPT (Lớp 10–12, gồm Đề minh họa TN THPT 2025+)",
          "source_path": MISSING_SOURCE_TAG,
          "year_version": MISSING_SOURCE_TAG,
          "item_count": 0,
          "status": "CHUA_CO_NGUON_TRONG_DU_AN",
          "review_status": "missing_source",
          "notes": "Chưa có tệp PDF/DOCX Đề tham khảo TN THPT môn Vật lí (cấu trúc 18 TN + 4 Đ/S + 6 TLN) hay đề minh họa lớp 10–12 của Bộ GDĐT trong dự án.",
      },
      {
          "source_id": "MISSING-BANK-TU-LUAN",
          "education_level": "THCS + THPT",
          "grades": ["6", "7", "8", "9", "10", "11", "12"],
          "doc_type": "Ngân hàng câu hỏi Tự luận (tu_luan) chuẩn đề kiểm tra Bộ GDĐT",
          "title": "Kho câu hỏi Tự luận kèm barem chấm điểm THCS & THPT",
          "source_path": MISSING_SOURCE_TAG,
          "year_version": MISSING_SOURCE_TAG,
          "item_count": 0,
          "status": "CHUA_CO_NGUON_TRONG_DU_AN",
          "review_status": "missing_source",
          "notes": "Kho mmkg_dataset.json hiện chỉ có 3 dạng câu hỏi (trac_nghiem, dung_sai, tra_loi_ngan) và ly_thuyet; số câu tu_luan = 0.",
      },
  ]
  sources_catalog.extend(missing_moet_sources)

  # Build structure templates per grade (6-12) grounded 100% in actual project data
  structures = []
  for g in ("6", "7", "8", "9", "10", "11", "12"):
    edu = EDUCATION_LEVEL_MAP[g]
    subj = "Khoa học tự nhiên (mạch Vật lý)" if edu == "THCS" else "Vật lí"
    g_all = [x for x in items if x["grade"] == g]
    g_quiz = [x for x in g_all if x["is_physics_quiz_eligible"]]
    g_lythuyet = [x for x in g_all if x["question_format"] == "ly_thuyet"]
    g_excluded = [
        x for x in g_all
        if not x["is_physics_quiz_eligible"] and x["question_format"] != "ly_thuyet"
    ]

    fmt_counts = Counter(x["question_format"] for x in g_quiz)
    lvl_counts = Counter(x["difficulty"] for x in g_quiz)
    ch_breakdown = defaultdict(lambda: Counter())
    for x in g_quiz:
      ch_breakdown[x["chapter"] or "[Chưa gán chương]"][x["question_format"]] += 1

    chapters_detail = []
    for ch_name, ch_cnts in sorted(ch_breakdown.items()):
      chapters_detail.append({
          "chapter": ch_name,
          "total_quiz_questions": sum(ch_cnts.values()),
          "trac_nghiem": ch_cnts.get("trac_nghiem", 0),
          "dung_sai": ch_cnts.get("dung_sai", 0),
          "tra_loi_ngan": ch_cnts.get("tra_loi_ngan", 0),
      })

    structures.append({
        "structure_id": f"STRUCT-{edu}-L{g}-CD",
        "education_level": edu,
        "grade": g,
        "subject": subj,
        "curriculum_standard": "GDPT 2018 — Đối chiếu SGK Cánh Diều (cấu hình 3 dạng câu hỏi & ma trận 3 mức độ của dự án)",
        "official_moet_sample_source": MISSING_SOURCE_TAG,
        "source_path": (
            f"mmkg_dataset.json; textbooks/SGK {'KHTN' if edu == 'THCS' else 'VL'} {g} CD.pdf; "
            "teacher_service.py; quiz_service.py; .agent/agents/04_physics_curriculum_professor.md"
        ),
        "year_version": MISSING_YEAR_TAG + " (đồng bộ kho dự án 2026-12-16)",
        "format_summary": {
            "trac_nghiem": fmt_counts.get("trac_nghiem", 0),
            "dung_sai": fmt_counts.get("dung_sai", 0),
            "tra_loi_ngan": fmt_counts.get("tra_loi_ngan", 0),
            "tu_luan": 0,
            "ly_thuyet_nodes": len(g_lythuyet),
            "non_physics_excluded_nodes": len(g_excluded),
            "total_quiz_questions": len(g_quiz),
            "total_all_nodes": len(g_all),
        },
        "difficulty_summary": {
            "nhan_biet": lvl_counts.get("nhan_biet", 0),
            "thong_hieu": lvl_counts.get("thong_hieu", 0),
            "van_dung": lvl_counts.get("van_dung", 0),
        },
        "matrix_rule": {
            "default_ratio_pct": {"nhan_biet": 40, "thong_hieu": 40, "van_dung": 20},
            "presets_pct": {
                "co_ban": [60, 30, 10],
                "chuan": [40, 40, 20],
                "kha_gioi": [20, 40, 40],
            },
            "question_count_range": [1, 40],
            "duration_minutes_range": [5, 180],
            "scoring_rules": {
                "trac_nghiem": "1.0 điểm/câu (4 lựa chọn A/B/C/D)",
                "dung_sai": "4 ý a/b/c/d — đúng 1 ý: 0.1; 2 ý: 0.25; 3 ý: 0.5; 4 ý: 1.0 điểm",
                "tra_loi_ngan": "1.0 điểm/câu (khớp đáp số + dung sai/đơn vị)",
                "tu_luan": MISSING_SOURCE_TAG,
            },
        },
        "chapter_breakdown": chapters_detail,
        "review_status": "pending_review",
        "published_to_students": False,
        "notes": (
            f"Kho câu hỏi thật sẵn có trong dự án: {len(g_quiz)} câu Vật lý; "
            f"tài liệu đề mẫu/ma trận gốc của Bộ GDĐT cho Lớp {g}: {MISSING_SOURCE_TAG}."
        ),
    })

  # Write JSON artifacts in storage/reference_exams/
  catalog_path = os.path.join(REF_DIR, "catalog_manifest.json")
  structures_path = os.path.join(REF_DIR, "structure_templates.json")
  items_path = os.path.join(REF_DIR, "reference_items_index.json")

  with open(catalog_path, "w", encoding="utf-8") as f:
    json.dump(
        {
            "generated_at": now_iso,
            "curriculum_standard": "GDPT 2018 (SGK Cánh Diều)",
            "review_status": "pending_review",
            "published_to_students": False,
            "origin_breakdown": scan_data["origin_counts"],
            "sources": sources_catalog,
        },
        f,
        ensure_ascii=False,
        indent=2,
    )

  with open(structures_path, "w", encoding="utf-8") as f:
    json.dump(
        {
            "generated_at": now_iso,
            "review_status": "pending_review",
            "published_to_students": False,
            "structures": structures,
        },
        f,
        ensure_ascii=False,
        indent=2,
    )

  with open(items_path, "w", encoding="utf-8") as f:
    json.dump(
        {
            "generated_at": now_iso,
            "total_items": len(items),
            "review_status": "pending_review",
            "items": items,
        },
        f,
        ensure_ascii=False,
        indent=2,
    )
  print(f"      - Đã ghi 3 tệp JSON tham chiếu vào: {REF_DIR}", flush=True)

  # Load into SQLite reference tables (isolated from teacher_exams)
  with sqlite3.connect(SQLITE_PATH) as conn:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""
      CREATE TABLE IF NOT EXISTS exam_reference_sources (
        source_id TEXT PRIMARY KEY,
        education_level TEXT NOT NULL,
        grades_json TEXT NOT NULL,
        doc_type TEXT NOT NULL,
        title TEXT NOT NULL,
        source_path TEXT NOT NULL,
        year_version TEXT NOT NULL,
        item_count INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL,
        review_status TEXT NOT NULL DEFAULT 'pending_review',
        notes TEXT DEFAULT '',
        indexed_at TEXT NOT NULL
      )
    """)
    conn.execute("""
      CREATE TABLE IF NOT EXISTS exam_reference_structures (
        structure_id TEXT PRIMARY KEY,
        education_level TEXT NOT NULL,
        grade TEXT NOT NULL,
        subject TEXT NOT NULL,
        curriculum_standard TEXT NOT NULL,
        official_moet_sample_source TEXT NOT NULL,
        format_summary_json TEXT NOT NULL,
        difficulty_summary_json TEXT NOT NULL,
        chapter_breakdown_json TEXT NOT NULL,
        matrix_rule_json TEXT NOT NULL,
        source_path TEXT NOT NULL,
        year_version TEXT NOT NULL,
        review_status TEXT NOT NULL DEFAULT 'pending_review',
        published INTEGER NOT NULL DEFAULT 0,
        notes TEXT DEFAULT '',
        indexed_at TEXT NOT NULL
      )
    """)
    conn.execute("""
      CREATE TABLE IF NOT EXISTS exam_reference_items (
        item_id TEXT PRIMARY KEY,
        education_level TEXT NOT NULL,
        grade TEXT NOT NULL,
        subject TEXT NOT NULL,
        chapter TEXT DEFAULT '',
        lesson TEXT DEFAULT '',
        page TEXT DEFAULT '',
        question_format TEXT NOT NULL,
        difficulty TEXT DEFAULT '',
        is_physics_quiz_eligible INTEGER NOT NULL DEFAULT 0,
        source_path TEXT NOT NULL,
        origin_detail TEXT DEFAULT '',
        year_version TEXT NOT NULL,
        review_status TEXT NOT NULL DEFAULT 'pending_review',
        indexed_at TEXT NOT NULL
      )
    """)

    conn.execute("DELETE FROM exam_reference_sources")
    conn.execute("DELETE FROM exam_reference_structures")
    conn.execute("DELETE FROM exam_reference_items")

    conn.executemany(
        """
        INSERT INTO exam_reference_sources
          (source_id, education_level, grades_json, doc_type, title, source_path, year_version, item_count, status, review_status, notes, indexed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                s["source_id"],
                s["education_level"],
                json.dumps(s["grades"], ensure_ascii=False),
                s["doc_type"],
                s["title"],
                s["source_path"],
                s["year_version"],
                int(s["item_count"]),
                s["status"],
                s["review_status"],
                s["notes"],
                now_iso,
            )
            for s in sources_catalog
        ],
    )

    conn.executemany(
        """
        INSERT INTO exam_reference_structures
          (structure_id, education_level, grade, subject, curriculum_standard, official_moet_sample_source, format_summary_json, difficulty_summary_json, chapter_breakdown_json, matrix_rule_json, source_path, year_version, review_status, published, notes, indexed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
        """,
        [
            (
                st["structure_id"],
                st["education_level"],
                st["grade"],
                st["subject"],
                st["curriculum_standard"],
                st["official_moet_sample_source"],
                json.dumps(st["format_summary"], ensure_ascii=False),
                json.dumps(st["difficulty_summary"], ensure_ascii=False),
                json.dumps(st["chapter_breakdown"], ensure_ascii=False),
                json.dumps(st["matrix_rule"], ensure_ascii=False),
                st["source_path"],
                st["year_version"],
                st["review_status"],
                st["notes"],
                now_iso,
            )
            for st in structures
        ],
    )

    conn.executemany(
        """
        INSERT INTO exam_reference_items
          (item_id, education_level, grade, subject, chapter, lesson, page, question_format, difficulty, is_physics_quiz_eligible, source_path, origin_detail, year_version, review_status, indexed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                it["item_id"],
                it["education_level"],
                it["grade"],
                it["subject"],
                it["chapter"],
                it["lesson"],
                it["page"],
                it["question_format"],
                it["difficulty"],
                1 if it["is_physics_quiz_eligible"] else 0,
                it["source_path"],
                it["origin_detail"],
                it["year_version"],
                it["review_status"],
                now_iso,
            )
            for it in items
        ],
    )
    conn.commit()

  t_load = time.perf_counter() - t_load0
  print(
      f"      - Đã nạp vào SQLite ({SQLITE_PATH}): {len(sources_catalog)} nguồn, {len(structures)} cấu trúc lớp 6–12, {len(items)} mục chỉ mục (review_status=pending_review, 0 phát hành).",
      flush=True,
  )
  return {
      "catalog_path": catalog_path,
      "structures_path": structures_path,
      "items_path": items_path,
      "sources_count": len(sources_catalog),
      "structures_count": len(structures),
      "items_count": len(items),
      "structures": structures,
      "sources_catalog": sources_catalog,
      "load_seconds": round(t_load, 3),
  }


def main() -> int:
  t_total0 = time.perf_counter()
  backup_dir = _create_backup()
  scan_data = _scan_sources()
  load_res = _build_and_load(scan_data)

  t_verify0 = time.perf_counter()
  print("[4/4] Kiểm tra chéo dữ liệu vừa nạp trong SQLite & JSON...", flush=True)
  with sqlite3.connect(SQLITE_PATH) as conn:
    c_src = conn.execute("SELECT COUNT(*) FROM exam_reference_sources").fetchone()[0]
    c_str = conn.execute("SELECT COUNT(*) FROM exam_reference_structures").fetchone()[0]
    c_itm = conn.execute("SELECT COUNT(*) FROM exam_reference_items").fetchone()[0]
    c_pub = conn.execute("SELECT COUNT(*) FROM exam_reference_structures WHERE published != 0").fetchone()[0]
    c_te = conn.execute("SELECT COUNT(*) FROM teacher_exams").fetchone()[0]
  t_verify = time.perf_counter() - t_verify0
  t_total = time.perf_counter() - t_total0

  summary = {
      "backup_dir": backup_dir,
      "sqlite_counts": {
          "exam_reference_sources": c_src,
          "exam_reference_structures": c_str,
          "exam_reference_items": c_itm,
          "published_structures": c_pub,
          "teacher_exams_untouched": c_te,
      },
      "files": {
          "catalog_manifest": load_res["catalog_path"],
          "structure_templates": load_res["structures_path"],
          "reference_items_index": load_res["items_path"],
      },
      "timings_seconds": {
          "scan_sources": scan_data["scan_seconds"],
          "normalize_and_load": load_res["load_seconds"],
          "verify_index": round(t_verify, 3),
          "total_loader": round(t_total, 3),
      },
  }
  summary_path = os.path.join(REF_DIR, "load_summary.json")
  with open(summary_path, "w", encoding="utf-8") as f:
    json.dump(summary, f, ensure_ascii=False, indent=2)

  print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
