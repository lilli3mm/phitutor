from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
import io
import json
import os
import re
import threading
import unicodedata
from urllib.parse import parse_qs, urlparse
import xml.etree.ElementTree as ET
import zipfile
import pandas as pd
import requests

import quiz_service
from rag_engine import (
    BASE_DIR,
    GEMINI_COLLECTION_NAME,
    IMAGES_DIR,
    LEGACY_COLLECTION_NAME,
    _chroma_client,
    _norm_text,
    ensure_gemini_collection,
)

DATASET_PATH = os.path.join(BASE_DIR, "mmkg_dataset.json")
EXPORTS_DIR = os.path.join(BASE_DIR, "storage", "exports")
USER_EXPORT_XLSX_PATH = os.path.join(EXPORTS_DIR, "user_data_export.xlsx")


def _clean_nfc(val) -> str:
  s = unicodedata.normalize("NFC", str(val if val is not None else ""))
  return re.sub(r"[ \t]+", " ", s).strip()


def _normalize_col_key(col_name: str) -> str:
  return re.sub(r"[^a-z0-9]+", "_", _norm_text(col_name)).strip("_")


def normalize_google_sheet_url(url: str) -> str:
  raw = (url or "").strip()
  if not raw:
    return ""
  m = re.search(r"https?://docs\.google\.com/spreadsheets/d/([a-zA-Z0-9_\-]+)", raw)
  if not m:
    return raw
  sheet_id = m.group(1)
  parsed = urlparse(raw)
  qs = parse_qs(parsed.query)
  gid = ""
  if "gid" in qs and qs["gid"]:
    gid = qs["gid"][0]
  elif parsed.fragment and "gid=" in parsed.fragment:
    fm = re.search(r"gid=(\d+)", parsed.fragment)
    if fm:
      gid = fm.group(1)
  if "export" in parsed.path and qs.get("format", [""])[0].lower() == "csv":
    return raw
  out = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv"
  if gid:
    out += f"&gid={gid}"
  return out


def _col_letters_to_idx(ref: str) -> int:
  letters = re.match(r"([A-Z]+)", ref.upper())
  if not letters:
    return 0
  idx = 0
  for ch in letters.group(1):
    idx = idx * 26 + (ord(ch) - ord("A") + 1)
  return idx - 1


def _local_tag(el) -> str:
  return el.tag.split("}", 1)[-1] if "}" in el.tag else el.tag


def _read_xlsx_pure_python(file_bytes: bytes) -> list[dict]:
  """Lightweight pure-Python .xlsx reader (avoids hard dependency on openpyxl)."""
  with zipfile.ZipFile(io.BytesIO(file_bytes), "r") as zf:
    shared_strings = []
    if "xl/sharedStrings.xml" in zf.namelist():
      ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
      for si in ss_root:
        if _local_tag(si) == "si":
          parts = [t.text or "" for t in si.iter() if _local_tag(t) == "t"]
          shared_strings.append("".join(parts))

    sheet_name = "xl/worksheets/sheet1.xml"
    if sheet_name not in zf.namelist():
      sheets = sorted(
          n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
      )
      if not sheets:
        return []
      sheet_name = sheets[0]

    ws_root = ET.fromstring(zf.read(sheet_name))
    grid_rows = []
    for row_el in (el for el in ws_root.iter() if _local_tag(el) == "row"):
      cells = {}
      for c_el in (el for el in row_el if _local_tag(el) == "c"):
        ref = c_el.attrib.get("r", "")
        c_idx = _col_letters_to_idx(ref) if ref else len(cells)
        c_type = c_el.attrib.get("t", "")
        val = ""
        v_el = next((el for el in c_el if _local_tag(el) == "v"), None)
        if c_type == "s":
          if v_el is not None and v_el.text and v_el.text.isdigit():
            s_i = int(v_el.text)
            val = shared_strings[s_i] if s_i < len(shared_strings) else ""
        elif c_type == "inlineStr":
          val = "".join(t.text or "" for t in c_el.iter() if _local_tag(t) == "t")
        else:
          val = v_el.text if v_el is not None and v_el.text is not None else ""
        cells[c_idx] = val
      if cells:
        max_col = max(cells.keys())
        grid_rows.append([cells.get(i, "") for i in range(max_col + 1)])

    if len(grid_rows) < 2:
      return []
    headers = [_clean_nfc(h) for h in grid_rows[0]]
    out = []
    for r in grid_rows[1:]:
      if not any(str(x).strip() for x in r):
        continue
      row_dict = {}
      for i, h in enumerate(headers):
        if h:
          row_dict[h] = r[i] if i < len(r) else ""
      out.append(row_dict)
    return out


