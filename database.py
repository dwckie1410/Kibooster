import copy
import os
import json
import threading
import requests

GIST_ID = os.getenv("GIST_ID")
GITHUB_TOKEN = os.getenv("GITHUB_ID")

HEADERS = {
    "Authorization": f"token {GITHUB_TOKEN}",
    "Accept": "application/vnd.github.v3+json"
} if GITHUB_TOKEN else {}

DEFAULT_DATA = {
    "booster_roles": {},   # { "guild_id": "booster_role_id" }
    "links": {},           # { "guild_id": { "child_role_id": { "user_id": "..." } } }
    "boundary_roles": {},  # { "guild_id": "boundary_role_id" }
    "sticky_plain": {},    # { "channel_id": { ... } }
    "history": {}
}

_db_lock = threading.RLock()
_cache = None
_last_load_ok = False


def _ensure_defaults(data: dict) -> dict:
    """Đảm bảo đủ các key mặc định và luôn đúng kiểu dict."""
    if not isinstance(data, dict):
        data = {}
    for key in DEFAULT_DATA:
        if key not in data or not isinstance(data[key], dict):
            data[key] = {}
    return data


def _fetch_from_gist():
    """Đọc roles.json trực tiếp từ Gist. Trả về dict nếu thành công, None nếu lỗi."""
    global _cache, _last_load_ok

    if not GIST_ID:
        print("[DATABASE] Thiếu GIST_ID trong môi trường!")
        return None

    url = f"https://api.github.com/gists/{GIST_ID}"
    try:
        res = requests.get(url, headers=HEADERS, timeout=10)
        if res.status_code == 200:
            files = res.json().get("files", {})
            if "roles.json" in files:
                content = files["roles.json"].get("content", "")
                if not content.strip():
                    data = copy.deepcopy(DEFAULT_DATA)
                else:
                    parsed = json.loads(content)
                    data = _ensure_defaults(parsed)
                _cache = copy.deepcopy(data)
                _last_load_ok = True
                return data
            else:
                print("[DATABASE] Không tìm thấy file roles.json trong Gist!")
        else:
            print(f"[DATABASE] Lỗi HTTP khi tải Gist: {res.status_code}")
    except Exception as e:
        print(f"[DATABASE] Lỗi khi tải dữ liệu từ Gist: {e}")
    return None


def _patch_to_gist(data: dict) -> bool:
    """Ghi dict lên roles.json trên Gist và cập nhật cache nếu thành công."""
    global _cache

    if not GIST_ID or not GITHUB_TOKEN:
        print("[DATABASE] Thiếu GIST_ID hoặc GITHUB_ID!")
        return False

    clean_data = _ensure_defaults(copy.deepcopy(data))
    url = f"https://api.github.com/gists/{GIST_ID}"
    payload = {
        "files": {
            "roles.json": {
                "content": json.dumps(clean_data, indent=4, ensure_ascii=False)
            }
        }
    }
    try:
        res = requests.patch(url, headers=HEADERS, json=payload, timeout=10)
        if res.status_code == 200:
            _cache = copy.deepcopy(clean_data)
            return True
        print(f"[DATABASE] Lỗi HTTP khi lưu Gist: {res.status_code}")
        return False
    except Exception as e:
        print(f"[DATABASE] Lỗi khi lưu dữ liệu lên Gist: {e}")
        return False


def get_cached_data() -> dict:
    """Lấy bản sao cache dùng chung trong RAM (không gọi HTTP)."""
    with _db_lock:
        if _cache is not None:
            return copy.deepcopy(_cache)
        return copy.deepcopy(DEFAULT_DATA)


def load_data(use_cache: bool = False) -> dict:
    """Tải dữ liệu từ Gist (có khóa luồng và giữ cache cũ khi Gist lỗi)."""
    with _db_lock:
        if use_cache and _cache is not None:
            return copy.deepcopy(_cache)

        fresh = _fetch_from_gist()
        if fresh is not None:
            return copy.deepcopy(fresh)

        if _cache is not None:
            print("[DATABASE] Dùng lại cache cũ do Gist tạm thời không phản hồi.")
            return copy.deepcopy(_cache)

        return copy.deepcopy(DEFAULT_DATA)


def save_data(data: dict, force: bool = False) -> bool:
    """Lưu dữ liệu vào Gist. Chặn ghi đè nếu chưa từng tải thành công từ Gist."""
    with _db_lock:
        if not force and not _last_load_ok:
            print("[DATABASE] Từ chối ghi đè Gist vì chưa từng tải dữ liệu gốc thành công!")
            return False
        return _patch_to_gist(data)


def update_data(mutator) -> tuple[bool, dict]:
    """
    Cập nhật an toàn theo kiểu read-modify-write có khóa luồng:
    Luôn tải dữ liệu mới nhất từ Gist, chỉ chạy hàm `mutator(db)` để sửa phần cần thiết,
    rồi lưu lại để tránh ghi đè chéo giữa các Cog.
    """
    with _db_lock:
        fresh = _fetch_from_gist()
        if fresh is None:
            print("[DATABASE] Hủy update_data vì không tải được dữ liệu mới nhất từ Gist (tránh mất dữ liệu).")
            fallback = copy.deepcopy(_cache) if _cache is not None else copy.deepcopy(DEFAULT_DATA)
            return False, fallback

        mutator(fresh)
        ok = _patch_to_gist(fresh)
        result = copy.deepcopy(_cache) if (ok and _cache is not None) else copy.deepcopy(fresh)
        return ok, result

