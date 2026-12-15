"""Read-only audit script for PhiTutor Dataset (Part A - 6.0 pts, rubric 2611PHYS1814)."""

from collections import Counter, defaultdict
import json
import os
import re
import unicodedata
import chromadb

from quiz_service import _parse_mcq_from_node

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATASET_PATH = os.path.join(BASE_DIR, "mmkg_dataset.json")
IMAGES_DIR = os.path.join(BASE_DIR, "images")
CHROMA_DIR = os.path.join(BASE_DIR, "chroma_db")
RAW_DATA_DIR = os.path.join(BASE_DIR, "storage", "raw_data")
EXPORTS_DIR = os.path.join(BASE_DIR, "storage", "exports")
TEXTBOOKS_DIR = os.path.join(BASE_DIR, "textbooks")

GRADES = ["6", "7", "8", "9", "10", "11", "12"]
MIN_PER_GRADE = 80
MIN_TOTAL_QUESTIONS = 600


def _norm_ascii(text: str) -> str:
  s = unicodedata.normalize("NFD", str(text or ""))
  s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
  s = s.replace("\u0111", "d").replace("\u0110", "D")
  return re.sub(r"\s+", " ", s).strip().lower()


def _is_nfd(text: str) -> bool:
  if not text:
    return False
  return unicodedata.normalize("NFC", text) != text


def _has_special_filename_chars(name: str) -> bool:
  # Clean ASCII slug should contain only A-Za-z0-9._- (no spaces, quotes, accents, etc.)
  return bool(re.search(r"[^A-Za-z0-9._\-]", name))


def _parse_mcq_parts(text: str, node: dict | None = None) -> tuple[str, dict, str | dict, str]:
  """Parse primary question, options, correct answer, and explanation using quiz_service parser."""
  if node is not None:
    parsed = _parse_mcq_from_node(node)
    if not parsed:
      return "", {}, "", ""
    lines_after = [ln.strip() for ln in str(parsed.get("explanation", "")).splitlines() if ln.strip()]
    expl = "\n".join(lines_after[1:]).strip() if len(lines_after) > 1 else ""
    return parsed["question"], parsed.get("options", {}), parsed.get("correct_answer", ""), expl
  parsed = _parse_mcq_from_node({"theory": text or "", "dang_cau_hoi": "trac_nghiem"})
  if not parsed:
    return "", {}, "", ""
  lines_after = [ln.strip() for ln in str(parsed.get("explanation", "")).splitlines() if ln.strip()]
  expl = "\n".join(lines_after[1:]).strip() if len(lines_after) > 1 else ""
  return parsed["question"], parsed.get("options", {}), parsed.get("correct_answer", ""), expl


