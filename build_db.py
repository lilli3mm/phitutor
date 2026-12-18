import argparse
import json
import os
import re
import chromadb
from dotenv import load_dotenv
import pandas as pd
from rag_engine import (
    DB_PATH,
    GEMINI_COLLECTION_NAME,
    LEGACY_COLLECTION_NAME,
    ensure_gemini_collection,
)

load_dotenv()

CREDENTIALS_FILE = "credentials.json"
SPREADSHEET_ID = "19MY4g5go_teUsAoDkdwVAhnCDO_xBZXHhjcTetw9sLI"
SHEET_NAME = "LỚP DU"
RAW_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "storage", "raw_data")
LOCAL_IMAGE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "images")
DRIVE_BASE_DIR = (
    r"G:\.shortcut-targets-by-id\1EPoK0US3UVE8XU9k-hNT8txDK8ca3eKd\KHAI PHÁ"
    r" DỮ LIỆU "
)
IMAGE_DIR = (
    LOCAL_IMAGE_DIR
    if os.path.exists(LOCAL_IMAGE_DIR)
    else os.path.join(DRIVE_BASE_DIR, "Image")
)


def _scan_image_map() -> dict[str, str]:
  image_map = {}
  for root, _, files in os.walk(IMAGE_DIR):
    for f in files:
      if f.lower().endswith((".png", ".jpg", ".jpeg")):
        image_map[f.strip().lower()] = os.path.join(root, f)
  return image_map


def _load_source_dataframe() -> pd.DataFrame:
  # Prefer local Excel/CSV files in storage/raw_data/ when present
  if os.path.exists(RAW_DATA_DIR):
    for fname in sorted(os.listdir(RAW_DATA_DIR)):
      fpath = os.path.join(RAW_DATA_DIR, fname)
      if fname.lower().endswith((".xlsx", ".xls")):
        print(f"Đang đọc dữ liệu từ file local: {fpath}")
        return pd.read_excel(fpath, dtype=str).fillna("")
      if fname.lower().endswith(".csv"):
        print(f"Đang đọc dữ liệu từ file CSV local: {fpath}")
        return pd.read_csv(fpath, dtype=str).fillna("")

  import gspread

  print(f"Đang đọc dữ liệu từ Google Sheets ({SHEET_NAME})...")
  gc = gspread.service_account(filename=CREDENTIALS_FILE)
  sh = gc.open_by_key(SPREADSHEET_ID)
  worksheet = sh.worksheet(SHEET_NAME)
  rows = worksheet.get_all_values(value_render_option="FORMATTED_VALUE")
  return pd.DataFrame(rows[1:], columns=rows[0]).fillna("")


