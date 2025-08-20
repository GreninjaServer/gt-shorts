#!/usr/bin/env python3
# Shorts Downloader Pro v2.4 - 2025-05-16

import os
import sys
import json
import re
import time
import threading
import logging
import uuid
import subprocess
import shutil
from datetime import datetime

import yt_dlp
import telebot
from humanize import naturalsize, intword
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request

from dotenv import load_dotenv
load_dotenv()

# ┌──────────────────────────────────────────────────────┐
# │                      CONFIG                         │
# └──────────────────────────────────────────────────────┘
def parse_env_list(key, cast=int):
    val = os.getenv(key, "")
    return [cast(item.strip()) for item in val.split(',') if item.strip()]

class Config:
    BOT_TOKEN             = os.getenv('BOT_TOKEN')
    CHANNEL_USERNAME      = os.getenv('CHANNEL_USERNAME')
    ADMIN_IDS             = parse_env_list('ADMIN_IDS')
    TEMP_FOLDER           = os.getenv('TEMP_FOLDER', 'temp_downloads')
    MAX_FOLDER_SIZE_MB    = int(os.getenv('MAX_FOLDER_SIZE_MB', '500'))
    DOWNLOAD_LIMIT_PER_DAY= int(os.getenv('DOWNLOAD_LIMIT_PER_DAY', '1000'))
    MAX_VIDEO_SIZE_MB     = int(os.getenv('MAX_VIDEO_SIZE_MB', '250'))
    USER_STATS_FILE       = os.getenv('USER_STATS_FILE', 'user_stats.json')
    CREDENTIALS_FILE      = os.getenv('CREDENTIALS_FILE', 'client_secret.json')
    TOKEN_FILE            = os.getenv('TOKEN_FILE', 'token.json')
    SCOPES                = ['https://www.googleapis.com/auth/drive.file']
    GDRIVE_FOLDER_ID      = os.getenv('GDRIVE_FOLDER_ID')
    LOG_FILE              = os.getenv('LOG_FILE', 'bot.log')
    DONATION_LINK         = os.getenv('DONATION_LINK', '')
    LOG_FORMAT            = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    FFMPEG_PATH           = os.getenv('FFMPEG_PATH', 'ffmpeg')
    FFPROBE_PATH          = os.getenv('FFPROBE_PATH', 'ffprobe')
    MAX_PLAYLIST_ITEMS    = 50  # Regular users playlist limit
    ADMIN_PLAYLIST_ITEMS  = 300 # Admin playlist limit
    BATCH_SIZE            = 5  # Process this many at a time
    BATCH_COOLDOWN        = 7  # Seconds between batches

current_tasks = {}       # user_id → task_info
cancel_flags = {}        # (user_id, status_msg_id) → bool

# ┌──────────────────────────────────────────────────────┐
# │                     LOGGING                         │
# └──────────────────────────────────────────────────────┘
def setup_logging():
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter(Config.LOG_FORMAT))

    fh = logging.FileHandler(Config.LOG_FILE, encoding='utf-8')
    fh.setLevel(logging.INFO)
    fh.setFormatter(logging.Formatter(Config.LOG_FORMAT))

    logger.addHandler(ch)
    logger.addHandler(fh)

# ┌──────────────────────────────────────────────────────┐
# │                 HELPER FUNCTIONS                    │
# └──────────────────────────────────────────────────────┘
def delete_message_safe(bot, chat_id, message_id):
    try:
        bot.delete_message(chat_id, message_id)
    except:
        pass

def send_auto_delete(bot, chat_id, text, delay, parse_mode='HTML'):
    msg = bot.send_message(chat_id, text, parse_mode=parse_mode)
    threading.Timer(delay, lambda: delete_message_safe(bot, chat_id, msg.message_id)).start()
    return msg

