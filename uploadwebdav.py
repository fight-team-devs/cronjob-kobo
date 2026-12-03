import io
import os
import sys
import time
import hashlib
from datetime import datetime
import requests
from requests.auth import HTTPBasicAuth
import cloudscraper
from bs4 import BeautifulSoup
from ebooklib import epub
from PIL import Image

# ==============================================================================
# CẤU HÌNH WEBDAV & PROXY (Ưu tiên lấy từ GitHub Secrets / Biến môi trường)
# ==============================================================================
WEBDAV_URL = ""   # Để trống khi đẩy lên GitHub, điền trong GitHub Secrets
WEBDAV_USER = ""  # Để trống khi đẩy lên GitHub, điền trong GitHub Secrets
WEBDAV_PASS = ""  # Để trống khi đẩy lên GitHub, điền trong GitHub Secrets
PROXY_URL = ""    # Định dạng: http://user:pass@ip:port hoặc socks5h://user:pass@ip:port
# ==============================================================================

BASE_URL = "https://voz.vn"
DEFAULT_SLUG = "chuyen-tro-linh-tinhtm.17"
DEFAULT_LIMIT = 10
MAX_PAGES_PER_THREAD = 10

scraper = cloudscraper.create_scraper(
    browser={'browser': 'chrome', 'platform': 'windows', 'desktop': True}
)

# Cấu hình Proxy cho cloudscraper nếu có
active_proxy = os.environ.get("PROXY_URL") or PROXY_URL
if active_proxy:
    scraper.proxies = {
        "http": active_proxy,
        "https": active_proxy,
    }
    print(">>> Đang kết nối qua Proxy...", flush=True)
else:
    print(">>> Đang kết nối trực tiếp (Không dùng Proxy)...", flush=True)

downloaded_images = {}


def resolve_forum_url(user_input):
    clean_input = user_input.strip().strip('/')
    if clean_input.startswith('http'):
        url = clean_input + '/'
        slug = clean_input.split('/')[-1]
    else:
        if clean_input.startswith('f/'):
            clean_input = clean_input[2:]
        slug = clean_input
        url = f"{BASE_URL}/f/{slug}/"
    return url, slug


def normalize_img_url(img_url):
    if not img_url or img_url.startswith('data:'):
        return None
    if img_url.startswith('//'):
        return 'https:' + img_url
    if img_url.startswith('/'):
        return BASE_URL + img_url
    return img_url


def extract_avatar_url(post):
    avatar_img = post.select_one('.message-cell--user .avatar img, .message-avatar img')
    if not avatar_img:
        return None

    raw_url = avatar_img.get('data-src') or avatar_img.get('src')
    if not raw_url and avatar_img.get('srcset'):
        raw_url = avatar_img['srcset'].split(',')[0].strip().split(' ')[0]

    return normalize_img_url(raw_url)


def download_image(img_url, folder="images", min_size=50, max_width=800, quality=75):
    img_url = normalize_img_url(img_url)
    if not img_url:
        return None

    if folder == "images" and (
        'twemoji' in img_url or '/smilies/' in img_url or 'cdn.jsdelivr.net' in img_url
    ):
        return None

    img_hash = hashlib.md5(img_url.encode('utf-8')).hexdigest()
    file_name = f"{folder}/{img_hash}.jpg"

    if file_name in downloaded_images:
        return file_name

    try:
        res = scraper.get(img_url, timeout=15)
        if res.status_code != 200:
            return None

        img = Image.open(io.BytesIO(res.content))
        if img.width < min_size or img.height < min_size:
            return None

        if img.mode in ("RGBA", "P", "LA"):
            background = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "RGBA":
                background.paste(img, mask=img.split()[-1])
            else:
                background.paste(img)
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")

        if img.width > max_width:
            ratio = max_width / float(img.width)
            new_height = int(float(img.height) * ratio)
            img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)

        out_io = io.BytesIO()
        img.save(out_io, format='JPEG', quality=quality, optimize=True)

        downloaded_images[file_name] = out_io.getvalue()
        print(f"     + Đã tải {folder[:-1]}: {file_name}", flush=True)
        return file_name
    except Exception:
        return None


