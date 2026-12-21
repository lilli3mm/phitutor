"""Import 2,000+ questions from local Excel into mmkg_dataset.json with cleaning & verification."""

import collections
import json
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
  sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from xlsx_reader import read_xlsx
import quiz_service

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EXCEL_PATH = os.path.join(BASE_DIR, "storage", "raw_data", "vatly_cd_2000.xlsx")
DATASET_PATH = os.path.join(BASE_DIR, "mmkg_dataset.json")
IMAGES_DIR = os.path.join(BASE_DIR, "images")

SPELLING_FIXES = [
    (re.compile(r"\blò\s+xò\b", re.IGNORECASE), "lò xo"),
    (re.compile(r"\bLò\s+xò\b"), "Lò xo"),
    (re.compile(r"\bthuyền\s+bườm\b", re.IGNORECASE), "thuyền buồm"),
    (re.compile(r"\bThuyền\s+bườm\b"), "Thuyền buồm"),
    (re.compile(r"\bmặt\s+mặt\s+phẳng\b", re.IGNORECASE), "mặt phẳng"),
    (re.compile(r"\bMặt\s+mặt\s+phẳng\b"), "Mặt phẳng"),
]


LATEX_BARE_CMD_RE = re.compile(
    r"(\\(?:frac|vec|sqrt|Delta|omega|lambda|alpha|beta|gamma|theta|varphi|phi|pi|rho|mu|sigma|cdot|times|leq|geq|neq|approx)(?:\s*\{[^{}]*\})*)"
)
MATH_SPAN_RE = re.compile(r"\$\$[\s\S]*?\$\$|\$[^$\n]*?\$")


def _wrap_bare_latex(s: str) -> str:
  parts = []
  last = 0
  for m in MATH_SPAN_RE.finditer(s):
    chunk = s[last : m.start()]
    parts.append(LATEX_BARE_CMD_RE.sub(lambda x: f"${x.group(1)}$", chunk))
    parts.append(m.group(0))
    last = m.end()
  parts.append(LATEX_BARE_CMD_RE.sub(lambda x: f"${x.group(1)}$", s[last:]))
  return "".join(parts)


def clean_text(text: str) -> str:
  s = str(text or "").strip()
  for pat, repl in SPELLING_FIXES:
    s = pat.sub(repl, s)
  return _wrap_bare_latex(s)


def normalize_chapter(raw_ch: str) -> str:
  s = clean_text(raw_ch)
  s = re.sub(r"\bChủ\s+đề\b", "Chương", s)
  s = re.sub(r"\bchủ\s+đề\b", "chương", s)
  return s


def normalize_level(raw_lv: str) -> str:
  s = clean_text(raw_lv).lower()
  if "vận dụng cao" in s or "vdc" in s:
    return "van_dung_cao"
  if "vận dụng" in s or "vd" in s:
    return "van_dung"
  if "thông hiểu" in s or "hiểu" in s:
    return "thong_hieu"
  if "nhận biết" in s or "biết" in s:
    return "nhan_biet"
  return s or "nhan_biet"


def normalize_format(raw_fmt: str) -> str:
  s = clean_text(raw_fmt).lower()
  if "dung_sai" in s or "đúng/sai" in s or "đúng sai" in s:
    return "dung_sai"
  if "tra_loi_ngan" in s or "trả lời ngắn" in s:
    return "tra_loi_ngan"
  return "trac_nghiem"


def check_image(raw_img: str, stt_num: int | None) -> tuple[str, str | None]:
  """Return (valid_rel_path, warning_or_none)."""
  raw = str(raw_img or "").strip().replace("\\", "/")
  if not raw:
    return "", None
  fname = os.path.basename(raw)
  rel = f"images/{fname}"
  full = os.path.join(BASE_DIR, rel)
  if not os.path.exists(full):
    return "", f"Ảnh không tồn tại trên đĩa: {rel}"
  try:
    from PIL import Image

    with Image.open(full) as im:
      im.verify()
    with Image.open(full) as im2:
      if im2.width < 1 or im2.height < 1:
        return "", f"Ảnh kích thước không hợp lệ: {rel}"
  except Exception as exc:
    return "", f"Ảnh lỗi/hỏng định dạng ({exc}): {rel}"
  # Check STT+66 offset anomaly if image name encodes STT
  m = re.search(r"STT(\d+)", fname, re.IGNORECASE)
  if m and stt_num is not None:
    img_stt = int(m.group(1))
    if img_stt == stt_num + 66:
      return "", f"Ảnh lệch chỉ số STT+66 ({fname} vs STT {stt_num}): {rel}"
  return rel, None


