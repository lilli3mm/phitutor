from pathlib import Path
import json

BASE_DIR = Path(__file__).resolve().parent
DATASET_PATH = BASE_DIR / "mmkg_dataset.json"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
IMAGE_KEYS = {"src", "image", "image_path", "related_images", "anh_drive", "anh_full_path"}


def find_image_dir(base_dir: Path) -> Path | None:
    """Ưu tiên thư mục images như trên repo, dự phòng data_images."""
    for name in ("images", "data_images"):
        candidate = base_dir / name
        if candidate.is_dir():
            return candidate
    return None


def collect_referenced_names(obj, parent_key: str = "", out_names: set[str] | None = None) -> set[str]:
    """Duyệt cấu trúc JSON để gom tên file ảnh (chuẩn hóa chữ thường) được tham chiếu."""
    if out_names is None:
        out_names = set()

    if isinstance(obj, dict):
        for k, v in obj.items():
            collect_referenced_names(v, parent_key=str(k), out_names=out_names)
    elif isinstance(obj, list):
        for item in obj:
            collect_referenced_names(item, parent_key=parent_key, out_names=out_names)
    elif isinstance(obj, str):
        s = obj.strip()
        if not s:
            return out_names
        normalized_path = s.replace("\\", "/")
        ext = Path(normalized_path).suffix.lower()
        if parent_key in IMAGE_KEYS or ext in IMAGE_EXTS:
            filename = Path(normalized_path).name.strip().lower()
            if Path(filename).suffix.lower() in IMAGE_EXTS:
                out_names.add(filename)

    return out_names


def main() -> None:
    print("=" * 64)
    print("RÀ SOÁT FILE ẢNH THỪA KHÔNG ĐƯỢC THAM CHIẾU TRONG DATASET")
    print("=" * 64)

    if not DATASET_PATH.is_file():
        print(f"[LỖI] Không tìm thấy {DATASET_PATH}")
        return

    img_dir = find_image_dir(BASE_DIR)
    if img_dir is None:
        print(f"[LỖI] Không tìm thấy thư mục 'images' hoặc 'data_images' tại {BASE_DIR}")
        return

    with DATASET_PATH.open("r", encoding="utf-8") as f:
        dataset = json.load(f)

    referenced_names = collect_referenced_names(dataset)

    all_images = sorted(
        p for p in img_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS
    )

    unused_images = [
        p for p in all_images
        if p.name.strip().lower() not in referenced_names
    ]

    total_unused_bytes = sum(p.stat().st_size for p in unused_images)
    total_unused_mb = total_unused_bytes / (1024 * 1024)

    print(f"Thư mục ảnh kiểm tra        : {img_dir}")
    print(f"Tổng số file ảnh trên đĩa   : {len(all_images)}")
    print(f"Số tên ảnh được tham chiếu  : {len(referenced_names)}")
    print(f"Số file ảnh thừa (chưa dùng): {len(unused_images)}")
    print(f"Tổng dung lượng ảnh thừa    : {total_unused_mb:.2f} MB ({total_unused_bytes:,} bytes)")
    print("-" * 64)

    if not unused_images:
        print("[OK] Không có file ảnh thừa nào trong thư mục.")
        return

    for idx, p in enumerate(unused_images, start=1):
        rel_path = p.relative_to(BASE_DIR)
        size_kb = p.stat().st_size / 1024
        print(f"{idx:>4}. {rel_path} ({size_kb:.1f} KB)")

    # Tùy chọn lưu danh sách ra file txt để đối chiếu hoặc xử lý hàng loạt
    report_path = BASE_DIR / "unused_images_report.txt"
    with report_path.open("w", encoding="utf-8") as out:
        for p in unused_images:
            out.write(f"{p.relative_to(BASE_DIR)}\n")
    print("-" * 64)
    print(f"[ĐÃ LƯU] Danh sách đầy đủ được ghi tại: {report_path}")


if __name__ == "__main__":
    main()