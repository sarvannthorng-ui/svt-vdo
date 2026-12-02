"""
SVT-VDO Downloader v2.0 - Local Web Server Backend
High-performance multithreaded backend connecting web UI to yt-dlp and ffmpeg.
"""

import os
import sys
import json
import uuid
import time
import shutil
import urllib.parse
import threading
import subprocess
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

# Set app directories
if getattr(sys, 'frozen', False):
    APP_DIR = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(sys.executable)))
    EXE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    EXE_DIR = APP_DIR

WEB_DIR = os.path.join(APP_DIR, 'web')
DOWNLOAD_DIR = os.path.join(os.path.expanduser('~'), 'Downloads', 'SVT-VDO')
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# Locate FFmpeg
def get_ffmpeg_dir():
    found = shutil.which('ffmpeg')
    if found:
        return os.path.dirname(found)
    local_root = os.path.join(EXE_DIR, 'ffmpeg')
    if not os.path.isdir(local_root):
        local_root = os.path.join(APP_DIR, 'ffmpeg')
    if os.path.isdir(local_root):
        for root, _dirs, files in os.walk(local_root):
            if 'ffmpeg.exe' in files or 'ffmpeg' in files:
                return root
    return None

FFMPEG_DIR = get_ffmpeg_dir()
if FFMPEG_DIR and FFMPEG_DIR not in os.environ.get('PATH', ''):
    os.environ['PATH'] = FFMPEG_DIR + os.pathsep + os.environ.get('PATH', '')

def get_cookies_file():
    tmp_dir = '/tmp' if os.path.isdir('/tmp') else APP_DIR
    writable_cookies = os.path.join(tmp_dir, 'yt_cookies.txt')
    env_cookies = os.environ.get('YOUTUBE_COOKIES', '').strip()
    if env_cookies:
        if not os.path.isfile(writable_cookies) or os.path.getsize(writable_cookies) == 0:
            try:
                with open(writable_cookies, 'w', encoding='utf-8') as f:
                    f.write(env_cookies.replace('\\n', '\n'))
            except Exception:
                return None
        return writable_cookies
    for candidate in (
        '/etc/secrets/cookies.txt',
        '/etc/secrets/www.youtube.com_cookies.txt',
        os.path.join(EXE_DIR, 'cookies.txt'),
        os.path.join(APP_DIR, 'cookies.txt'),
    ):
        if os.path.isfile(candidate) and os.path.getsize(candidate) > 0:
            if candidate.startswith('/etc/secrets/'):
                try:
                    if not os.path.isfile(writable_cookies) or os.path.getmtime(candidate) > os.path.getmtime(writable_cookies):
                        shutil.copy2(candidate, writable_cookies)
                    return writable_cookies
                except Exception:
                    return candidate
            return candidate
    return None

def build_ydl_opts(extra=None):
    opts = {
        'quiet': True,
        'no_warnings': True,
        'source_address': '0.0.0.0',
        'geo_bypass': True,
        'nocheckcertificate': True,
        'remote_components': ['ejs:github'],
    }
    if FFMPEG_DIR:
        opts['ffmpeg_location'] = FFMPEG_DIR
    proxy_url = os.environ.get('PROXY_URL', '').strip()
    if proxy_url:
        opts['proxy'] = proxy_url
    cookies_file = get_cookies_file()
    if cookies_file:
        opts['cookiefile'] = cookies_file
    else:
        opts['extractor_args'] = {'youtube': {'player_client': ['visionos', 'android']}}
    if extra:
        opts.update(extra)
    return opts

# Import yt_dlp
try:
    import yt_dlp
except ImportError:
    yt_dlp = None

def get_local_ip():
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return '127.0.0.1'

# In-memory download tasks tracker
TASKS = {}
TASKS_LOCK = threading.Lock()

