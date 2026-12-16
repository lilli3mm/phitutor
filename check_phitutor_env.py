from pathlib import Path
import json
import os

# Xác định thư mục gốc của file script đang chạy
BASE_DIR = Path(__file__).resolve().parent
CWD = Path.cwd().resolve()

print("=" * 64)
print("KIỂM TRA MÔI TRƯỜNG, ĐƯỜNG DẪN & DỮ LIỆU PHITUTOR")
print("=" * 64)
print(f"Thư mục script (BASE_DIR) : {BASE_DIR}")
print(f"Thư mục làm việc (CWD)     : {CWD}")
if BASE_DIR != CWD:
    print("[CẢNH BÁO] CWD khác BASE_DIR. Hãy kiểm tra Working Directory trong PyCharm/Terminal.")

# 1. Kiểm tra các file cốt lõi và file cấu hình riêng tư
required_files = [
    "app.py",
    "rag_engine.py",
    "build_db.py",
    "clean_mmkg.py",
    "mmkg_dataset.json",
    ".env",
    "credentials.json",
]

print("\n--- 1. Kiểm tra tệp tin ---")
for name in required_files:
    p = BASE_DIR / name
    if p.is_file():
        print(f"[OK] {name:<20} -> {p.stat().st_size:,} bytes ({p})")
    else:
        print(f"[THIẾU] {name:<19} -> Không tìm thấy tại {p}")

# 2. Kiểm tra thư mục ChromaDB và file SQLite bên trong
print("\n--- 2. Kiểm tra chroma_db ---")
chroma_dir = BASE_DIR / "chroma_db"
chroma_sqlite = chroma_dir / "chroma.sqlite3"
if chroma_dir.is_dir():
    print(f"[OK] Thư mục chroma_db   -> {chroma_dir}")
    if chroma_sqlite.is_file():
        print(f"[OK] chroma.sqlite3       -> {chroma_sqlite.stat().st_size:,} bytes")
    else:
        print("[CẢNH BÁO] Có thư mục chroma_db nhưng thiếu chroma.sqlite3.")
else:
    print(f"[THIẾU] chroma_db         -> Không tìm thấy tại {chroma_dir}")

# 3. Kiểm tra thư mục ảnh
print("\n--- 3. Kiểm tra thư mục ảnh ---")
img_dirs = [d for d in [BASE_DIR / "images", BASE_DIR / "data_images"] if d.is_dir()]
if img_dirs:
    for img_dir in img_dirs:
        img_files = [
            f for f in img_dir.rglob("*")
            if f.is_file() and f.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
        ]
        print(f"[OK] {img_dir.name:<19} -> {len(img_files)} tệp ảnh ({img_dir})")
else:
    print("[CẢNH BÁO] Không tìm thấy thư mục 'images' hoặc 'data_images' trong BASE_DIR.")

# 4. Kiểm tra biến môi trường (.env)
print("\n--- 4. Kiểm tra biến môi trường (.env) ---")
env_file = BASE_DIR / ".env"
if env_file.is_file():
    try:
        from dotenv import load_dotenv
        load_dotenv(dotenv_path=env_file)
        print("[OK] Đã nạp .env bằng python-dotenv.")
    except ImportError:
        print("[LƯU Ý] Chưa cài python-dotenv; bỏ qua bước tự nạp .env.")

for key in ["GEMINI_API_KEY", "GOOGLE_API_KEY"]:
    status = "Đã có giá trị" if os.getenv(key) else "Chưa thiết lập"
    print(f" - {key}: {status}")


def resolve_linked_image(raw_path: str) -> Path | None:
    """Thử tìm file ảnh liên kết theo đường dẫn tương đối từ BASE_DIR hoặc theo tên file trong thư mục ảnh."""
    if not raw_path or not isinstance(raw_path, str):
        return None
    clean_rel = raw_path.strip().replace("\\", "/")

    # Thử trực tiếp từ BASE_DIR (ví dụ: images/STT0001_anh.png)
    direct = BASE_DIR / clean_rel
    if direct.is_file():
        return direct

    # Thử tìm theo tên file trong các thư mục ảnh hiện có
    filename = Path(clean_rel).name
    for img_dir in img_dirs:
        candidate = img_dir / filename
        if candidate.is_file():
            return candidate
        for matched in img_dir.rglob(filename):
            if matched.is_file():
                return matched
    return None


def extract_image_refs(node: dict) -> list[str]:
    """Lấy danh sách đường dẫn ảnh từ related_images[].src hoặc các khóa ảnh phổ biến."""
    refs = []
    rel_images = node.get("related_images")
    if isinstance(rel_images, list):
        for item in rel_images:
            if isinstance(item, dict) and item.get("src"):
                refs.append(str(item["src"]))
            elif isinstance(item, str) and item.strip():
                refs.append(item.strip())

    for k in ("image", "image_path", "src"):
        val = node.get(k)
        if isinstance(val, str) and val.strip():
            refs.append(val.strip())
    return refs


# 5. Kiểm tra tính hợp lệ của mmkg_dataset.json và ảnh liên kết
print("\n--- 5. Kiểm tra mmkg_dataset.json & ảnh liên kết ---")
dataset_file = BASE_DIR / "mmkg_dataset.json"
if not dataset_file.is_file():
    print("[THIẾU] Không có mmkg_dataset.json để kiểm tra.")
else:
    try:
        with dataset_file.open("r", encoding="utf-8") as f:
            raw_data = json.load(f)
        print("[OK] JSON hợp lệ (parse thành công).")

        if isinstance(raw_data, dict) and isinstance(raw_data.get("nodes"), list):
            nodes = raw_data["nodes"]
        elif isinstance(raw_data, list):
            nodes = raw_data
        else:
            nodes = []
            print("[CẢNH BÁO] Cấu trúc JSON không phải dạng {'nodes': [...]} hoặc list.")

        print(f" - Tổng số mẫu/node: {len(nodes)}")

        missing_id_count = 0
        empty_content_count = 0
        total_img_refs = 0
        missing_img_samples = []

        for idx, node in enumerate(nodes):
            if not isinstance(node, dict):
                continue
            node_id = str(node.get("id") or "").strip()
            if not node_id:
                missing_id_count += 1
                node_id = f"index_{idx}"

            has_text = any(
                str(node.get(field) or "").strip()
                for field in ("title", "theory", "cau_hoi", "question")
            )
            if not has_text:
                empty_content_count += 1

            for img_ref in extract_image_refs(node):
                total_img_refs += 1
                if resolve_linked_image(img_ref) is None:
                    missing_img_samples.append((node_id, img_ref))

        print(f" - Mẫu thiếu 'id'           : {missing_id_count}")
        print(f" - Mẫu thiếu nội dung chính : {empty_content_count}")
        print(f" - Tổng liên kết ảnh kiểm tra: {total_img_refs}")
        print(f" - Liên kết ảnh bị thiếu file: {len(missing_img_samples)}")

        if missing_img_samples:
            print("   [CẢNH BÁO] Một số liên kết ảnh không tìm thấy (hiển thị tối đa 10 mục):")
            for nid, ref in missing_img_samples[:10]:
                print(f"     * [{nid}] -> {ref}")
        elif total_img_refs > 0:
            print("   [OK] 100% đường dẫn ảnh liên kết đều tồn tại.")

    except json.JSONDecodeError as exc:
        print(f"[LỖI] mmkg_dataset.json sai cú pháp JSON: {exc}")
    except Exception as exc:
        print(f"[LỖI] Không thể kiểm tra mmkg_dataset.json: {exc}")

print("=" * 64)