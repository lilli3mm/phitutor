from pathlib import Path
import shutil

BASE_DIR = Path(__file__).resolve().parent
REPORT_PATH = BASE_DIR / "unused_images_report.txt"
BACKUP_DIR = BASE_DIR / "_unused_backup"
LOG_PATH = BACKUP_DIR / "moved_images_log.txt"


def main() -> None:
    print("=" * 64)
    print("DI CHUYỂN ẢNH THỪA SANG THƯ MỤC DỰ PHÒNG (_unused_backup)")
    print("=" * 64)

    if not REPORT_PATH.is_file():
        print(f"[LỖI] Không tìm thấy file báo cáo: {REPORT_PATH}")
        print("Hãy chạy find_unused_images.py trước để tạo unused_images_report.txt.")
        return

    lines = [
        line.strip()
        for line in REPORT_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]

    if not lines:
        print("[OK] Danh sách trong unused_images_report.txt đang trống, không có gì để chuyển.")
        return

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    moved_records = []
    missing_count = 0
    error_count = 0

    for rel_str in lines:
        rel_path = Path(rel_str)
        src_path = (BASE_DIR / rel_path).resolve()

        # Chặn đường dẫn thoát ra ngoài BASE_DIR để đảm bảo an toàn
        if BASE_DIR not in src_path.parents:
            print(f"[BỎ QUA] Đường dẫn không hợp lệ: {rel_str}")
            error_count += 1
            continue

        if not src_path.is_file():
            print(f"[KHÔNG TÌM THẤY] {rel_str} (có thể đã được chuyển trước đó)")
            missing_count += 1
            continue

        dest_path = BACKUP_DIR / rel_path
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        # Nếu file đích đã tồn tại trong _unused_backup, thêm hậu tố tránh ghi đè
        if dest_path.exists():
            stem, suffix = dest_path.stem, dest_path.suffix
            counter = 1
            while True:
                candidate = dest_path.with_name(f"{stem}_{counter}{suffix}")
                if not candidate.exists():
                    dest_path = candidate
                    break
                counter += 1

        try:
            shutil.move(str(src_path), str(dest_path))
            moved_records.append((rel_path, dest_path.relative_to(BASE_DIR)))
        except Exception as exc:
            print(f"[LỖI] Không thể chuyển {rel_str}: {exc}")
            error_count += 1

    if moved_records:
        with LOG_PATH.open("a", encoding="utf-8") as log_f:
            for src_rel, dst_rel in moved_records:
                log_f.write(f"{src_rel}  -->  {dst_rel}\n")

    print(f"Đã chuyển thành công : {len(moved_records)} file")
    print(f"Không tìm thấy nguồn  : {missing_count} file")
    print(f"Lỗi / bỏ qua          : {error_count} file")
    print(f"Thư mục dự phòng      : {BACKUP_DIR}")
    if moved_records:
        print(f"Nhật ký di chuyển     : {LOG_PATH}")
    print("=" * 64)


if __name__ == "__main__":
    main()