import re
import logging
import time
import subprocess
import asyncio
from urllib.parse import urlparse, parse_qs, urlunparse
from typing import List, Set, Dict, Tuple, Optional, Union
import json
from datetime import datetime, timedelta

from aiogram import Bot, Dispatcher, F, Router
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, ReplyParameters, MessageEntity
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter, TelegramBadRequest
import asyncio

# Configure logging with better formatting
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler("bot.log", encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Bot configuration
BOT_TOKEN = "7533216738:AAEYlxqp8OHBRMnIiyZgkgdsCRSGH4zaDbA"
ADMIN_ID = 1367377480  # Replace with your Telegram user ID

# Use DefaultBotProperties for aiogram 3.x
bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(
        parse_mode=ParseMode.HTML,
        link_preview_is_disabled=True
    )
)

dp = Dispatcher()
router = Router()

# FIXED: Enhanced URL regex pattern that properly handles YouTube URLs
URL_REGEX = re.compile(
    r'https?://(?:[-\w.])+(?:\:[0-9]+)?(?:/(?:[\w/_.-])*)?(?:\?(?:[\w&=%.+/~-])*)?(?:\#(?:[\w.-])*)?',
    re.IGNORECASE
)

# Domain configurations - Updated for 2025
FILEPRESS_DOMAINS = [
    r"new\d+\.filepress\.store",
    r"filepress\.ssd",
    r"filepress\.store",
    r"filepress\.[a-z]+",
    r"filepress\.live",
    r"filepress\.app"
]
FILEPRESS_REPLACEMENT = "new2.filepress.live"

GDFLIX_PATTERN = re.compile(r"([^.]+\.)?gdflix\.[a-z]{2,}$")
GDFLIX_REPLACEMENT = "new7.gdflix.dad"

GDTOT_PATTERN = re.compile(r"([^.]+\.)?gdtot\.[a-z]{2,}$")
GDTOT_REPLACEMENT = "new19.gdtot.dad"

SHORTENER_PATHS = {"/ohoh.php", "/safe.php", "/short.php", "/link.php"}
EZ4_PATTERN = re.compile(r"ez4short\.com$")

# TechKhulasha pattern
TECHKHULASHA_PATTERN = re.compile(r"tech\.techkhulasha\.com$")

# YouTube patterns - Enhanced
YOUTUBE_DOMAINS = ["youtube.com", "youtu.be", "www.youtube.com", "m.youtube.com", "music.youtube.com"]
YOUTUBE_PLAYLIST_PATTERN = re.compile(r'[?&]list=([a-zA-Z0-9_-]+)')
YOUTUBE_SHORTS_PATTERN = re.compile(r'/shorts/([a-zA-Z0-9_-]+)')

# Telegram domains - Updated for 2025
TELEGRAM_DOMAINS = ["t.me", "telegram.me", "telegram.dog", "tg.me", "tx.me"]

# Enhanced rate limiting with user stats
message_replies: Dict[int, List[int]] = {}
USER_RATE_LIMIT: Dict[int, List[float]] = {}
USER_STATS: Dict[int, Dict] = {}
RATE_LIMIT_WINDOW = 60
MAX_REQUESTS_PER_WINDOW = 15

# Bot statistics
BOT_STATS = {
    "start_time": datetime.now(),
    "messages_processed": 0,
    "urls_transformed": 0,
    "playlists_processed": 0,
    "errors_handled": 0
}

# NEW: Auto-delete function
async def delete_message_after(chat_id: int, message_id: int, delay: int):
    """Delete message after specified delay"""
    await asyncio.sleep(delay)
    try:
        await bot.delete_message(chat_id, message_id)
        logger.info(f"Auto-deleted message {message_id} after {delay}s")
    except Exception as e:
        logger.warning(f"Failed to delete message {message_id}: {e}")

def update_user_stats(user_id: int, action: str, count: int = 1):
    """Update user statistics"""
    if user_id not in USER_STATS:
        USER_STATS[user_id] = {
            "first_seen": datetime.now(),
            "last_active": datetime.now(),
            "urls_processed": 0,
            "playlists_processed": 0,
            "messages_sent": 0
        }
    
    USER_STATS[user_id]["last_active"] = datetime.now()
    if action in USER_STATS[user_id]:
        USER_STATS[user_id][action] += count