def get_video_quality(file_path):
    """Get video quality information using ffprobe"""
    try:
        cmd = [
            Config.FFPROBE_PATH, 
            '-v', 'error', 
            '-select_streams', 'v:0', 
            '-show_entries', 'stream=width,height,r_frame_rate', 
            '-of', 'json', 
            file_path
        ]
        
        output = subprocess.check_output(cmd, universal_newlines=True)
        data = json.loads(output)
        
        if 'streams' in data and data['streams']:
            stream = data['streams'][0]
            width = stream.get('width', 0)
            height = stream.get('height', 0)
            
            # Parse frame rate (could be in the format '60000/1001')
            fps_raw = stream.get('r_frame_rate', '30/1')
            if '/' in fps_raw:
                num, denom = map(int, fps_raw.split('/'))
                fps = round(num / denom)
            else:
                fps = round(float(fps_raw))
            
            # Format the quality string
            if height >= 2160:
                quality = f"2160p {fps}fps"
            elif height >= 1440:
                quality = f"1440p {fps}fps"
            elif height >= 1080:
                quality = f"1080p {fps}fps"
            elif height >= 720:
                quality = f"720p {fps}fps"
            elif height >= 480:
                quality = f"480p {fps}fps"
            else:
                quality = f"{height}p {fps}fps"
                
            return quality
    except Exception as e:
        logging.error(f"Failed to get video quality: {e}")
    
    return "Unknown"

def convert_to_mp4(input_file, output_file=None):
    """Convert video to MP4 format if it's not already"""
    if not output_file:
        output_file = os.path.splitext(input_file)[0] + ".mp4"
    
    try:
        cmd = [
            Config.FFMPEG_PATH,
            '-i', input_file,
            '-c:v', 'copy',  # Copy video stream
            '-c:a', 'aac',   # Re-encode audio to AAC
            '-strict', 'experimental',
            '-y',            # Overwrite output file
            output_file
        ]
        
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return output_file
    except Exception as e:
        logging.error(f"Failed to convert video: {e}")
        return input_file  # Return original if conversion fails

def is_admin(user_id):
    """Check if user is admin"""
    return user_id in Config.ADMIN_IDS

def create_unique_subfolder(base_folder):
    """Create a unique subfolder with UUID"""
    subfolder = os.path.join(base_folder, str(uuid.uuid4()))
    os.makedirs(subfolder, exist_ok=True)
    return subfolder

# ┌──────────────────────────────────────────────────────┐
# │                    USER STATS                       │
# └──────────────────────────────────────────────────────┘
class UserStats:
    def __init__(self, stats_file=Config.USER_STATS_FILE):
        self.stats_file = stats_file
        self._lock = threading.Lock()
        self._stats = self._load_stats()

    def _load_stats(self):
        try:
            with open(self.stats_file, 'r') as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

    def _save_stats(self):
        with open(self.stats_file, 'w') as f:
            json.dump(self._stats, f)

    def update_downloads(self, user_id):
        with self._lock:
            uid = str(user_id)
            today = datetime.now().strftime("%Y-%m-%d")
            user = self._stats.setdefault(uid, {
                "downloads": {}, "join_date": today,
                "total_downloads": 0, "gdrive_enabled": True
            })
            user["downloads"].setdefault(today, 0)
            user["downloads"][today] += 1
            user["total_downloads"] += 1
            self._save_stats()
            return user["downloads"][today]

    def check_limit(self, user_id):
        with self._lock:
            uid = str(user_id)
            today = datetime.now().strftime("%Y-%m-%d")
            return self._stats.get(uid, {}).get("downloads", {}).get(today, 0) < Config.DOWNLOAD_LIMIT_PER_DAY

    def get_user_stats(self, user_id):
        with self._lock:
            return self._stats.get(str(user_id), {})

    def get_gdrive_preference(self, user_id):
        with self._lock:
            return self._stats.get(str(user_id), {}).get("gdrive_enabled", True)

    def toggle_gdrive_preference(self, user_id):
        with self._lock:
            uid = str(user_id)
            user = self._stats.setdefault(uid, {
                "downloads": {}, "join_date": datetime.now().strftime("%Y-%m-%d"),
                "total_downloads": 0, "gdrive_enabled": True
            })
            user["gdrive_enabled"] = not user["gdrive_enabled"]
            self._save_stats()
            return user["gdrive_enabled"]

