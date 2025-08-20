# Install required packages first
import os
os.system("pip install python-telegram-bot mutagen nest-asyncio")

import io
import asyncio
import nest_asyncio
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes, CommandHandler
from mutagen import File
from mutagen.id3 import ID3NoHeaderError, APIC
from mutagen.mp4 import MP4Cover
import html
import re

# Fix for Google Colab event loop
nest_asyncio.apply()

# Replace with your bot token
BOT_TOKEN = "7777543282:AAHGXR5ixjFrfW9NZQTwL3vByUpC-9Qblg4"

def escape_markdown(text):
    """Escape special characters for Telegram MarkdownV2"""
    if not text or text == 'Unknown':
        return text
    
    # Characters that need escaping in MarkdownV2
    escape_chars = r'_*[]()~`>#+-=|{}.!'
    
    # Escape each special character
    for char in escape_chars:
        text = text.replace(char, f'\\{char}')
    
    return text

def extract_youtube_links(metadata):
    """Extract YouTube links from metadata fields"""
    youtube_patterns = [
        r'(?:https?://)?(?:www\.)?(?:youtube\.com/watch\?v=|youtu\.be/)([a-zA-Z0-9_-]{11})',
        r'(?:https?://)?(?:www\.)?youtube\.com/embed/([a-zA-Z0-9_-]{11})',
        r'(?:https?://)?(?:music\.)?youtube\.com/watch\?v=([a-zA-Z0-9_-]{11})'
    ]
    
    youtube_links = []
    
    # Search in all metadata fields
    for field_name, field_value in metadata.items():
        if field_value and field_value != 'Unknown':
            text = str(field_value)
            for pattern in youtube_patterns:
                matches = re.findall(pattern, text, re.IGNORECASE)
                for match in matches:
                    youtube_url = f"https://youtube.com/watch?v={match}"
                    if youtube_url not in youtube_links:
                        youtube_links.append(youtube_url)
    
    return youtube_links

def extract_metadata(audio_file, file_name, file_size=None):
    """Extract and format metadata from audio file"""
    metadata = {
        'filename': file_name or 'Unknown',
        'title': 'Unknown',
        'artist': 'Unknown',
        'album': 'Unknown',
        'album_artist': 'Unknown',
        'date': 'Unknown',
        'genre': 'Unknown',
        'comment': '',
        'duration': 'Unknown',
        'bitrate': 'Unknown',
        'file_size': 'Unknown'
    }
    
    # Add file size if provided
    if file_size:
        if file_size < 1024:
            metadata['file_size'] = f"{file_size} B"
        elif file_size < 1024 * 1024:
            metadata['file_size'] = f"{file_size / 1024:.1f} KB"
        else:
            metadata['file_size'] = f"{file_size / (1024 * 1024):.1f} MB"
    
    if not audio_file:
        return metadata
    
    try:
        # Common tags mapping for different formats
        tag_mappings = {
            # MP3 (ID3)
            'TIT2': 'title',
            'TPE1': 'artist', 
            'TALB': 'album',
            'TPE2': 'album_artist',
            'TDRC': 'date',
            'TYER': 'date',
            'TCON': 'genre',
            'COMM::eng': 'comment',
            # Vorbis comments (FLAC, OGG)
            'TITLE': 'title',
            'ARTIST': 'artist',
            'ALBUM': 'album',
            'ALBUMARTIST': 'album_artist',
            'DATE': 'date',
            'YEAR': 'date',
            'GENRE': 'genre',
            'COMMENT': 'comment',
            # MP4
            '©nam': 'title',
            '©ART': 'artist',
            '©alb': 'album',
            'aART': 'album_artist',
            '©day': 'date',
            '©gen': 'genre',
            '©cmt': 'comment'
        }
        
        # Extract metadata based on format
        for key, value in audio_file.items():
            if key in tag_mappings:
                field = tag_mappings[key]
                if isinstance(value, list) and value:
                    metadata[field] = str(value[0])
                else:
                    metadata[field] = str(value)
        
        # Duration and bitrate
        if hasattr(audio_file, 'info'):
            info = audio_file.info
            if hasattr(info, 'length') and info.length:
                mins, secs = divmod(int(info.length), 60)
                metadata['duration'] = f"{mins}:{secs:02d}"
            if hasattr(info, 'bitrate') and info.bitrate:
                metadata['bitrate'] = f"{info.bitrate} kbps"
                
    except Exception as e:
        print(f"Error extracting metadata: {e}")
    
    return metadata

