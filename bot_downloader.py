import os
import logging
import asyncio
import shutil
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, CallbackQueryHandler, ContextTypes
import yt_dlp as youtube_dlp
import tempfile
from urllib.parse import urlparse
import time

# إعدادات البوت
BOT_TOKEN = "7897480507:AAFxEtAVHxlYPm4AtTC7xvZvX4j_5XTZ9G8"
BOT_OWNER = "كيرلو (KAERLO)"
BOT_USERNAME = "@Kaerlosecond_bot"
OWNER_USERNAME = "@KAERLO"

# إعداد التسجيل
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# قائمة المواقع المدعومة
SUPPORTED_SITES = [
    "youtube.com", "youtu.be", "vimeo.com", "dailymotion.com",
    "facebook.com", "instagram.com", "twitter.com", "tiktok.com",
    "twitch.tv", "soundcloud.com"
]

# قاموس لتخزين بيانات المستخدمين مع وقت الإنشاء
user_data = {}
user_sessions = {}  # لتتبع جلسات المستخدمين


class VideoDownloaderBot:
    def __init__(self):
        self.ydl_opts = {
            'quiet': True,
            'no_warnings': True,
        }

    def validate_url(self, url):
        """التحقق من صحة الرابط ودعم الموقع"""
        if not url:
            return False, "⚠️ الرابط فارغ!"

        try:
            parsed_url = urlparse(url)
            domain = parsed_url.netloc.lower()

            for site in SUPPORTED_SITES:
                if site in domain:
                    return True, "✅ الرابط صالح!"

            return False, "❌ الموقع غير مدعوم حاليًا!"
        except Exception as e:
            return False, f"❌ الرابط غير صالح: {str(e)}"

    async def safe_send_message(self, update, context, text, reply_markup=None, parse_mode=None):
        """إرسال رسالة بشكل آمن مع معالجة الأخطاء"""
        try:
            if parse_mode is None:
                parse_mode = 'Markdown' if self.is_safe_markdown(text) else None

            if update.message:
                return await update.message.reply_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
            elif update.callback_query:
                return await update.callback_query.message.reply_text(text, reply_markup=reply_markup,
                                                                      parse_mode=parse_mode)
            else:
                chat_id = update.effective_chat.id
                return await context.bot.send_message(chat_id, text, reply_markup=reply_markup, parse_mode=parse_mode)
        except Exception as e:
            if "Can't parse entities" in str(e):
                try:
                    if update.message:
                        return await update.message.reply_text(text, reply_markup=reply_markup, parse_mode=None)
                    elif update.callback_query:
                        return await update.callback_query.message.reply_text(text, reply_markup=reply_markup,
                                                                              parse_mode=None)
                    else:
                        chat_id = update.effective_chat.id
                        return await context.bot.send_message(chat_id, text, reply_markup=reply_markup, parse_mode=None)
                except Exception as e2:
                    logger.error(f"Error sending message without markdown: {e2}")
            logger.error(f"Error sending message: {e}")
            return None

    async def safe_edit_message(self, query, text, reply_markup=None, parse_mode=None):
        """تعديل الرسالة بشكل آمن"""
        try:
            if parse_mode is None:
                parse_mode = 'Markdown' if self.is_safe_markdown(text) else None
            await query.edit_message_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
            return True
        except Exception as e:
            if "Can't parse entities" in str(e):
                try:
                    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode=None)
                    return True
                except Exception as e2:
                    logger.error(f"Error editing message without markdown: {e2}")
            logger.error(f"Error editing message: {e}")
            return False

    def is_safe_markdown(self, text):
        """التحقق إذا كان النص آمناً لاستخدام Markdown"""
        if not text:
            return True

        dangerous_chars = ['_', '*', '[', ']', '(', ')', '~', '`', '>', '#', '+', '-', '=', '|', '{', '}', '.', '!']

        dangerous_count = sum(text.count(char) for char in dangerous_chars)
        if dangerous_count > len(text) * 0.1:
            return False

        if text.count('[') != text.count(']') or text.count('(') != text.count(')'):
            return False

        return True

    def clean_markdown(self, text):
        """تنظيف النص من رموز Markdown الخطيرة"""
        if not text:
            return text

        replacements = {
            '_': ' ',
            '*': ' ',
            '[': '(',
            ']': ')',
            '`': "'",
            '~': '-',
            '>': '»',
            '#': ' ',
            '|': ' ',
            '{': '(',
            '}': ')'
        }

        for old, new in replacements.items():
            text = text.replace(old, new)

        return text

    def get_video_format_options(self, quality, format_type):
        """الحصول على خيارات التنسيق المناسبة للعرض الصحيح"""
        if format_type == 'audio':
            return 'bestaudio[ext=m4a]/bestaudio'
        else:
            # استخدام تنسيقات تحافظ على نسبة العرض الصحيحة
            if quality == 'best':
                # أفضل تنسيق مع دعم نسبة العرض الأصلية
                return 'best[ext=mp4]/best[height<=1080]/best'
            else:
                # التأكد من الحفاظ على نسبة العرض
                return f'best[height<={quality}][ext=mp4]/best[height<={quality}]/best'

    async def download_and_send(self, url, quality, format_type, update, context):
        """الدالة الرئيسية للتحميل والإرسال"""
        user_id = update.effective_user.id
        chat_id = update.effective_chat.id
        status_msg = None
        temp_dir = None

        try:
            # إرسال رسالة التحميل
            status_msg = await self.safe_send_message(update, context, "🔄 جاري معالجة طلبك...")

            # إنشاء مجلد مؤقت
            temp_dir = tempfile.mkdtemp()

            # إعداد خيارات yt-dlp مع تحسينات العرض
            ydl_opts = {
                'outtmpl': os.path.join(temp_dir, '%(title).100s.%(ext)s'),
                'quiet': True,
            }

            # استخدام خيارات التنسيق المحسنة
            ydl_opts['format'] = self.get_video_format_options(quality, format_type)

            # الحصول على معلومات الفيديو
            with youtube_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                video_title = info.get('title', 'فيديو')
                video_duration = info.get('duration', 0)

                # تنظيف العنوان من رموز Markdown
                clean_title = self.clean_markdown(video_title)

                if video_duration > 3600:
                    raise Exception("⏰ الفيديو طويل جداً! الحد الأقصى ساعة واحدة.")

                if status_msg:
                    await status_msg.edit_text(f"🎬 {clean_title}\n\n⚡ جاري التحميل...")

                # التحميل
                ydl.download([url])

            # البحث عن الملف المحمل
            downloaded_file = None
            for file in os.listdir(temp_dir):
                file_path = os.path.join(temp_dir, file)
                if os.path.isfile(file_path):
                    downloaded_file = file_path
                    break

            if not downloaded_file:
                raise Exception("❌ لم يتم العثور على الملف المحمل")

            # التحقق من حجم الملف
            file_size = os.path.getsize(downloaded_file)
            if file_size > 50 * 1024 * 1024:
                raise Exception("📦 الملف كبير جداً! الحد الأقصى 50MB.")

            if status_msg:
                await status_msg.edit_text("📦 جاري رفع الملف...")

            # إعداد التسمية التوضيحية (بدون Markdown)
            file_ext = os.path.splitext(downloaded_file)[1].upper().replace('.', '')
            caption = (
                f"🎬 {clean_title}\n\n"
                f"⚡ تم التحميل بواسطة: {BOT_USERNAME}\n"
                f"👤 المطور: {BOT_OWNER}\n"
                f"📊 الجودة: {quality}p\n"
                f"📁 الصيغة: {file_ext}\n"
                f"💾 الحجم: {self.format_size(file_size)}\n"
                f"⏱️ المدة: {self.format_duration(video_duration)}\n\n"
                f"✨ {OWNER_USERNAME}"
            )

            # إرسال الملف حسب النوع مع تحسينات العرض
            await self.send_file_safely(context, chat_id, downloaded_file, format_type, caption)

            if status_msg:
                await status_msg.delete()

            return True, "✅ التحميل اكتمل بنجاح! 🎉"

        except Exception as e:
            logger.error(f"Error in download: {str(e)}")

            # تنظيف الملفات المؤقتة
            if temp_dir and os.path.exists(temp_dir):
                try:
                    await asyncio.sleep(2)
                    shutil.rmtree(temp_dir, ignore_errors=True)
                except Exception as cleanup_error:
                    logger.error(f"Cleanup error: {cleanup_error}")

            # إرسال رسالة الخطأ
            error_message = f"❌ حدث خطأ: {str(e)}"
            if status_msg:
                try:
                    await status_msg.edit_text(error_message)
                except:
                    await self.safe_send_message(update, context, error_message)
            else:
                await self.safe_send_message(update, context, error_message)

            return False, error_message

    async def send_file_safely(self, context, chat_id, file_path, format_type, caption):
        """إرسال الملف بشكل آمن مع تحسينات العرض"""
        temp_copy = file_path + ".copy"
        shutil.copy2(file_path, temp_copy)

        try:
            with open(temp_copy, 'rb') as file:
                if format_type == 'audio':
                    await context.bot.send_audio(
                        chat_id=chat_id,
                        audio=file,
                        caption=caption,
                        read_timeout=120,
                        write_timeout=120,
                        connect_timeout=120,
                        title="تحميل صوتي"
                    )
                else:
                    # إرسال الفيديو بدون تحديد أبعاد ثابتة للسماح بالعرض التلقائي
                    await context.bot.send_video(
                        chat_id=chat_id,
                        video=file,
                        caption=caption,
                        supports_streaming=True,
                        read_timeout=120,
                        write_timeout=120,
                        connect_timeout=120,
                        # إزالة الأبعاد الثابتة للسماح بالعرض التلقائي
                        # سيعرض الفيديو بنسبة العرض الأصلية
                    )
        finally:
            if os.path.exists(temp_copy):
                try:
                    os.unlink(temp_copy)
                except:
                    pass

    def format_size(self, size):
        """تنسيق حجم الملف"""
        for unit in ['B', 'KB', 'MB', 'GB']:
            if size < 1024.0:
                return f"{size:.1f} {unit}"
            size /= 1024.0
        return f"{size:.1f} TB"

    def format_duration(self, seconds):
        """تنسيق مدة الفيديو"""
        if seconds == 0:
            return "غير معروف"
        elif seconds < 60:
            return f"{int(seconds)} ثانية"
        elif seconds < 3600:
            minutes = seconds // 60
            seconds = seconds % 60
            return f"{int(minutes)} دقيقة {int(seconds)} ثانية"
        else:
            hours = seconds // 3600
            minutes = (seconds % 3600) // 60
            return f"{int(hours)} ساعة {int(minutes)} دقيقة"

    def create_quality_keyboard(self):
        """إنشاء لوحة مفاتيح للجودة"""
        keyboard = [
            [
                InlineKeyboardButton("أفضل جودة 🏆", callback_data="quality_best"),
                InlineKeyboardButton("1080p 🔥", callback_data="quality_1080")
            ],
            [
                InlineKeyboardButton("720p ⚡", callback_data="quality_720"),
                InlineKeyboardButton("480p 💫", callback_data="quality_480")
            ],
            [
                InlineKeyboardButton("360p 🎯", callback_data="quality_360")
            ]
        ]
        return InlineKeyboardMarkup(keyboard)

    def create_format_keyboard(self):
        """إنشاء لوحة مفاتيح للصيغة"""
        keyboard = [
            [
                InlineKeyboardButton("فيديو MP4 🎬", callback_data="format_video"),
                InlineKeyboardButton("صوت M4A 🎵", callback_data="format_audio")
            ],
            [
                InlineKeyboardButton("إلغاء ❌", callback_data="format_cancel")
            ]
        ]
        return InlineKeyboardMarkup(keyboard)