def _build_legacy_from_json(dataset_path: str = "mmkg_dataset.json") -> tuple[list[str], list[dict], list[str]]:
  """Build ChromaDB documents, metadatas, and IDs directly from normalized mmkg_dataset.json."""
  with open(dataset_path, "r", encoding="utf-8") as f:
    payload = json.load(f)
  nodes = payload.get("nodes", [])
  base_dir = os.path.dirname(os.path.abspath(__file__))

  documents, metadatas, ids = [], [], []
  for idx, node in enumerate(nodes):
    nid = str(node.get("id", f"node_{idx}")).strip()
    m_stt = re.search(r"STT0*(\d+)", nid, re.IGNORECASE)
    stt = m_stt.group(1) if m_stt else nid
    lop = str(node.get("grade", node.get("lop", ""))).strip()
    mon = str(node.get("mon", "")).strip() or (
        "Khoa học tự nhiên" if lop in ("6", "7", "8", "9") else "Vật lí"
    )
    bo_sach = str(node.get("bo_sach", "Cánh Diều")).strip() or "Cánh Diều"
    chuong = str(node.get("chuong") or node.get("chapter") or "").strip()
    bai = str(node.get("bai", "")).strip()
    trang = str(node.get("trang", "")).strip()
    muc_do = str(node.get("muc_do", "")).strip()
    dang_cau_hoi = str(node.get("dang_cau_hoi", "")).strip()
    title = str(node.get("title", "")).strip()
    theory = str(node.get("theory", "")).strip()
    formula = str(node.get("formula", "")).strip()
    conditions = str(node.get("conditions", "")).strip()
    concepts = node.get("concepts") or []
    chu_de = ", ".join(str(c).strip() for c in concepts if str(c).strip()) or chuong
    nguon = conditions or f"SGK {mon} lớp {lop} {bo_sach}" + (f" (Trang {trang})" if trang else "")

    duong_dan_anh = str(node.get("duong_dan_anh", "")).strip().replace("\\", "/")
    if not duong_dan_anh:
      for im in node.get("related_images") or []:
        if isinstance(im, dict) and im.get("src"):
          duong_dan_anh = str(im.get("src", "")).strip().replace("\\", "/")
          break
    anh_drive = os.path.basename(duong_dan_anh) if duong_dan_anh else ""
    anh_full_path = (
        os.path.join(base_dir, duong_dan_anh)
        if duong_dan_anh and os.path.exists(os.path.join(base_dir, duong_dan_anh))
        else ""
    )

    # Split MCQ parts if applicable
    cau_hoi = title
    phuong_an = ""
    dap_an_dung = ""
    giai_thich = ""
    if dang_cau_hoi != "ly_thuyet" and "Đáp án" in theory:
      parts = re.split(r"\n\s*Đáp án(?:\s*&\s*Kiến thức chuẩn SGK)?\s*:\s*", theory, maxsplit=1)
      if len(parts) == 2:
        q_part, ans_part = parts[0].strip(), parts[1].strip()
        m_a = re.search(r"(?:^|\n|\s)A[.\s]", q_part)
        if m_a:
          cau_hoi = re.sub(r"^Câu hỏi trọng tâm:\s*", "", q_part[:m_a.start()].strip()).strip() or title
          phuong_an = q_part[m_a.start():].strip()
        ans_lines = ans_part.splitlines()
        dap_an_dung = ans_lines[0].strip() if ans_lines else ""
        giai_thich = ans_part

    doc_text = f"Lớp {lop} - {chuong} - {bai} (Trang {trang}): {title} {theory} {formula}".strip()
    documents.append(doc_text)
    ids.append(nid)
    metadatas.append({
        "mmkg_id": nid,
        "stt": stt,
        "mon": mon,
        "phan_mon": str(node.get("phan_mon") or "vat_ly").strip(),
        "bo_sach": bo_sach,
        "lop": lop,
        "chuong": chuong,
        "bai": bai,
        "trang": trang,
        "muc_do": muc_do,
        "dang_cau_hoi": dang_cau_hoi,
        "chu_de": chu_de,
        "nguon": nguon,
        "cau_hoi": cau_hoi,
        "phuong_an": phuong_an,
        "dap_an_dung": dap_an_dung,
        "giai_thich": giai_thich,
        "duong_dan_anh": duong_dan_anh,
        "anh_drive": anh_drive,
        "anh_full_path": anh_full_path,
        "vung_crop": "",
        "tri_thuc": theory,
        "formula": formula,
    })
  return documents, metadatas, ids