async def extract_album_art(file_path):
    """Extract album art from audio file"""
    try:
        audio_file = File(file_path)
        
        if audio_file is None:
            return None, None
            
        # Handle different audio formats
        if hasattr(audio_file, 'mime') and 'audio/mpeg' in str(audio_file.mime):  # MP3
            try:
                for key in audio_file.keys():
                    if key.startswith('APIC:'):
                        return audio_file[key].data, audio_file
            except:
                pass
                
        elif hasattr(audio_file, 'mime') and 'audio/mp4' in str(audio_file.mime):  # M4A/MP4
            if 'covr' in audio_file:
                return bytes(audio_file['covr'][0]), audio_file
                
        elif hasattr(audio_file, 'mime') and 'audio/flac' in str(audio_file.mime):  # FLAC
            if hasattr(audio_file, 'pictures') and audio_file.pictures:
                return audio_file.pictures[0].data, audio_file
                
        elif hasattr(audio_file, 'mime') and 'audio/ogg' in str(audio_file.mime):  # OGG
            if 'metadata_block_picture' in audio_file:
                import base64
                from mutagen.flac import Picture
                pic_data = base64.b64decode(audio_file['metadata_block_picture'][0])
                pic = Picture(pic_data)
                return pic.data, audio_file
                
    except Exception as e:
        print(f"Error extracting album art: {e}")
        return None, None
    
    return None, audio_file

def create_metadata_text(metadata, thumbnail_size=None):
    """Create formatted metadata text for Telegram"""
    text = "*🎵 Music File Information*\n\n"
    
    # File info
    text += f"📁 *File:* {escape_markdown(metadata['filename'])}\n"
    text += f"📊 *File Size:* {escape_markdown(metadata['file_size'])}\n"
    text += f"🎧 *Duration:* {escape_markdown(metadata['duration'])}\n"
    text += f"💿 *Bitrate:* {escape_markdown(metadata['bitrate'])}\n"
    
    # Add thumbnail size if available
    if thumbnail_size:
        if thumbnail_size < 1024:
            thumb_size_str = f"{thumbnail_size} B"
        elif thumbnail_size < 1024 * 1024:
            thumb_size_str = f"{thumbnail_size / 1024:.1f} KB"
        else:
            thumb_size_str = f"{thumbnail_size / (1024 * 1024):.1f} MB"
        text += f"🖼️ *Thumbnail Size:* {escape_markdown(thumb_size_str)}\n"
    
    text += "\n"
    
    # Song info
    text += f"🎼 *Title:* {escape_markdown(metadata['title'])}\n"
    text += f"👤 *Artist:* {escape_markdown(metadata['artist'])}\n"
    text += f"💽 *Album:* {escape_markdown(metadata['album'])}\n"
    text += f"🎨 *Album Artist:* {escape_markdown(metadata['album_artist'])}\n"
    text += f"📅 *Year:* {escape_markdown(metadata['date'])}\n"
    text += f"🎭 *Genre:* {escape_markdown(metadata['genre'])}\n"
    
    if metadata['comment']:
        text += f"💬 *Comment:* {escape_markdown(metadata['comment'])}\n"
    
    return text