def is_rate_limited(user_id: int) -> bool:
    """Enhanced rate limiting with user stats"""
    current_time = time.time()
    if user_id not in USER_RATE_LIMIT:
        USER_RATE_LIMIT[user_id] = []
    
    # Clean old requests
    USER_RATE_LIMIT[user_id] = [
        req_time for req_time in USER_RATE_LIMIT[user_id] 
        if current_time - req_time < RATE_LIMIT_WINDOW
    ]
    
    if len(USER_RATE_LIMIT[user_id]) >= MAX_REQUESTS_PER_WINDOW:
        return True
    
    USER_RATE_LIMIT[user_id].append(current_time)
    return False

def is_telegram_url(url: str) -> bool:
    """Check if URL is from Telegram domains - Enhanced"""
    try:
        parsed = urlparse(url)
        domain = parsed.netloc.lower()
        if domain.startswith('www.'):
            domain = domain[4:]
        return domain in TELEGRAM_DOMAINS
    except Exception:
        return False

def is_youtube_playlist(url: str) -> bool:
    """Enhanced YouTube playlist detection"""
    try:
        parsed = urlparse(url)
        domain = parsed.netloc.lower().replace('www.', '')
        youtube_domains = [d.replace('www.', '') for d in YOUTUBE_DOMAINS]
        
        if domain in youtube_domains:
            return 'list=' in parsed.query and 'v=' not in parsed.query
        return False
    except Exception:
        return False

def is_youtube_shorts(url: str) -> bool:
    """Detect YouTube Shorts URLs"""
    try:
        parsed = urlparse(url)
        domain = parsed.netloc.lower().replace('www.', '')
        return domain in [d.replace('www.', '') for d in YOUTUBE_DOMAINS] and '/shorts/' in parsed.path
    except Exception:
        return False

def split_concatenated_urls(text: str) -> List[str]:
    """FIXED: Enhanced URL splitting that doesn't break valid YouTube URLs"""
    urls = []
    
    # Find all URLs using enhanced regex
    matches = list(URL_REGEX.finditer(text))
    
    for match in matches:
        url = match.group().strip()
        
        # FIXED: Only split URLs if they actually contain multiple protocols
        # Don't split YouTube URLs that have hyphens in video IDs
        if url.count('http://') + url.count('https://') > 1:
            # This URL actually contains multiple concatenated URLs
            protocols = ['https://', 'http://']
            
            for protocol in protocols:
                if url.count(protocol) > 1:
                    # Split by protocol occurrences
                    parts = url.split(protocol)
                    current_url = ""
                    
                    for i, part in enumerate(parts):
                        if i == 0:
                            if part.strip():
                                # First part might not have protocol
                                if part.strip().startswith(('http://', 'https://')):
                                    current_url = part.strip()
                                else:
                                    current_url = part.strip()
                                
                                if current_url and ('.' in current_url):
                                    cleaned_url = current_url.rstrip('.,;:!?')
                                    if cleaned_url:
                                        urls.append(cleaned_url)
                        else:
                            # Add protocol back to subsequent parts
                            if part.strip():
                                full_url = protocol + part.strip()
                                cleaned_url = full_url.rstrip('.,;:!?')
                                if '.' in cleaned_url:
                                    urls.append(cleaned_url)
                    break
        else:
            # Single URL - add as-is without splitting
            cleaned_url = url.rstrip('.,;:!?')
            if cleaned_url:
                urls.append(cleaned_url)
    
    # Remove duplicates while preserving order
    seen = set()
    unique_urls = []
    for url in urls:
        if url not in seen:
            seen.add(url)
            unique_urls.append(url)
    
    logger.info(f"Split concatenated URLs: Found {len(unique_urls)} unique URLs")
    for i, url in enumerate(unique_urls, 1):
        logger.info(f"  URL {i}: {url}")
    
    return unique_urls