def build_vector_database(
    sync_gemini_only: bool = False,
    force: bool = False,
    from_json: bool = False,
):
  if sync_gemini_only and not from_json:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
      raise RuntimeError("Thiếu GEMINI_API_KEY trong môi trường để tạo vector gemini-embedding-001.")
    dataset_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mmkg_dataset.json")
    if os.path.exists(dataset_path):
      docs_j, metas_j, ids_j = _build_legacy_from_json(dataset_path)
      if ids_j:
        c_client = chromadb.PersistentClient(path=DB_PATH)
        l_col = c_client.get_or_create_collection(name=LEGACY_COLLECTION_NAME)
        # Xóa sạch bản ghi stt_* cũ để chỉ giữ đúng các nút chuẩn L*_STT* từ mmkg_dataset.json
        old_stt = [i for i in (l_col.get(include=[]).get("ids") or []) if str(i).startswith("stt_")]
        for i in range(0, len(old_stt), 500):
          l_col.delete(ids=old_stt[i : i + 500])
        try:
          g_col_old = c_client.get_collection(name=GEMINI_COLLECTION_NAME)
          g_stt = [i for i in (g_col_old.get(include=[]).get("ids") or []) if str(i).startswith("stt_")]
          for i in range(0, len(g_stt), 500):
            g_col_old.delete(ids=g_stt[i : i + 500])
        except Exception:
          pass
        for i in range(0, len(ids_j), 200):
          l_col.upsert(
              ids=ids_j[i : i + 200],
              documents=docs_j[i : i + 200],
              metadatas=metas_j[i : i + 200],
          )
    col = ensure_gemini_collection(api_key=api_key, force_rebuild=force, batch_size=100)
    count = col.count() if col is not None else 0
    print(f"Đã đồng bộ collection '{GEMINI_COLLECTION_NAME}' gồm {count} bản ghi.")
    return

  has_raw = os.path.exists(RAW_DATA_DIR) and any(
      fn.lower().endswith((".xlsx", ".xls", ".csv")) for fn in os.listdir(RAW_DATA_DIR)
  )
  use_json = from_json or (not has_raw and not os.path.exists(CREDENTIALS_FILE))

  if use_json:
    dataset_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mmkg_dataset.json")
    print(f"Đang nạp dữ liệu chuẩn hóa từ {dataset_path}...")
    documents, metadatas, ids = _build_legacy_from_json(dataset_path)
  else:
    print("Đang quét thư mục ảnh SGK...")
    image_map = _scan_image_map()
    df = _load_source_dataframe()

    df_valid = df[
        (df["Câu hỏi"].astype(str).str.strip() != "")
        & (df["Đáp án đúng"].astype(str).str.strip() != "")
    ]
    documents, metadatas, ids = [], [], []
    for idx, row in df_valid.iterrows():
      stt = str(row.get("STT", idx)).strip()
      lop = str(row.get("Lớp", "")).strip()
      chuong = str(row.get("Chương", row.get("chuong", ""))).strip()
      bai = str(row.get("Bài", row.get("bai", ""))).strip()
      muc_do = str(row.get("Mức độ", row.get("muc_do", ""))).strip()
      dang_cau_hoi = str(row.get("Dạng câu hỏi", row.get("dang_cau_hoi", ""))).strip()
      chu_de = str(row.get("Chủ đề", "")).strip()
      nguon = str(row.get("Nguồn", "")).strip()
      cau_hoi = str(row.get("Câu hỏi", "")).strip()
      phuong_an = str(row.get("Các phương án", "")).strip()
      dap_an = str(row.get("Đáp án đúng", "")).strip()
      giai_thich = str(row.get("Giải thích", "")).strip()
      anh_drive = str(row.get("Ảnh chính trên Drive", "")).strip()
      vung_crop = str(row.get("Vùng crop", "")).strip()
      tri_thuc = str(row.get("Tri thức SGK", "")).strip()

      anh_full_path = image_map.get(anh_drive.lower(), "")
      doc_text = f"Lớp {lop} - {chu_de}: {cau_hoi} {phuong_an} {tri_thuc}"

      documents.append(doc_text)
      ids.append(f"stt_{stt}_{idx}")
      metadatas.append({
          "stt": stt,
          "lop": lop,
          "chuong": chuong,
          "bai": bai,
          "muc_do": muc_do,
          "dang_cau_hoi": dang_cau_hoi,
          "chu_de": chu_de,
          "nguon": nguon,
          "cau_hoi": cau_hoi,
          "phuong_an": phuong_an,
          "dap_an_dung": dap_an,
          "giai_thich": giai_thich,
          "anh_drive": anh_drive,
          "anh_full_path": anh_full_path,
          "vung_crop": vung_crop,
          "tri_thuc": tri_thuc,
      })

  client = chromadb.PersistentClient(path=DB_PATH)
  try:
    client.delete_collection(LEGACY_COLLECTION_NAME)
  except Exception:
    pass

  collection = client.create_collection(name=LEGACY_COLLECTION_NAME)
  batch_sz = 200
  for i in range(0, len(ids), batch_sz):
    collection.add(
        documents=documents[i : i + batch_sz],
        metadatas=metadatas[i : i + batch_sz],
        ids=ids[i : i + batch_sz],
    )
  print(f"ĐỒNG BỘ THÀNH CÔNG! Đã nạp {len(ids)} bản ghi vào '{DB_PATH}' ({LEGACY_COLLECTION_NAME}).")

  api_key = os.getenv("GEMINI_API_KEY", "").strip()
  if api_key:
    try:
      gcol = ensure_gemini_collection(api_key=api_key, force_rebuild=force, batch_size=100)
      if gcol is not None:
        print(f"Đã lập chỉ mục vector gemini-embedding-001: {gcol.count()} bản ghi.")
    except Exception as exc:
      print(f"CẢNH BÁO: Chưa thể hoàn tất đồng bộ Gemini Embedding ngay lúc này ({exc}). Bạn có thể chạy lại `python build_db.py --sync-gemini` sau.")


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description="Build PhiTutor ChromaDB collections.")
  parser.add_argument(
      "--sync-gemini",
      action="store_true",
      help="Đồng bộ trực tiếp từ vat_ly_canh_dieu sang vat_ly_canh_dieu_gemini bằng gemini-embedding-001.",
  )
  parser.add_argument(
      "--from-json",
      action="store_true",
      help="Nạp trực tiếp từ mmkg_dataset.json vào vat_ly_canh_dieu và đồng bộ Gemini.",
  )
  parser.add_argument(
      "--force",
      action="store_true",
      help="Xóa và tạo lại toàn bộ vat_ly_canh_dieu_gemini từ đầu thay vì tiếp tục phần còn thiếu.",
  )
  args = parser.parse_args()
  build_vector_database(
      sync_gemini_only=args.sync_gemini,
      force=args.force,
      from_json=args.from_json,
  )