def _read_tabular_rows(
    sheet_url: str = "", file_bytes: bytes | None = None, filename: str = ""
) -> tuple[list[dict], str]:
  if sheet_url:
    csv_url = normalize_google_sheet_url(sheet_url)
    resp = requests.get(csv_url, timeout=20)
    resp.raise_for_status()
    raw_bytes = resp.content
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    return list(reader), csv_url

  if file_bytes is None:
    raise ValueError("Chưa cung cấp URL Google Sheets hoặc tệp Excel/CSV.")

  lower = (filename or "").lower()
  if lower.endswith(".csv"):
    for enc in ("utf-8-sig", "utf-8", "cp1258", "latin-1"):
      try:
        text = file_bytes.decode(enc)
        reader = csv.DictReader(io.StringIO(text))
        return list(reader), filename
      except UnicodeDecodeError:
        continue
    raise ValueError("Không giải mã được tệp CSV (hãy lưu định dạng UTF-8).")

  if lower.endswith((".xlsx", ".xls")):
    try:
      df = pd.read_excel(io.BytesIO(file_bytes), dtype=str).fillna("")
      return df.to_dict(orient="records"), filename
    except ImportError:
      if lower.endswith(".xlsx"):
        return _read_xlsx_pure_python(file_bytes), filename
      raise ValueError("Định dạng .xls cũ cần openpyxl/xlrd; hãy lưu sang .xlsx hoặc .csv.")

  raise ValueError("Chỉ hỗ trợ URL Google Sheets hoặc tệp .xlsx / .csv.")


def _extract_field(norm_row: dict, aliases: list[str], default: str = "") -> str:
  for a in aliases:
    v = norm_row.get(a)
    if v is not None and _clean_nfc(v):
      return _clean_nfc(v)
  return default


def _normalize_format(val: str) -> str:
  n = _norm_text(val)
  if "dung" in n and "sai" in n:
    return "dung_sai"
  if "ngan" in n or "dien" in n or "short" in n:
    return "tra_loi_ngan"
  if "trac" in n or "nghiem" in n or "mcq" in n:
    return "trac_nghiem"
  return n or "trac_nghiem"


def _normalize_level(val: str) -> str:
  n = _norm_text(val)
  if "nhan" in n:
    return "nhan_biet"
  if "thong" in n or "hieu" in n:
    return "thong_hieu"
  if "van" in n or "dung" in n:
    return "van_dung"
  return n or "nhan_biet"