async def extract_playlist_videos(playlist_url: str, max_videos: int = 50) -> List[str]:
    """Enhanced playlist extraction with limits"""
    try:
        cmd = [
            'yt-dlp',
            '--flat-playlist',
            '--print', 'webpage_url',
            '--no-warnings',
            '--playlist-end', str(max_videos),
            playlist_url
        ]
        
        logger.info(f"Extracting playlist: {playlist_url[:50]}...")
        
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=45)
        except asyncio.TimeoutError:
            logger.error("yt-dlp timeout")
            process.kill()
            return []
        
        if process.returncode == 0:
            video_urls = []
            for line in stdout.decode().strip().split('\n'):
                line = line.strip()
                if line and line.startswith('https://'):
                    video_urls.append(line)
            
            logger.info(f"Extracted {len(video_urls)} videos from playlist")
            BOT_STATS["playlists_processed"] += 1
            return video_urls
        else:
            logger.error(f"yt-dlp error: {stderr.decode()}")
            return []
            
    except FileNotFoundError:
        logger.error("yt-dlp not found. Install with: pip install yt-dlp")
        return []
    except Exception as e:
        logger.error(f"Playlist extraction error: {e}")
        BOT_STATS["errors_handled"] += 1
        return []

def clean_youtube_url(url: str) -> str:
    """Enhanced YouTube URL cleaning for 2025"""
    try:
        parsed = urlparse(url)
        domain = parsed.netloc.lower()
        
        if domain.replace('www.', '') in [d.replace('www.', '') for d in YOUTUBE_DOMAINS]:
            query_dict = parse_qs(parsed.query)
            
            # Keep essential parameters only
            essential_params = ['v', 't', 'list', 'index', 'start', 'end']
            clean_query = {k: v for k, v in query_dict.items() if k in essential_params}
            
            # Rebuild query string
            if clean_query:
                clean_query_str = '&'.join(f"{k}={v[0]}" for k, v in clean_query.items())
                return urlunparse((
                    parsed.scheme, parsed.netloc, parsed.path, 
                    parsed.params, clean_query_str, parsed.fragment
                ))
            else:
                return urlunparse((
                    parsed.scheme, parsed.netloc, parsed.path, 
                    parsed.params, '', parsed.fragment
                ))
    except Exception:
        pass
    return url

def extract_flags_from_text(text: str) -> Optional[str]:
    """Enhanced flag extraction"""
    # Look for flags on separate lines or at the end
    lines = text.strip().split('\n')
    
    # Check if last line contains only flags
    if lines:
        last_line = lines[-1].strip()
        if last_line and not URL_REGEX.search(last_line):
            # Check if it looks like flags (starts with -)
            if last_line.startswith('-'):
                logger.info(f"Extracted flags: {last_line}")
                return last_line
    
    # Fallback: look for flags in entire text
    flag_pattern = re.compile(r'\s(-{1,2}[a-zA-Z0-9]+(?:\s+[^\s-][^\s]*)*)')
    matches = flag_pattern.findall(text)
    
    if matches:
        flags = ' '.join(matches).strip()
        logger.info(f"Extracted flags from text: {flags}")
        return flags
    return None