def format_bytes(b):
    if not b:
        return '0 B'
    for u in ['B', 'KB', 'MB', 'GB', 'TB']:
        if b < 1024:
            return f"{b:.1f} {u}"
        b /= 1024
    return f"{b:.1f} PB"

def format_eta(s):
    if not s or s < 0:
        return '00:00'
    m, sec = divmod(int(s), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"

class SVTRequestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=WEB_DIR, **kwargs)

    def _set_cors_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')

    def do_OPTIONS(self):
        self.send_response(200)
        self._set_cors_headers()
        self.end_headers()

    def do_HEAD(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.startswith('/downloads/'):
            self._serve_download(is_head=True)
            return
        super().do_HEAD()

    def _serve_download(self, is_head=False):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        filename = urllib.parse.unquote(path[len('/downloads/'):])
        file_path = os.path.join(DOWNLOAD_DIR, filename)
        if not (os.path.exists(file_path) and os.path.isfile(file_path)):
            self.send_error(404, 'File not found')
            return

        file_size = os.path.getsize(file_path)
        ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
        content_types = {
            'mp4': 'video/mp4',
            'm4v': 'video/mp4',
            'mov': 'video/quicktime',
            'webm': 'video/webm',
            'mkv': 'video/x-matroska',
            'mp3': 'audio/mpeg',
            'm4a': 'audio/mp4',
            'aac': 'audio/aac',
            'wav': 'audio/wav',
            'flac': 'audio/flac',
            'ogg': 'audio/ogg',
            'opus': 'audio/opus',
            'jpg': 'image/jpeg',
            'jpeg': 'image/jpeg',
            'png': 'image/png',
            'webp': 'image/webp'
        }
        content_type = content_types.get(ext, 'application/octet-stream')

        # Handle HTTP Range (Crucial for iOS Safari, Readdle Documents, AVPlayer, Android)
        range_header = self.headers.get('Range')
        start = 0
        end = file_size - 1
        status_code = 200

        if range_header and range_header.startswith('bytes='):
            try:
                ranges = range_header[6:].strip().split(',')[0].strip()
                if '-' in ranges:
                    r_start, r_end = ranges.split('-', 1)
                    if r_start:
                        start = int(r_start)
                    if r_end:
                        end = int(r_end)
                if start <= end and start < file_size:
                    status_code = 206
                    end = min(end, file_size - 1)
                else:
                    self.send_response(416)
                    self._set_cors_headers()
                    self.send_header('Content-Range', f'bytes */{file_size}')
                    self.end_headers()
                    return
            except Exception:
                start = 0
                end = file_size - 1
                status_code = 200

        chunk_length = end - start + 1
        self.send_response(status_code)
        self._set_cors_headers()
        self.send_header('Content-Type', content_type)
        self.send_header('Accept-Ranges', 'bytes')

        if status_code == 206:
            self.send_header('Content-Range', f'bytes {start}-{end}/{file_size}')
        self.send_header('Content-Length', str(chunk_length))

        ascii_fallback = "media" + ('.' + ext if ext else '')
        encoded_fn = urllib.parse.quote(filename, safe='')
        disp_mode = 'attachment' if query.get('dl', [''])[0] == '1' else 'inline'
        self.send_header('Content-Disposition', f"{disp_mode}; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded_fn}")
        self.end_headers()

        if is_head:
            return

        try:
            with open(file_path, 'rb') as f_in:
                f_in.seek(start)
                bytes_left = chunk_length
                buf_size = 64 * 1024
                while bytes_left > 0:
                    read_len = min(buf_size, bytes_left)
                    chunk = f_in.read(read_len)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    bytes_left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, data, status_code=200):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status_code)
        self._set_cors_headers()
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        content_len = int(self.headers.get('Content-Length', 0))
        if content_len == 0:
            return {}
        post_data = self.rfile.read(content_len).decode('utf-8')
        try:
            return json.loads(post_data)
        except Exception:
            return {}

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        # API: Status
        if path == '/api/status':
            local_ip = get_local_ip()
            port = self.server.server_port
            cookies_path = get_cookies_file()
            self._send_json({
                'status': 'ok',
                'version': '2.4.2',
                'ytdlp': yt_dlp is not None,
                'ytdlp_version': getattr(yt_dlp.version, '__version__', '') if yt_dlp else '',
                'ffmpeg': FFMPEG_DIR is not None,
                'deno': shutil.which('deno') is not None,
                'cookies': cookies_path is not None,
                'cookies_path': cookies_path or '',
                'proxy': bool(os.environ.get('PROXY_URL', '').strip()),
                'download_dir': DOWNLOAD_DIR,
                'local_ip': local_ip,
                'port': port,
                'mobile_url': f'http://{local_ip}:{port}'
            })
            return

        # API: Download Progress
        if path == '/api/progress':
            query = urllib.parse.parse_qs(parsed.query)
            task_id = query.get('id', [''])[0]
            with TASKS_LOCK:
                task = TASKS.get(task_id)
            if task:
                self._send_json(task)
            else:
                self._send_json({'status': 'not_found', 'error': 'Task ID not found'}, 404)
            return

        # API: List Downloaded Files
        if path == '/api/files':
            files_list = []
            if os.path.exists(DOWNLOAD_DIR):
                for f in sorted(os.listdir(DOWNLOAD_DIR), key=lambda x: os.path.getmtime(os.path.join(DOWNLOAD_DIR, x)), reverse=True):
                    full = os.path.join(DOWNLOAD_DIR, f)
                    if os.path.isfile(full):
                        size = os.path.getsize(full)
                        mtime = os.path.getmtime(full)
                        files_list.append({
                            'name': f,
                            'size': format_bytes(size),
                            'bytes': size,
                            'date': time.strftime('%Y-%m-%d %H:%M', time.localtime(mtime)),
                            'url': f'/downloads/{urllib.parse.quote(f)}'
                        })
            self._send_json({'files': files_list, 'download_dir': DOWNLOAD_DIR})
            return

        # Serve files from DOWNLOAD_DIR at /downloads/<filename>
        if path.startswith('/downloads/'):
            self._serve_download(is_head=False)
            return

        # Default: serve static web assets
        super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        # API: Fetch Video Info
        if path == '/api/info':
            data = self._read_json()
            url = data.get('url', '').strip()
            if not url:
                self._send_json({'error': 'URL is required'}, 400)
                return
            if not yt_dlp:
                self._send_json({'error': 'yt-dlp is not installed'}, 500)
                return

            def extract_info():
                logs = []
                class YtLogger:
                    def debug(self, msg): pass
                    def warning(self, msg): logs.append(str(msg))
                    def error(self, msg): logs.append(str(msg))
                try:
                    ydl_opts = build_ydl_opts({'skip_download': True, 'no_warnings': False, 'logger': YtLogger()})
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        info = ydl.extract_info(url, download=False)
                        
                    duration_s = info.get('duration')
                    dur_str = format_eta(duration_s) if duration_s else '--:--'
                    
                    formats = []
                    for f in info.get('formats', []):
                        if f.get('vcodec') != 'none' or f.get('acodec') != 'none':
                            res = f.get('resolution') or f.get('format_note') or ''
                            ext = f.get('ext')
                            fmt_id = f.get('format_id')
                            if res and res not in formats:
                                formats.append(res)
                    
                    return {
                        'status': 'ok',
                        'title': info.get('title', 'Unknown Title'),
                        'thumbnail': info.get('thumbnail', ''),
                        'duration': dur_str,
                        'uploader': info.get('uploader', 'Unknown Creator'),
                        'view_count': info.get('view_count', 0),
                        'source': info.get('extractor_key', 'Detected Source')
                    }
                except Exception as e:
                    return {'status': 'error', 'error': str(e), 'warnings': logs[-5:]}

            result = extract_info()
            self._send_json(result, 200 if result.get('status') == 'ok' else 500)
            return

        # API: Upload File from Local Machine/Phone
        if path == '/api/upload':
            try:
                query = urllib.parse.parse_qs(parsed.query)
                filename = query.get('filename', [''])[0]
                if not filename:
                    filename = self.headers.get('X-Filename', '')
                if not filename:
                    filename = f'upload_{int(time.time())}.mp4'
                filename = urllib.parse.unquote(filename)
                filename = os.path.basename(filename)
                dest = os.path.join(DOWNLOAD_DIR, filename)

                content_len = int(self.headers.get('Content-Length', 0))
                bytes_left = content_len
                buf_size = 64 * 1024
                with open(dest, 'wb') as f_out:
                    while bytes_left > 0:
                        chunk = self.rfile.read(min(buf_size, bytes_left))
                        if not chunk:
                            break
                        f_out.write(chunk)
                        bytes_left -= len(chunk)

                self._send_json({'status': 'ok', 'filename': filename, 'url': f'/downloads/{urllib.parse.quote(filename)}'})
            except Exception as e:
                self._send_json({'status': 'error', 'error': str(e)}, 500)
            return

        # API: Start Download
        if path == '/api/download':
            data = self._read_json()
            url = data.get('url', '').strip()
            fmt = data.get('format', 'mp4').lower()
            quality = data.get('quality', 'best').lower()

            if not url:
                self._send_json({'error': 'URL is required'}, 400)
                return
            if not yt_dlp:
                self._send_json({'error': 'yt-dlp is not installed'}, 500)
                return

            task_id = str(uuid.uuid4())
            with TASKS_LOCK:
                TASKS[task_id] = {
                    'task_id': task_id,
                    'status': 'starting',
                    'percent': 0.0,
                    'speed': '--',
                    'eta': '--',
                    'filename': '',
                    'file_url': '',
                    'error': None
                }

            def run_download():
                try:
                    def hook(d):
                        with TASKS_LOCK:
                            if task_id not in TASKS:
                                return
                            if d['status'] == 'downloading':
                                total = d.get('total_bytes') or d.get('total_bytes_estimate') or 1
                                downloaded = d.get('downloaded_bytes', 0)
                                percent = round((downloaded / total) * 100, 1) if total > 0 else 0.0
                                speed_val = d.get('speed')
                                speed_str = f"{format_bytes(speed_val)}/s" if speed_val else '--/s'
                                eta_val = d.get('eta')
                                eta_str = format_eta(eta_val) if eta_val else '--'

                                TASKS[task_id].update({
                                    'status': 'downloading',
                                    'percent': percent,
                                    'speed': speed_str,
                                    'eta': eta_str,
                                    'filename': os.path.basename(d.get('filename', ''))
                                })
                            elif d['status'] == 'finished':
                                final_fn = os.path.basename(d.get('filename', ''))
                                TASKS[task_id].update({
                                    'status': 'finished',
                                    'percent': 100.0,
                                    'speed': 'Done',
                                    'eta': '00:00',
                                    'filename': final_fn,
                                    'file_url': f"/downloads/{urllib.parse.quote(final_fn)}"
                                })

                    # Format selectors
                    out_tmpl = os.path.join(DOWNLOAD_DIR, '%(title)s.%(ext)s')
                    ydl_opts = build_ydl_opts({
                        'outtmpl': out_tmpl,
                        'progress_hooks': [hook],
                    })

                    if fmt in ['mp3', 'm4a', 'wav']:
                        ydl_opts['format'] = 'bestaudio/best'
                        ydl_opts['postprocessors'] = [{
                            'key': 'FFmpegExtractAudio',
                            'preferredcodec': fmt,
                            'preferredquality': '192',
                        }]
                    else:
                        # Video format
                        if quality == '4k':
                            ydl_opts['format'] = 'bestvideo*[height<=2160]+bestaudio/best[height<=2160]/18/best[ext=mp4]/best'
                        elif quality == '1080p':
                            ydl_opts['format'] = 'bestvideo*[height<=1080]+bestaudio/best[height<=1080]/18/best[ext=mp4]/best'
                        elif quality == '720p':
                            ydl_opts['format'] = 'bestvideo*[height<=720]+bestaudio/best[height<=720]/18/best[ext=mp4]/best'
                        elif quality == '480p':
                            ydl_opts['format'] = 'bestvideo*[height<=480]+bestaudio/best[height<=480]/18/best[ext=mp4]/best'
                        else:
                            ydl_opts['format'] = '18/bestvideo*+bestaudio/best[ext=mp4]/best'
                        
                        ydl_opts['merge_output_format'] = fmt if fmt in ['mp4', 'mkv'] else 'mp4'

                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        ydl.download([url])

                    with TASKS_LOCK:
                        if TASKS[task_id]['status'] != 'finished':
                            TASKS[task_id]['status'] = 'finished'
                            TASKS[task_id]['percent'] = 100.0

                except Exception as e:
                    with TASKS_LOCK:
                        TASKS[task_id]['status'] = 'error'
                        TASKS[task_id]['error'] = str(e)

            thread = threading.Thread(target=run_download, daemon=True)
            thread.start()
            self._send_json({'task_id': task_id, 'status': 'started'})
            return

        # API: Open Folder
        if path == '/api/open_folder':
            try:
                if os.name == 'nt':
                    subprocess.Popen(['explorer', os.path.normpath(DOWNLOAD_DIR)])
                self._send_json({'status': 'ok', 'path': DOWNLOAD_DIR})
            except Exception as e:
                self._send_json({'status': 'error', 'error': str(e)}, 500)
            return

        # API: Delete Single File
        if path == '/api/delete_file':
            data = self._read_json()
            filename = data.get('filename')
            if not filename:
                self._send_json({'error': 'Filename is required'}, 400)
                return
            target = os.path.join(DOWNLOAD_DIR, filename)
            if os.path.exists(target) and os.path.isfile(target):
                try:
                    os.remove(target)
                    self._send_json({'status': 'ok', 'deleted': filename})
                except Exception as e:
                    self._send_json({'status': 'error', 'error': str(e)}, 500)
            else:
                self._send_json({'error': 'File not found'}, 404)
            return

        # API: Clear All Files
        if path == '/api/clear_all':
            try:
                deleted_count = 0
                if os.path.exists(DOWNLOAD_DIR):
                    for f in os.listdir(DOWNLOAD_DIR):
                        fp = os.path.join(DOWNLOAD_DIR, f)
                        if os.path.isfile(fp):
                            os.remove(fp)
                            deleted_count += 1
                self._send_json({'status': 'ok', 'deleted_count': deleted_count})
            except Exception as e:
                self._send_json({'status': 'error', 'error': str(e)}, 500)
            return

        # API: Cut/Trim Video
        if path == '/api/trim':
            data = self._read_json()
            filename = data.get('filename')
            mode = data.get('mode', 'trim')
            start = data.get('start', '00:00:00')
            end = data.get('end', '')

            if not filename:
                self._send_json({'error': 'Filename is required'}, 400)
                return

            # Check if filename is in DOWNLOAD_DIR or absolute path
            src_file = os.path.join(DOWNLOAD_DIR, filename) if not os.path.isabs(filename) else filename
            if not os.path.exists(src_file):
                # Search by basename in DOWNLOAD_DIR
                found = False
                for f in os.listdir(DOWNLOAD_DIR):
                    if f.lower() == os.path.basename(filename).lower():
                        src_file = os.path.join(DOWNLOAD_DIR, f)
                        found = True
                        break
                if not found:
                    self._send_json({'error': f'File not found: {filename}'}, 404)
                    return

            base, ext = os.path.splitext(os.path.basename(src_file))
            ffmpeg_bin = os.path.join(FFMPEG_DIR, 'ffmpeg.exe') if FFMPEG_DIR else 'ffmpeg'

            try:
                if mode == 'split':
                    # Split into 2 files at split_time (stored in start)
                    out_1 = os.path.join(DOWNLOAD_DIR, f"{base}_part1{ext}")
                    out_2 = os.path.join(DOWNLOAD_DIR, f"{base}_part2{ext}")
                    cmd1 = [ffmpeg_bin, '-y', '-i', src_file, '-t', start, '-c', 'copy', out_1]
                    cmd2 = [ffmpeg_bin, '-y', '-ss', start, '-i', src_file, '-c', 'copy', out_2]
                    subprocess.run(cmd1, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
                    subprocess.run(cmd2, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
                    self._send_json({
                        'status': 'ok',
                        'mode': 'split',
                        'files': [
                            {'name': os.path.basename(out_1), 'url': f"/downloads/{urllib.parse.quote(os.path.basename(out_1))}"},
                            {'name': os.path.basename(out_2), 'url': f"/downloads/{urllib.parse.quote(os.path.basename(out_2))}"}
                        ]
                    })
                    return
                else:
                    # Trim: keep start -> end
                    out_name = f"{base}_trim{ext}"
                    out_file = os.path.join(DOWNLOAD_DIR, out_name)
                    cmd = [ffmpeg_bin, '-y', '-ss', start]
                    if end:
                        cmd.extend(['-to', end])
                    cmd.extend(['-i', src_file, '-c', 'copy', out_file])
                    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    if proc.returncode != 0:
                        # Fallback re-encode if stream copy fails
                        cmd_re = [ffmpeg_bin, '-y', '-ss', start]
                        if end:
                            cmd_re.extend(['-to', end])
                        cmd_re.extend(['-i', src_file, '-c:v', 'libx264', '-crf', '18', '-c:a', 'aac', out_file])
                        proc = subprocess.run(cmd_re, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

                    if proc.returncode == 0:
                        self._send_json({
                            'status': 'ok',
                            'filename': out_name,
                            'file_url': f"/downloads/{urllib.parse.quote(out_name)}"
                        })
                    else:
                        self._send_json({'status': 'error', 'error': proc.stderr[:300]}, 500)
                    return
            except Exception as e:
                self._send_json({'status': 'error', 'error': str(e)}, 500)
            return

        # API: Convert Format
        if path == '/api/convert':
            data = self._read_json()
            filename = data.get('filename')
            target_fmt = data.get('format', 'mp4').lower()

            if not filename:
                self._send_json({'error': 'Filename is required'}, 400)
                return

            src_file = os.path.join(DOWNLOAD_DIR, filename)
            if not os.path.exists(src_file):
                self._send_json({'error': 'Source file not found'}, 404)
                return

            base, _ = os.path.splitext(filename)
            out_name = f"{base}_converted.{target_fmt}"
            out_file = os.path.join(DOWNLOAD_DIR, out_name)

            ffmpeg_bin = os.path.join(FFMPEG_DIR, 'ffmpeg.exe') if FFMPEG_DIR else 'ffmpeg'
            if target_fmt in ['mp3', 'm4a', 'wav']:
                cmd = [ffmpeg_bin, '-y', '-i', src_file, '-vn', '-c:a', 'libmp3lame' if target_fmt == 'mp3' else 'aac', '-b:a', '192k', out_file]
            else:
                cmd = [ffmpeg_bin, '-y', '-i', src_file, '-c:v', 'libx264', '-crf', '20', '-c:a', 'aac', out_file]

            try:
                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                if proc.returncode == 0:
                    self._send_json({
                        'status': 'ok',
                        'filename': out_name,
                        'file_url': f"/downloads/{urllib.parse.quote(out_name)}"
                    })
                else:
                    self._send_json({'status': 'error', 'error': proc.stderr[:300]}, 500)
            except Exception as e:
                self._send_json({'status': 'error', 'error': str(e)}, 500)
            return

        # API: Extract Subtitles
        if path == '/api/subtitles':
            data = self._read_json()
            url = data.get('url', '').strip()
            lang = data.get('lang', 'en')

            if not url or not yt_dlp:
                self._send_json({'error': 'URL and yt-dlp required'}, 400)
                return

            try:
                ydl_opts = build_ydl_opts({
                    'skip_download': True,
                    'writesubtitles': True,
                    'writeautomaticsub': True,
                    'subtitleslangs': [lang, 'en', 'all'],
                    'subtitlesformat': 'srt/vtt/best',
                    'outtmpl': os.path.join(DOWNLOAD_DIR, '%(title)s.%(ext)s'),
                })
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                
                # Check for generated subtitle files
                sub_files = []
                for f in os.listdir(DOWNLOAD_DIR):
                    if f.endswith(('.srt', '.vtt')):
                        sub_files.append({
                            'name': f,
                            'url': f"/downloads/{urllib.parse.quote(f)}"
                        })
                self._send_json({'status': 'ok', 'subtitles': sub_files})
            except Exception as e:
                self._send_json({'status': 'error', 'error': str(e)}, 500)
            return

        # API: Fetch HD Thumbnails
        if path == '/api/thumbnail':
            data = self._read_json()
            url = data.get('url', '').strip()
            if not url or not yt_dlp:
                self._send_json({'error': 'URL required'}, 400)
                return

            try:
                with yt_dlp.YoutubeDL(build_ydl_opts({'skip_download': True})) as ydl:
                    info = ydl.extract_info(url, download=False)
                
                thumbs = []
                video_id = info.get('id')
                if 'youtube' in info.get('extractor', '').lower() and video_id:
                    thumbs.append({'label': 'Maximum Resolution (1080p)', 'url': f"https://img.youtube.com/vi/{video_id}/maxresdefault.jpg"})
                    thumbs.append({'label': 'High Quality (720p)', 'url': f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg"})
                    thumbs.append({'label': 'Medium Quality (480p)', 'url': f"https://img.youtube.com/vi/{video_id}/mqdefault.jpg"})
                else:
                    t_url = info.get('thumbnail')
                    if t_url:
                        thumbs.append({'label': 'Default HD Thumbnail', 'url': t_url})

                self._send_json({'status': 'ok', 'title': info.get('title'), 'thumbnails': thumbs})
            except Exception as e:
                self._send_json({'status': 'error', 'error': str(e)}, 500)
            return

        self.send_error(404, 'API endpoint not found')

def run_server(port=8081):
    import webbrowser

    preferred_ports = [port, 8081, 8082, 8888, 5000, 8000, 3000]
    seen = set()
    ports_to_try = [p for p in preferred_ports if not (p in seen or seen.add(p))]

    server = None
    actual_port = None

    for p in ports_to_try:
        for host in ('0.0.0.0', '127.0.0.1'):
            try:
                server = ThreadingHTTPServer((host, p), SVTRequestHandler)
                actual_port = p
                break
            except (PermissionError, OSError):
                continue
        if server:
            break

    if not server:
        print("[ERROR] Could not bind server to any available port.")
        sys.exit(1)

    local_ip = get_local_ip()
    print(f"==================================================")
    print(f" SVT-VDO Downloader Web Server v2.0 Running!")
    print(f" Local URL (PC):     http://localhost:{actual_port}")
    print(f" Network URL (Phone): http://{local_ip}:{actual_port}")
    print(f" Download Dir:        {DOWNLOAD_DIR}")
    print(f" FFmpeg Dir:          {FFMPEG_DIR}")
    print(f"==================================================")

    # Launch browser after a short delay
    def open_browser():
        time.sleep(0.6)
        try:
            webbrowser.open(f'http://localhost:{actual_port}')
        except Exception:
            pass

    threading.Thread(target=open_browser, daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
        server.server_close()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 8081))
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass
    run_server(port)