# ┌──────────────────────────────────────────────────────┐
# │               GOOGLE DRIVE MANAGER                  │
# └──────────────────────────────────────────────────────┘
class GoogleDriveManager:
    def __init__(self):
        self.service = self._get_drive_service()

    def _get_drive_service(self):
        creds = None
        if os.path.exists(Config.TOKEN_FILE):
            creds = Credentials.from_authorized_user_file(Config.TOKEN_FILE, Config.SCOPES)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(
                    Config.CREDENTIALS_FILE, Config.SCOPES
                )
                creds = flow.run_local_server(port=0)
            with open(Config.TOKEN_FILE, 'w') as token:
                token.write(creds.to_json())

        return build('drive', 'v3', credentials=creds, cache_discovery=False)

    def create_folder(self, folder_name, parent_id=None):
        """Create a folder in Google Drive"""
        try:
            file_metadata = {
                'name': folder_name,
                'mimeType': 'application/vnd.google-apps.folder'
            }
            
            if parent_id:
                file_metadata['parents'] = [parent_id]
            else:
                file_metadata['parents'] = [Config.GDRIVE_FOLDER_ID]
                
            folder = self.service.files().create(
                body=file_metadata, fields='id, webViewLink'
            ).execute()
            
            return folder.get('id'), folder.get('webViewLink')
        except Exception as e:
            logging.error(f"Failed to create Drive folder: {e}")
            return None, None

    def upload_file(self, file_path, file_name, folder_id=None):
        try:
            meta = {'name': file_name}
            
            if folder_id:
                meta['parents'] = [folder_id]
            else:
                meta['parents'] = [Config.GDRIVE_FOLDER_ID]
                
            media = MediaFileUpload(file_path, resumable=True)
            file = self.service.files().create(
                body=meta, media_body=media, fields='id, webViewLink'
            ).execute()
            return file.get('id'), file.get('webViewLink')
        except Exception as e:
            logging.error(f"Drive upload error: {e}")
            return None, None

    def upload_json(self, json_data, file_name, folder_id=None):
        """Upload JSON data as a file to Google Drive"""
        try:
            # Create a temporary file
            temp_path = os.path.join(Config.TEMP_FOLDER, file_name)
            with open(temp_path, 'w') as f:
                json.dump(json_data, f, indent=2)
            
            # Upload the file
            file_id, link = self.upload_file(temp_path, file_name, folder_id)
            
            # Delete the temp file
            try:
                os.remove(temp_path)
            except:
                pass
                
            return file_id, link
        except Exception as e:
            logging.error(f"JSON upload error: {e}")
            return None, None