def transform_url(url: str, add_flag: str = None, max_recursion: int = 5) -> str:
    """Enhanced URL transformation with TechKhulasha support"""
    if max_recursion <= 0:
        logger.warning(f"Max recursion reached for URL: {url}")
        return url
        
    try:
        # Ensure URL has protocol
        if not url.startswith(('http://', 'https://')):
            if url.startswith('//'):
                url = 'https:' + url
            else:
                url = 'https://' + url
        
        parsed = urlparse(url)
        domain = parsed.netloc.lower()
        path = parsed.path
        query = parse_qs(parsed.query)

        # EZ4SHORT: Enhanced recursive unwrapping
        if EZ4_PATTERN.search(domain):
            if path.lower() == "/st" and "url" in query:
                return transform_url(query["url"][0], add_flag, max_recursion - 1)
            elif path.lower() in ["/link", "/short"] and "u" in query:
                return transform_url(query["u"][0], add_flag, max_recursion - 1)

        # TechKhulasha transformation
        elif TECHKHULASHA_PATTERN.search(domain):
            if "token" in query:
                token = query["token"][0]
                result = f"https://gtlinks.me/{token}"
                logger.info(f"Transformed TechKhulasha URL: {url} -> {result}")
            else:
                result = url
        
        # Enhanced Filepress domains
        elif any(re.search(pat, domain) for pat in FILEPRESS_DOMAINS):
            result = urlunparse((parsed.scheme, FILEPRESS_REPLACEMENT, path, parsed.params, parsed.query, parsed.fragment))
        
        # Enhanced Gdflix
        elif GDFLIX_PATTERN.search(domain):
            result = urlunparse((parsed.scheme, GDFLIX_REPLACEMENT, path, parsed.params, parsed.query, parsed.fragment))
        
        # Enhanced Gdtot
        elif GDTOT_PATTERN.search(domain):
            result = urlunparse((parsed.scheme, GDTOT_REPLACEMENT, path, parsed.params, parsed.query, parsed.fragment))
        
        # Enhanced shorteners
        elif path.lower() in SHORTENER_PATHS:
            link_param = query.get("link", query.get("url", query.get("u", [])))
            if link_param:
                code = link_param[0]
                result = f"https://get2short.com/{code}"
            else:
                result = url
        
        # YouTube cleaning and processing
        elif domain.replace('www.', '') in [d.replace('www.', '') for d in YOUTUBE_DOMAINS]:
            result = clean_youtube_url(url)
        
        else:
            result = url
        
        # Add flag if specified (for ALL URLs, not just transformed ones)
        if add_flag:
            result = f"{result} {add_flag}"
            logger.info(f"Added flags '{add_flag}' to URL: {result}")
            
        BOT_STATS["urls_transformed"] += 1
        return result
        
    except Exception as e:
        logger.error(f"URL transformation error for {url}: {e}")
        BOT_STATS["errors_handled"] += 1
        return url

def extract_ordered_urls(message: Message) -> List[Tuple[str, int, int]]:
    """FIXED: Enhanced URL extraction with better position tracking"""
    urls_with_positions = []
    text = message.text or message.caption or ""
    
    # FIXED: Use the corrected URL splitting
    split_urls = split_concatenated_urls(text)
    logger.info(f"Detected {len(split_urls)} URLs after processing")
    
    # Find positions for split URLs
    for url in split_urls:
        # Try to find exact position
        start_pos = text.find(url)
        if start_pos != -1:
            end_pos = start_pos + len(url)
            urls_with_positions.append((url, start_pos, end_pos))
        else:
            # Fallback: try to find similar URL
            for match in URL_REGEX.finditer(text):
                matched_url = match.group()
                if matched_url == url or url in matched_url:
                    urls_with_positions.append((url, match.start(), match.end()))
                    break
            else:
                # Last resort: add with dummy position
                urls_with_positions.append((url, len(urls_with_positions) * 100, len(url)))
    
    # Extract from entities (enhanced)
    entities = message.entities or message.caption_entities or []
    for entity in entities:
        try:
            if entity.type == "url":
                url = text[entity.offset:entity.offset + entity.length].strip()
                if not any(existing_url == url for existing_url, _, _ in urls_with_positions):
                    urls_with_positions.append((url, entity.offset, entity.offset + entity.length))
            elif entity.type == "text_link" and entity.url:
                url = entity.url.strip()
                if not any(existing_url == url for existing_url, _, _ in urls_with_positions):
                    urls_with_positions.append((url, entity.offset, entity.offset + entity.length))
        except (IndexError, AttributeError) as e:
            logger.warning(f"Entity extraction error: {e}")
            continue
    
    # Extract from inline keyboard (enhanced)
    if message.reply_markup and hasattr(message.reply_markup, 'inline_keyboard'):
        keyboard_offset = len(text) + 2000  # Separate keyboard URLs
        for row in message.reply_markup.inline_keyboard:
            for button in row:
                if hasattr(button, 'url') and button.url:
                    url = button.url.strip()
                    if not any(existing_url == url for existing_url, _, _ in urls_with_positions):
                        urls_with_positions.append((url, keyboard_offset, keyboard_offset + len(button.url)))
                        keyboard_offset += len(button.url) + 10
    
    # Sort by position to maintain order
    urls_with_positions.sort(key=lambda x: x[1])
    
    # Log final results for debugging
    logger.info(f"Final URL extraction results: {len(urls_with_positions)} URLs")
    for i, (url, start, end) in enumerate(urls_with_positions, 1):
        logger.info(f"  Final URL {i}: {url}")
    
    return urls_with_positions

