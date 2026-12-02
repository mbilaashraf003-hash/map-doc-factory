import email.utils
import html
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

FACTORY_DIR = Path(__file__).resolve().parent
FEED_PATH = FACTORY_DIR / "feed.xml"
ITEMS_JSON = FACTORY_DIR / "feed_items.json"


def main():
    if len(sys.argv) < 3:
        print("Usage: python update_rss_feed.py <post_meta.json> <video_https_url>", file=sys.stderr)
        sys.exit(1)

    meta = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    video_url = sys.argv[2].strip()
    now_rfc = email.utils.format_datetime(datetime.now(timezone.utc))
    guid = f"{meta['slug']}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"

    items = []
    if ITEMS_JSON.exists():
        items = json.loads(ITEMS_JSON.read_text(encoding="utf-8"))

    full_text = f"{meta['tiktok_title']}\n\n{meta['tiktok_caption']}"
    items.insert(0, {
        "guid": guid,
        "slug": meta["slug"],
        "title": meta["tiktok_title"],
        "description": full_text,
        "video_url": video_url,
        "pub_date": now_rfc,
    })
    items = items[:30]
    ITEMS_JSON.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")

    # Mark episode posted in topics_queue.json
    q_path = FACTORY_DIR / "topics_queue.json"
    q = json.loads(q_path.read_text(encoding="utf-8"))
    for ep in q:
        if ep["slug"] == meta["slug"]:
            ep["status"] = "posted"
            ep["posted_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            ep["last_video_url"] = video_url
    q_path.write_text(json.dumps(q, indent=2, ensure_ascii=False), encoding="utf-8")

    # Render clean RSS 2.0 XML with <enclosure> for Zapier RSS -> Buffer TikTok
    xml_items = []
    for it in items:
        xml_items.append(
            f"""    <item>
      <guid isPermaLink="false">{html.escape(it['guid'])}</guid>
      <title>{html.escape(it['title'])}</title>
      <description>{html.escape(it['description'])}</description>
      <link>{html.escape(it['video_url'])}</link>
      <enclosure url="{html.escape(it['video_url'])}" type="video/mp4" />
      <pubDate>{html.escape(it['pub_date'])}</pubDate>
    </item>"""
        )

    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Daily TikTok Map Documentaries</title>
    <link>https://github.com</link>
    <description>Automated 9:16 English Map Animation Documentaries</description>
    <lastBuildDate>{now_rfc}</lastBuildDate>
{chr(10).join(xml_items)}
  </channel>
</rss>
"""
    FEED_PATH.write_text(rss, encoding="utf-8")
    print(f"Updated feed.xml with {meta['slug']} -> {video_url}")


if __name__ == "__main__":
    main()