def get_latest_threads(forum_url, limit=DEFAULT_LIMIT, max_allowed_pages=20):
    print(f"Đang tải danh sách {limit} bài viết mới nhất từ: {forum_url}", flush=True)

    forum_name = "VOZ Digest"
    threads = []
    current_page_url = forum_url
    page_index = 1

    while current_page_url and len(threads) < limit:
        try:
            response = scraper.get(current_page_url, timeout=20)
        except Exception as e:
            print(f"[!] Lỗi kết nối tới VOZ (kiểm tra lại Proxy): {e}", flush=True)
            break

        if response.status_code != 200:
            print(f"[!] VOZ trả về mã lỗi HTTP {response.status_code} (có thể Proxy bị Cloudflare chặn).", flush=True)
            break

        soup = BeautifulSoup(response.text, 'html.parser')

        if page_index == 1:
            title_el = soup.select_one('h1.p-title-value')
            forum_name = title_el.text.strip() if title_el else "VOZ Digest"

        thread_items = soup.select('.structItem--thread')
        if not thread_items:
            print("[!] Không tìm thấy danh sách bài viết (HTML trả về không đúng trang VOZ).", flush=True)
            break

        for item in thread_items:
            if 'is-sticky' in item.get('class', []) or item.select_one('.structItem-status--sticky'):
                continue

            page_links = item.select('.structItem-pageJump a')
            if page_links:
                try:
                    last_page = int(page_links[-1].text.strip())
                    if last_page > max_allowed_pages:
                        print(
                            f"  [Bỏ qua] Thớt quá dài ({last_page} trang): "
                            f"{item.select_one('.structItem-title a:last-child').text.strip()}",
                            flush=True
                        )
                        continue
                except ValueError:
                    pass

            title_tag = item.select_one('.structItem-title a:last-child')
            if title_tag:
                title = title_tag.text.strip()
                link = BASE_URL + title_tag['href']
                threads.append({'title': title, 'url': link})

            if len(threads) >= limit:
                break

        if len(threads) < limit:
            next_btn = soup.select_one('a.pageNav-jump--next')
            if next_btn and next_btn.get('href'):
                current_page_url = BASE_URL + next_btn['href']
                page_index += 1
                time.sleep(1.5)
            else:
                current_page_url = None

    return forum_name, threads


def get_thread_content(thread_url):
    current_url = thread_url
    page_num = 1
    all_posts_html = []

    while current_url:
        if MAX_PAGES_PER_THREAD and page_num > MAX_PAGES_PER_THREAD:
            all_posts_html.append(f"<p><i>[Đã dừng tự động ở trang {MAX_PAGES_PER_THREAD}]</i></p>")
            break

        print(f"  -> Đang lấy nội dung trang {page_num}: {current_url}", flush=True)
        try:
            response = scraper.get(current_url, timeout=20)
        except Exception as e:
            print(f"  [!] Lỗi tải trang {page_num}: {e}", flush=True)
            break

        soup = BeautifulSoup(response.text, 'html.parser')

        posts = soup.select('article.message--post')
        if not posts:
            if page_num == 1:
                return "<p>Không thể lấy nội dung bài viết (thớt có thể yêu cầu đăng nhập).</p>"
            break

        for post in posts:
            author = post.get('data-author', 'Ẩn danh')

            avatar_url = extract_avatar_url(post)
            local_avatar_path = download_image(
                avatar_url,
                folder="avatars",
                min_size=24,
                max_width=120,
                quality=70
            ) if avatar_url else None

            avatar_html = (
                f'<img class="avatar" src="{local_avatar_path}" alt="{author}" /> '
                if local_avatar_path else ""
            )

            post_num_tag = post.select_one('.message-attribution-opposite a:last-child')
            post_num = post_num_tag.text.strip() if post_num_tag else ""

            content_div = post.select_one('.bbWrapper')
            if content_div:
                for tag in content_div(['script', 'style', 'button', 'iframe']):
                    tag.decompose()

                for img in content_div.find_all('img'):
                    raw_url = img.get('data-src') or img.get('src')
                    local_img_path = download_image(raw_url, folder="images", min_size=50, max_width=800, quality=75)

                    if local_img_path:
                        img['src'] = local_img_path
                        for attr in ['data-src', 'srcset', 'data-url', 'loading', 'style', 'width', 'height']:
                            if attr in img.attrs:
                                del img[attr]
                    else:
                        img.decompose()

                content_html = str(content_div)
            else:
                content_html = "<p>Bài viết trống.</p>"

            all_posts_html.append(
                f'<div class="post-header">{avatar_html}<b>{post_num} - {author}</b></div>'
                f'{content_html}<hr/>'
            )

        next_btn = soup.select_one('a.pageNav-jump--next')
        if next_btn and next_btn.get('href'):
            current_url = BASE_URL + next_btn['href']
            page_num += 1
            time.sleep(2)
        else:
            current_url = None

    return "".join(all_posts_html)