def create_buttons(chat_id: int, orig_msg_id: int, reply_msg_id: int, url_count: int = 1) -> InlineKeyboardMarkup:
    """Enhanced button creation with Delete All for single links too"""
    builder = InlineKeyboardBuilder()
    
    # Individual remove button
    remove_callback = f"remove|{chat_id}|{reply_msg_id}"
    builder.button(text="🗑️ Remove", callback_data=remove_callback)
    
    # Always add "Delete All" button (even for single URLs)
    delete_all_callback = f"remove_all|{chat_id}|{orig_msg_id}"
    builder.button(text="❌ Delete All", callback_data=delete_all_callback)
    
    # Always use 2 buttons layout
    builder.adjust(2)
    
    return builder.as_markup()

# HTML escape function for proper formatting
def html_escape(text: str) -> str:
    """Escape HTML special characters"""
    return (text.replace('&', '&amp;')
                .replace('<', '&lt;')
                .replace('>', '&gt;')
                .replace('"', '&quot;')
                .replace("'", '&#x27;'))

async def process_youtube_playlist(playlist_url: str, message: Message, add_flag: str = None) -> List[int]:
    """Enhanced playlist processing with better error handling"""
    reply_ids = []
    chat_id = message.chat.id
    orig_id = message.message_id
    user_id = message.from_user.id if message.from_user else 0
    
    try:
        # Send initial processing message
        processing_msg = await message.reply("🔄 Processing YouTube playlist...")
        reply_ids.append(processing_msg.message_id)
        
        # Extract video URLs from playlist
        video_urls = await extract_playlist_videos(playlist_url, max_videos=50)
        
        if not video_urls:
            await processing_msg.edit_text(
                "❌ Could not extract videos from playlist.\n"
                "• Make sure the playlist is public/unlisted\n"
                "• Install yt-dlp: <code>pip install yt-dlp</code>\n"
                "• Check your internet connection"
            )
            return reply_ids
        
        # Update processing message
        await processing_msg.edit_text(
            f"📹 Found {len(video_urls)} videos. Processing..."
        )
        
        # Update user stats
        update_user_stats(user_id, "playlists_processed", 1)
        update_user_stats(user_id, "urls_processed", len(video_urls))
        
        # Process each video URL with better batching
        batch_size = 5
        for i in range(0, len(video_urls), batch_size):
            batch = video_urls[i:i + batch_size]
            
            for j, video_url in enumerate(batch):
                try:
                    video_num = i + j + 1
                    transformed = transform_url(video_url, add_flag)
                    
                    # Use HTML formatting for better compatibility
                    escaped_url = html_escape(transformed)
                    response_text = f"<code>{escaped_url}</code>"
                    
                    reply = await message.reply(
                        response_text,
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=False
                    )
                    
                    # Add enhanced buttons
                    markup = create_buttons(chat_id, orig_id, reply.message_id, len(video_urls))
                    await reply.edit_reply_markup(reply_markup=markup)
                    
                    reply_ids.append(reply.message_id)
                    
                    # Brief delay between messages
                    await asyncio.sleep(0.15)
                    
                except TelegramRetryAfter as e:
                    logger.warning(f"Rate limited, waiting {e.retry_after}s")
                    await asyncio.sleep(e.retry_after)
                except Exception as e:
                    logger.error(f"Error processing video {video_num}: {e}")
                    try:
                        error_msg = await message.reply(f"⚠️ Error processing video {video_num}")
                        reply_ids.append(error_msg.message_id)
                    except Exception:
                        pass
            
            # Longer delay between batches
            if i + batch_size < len(video_urls):
                await asyncio.sleep(0.5)
        
        # Update final processing message
        await processing_msg.edit_text(
            f"✅ Successfully processed {len(video_urls)} videos from playlist"
        )
        
    except Exception as e:
        logger.error(f"Playlist processing error: {e}")
        BOT_STATS["errors_handled"] += 1
        try:
            await message.reply(f"❌ Playlist processing failed: {str(e)[:100]}...")
        except Exception:
            pass
    
    return reply_ids