# ┌──────────────────────────────────────────────────────┐
# │                MAIN BOT CLASS                       │
# └──────────────────────────────────────────────────────┘
class ShortsDownloaderBot:
    def __init__(self):
        setup_logging()
        self.bot           = telebot.TeleBot(Config.BOT_TOKEN)
        self.drive_manager = GoogleDriveManager()
        self.user_stats    = UserStats()

        os.makedirs(Config.TEMP_FOLDER, exist_ok=True)
        self.cleanup_temp_folder()
        self.register_handlers()

    def run(self):
        logging.info("Bot started")
        self.bot.infinity_polling(timeout=60, long_polling_timeout=60)

    def cleanup_temp_folder(self):
        for f in os.listdir(Config.TEMP_FOLDER):
            p = os.path.join(Config.TEMP_FOLDER, f)
            try:
                if os.path.isfile(p):
                    os.remove(p)
                elif os.path.isdir(p):
                    shutil.rmtree(p)
            except:
                pass

    def register_handlers(self):
        @self.bot.message_handler(commands=['start'])
        def start_wrapper(m):
            text = (
                "<b>🌟 Welcome to Shorts Downloader Pro!</b>\n\n"
                "Send one or more YouTube Shorts links to download.\n"
                "Type <b>/help</b> for commands."
            )
            send_auto_delete(self.bot, m.chat.id, text, 10)

        @self.bot.message_handler(commands=['help'])
        def help_wrapper(m):
            text = (
                "<b>📚 Available Commands:</b>\n\n"
                "• Send YouTube Shorts links to download\n"
                "• Send YouTube Shorts playlist links\n"
                "• /stats – View your stats\n"
                "• /about – About this bot\n"
                "• /settings – Bot settings\n"
                "• /donate – Support development\n"
                "• /version – Bot version\n"
                "• /togglegdrive – Toggle Drive backup\n"
                "• /cancel – Cancel downloads\n"
            )
            send_auto_delete(self.bot, m.chat.id, text, 15)

        @self.bot.message_handler(commands=['stats'])
        def stats_wrapper(m):
            stats = self.user_stats.get_user_stats(m.from_user.id)
            if not stats:
                send_auto_delete(
                    self.bot, m.chat.id,
                    "<b>📊 No downloads yet. Send a Shorts link to begin!</b>", 10
                )
                return
            today = datetime.now().strftime("%Y-%m-%d")
            done = stats.get("downloads", {}).get(today, 0)
            total = stats.get("total_downloads", 0)
            joined = datetime.strptime(stats.get("join_date", today), "%Y-%m-%d").strftime("%d-%m-%Y")
            gd = "Enabled" if stats.get("gdrive_enabled", True) else "Disabled"

            text = (
                "<b>📊 Your Stats</b>\n\n"
                f"• Today: {done}/{Config.DOWNLOAD_LIMIT_PER_DAY}\n"
                f"• Total: {intword(total)}\n"
                f"• Member since: {joined}\n"
                f"• Drive backup: {gd}"
            )
            send_auto_delete(self.bot, m.chat.id, text, 12)

        @self.bot.message_handler(commands=['about'])
        def about_wrapper(m):
            text = (
                "<b>ℹ️ About Shorts Downloader Pro</b>\n\n"
                "• High-quality YouTube Shorts downloader\n"
                "• 1080p+ 60fps, fast processing\n"
                "• Google Drive backup (toggleable)\n"
                "• Playlists support (up to 50 shorts)\n"
                "• Per-link cancellation\n"
            )
            send_auto_delete(self.bot, m.chat.id, text, 15)

        @self.bot.message_handler(commands=['settings'])
        def settings_wrapper(m):
            gd = "On" if self.user_stats.get_gdrive_preference(m.from_user.id) else "Off"
            text = (
                "<b>⚙️ Settings</b>\n\n"
                f"• Drive backup: {gd}\n"
                f"• Daily limit: {Config.DOWNLOAD_LIMIT_PER_DAY}\n"
                f"• Max size: {Config.MAX_VIDEO_SIZE_MB}MB\n"
                f"• Playlist limit: {Config.MAX_PLAYLIST_ITEMS} shorts"
            )
            send_auto_delete(self.bot, m.chat.id, text, 15)

        @self.bot.message_handler(commands=['donate'])
        def donate_wrapper(m):
            text = (
                "<b>💖 Support Development</b>\n\n"
                f"<a href=\"{Config.DONATION_LINK}\">Donate here</a>\n"
                "Helps keep the bot ad-free and fast!"
            )
            self.bot.send_message(m.chat.id, text, parse_mode='HTML', disable_web_page_preview=True)

        @self.bot.message_handler(commands=['version'])
        def version_wrapper(m):
            text = (
                "<b>🎬 Shorts Downloader Pro v2.4</b>\n\n"
                "• Added playlist support\n"
                "• Enhanced quality reporting\n"
                "• Better Drive organization\n"
                "• MP4/MKV format support"
            )
            send_auto_delete(self.bot, m.chat.id, text, 10)

        @self.bot.message_handler(commands=['togglegdrive'])
        def tog_wrapper(m):
            new = self.user_stats.toggle_gdrive_preference(m.from_user.id)
            status = "enabled" if new else "disabled"
            self.bot.send_message(
                m.chat.id,
                f"<b>☁️ Drive backup {status}.</b>",
                parse_mode='HTML'
            )

        @self.bot.message_handler(commands=['cancel'])
        def cancel_wrapper(m):
            uid = m.from_user.id
            # If replying to a status message, cancel only that:
            if m.reply_to_message and (uid, m.reply_to_message.message_id) in cancel_flags:
                cancel_flags[(uid, m.reply_to_message.message_id)] = True
                self.bot.send_message(
                    m.chat.id,
                    "<b>🛑 Cancelled that download.</b>",
                    reply_to_message_id=m.reply_to_message.message_id,
                    parse_mode='HTML'
                )
            else:
                # Cancel all for this user
                for key in list(cancel_flags):
                    if key[0] == uid:
                        cancel_flags[key] = True
                self.bot.send_message(
                    m.chat.id,
                    "<b>🛑 All current tasks cancelled.</b>",
                    parse_mode='HTML'
                )

        @self.bot.message_handler(
            func=lambda m: m.text and (
                any(d in m.text.lower() for d in ["youtube.com/shorts", "youtu.be"]) or
                "youtube.com/playlist" in m.text.lower()
            )
        )
        def youtube_wrapper(m):
            try:
                # Check for playlist
                if "youtube.com/playlist" in m.text.lower():
                    self.handle_youtube_playlist(m)
                else:
                    self.handle_youtube_short(m)
            except Exception as e:
                logging.error(f"YouTube error: {e}")
                self.bot.reply_to(
                    m, "<b>❌ Failed to process your link.</b>", parse_mode='HTML'
                )

    def upload_to_drive(self, file_path, file_name, folder_id=None, retries=3):
        backoff = 1
        for attempt in range(1, retries+1):
            file_id, link = self.drive_manager.upload_file(file_path, file_name, folder_id)
            if link:
                logging.info(f"Drive upload succeeded on attempt {attempt}")
                return file_id, link
            logging.warning(f"Drive upload attempt {attempt} failed")
            time.sleep(backoff)
            backoff *= 2
        return None, None

    def send_video_to_telegram(self, chat_id, file_path, caption, duration):
        for attempt in range(1, 4):
            try:
                markup = None
                if caption.count('\n') > 5:  # If caption is too long, some might be cut
                    # Extract Drive link if it exists and create an inline button
                    match = re.search(r'☁️ <a href="([^"]+)">Backup</a>', caption)
                    if match:
                        drive_link = match.group(1)
                        markup = InlineKeyboardMarkup()
                        markup.add(InlineKeyboardButton(text="☁️ Drive Backup", url=drive_link))
                        caption = re.sub(r'☁️ <a href="[^"]+">Backup</a>', '', caption)
                
                with open(file_path, 'rb') as vid:
                    self.bot.send_video(
                        chat_id, vid, caption=caption, parse_mode='HTML',
                        supports_streaming=True, duration=duration,
                        width=1080, height=1920, timeout=30,
                        reply_markup=markup
                    )
                return True
            except Exception as e:
                logging.warning(f"Telegram send attempt {attempt} failed: {e}")
                time.sleep(1)
        return False

    def format_date(self, s):
        try: return datetime.strptime(s, "%Y%m%d").strftime("%d-%m-%Y")
        except: return s

    def format_number(self, n):
        if n >= 1_000_000: return f"{n/1_000_000:.1f}m"
        if n >= 1_000:     return f"{n/1_000:.1f}k"
        return str(n)

    def handle_youtube_playlist(self, message):
        """Handle YouTube Shorts playlist"""
        uid = message.from_user.id
        is_user_admin = is_admin(uid)
        
        # Extract playlist URL
        playlist_urls = re.findall(
            r'(https?://(?:www\.)?youtube\.com/playlist\?list=[\w-]+)',
            message.text
        )
        
        if not playlist_urls:
            self.bot.send_message(
                message.chat.id,
                "<b>❌ No valid playlist link found.</b>", parse_mode='HTML'
            )
            return
            
        playlist_url = playlist_urls[0]
        
        # Initial status message
        status = self.bot.send_message(
            message.chat.id,
            "<b>🔍 Analyzing playlist...</b>",
            parse_mode='HTML'
        )
        key = (uid, status.message_id)
        cancel_flags[key] = False
        
        # Get playlist info
        try:
            with yt_dlp.YoutubeDL({'quiet': True, 'extract_flat': True}) as ydl:
                info = ydl.extract_info(playlist_url, download=False)
                
            if 'entries' not in info:
                self.bot.edit_message_text(
                    "<b>❌ Failed to retrieve playlist data.</b>",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                return
                
            # Filter to only include shorts
            shorts_entries = []
            for entry in info['entries']:
                try:
                    url = f"https://www.youtube.com/watch?v={entry['id']}"
                    with yt_dlp.YoutubeDL({'quiet': True}) as ydl_check:
                        video_info = ydl_check.extract_info(url, download=False)
                        
                    # Check if it's a short (typically vertical and < 60s)
                    duration = video_info.get('duration', 0)
                    height = next((f.get('height', 0) for f in video_info.get('formats', []) 
                                  if f.get('height')), 0)
                    width = next((f.get('width', 0) for f in video_info.get('formats', []) 
                                 if f.get('width')), 0)
                    
                    # Consider it a short if vertical or square ratio and short duration
                    if (height >= width or abs(height - width) < 100) and duration <= 180:
                        shorts_entries.append(video_info)
                except:
                    continue
                    
            if not shorts_entries:
                self.bot.edit_message_text(
                    "<b>❌ No valid Shorts found in this playlist.</b>",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                return
                
            # Check count limits
            max_items = Config.ADMIN_PLAYLIST_ITEMS if is_user_admin else Config.MAX_PLAYLIST_ITEMS
            if len(shorts_entries) > max_items:
                self.bot.edit_message_text(
                    f"<b>⚠️ This playlist contains {len(shorts_entries)} Shorts.</b>\n"
                    f"Maximum allowed is {max_items}. Only processing the first {max_items}.",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                shorts_entries = shorts_entries[:max_items]
            
            # Create task folder
            task_folder = create_unique_subfolder(Config.TEMP_FOLDER)
            
            # Create Google Drive folder for the playlist
            gdrive_folder_id = None
            gdrive_folder_link = None
            playlist_name = info.get('title', 'YouTube Shorts Playlist')
            
            if self.user_stats.get_gdrive_preference(uid) and len(shorts_entries) > 7:
                self.bot.edit_message_text(
                    "<b>☁️ Creating Drive folder...</b>",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                gdrive_folder_id, gdrive_folder_link = self.drive_manager.create_folder(
                    f"Playlist - {playlist_name}"
                )
            
            # Process in batches
            batch_size = Config.BATCH_SIZE
            total_batches = (len(shorts_entries) + batch_size - 1) // batch_size
            
            successful_downloads = []
            
            for batch_index in range(total_batches):
                if cancel_flags.get(key, False):
                    self.bot.edit_message_text(
                        "<b>🛑 Playlist download cancelled.</b>",
                        message.chat.id, status.message_id, parse_mode='HTML'
                    )
                    break
                    
                start_idx = batch_index * batch_size
                end_idx = min(start_idx + batch_size, len(shorts_entries))
                batch_entries = shorts_entries[start_idx:end_idx]
                
                self.bot.edit_message_text(
                    f"<b>⬇️ Processing batch {batch_index+1}/{total_batches}</b>\n"
                    f"Videos {start_idx+1}-{end_idx} of {len(shorts_entries)}",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                
                # Process each short in the batch
                for idx, entry in enumerate(batch_entries, start=start_idx+1):
                    if cancel_flags.get(key, False):
                        break
                        
                    video_url = f"https://www.youtube.com/watch?v={entry['id']}"
                    title = entry.get('title', 'YouTube Short')
                    duration = entry.get('duration', 0)
                    
                    # Download
                    self.bot.edit_message_text(
                        f"<b>⬇️ Downloading {idx}/{len(shorts_entries)}:</b>\n"
                        f"<blockquote>{title}</blockquote>",
                        message.chat.id, status.message_id, parse_mode='HTML'
                    )
                    
                    try:
                        # Download with best quality
                        ydl_opts = {
                            'format': 'bestvideo[height<=2160][fps<=60]+bestaudio/best',
                            'outtmpl': os.path.join(task_folder, '%(title)s.%(ext)s'),
                            'quiet': True, 'no_warnings': True, 'ignoreerrors': True
                        }
                        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                            info = ydl.extract_info(video_url, download=True)
                        file_path = ydl.prepare_filename(info)
                        
                        # Check if we need to convert from WebM to MP4
                        ext = os.path.splitext(file_path)[1].lower()
                        if ext == '.webm':
                            mp4_path = os.path.splitext(file_path)[0] + '.mp4'
                            self.bot.edit_message_text(
                                f"<b>🔄 Converting to MP4...</b>",
                                message.chat.id, status.message_id, parse_mode='HTML'
                            )
                            file_path = convert_to_mp4(file_path, mp4_path)
                        
                        # Get video quality
                        quality = get_video_quality(file_path)
                        
                        # Upload to Drive
                        drive_id, drive_link = None, None
                        if self.user_stats.get_gdrive_preference(uid) and gdrive_folder_id:
                            self.bot.edit_message_text(
                                f"<b>☁️ Uploading to Drive...</b>",
                                message.chat.id, status.message_id, parse_mode='HTML'
                            )
                            drive_id, drive_link = self.upload_to_drive(
                                file_path, os.path.basename(file_path), gdrive_folder_id
                            )
                            
                        # Prepare metadata for successful download
                        uploaded = self.format_date(entry.get('upload_date', ''))
                        views = self.format_number(entry.get('view_count', 0))
                        likes = self.format_number(entry.get('like_count', 0))
                        dur_str = f"{duration//60}:{duration%60:02d}"
                        size_str = naturalsize(os.path.getsize(file_path))
                        
                        # Create caption
                        caption = (
                            f"<b>{title}</b>\n"
                            f"👁 <b>Views:</b> {views}   👍 <b>Likes:</b> {likes}\n"
                            f"⏱ <b>Duration:</b> {dur_str}   📅 <b>Uploaded:</b> {uploaded}\n"
                            f"🎥 <b>Quality:</b> {quality}   💾 <b>Size:</b> {size_str}\n\n"
                            f"🔗 <a href=\"{video_url}\">Original</a>"
                        )
                        if drive_link:
                            caption += f"\n☁️ <a href=\"{drive_link}\">Backup</a>"
                            
                        # Send to user
                        self.bot.edit_message_text(
                            "<b>📤 Sending to you...</b>",
                            message.chat.id, status.message_id, parse_mode='HTML'
                        )
                        sent = self.send_video_to_telegram(
                            message.chat.id, file_path, caption, int(duration)
                        )
                        
                        if sent:
                            self.user_stats.update_downloads(uid)
                            successful_downloads.append({
                                'title': title,
                                'url': video_url,
                                'duration': duration,
                                'views': entry.get('view_count', 0),
                                'likes': entry.get('like_count', 0),
                                'uploaded': entry.get('upload_date', ''),
                                'quality': quality,
                                'size': os.path.getsize(file_path),
                                'drive_id': drive_id,
                                'drive_link': drive_link
                            })
                    except Exception as e:
                        logging.error(f"Failed to process short {idx}: {e}")
                        self.bot.edit_message_text(
                            f"<b>⚠️ Failed to process short {idx}/{len(shorts_entries)}</b>",
                            message.chat.id, status.message_id, parse_mode='HTML'
                        )
                        time.sleep(2)
                
                # Cooldown between batches
                if batch_index < total_batches - 1 and not cancel_flags.get(key, False):
                    self.bot.edit_message_text(
                        f"<b>⏱ Cooldown between batches ({Config.BATCH_COOLDOWN}s)...</b>",
                        message.chat.id, status.message_id, parse_mode='HTML'
                    )
                    time.sleep(Config.BATCH_COOLDOWN)
            
            # Upload metadata JSON if we have successful downloads
            if successful_downloads and gdrive_folder_id:
                metadata = {
                    'playlist_name': playlist_name,
                    'playlist_url': playlist_url,
                    'total_shorts': len(shorts_entries),
                    'successful_downloads': len(successful_downloads),
                    'download_date': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    'shorts': successful_downloads
                }
                
                self.drive_manager.upload_json(
                    metadata, 'playlist_metadata.json', gdrive_folder_id
                )
            
            # Final message
            if successful_downloads:
                success_text = (
                    f"<b>✅ Playlist download complete!</b>\n"
                    f"Successfully downloaded {len(successful_downloads)}/{len(shorts_entries)} shorts."
                )
                
                if gdrive_folder_link:
                    markup = InlineKeyboardMarkup()
                    markup.add(InlineKeyboardButton(
                        text="📁 Drive Folder", url=gdrive_folder_link
                    ))
                    self.bot.edit_message_text(
                        success_text, message.chat.id, status.message_id,
                        parse_mode='HTML', reply_markup=markup
                    )
                else:
                    self.bot.edit_message_text(
                        success_text, message.chat.id, status.message_id, parse_mode='HTML'
                    )
            else:
                self.bot.edit_message_text(
                    "<b>❌ Failed to download any shorts from this playlist.</b>",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
            
            # Cleanup
            try:
                shutil.rmtree(task_folder)
            except:
                pass
            
            cancel_flags.pop(key, None)
            
        except Exception as e:
            logging.error(f"Playlist error: {e}")
            self.bot.edit_message_text(
                "<b>❌ Failed to process playlist.</b>",
                message.chat.id, status.message_id, parse_mode='HTML'
            )
            cancel_flags.pop(key, None)

    def handle_youtube_short(self, message):
        uid = message.from_user.id

        links = re.findall(
            r'(https?://(?:www\.)?(?:youtube\.com/shorts/[\w-]+|youtu\.be/[\w-]+))',
            message.text
        )
        if not links:
            self.bot.send_message(
                message.chat.id,
                "<b>❌ No valid Shorts link found.</b>", parse_mode='HTML'
            )
            return

        task_folder = create_unique_subfolder(Config.TEMP_FOLDER)
        current_tasks[uid] = {"folder": task_folder}

        status = self.bot.send_message(
            message.chat.id,
            f"<b>🎬 Processing 0/{len(links)} links…</b>",
            parse_mode='HTML'
        )
        key = (uid, status.message_id)
        cancel_flags[key] = False

        for idx, url in enumerate(links, start=1):
            if cancel_flags.get(key):
                self.bot.edit_message_text(
                    "<b>🛑 Task cancelled.</b>",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                break

            self.bot.edit_message_text(
                f"<b>🔎 [{idx}/{len(links)}]</b> Fetching metadata…\n"
                f"<blockquote>{url}</blockquote>",
                message.chat.id, status.message_id, parse_mode='HTML'
            )

            try:
                with yt_dlp.YoutubeDL({'quiet': True}) as ydl:
                    info = ydl.extract_info(url, download=False)
            except Exception as e:
                self.bot.edit_message_text(
                    f"<b>❌ Error fetching metadata:</b> {url}",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                continue

            title = info.get('title', 'YouTube Short')
            duration = info.get('duration', 0)
            if duration > 180:
                self.bot.edit_message_text(
                    f"<b>⚠️ Skipped:</b> \"{title}\" (>3 min).",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                continue

            self.bot.edit_message_text(
                f"<b>⬇️ Downloading {idx}/{len(links)}:</b>\n"
                f"<blockquote>{title}</blockquote>",
                message.chat.id, status.message_id, parse_mode='HTML'
            )

            ydl_opts = {
                'format': 'bestvideo[height<=2160][fps<=60]+bestaudio/best',
                'outtmpl': os.path.join(task_folder, '%(title)s.%(ext)s'),
                'quiet': True, 'no_warnings': True, 'ignoreerrors': True
            }

            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                    file_path = ydl.prepare_filename(info)
            except Exception as e:
                self.bot.edit_message_text(
                    f"<b>❌ Failed to download:</b> {title}",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                continue

            if not os.path.exists(file_path):
                self.bot.edit_message_text(
                    f"<b>❌ File missing after download:</b> {title}",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                continue

            current_tasks[uid]["file"] = file_path

            ext = os.path.splitext(file_path)[1].lower()
            if ext == '.webm':
                mp4_path = os.path.splitext(file_path)[0] + '.mp4'
                self.bot.edit_message_text(
                    f"<b>🔄 Converting to MP4…</b>",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                file_path = convert_to_mp4(file_path, mp4_path)
                current_tasks[uid]["file"] = file_path

            quality = get_video_quality(file_path)

            drive_link = None
            if self.user_stats.get_gdrive_preference(uid):
                self.bot.edit_message_text(
                    "<b>☁️ Uploading to Drive…</b>",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                drive_link = self.upload_to_drive(file_path, os.path.basename(file_path))
                if not drive_link:
                    self.bot.send_message(
                        message.chat.id,
                        f"<b>❌ Drive backup failed for \"{title}\".</b>\n"
                        "<i>You'll still get it here shortly.</i>",
                        parse_mode='HTML'
                    )

            uploaded = self.format_date(info.get('upload_date', ''))
            views = self.format_number(info.get('view_count', 0))
            likes = self.format_number(info.get('like_count', 0))
            dur_str = f"{duration // 60}:{duration % 60:02d}"
            size_str = naturalsize(os.path.getsize(file_path))

            caption = (
                f"<b>{title}</b>\n"
                f"👁 <b>Views:</b> {views}   👍 <b>Likes:</b> {likes}\n"
                f"⏱ <b>Duration:</b> {dur_str}   📅 <b>Uploaded:</b> {uploaded}\n"
                f"🎥 <b>Quality:</b> {quality}   💾 <b>Size:</b> {size_str}\n\n"
                f"🔗 <a href=\"{url}\">Original</a>"
            )
            if drive_link:
                caption += f"\n☁️ <a href=\"{drive_link}\">Backup</a>"

            self.bot.edit_message_text(
                "<b>📤 Sending to you…</b>",
                message.chat.id, status.message_id, parse_mode='HTML'
            )

            sent = self.send_video_to_telegram(
                message.chat.id, file_path, caption, int(duration)
            )

            if sent:
                self.bot.edit_message_text(
                    f"<b>✅ Finished:</b> {title}",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )
                self.user_stats.update_downloads(uid)
            else:
                self.bot.edit_message_text(
                    f"<b>❌ Couldn't send:</b> {title}\n<i>Try again later.</i>",
                    message.chat.id, status.message_id, parse_mode='HTML'
                )

            threading.Timer(8, lambda: delete_message_safe(
                self.bot, message.chat.id, status.message_id
            )).start()

        try:
            shutil.rmtree(task_folder)
            current_tasks.pop(uid, None)
        except Exception:
            logging.warning(f"Could not delete task folder {task_folder}")

        cancel_flags.pop(key, None)


def main():
    bot = ShortsDownloaderBot()
    bot.run()

if __name__ == "__main__":
    main()

    # this is working, as of July 2025.
    # also in Aug 2025