def main() -> int:
  if not os.path.exists(EXCEL_PATH):
    print(f"ERROR: Không tìm thấy file Excel: {EXCEL_PATH}")
    return 1

  # 1. Load existing dataset for Before stats & preserve ly_thuyet nodes
  old_data = {"nodes": [], "eval_samples": [], "unanswerable_samples": []}
  if os.path.exists(DATASET_PATH):
    with open(DATASET_PATH, "r", encoding="utf-8") as f:
      old_data = json.load(f)

  old_bank = quiz_service.load_question_bank(force_reload=True, only_physics=True)
  old_total = len(old_bank)
  ly_thuyet_nodes = [
      n for n in old_data.get("nodes", [])
      if str(n.get("dang_cau_hoi", "")).strip().lower() == "ly_thuyet"
  ]

  # 2. Read Excel
  wb = read_xlsx(EXCEL_PATH)
  new_nodes = []
  new_evals = []
  image_warnings = []
  seen_ids = set()

  for sheet_name, rows in wb.items():
    if len(rows) < 2:
      continue
    hdr = [str(c).strip() for c in rows[0]]
    col_idx = {h: i for i, h in enumerate(hdr) if h}

    def get_col(r, *names):
      for name in names:
        i = col_idx.get(name)
        if i is not None and i < len(r):
          return str(r[i] or "").strip()
      return ""

    for row_num, r in enumerate(rows[1:], start=2):
      if not any(r):
        continue
      stt_raw = get_col(r, "STT", "ID", "Mã câu")
      stt_clean = re.sub(r"\.0$", "", stt_raw)
      stt_num = int(stt_clean) if stt_clean.isdigit() else None

      lop_raw = re.sub(r"\.0$", "", get_col(r, "Lớp", "Khối lớp"))
      m_lop = re.search(r"\b(6|7|8|9|10|11|12)\b", lop_raw)
      lop = m_lop.group(1) if m_lop else ""
      if not lop:
        continue

      mon = clean_text(get_col(r, "Môn")) or (
          "Khoa học tự nhiên" if lop in ("6", "7", "8", "9") else "Vật lý"
      )
      chuong = normalize_chapter(get_col(r, "Chủ đề", "Chương"))
      nguon = clean_text(get_col(r, "Tên nguồn")) or f"SGK {mon} lớp {lop} CD"
      trang_raw = clean_text(get_col(r, "Trang hoặc URL nguồn", "Trang"))
      m_tr = re.search(r"(\d+)", trang_raw)
      trang = m_tr.group(1) if m_tr else trang_raw

      cau_hoi = clean_text(get_col(r, "Câu hỏi"))
      phuong_an = clean_text(get_col(r, "Các phương án"))
      dap_an = clean_text(get_col(r, "Đáp án đúng"))
      giai_thich = clean_text(get_col(r, "Giải thích ngắn"))
      tri_thuc = clean_text(get_col(r, "Tri thức gợi ý"))
      muc_do = normalize_level(get_col(r, "Mức độ"))
      dang = normalize_format(get_col(r, "Dạng câu hỏi"))

      if not cau_hoi or not dap_an:
        continue

      rec_id = f"L{lop}-STT{stt_num:04d}" if stt_num is not None else f"L{lop}-ROW{row_num:04d}"
      if rec_id in seen_ids:
        rec_id = f"{rec_id}-R{row_num}"
      seen_ids.add(rec_id)

      img_raw = get_col(r, "Ảnh chính trên Drive", "Đường dẫn ảnh")
      img_rel, img_warn = check_image(img_raw, stt_num)
      if img_warn:
        image_warnings.append(f"[{rec_id}] {img_warn}")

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
          "lop": lop,
          "mon": mon,
          "phan_mon": "vat_ly",
          "bo_sach": "Cánh Diều",
          "chuong": chuong,
          "chapter": chuong,
          "bai": f"Trang {trang}" if trang else "Nội dung tổng hợp",
          "trang": trang,
          "dang_cau_hoi": dang,
          "muc_do": muc_do,
          "duong_dan_anh": img_rel,
          "type": "Đa phương thức (1 ảnh)" if img_rel else "Văn bản",
          "title": cau_hoi[:110],
          "theory": "\n".join(theory_parts),
          "formula": "",
          "insertText": f"[{mon} {lop} | {chuong} | {trang_raw}] {dap_an}\n{giai_thich}".strip(),
          "conditions": f"Nguồn: {nguon}" + (f" — {trang_raw}" if trang_raw else ""),
          "common_errors": "",
          "concepts": [mon, f"Lớp {lop}", chuong] if chuong else [mon, f"Lớp {lop}"],
          "prerequisites": [],
          "related_images": (
              [{
                  "src": img_rel,
                  "caption": f"Hình minh họa SGK · Lớp {lop}" + (f" ({trang_raw})" if trang_raw else ""),
                  "desc": cau_hoi[:180],
              }]
              if img_rel
              else []
          ),
          "metadata_9": {
              "mon": mon,
              "bo_sach": "Cánh Diều",
              "lop": lop,
              "chuong": chuong,
              "bai": f"Trang {trang}" if trang else "",
              "trang": trang,
              "dang_cau_hoi": dang,
              "muc_do": muc_do,
              "duong_dan_anh": img_rel,
          },
      }
      new_nodes.append(node_obj)
      new_evals.append({
          "id": f"EVAL-{len(new_evals)+1:04d}",
          "grade": lop,
          "question": cau_hoi,
          "expected_id": rec_id,
      })

  # 3. Write mmkg_dataset.json
  out_data = {
      "nodes": new_nodes + ly_thuyet_nodes,
      "eval_samples": new_evals,
      "unanswerable_samples": old_data.get("unanswerable_samples", []),
  }
  with open(DATASET_PATH, "w", encoding="utf-8") as f:
    json.dump(out_data, f, ensure_ascii=False, indent=2)

  # 4. Reload via quiz_service & print stats
  new_bank = quiz_service.load_question_bank(force_reload=True, only_physics=True)
  new_total = len(new_bank)

  print("=" * 64)
  print("THỐNG KÊ ĐỐI CHIẾU TRƯỚC VS. SAU KHI NHẬP")
  print("=" * 64)
  print(f"Tổng câu hỏi Vật lý (quiz_service): {old_total} -> {new_total} (Tăng +{new_total - old_total} câu)")
  print(f"Tổng node trong mmkg_dataset.json: {len(out_data['nodes'])} (gồm {len(new_nodes)} câu hỏi + {len(ly_thuyet_nodes)} lý thuyết)")

  by_lop = collections.Counter(q["lop"] for q in new_bank)
  print("\nPhân bổ theo lớp:")
  for l in sorted(by_lop, key=lambda x: int(x) if x.isdigit() else 99):
    print(f"  - Lớp {l}: {by_lop[l]} câu")

  l6 = [q for q in new_bank if q["lop"] == "6"]
  l6_dang = collections.Counter(q["dang_cau_hoi"] for q in l6)
  l6_chuong = collections.Counter(q["chuong"] for q in l6)
  print(f"\nThống kê riêng Vật lý Lớp 6 (Tổng: {len(l6)} câu):")
  print("  Theo 3 dạng bài:")
  for d in ("trac_nghiem", "dung_sai", "tra_loi_ngan"):
    print(f"    - {d}: {l6_dang.get(d, 0)} câu")
  print("  Theo chương:")
  for ch, cnt in sorted(l6_chuong.items(), key=lambda x: -x[1]):
    print(f"    - {ch}: {cnt} câu")

  print(f"\nCảnh báo ảnh đã tự động gỡ ({len(image_warnings)}):")
  for w in image_warnings[:30]:
    print(f"  ! {w}")
  if len(image_warnings) > 30:
    print(f"  ... và {len(image_warnings) - 30} cảnh báo khác.")

  return 0


if __name__ == "__main__":
  raise SystemExit(main())