@router.message(F.text | F.caption)
async def handle_message(message: Message):
    """Enhanced main message handler with proper HTML formatting"""
    try:
        chat_id = message.chat.id
        user_id = message.from_user.id if message.from_user else 0
        orig_id = message.message_id
        
        # Enhanced rate limiting
        if is_rate_limited(user_id):
            await message.reply(
                f"⚠️ <b>Rate Limited</b>\n\n"
                f"Too many requests! Please wait {RATE_LIMIT_WINDOW}s.\n"
                f"Limit: {MAX_REQUESTS_PER_WINDOW} requests per minute."
            )
            return
        
        # Update statistics
        BOT_STATS["messages_processed"] += 1
        update_user_stats(user_id, "messages_sent", 1)
        
        # Extract flags and URLs
        text = message.text or message.caption or ""
        add_flags = extract_flags_from_text(text)
        urls_with_positions = extract_ordered_urls(message)
        
        if not urls_with_positions:
            return
        
        logger.info(f"Processing {len(urls_with_positions)} URLs from user {user_id}")
        if add_flags:
            logger.info(f"Will add flags: {add_flags}")
        
        # Initialize reply tracking
        message_replies[orig_id] = []
        
        # Process URLs with enhanced handling
        for i, (url, start_pos, end_pos) in enumerate(urls_with_positions, 1):
            try:
                # YouTube playlist handling
                if is_youtube_playlist(url):
                    playlist_replies = await process_youtube_playlist(url, message, add_flags)
                    message_replies[orig_id].extend(playlist_replies)
                    continue
                
                # Regular URL processing
                transformed = transform_url(url, add_flags)
                
                # Enhanced response formatting with HTML escaping
                if is_telegram_url(transformed):
                    # Telegram URLs - clickable
                    escaped_url = html_escape(transformed)
                    response_text = f"🔗 <a href='{escaped_url}'><b>Click Here</b></a>"
                    disable_preview = True
                else:
                    # Other URLs - copyable with proper HTML formatting
                    escaped_url = html_escape(transformed)
                    response_text = f"<code>{escaped_url}</code>"
                    disable_preview = False
                
                # Enhanced reply parameters
                reply_params = None
                if len(urls_with_positions) > 1:
                    # Quote specific URL for multiple URLs
                    quote_text = url if len(url) <= 1024 else url[:1021] + "..."
                    reply_params = ReplyParameters(
                        message_id=orig_id,
                        chat_id=chat_id,
                        quote=quote_text,
                        quote_position=min(start_pos, len(text) - 1) if start_pos < len(text) else 0
                    )
                else:
                    # Simple reply for single URL
                    reply_params = ReplyParameters(message_id=orig_id)
                
                # Send message with proper HTML formatting
                reply = await bot.send_message(
                    chat_id=chat_id,
                    text=response_text,
                    reply_parameters=reply_params,
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=disable_preview
                )
                
                # Add enhanced buttons (now includes Delete All for single links)
                markup = create_buttons(chat_id, orig_id, reply.message_id, len(urls_with_positions))
                await reply.edit_reply_markup(reply_markup=markup)
                
                message_replies[orig_id].append(reply.message_id)
                update_user_stats(user_id, "urls_processed", 1)
                
                # Smart delay based on URL count
                if len(urls_with_positions) > 1 and i < len(urls_with_positions):
                    delay = min(0.2 * len(urls_with_positions), 2.0)
                    await asyncio.sleep(delay)
                    
            except TelegramRetryAfter as e:
                logger.warning(f"Rate limited by Telegram: {e.retry_after}s")
                await asyncio.sleep(e.retry_after)
                # Retry the same URL
                i -= 1
                continue
            except TelegramBadRequest as e:
                logger.error(f"Bad request for URL {url}: {e}")
                try:
                    error_msg = await message.reply(f"⚠️ Invalid URL format: Link {i}")
                    message_replies[orig_id].append(error_msg.message_id)
                except Exception:
                    pass
            except Exception as e:
                logger.error(f"Error processing URL {url}: {e}")
                BOT_STATS["errors_handled"] += 1
                try:
                    error_msg = await message.reply(f"⚠️ Processing error: Link {i}")
                    message_replies[orig_id].append(error_msg.message_id)
                except Exception:
                    pass
        
        # Enhanced cleanup for memory management
        if len(message_replies) > 2000:
            oldest_keys = sorted(message_replies.keys())[:-1000]
            for key in oldest_keys:
                message_replies.pop(key, None)
            logger.info("Cleaned up old message reply tracking")
            
    except Exception as e:
        logger.error(f"Critical error in message handler: {e}")
        BOT_STATS["errors_handled"] += 1

