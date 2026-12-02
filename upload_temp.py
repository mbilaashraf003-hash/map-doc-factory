import json
import platform
import subprocess
import sys

CURL = "curl.exe" if platform.system() == "Windows" else "curl"


def verify_url(url: str) -> bool:
    if not url or not url.startswith("https://"):
        return False
    try:
        head = subprocess.check_output(
            [CURL, "-sSI", "-A", "Mozilla/5.0", url],
            timeout=20,
        ).decode("utf-8", errors="ignore")
        return (" 200" in head or " 206" in head) and ("video" in head.lower() or "octet-stream" in head.lower())
    except Exception:
        return False


def main():
    if len(sys.argv) < 2:
        print("Usage: python upload_temp.py <path-to-mp4>", file=sys.stderr)
        sys.exit(1)
    mp4_path = sys.argv[1]

    # 1. Try uguu.se (3h auto-expiring, up to 128MB, direct raw video URL)
    try:
        raw = subprocess.check_output([
            CURL, "-sS", "-A", "Mozilla/5.0",
            "-F", f"files[]=@{mp4_path}",
            "https://uguu.se/upload",
        ], timeout=120).decode("utf-8", errors="ignore").strip()
        data = json.loads(raw)
        url = data.get("files", [{}])[0].get("url", "").strip()
        if verify_url(url):
            print(url)
            return
    except Exception:
        pass

    # 2. Try litterbox.catbox.moe (1h auto-expiring, up to 1GB)
    try:
        url = subprocess.check_output([
            CURL, "-sS", "-A", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "-F", "reqtype=fileupload",
            "-F", "time=1h",
            "-F", f"fileToUpload=@{mp4_path}",
            "https://litterbox.catbox.moe/resources/internals/api.php",
        ], timeout=120).decode("utf-8", errors="ignore").strip()
        if verify_url(url):
            print(url)
            return
    except Exception:
        pass

    # 3. Try tmpfile.link
    try:
        raw = subprocess.check_output([
            CURL, "-sS", "-A", "Mozilla/5.0",
            "-F", f"file=@{mp4_path}",
            "https://tmpfile.link/api/upload",
        ], timeout=120).decode("utf-8", errors="ignore").strip()
        data = json.loads(raw)
        url = data.get("downloadLink", "").strip()
        if verify_url(url):
            print(url)
            return
    except Exception:
        pass

    print("All temp upload hosts failed", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()
