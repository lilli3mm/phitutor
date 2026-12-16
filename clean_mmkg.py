import json
import re
import shutil
from pathlib import Path

DATASET_PATH = Path("mmkg_dataset.json")
BACKUP_PATH = Path("mmkg_dataset.backup.json")

# Các trường kỹ thuật tuyệt đối không đụng vào để tránh hỏng ID hoặc gãy link ảnh
PROTECTED_KEYS = {"id", "expected_id", "src", "url", "image", "image_path", "grade"}


def clean_text(text: str, is_chapter: bool = False) -> str:
    s = str(text)

    # 1. Thay cụm liệt kê bộ sách trong ngoặc thành trung lập
    s = re.sub(
        r"\(\s*(?:chương trình\s+(?:chuẩn\s+)?)?"
        r"(?:Cánh Diều|Kết nối tri thức(?:\s+với cuộc sống)?|Chân trời sáng tạo)"
        r"(?:\s*[,;/]\s*(?:Cánh Diều|Kết nối tri thức(?:\s+với cuộc sống)?|Chân trời sáng tạo))*\s*\)",
        "(chương trình phổ thông)",
        s,
        flags=re.IGNORECASE,
    )

    # 2. Gỡ nhãn nguồn SGK & tên bộ sách trong chú thích ảnh (caption / desc)
    s = re.sub(r"Hình gốc SGK\s*[·\-:]\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(
        r"SGK\s*(?:Vật\s*Lý|Khoa\s*học\s*tự\s*nhiên)\s*(?:lớp\s*)?\d*\s*"
        r"(?:Cánh Diều|CD|Kết nối tri thức(?:\s+với cuộc sống)?|KNTT|Chân trời sáng tạo|CTST)?\s*"
        r"(?:\(Trang\s*\d+\))?",
        "",
        s,
        flags=re.IGNORECASE,
    )

    # 3. Xóa tên 3 bộ sách nếu xuất hiện lẻ trong nội dung lý thuyết / câu hỏi
    s = re.sub(
        r"\b(?:bộ sách\s+)?(?:Cánh Diều|Kết nối tri thức(?:\s+với cuộc sống)?|Chân trời sáng tạo)\b",
        "",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r"(?<=\blớp\s\d)\s+CD\b|\bCD\s*(?=\(Trang)", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\(Trang\s*\d+\)", "", s, flags=re.IGNORECASE)

    # 4. Đồng bộ "Chủ đề X" -> "Chương X" nếu là trường chapter
    if is_chapter:
        s = re.sub(r"^Chủ đề\s*", "Chương ", s, flags=re.IGNORECASE)

    # 5. Dọn dấu câu thừa và khoảng trắng kép sau khi xóa
    s = re.sub(r"\(\s*[,;·\-]*\s*\)", "", s)
    s = re.sub(r"\(\s*[,;·\-]+\s*", "(", s)
    s = re.sub(r"\s*[,;·\-]+\s*\)", ")", s)
    s = re.sub(r"\s{2,}", " ", s)
    s = re.sub(r"^[\s·\-:,]+|[\s·\-:,]+$", "", s)
    return s.strip()


def walk_and_clean(obj, parent_key: str = "", stats: dict = None):
    if isinstance(obj, dict):
        return {
            k: (v if k in PROTECTED_KEYS else walk_and_clean(v, k, stats))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [walk_and_clean(item, parent_key, stats) for item in obj]
    if isinstance(obj, str):
        cleaned = clean_text(obj, is_chapter=(parent_key == "chapter"))
        if cleaned != obj and stats is not None:
            stats["changed"] += 1
        return cleaned
    return obj


def main():
    if not DATASET_PATH.exists():
        print("Không tìm thấy mmkg_dataset.json trong thư mục hiện tại.")
        return

    # Tạo bản sao lưu trước khi ghi đè
    shutil.copy2(DATASET_PATH, BACKUP_PATH)
    print(f"Đã tạo bản sao lưu an toàn tại: {BACKUP_PATH}")

    with DATASET_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)

    stats = {"changed": 0}
    cleaned_data = walk_and_clean(data, stats=stats)

    with DATASET_PATH.open("w", encoding="utf-8") as f:
        json.dump(cleaned_data, f, ensure_ascii=False, indent=2)

    print(f"Hoàn tất! Đã làm sạch {stats['changed']} trường văn bản trong {DATASET_PATH}.")


if __name__ == "__main__":
    main()