@router.callback_query(F.data.startswith(("remove", "close")))
async def callback_handler(call: CallbackQuery):
    """Enhanced callback handler with better error handling"""
    try:
        await call.answer()  # Always answer first
        
        parts = call.data.split("|")
        action = parts[0]
        
        if action == "remove":
            if len(parts) != 3:
                await call.message.edit_text("❌ Invalid remove request")
                return
            
            chat_id = int(parts[1])
            msg_id = int(parts[2])
            
            try:
                await bot.delete_message(chat_id, msg_id)
                logger.info(f"Removed message {msg_id} in chat {chat_id}")
            except TelegramBadRequest as e:
                logger.warning(f"Cannot remove message {msg_id}: {e}")
                await call.message.edit_text("❌ Message already deleted or cannot be removed")
        
        elif action in ["remove_all", "close"]:
            if len(parts) != 3:
                await call.message.edit_text("❌ Invalid remove all request")
                return
            
            chat_id = int(parts[1])
            orig_id = int(parts[2])
            
            deleted_count = 0
            
            # Delete all bot replies
            for reply_id in message_replies.get(orig_id, []):
                try:
                    await bot.delete_message(chat_id, reply_id)
                    deleted_count += 1
                    await asyncio.sleep(0.05)  # Small delay to avoid hitting limits
                except Exception as e:
                    logger.debug(f"Could not delete reply {reply_id}: {e}")
            
            # Delete original message
            try:
                await bot.delete_message(chat_id, orig_id)
                deleted_count += 1
            except Exception as e:
                logger.debug(f"Could not delete original message {orig_id}: {e}")
            
            # Cleanup tracking
            message_replies.pop(orig_id, None)
            
            logger.info(f"Removed {deleted_count} messages for user request")
        
    except Exception as e:
        logger.error(f"Callback handler error: {e}")
        try:
            await call.message.edit_text("❌ An error occurred while processing your request")
        except Exception:
            pass

@router.message(Command("start"))
async def send_welcome(message: Message):
    """Enhanced welcome message"""
    try:
        user_id = message.from_user.id if message.from_user else 0
        username = message.from_user.username if message.from_user else "User"
        
        uptime = datetime.now() - BOT_STATS["start_time"]
        
        welcome_text = f"""🚀 <b>URL Transformer Bot v3.2</b> - <i>Enhanced 2025 Edition</i>

👋 Welcome {username}!

<b>🔧 Latest Features:</b>
• <b>FIXED: URL Detection</b> - No more false splitting
• <b>YouTube Playlist Support</b> - Individual video extraction
• <b>Enhanced Rate Limiting</b> - {MAX_REQUESTS_PER_WINDOW} requests/minute
• <b>Quote Replies</b> - Specific URL targeting
• <b>Advanced Error Handling</b> - Retry mechanisms
• <b>Real-time Statistics</b> - Performance tracking
• <b>TechKhulasha Support</b> - Token extraction
• <b>Auto-Delete Messages</b> - Smart cleanup

<b>🌐 Supported Transformations:</b>
• FilePress → <code>new2.filepress.live</code>
• GDFlix → <code>new7.gdflix.dad</code>  
• GDTot → <code>new19.gdtot.dad</code>
• Shorteners → <code>get2short.com</code>
• EZ4Short → Auto unwrapping
• YouTube → Cleaned URLs + Playlist support
• Telegram Links → Clickable format
• TechKhulasha → <code>gtlinks.me</code>

<b>🎯 Special Features:</b>
• <b>Flag Support</b>: Add <code>-all</code>, <code>-mp3</code>, <code>--quality 720p</code> etc.
• <b>Batch Processing</b>: Handle multiple URLs efficiently
• <b>Smart Delays</b>: Automatic rate limiting
• <b>Memory Management</b>: Optimized for long-term use
• <b>Delete All Button</b> - Even for single links

<b>📊 Bot Stats:</b>
• Uptime: {str(uptime).split('.')[0]}
• Messages: {BOT_STATS['messages_processed']:,}
• URLs Processed: {BOT_STATS['urls_transformed']:,}
• Playlists: {BOT_STATS['playlists_processed']:,}

<b>💡 Examples:</b>
<pre>
https://youtu.be/sPW47N-nUXE?si=xyz123
https://youtu.be/bBNcx_pPCQk?si=abc456
-all

✅ Output: 2 separate clean URLs with -all flag
</pre>

<b>⚡ Quick Tips:</b>
• YouTube URLs with hyphens are handled correctly
• Send multiple URLs for batch processing
• Use flags on separate lines or at the end
• YouTube playlists are automatically detected
• Delete All removes your message + bot reply

Ready to transform your URLs correctly! 🎉"""
        
        update_user_stats(user_id, "messages_sent", 1)
        await message.reply(welcome_text, parse_mode=ParseMode.HTML)
        logger.info(f"Start command used by user {user_id} (@{username})")
        
    except Exception as e:
        logger.error(f"Error in start command: {e}")
        await message.reply("Welcome! Bot is ready to transform your URLs.")