async def handle_audio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle audio files sent to the bot"""
    try:
        # Send initial message
        processing_msg = await update.message.reply_text("🎵 Processing your music file...")
        
        # Get the audio file
        audio_file = update.message.audio or update.message.document
        
        if not audio_file:
            await processing_msg.edit_text("❌ No audio file detected!")
            return
            
        # Get file size
        file_size = audio_file.file_size
        
        # Download the file
        file = await context.bot.get_file(audio_file.file_id)
        file_name = audio_file.file_name or f"audio_{audio_file.file_id[:8]}"
        file_path = f"/tmp/{file_name}"
        await file.download_to_drive(file_path)
        
        # Extract album art and metadata
        album_art_data, mutagen_file = await extract_album_art(file_path)
        
        # Get metadata with file size
        metadata = extract_metadata(mutagen_file, file_name, file_size)
        
        # Extract YouTube links from metadata
        youtube_links = extract_youtube_links(metadata)
        
        # Calculate thumbnail size if album art exists
        thumbnail_size = len(album_art_data) if album_art_data else None
        
        # Create formatted metadata text
        metadata_text = create_metadata_text(metadata, thumbnail_size)
        
        # Delete processing message
        await processing_msg.delete()
        
        if album_art_data:
            # Send the album art with metadata as reply to original message
            photo_stream = io.BytesIO(album_art_data)
            photo_stream.name = 'album_art.jpg'
            
            await update.message.reply_photo(
                photo=photo_stream,
                caption=metadata_text,
                parse_mode='MarkdownV2',
                reply_to_message_id=update.message.message_id
            )
            
            # Send YouTube links if found
            if youtube_links:
                yt_text = "*🎬 YouTube Links Found:*\n\n"
                for i, link in enumerate(youtube_links, 1):
                    yt_text += f"{i}\\. {escape_markdown(link)}\n"
                
                await update.message.reply_text(
                    yt_text,
                    parse_mode='MarkdownV2',
                    disable_web_page_preview=True,
                    reply_to_message_id=update.message.message_id
                )
        else:
            # No album art found - reply to original message with YouTube link and metadata
            if youtube_links:
                # Reply with YouTube links first
                yt_text = "*🎬 No album art found, but here are YouTube links:*\n\n"
                for i, link in enumerate(youtube_links, 1):
                    yt_text += f"{i}\\. {escape_markdown(link)}\n"
                
                await update.message.reply_text(
                    yt_text,
                    parse_mode='MarkdownV2',
                    disable_web_page_preview=True,
                    reply_to_message_id=update.message.message_id
                )
                
                # Send metadata as second message
                await update.message.reply_text(
                    metadata_text,
                    parse_mode='MarkdownV2',
                    reply_to_message_id=update.message.message_id
                )
            else:
                # No album art and no YouTube links
                await update.message.reply_text(
                    f"😕 No album art or YouTube links found\\.\n\n{metadata_text}",
                    parse_mode='MarkdownV2',
                    reply_to_message_id=update.message.message_id
                )
            
        # Clean up
        if os.path.exists(file_path):
            os.remove(file_path)
            
    except Exception as e:
        await update.message.reply_text(f"❌ Error processing file: {str(e)}")
        print(f"Error in handle_audio: {e}")

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start command"""
    welcome_message = """
*🎵 Music Album Art \\& Metadata Bot 🎵*

Send me any music file and I'll extract:
• 🎨 Album art/thumbnail
• 📋 Complete metadata \\(title, artist, album, etc\\.\\)
• 📊 Technical info \\(duration, bitrate\\)
• 🎬 YouTube links \\(if found in metadata\\)

*Supported formats:*
• MP3 \\(\\.mp3\\)
• M4A/MP4 \\(\\.m4a, \\.mp4\\)  
• FLAC \\(\\.flac\\)
• OGG \\(\\.ogg\\)

Just send your music file and I'll show you everything\\! 🎶
    """
    await update.message.reply_text(welcome_message, parse_mode='MarkdownV2')

async def main():
    """Main function to run the bot"""
    print("🤖 Starting Telegram Album Art Bot...")
    print("📝 Make sure to replace BOT_TOKEN with your actual bot token!")
    
    if BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
        print("❌ Please set your bot token first!")
        return
    
    # Create application
    application = Application.builder().token(BOT_TOKEN).build()
    
    # Add handlers
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(MessageHandler(filters.AUDIO, handle_audio))
    application.add_handler(MessageHandler(filters.Document.AUDIO, handle_audio))
    
    print("✅ Bot is running! Send music files to extract album art, metadata, and YouTube links.")
    
    # Run the bot (optimized for Google Colab)
    await application.initialize()
    await application.start()
    await application.updater.start_polling()
    
    try:
        # Keep running
        while True:
            await asyncio.sleep(0.1)  # Reduced sleep time for faster response
    except KeyboardInterrupt:
        print("\n🛑 Bot stopped!")
    finally:
        await application.updater.stop()
        await application.stop()
        await application.shutdown()

# Run the bot
if __name__ == "__main__":
    # Run the async main function
    asyncio.get_event_loop().run_until_complete(main())