def get_admin_stats() -> dict:
  nodes = []
  eval_samples = []
  if os.path.exists(DATASET_PATH):
    with open(DATASET_PATH, "r", encoding="utf-8") as f:
      data = json.load(f)
    nodes = data.get("nodes", [])
    eval_samples = data.get("eval_samples", [])

  quiz_bank = quiz_service.load_question_bank()

  legacy_count = 0
  gemini_count = 0
  try:
    legacy_count = _chroma_client.get_collection(LEGACY_COLLECTION_NAME).count()
  except Exception:
    pass
  try:
    gemini_count = _chroma_client.get_collection(GEMINI_COLLECTION_NAME).count()
  except Exception:
    pass

  nodes_by_grade = Counter(str(n.get("grade", "")).strip() for n in nodes)
  eval_by_grade = Counter(str(s.get("grade", "")).strip() for s in eval_samples)
  quiz_by_grade = Counter(str(q.get("lop", "")).strip() for q in quiz_bank)

  quiz_fmt_by_grade = Counter(
      (
          str(q.get("lop", "")).strip(),
          str(q.get("dang_cau_hoi") or "trac_nghiem").strip(),
      )
      for q in quiz_bank
  )
  required_formats = ("trac_nghiem", "dung_sai", "tra_loi_ngan")

  by_grade = []
  warnings = []
  for g in ["6", "7", "8", "9", "10", "11", "12"]:
    nc = int(nodes_by_grade.get(g, 0))
    ec = int(eval_by_grade.get(g, 0))
    qc = int(quiz_by_grade.get(g, 0))
    fmt_counts = {
        k: int(quiz_fmt_by_grade.get((g, k), 0)) for k in required_formats
    }
    missing_formats = [k for k in required_formats if fmt_counts[k] == 0]
    missing_questions = max(0, 80 - ec)
    # Đạt khi đủ >= 80 câu VÀ có đủ cả 3 dạng câu hỏi.
    passed = missing_questions == 0 and not missing_formats
    below_80 = missing_questions > 0
    if not passed:
      parts = []
      if missing_questions:
        parts.append(f"hiện có {ec} câu (cần tối thiểu 80 câu/lớp)")
      if missing_formats:
        parts.append("thiếu dạng câu hỏi")
      warnings.append(f"Lớp {g} " + "; ".join(parts))
    by_grade.append({
        "grade": g,
        "nodes_count": nc,
        "eval_count": ec,
        "quiz_count": qc,
        "format_counts": fmt_counts,
        "missing_formats": missing_formats,
        "missing_questions": missing_questions,
        "passed": passed,
        "below_80_warning": below_80,
    })

  def _norm_ch_key(ch_str: str) -> str:
    s = re.sub(r"^(?:chủ đề|chu de|chương|chuong)\s*\d+\s*[:.\-]?\s*", "", (ch_str or "").strip(), flags=re.IGNORECASE).strip().lower()
    if s in ("vật lý", "vật lí") or s.startswith("chuyên đề khtn (vật lý)"):
      return "__vat_ly_chung__"
    return s

  ch_nodes = Counter(
      (str(n.get("grade", "")).strip(), str(n.get("chapter", "")).strip())
      for n in nodes
      if str(n.get("chapter", "")).strip()
  )
  ch_quiz = Counter(
      (str(q.get("lop", "")).strip(), _norm_ch_key(str(q.get("chuong", ""))))
      for q in quiz_bank
      if str(q.get("chuong", "")).strip()
  )
  def _chapter_sort_key(item: dict) -> tuple:
    g_str = str(item.get("grade", "")).strip()
    g_num = int(g_str) if g_str.isdigit() else 99
    ch_str = str(item.get("chapter", "")).strip()
    m_num = re.search(r"^(?:chủ đề|chu de|chương|chuong)\s*(\d+)", ch_str, flags=re.IGNORECASE)
    ch_num = int(m_num.group(1)) if m_num else 999
    return (g_num, ch_num, ch_str.lower())

  def _display_ch_name(raw_ch: str) -> str:
    s = (raw_ch or "").strip()
    s = re.sub(r"^(?:chương|chuong)\s*(\d+)\s*[:.\-]?\s*", r"Chương \1: ", s, flags=re.IGNORECASE)
    s = re.sub(r"^(?:chủ đề|chu de)\s*(\d+)\s*[:.\-]?\s*", r"Chương \1: ", s, flags=re.IGNORECASE)
    if s.lower() in ("vật lý", "vật lí"):
      return "Kiến thức Vật lý chung"
    return s

  grouped_chapters: dict[tuple[str, str], dict] = {}
  for (g, ch), cnt in ch_nodes.items():
    norm_k = _norm_ch_key(ch)
    disp = _display_ch_name(ch)
    key = (g, norm_k)
    if key not in grouped_chapters:
      grouped_chapters[key] = {
          "grade": g,
          "chapter": disp,
          "nodes_count": cnt,
          "quiz_count": int(ch_quiz.get((g, norm_k), 0)),
      }
    else:
      grouped_chapters[key]["nodes_count"] += cnt
      if disp.startswith("Chương ") and not grouped_chapters[key]["chapter"].startswith("Chương "):
        grouped_chapters[key]["chapter"] = disp

  filtered_chapters = [
      item for item in grouped_chapters.values()
      if not ("mở đầu" in item["chapter"].lower() and item["quiz_count"] == 0)
  ]
  by_chapter = sorted(filtered_chapters, key=_chapter_sort_key)[:40]

  by_format = Counter(
      (str(q.get("dang_cau_hoi") or "trac_nghiem").strip()) for q in quiz_bank
  )
  for k in ("trac_nghiem", "dung_sai", "tra_loi_ngan"):
    by_format.setdefault(k, 0)

  by_level = Counter(
      (str(q.get("muc_do") or "chua_gan_nhan").strip()) for q in quiz_bank
  )
  for k in ("nhan_biet", "thong_hieu", "van_dung"):
    by_level.setdefault(k, 0)

  quiz_service.init_sqlite()
  runtime_cfg = quiz_service.get_rag_runtime_settings()
  thr = float(runtime_cfg.get("out_of_scope_threshold", 0.55))
  with quiz_service._get_conn() as conn:
    sqlite_counts = {
        "users": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],
        "chat_logs": conn.execute("SELECT COUNT(*) FROM chat_logs").fetchone()[0],
        "quiz_attempts": conn.execute("SELECT COUNT(*) FROM quiz_attempts").fetchone()[0],
        "wrong_questions": conn.execute("SELECT COUNT(*) FROM wrong_questions WHERE resolved = 0").fetchone()[0],
        "feedback_logs": conn.execute("SELECT COUNT(*) FROM feedback_logs").fetchone()[0],
    }
    lat_row = conn.execute(
        "SELECT AVG(latency_ms) AS avg_lat, COUNT(*) AS cnt "
        "FROM chat_logs WHERE latency_ms IS NOT NULL AND latency_ms > 0"
    ).fetchone()
    avg_latency_ms = (
        round(float(lat_row["avg_lat"]), 1)
        if lat_row and lat_row["cnt"] and lat_row["avg_lat"] is not None
        else None
    )
    chat_tot = int(sqlite_counts["chat_logs"])
    in_scope_cnt = conn.execute(
        "SELECT COUNT(*) FROM chat_logs "
        "WHERE (CASE WHEN best_similarity > 1.0 THEN best_similarity / 100.0 ELSE best_similarity END) >= ?",
        (thr,),
    ).fetchone()[0]
    sgk_adherence_pct = (
        round((in_scope_cnt / chat_tot) * 100, 1) if chat_tot > 0 else None
    )
    up_cnt = conn.execute(
        "SELECT COUNT(*) FROM feedback_logs WHERE rating = 'up'"
    ).fetchone()[0]
    fb_tot = int(sqlite_counts["feedback_logs"])
    satisfaction_pct = (
        round((up_cnt / fb_tot) * 100, 1) if fb_tot > 0 else None
    )

  return {
      "status": "ok",
      "nodes_total": len(nodes),
      "eval_samples_total": len(eval_samples),
      "quiz_bank_total": len(quiz_bank),
      "chroma_legacy_count": legacy_count,
      "chroma_gemini_count": gemini_count,
      "by_grade": by_grade,
      "by_chapter": by_chapter,
      "by_format": dict(by_format),
      "by_level": dict(by_level),
      "warnings_below_80": warnings,
      "sqlite_counts": sqlite_counts,
      "system_health": {
          "avg_latency_ms": avg_latency_ms,
          "latency_samples": int(lat_row["cnt"] or 0) if lat_row else 0,
          "sgk_adherence_pct": sgk_adherence_pct,
          "chat_in_scope_count": int(in_scope_cnt),
          "chat_total_count": chat_tot,
          "threshold": thr,
          "satisfaction_pct": satisfaction_pct,
          "up_count": int(up_cnt),
          "feedback_total": fb_tot,
      },
  }