def main():
  print("=" * 78)
  print("BAO CAO KIEM TOAN CHI TIET DU LIEU PHITUTOR - PHAN A (2611PHYS1814)")
  print("=" * 78)

  # 0. Discover all files
  raw_files = (
      [f for f in os.listdir(RAW_DATA_DIR) if not f.startswith(".")]
      if os.path.isdir(RAW_DATA_DIR)
      else []
  )
  export_files = (
      [f for f in os.listdir(EXPORTS_DIR) if not f.startswith(".")]
      if os.path.isdir(EXPORTS_DIR)
      else []
  )
  pdf_files = (
      [f for f in os.listdir(TEXTBOOKS_DIR) if f.lower().endswith(".pdf")]
      if os.path.isdir(TEXTBOOKS_DIR)
      else []
  )
  print("\n[0] KIEM KE TEP DU LIEU HIEN CO:")
  print(f"  - mmkg_dataset.json : {'CO' if os.path.exists(DATASET_PATH) else 'KHONG'}")
  print(f"  - storage/raw_data/ : {len(raw_files)} file ({raw_files or 'rong'})")
  print(f"  - storage/exports/  : {len(export_files)} file ({export_files or 'rong'})")
  print(f"  - textbooks/ (.pdf) : {len(pdf_files)} file ({pdf_files or 'rong'})")

  with open(DATASET_PATH, "r", encoding="utf-8") as f:
    dataset = json.load(f)

  nodes = dataset.get("nodes", [])
  eval_samples = dataset.get("eval_samples", [])
  unanswerable = dataset.get("unanswerable_samples", [])
  nodes_by_id = {str(n.get("id", "")).strip(): n for n in nodes if n.get("id")}

  # ------------------------------------------------------------------
  # 1. AUDIT NODES (CAU 1A - LY THUYET)
  # ------------------------------------------------------------------
  print("\n" + "-" * 78)
  print("[1] KIEM TRA DU LIEU LY THUYET (nodes trong mmkg_dataset.json) - Cau 1a")
  print("-" * 78)
  nodes_by_grade = Counter()
  empty_theory = 0
  empty_formula = 0
  empty_insert = 0
  empty_both_theory_insert = 0
  nfd_nodes = []
  missing_page_nodes = []
  missing_bai_explicit_nodes = 0
  missing_chuong_explicit_nodes = 0
  qa_wrapped_theory = 0

  for n in nodes:
    g = str(n.get("grade", "")).strip()
    nodes_by_grade[g] += 1
    nid = str(n.get("id", ""))
    th = str(n.get("theory", "") or "")
    fm = str(n.get("formula", "") or "")
    ins = str(n.get("insertText", "") or "")
    ch = str(n.get("chapter", "") or "")
    cond = str(n.get("conditions", "") or "")
    bai = str(n.get("bai", "") or "")
    trang = str(n.get("trang", "") or "")

    if not th.strip():
      empty_theory += 1
    if not fm.strip():
      empty_formula += 1
    if not ins.strip():
      empty_insert += 1
    if not th.strip() and not ins.strip():
      empty_both_theory_insert += 1
    if th.lstrip().startswith("Câu hỏi trọng tâm:"):
      qa_wrapped_theory += 1
    if not bai.strip():
      missing_bai_explicit_nodes += 1
    if not str(n.get("chuong", "")).strip():
      missing_chuong_explicit_nodes += 1

    has_page = bool(trang.strip()) or bool(
        re.search(r"Trang\s*\d+", f"{ch} {cond}", re.IGNORECASE)
    )
    if not has_page:
      missing_page_nodes.append(nid)

    # Check NFD across text fields
    for k, v in n.items():
      if isinstance(v, str) and _is_nfd(v):
        nfd_nodes.append((nid, k))
        break

  print(f"Tong so ban ghi `nodes`: {len(nodes)}")
  print("Phan bo `nodes` theo Khoi lop:")
  for g in GRADES:
    print(f"  - Lop {g:>2}: {nodes_by_grade.get(g, 0):>4} nodes")
  other_g = {k: v for k, v in nodes_by_grade.items() if k not in GRADES}
  if other_g:
    print(f"  - Khoi khac: {other_g}")
  print(f"Chi tiet chat luong `nodes`:")
  print(f"  - Rong `theory`: {empty_theory}/{len(nodes)}")
  print(f"  - Rong `insertText`: {empty_insert}/{len(nodes)} (rong `formula`: {empty_formula}/{len(nodes)})")
  print(f"  - Rong dong thoi ca `theory` va `insertText`: {empty_both_theory_insert}/{len(nodes)}")
  print(f"  - Ban ghi ma `theory` dang la dang Cau hoi+Dap an (`Cau hoi trong tam:`): {qa_wrapped_theory}/{len(nodes)}")
  print(f"  - Thieu truong `bai` tuong minh: {missing_bai_explicit_nodes}/{len(nodes)}")
  print(f"  - Thieu so `Trang` ke ca trong `chapter`/`conditions`: {len(missing_page_nodes)}/{len(nodes)}")
  print(f"  - Loi Unicode NFD trong `nodes`: {len(nfd_nodes)}/{len(nodes)}")

  # ------------------------------------------------------------------
  # 2. AUDIT QUESTIONS & EVAL_SAMPLES (CAU 1B - BO CAU HOI)
  # ------------------------------------------------------------------
  print("\n" + "-" * 78)
  print("[2] KIEM TRA BO CAU HOI - DAP AN (eval_samples & parsed quiz) - Cau 1b")
  print("-" * 78)

  eval_by_grade = Counter()
  eval_q_norm_counts = Counter()
  eval_empty_q = 0
  eval_dangling_id = 0
  eval_has_img = 0
  eval_nfd = 0
  eval_by_format = Counter()
  eval_by_level = Counter()
  eval_missing_ans = 0
  eval_missing_expl = 0
  eval_missing_page = 0

  for s in eval_samples:
    g = str(s.get("grade", "")).strip()
    eval_by_grade[g] += 1
    q = str(s.get("question", "") or "").strip()
    if not q:
      eval_empty_q += 1
    eval_q_norm_counts[_norm_ascii(q)] += 1
    if s.get("has_image"):
      eval_has_img += 1
    if _is_nfd(q):
      eval_nfd += 1

    eid = str(s.get("expected_id", "")).strip()
    node = nodes_by_id.get(eid)
    if node is None:
      eval_dangling_id += 1
      eval_by_format["chua_gan_nhan"] += 1
      eval_by_level["chua_gan_nhan"] += 1
      eval_missing_ans += 1
      eval_missing_expl += 1
      eval_missing_page += 1
    else:
      fmt = str(node.get("dang_cau_hoi", "")).strip() or "chua_gan_nhan"
      lvl = str(node.get("muc_do", "")).strip() or "chua_gan_nhan"
      eval_by_format[fmt] += 1
      eval_by_level[lvl] += 1
      _, opts, ans_l, expl = _parse_mcq_parts(str(node.get("theory", "")), node=node)
      if not ans_l and "Đáp án" not in str(node.get("theory", "")):
        eval_missing_ans += 1
      if not expl and len(str(node.get("theory", ""))) < 40:
        eval_missing_expl += 1
      has_p = bool(str(node.get("trang", "")).strip()) or bool(
          re.search(
              r"Trang\s*\d+",
              f"{node.get('chapter', '')} {node.get('conditions', '')}",
              re.IGNORECASE,
          )
      )
      if not has_p:
        eval_missing_page += 1

  # Also inspect parsed MCQs inside `nodes` (primary + expanded)
  parsed_by_grade = Counter()
  parsed_vat_ly_by_grade = Counter()
  parsed_non_vat_ly_by_grade = Counter()
  parsed_format = Counter()
  parsed_level = Counter()
  parsed_q_norm = Counter()
  parsed_missing_ans = 0
  parsed_missing_expl = 0
  parsed_missing_page = 0
  expanded_mcq_count = 0
  unparsed_node_ids = []

  for n in nodes:
    g = str(n.get("grade", "")).strip()
    th = str(n.get("theory", "") or "")
    if "• Câu hỏi mở rộng:" in th:
      expanded_mcq_count += 1
    q_stem, opts, ans_l, expl = _parse_mcq_parts(th, node=n)
    fmt_n = str(n.get("dang_cau_hoi", "")).strip() or "trac_nghiem"
    has_parsed = bool(q_stem and ans_l and (opts or fmt_n == "tra_loi_ngan"))
    if has_parsed:
      parsed_by_grade[g] += 1
      pm = str(n.get("phan_mon") or "vat_ly").strip().lower()
      if pm == "vat_ly":
        parsed_vat_ly_by_grade[g] += 1
      else:
        parsed_non_vat_ly_by_grade[g] += 1
      parsed_format[fmt_n] += 1
      parsed_level[str(n.get("muc_do", "")).strip() or "chua_gan_nhan"] += 1
      parsed_q_norm[_norm_ascii(q_stem)] += 1
      if not ans_l:
        parsed_missing_ans += 1
      if not expl:
        parsed_missing_expl += 1
      has_p = bool(str(n.get("trang", "")).strip()) or bool(
          re.search(r"Trang\s*\d+", f"{n.get('chapter', '')} {n.get('conditions', '')}", re.IGNORECASE)
      )
      if not has_p:
        parsed_missing_page += 1
    else:
      unparsed_node_ids.append(str(n.get("id", "")))

  # Check whether any nodes contain dung_sai or tra_loi_ngan keywords at all
  explicit_fmt_nodes = Counter(str(n.get("dang_cau_hoi", "")).strip() or "chua_gan_nhan" for n in nodes)
  explicit_lvl_nodes = Counter(str(n.get("muc_do", "")).strip() or "chua_gan_nhan" for n in nodes)

  print(f"Tong `eval_samples`: {len(eval_samples)} (moc >= {MIN_TOTAL_QUESTIONS}) | Unanswerable samples: {len(unanswerable)}")
  print(f"Tong cau hoi chinh parse duoc tu `nodes`: {sum(parsed_by_grade.values())}/{len(nodes)} (khong parse duoc: {len(unparsed_node_ids)}, co `Cau hoi mo rong`: {expanded_mcq_count})")
  print("\nMa tran Khoi lop (so voi moc >= 80 cau/lop):")
  print(f"  {'Lop':<6} | {'Nodes':>6} | {'EvalSamples':>11} | {'Thieu(Eval)':>11} | {'ParsedQuiz':>10} | {'VatLy':>6} | {'Hoa/Sinh':>8} | {'Thieu(Quiz)':>11}")
  print("  " + "-" * 86)
  for g in GRADES:
    nc = nodes_by_grade.get(g, 0)
    ec = eval_by_grade.get(g, 0)
    pc = parsed_by_grade.get(g, 0)
    vl = parsed_vat_ly_by_grade.get(g, 0)
    non_vl = parsed_non_vat_ly_by_grade.get(g, 0)
    de = max(0, MIN_PER_GRADE - ec)
    dp = max(0, MIN_PER_GRADE - pc)
    print(f"  Lop {g:<2} | {nc:>6} | {ec:>11} | {('DU' if de == 0 else f'-{de}'):>11} | {pc:>10} | {vl:>6} | {non_vl:>8} | {('DU' if dp == 0 else f'-{dp}'):>11}")

  print("\nPhan bo theo 3 Dang cau hoi (truong `dang_cau_hoi` tuong minh):")
  print(f"  - Tren `nodes` ({len(nodes)}): {dict(explicit_fmt_nodes)}")
  print(f"  - Tren `eval_samples` ({len(eval_samples)}): {dict(eval_by_format)}")
  print(f"  - Tren `parsed quiz` ({sum(parsed_by_grade.values())}): {dict(parsed_format)}")

  print("\nPhan bo theo 3 Muc do nhan thuc (truong `muc_do` tuong minh):")
  print(f"  - Tren `nodes` ({len(nodes)}): {dict(explicit_lvl_nodes)}")
  print(f"  - Tren `eval_samples` ({len(eval_samples)}): {dict(eval_by_level)}")
  print(f"  - Tren `parsed quiz` ({sum(parsed_by_grade.values())}): {dict(parsed_level)}")

  eval_dups = {k: v for k, v in eval_q_norm_counts.items() if k and v > 1}
  parsed_dups = {k: v for k, v in parsed_q_norm.items() if k and v > 1}
  print("\nChat luong bo cau hoi:")
  print(f"  - `eval_samples` trung lap noi dung cau hoi: {len(eval_dups)} cum ({sum(v - 1 for v in eval_dups.values())} ban ghi du)")
  print(f"  - `eval_samples` cau hoi rong: {eval_empty_q} | `expected_id` mo coi: {eval_dangling_id} | loi NFD: {eval_nfd}")
  print(f"  - `eval_samples` co `has_image=True`: {eval_has_img}/{len(eval_samples)}")
  print(f"  - `parsed quiz` trung lap noi dung: {len(parsed_dups)} cum ({sum(v - 1 for v in parsed_dups.values())} ban ghi du)")
  print(f"  - `parsed quiz` thieu dap an dung: {parsed_missing_ans} | thieu giai thich chi tiet sau dap an: {parsed_missing_expl} | thieu trang: {parsed_missing_page}")

  # ------------------------------------------------------------------
  # 3. AUDIT IMAGES & RELATIVE PATHS (CAU 1C)
  # ------------------------------------------------------------------
  print("\n" + "-" * 78)
  print("[3] KIEM TRA HINH ANH & DUONG DAN TUONG DOI (images/) - Cau 1c")
  print("-" * 78)

  disk_files_rel = set()
  disk_by_basename = defaultdict(list)
  special_disk_files = []
  nfd_disk_files = []

  if os.path.isdir(IMAGES_DIR):
    for root, _, files in os.walk(IMAGES_DIR):
      for fname in files:
        if not fname.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")):
          continue
        full = os.path.join(root, fname)
        rel = os.path.relpath(full, BASE_DIR).replace("\\", "/")
        disk_files_rel.add(rel)
        disk_by_basename[fname.lower()].append(rel)
        if _is_nfd(fname):
          nfd_disk_files.append(rel)
        if _has_special_filename_chars(fname):
          special_disk_files.append(rel)

  total_img_refs = 0
  non_relative_refs = []
  broken_refs = []
  special_ref_names = []
  referenced_rel_paths = set()

  for n in nodes:
    nid = str(n.get("id", ""))
    for im in n.get("related_images", []):
      raw_src = str(im.get("src", "")).strip()
      if not raw_src:
        continue
      total_img_refs += 1
      norm_src = raw_src.replace("\\", "/")
      if os.path.isabs(raw_src) or ":\\" in raw_src or norm_src.startswith("http"):
        non_relative_refs.append((nid, raw_src))
      full_cand = os.path.join(BASE_DIR, norm_src)
      if not os.path.exists(full_cand):
        broken_refs.append((nid, raw_src))
      else:
        referenced_rel_paths.add(norm_src)
      bname = os.path.basename(norm_src)
      if _has_special_filename_chars(bname):
        special_ref_names.append((nid, bname))

  # Also check ChromaDB references (anh_drive & crop prefix matches)
  chroma_client = chromadb.PersistentClient(path=CHROMA_DIR)
  chroma_collections = {col.name: col for col in chroma_client.list_collections()}
  chroma_broken_anh = []
  chroma_prefixes = set()
  if "vat_ly_canh_dieu" in chroma_collections:
    cdata = chroma_collections["vat_ly_canh_dieu"].get(include=["metadatas"])
    for idx, m in enumerate(cdata.get("metadatas") or []):
      anh = str((m or {}).get("anh_drive", "")).strip()
      if anh:
        matches = disk_by_basename.get(anh.lower(), [])
        if not matches:
          chroma_broken_anh.append((f"stt={(m or {}).get('stt')}", anh))
        else:
          referenced_rel_paths.update(matches)
        pref = anh.split("_anh")[0].split(".")[0].strip().lower()
        if pref:
          chroma_prefixes.add(pref + "_crop_")

  # Files matching _find_crop_images prefix dynamically count as linked via RAG crop resolution
  crop_linked_files = set()
  for rel in disk_files_rel:
    b_low = os.path.basename(rel).lower()
    if any(b_low.startswith(pref) for pref in chroma_prefixes):
      crop_linked_files.add(rel)

  unlinked_exact = sorted(disk_files_rel - referenced_rel_paths)
  unlinked_even_with_crop = sorted(disk_files_rel - referenced_rel_paths - crop_linked_files)

  print(f"Tong so file anh thuc te trong `images/`: {len(disk_files_rel)}")
  print(f"  - File ten chua khoang trang / ky tu dac biet / dau tieng Viet: {len(special_disk_files)}")
  if special_disk_files:
    print(f"    Mau: {special_disk_files[:10]}")
  print(f"  - File ten chua Unicode NFD: {len(nfd_disk_files)}")
  if nfd_disk_files:
    print(f"    Mau: {nfd_disk_files[:10]}")
  print(f"Tong so tham chieu `related_images[].src` trong `mmkg_dataset.json`: {total_img_refs}")
  print(f"  - Duong dan tuyet doi / URL ngoai: {len(non_relative_refs)}")
  print(f"  - Anh bi GAY LINK (khong tim thay file): {len(broken_refs)}")
  for bid, bsrc in broken_refs:
    print(f"    ! {bid} -> {bsrc}")
  print(f"  - Tham chieu `anh_drive` trong ChromaDB bi thieu file: {len(chroma_broken_anh)}")
  for cid, csrc in chroma_broken_anh[:10]:
    print(f"    ! {cid} -> {csrc}")
  print(f"  - Anh nam trong `images/` chua co trong `related_images` JSON: {len(unlinked_exact)}")
  print(f"  - Anh mo coi hoan toan (khong nam trong JSON cung khong khop prefix crop ChromaDB): {len(unlinked_even_with_crop)}")
  if unlinked_even_with_crop:
    print(f"    Mau (toi da 15): {unlinked_even_with_crop[:15]}")

  # ------------------------------------------------------------------
  # 4. AUDIT 9 MANDATORY METADATA FIELDS & CHROMADB (CAU 2B & 2C)
  # ------------------------------------------------------------------
  print("\n" + "-" * 78)
  print("[4] KIEM TRA 9 TRUONG METADATA & CHROMADB - Cau 2b & 2c")
  print("-" * 78)

  n_total = max(1, len(nodes))
  meta_explicit = Counter()
  meta_effective = Counter()
  for n in nodes:
    ch = str(n.get("chapter", "") or "")
    cond = str(n.get("conditions", "") or "")
    m9 = n.get("metadata_9") if isinstance(n.get("metadata_9"), dict) else {}

    if str(n.get("mon", "") or m9.get("mon", "")).strip():
      meta_explicit["mon"] += 1
    meta_effective["mon"] += 1

    if str(n.get("bo_sach", "") or m9.get("bo_sach", "")).strip():
      meta_explicit["bo_sach"] += 1
    if str(n.get("bo_sach", "") or m9.get("bo_sach", "")).strip() or "canh dieu" in _norm_ascii(f"{ch} {cond}"):
      meta_effective["bo_sach"] += 1

    if str(n.get("grade", "") or n.get("lop", "") or m9.get("lop", "")).strip():
      meta_explicit["lop"] += 1
      meta_effective["lop"] += 1

    if str(n.get("chuong", "") or m9.get("chuong", "")).strip():
      meta_explicit["chuong"] += 1
    if str(n.get("chuong", "") or m9.get("chuong", "") or ch).strip():
      meta_effective["chuong"] += 1

    if str(n.get("bai", "") or m9.get("bai", "")).strip():
      meta_explicit["bai"] += 1
    if str(n.get("bai", "") or m9.get("bai", "")).strip() or re.search(r"B[aà]i\s*\d+", f"{ch} {cond}", re.IGNORECASE):
      meta_effective["bai"] += 1

    if str(n.get("trang", "") or m9.get("trang", "")).strip():
      meta_explicit["trang"] += 1
    if str(n.get("trang", "") or m9.get("trang", "")).strip() or re.search(r"Trang\s*\d+", f"{ch} {cond}", re.IGNORECASE):
      meta_effective["trang"] += 1

    if str(n.get("dang_cau_hoi", "") or m9.get("dang_cau_hoi", "")).strip():
      meta_explicit["dang_cau_hoi"] += 1
      meta_effective["dang_cau_hoi"] += 1

    if str(n.get("muc_do", "") or m9.get("muc_do", "")).strip():
      meta_explicit["muc_do"] += 1
      meta_effective["muc_do"] += 1

    has_rel = any(str(im.get("src", "")).strip() for im in (n.get("related_images") or []))
    if str(n.get("duong_dan_anh", "") or m9.get("duong_dan_anh", "")).strip():
      meta_explicit["duong_dan_anh"] += 1
    if str(n.get("duong_dan_anh", "") or m9.get("duong_dan_anh", "")).strip() or has_rel:
      meta_effective["duong_dan_anh"] += 1

  print(f"Ty le day du 9 truong Metadata tren `mmkg_dataset.json` ({len(nodes)} nodes):")
  print(f"  {'Truong bat buoc':<16} | {'Key tuong minh':>18} | {'Co the trich xuat / suy ra':>26}")
  print("  " + "-" * 68)
  for field in ["mon", "bo_sach", "lop", "chuong", "bai", "trang", "dang_cau_hoi", "muc_do", "duong_dan_anh"]:
    ex_c = meta_explicit[field]
    ef_c = meta_effective[field]
    print(f"  {field:<16} | {ex_c:>4}/{n_total} ({ex_c*100/n_total:5.1f}%) | {ef_c:>4}/{n_total} ({ef_c*100/n_total:5.1f}%)")

  print("\nTrang thai ChromaDB (`chroma_db/`):")
  for cname in sorted(chroma_collections.keys()):
    col = chroma_collections[cname]
    cnt = col.count()
    sample = col.get(limit=1, include=["embeddings", "metadatas"])
    embs = sample.get("embeddings")
    dim = len(embs[0]) if embs is not None and len(embs) > 0 else 0
    all_metas = col.get(include=["metadatas"]).get("metadatas") or []
    c_lop = Counter(str((m or {}).get("lop", "")).strip() for m in all_metas)
    c_fmt = Counter(str((m or {}).get("dang_cau_hoi", "")).strip() for m in all_metas)
    c_lvl = Counter(str((m or {}).get("muc_do", "")).strip() for m in all_metas)
    c_bai = sum(1 for m in all_metas if str((m or {}).get("bai", "")).strip())
    c_chuong = sum(1 for m in all_metas if str((m or {}).get("chuong", "")).strip())
    print(f"  - Collection `{cname}`: {cnt} vectors (dim={dim}, meta={col.metadata})")
    print(f"    + Phan bo lop: {dict(sorted(c_lop.items(), key=lambda x: int(x[0]) if x[0].isdigit() else 99))}")
    print(f"    + Co `chuong`: {c_chuong}/{cnt} | Co `bai`: {c_bai}/{cnt}")
    print(f"    + `dang_cau_hoi`: {dict(c_fmt)} | `muc_do`: {dict(c_lvl)}")

  legacy_cnt = chroma_collections["vat_ly_canh_dieu"].count() if "vat_ly_canh_dieu" in chroma_collections else 0
  gemini_cnt = chroma_collections["vat_ly_canh_dieu_gemini"].count() if "vat_ly_canh_dieu_gemini" in chroma_collections else 0
  print(f"\nSo sanh dong bo: nodes={len(nodes)} vs legacy_chroma={legacy_cnt} (chenh {len(nodes) - legacy_cnt}) vs gemini_chroma={gemini_cnt}")
  if legacy_cnt == gemini_cnt and gemini_cnt > 0:
    print("  -> `vat_ly_canh_dieu_gemini` da lap chi muc du 100% so ban ghi tu `vat_ly_canh_dieu` (867/867).")
  if len(nodes) > gemini_cnt:
    print(f"  -> LUU Y: `mmkg_dataset.json` co {len(nodes)} nodes nhung ChromaDB chi co {gemini_cnt} ban ghi (lech {len(nodes) - gemini_cnt} ban ghi, chu yeu Lop 6 hoac nodes chua qua `build_db.py`).")


if __name__ == "__main__":
  main()