# إنشاء كائن البوت
bot = VideoDownloaderBot()


def cleanup_user_data():
    """تنظيف بيانات المستخدمين القديمة تلقائياً"""
    current_time = time.time()
    expired_users = []

    for user_id, session_data in user_sessions.items():
        if current_time - session_data.get('last_activity', 0) > 3600:  # ساعة واحدة
            expired_users.append(user_id)

    for user_id in expired_users:
        if user_id in user_data:
            del user_data[user_id]
        if user_id in user_sessions:
            del user_sessions[user_id]


def update_user_session(user_id):
    """تحديث نشاط المستخدم"""
    user_sessions[user_id] = {
        'last_activity': time.time(),
        'created_at': user_sessions.get(user_id, {}).get('created_at', time.time())
    }


def is_new_session(user_id):
    """التحقق إذا كانت جلسة جديدة"""
    if user_id not in user_sessions:
        return True

    session_data = user_sessions[user_id]
    current_time = time.time()

    # إذا مر أكثر من 30 دقيقة منذ آخر نشاط، تعتبر جلسة جديدة
    if current_time - session_data.get('last_activity', 0) > 1800:  # 30 دقيقة
        return True

    return False


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """رسالة الترحيب مع تنظيف الجلسات"""
    user = update.effective_user
    user_id = user.id

    # تنظيف البيانات القديمة
    cleanup_user_data()

    # إذا كانت جلسة جديدة، تنظيف البيانات القديمة
    if is_new_session(user_id):
        if user_id in user_data:
            del user_data[user_id]
        # بدء جلسة جديدة
        user_sessions[user_id] = {
            'last_activity': time.time(),
            'created_at': time.time(),
            'is_new': True
        }

    # تحديث نشاط المستخدم
    update_user_session(user_id)

    # نص ترحيبي آمن (بدون Markdown معقد)
    welcome_text = f"""
🎉 مرحباً {user.first_name}! 🎉

🚀 أهلاً بك في محمل الفيديوهات المحترف! ⚡

✨ المميزات:
• تحميل من اليوتيوب والفيس بوك وغيرها
• خيارات متعددة للجودة والصيغة
• سرعة فائقة في التحميل
• جودة عالية وعرض ممتاز

👤 المطور: {BOT_OWNER}
🤖 البوت: {BOT_USERNAME}

📋 الحدود:
• الحد الأقصى للملف: 50MB
• الحد الأقصى للمدة: ساعة واحدة

🎯 أرسل رابط الفيديو لبدء التحميل!
"""

    keyboard = [
        [InlineKeyboardButton("📖 طريقة الاستخدام", callback_data="help")],
        [InlineKeyboardButton("🌟 تواصل مع المطور", url=f"https://t.me/{OWNER_USERNAME[1:]}")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await bot.safe_send_message(update, context, welcome_text, reply_markup, parse_mode=None)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """رسالة المساعدة - نص آمن"""
    user_id = update.effective_user.id
    update_user_session(user_id)

    help_text = f"""
📖 دليل استخدام البوت - {BOT_OWNER}

🎯 خطوات التحميل السريعة:
1. أرسل رابط الفيديو 🔗
   مثال: https://www.youtube.com/watch?v=...

2. اختر الجودة المطلوبة 📊
   - أفضل جودة 🏆 (مستحسن)
   - 1080p, 720p, 480p, 360p

3. اختر نوع الملف 🎵
   - فيديو MP4 🎬
   - صوت M4A 🎵

4. انتظر اكتمال التحميل ⏳
   - سيصلك الملف خلال ثواني

⚡ المواقع المدعومة:
• YouTube, Facebook, Instagram
• Twitter, TikTok, Vimeo
• Dailymotion, SoundCloud, Twitch

📋 معلومات مهمة:
• الحد الأقصى: 50MB ⚠️
• المدة القصوى: ساعة ⏰
• الجودة: متعددة الخيارات 📈

🛠 للمساعدة التقنية:
{OWNER_USERNAME}
"""

    keyboard = [
        [InlineKeyboardButton("🚀 بدء التحميل", callback_data="start_download")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="back_to_start")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    if update.callback_query:
        await bot.safe_edit_message(update.callback_query, help_text, reply_markup, parse_mode=None)
    else:
        await bot.safe_send_message(update, context, help_text, reply_markup, parse_mode=None)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالجة الرسائل النصية"""
    user_id = update.effective_user.id
    text = update.message.text

    # تحديث نشاط المستخدم
    update_user_session(user_id)

    # إذا كانت جلسة جديدة، تنظيف البيانات القديمة
    if is_new_session(user_id) and user_id in user_data:
        del user_data[user_id]
        user_sessions[user_id] = {
            'last_activity': time.time(),
            'created_at': time.time(),
            'is_new': False
        }

    if text.startswith(('http://', 'https://')):
        is_valid, message = bot.validate_url(text)

        if not is_valid:
            await bot.safe_send_message(update, context, message, parse_mode=None)
            return

        user_data[user_id] = {'url': text, 'step': 'quality'}

        response_text = """
✅ تم التحقق من الرابط بنجاح!

📊 الآن اختر الجودة المطلوبة:
💡 ننصح باختيار 'أفضل جودة' للحصول على أفضل نتيجة
"""
        await bot.safe_send_message(
            update, context,
            response_text,
            bot.create_quality_keyboard(),
            parse_mode=None
        )
    else:
        response_text = """
🔗 يرجى إرسال رابط فيديو صحيح

📝 مثال:
https://www.youtube.com/watch?v=...
https://www.facebook.com/watch?v=...

💡 ملاحظة: تأكد من أن الرابط من أحد المواقع المدعومة
"""
        await bot.safe_send_message(
            update, context,
            response_text,
            parse_mode=None
        )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالجة الضغط على الأزرار"""
    query = update.callback_query
    user_id = update.effective_user.id
    data = query.data

    # تحديث نشاط المستخدم
    update_user_session(user_id)

    await query.answer()

    if data == "help":
        await help_command(update, context)
        return

    if data == "start_download":
        response_text = """
🚀 لبدء التحميل:

1. أرسل رابط الفيديو مباشرة إلى البوت
2. اتبع التعليمات التي ستظهر

🔗 مثال: https://www.youtube.com/watch?v=...
"""
        await bot.safe_edit_message(query, response_text, parse_mode=None)
        return

    if data == "back_to_start":
        await start(update, context)
        return

    # إذا كانت جلسة جديدة أو بيانات منتهية
    if is_new_session(user_id) or user_id not in user_data:
        if data.startswith(('quality_', 'format_')):
            response_text = """
🔁 جلسة جديدة!

🔗 لبدء تحميل جديد:
1. أرسل رابط الفيديو مرة أخرى
2. اتبع الخطوات من البداية

💡 تم تنظيف جميع البيانات السابقة لضمان أداء أفضل
"""
            await bot.safe_edit_message(query, response_text, parse_mode=None)

            # تنظيف بيانات المستخدم
            if user_id in user_data:
                del user_data[user_id]
            return

    if user_id not in user_data:
        return

    user_info = user_data[user_id]

    if data.startswith('quality_'):
        quality = data.split('_')[1]
        user_info['quality'] = quality
        user_info['step'] = 'format'

        quality_names = {
            'best': 'أفضل جودة 🏆',
            '1080': '1080p 🔥',
            '720': '720p ⚡',
            '480': '480p 💫',
            '360': '360p 🎯'
        }

        response_text = f"""
🎯 تم اختيار الجودة: {quality_names[quality]}

🎵 الآن اختر نوع الملف:
• 🎬 فيديو MP4 (مع صوت وصورة)
• 🎵 صوت M4A (صوت فقط)

💡 اختر حسب احتياجك
"""
        await bot.safe_edit_message(
            query,
            response_text,
            bot.create_format_keyboard(),
            parse_mode=None
        )

    elif data.startswith('format_'):
        if data == 'format_cancel':
            response_text = """
❌ تم إلغاء العملية

🚀 يمكنك البدء من جديد بإرسال رابط آخر
"""
            await bot.safe_edit_message(query, response_text, parse_mode=None)
            if user_id in user_data:
                del user_data[user_id]
            return

        format_type = data.split('_')[1]
        user_info['format'] = format_type

        format_names = {
            'video': 'فيديو MP4 🎬',
            'audio': 'صوت M4A 🎵'
        }

        response_text = f"""
⚡ جاري التحميل...

📊 الجودة: {user_info['quality']}p
📁 النوع: {format_names[format_type]}
⏳ قد يستغرق من 10-60 ثانية حسب الحجم

💾 جاري المعالجة...
"""
        await bot.safe_edit_message(query, response_text, parse_mode=None)

        success, message = await bot.download_and_send(
            user_info['url'],
            user_info['quality'],
            format_type,
            update,
            context
        )

        if not success:
            await bot.safe_edit_message(query, message, parse_mode=None)

        if user_id in user_data:
            del user_data[user_id]


async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالجة الأخطاء"""
    logger.error(f"Error: {context.error}")

    try:
        if update:
            error_text = f"""
❌ حدث خطأ غير متوقع!

يرجى المحاولة مرة أخرى أو الاتصال بالمطور:
{OWNER_USERNAME}
"""
            await bot.safe_send_message(
                update, context,
                error_text,
                parse_mode=None
            )
    except Exception as e:
        logger.error(f"Error in error handler: {e}")


def main():
    """الدالة الرئيسية لتشغيل البوت"""
    try:
        if BOT_TOKEN == "ضع_توكن_البوت_هنا":
            print("❌ خطأ: يجب وضع توكن البوت الحقيقي!")
            print(f"👤 المطور: {BOT_OWNER}")
            print(f"🤖 البوت: {BOT_USERNAME}")
            print("\n📝 الخطوات:")
            print("1. ابحث عن @BotFather في تيليجرام")
            print("2. أنشئ بوت جديد واحصل على التوكن")
            print("3. استبدل 'ضع_توكن_البوت_هنا' بالتوكن الحقيقي")
            return

        application = Application.builder().token(BOT_TOKEN).build()

        application.add_handler(CommandHandler("start", start))
        application.add_handler(CommandHandler("help", help_command))
        application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
        application.add_handler(CallbackQueryHandler(button_handler))
        application.add_error_handler(error_handler)

        print("=" * 60)
        print("🤖 بوت التحميل المحترف يعمل الآن! 🚀")
        print(f"👤 المطور: {BOT_OWNER}")
        print(f"📞 التواصل: {OWNER_USERNAME}")
        print(f"🤖 البوت: {BOT_USERNAME}")
        print("⚡ جاهز لاستقبال الطلبات...")
        print("🔄 نظام إدارة الجلسات مفعل")
        print("⏹️  لإيقاف البوت: Ctrl + C")
        print("=" * 60)

        application.run_polling()

    except Exception as e:
        logger.error(f"Failed to start bot: {e}")
        print(f"❌ فشل تشغيل البوت: {e}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n🛑 البوت متوقف بواسطة المستخدم")
    except Exception as e:
        print(f"❌ خطأ غير متوقع: {e}")