def list_chat_logs(q: str = "", page: int = 1, page_size: int = 20) -> dict:
  """Nhật ký hỏi đáp từ SQLite, có tìm kiếm + phân trang."""
  quiz_service.init_sqlite()
  page = max(1, int(page or 1))
  page_size = max(1, min(100, int(page_size or 20)))
  where = ""
  params: list = []
  q = (q or "").strip()
  if q:
    where = "WHERE query LIKE ? OR user_id LIKE ? OR grade LIKE ?"
    like = f"%{q}%"
    params = [like, like, like]
  with quiz_service._get_conn() as conn:
    total = conn.execute(
        f"SELECT COUNT(*) FROM chat_logs {where}", params
    ).fetchone()[0]
    rows = conn.execute(
        f"SELECT created_at, user_id, grade, query, best_similarity, sources_json "
        f"FROM chat_logs {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
        params + [page_size, (page - 1) * page_size],
    ).fetchall()
  items = []
  for r in rows:
    try:
      src = json.loads(r["sources_json"] or "[]")
    except Exception:
      src = []
    if isinstance(src, list):
      src_txt = "; ".join(str(s) for s in src[:3])
    else:
      src_txt = str(src)
    items.append({
        "created_at": r["created_at"],
        "user_id": r["user_id"],
        "grade": r["grade"],
        "query": r["query"],
        "best_similarity": r["best_similarity"],
        "sources": src_txt,
    })
  return {
      "status": "ok",
      "total": int(total),
      "page": page,
      "page_size": page_size,
      "pages": max(1, (int(total) + page_size - 1) // page_size),
      "items": items,
  }


def export_chat_logs_csv(q: str = "") -> str:
  quiz_service.init_sqlite()
  where = ""
  params: list = []
  q = (q or "").strip()
  if q:
    where = "WHERE query LIKE ? OR user_id LIKE ? OR grade LIKE ?"
    like = f"%{q}%"
    params = [like, like, like]
  with quiz_service._get_conn() as conn:
    rows = conn.execute(
        f"SELECT created_at, user_id, grade, query, best_similarity, sources_json "
        f"FROM chat_logs {where} ORDER BY created_at DESC",
        params,
    ).fetchall()
  buf = io.StringIO()
  w = csv.writer(buf)
  w.writerow(["Thoi_gian", "user_id", "lop", "cau_hoi", "do_tuong_dong", "nguon"])
  for r in rows:
    w.writerow([
        r["created_at"], r["user_id"], r["grade"], r["query"],
        r["best_similarity"], r["sources_json"],
    ])
  return "\ufeff" + buf.getvalue()


def clear_chat_logs() -> int:
  quiz_service.init_sqlite()
  with quiz_service._get_conn() as conn:
    n = conn.execute("SELECT COUNT(*) FROM chat_logs").fetchone()[0]
    conn.execute("DELETE FROM chat_logs")
    conn.commit()
  return int(n)


def sync_dataset(
    sheet_url: str = "",
    file_bytes: bytes | None = None,
    filename: str = "",
    dry_run: bool = True,
    api_key: str = "",
) -> dict:
  rows, source_label = _read_tabular_rows(
      sheet_url=sheet_url, file_bytes=file_bytes, filename=filename
  )

  existing_data = {"nodes": [], "eval_samples": [], "unanswerable_samples": []}
  if os.path.exists(DATASET_PATH):
    with open(DATASET_PATH, "r", encoding="utf-8") as f:
      existing_data = json.load(f)

  existing_nodes = existing_data.get("nodes", [])
  existing_evals = existing_data.get("eval_samples", [])
  existing_ids = {str(n.get("id", "")).strip() for n in existing_nodes if n.get("id")}
  existing_q_norms = {
      _norm_text(str(n.get("title", "")))[:80]
      for n in existing_nodes
      if len(_norm_text(str(n.get("title", "")))) >= 15
  }

  seen_batch_ids = set()
  seen_batch_qs = set()
  valid_records = []
  error_rows = []
  duplicate_rows = []
  missing_images = []

  for idx, raw_row in enumerate(rows, start=2):
    norm_row = {_normalize_col_key(k): v for k, v in raw_row.items() if k}

    mon = _extract_field(norm_row, ["mon", "mon_hoc"], "Vật lý")
    bo_sach = _extract_field(norm_row, ["bo_sach", "sgk"], "Cánh Diều")
    lop_raw = _extract_field(norm_row, ["lop", "khoi_lop", "grade"])
    m_lop = re.search(r"\b(6|7|8|9|10|11|12)\b", lop_raw)
    lop = m_lop.group(1) if m_lop else ""
    chuong = _extract_field(norm_row, ["chuong", "chu_de", "chapter"])
    bai = _extract_field(norm_row, ["bai", "bai_hoc", "lesson"])
    trang = _extract_field(norm_row, ["trang", "trang_sgk", "page"])
    dang_cau_hoi = _normalize_format(
        _extract_field(norm_row, ["dang_cau_hoi", "dang", "loai_cau_hoi", "format"])
    )
    muc_do = _normalize_level(
        _extract_field(norm_row, ["muc_do", "muc_do_nhan_thuc", "level"])
    )
    duong_dan_anh = _extract_field(
        norm_row,
        ["duong_dan_anh", "anh_chinh_tren_drive", "anh_drive", "image", "hinh_anh"],
    ).replace("\\", "/")

    cau_hoi = _extract_field(norm_row, ["cau_hoi", "question", "noi_dung", "title"])
    phuong_an = _extract_field(norm_row, ["phuong_an", "cac_phuong_an", "options"])
    dap_an = _extract_field(norm_row, ["dap_an_dung", "dap_an", "answer", "correct_answer"])
    giai_thich = _extract_field(norm_row, ["giai_thich", "explanation"])
    tri_thuc = _extract_field(norm_row, ["tri_thuc", "tri_thuc_sgk", "theory"])
    rec_id = _extract_field(norm_row, ["id", "ma_cau", "stt"])

    row_errs = []
    if not lop:
      row_errs.append("Thiếu hoặc sai khối lớp (6–12)")
    if not cau_hoi:
      row_errs.append("Thiếu nội dung câu hỏi")
    if not dap_an:
      row_errs.append("Thiếu đáp án đúng")

    if duong_dan_anh:
      img_rel = (
          duong_dan_anh
          if duong_dan_anh.startswith("images/")
          else f"images/{os.path.basename(duong_dan_anh)}"
      )
      if not os.path.exists(os.path.join(BASE_DIR, img_rel)):
        missing_images.append({"row": idx, "image": img_rel})
    else:
      img_rel = ""

    if row_errs:
      error_rows.append({"row": idx, "errors": row_errs, "cau_hoi": cau_hoi[:80]})
      continue

    if not rec_id:
      rec_id = f"L{lop}-IMP{idx:04d}"
    elif rec_id.isdigit():
      rec_id = f"L{lop}-STT{int(rec_id):04d}"

    q_norm = _norm_text(cau_hoi)[:80]
    if rec_id in existing_ids or rec_id in seen_batch_ids or (len(q_norm) >= 15 and (q_norm in existing_q_norms or q_norm in seen_batch_qs)):
      duplicate_rows.append({"row": idx, "id": rec_id, "cau_hoi": cau_hoi[:80]})
      continue

    seen_batch_ids.add(rec_id)
    if len(q_norm) >= 15:
      seen_batch_qs.add(q_norm)

    theory_parts = [f"Câu hỏi trọng tâm: {cau_hoi}"]
    if phuong_an:
      theory_parts.append(phuong_an)
    theory_parts.append(f"Đáp án & Kiến thức chuẩn SGK: {dap_an}")
    if giai_thich:
      theory_parts.append(giai_thich)
    if tri_thuc:
      theory_parts.append(tri_thuc)

    node_obj = {
        "id": rec_id,
        "grade": lop,
        "chapter": chuong or f"SGK {mon} {lop} {bo_sach}" + (f" (Trang {trang})" if trang else ""),
        "bai": bai,
        "trang": trang,
        "mon": mon,
        "bo_sach": bo_sach,
        "dang_cau_hoi": dang_cau_hoi,
        "muc_do": muc_do,
        "type": "Đa phương thức" if img_rel else "Văn bản",
        "title": cau_hoi[:110],
        "theory": "\n".join(theory_parts),
        "formula": "",
        "insertText": "",
        "conditions": f"Nguồn: SGK {mon} lớp {lop} {bo_sach}" + (f" — Trang {trang}" if trang else ""),
        "common_errors": "",
        "concepts": [mon, f"Lớp {lop}", chuong] if chuong else [mon, f"Lớp {lop}"],
        "prerequisites": [],
        "related_images": (
            [{
                "src": img_rel,
                "caption": f"Hình minh họa SGK · Lớp {lop}" + (f" (Trang {trang})" if trang else ""),
                "desc": cau_hoi[:180],
            }]
            if img_rel
            else []
        ),
        "metadata_9": {
            "mon": mon,
            "bo_sach": bo_sach,
            "lop": lop,
            "chuong": chuong,
            "bai": bai,
            "trang": trang,
            "dang_cau_hoi": dang_cau_hoi,
            "muc_do": muc_do,
            "duong_dan_anh": img_rel,
        },
    }
    eval_obj = {
        "question": cau_hoi,
        "expected_id": rec_id,
        "has_image": bool(img_rel),
        "grade": lop,
    }
    valid_records.append((node_obj, eval_obj))

  result = {
      "status": "ok",
      "dry_run": bool(dry_run),
      "source": source_label,
      "total_rows": len(rows),
      "valid_count": len(valid_records),
      "error_count": len(error_rows),
      "duplicate_count": len(duplicate_rows),
      "missing_images_count": len(missing_images),
      "errors_preview": error_rows[:20],
      "duplicates_preview": duplicate_rows[:20],
      "missing_images_preview": missing_images[:20],
      "valid_preview": [v[0]["metadata_9"] for v in valid_records[:10]],
      "gemini_reindexed": False,
      "chroma_gemini_count": 0,
  }

  if dry_run or not valid_records:
    return result

  # Persist updated mmkg_dataset.json
  for n_obj, e_obj in valid_records:
    existing_nodes.append(n_obj)
    existing_evals.append(e_obj)
  existing_data["nodes"] = existing_nodes
  existing_data["eval_samples"] = existing_evals
  with open(DATASET_PATH, "w", encoding="utf-8") as f:
    json.dump(existing_data, f, ensure_ascii=False, indent=2)

  quiz_service.load_question_bank(force_reload=True)

  # Upsert into legacy ChromaDB collection and re-index Gemini collection if key available
  legacy_col = _chroma_client.get_or_create_collection(name=LEGACY_COLLECTION_NAME)
  new_ids, new_docs, new_metas = [], [], []
  for n_obj, _ in valid_records:
    m9 = n_obj["metadata_9"]
    new_ids.append(n_obj["id"])
    new_docs.append(f"Lớp {m9['lop']} - {m9['chuong']} {m9['bai']}: {n_obj['theory']}")
    new_metas.append({
        "stt": n_obj["id"],
        "mmkg_id": n_obj["id"],
        "mon": m9["mon"],
        "bo_sach": m9["bo_sach"],
        "lop": m9["lop"],
        "chuong": m9["chuong"],
        "bai": m9["bai"],
        "trang": m9["trang"],
        "muc_do": m9["muc_do"],
        "dang_cau_hoi": m9["dang_cau_hoi"],
        "chu_de": m9["chuong"] or m9["mon"],
        "nguon": n_obj["conditions"],
        "cau_hoi": n_obj["title"],
        "phuong_an": "",
        "dap_an_dung": "",
        "giai_thich": "",
        "anh_drive": os.path.basename(m9["duong_dan_anh"]) if m9["duong_dan_anh"] else "",
        "anh_full_path": m9["duong_dan_anh"],
        "vung_crop": "",
        "tri_thuc": n_obj["theory"][:1000],
    })
  legacy_col.upsert(ids=new_ids, documents=new_docs, metadatas=new_metas)

  effective_key = (api_key or "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
  if effective_key:
    try:
      gcol = ensure_gemini_collection(api_key=effective_key, force_rebuild=True)
      if gcol is not None:
        result["gemini_reindexed"] = True
        result["chroma_gemini_count"] = gcol.count()
    except Exception as e:
      result["gemini_reindex_warning"] = str(e)

  return result


def export_user_data_xlsx() -> str:
  quiz_service.init_sqlite()
  os.makedirs(EXPORTS_DIR, exist_ok=True)
  with quiz_service._get_conn() as conn:
    chat_rows = conn.execute(
        "SELECT created_at, user_id, grade, query, best_similarity, sources_json FROM chat_logs ORDER BY created_at DESC"
    ).fetchall()
    quiz_rows = conn.execute(
        "SELECT created_at, user_id, lop, chuong, bai, dang_cau_hoi, score_10, correct_count, total_questions, details_json FROM quiz_attempts ORDER BY created_at DESC"
    ).fetchall()
    fb_rows = conn.execute(
        "SELECT created_at, user_id, rating, reason, query, source_context, images_json FROM feedback_logs ORDER BY created_at DESC"
    ).fetchall()

  chat_data = [
      {
          "Thoi_Gian": r["created_at"],
          "User_ID": r["user_id"],
          "Lop": r["grade"],
          "Cau_Hoi": r["query"],
          "Do_Tuong_Dong": r["best_similarity"],
          "Nguon_Trich_Dan": r["sources_json"] or "",
      }
      for r in chat_rows
  ]
  quiz_data = []
  for r in quiz_rows:
    wrong_ids = []
    try:
      det = json.loads(r["details_json"] or "[]")
      wrong_ids = [d.get("id", "") for d in det if not d.get("is_correct")]
    except Exception:
      pass
    ch_bai = " / ".join(x for x in [r["chuong"], r["bai"]] if x)
    quiz_data.append({
        "Thoi_Gian": r["created_at"],
        "User_ID": r["user_id"],
        "Lop": r["lop"],
        "Chuong_Bai": ch_bai or "Tất cả",
        "Dang_Cau_Hoi": r["dang_cau_hoi"],
        "Diem_10": r["score_10"],
        "So_Cau_Dung": r["correct_count"],
        "Tong_So_Cau": r["total_questions"],
        "Danh_Sach_ID_Cau_Sai": ", ".join(wrong_ids),
    })

  fb_data = []
  for r in fb_rows:
    try:
      imgs = json.loads(r["images_json"] or "[]")
      if not isinstance(imgs, list):
        imgs = []
    except Exception:
      imgs = []
    img_names = [str(im.get("filename") or im.get("url") or "") for im in imgs if isinstance(im, dict)]
    img_names = [x for x in img_names if x]
    fb_data.append({
        "Thoi_Gian": r["created_at"],
        "User_ID": r["user_id"],
        "Nguon_Gui": r["source_context"] or "chat",
        "Danh_Gia": r["rating"],
        "Ly_Do_Bao_Loi": r["reason"] or "",
        "Cau_Hoi": r["query"] or "",
        "So_Anh_Dinh_Kem": len(img_names),
        "Tep_Hinh_Anh": ", ".join(img_names),
    })

  df_chat = pd.DataFrame(
      chat_data,
      columns=["Thoi_Gian", "User_ID", "Lop", "Cau_Hoi", "Do_Tuong_Dong", "Nguon_Trich_Dan"],
  )
  df_quiz = pd.DataFrame(
      quiz_data,
      columns=[
          "Thoi_Gian", "User_ID", "Lop", "Chuong_Bai", "Dang_Cau_Hoi",
          "Diem_10", "So_Cau_Dung", "Tong_So_Cau", "Danh_Sach_ID_Cau_Sai",
      ],
  )
  df_fb = pd.DataFrame(
      fb_data,
      columns=[
          "Thoi_Gian", "User_ID", "Nguon_Gui", "Danh_Gia", "Ly_Do_Bao_Loi",
          "Cau_Hoi", "So_Anh_Dinh_Kem", "Tep_Hinh_Anh",
      ],
  )

  with pd.ExcelWriter(USER_EXPORT_XLSX_PATH, engine="xlsxwriter") as writer:
    df_chat.to_excel(writer, sheet_name="Lich_Su_Hoi_Dap", index=False)
    df_quiz.to_excel(writer, sheet_name="Ket_Qua_Trac_Nghiem", index=False)
    df_fb.to_excel(writer, sheet_name="Phan_Hoi_Nguoi_Dung", index=False)
    for sheet_name in ("Lich_Su_Hoi_Dap", "Ket_Qua_Trac_Nghiem", "Phan_Hoi_Nguoi_Dung"):
      writer.sheets[sheet_name].set_column("A:I", 24)

  return USER_EXPORT_XLSX_PATH


_GSHEET_SYNC_LOCK = threading.Lock()
_GSHEET_SYNC_RUNNING = False
_GSHEET_SYNC_PENDING = False


def _is_test_user_id(uid: str) -> bool:
  u = str(uid or "").strip().lower()
  if not u:
    return False
  return u.startswith((
      "test_",
      "sim_",
      "load_",
      "loadtest_",
      "audit_",
      "local_p_",
      "hs_ui_check",
      "test_verify",
  )) or "_test_" in u


def _format_vn_time(iso_str: str) -> str:
  raw = str(iso_str or "").strip()
  if not raw:
    return ""
  try:
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
      dt = dt.replace(tzinfo=timezone.utc)
    vn_dt = dt.astimezone(timezone(timedelta(hours=7)))
    return vn_dt.strftime("%Y-%m-%d %H:%M")
  except Exception:
    return raw[:16].replace("T", " ")


def _extract_spreadsheet_id(url: str) -> str:
  m = re.search(r"https?://docs\.google\.com/spreadsheets/d/([a-zA-Z0-9_\-]+)", str(url or "").strip())
  return m.group(1) if m else ""


def _gsheets_escape_cell(val) -> str:
  s = str(val if val is not None else "")
  s = s.replace("\r", " ").replace("\n", " ").replace("|", "/").replace(",", "\\,")
  return " ".join(s.split())


def _gsheets_write_table(spreadsheet_id: str, tab_name: str, headers: list[str], rows: list[list]) -> None:
  import subprocess

  all_rows = [headers] + rows
  col_end = chr(ord("A") + len(headers) - 1)
  batch_size = 40
  for start_idx in range(0, len(all_rows), batch_size):
    chunk = all_rows[start_idx:start_idx + batch_size]
    r_start = start_idx + 1
    r_end = start_idx + len(chunk)
    cell_range = f"{tab_name}!A{r_start}:{col_end}{r_end}"
    payload_str = "|".join(",".join(_gsheets_escape_cell(c) for c in row) for row in chunk)
    proc = subprocess.run(
        ["gsheets", "mutate", "write", spreadsheet_id, cell_range, payload_str],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    if proc.returncode != 0:
      raise RuntimeError((proc.stderr or proc.stdout or "gsheets write failed").strip()[:300])


def sync_activity_to_google_sheet(sheet_url: str = "") -> dict:
  """Sync real registered users and real Q&A logs (excluding test simulations) to Google Sheets."""
  quiz_service.init_sqlite()
  target_url = str(sheet_url or quiz_service.get_webhook_url() or "").strip()
  spreadsheet_id = _extract_spreadsheet_id(target_url)
  if not spreadsheet_id:
    return {"status": "skipped", "reason": "Chưa cấu hình URL Google Sheet hợp lệ."}

  with quiz_service._get_conn() as conn:
    user_rows = conn.execute(
        "SELECT username, name, role, grade, created_at, last_login_at FROM users ORDER BY created_at DESC"
    ).fetchall()
    chat_rows = conn.execute(
        "SELECT created_at, user_id, grade, query, reply_snippet FROM chat_logs ORDER BY created_at DESC"
    ).fetchall()
    quiz_rows = conn.execute(
        "SELECT created_at, user_id FROM quiz_attempts ORDER BY created_at DESC"
    ).fetchall()

  real_chats = [r for r in chat_rows if not _is_test_user_id(r["user_id"])]
  real_quizzes = [r for r in quiz_rows if not _is_test_user_id(r["user_id"])]

  chat_counts: dict[str, int] = {}
  last_chat_at: dict[str, str] = {}
  for r in real_chats:
    uid = str(r["user_id"] or "").strip()
    chat_counts[uid] = chat_counts.get(uid, 0) + 1
    if uid not in last_chat_at:
      last_chat_at[uid] = str(r["created_at"] or "")

  quiz_counts: dict[str, int] = {}
  last_quiz_at: dict[str, str] = {}
  for r in real_quizzes:
    uid = str(r["user_id"] or "").strip()
    quiz_counts[uid] = quiz_counts.get(uid, 0) + 1
    if uid not in last_quiz_at:
      last_quiz_at[uid] = str(r["created_at"] or "")

  user_display_map: dict[str, str] = {}
  account_table_rows: list[list] = []
  role_labels = {"student": "Học sinh", "teacher": "Giáo viên", "admin": "Quản trị"}

  for u in user_rows:
    uname = str(u["username"] or "").strip()
    if _is_test_user_id(uname):
      continue
    full_name = str(u["name"] or "").strip() or uname
    user_display_map[uname] = f"{full_name} ({uname})" if full_name != uname else uname
    c_cnt = chat_counts.get(uname, 0)
    q_cnt = quiz_counts.get(uname, 0)
    latest_candidates = [
        str(u["last_login_at"] or ""),
        last_chat_at.get(uname, ""),
        last_quiz_at.get(uname, ""),
        str(u["created_at"] or ""),
    ]
    latest_iso = max((x for x in latest_candidates if x), default="")
    account_table_rows.append([
        full_name,
        uname,
        role_labels.get(str(u["role"] or "student"), str(u["role"] or "student")),
        str(u["grade"] or "Chưa chọn"),
        _format_vn_time(u["created_at"]),
        c_cnt,
        q_cnt,
        _format_vn_time(latest_iso),
    ])

  chat_table_rows: list[list] = []
  for r in real_chats[:500]:
    uid = str(r["user_id"] or "").strip()
    who = user_display_map.get(uid, "Khách (chưa đăng nhập)" if uid == "guest" else uid)
    reply_snip = str(r["reply_snippet"] or "").strip()
    status_lbl = "Lỗi / Chưa trả lời" if (not reply_snip or reply_snip.startswith("❌")) else "Đã trả lời"
    q_short = str(r["query"] or "").strip()[:300]
    chat_table_rows.append([
        _format_vn_time(r["created_at"]),
        who,
        str(r["grade"] or "Tất cả"),
        q_short,
        status_lbl,
    ])

  _gsheets_write_table(
      spreadsheet_id,
      "Tai_Khoan_Dang_Ky",
      [
          "Họ tên",
          "Tên đăng nhập",
          "Vai trò",
          "Khối lớp",
          "Thời gian đăng ký",
          "Số câu đã hỏi thực tế",
          "Số bài luyện tập đã làm",
          "Hoạt động gần nhất",
      ],
      account_table_rows,
  )
  _gsheets_write_table(
      spreadsheet_id,
      "Nhat_Ky_Hoi_Dap",
      [
          "Thời gian hỏi",
          "Tên người hỏi",
          "Khối lớp đang chọn",
          "Nội dung câu hỏi",
          "Trạng thái trả lời",
      ],
      chat_table_rows,
  )
  return {
      "status": "ok",
      "spreadsheet_id": spreadsheet_id,
      "accounts_synced": len(account_table_rows),
      "chats_synced": len(chat_table_rows),
  }


def trigger_google_sheet_sync_async(sheet_url: str = "") -> None:
  """Debounced non-blocking background sync to Google Sheets."""
  global _GSHEET_SYNC_RUNNING, _GSHEET_SYNC_PENDING
  with _GSHEET_SYNC_LOCK:
    if _GSHEET_SYNC_RUNNING:
      _GSHEET_SYNC_PENDING = True
      return
    _GSHEET_SYNC_RUNNING = True

  def _worker():
    global _GSHEET_SYNC_RUNNING, _GSHEET_SYNC_PENDING
    while True:
      try:
        sync_activity_to_google_sheet(sheet_url=sheet_url)
      except Exception as exc:
        print(f"[GSHEET_SYNC_WARN] {exc}", flush=True)
      with _GSHEET_SYNC_LOCK:
        if _GSHEET_SYNC_PENDING:
          _GSHEET_SYNC_PENDING = False
          continue
        _GSHEET_SYNC_RUNNING = False
        break

  threading.Thread(target=_worker, daemon=True).start()