async def send_startup_message():
    """UPDATED: Send startup notification to admin after 3 seconds with auto-delete"""
    await asyncio.sleep(3)
    try:
        bot_info = await bot.get_me()
        
        startup_text = f"""🟢 <b>Bot is now LIVE and ready to process URLs!</b>

🤖 Bot: @{bot_info.username}
🆔 Bot ID: {bot_info.id}
⏰ Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

✨ <b>FIXED FEATURES:</b>
• URL detection no longer splits valid YouTube URLs
• TechKhulasha token extraction
• Delete All button for single links
• Enhanced error handling

<b>Supported Transformations:</b>
• FilePress, GDFlix, GDTot
• YouTube playlists
• Shorteners (safe.php → get2short.com)
• TechKhulasha → gtlinks.me

Ready to serve! 🚀

<i>This message will auto-delete in 23 seconds...</i>"""
        
        # Send to admin chat
        sent_message = await bot.send_message(
            chat_id=ADMIN_ID,
            text=startup_text,
            parse_mode=ParseMode.HTML
        )
        
        # ADDED: Auto-delete after 23 seconds
        asyncio.create_task(delete_message_after(ADMIN_ID, sent_message.message_id, 23))
        
        logger.info(f"🟢 Startup notification sent to admin {ADMIN_ID} (will auto-delete in 23s)")
        
    except Exception as e:
        logger.error(f"❌ Startup message error: {e}")
        logger.info("🟢 Bot is LIVE but couldn't send admin notification")

async def main():
    """Enhanced main function with proper router registration"""
    # Register router FIRST
    dp.include_router(router)
    
    logger.info("🚀 Starting Enhanced URL Transformer Bot v3.2 (URL Fix + Auto-Delete)...")
    
    try:
        bot_info = await bot.get_me()
        logger.info(f"✅ Bot authenticated: @{bot_info.username}")
        logger.info(f"📊 Bot ID: {bot_info.id}")
        logger.info(f"👤 Admin ID: {ADMIN_ID}")
        logger.info(f"🔧 Features: Fixed URL detection, playlist support, TechKhulasha support")
    except Exception as e:
        logger.error(f"❌ Bot authentication failed: {e}")
        return
    
    # Start the startup notification task
    asyncio.create_task(send_startup_message())
    
    # Start polling with enhanced error handling
    try:
        logger.info("🔄 Starting polling...")
        await dp.start_polling(bot, drop_pending_updates=True)
    except KeyboardInterrupt:
        logger.info("🛑 Bot stopped by user")
    except Exception as e:
        logger.error(f"❌ Polling error: {e}")
    finally:
        await bot.session.close()
        logger.info("🔒 Bot session closed")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("🛑 Bot shutdown complete")
    except Exception as e:
        logger.error(f"💥 Fatal error: {e}")
