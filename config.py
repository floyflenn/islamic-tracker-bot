import os
from pathlib import Path

from dotenv import load_dotenv
from pytz import timezone

load_dotenv()

# ---------------- CONFIGURATION ---------------- #
# Secrets and deployment settings come from environment variables (or a .env file).
TOKEN = os.getenv('BOT_TOKEN', '')
LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO').upper()

# Paths are resolved from this file's folder, not the current working directory.
BASE_DIR = Path(__file__).resolve().parent
DB_NAME = os.getenv('DB_PATH', str(BASE_DIR / 'praying.db'))

TZ = timezone(os.getenv('BOT_TIMEZONE', 'Asia/Tashkent'))
PRAYER_URL = os.getenv('PRAYER_URL', 'https://namozvaqti.uz/uz')

# Prayer naming styles
STYLE_A = ['Bomdod', 'Peshin', 'Asr', 'Shom', 'Xufton']
STYLE_B = ['Fajr', 'Zuhr', "'Asr", 'Maghrib', "'Isha"]

# Internal prayer keys (stored in the DB)
PRAYER_KEYS = ['Bomdod', 'Peshin', 'Asr', 'Shom', 'Xufton']

# A prayer's window ends when this time starts ("23:59" = end of the bot's day).
PRAYER_END_KEY = {'Bomdod': 'Quyosh', 'Peshin': 'Asr', 'Asr': 'Shom', 'Shom': 'Xufton', 'Xufton': None}
DAY_END = '23:59'
DATE_FMT = '%Y-%m-%d'