def create_epub(threads_data, forum_name, filename):
    book = epub.EpubBook()

    book.set_identifier(f'voz-{filename}')
    book.set_title(f'VOZ: {forum_name} ({len(threads_data)} Bài Mới Nhất)')
    book.set_language('vi')
    book.add_author('VOZ Crawler')

    style = '''
    body { font-family: sans-serif; line-height: 1.5; margin: 5%; }
    h1 { font-size: 1.4em; margin-bottom: 0.5em; }
    .post-header { display: flex; align-items: center; gap: 8px; margin-top: 12px; margin-bottom: 6px; }
    img.avatar { width: 32px; height: 32px; border-radius: 50%; object-fit: cover; display: inline-block; margin: 0; }
    img:not(.avatar) { max-width: 100%; height: auto; display: block; margin: 10px auto; }
    blockquote { border-left: 3px solid #666; padding-left: 10px; margin-left: 5px; font-style: italic; }
    '''
    default_css = epub.EpubItem(uid="style_default", file_name="style/default.css", media_type="text/css", content=style)
    book.add_item(default_css)

    for file_name, img_bytes in downloaded_images.items():
        img_item = epub.EpubItem(
            uid=file_name.replace('/', '_').replace('.', '_'),
            file_name=file_name,
            media_type="image/jpeg",
            content=img_bytes
        )
        book.add_item(img_item)

    chapters = []

    for idx, item in enumerate(threads_data, 1):
        c = epub.EpubHtml(title=item['title'], file_name=f'chap_{idx}.xhtml', lang='vi')
        c.content = f"<h1>{item['title']}</h1>{item['content']}"
        c.add_item(default_css)
        book.add_item(c)
        chapters.append(c)

    book.toc = tuple(chapters)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ['nav'] + chapters

    epub.write_epub(filename, book, {})
    print(f"\nHoàn tất! Đã lưu file local tại: {filename}", flush=True)


def upload_to_webdav(local_filepath):
    url = os.environ.get("WEBDAV_URL") or WEBDAV_URL
    user = os.environ.get("WEBDAV_USER") or WEBDAV_USER
    password = os.environ.get("WEBDAV_PASS") or WEBDAV_PASS

    if not url or not user or not password:
        print("[!] Thiếu thông tin WEBDAV_URL / WEBDAV_USER / WEBDAV_PASS!", flush=True)
        return

    filename = os.path.basename(local_filepath)
    target_url = f"{url.rstrip('/')}/{filename}"

    print(f">>> Đang đẩy file lên WebDAV: {target_url} ...", flush=True)
    try:
        with open(local_filepath, "rb") as f:
            res = requests.put(
                target_url,
                data=f,
                auth=HTTPBasicAuth(user, password),
                timeout=60
            )
        if res.status_code in (200, 201, 204):
            print(">>> Upload WebDAV thành công! Hãy mở KOReader kiểm tra nhé.", flush=True)
        else:
            print(f"[!] Lỗi upload WebDAV (HTTP {res.status_code}): {res.text}", flush=True)
    except Exception as e:
        print(f"[!] Lỗi kết nối WebDAV: {e}", flush=True)


if __name__ == "__main__":
    target_input = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SLUG

    try:
        post_limit = int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_LIMIT
    except ValueError:
        print("[!] Số lượng bài không hợp lệ, tự động dùng mặc định 10 bài.", flush=True)
        post_limit = DEFAULT_LIMIT

    target_url, slug_name = resolve_forum_url(target_input)

    forum_title, latest_threads = get_latest_threads(target_url, limit=post_limit)
    print(f"Danh mục: {forum_title} | Đã gom đủ {len(latest_threads)} bài.", flush=True)

    # Nếu không gom được bài nào (do lỗi mạng/Cloudflare) thì dừng luôn, không tạo file epub rỗng
    if not latest_threads:
        print("[!] Dừng chương trình vì không lấy được bài viết nào.", flush=True)
        sys.exit(1)

    for idx, thread in enumerate(latest_threads, 1):
        print(f"\n[{idx}/{len(latest_threads)}] Đang xử lý thớt: {thread['title']}", flush=True)
        thread['content'] = get_thread_content(thread['url'])
        time.sleep(2)

    today_str = datetime.now().strftime("%d-%m-%Y")
    output_filename = f"voz_{slug_name}_{today_str}.epub"
    create_epub(latest_threads, forum_title, output_filename)
    upload_to_webdav(output_filename)
