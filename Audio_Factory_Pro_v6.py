#!/usr/bin/env python3
"""
مصنع الصوتيات الاحترافي (Audio Factory Pro v6.0 — النسخة الهندسية المحصّنة والشاملة)
داش بورد ويب محلي أوفلاين 100% لـ Termux (Android) و Linux/Windows/macOS.
بدون أي مكتبات pip خارجية — يعتمد فقط على Python 3 القياسي و FFmpeg/FFprobe.

أبرز إصلاحات الأمان والاستقرار في v6.0:
  1. حماية CSRF كاملة: رمز جلسة عشوائي (X-AF-Token) + فحص Origin/Sec-Fetch-Site
     + ترويسات أمان (CSP, X-Content-Type-Options, X-Frame-Options) + ملف instance بصلاحية 0600.
  2. إغلاق ثغرات المسارات والرفع:
     - فحص Path.resolve().is_relative_to() في /download و /stream و /save-local.
     - منع فتح أي ملفات غير وسائطية عبر /api/jobs/local + منع حلقات الروابط الرمزية.
     - حد أقصى لقراءة JSON (1 MB) + فحص صارم لـ Content-Length و Transfer-Encoding: chunked.
     - مراقبة المساحة الحرة على القرص قبل وأثناء الرفع والمعالجة لحماية تخزين الموبايل.
  3. إصلاح سباقات التزامن (Race Conditions) والذاكرة:
     - حجز ذرّي (atomic) لخانة المهمة لمنع تشغيل مهمتين متزامنتين، حتى مع جلسات الدمج.
     - قراءة stderr في مخزن دائري محدود (Ring Buffer) لمنع انفجار الرام على الملفات التالفة الطويلة.
     - حذف كل جزء مباشرة بعد إضافته إلى ملف ZIP + دعم ZIP64 للملفات الضخمة (>4GB).
     - استخدام Path.iterdir() بدلاً من glob() لتفادي كسر الأسماء التي تحتوي على [ ] .
     - إصلاح HTTP Range للطلبات من نوع suffix (bytes=-500) ودعم HEAD و MIME دقيق لـ OPUS/M4A/FLAC.
     - مهلة إنهاء ممتدة (300 ثانية) مع إلغاء فوري بـ SIGKILL لمجموعات العمليات.
  4. إصلاح أعطال FFmpeg الدقيقة:
     - إزالة -movflags +faststart من صيغة AAC الخام (.aac) وتركه فقط لـ M4A.
     - ضبط تلقائي لتردد العينات المتوافق مع OPUS (8/12/16/24/48kHz) و MP3.
     - منع إجبار Mono عند اختيار Stereo يدوياً (خيار auto/mono/stereo/keep واضح).
     - كشف احتياطي دقيق لنسخ التيار (فشل أو حجم < 128 بايت يُحوّل تلقائياً لإعادة الترميز).
     - إضافة إزالة صمت البداية + إبقاء تنفّس طبيعي (stop_silence) + اختيار وضع RMS/Peak.
     - كشف تلقائي لترميزات FFmpeg المتاحة في النظام.
  5. أدوات وخيارات شاملة (11 أداة كاملة):
     - ضغط الحجم (بما في ذلك قوالب جاهزة: محاضرة، تجويد، واتساب 16MB، تيليجرام 49MB، نسبة، حجم، يدوي).
     - قص وتقطيع (احتفاظ بنطاق، أو حذف نطاق من المنتصف، مع Fade In/Out ودقة أجزاء الثانية).
     - تقسيم إلى ZIP (بالدقائق، أو بعدد الأجزاء، أو بالحجم MB، مع تداخل اختياري بالثواني).
     - استخراج الصوت من الفيديو (مع اختيار مسار الصوت في الفيديوهات متعددة اللغات/المسارات!).
     - تحويل الصيغ الشامل (MP3, OPUS, M4A, OGG, FLAC, WAV, AAC + CBR/VBR + بيانات التعريف Metadata).
     - تنقية وموازنة الصوت (11 قالب احترافي + سلايدرات تحكم دقيقة في العزل، الصوت، Highpass/Lowpass، Limiter).
     - حذف الصمت المتقدم (بداية + وسط + نهاية + تنفّس طبيعي + حساسية من -20 إلى -60 dB).
     - السرعة والتأثيرات (0.5x–4.0x + Pitch Shift + Fade + Echo + Bass/Treble EQ + اختيار قناة L/R).
     - دمج ذكي (يدعم الملفات المحلية المتعددة بدون رفع! + إعادة ترتيب + فاصل صمت + Crossfade + دمج فوري Copy).
     - فحص وتحليل عميق للملف (المعلومات الكاملة + قياس الشدة dB/LUFS + كشف الصمت + تقديرات الحجم).
     - دعم سجل المهام الأخيرة + حساب الوقت المتبقي ETA + التحكم بعدد أنوية المعالج (حماية حرارة الموبايل).
"""

from __future__ import annotations

import argparse
import collections
import hmac
import json
import math
import mimetypes
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

APP_VERSION = "6.5"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
INSTANCE_TOKEN = secrets.token_urlsafe(24)
INSTANCE_ID = uuid.uuid4().hex[:12]

WORK_ROOT = Path(tempfile.gettempdir()) / "audio_factory_pro_jobs"
WORK_ROOT.mkdir(parents=True, exist_ok=True)
INSTANCE_FILE = WORK_ROOT / ".instance.json"

JOB_TTL_SECONDS = 3600  # 60 دقيقة
STAGED_TTL_SECONDS = 1800  # 30 دقيقة
MAX_CONCURRENT_JOBS = 1
MAX_JSON_BODY_BYTES = 1 * 1024 * 1024  # 1 MB
MAX_HEADER_BYTES = 16 * 1024  # 16 KB
MAX_MERGE_FILES = 60
MIN_FREE_DISK_BYTES = 64 * 1024 * 1024  # 64 MB safety floor
STREAM_CHUNK_SIZE = 1024 * 1024  # 1 MB (أسرع بكثير للملفات الضخمة على Termux)
MAX_UPLOAD_CHUNK_BYTES = 16 * 1024 * 1024  # 16 MB حد أقصى لكل شريحة
MAX_HISTORY_ITEMS = 25
LOCAL_SCAN_CACHE_TTL = 25.0  # ثوانٍ (تحديث بالخلفية عند انتهاء المهلة)
LOCAL_SCAN_MAX_FILES = 500
LOCAL_SCAN_PER_DIR_LIMIT = 1500
LOCAL_SCAN_GLOBAL_LIMIT = 12000
LOCAL_SCAN_TIME_BUDGET = 3.5  # ثوانٍ (يضمن عدم تعليق القائمة أبداً)

AUDIO_EXTS = {
    ".mp3", ".m4a", ".m4b", ".wav", ".opus", ".ogg", ".oga", ".aac",
    ".flac", ".wma", ".amr", ".mp2", ".ac3", ".eac3", ".aiff", ".aif", ".caf", ".spx",
}
VIDEO_EXTS = {
    ".3gp", ".3gpp", ".mp4", ".mkv", ".webm", ".mov", ".ts", ".m4v",
    ".avi", ".flv", ".wmv", ".mpg", ".mpeg", ".ogv",
}
AUDIO_VIDEO_EXTS = AUDIO_EXTS | VIDEO_EXTS

SKIP_SCAN_DIR_NAMES = {
    "android", "dcim", "pictures", "camera", "screenshots", "thumbnails",
    ".thumbnails", ".trash", ".trashed", ".cache", "cache", "node_modules",
    ".git", "__pycache__", "lost.dir", "obb", "obbs",
}

EXTRA_MIME_TYPES = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".m4b": "audio/mp4",
    ".aac": "audio/aac",
    ".opus": "audio/ogg; codecs=opus",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".flac": "audio/flac",
    ".wav": "audio/wav",
    ".weba": "audio/webm",
    ".webm": "audio/webm",
    ".amr": "audio/amr",
    ".aiff": "audio/aiff",
    ".aif": "audio/aiff",
    ".zip": "application/zip",
    ".txt": "text/plain; charset=utf-8",
}

FORMAT_META: dict[str, dict[str, Any]] = {
    "mp3":  {"encoder": "libmp3lame", "ext": "mp3",  "mime": "audio/mpeg",       "lossless": False, "min_kbps": 16, "max_kbps": 320, "label": "MP3"},
    "opus": {"encoder": "libopus",    "ext": "opus", "mime": "audio/ogg",        "lossless": False, "min_kbps": 12, "max_kbps": 510, "label": "OPUS"},
    "m4a":  {"encoder": "aac",        "ext": "m4a",  "mime": "audio/mp4",        "lossless": False, "min_kbps": 24, "max_kbps": 320, "label": "M4A (AAC)"},
    "ogg":  {"encoder": "libvorbis",  "ext": "ogg",  "mime": "audio/ogg",        "lossless": False, "min_kbps": 32, "max_kbps": 320, "label": "OGG (Vorbis)"},
    "aac":  {"encoder": "aac",        "ext": "aac",  "mime": "audio/aac",        "lossless": False, "min_kbps": 24, "max_kbps": 320, "label": "AAC"},
    "flac": {"encoder": "flac",       "ext": "flac", "mime": "audio/flac",       "lossless": True,  "min_kbps": 0,  "max_kbps": 0,   "label": "FLAC (خام مضغوط)"},
    "wav":  {"encoder": "pcm_s16le",  "ext": "wav",  "mime": "audio/wav",        "lossless": True,  "min_kbps": 0,  "max_kbps": 0,   "label": "WAV (خام PCM)"},
}

# أقل معدل بت آمن لوضوح الكلام العربي عند التفريغ بالذكاء الاصطناعي (Gemini)
SAFE_SPEECH_MIN_KBPS: dict[str, int] = {
    "mp3": 32,
    "m4a": 32,
    "aac": 32,
    "ogg": 40,
    "opus": 24,
}

LOCAL_SCAN_DIRS: list[tuple[Path, int]] = [
    (Path("/sdcard/Download"), 3),
    (Path("/sdcard/Recordings"), 3),
    (Path("/sdcard/Voice Recorder"), 2),
    (Path("/sdcard/VoiceRecordings"), 2),
    (Path("/sdcard/EasyVoiceRecorder"), 2),
    (Path("/sdcard/Recorders"), 2),
    (Path("/sdcard/Record"), 2),
    (Path("/sdcard/SoundRecorder"), 2),
    (Path("/sdcard/Sounds"), 3),
    (Path("/sdcard/Audio"), 2),
    (Path("/sdcard/Call"), 2),
    (Path("/sdcard/CallRecordings"), 2),
    (Path("/sdcard/MIUI/sound_recorder"), 3),
    (Path("/sdcard/Documents"), 2),
    (Path("/sdcard/Music"), 2),
    (Path("/sdcard/Podcasts"), 2),
    (Path("/sdcard/Audiobooks"), 2),
    (Path("/sdcard/Ringtones"), 1),
    (Path("/sdcard/Alarms"), 1),
    (Path("/sdcard/Notifications"), 1),
    (Path("/sdcard/Telegram/Telegram Audio"), 2),
    (Path("/sdcard/Telegram/Telegram Documents"), 2),
    (Path("/sdcard/Telegram/Telegram Video"), 2),
    (Path("/sdcard/Android/media/org.telegram.messenger/Telegram/Telegram Audio"), 2),
    (Path("/sdcard/Android/media/org.telegram.messenger/Telegram/Telegram Documents"), 2),
    (Path("/sdcard/Android/media/org.telegram.messenger/Telegram/Telegram Video"), 2),
    (Path("/sdcard/Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Audio"), 2),
    (Path("/sdcard/Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Voice Notes"), 3),
    (Path("/sdcard/Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Documents"), 2),
    (Path("/sdcard/Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Video"), 2),
    (Path.home() / "storage" / "downloads", 3),
    (Path.home() / "storage" / "music", 2),
    (Path.home() / "storage" / "shared" / "Recordings", 3),
    (Path.home() / "storage" / "shared" / "Voice Recorder", 2),
    (Path.home() / "storage" / "shared" / "SoundRecorder", 2),
    (Path.home() / "storage" / "shared" / "Sounds", 3),
    (Path.home() / "storage" / "shared" / "MIUI" / "sound_recorder", 3),
    (Path.home() / "storage" / "shared" / "Call", 2),
    (Path.home() / "storage" / "shared" / "CallRecordings", 2),
    (Path.home() / "storage" / "shared" / "Audio", 2),
    (Path.home() / "storage" / "shared" / "Documents", 2),
    (Path.home() / "storage" / "shared" / "Podcasts", 2),
    (Path.home() / "storage" / "shared" / "Audiobooks", 2),
    (Path.home() / "storage" / "shared" / "Download", 3),
    (Path.home() / "downloads", 3),
    (Path.home() / "Downloads", 3),
    (Path.home() / "Music", 2),
]

LOCAL_FILES_LOCK = threading.Lock()
LOCAL_FILES_CACHE: list[dict[str, Any]] = []
LOCAL_FILES_CACHE_AT: float = 0.0
LOCAL_FILES_SCAN_MS: int = 0
LOCAL_FILES_TRUNCATED: bool = False
LOCAL_FILES_SCANNING: bool = False

SAVE_EXPORT_CANDIDATES = [
    Path("/sdcard/Download/Audio_Factory_Out"),
    Path.home() / "storage" / "downloads" / "Audio_Factory_Out",
    Path.home() / "downloads" / "Audio_Factory_Out",
    Path.home() / "Downloads" / "Audio_Factory_Out",
    Path.home() / "Audio_Factory_Out",
]

VALID_SAMPLE_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)
OPUS_SAMPLE_RATES = (8000, 12000, 16000, 24000, 48000)
MP3_SAMPLE_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)
VALID_COPY_EXT_BY_CODEC = {
    "aac": "m4a",
    "alac": "m4a",
    "mp3": "mp3",
    "mp2": "mp2",
    "opus": "opus",
    "vorbis": "ogg",
    "flac": "flac",
    "ac3": "ac3",
    "eac3": "eac3",
    "amr_nb": "amr",
    "amr_wb": "amr",
    "wmav2": "wma",
    "wmav1": "wma",
    "pcm_s16le": "wav",
    "pcm_s24le": "wav",
    "pcm_s32le": "wav",
    "pcm_u8": "wav",
    "pcm_f32le": "wav",
}

SERVER_INSTANCE: ReusableThreadingHTTPServer | None = None
BOUND_PORT: int = DEFAULT_PORT
BOUND_HOST: str = DEFAULT_HOST
ENCODERS_CACHE: dict[str, bool] | None = None
ENCODERS_LOCK = threading.Lock()


@dataclass
class JobState:
    job_id: str
    job_dir: Path
    action: str
    orig_name: str
    orig_size: int
    duration_sec: float = 0.0
    status: str = "queued"  # queued | running | done | error | cancelled
    progress: float = 0.0
    processed_time: str = "00:00:00"
    speed_text: str = ""
    eta_sec: float | None = None
    message: str = "في قائمة الانتظار..."
    error: str = ""
    out_filename: str = ""
    download_url: str = ""
    stream_url: str = ""
    is_audio_playable: bool = False
    new_size: int = 0
    saved_pct: float = 0.0
    report: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    finished_at: float = 0.0
    cancel_requested: bool = False
    proc: subprocess.Popen | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def to_dict(self) -> dict[str, Any]:
        with self.lock:
            elapsed = 0.0
            if self.started_at > 0:
                end_t = self.finished_at if self.finished_at > 0 else time.time()
                elapsed = round(max(0.0, end_t - self.started_at), 1)
            return {
                "ok": self.status != "error",
                "job_id": self.job_id,
                "action": self.action,
                "orig_name": self.orig_name,
                "status": self.status,
                "progress": round(min(100.0, max(0.0, self.progress)), 1),
                "processed_time": self.processed_time,
                "speed_text": self.speed_text,
                "eta_sec": self.eta_sec,
                "message": self.message,
                "error": self.error,
                "filename": self.out_filename,
                "download_url": self.download_url,
                "stream_url": self.stream_url,
                "is_audio_playable": self.is_audio_playable,
                "orig_size": format_size(self.orig_size),
                "orig_bytes": self.orig_size,
                "new_size": format_size(self.new_size) if self.new_size else "",
                "new_bytes": self.new_size,
                "saved_pct": self.saved_pct,
                "elapsed_sec": elapsed,
                "warnings": list(self.warnings),
                "report": self.report,
                "created_at": int(self.created_at),
            }


JOBS: dict[str, JobState] = {}
JOBS_LOCK = threading.Lock()
JOB_SEMAPHORE = threading.Semaphore(MAX_CONCURRENT_JOBS)
STAGED_MERGES: dict[str, dict[str, Any]] = {}
STAGED_UPLOADS: dict[str, dict[str, Any]] = {}
STAGED_LOCK = threading.Lock()


def format_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    if num_bytes < 1024 * 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.2f} MB"
    return f"{num_bytes / (1024 * 1024 * 1024):.2f} GB"


def format_hms(sec: float, with_ms: bool = False) -> str:
    total = max(0.0, float(sec))
    whole = int(total)
    h, rem = divmod(whole, 3600)
    m, s = divmod(rem, 60)
    if with_ms:
        ms = int(round((total - whole) * 1000))
        if ms >= 1000:
            ms = 0
            s += 1
        return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"
    return f"{h:02d}:{m:02d}:{s:02d}"


def safe_filename_raw(filename: str) -> str:
    name = os.path.basename(str(filename or "audio").replace("\\", "/"))
    name = re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]+", "", name)
    return name.strip() or "audio"


def safe_stem(filename: str) -> str:
    base = safe_filename_raw(filename)
    stem = Path(base).stem
    stem = re.sub(r'[\\/:*?"<>|\r\n%#&;`$]+', "_", stem)
    stem = re.sub(r"\.{2,}", "_", stem)
    stem = stem.strip(" ._")
    return stem[:72] or "audio"


def safe_ext(filename: str) -> str:
    base = safe_filename_raw(filename)
    ext = Path(base).suffix.lower()
    return ext if re.fullmatch(r"\.[a-z0-9]{2,5}", ext) else ".bin"


def safe_meta_value(val: Any, max_len: int = 120) -> str:
    s = str(val or "")
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", s).strip()
    return s[:max_len]


def safe_parse_float(val: Any, default: float, lo: float, hi: float) -> float:
    try:
        num = float(val)
        if not math.isfinite(num):
            return default
        return max(lo, min(hi, num))
    except (TypeError, ValueError):
        return default


def safe_parse_int(val: Any, default: int, lo: int, hi: int) -> int:
    try:
        num = int(float(val))
        return max(lo, min(hi, num))
    except (TypeError, ValueError):
        return default


def parse_bitrate_kbps(val: Any, default: int = 48) -> int:
    m = re.match(r"^\s*(\d{1,4})", str(val or ""))
    return int(m.group(1)) if m else default


def is_valid_job_id(job_id: str) -> bool:
    return bool(re.fullmatch(r"[a-f0-9]{12}", job_id))


def is_path_within(path: Path, base: Path) -> bool:
    try:
        return path.resolve().is_relative_to(base.resolve())
    except Exception:
        return False


def get_free_disk_bytes(target: Path | None = None) -> int:
    try:
        return int(shutil.disk_usage(target or WORK_ROOT).free)
    except OSError:
        return 0


def check_disk_space(required_bytes: int = MIN_FREE_DISK_BYTES, target: Path | None = None) -> tuple[bool, int]:
    free = get_free_disk_bytes(target)
    if free <= 0:
        return True, 0
    return free >= required_bytes, free


def detect_available_encoders(force_refresh: bool = False) -> dict[str, bool]:
    global ENCODERS_CACHE
    with ENCODERS_LOCK:
        if ENCODERS_CACHE is not None and not force_refresh:
            return dict(ENCODERS_CACHE)
        avail: dict[str, bool] = {}
        ffmpeg_bin = shutil.which("ffmpeg")
        if ffmpeg_bin:
            try:
                res = subprocess.run(
                    [ffmpeg_bin, "-hide_banner", "-encoders"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                txt = res.stdout or ""
                for fmt, meta in FORMAT_META.items():
                    enc = meta["encoder"]
                    avail[fmt] = bool(re.search(rf"^\s*A\S*\s+{re.escape(enc)}\b", txt, re.MULTILINE))
            except Exception:
                pass
        ENCODERS_CACHE = avail
        return dict(avail)


def has_active_job() -> bool:
    with JOBS_LOCK:
        return any(st.status in ("queued", "running") for st in JOBS.values())


def reserve_job(
    job_id: str,
    job_dir: Path,
    action: str,
    orig_name: str,
    orig_size: int,
) -> JobState | None:
    """حجز ذرّي لخانة المهمة لمنع تشغيل مهمتين متزامنتين."""
    with JOBS_LOCK:
        if any(st.status in ("queued", "running") for st in JOBS.values()):
            return None
        job = JobState(
            job_id=job_id,
            job_dir=job_dir,
            action=action,
            orig_name=safe_filename_raw(orig_name),
            orig_size=orig_size,
        )
        JOBS[job_id] = job
        return job


def kill_process_tree(proc: subprocess.Popen | None) -> None:
    """يقتل FFmpeg وجميع عملياته الفرعية فوراً دون تعليق (SIGKILL)."""
    if proc is None or proc.poll() is not None:
        return
    try:
        if hasattr(os, "killpg"):
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        pass
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def invalidate_local_files_cache() -> None:
    global LOCAL_FILES_CACHE_AT
    with LOCAL_FILES_LOCK:
        LOCAL_FILES_CACHE_AT = 0.0


def _scan_local_media_files_now(limit: int = LOCAL_SCAN_MAX_FILES) -> tuple[list[dict[str, Any]], int, bool]:
    t0 = time.monotonic()
    deadline = t0 + LOCAL_SCAN_TIME_BUDGET
    found: list[tuple[float, int, str, str, str, bool]] = []
    seen_files: set[tuple[int, int]] = set()
    seen_dirs: set[tuple[int, int]] = set()
    global_scanned = 0
    truncated = False

    def _scan_dir(dir_path: str, folder_name: str, depth: int) -> None:
        nonlocal global_scanned, truncated
        if depth < 0 or global_scanned >= LOCAL_SCAN_GLOBAL_LIMIT:
            truncated = True
            return
        if time.monotonic() > deadline:
            truncated = True
            return
        subdirs: list[tuple[str, str]] = []
        dir_seen = 0
        try:
            with os.scandir(dir_path) as it:
                for entry in it:
                    if global_scanned >= LOCAL_SCAN_GLOBAL_LIMIT:
                        truncated = True
                        break
                    if (global_scanned & 63) == 0 and time.monotonic() > deadline:
                        truncated = True
                        break
                    name = entry.name
                    if not name or name.startswith("."):
                        continue
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_file(follow_symlinks=False):
                            if dir_seen >= LOCAL_SCAN_PER_DIR_LIMIT:
                                truncated = True
                                continue
                            global_scanned += 1
                            dir_seen += 1
                            dot = name.rfind(".")
                            if dot <= 0:
                                continue
                            ext = name[dot:].lower()
                            if ext not in AUDIO_VIDEO_EXTS:
                                continue
                            st = entry.stat(follow_symlinks=False)
                            if st.st_size <= 0:
                                continue
                            fkey = (st.st_dev, st.st_ino)
                            if fkey in seen_files:
                                continue
                            seen_files.add(fkey)
                            found.append((st.st_mtime, st.st_size, entry.path, name, folder_name, ext in VIDEO_EXTS))
                        elif depth > 0 and entry.is_dir(follow_symlinks=False):
                            if name.lower() in SKIP_SCAN_DIR_NAMES:
                                continue
                            st_d = entry.stat(follow_symlinks=False)
                            dkey = (st_d.st_dev, st_d.st_ino)
                            if dkey in seen_dirs:
                                continue
                            seen_dirs.add(dkey)
                            subdirs.append((entry.path, name))
                    except OSError:
                        continue
        except OSError:
            return
        for sp, sn in subdirs:
            if global_scanned >= LOCAL_SCAN_GLOBAL_LIMIT or time.monotonic() > deadline:
                truncated = True
                break
            _scan_dir(sp, sn, depth - 1)

    for base, depth in LOCAL_SCAN_DIRS:
        if time.monotonic() > deadline or global_scanned >= LOCAL_SCAN_GLOBAL_LIMIT:
            truncated = True
            break
        try:
            st_root = os.stat(base)
            if (st_root.st_mode & 0o170000) != 0o040000:
                continue
            rkey = (st_root.st_dev, st_root.st_ino)
            if rkey in seen_dirs:
                continue
            seen_dirs.add(rkey)
            _scan_dir(str(base), base.name, depth)
        except OSError:
            continue

    found.sort(key=lambda x: x[0], reverse=True)
    out = [
        {
            "path": path_s,
            "name": name,
            "folder": folder_name,
            "size": format_size(sz),
            "bytes": sz,
            "is_video": is_vid,
            "mtime": int(mtime),
        }
        for mtime, sz, path_s, name, folder_name, is_vid in found[:limit]
    ]
    scan_ms = int(round((time.monotonic() - t0) * 1000))
    return out, scan_ms, truncated


def _refresh_local_cache_bg() -> None:
    global LOCAL_FILES_CACHE, LOCAL_FILES_CACHE_AT, LOCAL_FILES_SCAN_MS, LOCAL_FILES_TRUNCATED, LOCAL_FILES_SCANNING
    try:
        files, scan_ms, trunc = _scan_local_media_files_now()
        with LOCAL_FILES_LOCK:
            LOCAL_FILES_CACHE = files
            LOCAL_FILES_CACHE_AT = time.time()
            LOCAL_FILES_SCAN_MS = scan_ms
            LOCAL_FILES_TRUNCATED = trunc
    finally:
        with LOCAL_FILES_LOCK:
            LOCAL_FILES_SCANNING = False


def warm_local_files_cache_async() -> None:
    global LOCAL_FILES_SCANNING
    with LOCAL_FILES_LOCK:
        if LOCAL_FILES_SCANNING:
            return
        LOCAL_FILES_SCANNING = True
    threading.Thread(target=_refresh_local_cache_bg, daemon=True).start()


def list_local_media_files(limit: int = LOCAL_SCAN_MAX_FILES, force_refresh: bool = False) -> list[dict[str, Any]]:
    return get_local_media_files_payload(limit=limit, force_refresh=force_refresh)["files"]


def get_local_media_files_payload(limit: int = LOCAL_SCAN_MAX_FILES, force_refresh: bool = False) -> dict[str, Any]:
    global LOCAL_FILES_CACHE, LOCAL_FILES_CACHE_AT, LOCAL_FILES_SCAN_MS, LOCAL_FILES_TRUNCATED, LOCAL_FILES_SCANNING
    now = time.time()
    with LOCAL_FILES_LOCK:
        has_cache = LOCAL_FILES_CACHE_AT > 0
        is_fresh = has_cache and (now - LOCAL_FILES_CACHE_AT) < LOCAL_SCAN_CACHE_TTL
        cached_files = LOCAL_FILES_CACHE[:limit]
        cached_ms = LOCAL_FILES_SCAN_MS
        cached_trunc = LOCAL_FILES_TRUNCATED
        scanning = LOCAL_FILES_SCANNING

    if is_fresh and not force_refresh:
        return {
            "files": cached_files,
            "count": len(cached_files),
            "scan_ms": cached_ms,
            "cached": True,
            "scanning": scanning,
            "truncated": cached_trunc,
        }

    # Stale-while-revalidate: أعد القائمة المخزّنة فوراً وحدّث في الخلفية!
    if has_cache and not force_refresh:
        warm_local_files_cache_async()
        return {
            "files": cached_files,
            "count": len(cached_files),
            "scan_ms": cached_ms,
            "cached": True,
            "scanning": True,
            "truncated": cached_trunc,
        }

    files, scan_ms, trunc = _scan_local_media_files_now(limit=LOCAL_SCAN_MAX_FILES)
    with LOCAL_FILES_LOCK:
        LOCAL_FILES_CACHE = files
        LOCAL_FILES_CACHE_AT = time.time()
        LOCAL_FILES_SCAN_MS = scan_ms
        LOCAL_FILES_TRUNCATED = trunc
        LOCAL_FILES_SCANNING = False
    trimmed = files[:limit]
    return {
        "files": trimmed,
        "count": len(trimmed),
        "scan_ms": scan_ms,
        "cached": False,
        "scanning": False,
        "truncated": trunc,
    }


def validate_local_path(raw_path: str) -> Path | None:
    try:
        if not raw_path or "\x00" in raw_path:
            return None
        p = Path(raw_path).resolve()
        if not p.is_file():
            return None
        if p.suffix.lower() not in AUDIO_VIDEO_EXTS:
            return None
        for base, _ in LOCAL_SCAN_DIRS:
            if base.exists():
                b_res = base.resolve()
                if p != b_res and p.is_relative_to(b_res):
                    return p
    except Exception:
        pass
    return None


def resolve_export_dir() -> Path:
    for cand in SAVE_EXPORT_CANDIDATES:
        parent = cand.parent
        if parent.exists() and os.access(parent, os.W_OK):
            try:
                cand.mkdir(parents=True, exist_ok=True)
                return cand
            except OSError:
                continue
    fallback = WORK_ROOT / "saved_exports"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def save_output_to_device(src_file: Path) -> Path:
    export_dir = resolve_export_dir()
    src_size = src_file.stat().st_size
    ok_disk, free = check_disk_space(src_size + (16 * 1024 * 1024), export_dir)
    if not ok_disk:
        raise RuntimeError(f"المساحة الحرة غير كافية في مجلد الحفظ ({format_size(free)} متبقية).")
    base_name = safe_filename_raw(src_file.name)
    stem = safe_stem(base_name)
    ext = safe_ext(base_name)
    if ext == ".bin" and src_file.suffix:
        ext = src_file.suffix.lower()
    dst = export_dir / f"{stem}{ext}"
    idx = 1
    while dst.exists():
        dst = export_dir / f"{stem}_{idx}{ext}"
        idx += 1
    tmp_dst = export_dir / f".{dst.name}.{uuid.uuid4().hex[:6]}.part"
    try:
        shutil.copy2(src_file, tmp_dst)
        tmp_dst.replace(dst)
        invalidate_local_files_cache()
    finally:
        tmp_dst.unlink(missing_ok=True)
    return dst


def cleanup_old_jobs(force_all: bool = False) -> int:
    now = time.time()
    removed = 0
    with JOBS_LOCK:
        stale_ids = [
            jid
            for jid, st in JOBS.items()
            if st.status in ("done", "error", "cancelled")
            and (force_all or (now - st.created_at) > JOB_TTL_SECONDS)
        ]
        # احتفظ بأحدث المهام داخل الحد عند عدم التنظيف القسري
        if not force_all and len(JOBS) > MAX_HISTORY_ITEMS:
            done_sorted = sorted(
                (st for st in JOBS.values() if st.status in ("done", "error", "cancelled")),
                key=lambda x: x.created_at,
            )
            excess = len(JOBS) - MAX_HISTORY_ITEMS
            for st in done_sorted[:excess]:
                if st.job_id not in stale_ids:
                    stale_ids.append(st.job_id)

        for jid in stale_ids:
            st = JOBS.pop(jid, None)
            if st and st.job_dir.exists():
                shutil.rmtree(st.job_dir, ignore_errors=True)
                removed += 1

    with STAGED_LOCK:
        stale_staged = [
            sid
            for sid, st in STAGED_MERGES.items()
            if int(st.get("uploading", 0)) == 0
            and (
                (force_all and (now - float(st.get("updated_at", 0.0))) > 30)
                or (now - float(st.get("updated_at", 0.0))) > STAGED_TTL_SECONDS
            )
        ]
        for sid in stale_staged:
            st = STAGED_MERGES.pop(sid, None)
            if st and isinstance(st.get("job_dir"), Path) and st["job_dir"].exists():
                shutil.rmtree(st["job_dir"], ignore_errors=True)
                removed += 1

        stale_uploads = [
            sid
            for sid, st in STAGED_UPLOADS.items()
            if int(st.get("uploading", 0)) == 0
            and (
                (force_all and (now - float(st.get("updated_at", 0.0))) > 30)
                or (now - float(st.get("updated_at", 0.0))) > STAGED_TTL_SECONDS
            )
        ]
        for sid in stale_uploads:
            st = STAGED_UPLOADS.pop(sid, None)
            if st and isinstance(st.get("job_dir"), Path) and st["job_dir"].exists():
                shutil.rmtree(st["job_dir"], ignore_errors=True)
                removed += 1

    with JOBS_LOCK:
        active_dirs = {st.job_dir.name for st in JOBS.values()}
    with STAGED_LOCK:
        active_dirs |= {
            st["job_dir"].name
            for st in STAGED_MERGES.values()
            if isinstance(st.get("job_dir"), Path)
        }
        active_dirs |= {
            st["job_dir"].name
            for st in STAGED_UPLOADS.values()
            if isinstance(st.get("job_dir"), Path)
        }

    for entry in WORK_ROOT.iterdir():
        try:
            if entry.is_dir() and entry.name not in active_dirs and entry.name != "saved_exports":
                if force_all or (now - entry.stat().st_mtime) > JOB_TTL_SECONDS:
                    shutil.rmtree(entry, ignore_errors=True)
                    removed += 1
        except OSError:
            pass
    return removed


def _run_cancellable_subprocess(
    cmd: list[str],
    job: JobState | None = None,
    timeout: float = 15.0,
) -> tuple[int, str, str]:
    """يشغّل أمراً قصيراً (مثل ffprobe أو volumedetect) مع إمكانية القتل الفوري عند الإلغاء."""
    if job is not None:
        with job.lock:
            if job.cancel_requested:
                return -9, "", ""
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
    except Exception:
        return -1, "", ""

    if job is not None:
        with job.lock:
            job.proc = proc
            if job.cancel_requested:
                kill_process_tree(proc)

    stdout_parts: list[str] = []
    stderr_parts: list[str] = []

    def _drain(stream: Any, out: list[str]) -> None:
        try:
            data = stream.read(2 * 1024 * 1024)
            if data:
                out.append(data)
        except Exception:
            pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_parts), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_parts), daemon=True)
    t_out.start()
    t_err.start()

    deadline = time.monotonic() + timeout
    try:
        while proc.poll() is None:
            if job is not None and job.cancel_requested:
                kill_process_tree(proc)
                break
            if time.monotonic() > deadline:
                kill_process_tree(proc)
                break
            time.sleep(0.05)
    finally:
        try:
            if proc.stdout:
                proc.stdout.close()
        except Exception:
            pass
        try:
            if proc.stderr:
                proc.stderr.close()
        except Exception:
            pass
        t_out.join(timeout=0.3)
        t_err.join(timeout=0.3)
        if job is not None:
            with job.lock:
                if job.proc is proc:
                    job.proc = None

    return (proc.returncode if proc.returncode is not None else -9), "".join(stdout_parts), "".join(stderr_parts)


def probe_media(path: Path, full: bool = False, job: JobState | None = None) -> dict[str, Any]:
    """يفحص الملف بـ ffprobe (مهلة 15 ثانية وإلغاء فوري لمنع التعليق)."""
    info: dict[str, Any] = {
        "duration": 0.0,
        "duration_hms": "00:00:00",
        "size_bytes": 0,
        "size_human": "0 B",
        "format_name": "unknown",
        "bitrate_kbps": 0,
        "codec": "unknown",
        "sample_rate": 0,
        "channels": 0,
        "channel_layout": "",
        "has_audio": False,
        "has_video": False,
        "audio_streams": [],
        "chapters": [],
        "tags": {},
    }
    try:
        sz = path.stat().st_size
        info["size_bytes"] = sz
        info["size_human"] = format_size(sz)
    except OSError:
        pass

    try:
        ffprobe_cmd = [
            "ffprobe",
            "-v", "error",
            "-show_entries",
            "format=format_name,format_long_name,duration,bit_rate,size:format_tags:"
            "stream=index,codec_type,codec_name,sample_rate,channels,channel_layout,bit_rate,duration:stream_tags=language,title",
        ]
        if full:
            ffprobe_cmd += ["-show_chapters"]
        ffprobe_cmd += ["-of", "json", str(path)]
        rc, out_txt, _ = _run_cancellable_subprocess(ffprobe_cmd, job=job, timeout=15.0)
        if rc == 0 and out_txt.strip():
            data = json.loads(out_txt)
            fmt = data.get("format") or {}
            streams = data.get("streams") or []
            audio_streams = []
            has_video = False
            for st in streams:
                ctype = st.get("codec_type")
                if ctype == "video":
                    has_video = True
                elif ctype == "audio":
                    st_tags = st.get("tags") or {}
                    a_idx = len(audio_streams)
                    audio_streams.append({
                        "audio_index": a_idx,
                        "stream_index": int(st.get("index", a_idx)),
                        "codec": str(st.get("codec_name") or "unknown"),
                        "sample_rate": int(st.get("sample_rate") or 0),
                        "channels": int(st.get("channels") or 0),
                        "channel_layout": str(st.get("channel_layout") or ""),
                        "bitrate_kbps": int(round(float(st.get("bit_rate") or 0) / 1000)) if st.get("bit_rate") else 0,
                        "duration": float(st.get("duration") or 0.0) if st.get("duration") else 0.0,
                        "language": str(st_tags.get("language") or ""),
                        "title": str(st_tags.get("title") or ""),
                    })
            dur = float(fmt.get("duration") or 0.0)
            if dur <= 0 and audio_streams:
                dur = max(s["duration"] for s in audio_streams)
            info["duration"] = dur
            info["duration_hms"] = format_hms(dur)
            info["format_name"] = str(fmt.get("format_name") or "unknown")
            br = float(fmt.get("bit_rate") or 0.0)
            if br <= 0 and dur > 0 and info["size_bytes"] > 0:
                br = (info["size_bytes"] * 8.0) / dur
            info["bitrate_kbps"] = int(round(br / 1000)) if br > 0 else 0
            info["has_video"] = has_video
            info["audio_streams"] = audio_streams
            if audio_streams:
                first = audio_streams[0]
                info["has_audio"] = True
                info["codec"] = first["codec"]
                info["sample_rate"] = first["sample_rate"]
                info["channels"] = first["channels"]
                info["channel_layout"] = first["channel_layout"]
            if full:
                tags = fmt.get("tags") or {}
                info["tags"] = {str(k): safe_meta_value(v, 200) for k, v in list(tags.items())[:20]}
                raw_ch = data.get("chapters") or []
                parsed_ch = []
                for idx, ch in enumerate(raw_ch[:120]):
                    try:
                        st_s = float(ch.get("start_time") or 0.0)
                        en_s = float(ch.get("end_time") or 0.0)
                        ch_title = safe_meta_value((ch.get("tags") or {}).get("title") or f"Chapter {idx + 1}", 80)
                        parsed_ch.append({
                            "index": idx + 1,
                            "start": round(st_s, 2),
                            "end": round(en_s, 2),
                            "start_hms": format_hms(st_s),
                            "title": ch_title,
                        })
                    except (TypeError, ValueError):
                        continue
                info["chapters"] = parsed_ch
    except Exception:
        pass
    return info


def parse_time_to_seconds(t_str: str) -> float | None:
    s = t_str.strip()
    if not s:
        return None
    if not re.fullmatch(r"\d{1,4}(:\d{2}){0,2}(\.\d{1,3})?", s):
        return None
    parts = [float(p) for p in s.split(":")]
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        if parts[1] >= 60:
            return None
        return parts[0] * 60 + parts[1]
    if parts[1] >= 60 or parts[2] >= 60:
        return None
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def parse_chapter_lines(raw_text: str, total_duration: float) -> list[dict[str, Any]]:
    """يحلّل أسطر الفصول الزمنية مثل: '00:12:30 الباب الأول' أو '[01:25] المقدمة'."""
    entries: list[tuple[float, str]] = []
    for raw_line in str(raw_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = re.match(r"^[\[\(]?\s*(\d{1,4}(?::\d{2}){1,2}(?:\.\d{1,3})?)\s*[\]\)]?\s*[-–—:|]*\s*(.*)$", line)
        if not m:
            continue
        sec = parse_time_to_seconds(m.group(1))
        if sec is None:
            continue
        if total_duration > 0 and sec >= total_duration - 0.5:
            continue
        title = safe_stem(m.group(2)) if m.group(2).strip() else ""
        entries.append((sec, title))
    if not entries:
        return []
    entries.sort(key=lambda x: x[0])
    # إزالة التكرارات المتقاربة جداً (< 1 ثانية)
    dedup: list[tuple[float, str]] = []
    for sec, title in entries:
        if not dedup or (sec - dedup[-1][0]) >= 1.0:
            dedup.append((sec, title))
    out: list[dict[str, Any]] = []
    for idx, (st_s, title) in enumerate(dedup[:120]):
        en_s = dedup[idx + 1][0] if idx + 1 < len(dedup) else (total_duration if total_duration > 0 else None)
        label = title or f"chapter_{idx + 1:02d}"
        out.append({"index": idx + 1, "start": st_s, "end": en_s, "title": label})
    return out


def build_atempo_filter(speed: float) -> str:
    """يدعم أي سرعة من 0.25x حتى 4.0x عبر تسلسل فلاتر atempo."""
    speed = max(0.25, min(4.0, speed))
    filters: list[str] = []
    cur = speed
    while cur > 2.0 + 1e-9:
        filters.append("atempo=2.0")
        cur /= 2.0
    while cur < 0.5 - 1e-9:
        filters.append("atempo=0.5")
        cur /= 0.5
    filters.append(f"atempo={cur:.4f}")
    return ",".join(filters)


def pick_valid_sample_rate(fmt: str, desired_sr: int, fallback_sr: int, bitrate_kbps: int, is_mono: bool) -> int:
    """يضمن اختيار تردد عينات متوافق 100% مع المُرمّز لتجنب فشل FFmpeg."""
    sr = desired_sr if desired_sr > 0 else fallback_sr
    if fmt == "opus":
        if sr in OPUS_SAMPLE_RATES:
            return sr
        return 24000 if (is_mono and bitrate_kbps <= 64 and sr <= 32000) else 48000
    if fmt == "mp3":
        if sr not in MP3_SAMPLE_RATES:
            sr = 24000 if (is_mono and bitrate_kbps <= 64) else 44100
        # MP3 عند معدل بت منخفض جداً يحتاج تردداً مناسباً لتجنب تحذير/فشل LAME
        if bitrate_kbps <= 24 and sr > 24000:
            return 24000
        if bitrate_kbps <= 32 and not is_mono and sr > 24000:
            return 24000
        return sr
    if fmt in ("m4a", "aac", "ogg"):
        if sr not in VALID_SAMPLE_RATES:
            return 24000 if (is_mono and bitrate_kbps <= 64) else 44100
        if fmt in ("m4a", "aac") and bitrate_kbps <= 24 and sr > 24000:
            return 24000
        return sr
    if fmt in ("wav", "flac"):
        return sr if sr in VALID_SAMPLE_RATES else 44100
    return sr if sr in VALID_SAMPLE_RATES else 44100


def compute_target_bitrate_kbps(
    orig_size_bytes: int,
    duration_sec: float,
    mode: str,
    target_mb: float,
    manual_bitrate: Any,
    out_fmt: str,
    warnings_out: list[str] | None = None,
) -> tuple[int, bool]:
    meta = FORMAT_META.get(out_fmt, FORMAT_META["mp3"])
    min_kbps = meta["min_kbps"] or 16
    max_kbps = meta["max_kbps"] or 320
    safe_floor = SAFE_SPEECH_MIN_KBPS.get(out_fmt, min_kbps)

    if meta["lossless"]:
        return 0, False

    if mode == "manual":
        val = parse_bitrate_kbps(manual_bitrate, 48)
        clamped = max(min_kbps, min(max_kbps, val))
        if warnings_out is not None and clamped < safe_floor:
            warnings_out.append(
                f"تنبيه: معدل البت المختار ({clamped} kbps {out_fmt.upper()}) منخفض جداً وقد يضعف تفريغ Gemini لبعض الكلمات؛ "
                f"الأفضل ≥ {safe_floor} kbps أو استخدام صيغة OPUS 24k."
            )
        return clamped, False
    if mode == "preset_lecture":
        return (24 if out_fmt == "opus" else max(32, safe_floor)), True
    if mode == "preset_quran":
        return (48 if out_fmt == "opus" else 64), False
    if mode == "preset_whatsapp":
        if duration_sec > 0.5:
            target_bytes = 15.0 * 1024 * 1024 * 0.94
            raw = (target_bytes * 8.0) / duration_sec / 1000.0 * 0.95
            clamped = max(min_kbps, min(128, int(round(raw))))
            if warnings_out is not None and clamped < safe_floor:
                warnings_out.append(
                    f"تنبيه: لحشر هذه المدة داخل 15MB هبط معدل البت إلى {clamped} kbps — "
                    f"قد يتأثر وضوح الكلام! الأفضل استخدام OPUS 24k أو تقسيم الملف لأجزاء."
                )
            return clamped, clamped <= 64
        return max(32, safe_floor), True
    if mode == "preset_telegram":
        if duration_sec > 0.5:
            target_bytes = 48.0 * 1024 * 1024 * 0.94
            raw = (target_bytes * 8.0) / duration_sec / 1000.0 * 0.95
            clamped = max(min_kbps, min(192, int(round(raw))))
            if warnings_out is not None and clamped < safe_floor:
                warnings_out.append(
                    f"تنبيه: معدل البت الناتج ({clamped} kbps) منخفض جداً لحجم تيليجرام — "
                    f"الأفضل استخدام OPUS 24k أو تقسيم الملف لأجزاء."
                )
            return clamped, clamped <= 64
        return 64, True

    if duration_sec <= 0.5:
        fallback = {"ratio_50": 64, "ratio_25": 48, "ratio_10": safe_floor, "target_mb": 48}
        return max(safe_floor, fallback.get(mode, 48)), mode in ("ratio_25", "ratio_10")

    if mode == "ratio_50":
        target_bytes = orig_size_bytes * 0.50
    elif mode == "ratio_25":
        target_bytes = orig_size_bytes * 0.25
    elif mode == "ratio_10":
        target_bytes = orig_size_bytes * 0.10
    elif mode == "target_mb":
        target_bytes = max(0.2, target_mb) * 1024 * 1024 * 0.94
    else:
        target_bytes = orig_size_bytes * 0.50

    raw_kbps = (target_bytes * 8.0) / duration_sec / 1000.0
    adjusted = int(round(raw_kbps * 0.95))
    if mode == "target_mb":
        clamped = max(min_kbps, min(max_kbps, adjusted))
        if warnings_out is not None and clamped < safe_floor:
            warnings_out.append(
                f"تنبيه: الحجم المستهدف أدى لمعدل بت منخفض ({clamped} kbps {out_fmt.upper()}) قد يضيّع بعض الكلمات عند التفريغ بـ Gemini؛ "
                f"الأفضل اختيار صيغة OPUS أو رفع الحجم المستهدف أو تقسيم الملف."
            )
    else:
        # في أوضاع النسبة التلقائية نحمي وضوح الكلام بحد أدنى آمن لتفريغ الذكاء الاصطناعي
        clamped = max(safe_floor, min(max_kbps, adjusted))
        if warnings_out is not None and adjusted < safe_floor:
            warnings_out.append(
                f"🛡️ تم رفع معدل البت تلقائياً من {max(min_kbps, adjusted)} kbps إلى {clamped} kbps ({out_fmt.upper()}) "
                f"لحماية وضوح الكلام ومنع ضياع أي كلمات عند التفريغ بالذكاء الاصطناعي (Gemini)."
            )
    suggest_mono = clamped <= 64 or mode in ("ratio_25", "ratio_10")
    return clamped, suggest_mono


def pick_copy_ext(orig_name: str, codec: str, fallback_fmt: str) -> str:
    codec_l = (codec or "").lower()
    if codec_l in VALID_COPY_EXT_BY_CODEC:
        return VALID_COPY_EXT_BY_CODEC[codec_l]
    ext_keep = safe_ext(orig_name).lstrip(".")
    if ext_keep in ("mp3", "m4a", "opus", "ogg", "flac", "wav", "aac", "amr", "wma", "ac3", "mp2"):
        return ext_keep
    return fallback_fmt if fallback_fmt in FORMAT_META else "mp3"


def resolve_threads_flag(val: Any) -> str:
    s = str(val or "0").strip()
    if s in ("0", "1", "2", "4"):
        return s
    return "0"


def build_metadata_args(cfg: dict[str, Any]) -> list[str]:
    args: list[str] = []
    if bool(cfg.get("strip_metadata", False)):
        args += ["-map_metadata", "-1"]
    title = safe_meta_value(cfg.get("meta_title", ""))
    artist = safe_meta_value(cfg.get("meta_artist", ""))
    album = safe_meta_value(cfg.get("meta_album", ""))
    year = safe_meta_value(cfg.get("meta_year", ""), 10)
    if title:
        args += ["-metadata", f"title={title}"]
    if artist:
        args += ["-metadata", f"artist={artist}"]
    if album:
        args += ["-metadata", f"album={album}"]
    if year and re.fullmatch(r"\d{4}", year):
        args += ["-metadata", f"date={year}"]
    return args


def run_ffmpeg_with_progress(
    job: JobState,
    args: list[str],
    expected_duration: float,
    threads: str = "0",
    capture_stderr_all: bool = False,
    finalize_timeout: float = 300.0,
) -> tuple[bool, str, str]:
    """
    يشغّل FFmpeg بأمان تام مع -nostdin و stdin=DEVNULL ومخزن stderr محدود (Ring Buffer)،
    ويقرأ التقدم والسرعة والوقت المتبقي ETA حياً مع إلغاء فوري بـ SIGKILL.
    يعيد (ok, error_message, stderr_tail).
    """
    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-hide_banner",
        "-loglevel", "info" if capture_stderr_all else "error",
        "-err_detect", "ignore_err",
        "-threads", resolve_threads_flag(threads),
        "-progress", "pipe:1",
        "-nostats",
        *args,
    ]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
    except FileNotFoundError:
        return False, "أداة FFmpeg غير مثبتة. نفّذ في Termux: pkg install ffmpeg -y", ""

    with job.lock:
        job.proc = proc
        if job.cancel_requested:
            kill_process_tree(proc)
            return False, "تم إلغاء العملية.", ""

    assert proc.stdout is not None
    assert proc.stderr is not None
    err_ring: collections.deque[str] = collections.deque(maxlen=400 if capture_stderr_all else 60)
    full_stats_lines: list[str] = []
    decode_errors = [0]

    def _read_stderr() -> None:
        try:
            for ln in proc.stderr:
                line = ln.rstrip("\r\n")
                if len(line) > 500:
                    line = line[:500]
                ll = line.lower()
                if (
                    "error while decoding" in ll
                    or "invalid data found" in ll
                    or "header missing" in ll
                    or "corrupt" in ll
                    or "bitstream" in ll and "error" in ll
                ):
                    decode_errors[0] += 1
                if capture_stderr_all and (
                    "Parsed_volumedetect" in line
                    or "Parsed_silencedetect" in line
                    or "mean_volume" in line
                    or "max_volume" in line
                    or "silence_start" in line
                    or "silence_end" in line
                    or "silence_duration" in line
                    or "n_samples" in line
                    or "histogram_" in line
                ):
                    if len(full_stats_lines) < 5000:
                        full_stats_lines.append(line)
                err_ring.append(line)
        except Exception:
            pass

    err_thread = threading.Thread(target=_read_stderr, daemon=True)
    err_thread.start()

    try:
        last_speed = 0.0
        cur_sec_seen = 0.0
        last_total_bytes = 0
        while True:
            raw_line = proc.stdout.readline()
            if not raw_line:
                break
            with job.lock:
                if job.cancel_requested:
                    kill_process_tree(proc)
                    break
            line = raw_line.strip()
            parsed_sec: float | None = None
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                raw_val = line.split("=", 1)[1].strip()
                if raw_val.isdigit():
                    parsed_sec = int(raw_val) / 1_000_000.0
            elif line.startswith("out_time="):
                raw_ot = line.split("=", 1)[1].strip()
                if raw_ot and not raw_ot.startswith("-") and raw_ot != "N/A":
                    ot_sec = parse_time_to_seconds(raw_ot)
                    if ot_sec is not None and ot_sec >= 0:
                        parsed_sec = ot_sec
            elif line.startswith("total_size="):
                raw_sz = line.split("=", 1)[1].strip()
                if raw_sz.isdigit():
                    last_total_bytes = int(raw_sz)
            elif line.startswith("speed="):
                spd = line.split("=", 1)[1].strip()
                if spd and spd != "N/A":
                    m = re.match(r"([0-9.]+)x", spd)
                    if m:
                        try:
                            last_speed = float(m.group(1))
                        except ValueError:
                            pass
                    with job.lock:
                        job.speed_text = spd
            elif line == "progress=continue":
                with job.lock:
                    if job.progress < 3.0:
                        job.progress = 3.0
                    if cur_sec_seen <= 0.0 and last_total_bytes > 0 and job.orig_size > 0:
                        est_pct = min(95.0, max(3.0, (last_total_bytes / max(1, job.orig_size)) * 80.0))
                        job.progress = max(job.progress, est_pct)
            elif line == "progress=end":
                with job.lock:
                    job.progress = 99.0
                    job.eta_sec = 0.0
                    job.message = "جاري حفظ الملف النهائي..."

            if parsed_sec is not None and parsed_sec >= 0:
                cur_sec = parsed_sec
                cur_sec_seen = max(cur_sec_seen, cur_sec)
                hms = format_hms(cur_sec)
                with job.lock:
                    job.processed_time = hms
                    if expected_duration > 0:
                        pct = min(98.5, (cur_sec / expected_duration) * 100.0)
                        job.progress = max(job.progress, pct)
                        rem = max(0.0, expected_duration - cur_sec)
                        if last_speed > 0.05:
                            job.eta_sec = round(rem / last_speed, 1)
                        elif pct > 3.0 and job.started_at > 0:
                            elapsed = time.time() - job.started_at
                            job.eta_sec = round(elapsed * ((100.0 - pct) / pct), 1)
                    else:
                        job.progress = min(95.0, max(job.progress, 5.0 + ((cur_sec / 60.0) % 90.0)))

        deadline = time.time() + finalize_timeout
        while proc.poll() is None:
            with job.lock:
                if job.cancel_requested:
                    kill_process_tree(proc)
                    break
            if time.time() > deadline:
                kill_process_tree(proc)
                return False, "انتهت المهلة الزمنية أثناء حفظ الملف.", "\n".join(err_ring)
            time.sleep(0.2)
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
        if job.cancel_requested:
            try:
                proc.stderr.close()
            except Exception:
                pass
            err_thread.join(timeout=0.3)
        else:
            err_thread.join(timeout=3)
            try:
                proc.stderr.close()
            except Exception:
                pass
        with job.lock:
            if job.proc is proc:
                job.proc = None

    with job.lock:
        if job.cancel_requested:
            return False, "تم إلغاء العملية فوراً.", ""

    tail_txt = "\n".join(err_ring).strip()
    stats_txt = "\n".join(full_stats_lines) if capture_stderr_all else tail_txt
    if proc.returncode != 0:
        return False, (tail_txt[-450:] if tail_txt else "فشل تنفيذ FFmpeg على هذا الملف."), stats_txt
    if decode_errors[0] > 0:
        with job.lock:
            msg_w = f"⚠️ رصد المحرك {decode_errors[0]} أخطاء قراءة/ترميز في الملف الأصلي أثناء المعالجة — تأكد من سلامة المقطع الناتج."
            if msg_w not in job.warnings:
                job.warnings.append(msg_w)
    return True, "", stats_txt


def escape_concat_path(path: Path) -> str:
    return str(path.resolve()).replace("'", "'\\''")


def sample_audio_volume_db(
    path: Path,
    duration_sec: float,
    audio_track: int = 0,
    job: JobState | None = None,
) -> tuple[float | None, float | None]:
    """فحص سريع جداً لمتوسط وأعلى شدة صوت (3 عينات × 10 ثوانٍ) مع إلغاء فوري."""
    if duration_sec < 30:
        offsets = [0.0]
        win = max(5.0, duration_sec)
    else:
        offsets = [duration_sec * 0.10, duration_sec * 0.50, duration_sec * 0.85]
        win = 10.0
    means: list[float] = []
    maxes: list[float] = []
    for off in offsets:
        if job is not None and job.cancel_requested:
            break
        try:
            _, _, txt = _run_cancellable_subprocess(
                [
                    "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "info",
                    "-ss", f"{off:.2f}", "-t", f"{win:.2f}", "-i", str(path),
                    "-map", f"0:a:{audio_track}", "-vn", "-sn", "-dn",
                    "-af", "volumedetect", "-f", "null", "-",
                ],
                job=job,
                timeout=8.0,
            )
            if job is not None and job.cancel_requested:
                break
            m_mean = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", txt)
            m_max = re.search(r"max_volume:\s*([-\d.]+)\s*dB", txt)
            if m_mean:
                means.append(float(m_mean.group(1)))
            if m_max:
                maxes.append(float(m_max.group(1)))
        except Exception:
            continue
    return (max(means) if means else None), (max(maxes) if maxes else None)


def _sample_segment_mean_db(
    path: Path,
    start_sec: float,
    win_sec: float,
    audio_track: int = 0,
    extra_af: str = "",
    job: JobState | None = None,
) -> float | None:
    """يقيس متوسط شدة الصوت (dB) لعينة زمنية قصيرة مع دعم الإلغاء الفوري."""
    af = f"{extra_af},volumedetect" if extra_af else "volumedetect"
    try:
        _, _, txt = _run_cancellable_subprocess(
            [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "info",
                "-ss", f"{max(0.0, start_sec):.2f}", "-t", f"{max(0.5, win_sec):.2f}",
                "-i", str(path), "-map", f"0:a:{audio_track}", "-vn", "-sn", "-dn",
                "-af", af, "-f", "null", "-",
            ],
            job=job,
            timeout=8.0,
        )
        m = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", txt)
        return float(m.group(1)) if m else None
    except Exception:
        return None


def _integrity_checkpoints(duration_sec: float) -> tuple[list[float], float]:
    if duration_sec < 12.0:
        return [0.0], max(1.0, min(4.0, duration_sec))
    win = 3.0 if duration_sec >= 60.0 else 2.0
    fracs = (0.08, 0.22, 0.36, 0.50, 0.64, 0.78, 0.92)
    return [min(max(0.0, duration_sec - win - 0.5), duration_sec * f) for f in fracs], win


def detect_stereo_phase_cancellation(
    path: Path,
    duration_sec: float,
    channels: int,
    audio_track: int = 0,
    job: JobState | None = None,
) -> tuple[bool, float | None, float]:
    """
    يفحص 7 نقاط في الملف الستيريو للتأكد من أن تحويله إلى Mono (L+R)/2
    لن يسبب إلغاء طور (Phase Cancellation) ويُخفي الكلام في المنتصف.
    يعيد (has_risk, worst_timestamp_sec, worst_drop_db).
    """
    if channels < 2 or duration_sec <= 2.0:
        return False, None, 0.0
    offsets, win = _integrity_checkpoints(duration_sec)
    worst_drop = 0.0
    worst_ts: float | None = None
    for off in offsets:
        if job is not None and job.cancel_requested:
            return False, None, 0.0
        st_db = _sample_segment_mean_db(path, off, win, audio_track=audio_track, job=job)
        if st_db is None or st_db < -55.0:
            continue
        mo_db = _sample_segment_mean_db(
            path, off, win, audio_track=audio_track, extra_af="pan=mono|c0=0.5*c0+0.5*c1", job=job
        )
        if mo_db is None:
            continue
        drop = st_db - mo_db
        if drop > worst_drop:
            worst_drop = drop
            worst_ts = off
        if drop >= 5.5:
            return True, off, round(drop, 1)
    return False, worst_ts, round(worst_drop, 1)


def verify_output_integrity(
    in_path: Path,
    out_path: Path,
    in_duration: float,
    audio_track: int = 0,
    check_dropouts: bool = True,
    job: JobState | None = None,
) -> tuple[bool, str, float | None]:
    """
    فحص سلامة الصوت الناتج قبل تسليمه للمستخدم/Gemini:
    1) وجود مسار صوتي صالح ومدة غير مقتطعة.
    2) فحص 7 نقاط زمنية للتأكد أن لا يوجد جزء كان فيه كلام واضح ثم صار صمتاً!
    يعيد (ok, reason_ar, failed_timestamp_sec).
    """
    if job is not None and job.cancel_requested:
        return False, "تم إلغاء العملية فوراً.", None
    if not out_path.is_file() or out_path.stat().st_size < 128:
        return False, "الملف الناتج فارغ أو تالف.", None
    out_info = probe_media(out_path, job=job)
    if job is not None and job.cancel_requested:
        return False, "تم إلغاء العملية فوراً.", None
    if not out_info["has_audio"]:
        return False, "الملف الناتج لا يحتوي على مسار صوتي صالح.", None
    out_dur = float(out_info["duration"] or 0.0)
    if in_duration >= 10.0 and out_dur > 0:
        tol = max(4.0, in_duration * 0.04)
        if abs(out_dur - in_duration) > tol:
            return (
                False,
                f"مدة الملف الناتج ({format_hms(out_dur)}) تختلف عن الأصل ({format_hms(in_duration)}) — احتمال انقطاع جزء من الصوت!",
                min(in_duration, out_dur),
            )
    if check_dropouts and in_duration >= 12.0:
        offsets, win = _integrity_checkpoints(in_duration)
        for off in offsets:
            if job is not None and job.cancel_requested:
                return False, "تم إلغاء العملية فوراً.", None
            in_db = _sample_segment_mean_db(in_path, off, win, audio_track=audio_track, job=job)
            if in_db is None or in_db < -48.0:
                continue
            out_db = _sample_segment_mean_db(out_path, off, win, audio_track=0, job=job)
            if out_db is None:
                continue
            if out_db < -62.0 or (in_db - out_db) > 18.0:
                return (
                    False,
                    f"تم اكتشاف انقطاع/انخفاض شديد في الصوت عند الدقيقة {format_hms(off)} (الأصل {in_db:.1f} dB ← الناتج {out_db:.1f} dB).",
                    off,
                )
    return True, "", None


def execute_job_worker(
    job: JobState,
    input_paths: list[Path],
    cfg: dict[str, Any],
    delete_inputs_after: bool = True,
) -> None:
    with JOB_SEMAPHORE:
        with job.lock:
            if job.cancel_requested:
                job.status = "cancelled"
                job.message = "تم إلغاء العملية."
                job.finished_at = time.time()
                return
            job.status = "running"
            job.started_at = time.time()
            job.progress = 2.0
            job.message = "جاري فحص الملف وتجهيز المحرك..."

        out_path: Path | None = None
        try:
            in_path = input_paths[0]
            ok_disk, free_bytes = check_disk_space(MIN_FREE_DISK_BYTES)
            if not ok_disk:
                raise RuntimeError(f"المساحة الحرة منخفضة جداً ({format_size(free_bytes)}). فرّغ مساحة أولاً.")

            media = probe_media(in_path, full=True, job=job)
            with job.lock:
                if job.cancel_requested:
                    job.status = "cancelled"
                    job.message = "تم إلغاء العملية فوراً."
                    job.finished_at = time.time()
                    return
            duration = media["duration"]
            with job.lock:
                job.duration_sec = duration

            action = str(cfg.get("action", "compress"))
            if action != "info" and not media["has_audio"] and media["audio_streams"] == [] and duration > 0:
                raise ValueError("هذا الملف لا يحتوي على أي مسار صوتي قابل للمعالجة.")

            avail_enc = detect_available_encoders()
            out_fmt = str(cfg.get("format", "mp3")).lower()
            if out_fmt not in FORMAT_META or not avail_enc.get(out_fmt, True):
                out_fmt = "mp3" if avail_enc.get("mp3", True) else next((k for k, v in avail_enc.items() if v), "wav")

            audio_track = safe_parse_int(cfg.get("audio_track", 0), 0, 0, max(0, len(media["audio_streams"]) - 1))
            track_map = f"0:a:{audio_track}"

            raw_custom_name = str(cfg.get("custom_name") or "").strip()
            stem = safe_stem(raw_custom_name) if raw_custom_name else safe_stem(job.orig_name)
            channel_mode = str(cfg.get("channel_mode", "")).lower()
            if channel_mode not in ("auto", "mono", "stereo", "keep"):
                # توافق عكسي مع خيار mono المنطقي
                channel_mode = "mono" if bool(cfg.get("mono", True)) else "keep"

            clean_preset = str(cfg.get("clean_preset", "none"))
            denoise_nr = safe_parse_int(cfg.get("denoise_nr", 0), 0, 0, 40)
            highpass_hz = safe_parse_int(cfg.get("highpass_hz", 0), 0, 0, 1000)
            lowpass_hz = safe_parse_int(cfg.get("lowpass_hz", 0), 0, 0, 20000)
            volume_db = safe_parse_float(cfg.get("volume_db", 0), 0.0, -24.0, 24.0)
            auto_limiter = bool(cfg.get("auto_limiter", True))
            norm_toggle = bool(cfg.get("norm_toggle", False))
            noise_gate = bool(cfg.get("noise_gate", False))
            deesser_warm = bool(cfg.get("deesser_warm", False))
            loudnorm_target = safe_parse_int(cfg.get("loudnorm_target", -16), -16, -24, -10)
            fast_speech_mode = bool(cfg.get("fast_mode", True))
            mp3_mode = str(cfg.get("mp3_mode", "cbr")).lower()
            mp3_vbr_q = safe_parse_int(cfg.get("mp3_vbr_q", 5), 5, 0, 9)
            opus_app = str(cfg.get("opus_app", "voip")).lower()
            if opus_app not in ("voip", "audio", "lowdelay"):
                opus_app = "voip"
            wav_depth = str(cfg.get("wav_depth", "s16le")).lower()
            if wav_depth not in ("s16le", "s24le"):
                wav_depth = "s16le"
            flac_level = safe_parse_int(cfg.get("flac_level", 5), 5, 0, 8)
            req_sample_rate = safe_parse_int(cfg.get("sample_rate", 0), 0, 0, 48000)
            if req_sample_rate not in (0, *VALID_SAMPLE_RATES):
                req_sample_rate = 0
            threads = resolve_threads_flag(cfg.get("threads", "0"))
            meta_args = build_metadata_args(cfg)

            has_eq_or_fx = (
                clean_preset != "none"
                or denoise_nr > 0
                or highpass_hz > 0
                or (0 < lowpass_hz < 20000)
                or abs(volume_db) >= 0.1
                or norm_toggle
                or noise_gate
                or deesser_warm
            )

            def resolve_use_mono(suggested_mono: bool = False) -> tuple[bool, int]:
                """يعيد (use_mono, channels_override 0=keep, 1=mono, 2=stereo) مع حماية إلغاء الطور (Phase)."""
                in_ch = media["channels"] or 0
                if channel_mode == "mono":
                    if in_ch >= 2 and duration >= 2.0 and not job.cancel_requested:
                        risk, ts, drop = detect_stereo_phase_cancellation(in_path, duration, in_ch, audio_track, job=job)
                        if risk and ts is not None:
                            with job.lock:
                                job.warnings.append(
                                    f"⚠️ تحذير: تم رصد إلغاء طور (انخفاض {drop} dB) عند {format_hms(ts)} عند التحويل إلى Mono! "
                                    f"لو اختفى أي كلام اختر وضع القنوات «Stereo» أو «تلقائي»."
                                )
                    return True, 1
                if channel_mode == "stereo":
                    return False, 2
                if channel_mode == "keep":
                    return (in_ch == 1), 0
                # auto: لا نحوّل ستيريو إلى مونو لو كان فيه خطر اختفاء كلام بسبب إلغاء الطور!
                if suggested_mono and in_ch >= 2:
                    risk, ts, drop = detect_stereo_phase_cancellation(in_path, duration, in_ch, audio_track, job=job)
                    if risk and ts is not None:
                        with job.lock:
                            job.warnings.append(
                                f"🛡️ تم رصد اختلاف طور بين القناتين (انخفاض {drop} dB عند {format_hms(ts)}) — "
                                f"تم الإبقاء على Stereo تلقائياً لحماية الكلام من الاختفاء في المنتصف!"
                            )
                        return False, 0
                    return True, 1
                if suggested_mono:
                    return True, 1
                return (in_ch == 1), (1 if in_ch == 1 else 0)

            def build_audio_filters(extra_filters: list[str] | None = None, include_fx: bool = True) -> list[str]:
                flts: list[str] = []
                if include_fx:
                    if clean_preset == "tajwid_safe":
                        flts.append("afftdn=nr=10:nf=-40")
                        flts.append("dynaudnorm=f=150:g=15:p=0.9")
                    elif clean_preset == "quran_warm":
                        flts.append("highpass=f=60")
                        flts.append("afftdn=nr=8:nf=-45")
                        flts.append("equalizer=f=220:t=q:w=1.2:g=1.5")
                        flts.append("equalizer=f=3200:t=q:w=1.5:g=1.2")
                        flts.append("dynaudnorm=f=250:g=15:p=0.88")
                    elif clean_preset == "strong_denoise":
                        flts.append("highpass=f=85")
                        flts.append("lowpass=f=12000")
                        flts.append("afftdn=nr=18:nf=-35")
                        flts.append("dynaudnorm=f=150:g=15:p=0.9")
                    elif clean_preset == "podcast_studio":
                        flts.append("highpass=f=80")
                        flts.append("equalizer=f=180:t=q:w=1.0:g=2.0")
                        flts.append("equalizer=f=3500:t=q:w=1.5:g=2.5")
                        flts.append("acompressor=threshold=-18dB:ratio=3:attack=15:release=180:makeup=2")
                        flts.append("dynaudnorm=f=200:g=15:p=0.9")
                    elif clean_preset == "voice_clarity":
                        flts.append("highpass=f=100")
                        flts.append("lowpass=f=9000")
                        flts.append("equalizer=f=2800:t=q:w=1.4:g=3.5")
                        flts.append("afftdn=nr=10:nf=-38")
                        flts.append("dynaudnorm=f=150:g=15:p=0.9")
                    elif clean_preset == "normalize_only":
                        flts.append("dynaudnorm=f=150:g=15:p=0.9")
                    elif clean_preset == "loudnorm_broadcast":
                        flts.append(f"loudnorm=I={loudnorm_target}:TP=-1.5:LRA=11")
                    elif clean_preset == "dehum_50hz":
                        flts.append("bandreject=f=50:width_type=q:w=10")
                        flts.append("bandreject=f=100:width_type=q:w=15")
                        flts.append("bandreject=f=150:width_type=q:w=20")
                        flts.append("afftdn=nr=8:nf=-40")
                    elif clean_preset == "dehum_60hz":
                        flts.append("bandreject=f=60:width_type=q:w=10")
                        flts.append("bandreject=f=120:width_type=q:w=15")
                        flts.append("bandreject=f=180:width_type=q:w=20")
                        flts.append("afftdn=nr=8:nf=-40")
                    elif clean_preset == "bandpass_phone":
                        flts.append("highpass=f=250")
                        flts.append("lowpass=f=3600")
                        flts.append("afftdn=nr=14:nf=-34")
                        flts.append("dynaudnorm=f=150:g=15:p=0.9")

                    if highpass_hz > 0:
                        flts.append(f"highpass=f={highpass_hz}")
                    if 0 < lowpass_hz < 20000:
                        if lowpass_hz > max(highpass_hz + 100, 150):
                            flts.append(f"lowpass=f={lowpass_hz}")
                    if denoise_nr > 0:
                        flts.append(f"afftdn=nr={denoise_nr}:nf=-38")
                    if deesser_warm:
                        flts.append("equalizer=f=6500:t=q:w=2.0:g=-3.5")
                    if noise_gate:
                        flts.append("agate=threshold=-52dB:ratio=2:range=0.25:attack=15:release=250")
                    if norm_toggle and "dynaudnorm" not in ",".join(flts) and "loudnorm" not in ",".join(flts):
                        flts.append("dynaudnorm=f=150:g=15:p=0.9")
                    if abs(volume_db) >= 0.1:
                        flts.append(f"volume={volume_db:.1f}dB")
                        if auto_limiter and volume_db >= 4.0:
                            flts.append("alimiter=limit=0.95:attack=5:release=50")
                    elif auto_limiter and clean_preset in ("podcast_studio", "voice_clarity"):
                        flts.append("alimiter=limit=0.95")

                if extra_filters:
                    flts.extend(extra_filters)
                return flts

            def build_codec_args(
                fmt: str,
                kbps: int,
                ch_override: int,
                flts: list[str],
                use_track_map: bool = True,
                skip_meta: bool = False,
                force_hq: bool = False,
            ) -> list[str]:
                args: list[str] = []
                if use_track_map:
                    args += ["-map", track_map, "-vn", "-sn", "-dn", "-ignore_unknown"]
                is_mono = (ch_override == 1) or (ch_override == 0 and media["channels"] == 1)
                if ch_override in (1, 2):
                    args += ["-ac", str(ch_override)]

                fallback_sr = media["sample_rate"] or 44100
                if req_sample_rate > 0:
                    target_sr = pick_valid_sample_rate(fmt, req_sample_rate, fallback_sr, kbps or 64, is_mono)
                elif fmt == "opus":
                    default_sr = 24000 if (fast_speech_mode and not force_hq and is_mono and kbps <= 64) else 48000
                    target_sr = pick_valid_sample_rate(fmt, default_sr, 48000, kbps, is_mono)
                elif fmt in ("mp3", "m4a", "aac") and fast_speech_mode and not force_hq and is_mono and kbps <= 64:
                    target_sr = 24000
                elif fmt == "wav":
                    target_sr = 24000 if (fast_speech_mode and not force_hq and is_mono) else 44100
                else:
                    target_sr = pick_valid_sample_rate(fmt, fallback_sr, 44100, kbps or 64, is_mono)
                args += ["-ar", str(target_sr)]

                if flts:
                    args += ["-af", ",".join(flts)]

                if fmt == "mp3":
                    mp3_cl = "2" if (force_hq or not fast_speech_mode) else "4"
                    if mp3_mode == "vbr" and not force_hq:
                        args += ["-c:a", "libmp3lame", "-q:a", str(mp3_vbr_q), "-compression_level", mp3_cl]
                    else:
                        args += ["-c:a", "libmp3lame", "-b:a", f"{kbps}k", "-compression_level", mp3_cl]
                elif fmt == "opus":
                    comp_lvl = "5" if (force_hq or not fast_speech_mode) else "3"
                    args += ["-c:a", "libopus", "-b:a", f"{kbps}k", "-vbr", "on", "-compression_level", comp_lvl, "-application", opus_app]
                elif fmt == "m4a":
                    args += ["-c:a", "aac", "-b:a", f"{kbps}k", "-movflags", "+faststart"]
                elif fmt == "aac":
                    args += ["-c:a", "aac", "-b:a", f"{kbps}k"]
                elif fmt == "ogg":
                    args += ["-c:a", "libvorbis", "-b:a", f"{kbps}k"]
                elif fmt == "flac":
                    args += ["-c:a", "flac", "-compression_level", str(flac_level)]
                elif fmt == "wav":
                    args += ["-c:a", "pcm_s24le" if wav_depth == "s24le" else "pcm_s16le"]

                if not skip_meta and meta_args:
                    args += meta_args
                return args

            def build_effects_filters(include_speed: bool = True) -> tuple[list[str], float]:
                extra: list[str] = []
                speed_val = 1.0
                if include_speed:
                    speed_val = safe_parse_float(cfg.get("speed", 1.25), 1.25, 0.5, 4.0)
                pitch_semitones = safe_parse_float(cfg.get("pitch_semitones", 0), 0.0, -12.0, 12.0)
                fade_in_sec = safe_parse_float(cfg.get("fade_in", 0), 0.0, 0.0, 60.0)
                fade_out_sec = safe_parse_float(cfg.get("fade_out", 0), 0.0, 0.0, 60.0)
                bass_db = safe_parse_float(cfg.get("bass_db", 0), 0.0, -15.0, 15.0)
                treble_db = safe_parse_float(cfg.get("treble_db", 0), 0.0, -15.0, 15.0)
                echo_mode = str(cfg.get("echo_mode", "none"))
                pan_mode = str(cfg.get("pan_mode", "none"))

                if pan_mode == "left_only":
                    extra.append("pan=mono|c0=c0")
                elif pan_mode == "right_only":
                    extra.append("pan=mono|c0=c1")
                elif pan_mode == "swap_lr" and (media["channels"] or 0) >= 2:
                    extra.append("pan=stereo|c0=c1|c1=c0")

                if abs(bass_db) >= 0.5:
                    extra.append(f"bass=g={bass_db:.1f}:f=120")
                if abs(treble_db) >= 0.5:
                    extra.append(f"treble=g={treble_db:.1f}:f=4000")

                # Pitch shift بدون rubberband عبر asetrate+aresample+atempo (يعمل 100% على Termux)
                if abs(pitch_semitones) >= 0.25:
                    in_sr = media["sample_rate"] or 44100
                    factor = 2.0 ** (pitch_semitones / 12.0)
                    new_rate = int(round(in_sr * factor))
                    extra.append(f"asetrate={new_rate}")
                    extra.append(f"aresample={in_sr}")
                    comp_tempo = speed_val / factor
                    extra.append(build_atempo_filter(comp_tempo))
                elif abs(speed_val - 1.0) >= 0.01:
                    extra.append(build_atempo_filter(speed_val))

                if echo_mode == "light":
                    extra.append("aecho=0.8:0.7:60:0.25")
                elif echo_mode == "mosque":
                    extra.append("aecho=0.8:0.85:120|240:0.35|0.22")
                elif echo_mode == "hall":
                    extra.append("aecho=0.8:0.88:180|360:0.4|0.28")

                est_dur = duration / speed_val if (duration > 0 and speed_val > 0) else duration
                if fade_in_sec >= 0.1:
                    extra.append(f"afade=t=in:st=0:d={fade_in_sec:.2f}")
                if fade_out_sec >= 0.1 and est_dur > fade_out_sec + 0.5:
                    st_out = max(0.0, est_dur - fade_out_sec)
                    extra.append(f"afade=t=out:st={st_out:.2f}:d={fade_out_sec:.2f}")
                return extra, est_dur

            def _encode_and_verify(
                target_out: Path,
                fmt: str,
                kbps: int,
                ch_ov: int,
                flts: list[str],
                msg_text: str,
                allow_safe_retry: bool = True,
            ) -> tuple[bool, str]:
                with job.lock:
                    job.message = msg_text
                run_ok, run_err, _ = run_ffmpeg_with_progress(
                    job,
                    ["-fflags", "+genpts", "-i", str(in_path), *build_codec_args(fmt, kbps, ch_ov, flts), str(target_out)],
                    duration,
                    threads=threads,
                )
                if not run_ok or job.cancel_requested:
                    return run_ok, run_err
                with job.lock:
                    job.progress = max(job.progress, 97.5)
                    job.message = "🛡️ جاري التحقق من سلامة الصوت وعدم وجود أي انقطاع..."
                v_ok, v_err, _ = verify_output_integrity(
                    in_path, target_out, duration, audio_track=audio_track, check_dropouts=True, job=job
                )
                if v_ok or job.cancel_requested:
                    return v_ok, v_err
                if not allow_safe_retry:
                    return False, v_err
                # إعادة تلقائية آمنة: Stereo كامل + بدون فلاتر قد تكتم الكلام + معدل بت آمن + أعلى جودة ترميز!
                safe_kbps = 0 if FORMAT_META[fmt]["lossless"] else max(48 if fmt != "opus" else 32, kbps)
                target_out.unlink(missing_ok=True)
                with job.lock:
                    job.progress = 5.0
                    job.warnings.append(
                        f"🛡️ {v_err} — أعاد المحرك المعالجة تلقائياً بوضع الحماية القصوى (Stereo + جودة عالية + بدون فلاتر كاتمة) لحفظ كامل الكلام!"
                    )
                    job.message = "🛡️ إعادة المعالجة الآمنة (Stereo + جودة عالية) لحماية الكلام..."
                retry_ok, retry_err, _ = run_ffmpeg_with_progress(
                    job,
                    [
                        "-fflags", "+genpts", "-i", str(in_path),
                        *build_codec_args(fmt, safe_kbps, 0, [], force_hq=True),
                        str(target_out),
                    ],
                    duration,
                    threads=threads,
                )
                if not retry_ok or job.cancel_requested:
                    return retry_ok, retry_err
                with job.lock:
                    job.progress = max(job.progress, 98.0)
                    job.message = "🛡️ إعادة فحص سلامة الصوت الناتج..."
                rv_ok, rv_err, _ = verify_output_integrity(
                    in_path, target_out, duration, audio_track=audio_track, check_dropouts=True, job=job
                )
                if not rv_ok:
                    target_out.unlink(missing_ok=True)
                    return False, f"تعذر إنتاج نسخة سليمة خالية من الانقطاع: {rv_err} جرّب صيغة FLAC/WAV أو وضع «حذف الصمت» أو تقسيم الملف."
                return True, ""

            ok = False
            err = ""
            report_data: dict[str, Any] | None = None

            if action == "compress":
                comp_mode = str(cfg.get("compress_mode", "ratio_50"))
                target_mb = safe_parse_float(cfg.get("target_mb", 15), 15.0, 0.2, 2000.0)
                manual_br = cfg.get("bitrate", "48k")
                br_warnings: list[str] = []
                bitrate_kbps, suggest_mono = compute_target_bitrate_kbps(
                    job.orig_size, duration, comp_mode, target_mb, manual_br, out_fmt, warnings_out=br_warnings
                )
                if br_warnings:
                    with job.lock:
                        job.warnings.extend(br_warnings)
                if not FORMAT_META[out_fmt]["lossless"] and 0 < media["bitrate_kbps"] <= 48 and comp_mode in ("ratio_50", "ratio_25", "ratio_10"):
                    with job.lock:
                        job.warnings.append(
                            f"تنبيه: الملف الأصلي مضغوط أصلاً ({media['bitrate_kbps']} kbps) — تم تفعيل الحماية لمنع تدهور وضوح الكلام."
                        )
                _, ch_ov = resolve_use_mono(suggest_mono)
                flts = build_audio_filters()
                suffix_map = {
                    "ratio_50": "half",
                    "ratio_25": "quarter",
                    "ratio_10": "tenth",
                    "preset_lecture": "lecture",
                    "preset_quran": "quran",
                    "preset_whatsapp": "wa",
                    "preset_telegram": "tg",
                    "target_mb": f"{max(1, int(round(target_mb)))}MB",
                    "manual": f"{bitrate_kbps}k",
                }
                tag = suffix_map.get(comp_mode, "compressed")
                out_path = job.job_dir / f"{stem}_{tag}.{out_fmt}"
                label_br = "Lossless" if FORMAT_META[out_fmt]["lossless"] else f"{bitrate_kbps} kbps"
                ok, err = _encode_and_verify(
                    out_path, out_fmt, bitrate_kbps, ch_ov, flts,
                    f"جاري الضغط الآمن ({label_br} • {out_fmt.upper()})...",
                )

            elif action == "convert":
                bitrate_kbps = parse_bitrate_kbps(cfg.get("bitrate", "64k"), 64)
                safe_fl = SAFE_SPEECH_MIN_KBPS.get(out_fmt, 16)
                if not FORMAT_META[out_fmt]["lossless"] and bitrate_kbps < safe_fl:
                    with job.lock:
                        job.warnings.append(
                            f"تنبيه: معدل البت ({bitrate_kbps} kbps) منخفض جداً لتفريغ Gemini — الأفضل ≥ {safe_fl} kbps."
                        )
                _, ch_ov = resolve_use_mono(False)
                flts = build_audio_filters()
                out_path = job.job_dir / f"{stem}_conv.{out_fmt}"
                ok, err = _encode_and_verify(
                    out_path, out_fmt, bitrate_kbps, ch_ov, flts,
                    f"جاري التحويل الآمن إلى {out_fmt.upper()}...",
                )

            elif action == "extract":
                fast_extract = bool(cfg.get("fast_extract", True)) and not has_eq_or_fx and not meta_args
                track_codec = media["audio_streams"][audio_track]["codec"] if audio_track < len(media["audio_streams"]) else media["codec"]
                if fast_extract:
                    ext_keep = pick_copy_ext(job.orig_name, track_codec, out_fmt)
                    out_path = job.job_dir / f"{stem}_track{audio_track + 1}.{ext_keep}"
                    args = ["-i", str(in_path), "-map", track_map, "-vn", "-sn", "-dn", "-c:a", "copy", str(out_path)]
                    with job.lock:
                        job.message = f"جاري سحب المسار الصوتي #{audio_track + 1} فوراً بدون إعادة ترميز..."
                    ok, err, _ = run_ffmpeg_with_progress(job, args, duration, threads=threads)
                    if (not ok or not out_path.exists() or out_path.stat().st_size < 128) and not job.cancel_requested:
                        out_path.unlink(missing_ok=True)
                        fast_extract = False
                        with job.lock:
                            job.warnings.append("صيغة الصوت الأصلية غير متوافقة مع النسخ المباشر؛ تم التحويل تلقائياً.")
                if not fast_extract and not job.cancel_requested:
                    bitrate_kbps = parse_bitrate_kbps(cfg.get("bitrate", "64k"), 64)
                    _, ch_ov = resolve_use_mono(False)
                    out_path = job.job_dir / f"{stem}_track{audio_track + 1}.{out_fmt}"
                    flts = build_audio_filters()
                    with job.lock:
                        job.message = f"جاري استخراج الصوت وتحويله إلى {out_fmt.upper()}..."
                    ok, err, _ = run_ffmpeg_with_progress(
                        job,
                        ["-i", str(in_path), *build_codec_args(out_fmt, bitrate_kbps, ch_ov, flts), str(out_path)],
                        duration,
                        threads=threads,
                    )

            elif action == "trim":
                trim_mode = str(cfg.get("trim_mode", "keep_range"))  # keep_range | remove_range
                start_s = parse_time_to_seconds(str(cfg.get("start", "00:00:00")))
                end_raw = str(cfg.get("end", "")).strip()
                end_s = parse_time_to_seconds(end_raw) if end_raw else None
                fade_edges = safe_parse_float(cfg.get("trim_fade", 0), 0.0, 0.0, 10.0)

                if start_s is None:
                    raise ValueError("صيغة وقت البداية غير صحيحة (مثال: 00:01:30 أو 01:30 أو 90).")
                if end_raw and end_s is None:
                    raise ValueError("صيغة وقت النهاية غير صحيحة (مثال: 00:10:00).")
                if end_s is not None and end_s <= start_s:
                    raise ValueError("وقت النهاية يجب أن يكون أكبر من وقت البداية.")
                if duration > 0 and start_s >= duration:
                    raise ValueError(f"وقت البداية ({format_hms(start_s)}) يتجاوز مدة الملف الكلية ({format_hms(duration)}).")

                if trim_mode == "remove_range":
                    if end_s is None:
                        raise ValueError("في وضع حذف جزء من المنتصف يجب تحديد وقت النهاية أيضاً.")
                    if duration > 0 and end_s > duration:
                        end_s = duration
                    bitrate_kbps = parse_bitrate_kbps(cfg.get("bitrate", "48k"), 48)
                    _, ch_ov = resolve_use_mono(False)
                    out_path = job.job_dir / f"{stem}_removed.{out_fmt}"
                    base_flts = build_audio_filters()
                    post_chain = ("," + ",".join(base_flts)) if base_flts else ""
                    if start_s <= 0.05:
                        # احذف من البداية حتى end_s فقط
                        args = ["-ss", f"{end_s:.3f}", "-i", str(in_path), *build_codec_args(out_fmt, bitrate_kbps, ch_ov, base_flts), str(out_path)]
                        exp_dur = max(1.0, duration - end_s)
                    elif duration > 0 and end_s >= duration - 0.05:
                        args = ["-i", str(in_path), "-t", f"{start_s:.3f}", *build_codec_args(out_fmt, bitrate_kbps, ch_ov, base_flts), str(out_path)]
                        exp_dur = max(1.0, start_s)
                    else:
                        # استخدام مدخلين منفصلين (-t و -ss) يمنع FFmpeg من تخزين ساعات كاملة في الرام (يخفض الرام من 3.2GB إلى ~60MB!)
                        fc = (
                            f"[0:a:{audio_track}]atrim=0:{start_s:.3f},asetpts=PTS-STARTPTS[a0];"
                            f"[1:a:{audio_track}]asetpts=PTS-STARTPTS[a1];"
                            f"[a0][a1]concat=n=2:v=0:a=1{post_chain}[aout]"
                        )
                        args = [
                            "-t", f"{(start_s + 2.0):.3f}", "-i", str(in_path),
                            "-ss", f"{end_s:.3f}", "-i", str(in_path),
                            "-filter_complex", fc, "-map", "[aout]",
                            *build_codec_args(out_fmt, bitrate_kbps, ch_ov, [], use_track_map=False),
                            str(out_path),
                        ]
                        exp_dur = max(1.0, duration - (end_s - start_s))
                    with job.lock:
                        job.message = "جاري حذف النطاق المحدد ودمج الباقي..."
                    ok, err, _ = run_ffmpeg_with_progress(job, args, exp_dur, threads=threads)
                else:
                    if end_s is not None and duration > 0 and end_s > duration:
                        end_s = duration
                        with job.lock:
                            job.warnings.append(f"تم ضبط وقت النهاية تلقائياً على نهاية الملف ({format_hms(duration)}).")
                    fast_copy = bool(cfg.get("fast_copy", False)) and not has_eq_or_fx and fade_edges < 0.05 and not meta_args
                    exp_dur = (end_s - start_s) if end_s is not None else max(1.0, duration - start_s)
                    if fast_copy:
                        ext_keep = pick_copy_ext(job.orig_name, media["codec"], out_fmt)
                        out_path = job.job_dir / f"{stem}_cut.{ext_keep}"
                        args = ["-ss", f"{start_s:.3f}", "-i", str(in_path)]
                        if end_s is not None:
                            args += ["-t", f"{(end_s - start_s):.3f}"]
                        args += ["-map", track_map, "-vn", "-sn", "-dn", "-c:a", "copy"]
                        if ext_keep == "m4a":
                            args += ["-movflags", "+faststart"]
                        args.append(str(out_path))
                        with job.lock:
                            job.message = "جاري القص الفوري بدون إعادة ترميز..."
                        ok, err, _ = run_ffmpeg_with_progress(job, args, exp_dur, threads=threads)
                        if (not ok or not out_path.exists() or out_path.stat().st_size < 128) and not job.cancel_requested:
                            out_path.unlink(missing_ok=True)
                            fast_copy = False
                            with job.lock:
                                job.warnings.append("تعذر القص الفوري لهذا الملف؛ تم التحويل تلقائياً إلى قص دقيق.")
                    if not fast_copy and not job.cancel_requested:
                        bitrate_kbps = parse_bitrate_kbps(cfg.get("bitrate", "48k"), 48)
                        _, ch_ov = resolve_use_mono(False)
                        out_path = job.job_dir / f"{stem}_cut.{out_fmt}"
                        extra_f: list[str] = []
                        if fade_edges >= 0.05 and exp_dur > fade_edges * 2.1:
                            extra_f.append(f"afade=t=in:st=0:d={fade_edges:.2f}")
                            extra_f.append(f"afade=t=out:st={max(0.0, exp_dur - fade_edges):.2f}:d={fade_edges:.2f}")
                        flts = build_audio_filters(extra_f)
                        args = ["-ss", f"{start_s:.3f}", "-i", str(in_path)]
                        if end_s is not None:
                            args += ["-t", f"{(end_s - start_s):.3f}"]
                        args += [*build_codec_args(out_fmt, bitrate_kbps, ch_ov, flts), str(out_path)]
                        with job.lock:
                            job.message = "جاري القص الدقيق..."
                        ok, err, _ = run_ffmpeg_with_progress(job, args, exp_dur, threads=threads)

            elif action == "split":
                split_by = str(cfg.get("split_by", "minutes"))
                overlap_sec = safe_parse_float(cfg.get("split_overlap", 0), 0.0, 0.0, 30.0)
                bitrate_kbps = parse_bitrate_kbps(cfg.get("bitrate", "48k"), 48)
                fast_copy = bool(cfg.get("fast_split", False)) and not has_eq_or_fx and overlap_sec < 0.1 and not meta_args

                if split_by == "parts":
                    n_parts = safe_parse_int(cfg.get("num_parts", 4), 4, 2, 100)
                    if duration <= 1:
                        raise ValueError("تعذر قياس مدة الملف للتقسيم بالتساوي؛ استخدم التقسيم بالدقائق.")
                    chunk_secs = max(1, int(math.ceil(duration / n_parts)))
                elif split_by == "size_mb":
                    part_mb = safe_parse_float(cfg.get("part_mb", 16), 16.0, 1.0, 500.0)
                    target_part_bytes = part_mb * 0.92 * 1024 * 1024
                    if fast_copy:
                        if duration <= 1 or job.orig_size <= 0:
                            raise ValueError("تعذر حساب مدة الأجزاء من الحجم لهذا الملف.")
                        bytes_per_sec = job.orig_size / duration
                    else:
                        if FORMAT_META[out_fmt]["lossless"]:
                            bytes_per_sec = (44100 * 2 * (1 if channel_mode == "mono" else 2)) * (0.65 if out_fmt == "flac" else 1.0)
                        else:
                            bytes_per_sec = (bitrate_kbps * 1000.0) / 8.0
                    chunk_secs = max(15, int(target_part_bytes / max(100.0, bytes_per_sec)))
                else:
                    chunk_mins = safe_parse_float(cfg.get("chunk_minutes", 15), 15.0, 0.5, 240.0)
                    chunk_secs = max(15, int(chunk_mins * 60))

                parts_dir = job.job_dir / "parts"
                parts_dir.mkdir(exist_ok=True)
                target_ext = out_fmt

                if split_by == "chapters":
                    chapters_text = str(cfg.get("chapters_text") or "")
                    ch_list = parse_chapter_lines(chapters_text, duration)
                    if not ch_list:
                        raise ValueError("اكتب فصلاً واحداً على الأقل بصيغة صحيحة مثل:\n00:00:00 المقدمة\n00:12:30 الباب الأول")
                    ext_use = pick_copy_ext(job.orig_name, media["codec"], out_fmt) if fast_copy else out_fmt
                    target_ext = ext_use
                    _, ch_ov = resolve_use_mono(False)
                    flts = build_audio_filters()
                    for ch in ch_list:
                        with job.lock:
                            if job.cancel_requested:
                                ok = False
                                err = "تم إلغاء العملية فوراً."
                                break
                            job.message = f"جاري قص الفصل {ch['index']} من {len(ch_list)}: {ch['title']}..."
                        p_start = max(0.0, float(ch["start"]) - (overlap_sec if ch["index"] > 1 else 0.0))
                        p_end = ch["end"]
                        if p_end is not None and duration > 0:
                            p_end = min(duration, float(p_end) + overlap_sec)
                        p_dur = (p_end - p_start) if p_end is not None else max(1.0, duration - p_start)
                        pf = parts_dir / f"{ch['index']:02d}_{ch['title']}.{ext_use}"
                        if fast_copy:
                            args = ["-ss", f"{p_start:.3f}", "-i", str(in_path)]
                            if p_end is not None:
                                args += ["-t", f"{max(0.5, p_dur):.3f}"]
                            args += ["-map", track_map, "-vn", "-sn", "-dn", "-c:a", "copy"]
                            if ext_use == "m4a":
                                args += ["-movflags", "+faststart"]
                            args.append(str(pf))
                            ok, err, _ = run_ffmpeg_with_progress(job, args, p_dur, threads=threads)
                            if (not ok or not pf.exists() or pf.stat().st_size < 128) and not job.cancel_requested:
                                pf.unlink(missing_ok=True)
                                args_fb = ["-ss", f"{p_start:.3f}", "-i", str(in_path)]
                                if p_end is not None:
                                    args_fb += ["-t", f"{max(0.5, p_dur):.3f}"]
                                args_fb += [*build_codec_args(out_fmt, bitrate_kbps, ch_ov, flts), str(parts_dir / f"{ch['index']:02d}_{ch['title']}.{out_fmt}")]
                                target_ext = out_fmt
                                ok, err, _ = run_ffmpeg_with_progress(job, args_fb, p_dur, threads=threads)
                        else:
                            args = ["-ss", f"{p_start:.3f}", "-i", str(in_path)]
                            if p_end is not None:
                                args += ["-t", f"{max(0.5, p_dur):.3f}"]
                            args += [*build_codec_args(out_fmt, bitrate_kbps, ch_ov, flts), str(pf)]
                            ok, err, _ = run_ffmpeg_with_progress(job, args, p_dur, threads=threads)
                        if not ok:
                            break
                        with job.lock:
                            job.progress = min(96.0, (ch["index"] / len(ch_list)) * 96.0)
                elif overlap_sec >= 0.1:
                    if duration <= 1:
                        raise ValueError("تعذر قياس مدة الملف لتفعيل التداخل بين الأجزاء.")
                    n_est = max(1, int(math.ceil(duration / chunk_secs)))
                    if n_est > 150:
                        raise ValueError(f"عدد الأجزاء الناتج ({n_est}) كبير جداً؛ كبّر مدة كل جزء.")
                    _, ch_ov = resolve_use_mono(False)
                    flts = build_audio_filters()
                    for idx in range(n_est):
                        with job.lock:
                            if job.cancel_requested:
                                ok = False
                                err = "تم إلغاء العملية فوراً."
                                break
                            job.message = f"جاري إنشاء الجزء {idx + 1} من {n_est} (مع تداخل {overlap_sec:.0f}ث)..."
                        p_start = max(0.0, idx * chunk_secs - (overlap_sec if idx > 0 else 0.0))
                        p_end = min(duration, (idx + 1) * chunk_secs + overlap_sec)
                        p_dur = max(0.5, p_end - p_start)
                        pf = parts_dir / f"{stem}_part_{idx + 1:03d}.{out_fmt}"
                        args = ["-ss", f"{p_start:.3f}", "-i", str(in_path), "-t", f"{p_dur:.3f}",
                                *build_codec_args(out_fmt, bitrate_kbps, ch_ov, flts), str(pf)]
                        ok, err, _ = run_ffmpeg_with_progress(job, args, p_dur, threads=threads)
                        if not ok:
                            break
                        with job.lock:
                            job.progress = min(96.0, ((idx + 1) / n_est) * 96.0)
                else:
                    if fast_copy:
                        ext_keep = pick_copy_ext(job.orig_name, media["codec"], out_fmt)
                        target_ext = ext_keep
                        pattern = str(parts_dir / f"{stem}_part_%03d.{ext_keep}")
                        args = [
                            "-i", str(in_path),
                            "-map", track_map, "-vn", "-sn", "-dn", "-c:a", "copy",
                            "-f", "segment", "-segment_time", str(chunk_secs), "-reset_timestamps", "1",
                        ]
                        if ext_keep == "m4a":
                            args += ["-segment_format_options", "movflags=+faststart"]
                        args.append(pattern)
                        with job.lock:
                            job.message = "جاري التقسيم الفوري بدون إعادة ترميز..."
                        ok, err, _ = run_ffmpeg_with_progress(job, args, duration, threads=threads)
                        produced = sorted(
                            p for p in parts_dir.iterdir()
                            if p.is_file() and p.suffix.lower() == f".{ext_keep}" and p.stat().st_size > 0
                        )
                        if (not ok or not produced) and not job.cancel_requested:
                            shutil.rmtree(parts_dir, ignore_errors=True)
                            parts_dir.mkdir(exist_ok=True)
                            fast_copy = False
                            with job.lock:
                                job.warnings.append("تعذر التقسيم الفوري لهذا الملف؛ تم التحويل إلى تقسيم مع إعادة ترميز.")

                    if not fast_copy and not job.cancel_requested:
                        target_ext = out_fmt
                        _, ch_ov = resolve_use_mono(False)
                        pattern = str(parts_dir / f"{stem}_part_%03d.{out_fmt}")
                        flts = build_audio_filters()
                        args = [
                            "-i", str(in_path),
                            *build_codec_args(out_fmt, bitrate_kbps, ch_ov, flts),
                            "-f", "segment", "-segment_time", str(chunk_secs), "-reset_timestamps", "1",
                        ]
                        if out_fmt == "m4a":
                            args += ["-segment_format_options", "movflags=+faststart"]
                        args.append(pattern)
                        with job.lock:
                            job.message = "جاري تقسيم الصوتية إلى أجزاء..."
                        ok, err, _ = run_ffmpeg_with_progress(job, args, duration, threads=threads)

                if ok:
                    part_files = sorted(
                        p for p in parts_dir.iterdir()
                        if p.is_file() and p.suffix.lower() == f".{target_ext}" and p.stat().st_size > 0
                    )
                    if not part_files:
                        raise ValueError("لم يتم إنتاج أي أجزاء صوتية.")
                    with job.lock:
                        job.message = f"جاري تجميع {len(part_files)} أجزاء في ملف ZIP..."
                    out_path = job.job_dir / f"{stem}_parts_{len(part_files)}.zip"
                    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
                        for idx, pf in enumerate(part_files):
                            with job.lock:
                                if job.cancel_requested:
                                    ok = False
                                    err = "تم إلغاء العملية فوراً."
                                    break
                            zf.write(pf, arcname=pf.name)
                            # حذف كل جزء فور إضافته للـ ZIP لتقليل استهلاك المساحة للنصف!
                            pf.unlink(missing_ok=True)
                            with job.lock:
                                job.progress = min(99.5, 96.0 + ((idx + 1) / len(part_files)) * 3.5)
                    shutil.rmtree(parts_dir, ignore_errors=True)

            elif action == "clean":
                if not has_eq_or_fx:
                    clean_preset = "tajwid_safe"
                bitrate_kbps = parse_bitrate_kbps(cfg.get("bitrate", "64k"), 64)
                _, ch_ov = resolve_use_mono(False)
                out_path = job.job_dir / f"{stem}_clean.{out_fmt}"
                flts = build_audio_filters()
                ok, err = _encode_and_verify(
                    out_path, out_fmt, bitrate_kbps, ch_ov, flts,
                    "جاري تنقية الصوت وموازنة الشدة بأمان...",
                )

            elif action == "silence":
                min_sil = safe_parse_float(cfg.get("min_silence", 1.5), 1.5, 0.2, 15.0)
                keep_breath = safe_parse_float(cfg.get("stop_silence", 0.2), 0.2, 0.0, 1.5)
                remove_start = bool(cfg.get("remove_start_silence", True))
                detect_mode = str(cfg.get("silence_detect", "rms")).lower()
                if detect_mode not in ("rms", "peak", "avg"):
                    detect_mode = "rms"
                thresh_num = safe_parse_int(str(cfg.get("silence_db", "-35")).replace("dB", ""), -35, -60, -15)
                auto_thresh = bool(cfg.get("auto_silence_threshold", True))
                bitrate_kbps = parse_bitrate_kbps(cfg.get("bitrate", "48k"), 48)
                _, ch_ov = resolve_use_mono(False)
                out_path = job.job_dir / f"{stem}_nosilence.{out_fmt}"

                def _run_sil(th_db: int) -> tuple[bool, str, float]:
                    th_str = f"{th_db}dB"
                    sil_parts = []
                    if remove_start:
                        sil_parts.append(
                            f"start_periods=1:start_duration=0.1:start_threshold={th_str}:start_silence={min(keep_breath, 0.3):.2f}"
                        )
                    sil_parts.append(
                        f"stop_periods=-1:stop_duration={min_sil:.2f}:stop_threshold={th_str}:stop_silence={keep_breath:.2f}:detection={detect_mode}"
                    )
                    sil_flt = "silenceremove=" + ":".join(sil_parts)
                    flts = build_audio_filters([sil_flt])
                    with job.lock:
                        job.message = f"جاري حذف فترات الصمت (>{min_sil:.1f}ث عند {th_str})..."
                    run_ok, run_err, _ = run_ffmpeg_with_progress(
                        job,
                        ["-i", str(in_path), *build_codec_args(out_fmt, bitrate_kbps, ch_ov, flts), str(out_path)],
                        duration,
                        threads=threads,
                    )
                    out_dur = (
                        probe_media(out_path, job=job)["duration"]
                        if (run_ok and not job.cancel_requested and out_path.is_file() and out_path.stat().st_size > 256)
                        else 0.0
                    )
                    return run_ok, run_err, out_dur

                if auto_thresh and duration >= 30.0 and not job.cancel_requested:
                    with job.lock:
                        job.message = "جاري قياس مستوى الصوت سريعاً (عينات) لضبط الحساسية..."
                    s_mean, s_max = sample_audio_volume_db(in_path, duration, audio_track=audio_track, job=job)
                    if job.cancel_requested:
                        ok, err = False, "تم إلغاء العملية فوراً."
                    # لو كان التسجيل هادئاً (القمة أقل من أو قريبة جداً من العتبة المختارة)، نضبطها قبل بدء المعالجة الكاملة
                    elif s_max is not None and s_max > -80.0 and s_max < thresh_num + 4.0:
                        base_ref = s_mean if (s_mean is not None and s_mean > -80.0) else s_max
                        suggested = max(-60, min(thresh_num - 6, int(math.floor(base_ref - 8.0))))
                        if suggested < thresh_num:
                            with job.lock:
                                job.warnings.append(
                                    f"الفحص السريع أظهر أن التسجيل هادئ (أعلى قمة ≈ {s_max:.1f}dB) — "
                                    f"تم ضبط الحساسية تلقائياً من {thresh_num}dB إلى {suggested}dB قبل البدء لتوفير الوقت."
                                )
                            thresh_num = suggested

                if not job.cancel_requested:
                    ok, err, out_dur = _run_sil(thresh_num)
                else:
                    ok, err, out_dur = False, "تم إلغاء العملية فوراً.", 0.0
                min_valid = min(1.0, duration * 0.05) if duration >= 5.0 else 0.1
                if ok and duration >= 5.0 and out_dur < min_valid and not job.cancel_requested:
                    if auto_thresh and thresh_num > -52:
                        # إذا كان التسجيل هادئاً جداً والتقطت الحساسية كامل الملف، نعيد تلقائياً بحساسية أهدأ
                        out_path.unlink(missing_ok=True)
                        retry_th = max(-55, thresh_num - 15)
                        with job.lock:
                            job.progress = 5.0
                            job.warnings.append(
                                f"التسجيل منخفض الصوت مقارنة بحساسية {thresh_num}dB — تمت إعادة المعالجة تلقائياً بحساسية {retry_th}dB."
                            )
                        ok, err, out_dur = _run_sil(retry_th)
                        if ok and out_dur < min_valid and not job.cancel_requested and retry_th > -60:
                            out_path.unlink(missing_ok=True)
                            with job.lock:
                                job.progress = 5.0
                                job.warnings.append("تم ضبط حساسية الصمت تلقائياً على -60dB لحماية الكلام الهادئ.")
                            ok, err, out_dur = _run_sil(-60)
                    if ok and out_dur < min_valid and not job.cancel_requested:
                        out_path.unlink(missing_ok=True)
                        ok = False
                        err = (
                            f"حساسية الصمت المختارة ({thresh_num}dB) أقوى من مستوى صوت هذا التسجيل فأدت لحذف الملف كله! "
                            f"جرّب حساسية أهدأ (مثل -50dB) أو فعّل موازنة الشدة (dynaudnorm) أولاً."
                        )

            elif action in ("speed", "effects"):
                speed_val = safe_parse_float(cfg.get("speed", 1.25), 1.25, 0.5, 4.0)
                extra_flts, exp_dur = build_effects_filters(include_speed=True)
                if not extra_flts and not has_eq_or_fx:
                    extra_flts = [build_atempo_filter(speed_val)]
                bitrate_kbps = parse_bitrate_kbps(cfg.get("bitrate", "48k"), 48)
                _, ch_ov = resolve_use_mono(False)
                flts = build_audio_filters(extra_flts)
                tag = f"{speed_val:.2f}".rstrip("0").rstrip(".") + "x" if action == "speed" else "fx"
                out_path = job.job_dir / f"{stem}_{tag}.{out_fmt}"
                with job.lock:
                    job.message = f"جاري تطبيق السرعة ({speed_val:.2f}x)..." if action == "speed" else "جاري تطبيق التأثيرات المتقدمة..."
                ok, err, _ = run_ffmpeg_with_progress(
                    job,
                    ["-i", str(in_path), *build_codec_args(out_fmt, bitrate_kbps, ch_ov, flts), str(out_path)],
                    exp_dur,
                    threads=threads,
                )

            elif action == "merge":
                if len(input_paths) < 2:
                    raise ValueError("يرجى اختيار ملفين صوتيين على الأقل للدمج.")
                if len(input_paths) > MAX_MERGE_FILES:
                    raise ValueError(f"الحد الأقصى للدمج هو {MAX_MERGE_FILES} ملفات.")
                probes = []
                for p in input_paths:
                    if job.cancel_requested:
                        break
                    probes.append(probe_media(p, job=job))
                if job.cancel_requested:
                    ok, err = False, "تم إلغاء العملية فوراً."
                    continue_merge = False
                else:
                    continue_merge = True
                    for idx, pr in enumerate(probes):
                        if not pr["has_audio"]:
                            raise ValueError(f"الملف رقم {idx + 1} ({input_paths[idx].name}) لا يحتوي على مسار صوتي صالح.")
                if continue_merge:
                    total_dur = sum(pr["duration"] for pr in probes)
                    gap_sec = safe_parse_float(cfg.get("merge_gap", 0), 0.0, 0.0, 10.0)
                    crossfade_sec = safe_parse_float(cfg.get("merge_crossfade", 0), 0.0, 0.0, 5.0)
                    fast_merge = bool(cfg.get("fast_merge", False)) and not has_eq_or_fx and gap_sec < 0.05 and crossfade_sec < 0.05 and not meta_args
                    n = len(input_paths)
                else:
                    total_dur = 0.0
                    gap_sec = 0.0
                    crossfade_sec = 0.0
                    fast_merge = False
                    n = 0

                if continue_merge and fast_merge:
                    # تحقق من تطابق الكودك/التردد/القنوات قبل النسخ المباشر
                    c0 = probes[0]
                    same_spec = all(
                        pr["codec"] == c0["codec"]
                        and pr["sample_rate"] == c0["sample_rate"]
                        and pr["channels"] == c0["channels"]
                        for pr in probes[1:]
                    )
                    if same_spec:
                        ext_keep = pick_copy_ext(job.orig_name, c0["codec"], out_fmt)
                        out_path = job.job_dir / f"{stem}_merged_{n}.{ext_keep}"
                        list_file = job.job_dir / "concat_list.txt"
                        with open(list_file, "w", encoding="utf-8") as lf:
                            for p in input_paths:
                                lf.write(f"file '{escape_concat_path(p)}'\n")
                        args = ["-f", "concat", "-safe", "0", "-i", str(list_file), "-map", "0:a:0", "-vn", "-c:a", "copy"]
                        if ext_keep == "m4a":
                            args += ["-movflags", "+faststart"]
                        args.append(str(out_path))
                        with job.lock:
                            job.message = f"جاري الدمج الفوري لـ {n} ملفات (بدون إعادة ترميز)..."
                        ok, err, _ = run_ffmpeg_with_progress(job, args, total_dur, threads=threads)
                        list_file.unlink(missing_ok=True)
                        if (not ok or not out_path.exists() or out_path.stat().st_size < 128) and not job.cancel_requested:
                            out_path.unlink(missing_ok=True)
                            fast_merge = False
                            with job.lock:
                                job.warnings.append("تعذر الدمج الفوري؛ تم التحويل إلى الدمج المتوافق مع إعادة الترميز.")
                    else:
                        fast_merge = False
                        with job.lock:
                            job.warnings.append("تختلف خصائص الملفات (الكودك/التردد/القنوات)؛ تم الدمج مع توحيد تلقائي.")

                if not fast_merge and not job.cancel_requested:
                    bitrate_kbps = parse_bitrate_kbps(cfg.get("bitrate", "48k"), 48)
                    is_mono, ch_ov = resolve_use_mono(False)
                    if ch_ov == 0:
                        target_mono = all(pr["channels"] == 1 for pr in probes)
                    else:
                        target_mono = (ch_ov == 1)
                    ch_layout = "mono" if target_mono else "stereo"
                    ch_count = 1 if target_mono else 2

                    if req_sample_rate > 0:
                        target_sr = pick_valid_sample_rate(out_fmt, req_sample_rate, 44100, bitrate_kbps, target_mono)
                    elif out_fmt == "opus":
                        target_sr = 24000 if (fast_speech_mode and target_mono and bitrate_kbps <= 64) else 48000
                    elif out_fmt in ("wav", "flac"):
                        target_sr = 24000 if (fast_speech_mode and target_mono and out_fmt == "wav") else 44100
                    else:
                        target_sr = 24000 if (fast_speech_mode and target_mono and bitrate_kbps <= 64) else 44100

                    out_path = job.job_dir / f"{stem}_merged_{n}.{out_fmt}"
                    args = []
                    for p in input_paths:
                        args += ["-i", str(p)]

                    norm_parts = []
                    for i in range(n):
                        norm_parts.append(
                            f"[{i}:a:0]aresample={target_sr}:async=1,aformat=channel_layouts={ch_layout},asetpts=PTS-STARTPTS[a{i}]"
                        )

                    post_flts = build_audio_filters()
                    post_chain = ("," + ",".join(post_flts)) if post_flts else ""

                    if crossfade_sec >= 0.1 and gap_sec < 0.05:
                        min_clip = min((pr["duration"] for pr in probes if pr["duration"] > 0), default=10.0)
                        cf = min(crossfade_sec, max(0.05, min_clip * 0.4))
                        prev_lbl = "a0"
                        for i in range(1, n):
                            nxt_lbl = f"cf{i}" if i < n - 1 else "cf_end"
                            norm_parts.append(f"[{prev_lbl}][a{i}]acrossfade=d={cf:.2f}:c1=tri:c2=tri[{nxt_lbl}]")
                            prev_lbl = nxt_lbl
                        if post_chain:
                            norm_parts.append(f"[{prev_lbl}]{post_chain.lstrip(',')}[aout]")
                            out_map = "[aout]"
                        else:
                            out_map = f"[{prev_lbl}]"
                        exp_merge_dur = max(0.5, total_dur - cf * (n - 1))
                    elif gap_sec >= 0.05:
                        concat_refs = []
                        for i in range(n):
                            concat_refs.append(f"[a{i}]")
                            if i < n - 1:
                                g_lbl = f"g{i}"
                                norm_parts.append(
                                    f"anullsrc=r={target_sr}:cl={ch_layout},atrim=duration={gap_sec:.2f}[{g_lbl}]"
                                )
                                concat_refs.append(f"[{g_lbl}]")
                        total_segs = len(concat_refs)
                        norm_parts.append(f"{''.join(concat_refs)}concat=n={total_segs}:v=0:a=1{post_chain}[aout]")
                        out_map = "[aout]"
                        exp_merge_dur = total_dur + gap_sec * (n - 1)
                    else:
                        refs = "".join(f"[a{i}]" for i in range(n))
                        norm_parts.append(f"{refs}concat=n={n}:v=0:a=1{post_chain}[aout]")
                        out_map = "[aout]"
                        exp_merge_dur = total_dur

                    filter_complex = ";".join(norm_parts)
                    args += [
                        "-filter_complex", filter_complex,
                        "-map", out_map,
                        *build_codec_args(out_fmt, bitrate_kbps, ch_count, [], use_track_map=False),
                        str(out_path),
                    ]
                    with job.lock:
                        job.message = f"جاري دمج {n} ملفات صوتية وتوحيد جودتها..."
                    ok, err, _ = run_ffmpeg_with_progress(job, args, exp_merge_dur, threads=threads)

            elif action == "info":
                with job.lock:
                    job.message = "جاري تحليل مستوى الصوت وفترات الصمت..."
                analyze_silence = bool(cfg.get("analyze_silence", True))
                sil_thresh = safe_parse_int(str(cfg.get("silence_db", "-35")).replace("dB", ""), -35, -60, -15)
                af_chain = "volumedetect"
                if analyze_silence:
                    af_chain += f",silencedetect=noise={sil_thresh}dB:d=1.0"
                args = ["-i", str(in_path), "-map", track_map, "-vn", "-sn", "-dn", "-af", af_chain, "-f", "null", "-"]
                ok, err, stats_txt = run_ffmpeg_with_progress(
                    job, args, duration, threads=threads, capture_stderr_all=True
                )
                if ok and not job.cancel_requested:
                    mean_vol = None
                    max_vol = None
                    m_mean = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", stats_txt)
                    m_max = re.search(r"max_volume:\s*([-\d.]+)\s*dB", stats_txt)
                    if m_mean:
                        mean_vol = float(m_mean.group(1))
                    if m_max:
                        max_vol = float(m_max.group(1))
                    sil_durs = [float(x) for x in re.findall(r"silence_duration:\s*([\d.]+)", stats_txt)]
                    total_sil = round(sum(sil_durs), 1)
                    sil_pct = round((total_sil / duration) * 100.0, 1) if duration > 0 else 0.0

                    estimates = {}
                    if duration > 0:
                        for br in (16, 24, 32, 48, 64, 96, 128, 192):
                            estimates[f"{br}k"] = format_size(int((br * 1000 / 8) * duration))

                    suggested_sil_db = -35
                    if mean_vol is not None and mean_vol > -80.0:
                        suggested_sil_db = max(-60, min(-20, int(math.floor(mean_vol - 8.0))))
                    elif max_vol is not None and max_vol > -80.0:
                        suggested_sil_db = max(-60, min(-20, int(math.floor(max_vol - 16.0))))

                    report_data = {
                        "filename": job.orig_name,
                        "format": media["format_name"],
                        "codec": media["codec"],
                        "duration_hms": media["duration_hms"],
                        "duration_sec": round(duration, 2),
                        "size_human": media["size_human"],
                        "bitrate_kbps": media["bitrate_kbps"],
                        "sample_rate": media["sample_rate"],
                        "channels": media["channels"],
                        "channel_layout": media["channel_layout"],
                        "has_video": media["has_video"],
                        "audio_streams": media["audio_streams"],
                        "chapters": media["chapters"],
                        "tags": media["tags"],
                        "mean_volume_db": mean_vol,
                        "max_volume_db": max_vol,
                        "suggested_silence_db": suggested_sil_db,
                        "silence_count": len(sil_durs),
                        "silence_total_sec": total_sil,
                        "silence_total_hms": format_hms(total_sil),
                        "silence_pct": sil_pct,
                        "size_estimates": estimates,
                    }
                    out_path = job.job_dir / f"{stem}_report.txt"
                    lines = [
                        f"=== تقرير تحليل الصوت — Audio Factory Pro v{APP_VERSION} ===",
                        f"الملف: {job.orig_name}",
                        f"الحجم: {media['size_human']} ({media['size_bytes']} bytes)",
                        f"المدة: {media['duration_hms']} ({duration:.2f} ثانية)",
                        f"الحاوية: {media['format_name']}",
                        f"الكودك الأساسي: {media['codec']}",
                        f"معدل البت: {media['bitrate_kbps']} kbps",
                        f"تردد العينات: {media['sample_rate']} Hz",
                        f"عدد القنوات: {media['channels']} ({media['channel_layout'] or '-'})",
                        f"مسارات الصوت: {len(media['audio_streams'])}",
                        f"متوسط شدة الصوت (Mean): {mean_vol if mean_vol is not None else 'N/A'} dB",
                        f"أعلى قمة صوت (Peak): {max_vol if max_vol is not None else 'N/A'} dB",
                        f"حساسية حذف الصمت المقترحة: {suggested_sil_db} dB",
                        f"فترات الصمت (>=1ث عند {sil_thresh}dB): {len(sil_durs)} فترة — المجموع {format_hms(total_sil)} ({sil_pct}%)",
                        "",
                        "--- الحجم المتوقع بعد التحويل ---",
                    ]
                    for k, v in estimates.items():
                        lines.append(f"  {k}: ≈ {v}")
                    if media["chapters"]:
                        lines.append("")
                        lines.append("--- الفصول المدمجة (Chapters) ---")
                        for ch in media["chapters"]:
                            lines.append(f"  {ch['start_hms']} {ch['title']}")
                    if media["tags"]:
                        lines.append("")
                        lines.append("--- بيانات التعريف (Metadata) ---")
                        for tk, tv in media["tags"].items():
                            lines.append(f"  {tk}: {tv}")
                    out_path.write_text("\n".join(lines), encoding="utf-8")
                    ok = True

            else:
                raise ValueError(f"عملية غير معروفة: {action}")

            if job.cancel_requested or not ok or out_path is None or not out_path.is_file() or out_path.stat().st_size == 0:
                if out_path and out_path.exists():
                    out_path.unlink(missing_ok=True)
                with job.lock:
                    if job.cancel_requested:
                        job.status = "cancelled"
                        job.error = "تم إلغاء العملية فوراً."
                        job.message = "تم إلغاء العملية فوراً."
                    else:
                        job.status = "error"
                        job.error = err or "فشلت المعالجة أو الملف الناتج فارغ."
                        job.message = job.error
                    job.finished_at = time.time()
                return

            new_size = out_path.stat().st_size
            saved_pct = round((1.0 - (new_size / job.orig_size)) * 100.0, 1) if job.orig_size > 0 else 0.0
            quoted_name = urllib.parse.quote(out_path.name)
            dl_url = f"/download/{job.job_id}/{quoted_name}"
            st_url = f"/stream/{job.job_id}/{quoted_name}"
            playable = out_path.suffix.lower() in (".mp3", ".m4a", ".wav", ".opus", ".ogg", ".oga", ".aac", ".flac")
            remove_cancelled_out = False
            with job.lock:
                if job.cancel_requested:
                    job.status = "cancelled"
                    job.error = "تم إلغاء العملية فوراً."
                    job.message = "تم إلغاء العملية فوراً."
                    job.finished_at = time.time()
                    remove_cancelled_out = True
                else:
                    job.status = "done"
                    job.progress = 100.0
                    job.eta_sec = 0.0
                    job.out_filename = out_path.name
                    job.download_url = dl_url
                    job.stream_url = st_url
                    job.is_audio_playable = playable
                    job.new_size = new_size
                    job.saved_pct = saved_pct
                    job.report = report_data
                    job.message = "اكتملت المعالجة بنجاح!"
                    job.finished_at = time.time()
            if remove_cancelled_out:
                out_path.unlink(missing_ok=True)

        except Exception as exc:
            if out_path and out_path.exists():
                out_path.unlink(missing_ok=True)
            with job.lock:
                if job.cancel_requested:
                    job.status = "cancelled"
                    job.error = "تم إلغاء العملية فوراً."
                    job.message = "تم إلغاء العملية فوراً."
                else:
                    job.status = "error"
                    job.error = str(exc)
                    job.message = str(exc)
                job.finished_at = time.time()
        finally:
            if delete_inputs_after:
                for p in input_paths:
                    try:
                        p.unlink(missing_ok=True)
                    except OSError:
                        pass


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="theme-color" content="#070d19" />
<meta name="mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="af-token" content="__AF_TOKEN__" />
<meta name="af-instance" content="__AF_INSTANCE__" />
<title>مصنع الصوتيات Pro v6.5</title>
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>🏭</text></svg>" />
<style>
  :root {
    --bg: #070d19;
    --card: #111a2e;
    --card-2: #0c1424;
    --border: #1e2d4a;
    --accent: #14b8a6;
    --blue: #38bdf8;
    --gold: #f59e0b;
    --text: #f1f5f9;
    --muted: #94a3b8;
    --ok: #22c55e;
    --danger: #ef4444;
  }
  *, *::before, *::after {
    box-sizing: border-box;
    font-family: system-ui, -apple-system, "Segoe UI", Tahoma, sans-serif;
  }
  html, body {
    margin: 0; padding: 0;
    max-width: 100%; overflow-x: hidden;
    background: radial-gradient(circle at top right, #132347 0%, var(--bg) 55%) var(--bg);
    color: var(--text); min-height: 100vh;
    -webkit-text-size-adjust: 100%;
  }
  body { padding: 12px 12px 56px; }
  .wrap { width: 100%; max-width: 700px; margin: 0 auto; min-width: 0; }
  header { text-align: center; margin-bottom: 12px; }
  header h1 { margin: 0 0 4px; font-size: 1.44rem; line-height: 1.3; }
  header p { margin: 0; font-size: 0.81rem; color: var(--muted); line-height: 1.45; }
  .top-bar { display: flex; justify-content: center; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: 9px; }
  .pill {
    padding: 5px 10px; border-radius: 999px; font-size: 0.74rem; line-height: 1.25;
    background: rgba(20,184,166,0.14); color: var(--accent);
    border: 1px solid rgba(20,184,166,0.35);
    max-width: 100%; overflow-wrap: anywhere;
  }
  .pill-btn {
    cursor: pointer; background: rgba(245,158,11,0.12);
    color: var(--gold); border: 1px solid rgba(245,158,11,0.38);
    font-weight: 700; touch-action: manipulation;
  }
  .pill-new {
    cursor: pointer; background: rgba(56,189,248,0.14);
    color: var(--blue); border: 1px solid rgba(56,189,248,0.45);
    font-weight: 700; touch-action: manipulation;
  }
  .pill-info {
    background: rgba(56,189,248,0.12); color: var(--blue); border-color: rgba(56,189,248,0.35);
  }
  .card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 16px; padding: 14px; margin-bottom: 12px;
    box-shadow: 0 10px 25px rgba(0,0,0,0.32);
    width: 100%; min-width: 0; overflow: hidden;
  }
  .src-switch { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; margin-bottom: 10px; }
  .src-switch > * { min-width: 0; }
  .src-btn {
    padding: 10px 6px; border-radius: 10px; border: 1px solid var(--border);
    background: var(--card-2); color: var(--muted); font-size: 0.79rem;
    font-weight: 700; cursor: pointer; text-align: center; line-height: 1.3;
    touch-action: manipulation; width: 100%;
  }
  .src-btn.active { background: rgba(56,189,248,0.16); color: var(--blue); border-color: var(--blue); }
  .dropzone {
    border: 2px dashed #334155; border-radius: 12px; padding: 18px 12px;
    text-align: center; cursor: pointer; background: var(--card-2); display: block;
    transition: border-color 0.2s, background 0.2s; width: 100%; min-width: 0;
  }
  .dropzone.drag { border-color: var(--accent); background: rgba(20,184,166,0.12); }
  .dropzone input { display: none; }
  .file-meta {
    margin-top: 10px; font-size: 0.82rem; color: var(--gold);
    font-weight: 600; line-height: 1.5; overflow-wrap: anywhere; word-break: break-word;
  }
  .probe-badges { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 6px; }
  .pbadge {
    font-size: 0.72rem; padding: 2px 8px; border-radius: 6px;
    background: #172542; color: #cbd5e1; border: 1px solid var(--border);
    max-width: 100%; overflow-wrap: anywhere;
  }
  audio { display: block; width: 100%; max-width: 100%; margin-top: 10px; border-radius: 8px; height: 42px; }
  .tabs { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 6px; margin-bottom: 10px; }
  @media (max-width: 540px) { .tabs { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  .tab {
    padding: 9px 5px; border-radius: 10px; border: 1px solid var(--border);
    background: var(--card-2); color: var(--muted); font-weight: 700;
    font-size: 0.77rem; cursor: pointer; text-align: center; user-select: none;
    line-height: 1.3; min-width: 0; width: 100%; touch-action: manipulation;
  }
  .tab.active { background: var(--accent); color: #042f2e; border-color: var(--accent); }
  .info-bar-btn {
    margin: 0 0 10px; width: 100%; padding: 9px 10px; border-radius: 10px;
    border: 1px solid var(--border); background: #172542; color: var(--blue);
    font-size: 0.78rem; font-weight: 700; cursor: pointer; line-height: 1.35;
    touch-action: manipulation;
  }
  .info-bar-btn.active { background: rgba(56,189,248,0.22); border-color: var(--blue); color: #e0f2fe; }
  .ratio-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; margin: 8px 0; }
  .ratio-grid-4 { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; margin: 6px 0; }
  @media (max-width: 480px) { .ratio-grid-4 { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  .ratio-btn, .preset-chip {
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    padding: 9px 5px; border-radius: 10px; border: 1px solid var(--border);
    background: var(--card-2); color: var(--text); font-size: 0.77rem;
    font-weight: 700; cursor: pointer; text-align: center; line-height: 1.3;
    min-width: 0; width: 100%; touch-action: manipulation;
  }
  .ratio-btn.active, .preset-chip.active {
    border-color: var(--gold); background: rgba(245,158,11,0.16); color: var(--gold);
  }
  .ratio-sub { display: block; font-size: 0.7rem; color: var(--muted); margin-top: 2px; font-weight: 400; }
  label { display: block; font-size: 0.79rem; color: var(--muted); margin: 9px 0 4px; line-height: 1.35; }
  .lbl-row {
    display: flex; align-items: baseline; justify-content: space-between;
    gap: 8px; margin: 9px 0 4px; min-width: 0;
  }
  .lbl-row label { margin: 0; min-width: 0; flex: 1; }
  .range-val {
    color: var(--blue); font-weight: 700; font-size: 0.78rem;
    white-space: nowrap; flex-shrink: 0; direction: ltr;
  }
  select, input[type="text"], input[type="number"], input[type="search"], textarea {
    display: block; width: 100%; max-width: 100%; min-width: 0;
    padding: 9px 10px; border-radius: 10px;
    border: 1px solid var(--border); background: var(--card-2);
    color: #fff; font-size: 0.89rem;
  }
  textarea { resize: vertical; min-height: 92px; line-height: 1.5; font-family: ui-monospace, monospace; }
  input[type="range"] { display: block; width: 100%; max-width: 100%; margin: 2px 0 4px; accent-color: var(--accent); }
  .row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; align-items: end; }
  .row > * { min-width: 0; }
  @media (max-width: 390px) { .row.stack-xs { grid-template-columns: minmax(0, 1fr); } }
  .flex-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: flex-end; }
  .flex-row > * { flex: 1 1 160px; min-width: 0; }
  .mini-btn {
    margin-top: 6px; width: 100%; padding: 8px 10px; border-radius: 8px;
    border: 1px solid var(--border); background: #172542; color: var(--blue);
    font-size: 0.77rem; font-weight: 700; cursor: pointer; line-height: 1.35;
    touch-action: manipulation; overflow-wrap: anywhere;
  }
  .mini-btn-inline {
    padding: 6px 9px; border-radius: 7px; border: 1px solid var(--border);
    background: #172542; color: var(--text); font-size: 0.75rem; cursor: pointer;
    flex-shrink: 0; touch-action: manipulation; text-decoration: none;
    display: inline-flex; align-items: center; justify-content: center;
  }
  .mini-btn-inline:disabled { opacity: 0.35; cursor: not-allowed; }
  .mini-btn-danger { color: #fca5a5; border-color: rgba(239,68,68,0.42); }
  .mini-btn-ok { color: #86efac; border-color: rgba(34,197,94,0.42); }
  .check {
    display: flex; align-items: flex-start; gap: 8px; margin-top: 9px;
    font-size: 0.81rem; color: var(--text); cursor: pointer; line-height: 1.4;
  }
  .check input { width: 17px; height: 17px; margin-top: 1px; accent-color: var(--accent); flex-shrink: 0; }
  details {
    margin-top: 10px; background: var(--card-2); border: 1px solid var(--border);
    border-radius: 12px; padding: 8px 10px; min-width: 0;
  }
  summary {
    cursor: pointer; font-weight: 700; font-size: 0.82rem; color: var(--blue);
    user-select: none; padding: 3px 0; line-height: 1.35;
  }
  .btn {
    width: 100%; padding: 13px; border: none; border-radius: 12px;
    background: linear-gradient(135deg, var(--accent), var(--blue));
    color: #042f2e; font-size: 1rem; font-weight: 800; cursor: pointer;
    margin-top: 12px; touch-action: manipulation;
  }
  .btn:disabled { opacity: 0.5; cursor: not-allowed; }
  .cancel-btn {
    width: 100%; padding: 11px; border: 1px solid var(--danger); border-radius: 10px;
    background: rgba(239,68,68,0.18); color: #fecaca; font-weight: 800;
    cursor: pointer; margin-top: 8px; font-size: 0.9rem; touch-action: manipulation;
  }
  .prog-wrap {
    margin-top: 12px; background: var(--card-2); border: 1px solid var(--border);
    border-radius: 12px; padding: 12px; display: none; min-width: 0;
  }
  .prog-head { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; font-size: 0.84rem; }
  .prog-head span { min-width: 0; overflow-wrap: anywhere; }
  .prog-head b { flex-shrink: 0; white-space: nowrap; }
  .prog-sub { font-size: 0.77rem; color: var(--blue); margin-top: 4px; line-height: 1.5; overflow-wrap: anywhere; }
  .bar-bg { height: 11px; background: #1e293b; border-radius: 999px; overflow: hidden; margin: 8px 0; }
  .bar-fill { height: 100%; width: 0%; background: linear-gradient(90deg, var(--accent), var(--blue)); transition: width 0.2s; }
  .status {
    display: none; margin-top: 12px; padding: 12px; border-radius: 12px;
    font-size: 0.85rem; line-height: 1.6; min-width: 0; overflow-wrap: anywhere; word-break: break-word;
  }
  .status.ok { display: block; background: rgba(34,197,94,0.12); border: 1px solid var(--ok); color: #dcfce7; }
  .status.err { display: block; background: rgba(239,68,68,0.12); border: 1px solid var(--danger); color: #fecaca; }
  .warn-box {
    margin-top: 8px; padding: 9px 10px; border-radius: 8px; font-size: 0.78rem; line-height: 1.5;
    background: rgba(245,158,11,0.14); border: 1px solid rgba(245,158,11,0.45); color: #fde68a;
    overflow-wrap: anywhere; word-break: break-word;
  }
  .action-btns { display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; margin-top: 10px; }
  .dl-btn, .save-btn, .new-task-btn {
    display: block; width: 100%; max-width: 100%; text-align: center; text-decoration: none;
    padding: 12px 10px; border-radius: 10px; font-weight: 800; cursor: pointer;
    font-size: 0.88rem; line-height: 1.4; overflow-wrap: anywhere; word-break: break-word;
    touch-action: manipulation;
  }
  .dl-btn { background: var(--ok); color: #052e16; border: none; }
  .save-btn { background: rgba(56,189,248,0.18); border: 1px solid var(--blue); color: #e0f2fe; }
  .new-task-btn { background: rgba(20,184,166,0.18); border: 1px solid var(--accent); color: #ccfbf1; }
  .hidden { display: none !important; }
  .merge-item {
    display: flex; align-items: center; justify-content: space-between; gap: 5px;
    padding: 6px 8px; margin-top: 5px; border-radius: 8px;
    background: var(--card-2); border: 1px solid var(--border); font-size: 0.78rem; min-width: 0;
  }
  .merge-item-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--blue); }
  .report-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; margin-top: 8px; }
  @media (max-width: 390px) { .report-grid { grid-template-columns: minmax(0, 1fr); } }
  .rbox {
    background: rgba(0,0,0,0.28); border: 1px solid var(--border); border-radius: 8px;
    padding: 7px 9px; font-size: 0.78rem; min-width: 0; overflow-wrap: anywhere;
  }
  .rbox b { color: var(--gold); display: block; font-size: 0.71rem; margin-bottom: 1px; }
  .est-table { width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 0.77rem; table-layout: fixed; }
  .est-table td, .est-table th { border: 1px solid var(--border); padding: 4px 6px; text-align: center; overflow-wrap: anywhere; }
  .hist-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 4px; }
  .hist-item {
    padding: 8px 9px; border-radius: 10px; background: var(--card-2);
    border: 1px solid var(--border); margin-top: 7px; font-size: 0.79rem; min-width: 0;
  }
  .hist-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-width: 0; }
  .hist-meta { min-width: 0; flex: 1; }
  .hist-name { color: #e2e8f0; font-weight: 600; overflow-wrap: anywhere; word-break: break-word; line-height: 1.35; }
  .hist-sub { font-size: 0.71rem; color: var(--muted); margin-top: 2px; }
  .hist-actions { display: flex; align-items: center; gap: 5px; flex-shrink: 0; }
  .speed-chips { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 6px; }
  .speed-chips button {
    padding: 5px 9px; border-radius: 8px; border: 1px solid var(--border);
    background: var(--card-2); color: var(--text); font-size: 0.76rem; cursor: pointer;
    touch-action: manipulation;
  }
  .speed-chips button.active { background: var(--accent); color: #042f2e; border-color: var(--accent); font-weight: 700; }
  .hint { font-size: 0.76rem; color: var(--muted); margin-top: 5px; line-height: 1.48; overflow-wrap: anywhere; }
  .toast {
    position: fixed; left: 12px; right: 12px; bottom: 14px;
    max-width: 560px; margin: 0 auto; z-index: 9999;
    padding: 11px 14px; border-radius: 12px; text-align: center;
    background: #0f172a; border: 1px solid var(--accent); color: #f8fafc;
    font-size: 0.84rem; font-weight: 700; box-shadow: 0 12px 28px rgba(0,0,0,0.55);
    display: none; overflow-wrap: anywhere;
  }
  .toast.show { display: block; }
  .toast.err { border-color: var(--danger); color: #fecaca; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>🏭 مصنع الصوتيات Pro v6.5</h1>
    <p>أوفلاين 100% على موبايلك — محصّن، شامل 10 أدوات + فحص وفصول، ومريح تماماً</p>
    <div class="top-bar">
      <span class="pill" id="engineBadge">جاري الفحص...</span>
      <span class="pill pill-info" id="diskBadge">💾 ...</span>
      <button class="pill pill-new" id="topNewTaskBtn" type="button">🆕 مهمة جديدة</button>
      <button class="pill pill-btn" id="cleanupBtn" type="button">🧹 تنظيف المؤقت</button>
    </div>
  </header>

  <div class="card" id="sourceCard">
    <div class="src-switch">
      <button type="button" class="src-btn active" id="srcUploadBtn">📂 اختيار من المتصفح</button>
      <button type="button" class="src-btn" id="srcLocalBtn">⚡ مباشر من الجهاز (موصى به)</button>
    </div>

    <div id="uploadPickerWrap">
      <label class="dropzone" id="dropzone">
        <input type="file" id="fileInput" accept="audio/*,video/*,.opus,.ogg,.oga,.amr,.m4a,.m4b,.mp3,.wav,.flac,.aac,.ac3,.wma,.mkv,.mp4,.webm,.mov,.3gp" />
        <div style="font-size:1.7rem;">📂</div>
        <div style="font-weight:700;" id="dropTitle">اضغط أو اسحب أي ملف صوتي أو فيديو هنا</div>
        <div style="font-size:0.74rem;color:#94a3b8;margin-top:3px;">MP3 • OPUS • M4A • M4B • OGG • FLAC • WAV • AAC • AMR • MP4 • MKV</div>
      </label>
      <div id="largeFileBanner" class="warn-box hidden"></div>
    </div>

    <div id="localPickerWrap" class="hidden">
      <label for="localSearch">ابحث أو اختر مباشرة من التنزيلات / تليجرام / واتساب / التسجيلات (0 ثانية نقل!):</label>
      <input type="search" id="localSearch" placeholder="🔍 اكتب جزءاً من اسم الملف أو المجلد..." style="margin-bottom:6px;" />
      <select id="localFileSelect"><option value="">جاري تجهيز قائمة الصوتيات...</option></select>
      <div class="hint" id="localScanMeta" style="margin-top:4px;font-size:0.74rem;min-height:16px;"></div>
      <div class="flex-row" style="margin-top:6px;">
        <button type="button" class="mini-btn" id="refreshLocalBtn" style="margin-top:0;">🔄 تحديث القائمة</button>
        <button type="button" class="mini-btn hidden" id="addLocalMergeBtn" style="margin-top:0;">➕ إضافة لقائمة الدمج</button>
      </div>
    </div>

    <div class="file-meta" id="fileMeta"></div>
    <div class="probe-badges" id="probeBadges"></div>
    <div id="mergeListWrap" class="hidden"></div>
    <audio id="audioPlayer" controls class="hidden"></audio>
  </div>

  <div class="card" id="toolsCard">
    <div class="tabs">
      <button type="button" class="tab active" data-action="compress">📉 ضغط الحجم</button>
      <button type="button" class="tab" data-action="convert">🔄 تحويل الصيغة</button>
      <button type="button" class="tab" data-action="trim">✂️ قص وتقطيع</button>
      <button type="button" class="tab" data-action="split">🧩 تقسيم ZIP</button>
      <button type="button" class="tab" data-action="extract">🎬 صوت فيديو</button>
      <button type="button" class="tab" data-action="clean">✨ تنقية صوت</button>
      <button type="button" class="tab" data-action="silence">🔇 حذف الصمت</button>
      <button type="button" class="tab" data-action="speed">⚡ السرعة</button>
      <button type="button" class="tab" data-action="effects">🎛️ تأثيرات</button>
      <button type="button" class="tab" data-action="merge">🔗 دمج ملفات</button>
    </div>
    <button type="button" class="info-bar-btn" id="infoQuickBtn">📊 فحص وتحليل الملف (المعلومات + شدة الصوت dB + الفصول + فترات الصمت)</button>

    <!-- ضغط -->
    <div id="sec_compress">
      <label>اختر طريقة أو قالب الضغط:</label>
      <div class="ratio-grid">
        <button type="button" class="ratio-btn active" data-mode="ratio_50">النصف (50%)<span class="ratio-sub" id="est50">تقليص للنصف</span></button>
        <button type="button" class="ratio-btn" data-mode="ratio_25">الربع (25%)<span class="ratio-sub" id="est25">تقليص للربع</span></button>
        <button type="button" class="ratio-btn" data-mode="ratio_10">العُشر (10%)<span class="ratio-sub" id="est10">أقصى ضغط</span></button>
      </div>
      <div class="ratio-grid-4">
        <button type="button" class="preset-chip" data-mode="preset_lecture">🎙️ محاضرة</button>
        <button type="button" class="preset-chip" data-mode="preset_quran">📖 تجويد</button>
        <button type="button" class="preset-chip" data-mode="preset_whatsapp">💬 واتساب 15MB</button>
        <button type="button" class="preset-chip" data-mode="preset_telegram">✈️ تيليجرام 48MB</button>
      </div>
      <div class="row" style="margin-top:6px;">
        <button type="button" class="ratio-btn" data-mode="target_mb">🎯 حجم محدد (MB)</button>
        <button type="button" class="ratio-btn" data-mode="manual">🎛️ جودة يدوية (kbps)</button>
      </div>
      <div id="targetMbWrap" class="hidden">
        <label for="targetMb">الحجم المستهدف (بالميجابايت)</label>
        <input type="number" id="targetMb" value="15" min="0.2" max="2000" step="0.5" />
      </div>
      <div class="hint" id="compressHint">🛡️ حماية سلامة الكلام مفعّلة تلقائياً (فحص 7 نقاط + حماية Stereo من إلغاء الطور + جودة جاهزة لتفريغ Gemini).</div>
    </div>

    <!-- تحويل -->
    <div id="sec_convert" class="hidden">
      <div class="hint">اختر صيغة الإخراج والجودة والتردد والقنوات من الإعدادات بالأسفل لتحويل أي ملف صوتي أو فيديو بكل حرية.</div>
    </div>

    <!-- استخراج من فيديو -->
    <div id="sec_extract" class="hidden">
      <div id="audioTrackWrap" class="hidden">
        <label for="audioTrackSelect">مسار الصوت داخل الفيديو (للفيديوهات متعددة اللغات):</label>
        <select id="audioTrackSelect"><option value="0">المسار الافتراضي (#1)</option></select>
      </div>
      <label class="check">
        <input type="checkbox" id="fastExtractCheck" checked />
        <span>سحب الصوت الفوري بدون إعادة ترميز (في ثوانٍ وبأعلى جودة أصلية)</span>
      </label>
      <div class="hint">لو اخترت فلتر تنقية أو تعديل صوت أو بيانات تعريف (Metadata)، يتم التحويل تلقائياً للصيغة المختارة.</div>
    </div>

    <!-- قص -->
    <div id="sec_trim" class="hidden">
      <label for="trimMode">وضع القص:</label>
      <select id="trimMode">
        <option value="keep_range" selected>الاحتفاظ بالجزء المحدد فقط (من ← إلى)</option>
        <option value="remove_range">حذف الجزء المحدد من المنتصف ودمج الباقي</option>
      </select>
      <div class="row">
        <div>
          <label for="startTime">من الوقت (البداية)</label>
          <input type="text" id="startTime" value="00:00:00" placeholder="00:01:30" />
          <button type="button" class="mini-btn" id="grabStart">📍 التقط وقت المشغّل</button>
        </div>
        <div>
          <label for="endTime">إلى الوقت (النهاية)</label>
          <input type="text" id="endTime" value="" placeholder="فارغ = للنهاية" />
          <button type="button" class="mini-btn" id="grabEnd">📍 التقط وقت المشغّل</button>
        </div>
      </div>
      <button type="button" class="mini-btn" id="ringtonePresetBtn">🔔 تجهيز كنغمة رنين (30 ثانية من البداية + Fade ناعم)</button>
      <div class="lbl-row">
        <label for="trimFade">تدرّج ناعم على أطراف القص Fade</label>
        <span class="range-val" id="trimFadeVal">0 ث</span>
      </div>
      <input type="range" id="trimFade" min="0" max="5" step="0.5" value="0" />
      <label class="check" id="fastCopyWrap">
        <input type="checkbox" id="fastCopyCheck" checked />
        <span>قص فوري بدون إعادة ترميز (يحتفظ بالصيغة الأصلية، مع تحويل تلقائي عند الحاجة)</span>
      </label>
    </div>

    <!-- تقسيم -->
    <div id="sec_split" class="hidden">
      <div class="row stack-xs">
        <div>
          <label for="splitBy">طريقة التقسيم</label>
          <select id="splitBy">
            <option value="minutes" selected>حسب المدة (بالدقائق)</option>
            <option value="parts">حسب عدد الأجزاء المتساوية</option>
            <option value="size_mb">حسب أقصى حجم لكل جزء (MB)</option>
            <option value="chapters">حسب الفصول / العلامات الزمنية</option>
          </select>
        </div>
        <div id="splitMinsWrap">
          <label for="chunkMins">مدة كل جزء (دقائق)</label>
          <input type="number" id="chunkMins" value="15" min="0.5" max="240" step="0.5" />
        </div>
        <div id="splitPartsWrap" class="hidden">
          <label for="numParts">عدد الأجزاء (2–100)</label>
          <input type="number" id="numParts" value="4" min="2" max="100" />
        </div>
        <div id="splitSizeWrap" class="hidden">
          <label for="partMb">أقصى حجم للجزء (MB)</label>
          <input type="number" id="partMb" value="16" min="1" max="500" step="1" />
        </div>
      </div>
      <div id="splitChaptersWrap" class="hidden">
        <label for="chaptersText">اكتب بداية كل فصل واسمه (سطر لكل فصل):</label>
        <textarea id="chaptersText" placeholder="00:00:00 المقدمة&#10;00:12:30 الباب الأول&#10;00:45:10 الأسئلة"></textarea>
        <div class="hint">يُقطّع الملف ويُسمّي كل جزء باسم الفصل داخل ملف ZIP واحد.</div>
      </div>
      <div class="lbl-row">
        <label for="splitOverlap">تداخل بين الأجزاء Overlap (يمنع قطع الكلمة)</label>
        <span class="range-val" id="overlapVal">0 ث</span>
      </div>
      <input type="range" id="splitOverlap" min="0" max="15" step="1" value="0" />
      <label class="check">
        <input type="checkbox" id="fastSplitCheck" checked />
        <span>تقسيم فوري بدون إعادة ترميز (يقسّم 3 ساعات في ثوانٍ — يعمل عند تداخل = 0)</span>
      </label>
    </div>

    <!-- حذف الصمت -->
    <div id="sec_silence" class="hidden">
      <div class="row">
        <div>
          <label for="minSilence">أقل مدة صمت تُحذف (ث)</label>
          <input type="number" id="minSilence" value="1.5" min="0.2" max="15" step="0.1" />
        </div>
        <div>
          <label for="stopSilence">تنفّس طبيعي يُترك (ث)</label>
          <input type="number" id="stopSilence" value="0.2" min="0" max="1.5" step="0.05" />
        </div>
      </div>
      <div class="row stack-xs">
        <div>
          <div class="lbl-row">
            <label for="silenceDb">حساسية الصمت</label>
            <span class="range-val" id="silDbVal">-35 dB</span>
          </div>
          <input type="range" id="silenceDb" min="-60" max="-15" step="1" value="-35" />
        </div>
        <div>
          <label for="silenceDetect">طريقة الكشف</label>
          <select id="silenceDetect">
            <option value="rms" selected>RMS (الأدق للكلام)</option>
            <option value="peak">Peak (للصوت الهادئ)</option>
            <option value="avg">Average (متوسط)</option>
          </select>
        </div>
      </div>
      <label class="check">
        <input type="checkbox" id="removeStartSil" checked />
        <span>إزالة الصمت الموجود في بداية الملف أيضاً</span>
      </label>
      <label class="check">
        <input type="checkbox" id="autoSilenceThresh" checked />
        <span>ضبط ذكي تلقائي للحساسية (يفحص 3 عينات قبل البدء لتوفير الوقت وحماية الكلام)</span>
      </label>
    </div>

    <!-- السرعة -->
    <div id="sec_speed" class="hidden">
      <div class="lbl-row">
        <label for="speedRange">سرعة الصوت (بدون تغيير النبرة)</label>
        <span class="range-val" id="speedRangeVal">1.25x</span>
      </div>
      <input type="range" id="speedRange" min="0.5" max="4.0" step="0.05" value="1.25" />
      <div class="speed-chips" id="speedChips">
        <button type="button" data-spd="0.5">0.5x</button>
        <button type="button" data-spd="0.75">0.75x</button>
        <button type="button" data-spd="0.85">0.85x</button>
        <button type="button" data-spd="1.0">1.0x</button>
        <button type="button" data-spd="1.15">1.15x</button>
        <button type="button" data-spd="1.25" class="active">1.25x</button>
        <button type="button" data-spd="1.5">1.5x</button>
        <button type="button" data-spd="1.75">1.75x</button>
        <button type="button" data-spd="2.0">2.0x</button>
        <button type="button" data-spd="2.5">2.5x</button>
        <button type="button" data-spd="3.0">3.0x</button>
        <button type="button" data-spd="4.0">4.0x</button>
      </div>
      <div class="hint" id="speedDurEst"></div>
    </div>

    <!-- تأثيرات -->
    <div id="sec_effects" class="hidden">
      <div class="row stack-xs">
        <div>
          <div class="lbl-row">
            <label for="pitchSemi">تغيير النبرة Pitch</label>
            <span class="range-val" id="pitchVal">0</span>
          </div>
          <input type="range" id="pitchSemi" min="-12" max="12" step="1" value="0" />
        </div>
        <div>
          <label for="echoMode">الصدى (Echo / Reverb)</label>
          <select id="echoMode">
            <option value="none" selected>بدون صدى</option>
            <option value="light">صدى خفيف</option>
            <option value="mosque">صدى مسجد دافئ</option>
            <option value="hall">قاعة واسعة</option>
          </select>
        </div>
      </div>
      <div class="row">
        <div>
          <div class="lbl-row"><label for="bassDb">Bass (قرار)</label><span class="range-val" id="bassVal">0 dB</span></div>
          <input type="range" id="bassDb" min="-12" max="12" step="1" value="0" />
        </div>
        <div>
          <div class="lbl-row"><label for="trebleDb">Treble (وضوح)</label><span class="range-val" id="trebleVal">0 dB</span></div>
          <input type="range" id="trebleDb" min="-12" max="12" step="1" value="0" />
        </div>
      </div>
      <div class="row">
        <div>
          <div class="lbl-row"><label for="fadeInSec">Fade In (بداية)</label><span class="range-val" id="fadeInVal">0 ث</span></div>
          <input type="range" id="fadeInSec" min="0" max="15" step="0.5" value="0" />
        </div>
        <div>
          <div class="lbl-row"><label for="fadeOutSec">Fade Out (نهاية)</label><span class="range-val" id="fadeOutVal">0 ث</span></div>
          <input type="range" id="fadeOutSec" min="0" max="15" step="0.5" value="0" />
        </div>
      </div>
      <label for="panMode">التحكم في القنوات (Pan / Channel):</label>
      <select id="panMode">
        <option value="none" selected>طبيعي (بدون تغيير)</option>
        <option value="left_only">أخذ القناة اليسرى فقط (Left → Mono)</option>
        <option value="right_only">أخذ القناة اليمنى فقط (Right → Mono)</option>
        <option value="swap_lr">تبديل اليمين واليسار</option>
      </select>
    </div>

    <!-- دمج -->
    <div id="sec_merge" class="hidden">
      <div class="row">
        <div>
          <div class="lbl-row"><label for="mergeGap">فاصل صمت</label><span class="range-val" id="mergeGapVal">0 ث</span></div>
          <input type="range" id="mergeGap" min="0" max="10" step="0.5" value="0" />
        </div>
        <div>
          <div class="lbl-row"><label for="mergeCrossfade">Crossfade ناعم</label><span class="range-val" id="mergeCfVal">0 ث</span></div>
          <input type="range" id="mergeCrossfade" min="0" max="5" step="0.5" value="0" />
        </div>
      </div>
      <label class="check">
        <input type="checkbox" id="fastMergeCheck" />
        <span>دمج فوري بدون إعادة ترميز (أسرع 40 مرة لو كل الملفات بنفس الصيغة والتردد)</span>
      </label>
      <div class="hint">يمكنك إضافة الملفات من المتصفح أو مباشرة من الجهاز (تبويب مباشر من الجهاز → ➕ إضافة لقائمة الدمج) وترتيبها بأزرار ▲/▼.</div>
    </div>

    <!-- معلومات الفحص -->
    <div id="sec_info" class="hidden">
      <label class="check">
        <input type="checkbox" id="analyzeSilenceCheck" checked />
        <span>تحليل وحساب فترات الصمت أيضاً (يُضاف للتقرير)</span>
      </label>
      <div class="hint">يعرض تقريراً فنياً كاملاً مع متوسط الشدة (Mean dB)، أعلى قمة (Peak dB)، الفصول المدمجة، وتقدير حجم الملف لكل الجودات.</div>
    </div>

    <!-- إعدادات الصوت والصيغة الأساسية -->
    <div id="codecSection">
      <div class="flex-row" style="margin-top:8px;">
        <div>
          <label for="outFormat">صيغة الإخراج</label>
          <select id="outFormat">
            <option value="mp3" selected>MP3 (الأكثر انتشاراً)</option>
            <option value="opus">OPUS (أصغر حجم للتليجرام)</option>
            <option value="m4a">M4A / AAC (ممتاز للموبايل)</option>
            <option value="ogg">OGG Vorbis (جودة/حجم ممتاز)</option>
            <option value="aac">AAC خام (يفضّل M4A للتقديم)</option>
            <option value="flac">FLAC (بدون فقدان جودة)</option>
            <option value="wav">WAV (خام PCM)</option>
          </select>
        </div>
        <div id="bitrateWrap">
          <label for="bitrate">الجودة / معدل البت</label>
          <select id="bitrate">
            <option value="16k">16 kbps (صوت فقط صغير جداً)</option>
            <option value="24k">24 kbps</option>
            <option value="32k">32 kbps</option>
            <option value="48k" selected>48 kbps (متوازن للمحاضرات)</option>
            <option value="64k">64 kbps (واضح)</option>
            <option value="96k">96 kbps (ممتاز)</option>
            <option value="128k">128 kbps (عالٍ)</option>
            <option value="192k">192 kbps (استوديو)</option>
            <option value="256k">256 kbps</option>
            <option value="320k">320 kbps (أقصى جودة)</option>
          </select>
        </div>
      </div>

      <div class="row stack-xs">
        <div>
          <label for="cleanPreset">فلتر التنقية والموازنة</label>
          <select id="cleanPreset">
            <option value="none" selected>بدون تنقية (الأسرع)</option>
            <option value="tajwid_safe">تنقية لطيفة (آمنة للتجويد والكلام)</option>
            <option value="quran_warm">تلاوة وتجويد دافئ (Quran Warm)</option>
            <option value="strong_denoise">عزل ضوضاء قوي (تكييف/شارع)</option>
            <option value="podcast_studio">بودكاست وإذاعة (Compressor+EQ)</option>
            <option value="voice_clarity">إبراز وتوضيح صوت المتحدث</option>
            <option value="normalize_only">موازنة شدة الصوت فقط (dynaudnorm)</option>
            <option value="loudnorm_broadcast">معيار البث العالمي (LUFS)</option>
            <option value="dehum_50hz">إزالة طنين الكهرباء (50Hz)</option>
            <option value="dehum_60hz">إزالة طنين الكهرباء (60Hz)</option>
            <option value="bandpass_phone">عزل ترددات الكلام فقط (مكالمات)</option>
          </select>
        </div>
        <div>
          <div class="lbl-row"><label for="volumeDb">رفع / خفض الصوت</label><span class="range-val" id="volDbVal">0 dB</span></div>
          <input type="range" id="volumeDb" min="-18" max="18" step="1" value="0" />
        </div>
      </div>

      <div id="loudnormTargetWrap" class="hidden">
        <label for="loudnormTarget">مستوى معيار البث المطلوب (LUFS):</label>
        <select id="loudnormTarget">
          <option value="-14">-14 LUFS (مرتفع — مناسب لليوتيوب)</option>
          <option value="-16" selected>-16 LUFS (متوازن — بودكاست وموبايل)</option>
          <option value="-19">-19 LUFS (هادئ — كتب صوتية وتلاوة)</option>
          <option value="-23">-23 LUFS (معيار إذاعي/تلفزيوني)</option>
        </select>
      </div>

      <details>
        <summary>⚙️ إعدادات متقدمة كاملة (اسم الملف، القنوات، التردد، الصيغة، العزل، Metadata)</summary>
        <label for="customName">اسم مخصص للملف الناتج (اختياري — بدون امتداد)</label>
        <input type="text" id="customName" placeholder="اتركه فارغاً لاستخدام الاسم الأصلي" maxlength="70" />

        <div class="row stack-xs">
          <div>
            <label for="channelMode">نظام القنوات</label>
            <select id="channelMode">
              <option value="auto" selected>ذكي تلقائي (Mono عند الضغط العالي)</option>
              <option value="mono">أحادي دائماً (Mono — نصف الحجم)</option>
              <option value="stereo">ستيريو دائماً (Stereo)</option>
              <option value="keep">الاحتفاظ بالأصلي</option>
            </select>
          </div>
          <div>
            <label for="sampleRate">تردد العينات (Sample Rate)</label>
            <select id="sampleRate">
              <option value="0" selected>تلقائي ذكي</option>
              <option value="8000">8 kHz (هاتف)</option>
              <option value="16000">16 kHz (كلام خفيف)</option>
              <option value="22050">22.05 kHz</option>
              <option value="24000">24 kHz (مثالي للمحاضرات)</option>
              <option value="32000">32 kHz</option>
              <option value="44100">44.1 kHz (CD)</option>
              <option value="48000">48 kHz (فيديو/OPUS)</option>
            </select>
          </div>
        </div>

        <div id="mp3OptsWrap" class="row">
          <div>
            <label for="mp3Mode">وضع ترميز MP3</label>
            <select id="mp3Mode">
              <option value="cbr" selected>CBR (معدل بت ثابت)</option>
              <option value="vbr">VBR (جودة متغيرة ذكية)</option>
            </select>
          </div>
          <div id="vbrQWrap" class="hidden">
            <label for="mp3VbrQ">جودة VBR (0 الأعلى، 9 الأصغر)</label>
            <select id="mp3VbrQ">
              <option value="0">0 (أعلى جودة)</option>
              <option value="2">2 (ممتاز)</option>
              <option value="4">4 (جيد جداً)</option>
              <option value="5" selected>5 (متوازن)</option>
              <option value="7">7 (صغير)</option>
              <option value="9">9 (الأصغر)</option>
            </select>
          </div>
        </div>

        <div id="opusOptsWrap" class="hidden">
          <label for="opusApp">وضع OPUS</label>
          <select id="opusApp">
            <option value="voip" selected>VOIP (كلام ومحاضرات)</option>
            <option value="audio">Audio (تجويد/أناشيد/عام)</option>
            <option value="lowdelay">Low Delay (زمن منخفض)</option>
          </select>
        </div>

        <div id="wavOptsWrap" class="hidden">
          <label for="wavDepth">عمق WAV</label>
          <select id="wavDepth">
            <option value="s16le" selected>16-bit PCM (قياسي)</option>
            <option value="s24le">24-bit PCM (احترافي)</option>
          </select>
        </div>

        <div id="flacOptsWrap" class="hidden">
          <label for="flacLevel">مستوى ضغط FLAC (0–8)</label>
          <input type="number" id="flacLevel" value="5" min="0" max="8" />
        </div>

        <div class="row stack-xs">
          <div>
            <div class="lbl-row"><label for="denoiseNr">عزل ضوضاء إضافي (nr)</label><span class="range-val" id="nrVal">0</span></div>
            <input type="range" id="denoiseNr" min="0" max="35" step="1" value="0" />
          </div>
          <div>
            <label for="threadsSel">عدد أنوية المعالج (Termux)</label>
            <select id="threadsSel">
              <option value="0" selected>تلقائي (أقصى سرعة)</option>
              <option value="2">نواتان (حرارة أقل)</option>
              <option value="1">نواة واحدة (توفير بطارية)</option>
              <option value="4">4 أنوية</option>
            </select>
          </div>
        </div>

        <div class="row">
          <div>
            <label for="highpassHz">Highpass (Hz)</label>
            <input type="number" id="highpassHz" value="0" min="0" max="1000" step="10" />
          </div>
          <div>
            <label for="lowpassHz">Lowpass (Hz)</label>
            <input type="number" id="lowpassHz" value="0" min="0" max="20000" step="500" />
          </div>
        </div>

        <label class="check"><input type="checkbox" id="normToggle" /><span>تفعيل موازنة الشدة الديناميكية (dynaudnorm)</span></label>
        <label class="check"><input type="checkbox" id="noiseGateCheck" /><span>بوابة صمت (Noise Gate) لكتم الوشّ الخفيف بين الجمل</span></label>
        <label class="check"><input type="checkbox" id="deesserCheck" /><span>تلطيف حدة حروف الصفير (De-Esser خفيف)</span></label>
        <label class="check"><input type="checkbox" id="autoLimiterCheck" checked /><span>حماية تلقائية ضد تشوّه الصوت (Limiter) عند رفع الصوت</span></label>
        <label class="check"><input type="checkbox" id="fastModeCheck" checked /><span>وضع السرعة القصوى Turbo (أسرع للمحاضرات الطويلة)</span></label>

        <div style="margin-top:8px;border-top:1px solid var(--border);padding-top:6px;">
          <label class="check"><input type="checkbox" id="stripMetaCheck" /><span>حذف بيانات الملف القديمة (Strip Metadata)</span></label>
          <div class="row">
            <div><label for="metaTitle">العنوان (Title)</label><input type="text" id="metaTitle" placeholder="اختياري" /></div>
            <div><label for="metaArtist">المتحدث / القارئ</label><input type="text" id="metaArtist" placeholder="اختياري" /></div>
          </div>
          <div class="row">
            <div><label for="metaAlbum">الألبوم / السلسلة</label><input type="text" id="metaAlbum" placeholder="اختياري" /></div>
            <div><label for="metaYear">السنة</label><input type="text" id="metaYear" placeholder="2026" maxlength="4" /></div>
          </div>
        </div>
        <button type="button" class="mini-btn" id="resetSettingsBtn" style="margin-top:10px;">↺ إعادة ضبط الإعدادات الافتراضية</button>
      </details>
    </div>

    <button class="btn" id="runBtn" type="button">🚀 ابدأ المعالجة الآن</button>

    <div class="prog-wrap" id="progWrap">
      <div class="prog-head">
        <span id="progMsg">جاري البدء...</span>
        <b id="progPct">0%</b>
      </div>
      <div class="bar-bg"><div class="bar-fill" id="barFill"></div></div>
      <div class="prog-sub" id="progLive"></div>
      <button class="cancel-btn" id="cancelBtn" type="button">🛑 إلغاء العملية فوراً</button>
    </div>

    <div class="status" id="statusBox"></div>
  </div>

  <div class="card hidden" id="historyCard">
    <div class="hist-head">
      <b style="font-size:0.88rem;">🕘 المهام الأخيرة في هذه الجلسة</b>
      <div style="display:flex;gap:6px;">
        <button type="button" class="mini-btn-inline" id="refreshHistBtn">🔄 تحديث</button>
        <button type="button" class="mini-btn-inline mini-btn-danger" id="clearHistBtn">🗑️ مسح الكل</button>
      </div>
    </div>
    <audio id="histPreviewPlayer" controls class="hidden" style="margin-bottom:6px;"></audio>
    <div id="historyList"></div>
  </div>
</div>

<div class="toast" id="toastBox"></div>

<script>
  const AF_TOKEN = document.querySelector('meta[name="af-token"]')?.content || "";
  const AF_INSTANCE = document.querySelector('meta[name="af-instance"]')?.content || "";
  let sourceMode = "upload";
  let selectedFiles = [];
  let localMergeItems = [];
  let localFilesCache = [];
  let filteredLocalFiles = [];
  let currentAction = "compress";
  let lastToolAction = "compress";
  let compressMode = "ratio_50";
  let currentDurationSec = 0;
  let exportFolderLabel = "Download/Audio_Factory_Out";
  let activeJobId = null;
  let activeXhr = null;
  let activeUploadId = null;
  let activeUploadIsMerge = false;
  let activeAbortCtrl = null;
  let activeRetryTimer = null;
  let activeRetryResolve = null;
  let taskEpoch = 0;
  let isBusyStarting = false;
  let uploadCancelled = false;
  let uploadTicker = null;
  let pollTimer = null;
  let pollInFlight = false;
  let pollNowFn = null;
  let pollErrors = 0;
  let playerUrl = null;
  let toastTimer = null;
  let probeEpoch = 0;
  let probeAbortCtrl = null;
  let largeMatchEpoch = 0;
  let localFetchInFlight = false;
  let localLastLoadedAt = 0;
  let autoReloadScheduled = false;
  let syncInFlight = false;

  const fileInput = document.getElementById("fileInput");
  const dropzone = document.getElementById("dropzone");
  const fileMeta = document.getElementById("fileMeta");
  const probeBadges = document.getElementById("probeBadges");
  const mergeListWrap = document.getElementById("mergeListWrap");
  const player = document.getElementById("audioPlayer");
  const localSelect = document.getElementById("localFileSelect");
  const localSearch = document.getElementById("localSearch");
  const localScanMeta = document.getElementById("localScanMeta");
  const largeFileBanner = document.getElementById("largeFileBanner");
  const statusBox = document.getElementById("statusBox");
  const histPlayer = document.getElementById("histPreviewPlayer");

  function showToast(msg, isErr = false) {
    const el = document.getElementById("toastBox");
    el.textContent = msg;
    el.className = "toast show" + (isErr ? " err" : "");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.className = "toast"; }, 3400);
  }

  function apiFetch(url, opts = {}) {
    const headers = Object.assign({}, opts.headers || {}, { "X-AF-Token": AF_TOKEN });
    return fetch(url, Object.assign({}, opts, { headers }));
  }

  async function apiFetchWithTimeout(url, opts = {}, timeoutMs = 15000, parentSignal = null) {
    const ctrl = new AbortController();
    let timedOut = false;
    const onParentAbort = () => { try { ctrl.abort(); } catch (_) {} };
    if (parentSignal) {
      if (parentSignal.aborted) { ctrl.abort(); }
      else parentSignal.addEventListener("abort", onParentAbort, { once: true });
    }
    const tid = setTimeout(() => { timedOut = true; try { ctrl.abort(); } catch (_) {} }, timeoutMs);
    try {
      return await apiFetch(url, Object.assign({}, opts, { signal: ctrl.signal }));
    } catch (e) {
      if (timedOut) {
        const err = new Error("انتهت مهلة الاتصال بالسيرفر المحلي — تأكد أن Termux يعمل بالخلفية.");
        err.isTimeout = true;
        throw err;
      }
      throw e;
    } finally {
      clearTimeout(tid);
      if (parentSignal) parentSignal.removeEventListener("abort", onParentAbort);
    }
  }

  function triggerSafeAutoReload(reasonMsg = "") {
    if (autoReloadScheduled) return false;
    const now = Date.now();
    let last = 0;
    try { last = parseInt(sessionStorage.getItem("af_last_reload") || "0", 10) || 0; } catch (_) {}
    if (now - last < 8000) {
      showToast(reasonMsg || "⚠️ انتهت الجلسة — اضغط تحديث الصفحة (Reload).", true);
      return false;
    }
    autoReloadScheduled = true;
    try { sessionStorage.setItem("af_last_reload", String(now)); } catch (_) {}
    showToast(reasonMsg || "🔄 أُعيد تشغيل المحرك — جاري تنشيط الصفحة تلقائياً...");
    setTimeout(() => { window.location.reload(); }, 450);
    return true;
  }

  function stopUploadTicker() {
    if (uploadTicker) { clearInterval(uploadTicker); uploadTicker = null; }
  }

  function startUploadTicker(getTextFn) {
    stopUploadTicker();
    const t0 = Date.now();
    const tick = () => {
      const sec = Math.floor((Date.now() - t0) / 1000);
      const txt = getTextFn(sec);
      if (txt) document.getElementById("progLive").textContent = txt;
    };
    tick();
    uploadTicker = setInterval(tick, 1000);
  }

  function fireCancelCleanup(url) {
    // إرسال أمر الإلغاء/التنظيف في الخلفية فوراً بدون تجميد الصفحة إطلاقاً
    try {
      const ctrl = new AbortController();
      const t = setTimeout(() => { try { ctrl.abort(); } catch (_) {} }, 3500);
      fetch(url, {
        method: "POST",
        headers: { "X-AF-Token": AF_TOKEN },
        keepalive: true,
        signal: ctrl.signal,
      }).finally(() => clearTimeout(t)).catch(() => {});
    } catch (_) {}
  }

  function abortPendingRetry() {
    if (activeRetryTimer) {
      clearTimeout(activeRetryTimer);
      activeRetryTimer = null;
    }
    if (activeRetryResolve) {
      const fn = activeRetryResolve;
      activeRetryResolve = null;
      fn();
    }
  }

  function abortableSleep(ms, epoch) {
    return new Promise(resolve => {
      if (uploadCancelled || epoch !== taskEpoch) { resolve(); return; }
      activeRetryResolve = resolve;
      activeRetryTimer = setTimeout(() => {
        activeRetryTimer = null;
        if (activeRetryResolve === resolve) activeRetryResolve = null;
        resolve();
      }, ms);
    });
  }

  function escHtml(s) {
    return String(s ?? "").replace(/[&<>"']/g, c => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[c]));
  }
  function fmtSize(bytes) {
    const b = Number(bytes) || 0;
    if (b < 1024) return b + " B";
    if (b < 1024 * 1024) return (b / 1024).toFixed(1) + " KB";
    if (b < 1024 * 1024 * 1024) return (b / (1024 * 1024)).toFixed(2) + " MB";
    return (b / (1024 * 1024 * 1024)).toFixed(2) + " GB";
  }
  function fmtSec(s) {
    const t = Math.max(0, Math.floor(s || 0));
    const h = Math.floor(t / 3600);
    const m = Math.floor((t % 3600) / 60);
    const sec = t % 60;
    const p = n => String(n).padStart(2, "0");
    return `${p(h)}:${p(m)}:${p(sec)}`;
  }

  function updateEstimates(bytes) {
    if (!bytes || bytes <= 0) {
      document.getElementById("est50").textContent = "تقليص للنصف";
      document.getElementById("est25").textContent = "تقليص للربع";
      document.getElementById("est10").textContent = "أقصى ضغط";
      return;
    }
    document.getElementById("est50").textContent = `≈ ${fmtSize(bytes * 0.5)}`;
    document.getElementById("est25").textContent = `≈ ${fmtSize(bytes * 0.25)}`;
    document.getElementById("est10").textContent = `≈ ${fmtSize(bytes * 0.1)}`;
  }

  function updateSpeedEstimate() {
    const spd = parseFloat(document.getElementById("speedRange").value) || 1.0;
    document.getElementById("speedRangeVal").textContent = `${spd.toFixed(2)}x`;
    const el = document.getElementById("speedDurEst");
    if (currentDurationSec > 0) {
      el.textContent = `المدة التقريبية بعد التعديل: ${fmtSec(currentDurationSec / spd)} (بدلاً من ${fmtSec(currentDurationSec)})`;
    } else {
      el.textContent = "";
    }
  }

  async function syncWithServer(reason = "init") {
    if (syncInFlight) return;
    syncInFlight = true;
    try {
      const hr = await apiFetchWithTimeout(`/api/health?t=${Date.now()}`, {}, 4000);
      const d = await hr.json();
      if (d.instance_id && AF_INSTANCE && d.instance_id !== AF_INSTANCE) {
        triggerSafeAutoReload("🔄 أُعيد تشغيل المحرك في Termux — جاري تنشيط الصفحة تلقائياً...");
        return;
      }
      document.getElementById("engineBadge").textContent =
        d.ffmpeg ? `✅ محرك Turbo v${d.version || "6.5"} جاهز` : "⚠️ FFmpeg غير مثبت";
      if (d.free_disk) document.getElementById("diskBadge").textContent = `💾 متاح: ${d.free_disk}`;
      if (d.export_dir) exportFolderLabel = d.export_dir;
      if (d.encoders && reason === "init") {
        const sel = document.getElementById("outFormat");
        Array.from(sel.options).forEach(opt => {
          if (d.encoders[opt.value] === false && !opt.disabled) {
            opt.disabled = true;
            opt.textContent += " (غير متاح)";
          }
        });
      }

      // استعادة أي مهمة شغالة على السيرفر تلقائياً حتى لو فُتحت صفحة جديدة أو أُغلقت السابقة!
      if (!activeUploadId && !activeXhr) {
        const jr = await apiFetchWithTimeout(`/api/jobs?t=${Date.now()}`, {}, 4500);
        if (jr.status === 403) {
          triggerSafeAutoReload("🔄 انتهت الجلسة السابقة — جاري تنشيط الصفحة...");
          return;
        }
        if (jr.ok) {
          const jd = await jr.json();
          const jobs = jd.jobs || [];
          const running = jobs.find(j => j.status === "queued" || j.status === "running");
          if (running) {
            if (activeJobId !== running.job_id) {
              startPolling(running.job_id);
              showToast("🔄 تم استئناف متابعة المهمة الجارية تلقائياً!");
            } else if (pollNowFn && (reason === "visible" || reason === "pageshow" || reason === "online")) {
              pollErrors = 0;
              pollNowFn();
            }
          } else if (reason === "conflict" && activeJobId === null) {
            showToast("المهمة السابقة انتهت للتو — يمكنك البدء الآن.");
          }
        }
      }
    } catch (_) {
      document.getElementById("engineBadge").textContent = "⚠️ تعذر الاتصال بالمحرك";
    } finally {
      syncInFlight = false;
    }
  }

  syncWithServer("init");
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      pollErrors = 0;
      syncWithServer("visible");
    }
  });
  window.addEventListener("pageshow", (ev) => {
    if (ev.persisted) {
      triggerSafeAutoReload("🔄 جاري تحديث الجلسة بعد الرجوع للصفحة...");
      return;
    }
    syncWithServer("pageshow");
  });
  window.addEventListener("online", () => syncWithServer("online"));

  function renderProbeInfo(info) {
    probeBadges.innerHTML = "";
    if (!info) return;
    currentDurationSec = info.duration || 0;
    const badges = [];
    if (info.duration_hms && info.duration > 0) badges.push(`⏱️ ${info.duration_hms}`);
    if (info.codec && info.codec !== "unknown") badges.push(`🎧 ${info.codec.toUpperCase()}`);
    if (info.bitrate_kbps > 0) badges.push(`📶 ${info.bitrate_kbps} kbps`);
    if (info.sample_rate > 0) badges.push(`〰️ ${(info.sample_rate / 1000).toFixed(1)} kHz`);
    if (info.channels > 0) badges.push(info.channels === 1 ? "Mono" : `Stereo (${info.channels}ch)`);
    if (info.has_video) badges.push("🎬 فيديو");
    if (info.chapters && info.chapters.length) badges.push(`📑 ${info.chapters.length} فصل`);
    probeBadges.innerHTML = badges.map(b => `<span class="pbadge">${escHtml(b)}</span>`).join("");

    const trackWrap = document.getElementById("audioTrackWrap");
    const trackSel = document.getElementById("audioTrackSelect");
    if (info.audio_streams && info.audio_streams.length > 1) {
      trackWrap.classList.remove("hidden");
      trackSel.innerHTML = info.audio_streams.map(s => {
        const desc = [`#${s.audio_index + 1}`, s.codec.toUpperCase(), s.language, s.title].filter(Boolean).join(" • ");
        return `<option value="${s.audio_index}">${escHtml(desc)}</option>`;
      }).join("");
    } else {
      trackWrap.classList.add("hidden");
      trackSel.innerHTML = `<option value="0">المسار الافتراضي (#1)</option>`;
    }
    updateSpeedEstimate();
  }

  function renderMergeQueue() {
    const items = sourceMode === "local" ? localMergeItems : selectedFiles;
    if (currentAction !== "merge" || !items.length) {
      mergeListWrap.classList.add("hidden");
      mergeListWrap.innerHTML = "";
      return;
    }
    mergeListWrap.classList.remove("hidden");
    const totalBytes = items.reduce((a, x) => a + (x.size || x.bytes || 0), 0);
    fileMeta.textContent = `🔗 قائمة الدمج: ${items.length} ملفات (${fmtSize(totalBytes)})`;
    mergeListWrap.innerHTML = items.map((x, i) => `
      <div class="merge-item">
        <span class="merge-item-name">${i + 1}. ${escHtml(x.name)} (${fmtSize(x.size || x.bytes || 0)})</span>
        <button type="button" class="mini-btn-inline" data-mv="up" data-idx="${i}" ${i === 0 ? "disabled" : ""}>▲</button>
        <button type="button" class="mini-btn-inline" data-mv="dn" data-idx="${i}" ${i === items.length - 1 ? "disabled" : ""}>▼</button>
        <button type="button" class="mini-btn-inline mini-btn-danger" data-mv="rm" data-idx="${i}">✕</button>
      </div>
    `).join("");
    mergeListWrap.querySelectorAll("button").forEach(btn => {
      btn.addEventListener("click", () => {
        const i = parseInt(btn.dataset.idx, 10);
        const arr = sourceMode === "local" ? localMergeItems : selectedFiles;
        const mv = btn.dataset.mv;
        if (mv === "rm") arr.splice(i, 1);
        else if (mv === "up" && i > 0) [arr[i - 1], arr[i]] = [arr[i], arr[i - 1]];
        else if (mv === "dn" && i < arr.length - 1) [arr[i], arr[i + 1]] = [arr[i + 1], arr[i]];
        renderMergeQueue();
      });
    });
  }

  function renderLocalOptions() {
    const q = (localSearch.value || "").trim().toLowerCase();
    filteredLocalFiles = q
      ? localFilesCache.filter(f => f.name.toLowerCase().includes(q) || f.folder.toLowerCase().includes(q))
      : localFilesCache;
    if (!filteredLocalFiles.length) {
      localSelect.innerHTML = `<option value="">لا توجد ملفات مطابقة في مجلدات الجهاز</option>`;
      return;
    }
    localSelect.innerHTML = `<option value="">-- اختر ملفاً (${filteredLocalFiles.length} ملف متاح) --</option>` +
      filteredLocalFiles.map((f, idx) =>
        `<option value="${idx}">${f.is_video ? "🎬" : "🎧"} [${escHtml(f.folder)}] ${escHtml(f.name)} (${escHtml(f.size)})</option>`
      ).join("");
  }

  async function loadLocalFiles(forceRefresh = false, silent = false) {
    if (localFetchInFlight && !forceRefresh) return;
    // إذا كان لدينا كاش حديث ولم يُطلب تحديث يدوي، اعرضه في 0ms!
    if (!forceRefresh && localFilesCache.length && (Date.now() - localLastLoadedAt) < 20000) {
      renderLocalOptions();
      return;
    }
    const refreshBtn = document.getElementById("refreshLocalBtn");
    const prevSelectedPath = (localSelect.value !== "" && filteredLocalFiles[localSelect.value])
      ? filteredLocalFiles[localSelect.value].path
      : "";
    localFetchInFlight = true;
    if (localFilesCache.length) {
      // لا تمسح القائمة المعروضة أبداً أثناء التحديث
      if (!silent) localScanMeta.textContent = "⏳ جاري تحديث القائمة في الخلفية...";
    } else if (!silent) {
      localSelect.innerHTML = `<option value="">جاري فحص ملفات الجهاز...</option>`;
      localScanMeta.textContent = "";
    }
    if (forceRefresh && refreshBtn) {
      refreshBtn.disabled = true;
      refreshBtn.textContent = "⏳ جاري التحديث...";
    }
    try {
      const url = forceRefresh ? `/api/local-files?refresh=1&t=${Date.now()}` : `/api/local-files?t=${Date.now()}`;
      const r = await apiFetch(url);
      if (r.status === 403) {
        if (!localFilesCache.length) localSelect.innerHTML = `<option value="">⚠️ أُعيد تشغيل السيرفر — جاري التحديث...</option>`;
        const ct = (r.headers.get("content-type") || "").toLowerCase();
        if (!silent && ct.includes("json")) triggerSafeAutoReload("🔄 أُعيد تشغيل السيرفر — جاري تنشيط الصفحة...");
        else if (!silent) showToast("أُعيد تشغيل السيرفر — اضغط تحديث الصفحة (Reload)", true);
        return;
      }
      if (!r.ok) throw new Error("HTTP " + r.status);
      const d = await r.json();
      localFilesCache = d.files || [];
      localLastLoadedAt = Date.now();
      renderLocalOptions();
      if (prevSelectedPath) {
        const restoredIdx = filteredLocalFiles.findIndex(x => x.path === prevSelectedPath);
        if (restoredIdx >= 0) localSelect.value = String(restoredIdx);
      }
      const ms = typeof d.scan_ms === "number" ? d.scan_ms : 0;
      const cnt = localFilesCache.length;
      const truncNote = d.truncated ? " (أول " + cnt + " — استخدم البحث)" : "";
      localScanMeta.textContent = cnt
        ? `⚡ تم رصد ${cnt} ملف${truncNote} • ${ms}ms${d.cached ? " (جاهز من الذاكرة)" : ""}`
        : `لا توجد ملفات وسائط في مجلدات الجهاز (${ms}ms)`;
      if (forceRefresh && !silent) showToast(`⚡ تم تحديث القائمة: ${cnt} ملف (${ms}ms)`);
      // إن كان السيرفر يحدّث الكاش القديم بالخلفية، اسحب النسخة الجديدة تلقائياً بعد 1.2 ثانية
      if (d.scanning && !forceRefresh) {
        setTimeout(() => { if (!localFetchInFlight) loadLocalFiles(false, true); }, 1200);
      }
    } catch (_) {
      if (!localFilesCache.length) {
        localSelect.innerHTML = `<option value="">تعذر قراءة مجلدات الجهاز</option>`;
        if (!silent) localScanMeta.textContent = "⚠️ تعذر قراءة مجلدات الجهاز — اضغط تحديث.";
      }
    } finally {
      localFetchInFlight = false;
      if (forceRefresh && refreshBtn) {
        refreshBtn.disabled = false;
        refreshBtn.textContent = "🔄 تحديث القائمة";
      }
    }
  }

  // تحميل استباقي لقائمة الصوتيات في الخلفية لحظة فتح الصفحة
  setTimeout(() => { loadLocalFiles(false, true); }, 80);

  localSearch.addEventListener("input", renderLocalOptions);
  document.getElementById("refreshLocalBtn").addEventListener("click", () => loadLocalFiles(true, false));

  document.getElementById("addLocalMergeBtn").addEventListener("click", () => {
    const idx = localSelect.value;
    if (idx === "" || !filteredLocalFiles[idx]) {
      showToast("اختر ملفاً من القائمة أولاً لإضافته للدمج.", true);
      return;
    }
    localMergeItems.push(Object.assign({}, filteredLocalFiles[idx]));
    renderMergeQueue();
    showToast("تمت إضافة الملف إلى قائمة الدمج.");
  });

  function setSourceMode(mode) {
    sourceMode = mode;
    document.getElementById("srcUploadBtn").classList.toggle("active", mode === "upload");
    document.getElementById("srcLocalBtn").classList.toggle("active", mode === "local");
    document.getElementById("uploadPickerWrap").classList.toggle("hidden", mode !== "upload");
    document.getElementById("localPickerWrap").classList.toggle("hidden", mode !== "local");
    if (mode === "local") {
      if (localFilesCache.length) renderLocalOptions();
      loadLocalFiles(false, localFilesCache.length > 0);
    } else {
      largeFileBanner.classList.add("hidden");
    }
    updateVisibility();
    renderMergeQueue();
  }
  document.getElementById("srcUploadBtn").addEventListener("click", () => setSourceMode("upload"));
  document.getElementById("srcLocalBtn").addEventListener("click", () => setSourceMode("local"));

  localSelect.addEventListener("change", async () => {
    if (probeAbortCtrl) { try { probeAbortCtrl.abort(); } catch (_) {} probeAbortCtrl = null; }
    const myProbe = ++probeEpoch;
    const idx = localSelect.value;
    if (idx === "" || !filteredLocalFiles[idx]) {
      if (currentAction !== "merge") {
        fileMeta.textContent = "";
        probeBadges.innerHTML = "";
        currentDurationSec = 0;
        updateEstimates(0);
        updateSpeedEstimate();
        document.getElementById("audioTrackWrap").classList.add("hidden");
      }
      return;
    }
    const f = filteredLocalFiles[idx];
    if (currentAction !== "merge") {
      fileMeta.textContent = `⚡ ملف مباشر (بدون رفع): ${f.name} — الحجم: ${f.size}`;
      updateEstimates(f.bytes);
      releaseAudioPreview();
      player.classList.add("hidden");
      const ctrl = new AbortController();
      probeAbortCtrl = ctrl;
      try {
        const r = await apiFetch("/api/probe", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ local_path: f.path }),
          signal: ctrl.signal,
        });
        if (myProbe !== probeEpoch) return;
        const d = await r.json();
        if (myProbe === probeEpoch && d.ok && d.info) renderProbeInfo(d.info);
      } catch (_) {}
      finally {
        if (probeAbortCtrl === ctrl) probeAbortCtrl = null;
      }
    }
  });

  document.getElementById("cleanupBtn").addEventListener("click", async () => {
    try {
      const r = await apiFetch("/api/cleanup", { method: "POST" });
      const d = await r.json();
      if (d.free_disk) document.getElementById("diskBadge").textContent = `💾 متاح: ${d.free_disk}`;
      showToast(`✅ تم تنظيف ${d.removed} ملفات مؤقتة وتحرير المساحة.`);
      loadHistory();
    } catch (_) {
      showToast("تعذر تنظيف المؤقت.", true);
    }
  });

  function releaseAudioPreview() {
    try {
      player.pause();
      player.removeAttribute("src");
      player.load();
    } catch (_) {}
    if (playerUrl) {
      try { URL.revokeObjectURL(playerUrl); } catch (_) {}
      playerUrl = null;
    }
  }

  async function checkLargeFileLocalMatch(f) {
    const myMatch = ++largeMatchEpoch;
    largeFileBanner.classList.add("hidden");
    largeFileBanner.innerHTML = "";
    if (!f || f.size < 25 * 1024 * 1024) return;
    largeFileBanner.classList.remove("hidden");
    largeFileBanner.innerHTML =
      `💡 <b>الملف كبير (${escHtml(fmtSize(f.size))})!</b> جاري البحث عنه مباشرة على الجهاز لتجنب الرفع...`;
    try {
      if (!localFilesCache.length) {
        const r = await apiFetch("/api/local-files");
        if (myMatch !== largeMatchEpoch) return;
        if (r.ok) {
          const d = await r.json();
          localFilesCache = d.files || [];
          localLastLoadedAt = Date.now();
        }
      }
      if (myMatch !== largeMatchEpoch) return;
      const match = localFilesCache.find(x => x.name === f.name && x.bytes === f.size)
        || localFilesCache.find(x => x.bytes === f.size && x.name.toLowerCase().endsWith(f.name.slice(-4).toLowerCase()));
      if (match) {
        largeFileBanner.innerHTML =
          `⚡ <b>الملف موجود مباشرة على جهازك!</b> (${escHtml(match.folder)}/${escHtml(match.name)})<br>` +
          `استخدمه فوراً في 0 ثانية بدل نقل ${escHtml(fmtSize(f.size))}.` +
          `<button type="button" class="mini-btn" id="useMatchedLocalBtn" style="margin-top:8px;background:#0f766e;color:#fff;border-color:#14b8a6;">⚡ تحوّل للاستخدام المباشر فوراً (بدون رفع!)</button>`;
        document.getElementById("useMatchedLocalBtn").addEventListener("click", async () => {
          localSearch.value = match.name;
          sourceMode = "local";
          document.getElementById("srcLocalBtn").classList.add("active");
          document.getElementById("srcUploadBtn").classList.remove("active");
          document.getElementById("localPickerWrap").classList.remove("hidden");
          document.getElementById("uploadPickerWrap").classList.add("hidden");
          largeFileBanner.classList.add("hidden");
          renderLocalOptions();
          const idx = filteredLocalFiles.findIndex(x => x.path === match.path);
          if (idx >= 0) {
            localSelect.value = String(idx);
            localSelect.dispatchEvent(new Event("change"));
          } else {
            await loadLocalFiles(true, false);
            const idx2 = filteredLocalFiles.findIndex(x => x.path === match.path);
            if (idx2 >= 0) {
              localSelect.value = String(idx2);
              localSelect.dispatchEvent(new Event("change"));
            }
          }
          updateVisibility();
        });
      } else {
        largeFileBanner.innerHTML =
          `💡 <b>الملف كبير (${escHtml(fmtSize(f.size))}).</b> الأسرع اختياره من تبويب <b>⚡ مباشر من الجهاز</b> (0 ثانية نقل!). إن لم يكن موجوداً هناك، سيُرفع تلقائياً بشرائح ذكية 4MB مع إعادة محاولة.`;
      }
    } catch (_) {
      if (myMatch !== largeMatchEpoch) return;
      largeFileBanner.innerHTML =
        `💡 <b>الملف كبير (${escHtml(fmtSize(f.size))}).</b> يُفضّل استخدام تبويب <b>⚡ مباشر من الجهاز</b>.`;
    }
  }

  function handlePickedFiles(fileList) {
    const arr = Array.from(fileList || []);
    if (!arr.length) return;
    if (currentAction === "merge") {
      selectedFiles = selectedFiles.concat(arr);
      releaseAudioPreview();
      player.classList.add("hidden");
      renderMergeQueue();
    } else {
      selectedFiles = [arr[0]];
      const f = arr[0];
      fileMeta.textContent = `الملف: ${f.name} — الحجم: ${fmtSize(f.size)}`;
      probeBadges.innerHTML = "";
      mergeListWrap.classList.add("hidden");
      updateEstimates(f.size);
      releaseAudioPreview();
      if (f.size <= 60 * 1024 * 1024) {
        playerUrl = URL.createObjectURL(f);
        player.src = playerUrl;
        player.onloadedmetadata = () => {
          if (isFinite(player.duration) && player.duration > 0) {
            currentDurationSec = player.duration;
            probeBadges.innerHTML = `<span class="pbadge">⏱️ ${fmtSec(player.duration)}</span>`;
            updateSpeedEstimate();
          }
        };
        player.classList.remove("hidden");
      } else {
        player.classList.add("hidden");
      }
      checkLargeFileLocalMatch(f);
    }
  }

  fileInput.addEventListener("change", () => {
    handlePickedFiles(fileInput.files);
    fileInput.value = "";
  });

  ["dragenter", "dragover"].forEach(ev => {
    dropzone.addEventListener(ev, e => { e.preventDefault(); dropzone.classList.add("drag"); });
  });
  ["dragleave", "drop"].forEach(ev => {
    dropzone.addEventListener(ev, e => { e.preventDefault(); dropzone.classList.remove("drag"); });
  });
  dropzone.addEventListener("drop", e => handlePickedFiles(e.dataTransfer.files));

  document.getElementById("grabStart").addEventListener("click", () => {
    document.getElementById("startTime").value = fmtSec(player.currentTime || 0);
  });
  document.getElementById("grabEnd").addEventListener("click", () => {
    document.getElementById("endTime").value = fmtSec(player.currentTime || 0);
  });

  document.getElementById("ringtonePresetBtn").addEventListener("click", () => {
    document.getElementById("trimMode").value = "keep_range";
    document.getElementById("fastCopyWrap").classList.remove("hidden");
    const stSec = Math.floor(player.currentTime || 0);
    document.getElementById("startTime").value = fmtSec(stSec);
    document.getElementById("endTime").value = fmtSec(stSec + 30);
    document.getElementById("trimFade").value = "1.5";
    document.getElementById("trimFadeVal").textContent = "1.5 ث";
    document.getElementById("fastCopyCheck").checked = false;
    document.getElementById("outFormat").value = "m4a";
    document.getElementById("bitrate").value = "128k";
    updateVisibility();
    showToast("🔔 تم ضبط إعدادات نغمة الرنين (30ث + Fade + M4A).");
  });

  document.getElementById("splitBy").addEventListener("change", e => {
    const v = e.target.value;
    document.getElementById("splitMinsWrap").classList.toggle("hidden", v !== "minutes");
    document.getElementById("splitPartsWrap").classList.toggle("hidden", v !== "parts");
    document.getElementById("splitSizeWrap").classList.toggle("hidden", v !== "size_mb");
    document.getElementById("splitChaptersWrap").classList.toggle("hidden", v !== "chapters");
  });

  document.getElementById("trimMode").addEventListener("change", e => {
    document.getElementById("fastCopyWrap").classList.toggle("hidden", e.target.value === "remove_range");
  });
  document.getElementById("cleanPreset").addEventListener("change", updateVisibility);
  document.getElementById("mp3Mode").addEventListener("change", e => {
    document.getElementById("vbrQWrap").classList.toggle("hidden", e.target.value !== "vbr");
  });

  const bindRange = (id, outId, fmt) => {
    const el = document.getElementById(id);
    const out = document.getElementById(outId);
    if (el && out) el.addEventListener("input", () => { out.textContent = fmt(el.value); });
  };
  bindRange("trimFade", "trimFadeVal", v => `${v} ث`);
  bindRange("splitOverlap", "overlapVal", v => `${v} ث`);
  bindRange("silenceDb", "silDbVal", v => `${v} dB`);
  bindRange("volumeDb", "volDbVal", v => { const n = parseInt(v, 10); return (n > 0 ? `+${n}` : `${n}`) + " dB"; });
  bindRange("denoiseNr", "nrVal", v => `${v}`);
  bindRange("pitchSemi", "pitchVal", v => { const n = parseInt(v, 10); return n > 0 ? `+${n}` : `${n}`; });
  bindRange("bassDb", "bassVal", v => { const n = parseInt(v, 10); return (n > 0 ? `+${n}` : `${n}`) + " dB"; });
  bindRange("trebleDb", "trebleVal", v => { const n = parseInt(v, 10); return (n > 0 ? `+${n}` : `${n}`) + " dB"; });
  bindRange("fadeInSec", "fadeInVal", v => `${v} ث`);
  bindRange("fadeOutSec", "fadeOutVal", v => `${v} ث`);
  bindRange("mergeGap", "mergeGapVal", v => `${v} ث`);
  bindRange("mergeCrossfade", "mergeCfVal", v => `${v} ث`);

  document.getElementById("speedRange").addEventListener("input", () => {
    document.querySelectorAll("#speedChips button").forEach(b => b.classList.remove("active"));
    updateSpeedEstimate();
  });
  document.querySelectorAll("#speedChips button").forEach(b => {
    b.addEventListener("click", () => {
      document.getElementById("speedRange").value = b.dataset.spd;
      document.querySelectorAll("#speedChips button").forEach(x => x.classList.remove("active"));
      b.classList.add("active");
      updateSpeedEstimate();
    });
  });

  document.getElementById("outFormat").addEventListener("change", updateVisibility);

  function updateVisibility() {
    ["compress", "convert", "extract", "trim", "split", "silence", "speed", "effects", "merge", "info"].forEach(k => {
      const el = document.getElementById("sec_" + k);
      if (el) el.classList.toggle("hidden", currentAction !== k);
    });
    const isMerge = currentAction === "merge";
    const isInfo = currentAction === "info";
    fileInput.multiple = isMerge;
    document.getElementById("addLocalMergeBtn").classList.toggle("hidden", !(isMerge && sourceMode === "local"));
    document.getElementById("codecSection").classList.toggle("hidden", isInfo);
    document.getElementById("infoQuickBtn").classList.toggle("active", isInfo);
    document.getElementById("dropTitle").textContent = isMerge
      ? "اضغط أو اسحب ملفات لإضافتها لقائمة الدمج"
      : currentAction === "extract"
        ? "اضغط لاختيار ملف فيديو لاستخراج صوته"
        : "اضغط أو اسحب أي ملف صوتي أو فيديو هنا";

    const fmt = document.getElementById("outFormat").value;
    const isLossless = (fmt === "wav" || fmt === "flac");
    const hideBitrate = isLossless || (currentAction === "compress" && compressMode !== "manual");
    document.getElementById("bitrateWrap").classList.toggle("hidden", hideBitrate);
    document.getElementById("targetMbWrap").classList.toggle("hidden", !(currentAction === "compress" && compressMode === "target_mb"));

    // إظهار خيارات الكودك الخاصة بالصيغة المختارة فقط (صفر فراغات في الشبكة!)
    document.getElementById("mp3OptsWrap").classList.toggle("hidden", fmt !== "mp3");
    document.getElementById("opusOptsWrap").classList.toggle("hidden", fmt !== "opus");
    document.getElementById("wavOptsWrap").classList.toggle("hidden", fmt !== "wav");
    document.getElementById("flacOptsWrap").classList.toggle("hidden", fmt !== "flac");
    document.getElementById("loudnormTargetWrap").classList.toggle("hidden", document.getElementById("cleanPreset").value !== "loudnorm_broadcast");

    if (currentAction === "clean" && document.getElementById("cleanPreset").value === "none") {
      document.getElementById("cleanPreset").value = "tajwid_safe";
    }
    const hintMap = {
      preset_lecture: "يضغط تلقائياً بجودة كلام واضحة وحجم صغير جداً (Mono).",
      preset_quran: "يحافظ على دفء التلاوة والتجويد بجودة متوازنة.",
      preset_whatsapp: "يحسب معدل البت تلقائياً ليصبح الملف ≈ 15MB مناسباً للواتساب.",
      preset_telegram: "يحسب معدل البت تلقائياً ليصبح الملف ≈ 48MB مناسباً للتيليجرام.",
    };
    let cHint = hintMap[compressMode] || "";
    if (currentAction === "compress" && isLossless) {
      cHint = "⚠️ صيغة WAV/FLAC بدون فقدان جودة ولا تتأثر بنسبة الضغط؛ اختر MP3 أو OPUS أو M4A للتصغير.";
    }
    if (!cHint) {
      cHint = "🛡️ حماية سلامة الكلام مفعّلة تلقائياً (فحص 7 نقاط + حماية Stereo من إلغاء الطور + جودة جاهزة لتفريغ Gemini).";
    }
    document.getElementById("compressHint").textContent = cHint;
    renderMergeQueue();
  }

  function selectTab(action) {
    currentAction = action;
    if (action !== "info") lastToolAction = action;
    document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.action === action));
    updateVisibility();
  }

  document.querySelectorAll(".tab").forEach(tab => {
    tab.addEventListener("click", () => selectTab(tab.dataset.action));
  });

  function hasSelectedInputForCurrentMode() {
    if (sourceMode === "local") {
      const idx = localSelect.value;
      return idx !== "" && !!filteredLocalFiles[idx];
    }
    return selectedFiles.length > 0;
  }

  document.getElementById("infoQuickBtn").addEventListener("click", () => {
    if (!hasSelectedInputForCurrentMode()) {
      showToast("اختر ملفاً صوتياً أو فيديو أولاً للفحص.", true);
      return;
    }
    selectTab("info");
    startJob();
  });

  document.querySelectorAll(".ratio-btn, .preset-chip").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".ratio-btn, .preset-chip").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      compressMode = btn.dataset.mode;
      updateVisibility();
    });
  });

  document.getElementById("resetSettingsBtn").addEventListener("click", () => {
    document.getElementById("outFormat").value = "mp3";
    document.getElementById("bitrate").value = "48k";
    document.getElementById("cleanPreset").value = "none";
    document.getElementById("volumeDb").value = "0";
    document.getElementById("volDbVal").textContent = "0 dB";
    document.getElementById("channelMode").value = "auto";
    document.getElementById("sampleRate").value = "0";
    document.getElementById("mp3Mode").value = "cbr";
    document.getElementById("mp3VbrQ").value = "5";
    document.getElementById("opusApp").value = "voip";
    document.getElementById("wavDepth").value = "s16le";
    document.getElementById("flacLevel").value = "5";
    document.getElementById("loudnormTarget").value = "-16";
    document.getElementById("vbrQWrap").classList.add("hidden");
    document.getElementById("denoiseNr").value = "0";
    document.getElementById("nrVal").textContent = "0";
    document.getElementById("highpassHz").value = "0";
    document.getElementById("lowpassHz").value = "0";
    document.getElementById("threadsSel").value = "0";
    document.getElementById("normToggle").checked = false;
    document.getElementById("noiseGateCheck").checked = false;
    document.getElementById("deesserCheck").checked = false;
    document.getElementById("autoLimiterCheck").checked = true;
    document.getElementById("fastModeCheck").checked = true;
    document.getElementById("stripMetaCheck").checked = false;
    document.getElementById("metaTitle").value = "";
    document.getElementById("metaArtist").value = "";
    document.getElementById("metaAlbum").value = "";
    document.getElementById("metaYear").value = "";
    document.getElementById("customName").value = "";
    updateVisibility();
    showToast("↺ تم إعادة ضبط الإعدادات للوضع الافتراضي.");
  });

  function startNewTask() {
    if (activeJobId || activeUploadId || activeXhr || isBusyStarting) {
      showToast("توجد عملية جارية حالياً — اضغط إلغاء العملية أولاً.", true);
      return;
    }
    probeEpoch++;
    largeMatchEpoch++;
    if (probeAbortCtrl) { try { probeAbortCtrl.abort(); } catch (_) {} probeAbortCtrl = null; }
    resetRunningUi("");
    selectedFiles = [];
    localMergeItems = [];
    currentDurationSec = 0;
    fileInput.value = "";
    localSearch.value = "";
    localSelect.value = "";
    if (localFilesCache.length) renderLocalOptions();
    fileMeta.textContent = "";
    probeBadges.innerHTML = "";
    largeFileBanner.classList.add("hidden");
    largeFileBanner.innerHTML = "";
    mergeListWrap.classList.add("hidden");
    mergeListWrap.innerHTML = "";
    releaseAudioPreview();
    player.classList.add("hidden");
    histPlayer.pause();
    histPlayer.classList.add("hidden");
    document.getElementById("audioTrackWrap").classList.add("hidden");
    document.getElementById("startTime").value = "00:00:00";
    document.getElementById("endTime").value = "";
    document.getElementById("trimMode").value = "keep_range";
    document.getElementById("fastCopyWrap").classList.remove("hidden");
    document.getElementById("trimFade").value = "0";
    document.getElementById("trimFadeVal").textContent = "0 ث";
    document.getElementById("splitOverlap").value = "0";
    document.getElementById("overlapVal").textContent = "0 ث";
    document.getElementById("customName").value = "";
    document.getElementById("chaptersText").value = "";
    statusBox.className = "status";
    statusBox.innerHTML = "";
    updateEstimates(0);
    updateSpeedEstimate();
    if (currentAction === "info") selectTab(lastToolAction || "compress");
    else updateVisibility();
    window.scrollTo({ top: 0, behavior: "smooth" });
    showToast("🆕 جاهز لمهمة جديدة!");
  }
  document.getElementById("topNewTaskBtn").addEventListener("click", startNewTask);

  updateVisibility();

  function resetRunningUi(errMsg, isCancelMsg = false) {
    if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
    pollInFlight = false;
    pollNowFn = null;
    stopUploadTicker();
    abortPendingRetry();
    if (activeAbortCtrl) {
      try { activeAbortCtrl.abort(); } catch (_) {}
      activeAbortCtrl = null;
    }
    if (activeXhr) {
      const x = activeXhr;
      activeXhr = null;
      try { x.abort(); } catch (_) {}
    }
    activeJobId = null;
    activeUploadId = null;
    activeUploadIsMerge = false;
    isBusyStarting = false;
    pollErrors = 0;
    localStorage.removeItem("af_active_job");
    document.getElementById("runBtn").disabled = false;
    document.getElementById("cancelBtn").disabled = false;
    document.getElementById("progWrap").style.display = "none";
    document.getElementById("progLive").textContent = "";
    document.getElementById("progPct").textContent = "0%";
    document.getElementById("barFill").style.width = "0%";
    if (errMsg) {
      statusBox.className = "status err";
      statusBox.innerHTML =
        `<div>${escHtml(errMsg)}</div>` +
        `<div class="action-btns"><button type="button" class="new-task-btn" id="errNewTaskBtn">🆕 مهمة جديدة</button></div>`;
      const nb = document.getElementById("errNewTaskBtn");
      if (nb) nb.addEventListener("click", startNewTask);
      if (isCancelMsg) showToast("🛑 تم الإلغاء — الصفحة جاهزة الآن!");
    }
  }

  document.getElementById("cancelBtn").addEventListener("click", () => {
    // إلغاء فوري في 0ms: لا ننتظر السيرفر أبداً لتنشيط الصفحة!
    const uid = activeUploadId;
    const isMergeUp = activeUploadIsMerge;
    const jid = activeJobId;
    uploadCancelled = true;
    taskEpoch++; // يُبطل أي استجابة قديمة معلقة فوراً

    if (uid) {
      fireCancelCleanup(isMergeUp ? `/api/jobs/${uid}/abort` : `/api/jobs/${uid}/upload-abort`);
    }
    if (jid) {
      fireCancelCleanup(`/api/jobs/${jid}/cancel`);
    }
    const msg = uid
      ? "🛑 تم إلغاء الرفع فوراً — الصفحة جاهزة الآن."
      : jid
        ? "🛑 تم إيقاف العملية فوراً — الصفحة جاهزة لمهمة جديدة."
        : "🛑 تم الإلغاء — الصفحة جاهزة الآن.";
    resetRunningUi(msg, true);
    if (jid) setTimeout(loadHistory, 350);
  });

  function uploadBlobOnce(url, blob, headers, timeoutMs, onProgress, epoch) {
    return new Promise((resolve, reject) => {
      if (uploadCancelled || (epoch !== undefined && epoch !== taskEpoch)) {
        reject(new Error("ABORTED"));
        return;
      }
      const xhr = new XMLHttpRequest();
      activeXhr = xhr;
      let settled = false;
      const done = (fn, arg) => {
        if (settled) return;
        settled = true;
        if (activeXhr === xhr) activeXhr = null;
        fn(arg);
      };
      xhr.timeout = timeoutMs;
      xhr.open("POST", url, true);
      xhr.setRequestHeader("X-AF-Token", AF_TOKEN);
      Object.entries(headers || {}).forEach(([k, v]) => xhr.setRequestHeader(k, v));
      if (onProgress) {
        xhr.upload.onprogress = e => {
          if (uploadCancelled || (epoch !== undefined && epoch !== taskEpoch)) return;
          onProgress(e);
        };
      }
      xhr.onload = () => {
        if (uploadCancelled || (epoch !== undefined && epoch !== taskEpoch)) {
          done(reject, new Error("ABORTED"));
          return;
        }
        try {
          const data = JSON.parse(xhr.responseText || "{}");
          if (xhr.status >= 200 && xhr.status < 300 && data.ok) done(resolve, data);
          else {
            const err = new Error(data.error || `HTTP ${xhr.status}`);
            err.noRetry = (xhr.status >= 400 && xhr.status < 500 && xhr.status !== 408 && xhr.status !== 429);
            done(reject, err);
          }
        } catch (_) {
          done(reject, new Error("استجابة غير صالحة من السيرفر."));
        }
      };
      xhr.onerror = () => done(reject, new Error("انقطع الاتصال بالسيرفر المحلي."));
      xhr.ontimeout = () => done(reject, new Error("TIMEOUT"));
      xhr.onabort = () => done(reject, new Error("ABORTED"));
      xhr.send(blob);
    });
  }

  function uploadFileWithProgress(url, file, headers, labelPrefix, epoch) {
    return uploadBlobOnce(url, file, headers, 0, e => {
      if (e.lengthComputable) {
        const pct = Math.round((e.loaded / e.total) * 100);
        document.getElementById("progMsg").textContent = `${labelPrefix}...`;
        document.getElementById("progPct").textContent = `${pct}%`;
        document.getElementById("barFill").style.width = `${pct}%`;
        document.getElementById("progLive").textContent = `تم نقل ${fmtSize(e.loaded)} من ${fmtSize(e.total)}`;
      }
    }, epoch);
  }

  async function uploadFileChunked(file, cfg, labelPrefix, epoch, signal) {
    const SLICE_SIZE = 4 * 1024 * 1024;
    let sawProgress = false;
    startUploadTicker(sec => sawProgress ? "" : `⏳ جاري تهيئة النقل (${sec}ث)...`);
    const initRes = await apiFetchWithTimeout(
      "/api/jobs/upload-init",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ orig_name: file.name, total_size: file.size, cfg }),
      },
      15000,
      signal
    );
    if (initRes.status === 403) {
      triggerSafeAutoReload("🔄 أُعيد تشغيل المحرك — جاري تنشيط الصفحة...");
      throw new Error("ABORTED");
    }
    const initData = await initRes.json().catch(() => ({}));
    if (epoch !== taskEpoch || uploadCancelled) {
      if (initData && initData.job_id) fireCancelCleanup(`/api/jobs/${initData.job_id}/upload-abort`);
      throw new Error("ABORTED");
    }
    if (initRes.status === 409) {
      syncWithServer("conflict");
      throw new Error(initData.error || "توجد عملية قيد التنفيذ حالياً — تم الانتقال لمتابعتها.");
    }
    if (!initRes.ok || !initData.ok) throw new Error(initData.error || "فشل تهيئة الرفع المجزّأ.");
    const jobId = initData.job_id;
    activeUploadId = jobId;
    activeUploadIsMerge = false;
    const total = file.size;
    const startTs = performance.now();
    let confirmed = 0;

    try {
      while (confirmed < total) {
        if (uploadCancelled || epoch !== taskEpoch) throw new Error("ABORTED");
        const end = Math.min(total, confirmed + SLICE_SIZE);
        const slice = file.slice(confirmed, end);
        let chunkOk = false;
        let lastErr = null;
        for (let attempt = 1; attempt <= 4; attempt++) {
          if (uploadCancelled || epoch !== taskEpoch) throw new Error("ABORTED");
          let chunkProgressed = false;
          if (!sawProgress) {
            document.getElementById("progMsg").textContent = `${labelPrefix} (شريحة 4MB)...`;
            document.getElementById("progPct").textContent = `${Math.max(1, Math.floor((confirmed / total) * 100))}%`;
            document.getElementById("barFill").style.width = `${Math.max(2, Math.floor((confirmed / total) * 100))}%`;
          }
          startUploadTicker(sec => chunkProgressed ? "" : `⏳ جاري قراءة ونقل الشريحة (${fmtSize(confirmed)} / ${fmtSize(total)}) • ${sec}ث${attempt > 1 ? ` • محاولة ${attempt}/4` : ""}`);
          try {
            await uploadBlobOnce(
              `/api/jobs/${jobId}/chunk`,
              slice,
              { "X-Offset": String(confirmed), "Content-Type": "application/octet-stream" },
              35000,
              e => {
                if (e.lengthComputable && e.loaded > 0) {
                  sawProgress = true;
                  chunkProgressed = true;
                  const cur = Math.min(total, confirmed + Math.min(e.loaded, end - confirmed));
                  const pct = Math.min(99, Math.max(1, Math.floor((cur / total) * 100)));
                  const dt = Math.max(0.25, (performance.now() - startTs) / 1000);
                  const speedBps = cur / dt;
                  const eta = speedBps > 1000 ? (total - cur) / speedBps : 0;
                  document.getElementById("progMsg").textContent = `${labelPrefix} (شريحة 4MB)...`;
                  document.getElementById("progPct").textContent = `${pct}%`;
                  document.getElementById("barFill").style.width = `${pct}%`;
                  const retryTxt = attempt > 1 ? ` • محاولة ${attempt}/4` : "";
                  const etaTxt = eta > 0 ? ` • المتبقي ≈ ${fmtSec(eta)}` : "";
                  document.getElementById("progLive").textContent =
                    `تم نقل ${fmtSize(cur)} من ${fmtSize(total)} • ${(speedBps / (1024 * 1024)).toFixed(1)} MB/s${etaTxt}${retryTxt}`;
                }
              },
              epoch
            );
            chunkOk = true;
            break;
          } catch (err) {
            lastErr = err;
            if (err.message === "ABORTED" || err.noRetry || uploadCancelled || epoch !== taskEpoch) throw new Error("ABORTED");
            document.getElementById("progMsg").textContent = `⏳ إعادة إرسال الشريحة (${attempt}/4)...`;
            await abortableSleep(400 * attempt, epoch);
          }
        }
        if (uploadCancelled || epoch !== taskEpoch) throw new Error("ABORTED");
        if (!chunkOk) throw (lastErr || new Error("توقف الرفع بعد 4 محاولات."));
        confirmed = end;
        sawProgress = true;
        const pct = Math.max(1, Math.round((confirmed / total) * 100));
        const dt = Math.max(0.25, (performance.now() - startTs) / 1000);
        const speedBps = confirmed / dt;
        const eta = speedBps > 1000 ? (total - confirmed) / speedBps : 0;
        document.getElementById("progPct").textContent = `${pct}%`;
        document.getElementById("barFill").style.width = `${pct}%`;
        document.getElementById("progLive").textContent =
          `تم نقل ${fmtSize(confirmed)} من ${fmtSize(total)} • ${(speedBps / (1024 * 1024)).toFixed(1)} MB/s${eta > 0 ? ` • المتبقي ≈ ${fmtSec(eta)}` : ""}`;
      }

      if (uploadCancelled || epoch !== taskEpoch) throw new Error("ABORTED");
      stopUploadTicker();
      document.getElementById("progMsg").textContent = "⏳ اكتمل النقل — جاري بدء المعالجة...";
      const finRes = await apiFetchWithTimeout(`/api/jobs/${jobId}/upload-finish`, { method: "POST" }, 20000, signal);
      if (finRes.status === 403) {
        triggerSafeAutoReload("🔄 أُعيد تشغيل المحرك — جاري تنشيط الصفحة...");
        throw new Error("ABORTED");
      }
      const finData = await finRes.json().catch(() => ({}));
      if (epoch !== taskEpoch || uploadCancelled) {
        fireCancelCleanup(`/api/jobs/${jobId}/cancel`);
        throw new Error("ABORTED");
      }
      if (!finRes.ok || !finData.ok) throw new Error(finData.error || "فشل بدء المهمة بعد الرفع.");
      if (activeUploadId === jobId) activeUploadId = null;
      return finData;
    } catch (e) {
      stopUploadTicker();
      if (activeUploadId === jobId) {
        activeUploadId = null;
        activeUploadIsMerge = false;
        fireCancelCleanup(`/api/jobs/${jobId}/upload-abort`);
      } else if (e && (e.name === "AbortError" || e.message === "ABORTED")) {
        fireCancelCleanup(`/api/jobs/${jobId}/upload-abort`);
      }
      throw e;
    }
  }

  async function saveToDevice(jobId, btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = "⏳ جاري الحفظ في مجلد الجهاز...";
    try {
      const r = await apiFetch(`/api/jobs/${jobId}/save-local`, { method: "POST" });
      if (r.status === 403) {
        triggerSafeAutoReload("🔄 أُعيد تشغيل المحرك — جاري تنشيط الصفحة...");
        return;
      }
      const d = await r.json();
      if (!r.ok || !d.ok) throw new Error(d.error || "تعذر الحفظ المباشر.");
      localLastLoadedAt = 0;
      btnEl.textContent = `✅ تم الحفظ في: ${d.saved_path}`;
      showToast("✅ تم حفظ الملف بنجاح على الجهاز!");
    } catch (e) {
      btnEl.disabled = false;
      btnEl.textContent = "❌ " + e.message;
      showToast(e.message, true);
    }
  }

  function renderJobResult(d) {
    statusBox.className = "status ok";
    const safeName = escHtml(d.filename);
    const warningsHtml = (d.warnings && d.warnings.length)
      ? `<div class="warn-box">⚠️ ${d.warnings.map(escHtml).join("<br>⚠️ ")}</div>`
      : "";

    if (d.report) {
      const rep = d.report;
      const estRows = Object.entries(rep.size_estimates || {}).map(
        ([k, v]) => `<tr><td>${escHtml(k)}</td><td>${escHtml(v)}</td></tr>`
      ).join("");
      const chBtn = (rep.chapters && rep.chapters.length)
        ? `<button type="button" class="mini-btn" id="copyChaptersBtn">📑 نسخ الفصول المدمجة (${rep.chapters.length}) إلى أداة التقسيم</button>`
        : "";
      const silBtn = (rep.suggested_silence_db !== undefined && rep.suggested_silence_db !== null)
        ? `<button type="button" class="mini-btn" id="applySilBtn">🔇 تطبيق الحساسية المقترحة لحذف الصمت (${escHtml(rep.suggested_silence_db)} dB)</button>`
        : "";
      statusBox.innerHTML =
        `📊 <b>تقرير التحليل الكامل (${d.elapsed_sec}ث)</b>` +
        `<div class="report-grid">` +
        `<div class="rbox"><b>المدة</b>${escHtml(rep.duration_hms)}</div>` +
        `<div class="rbox"><b>الحجم</b>${escHtml(rep.size_human)}</div>` +
        `<div class="rbox"><b>الكودك / الحاوية</b>${escHtml(rep.codec)} / ${escHtml(rep.format)}</div>` +
        `<div class="rbox"><b>معدل البت / التردد</b>${escHtml(rep.bitrate_kbps)} kbps • ${escHtml(rep.sample_rate)} Hz</div>` +
        `<div class="rbox"><b>متوسط الصوت / القمة</b>${rep.mean_volume_db ?? "N/A"} dB / ${rep.max_volume_db ?? "N/A"} dB</div>` +
        `<div class="rbox"><b>فترات الصمت</b>${escHtml(rep.silence_count)} فترة • ${escHtml(rep.silence_total_hms)} (${escHtml(rep.silence_pct)}%)</div>` +
        `</div>` +
        (estRows ? `<table class="est-table"><tr><th>الجودة</th><th>الحجم المتوقع</th></tr>${estRows}</table>` : "") +
        silBtn + chBtn + warningsHtml +
        `<div class="action-btns">` +
        `<a class="dl-btn" id="resultDlLink" href="${escHtml(d.download_url)}" download="${safeName}">⬇️ تحميل التقرير النصي (${safeName})</a>` +
        `<button type="button" class="save-btn" id="saveLocalNowBtn">📁 حفظ التقرير في ${escHtml(exportFolderLabel)}</button>` +
        `<button type="button" class="new-task-btn" id="resultNewTaskBtn">🆕 مهمة جديدة</button>` +
        `</div>`;
      const sBtn = document.getElementById("applySilBtn");
      if (sBtn) sBtn.addEventListener("click", () => {
        document.getElementById("silenceDb").value = String(rep.suggested_silence_db);
        document.getElementById("silDbVal").textContent = `${rep.suggested_silence_db} dB`;
        selectTab("silence");
        showToast(`✅ تم ضبط حساسية الصمت على ${rep.suggested_silence_db} dB`);
      });
      const cBtn = document.getElementById("copyChaptersBtn");
      if (cBtn) cBtn.addEventListener("click", () => {
        document.getElementById("chaptersText").value = rep.chapters.map(c => `${c.start_hms} ${c.title}`).join("\n");
        document.getElementById("splitBy").value = "chapters";
        document.getElementById("splitBy").dispatchEvent(new Event("change"));
        selectTab("split");
        showToast(`📑 تم نسخ ${rep.chapters.length} فصل إلى أداة التقسيم!`);
      });
    } else {
      let diffText = "";
      if (d.saved_pct > 0) diffText = ` (توفير <b>${d.saved_pct}%</b> من الحجم!)`;
      else if (d.saved_pct < 0) diffText = ` (زيادة <b>${Math.abs(d.saved_pct)}%</b> في الحجم)`;
      const previewHtml = d.is_audio_playable
        ? `<audio controls src="${escHtml(d.stream_url)}"></audio>`
        : "";
      statusBox.innerHTML =
        `✅ <b>تمت المعالجة بنجاح في ${d.elapsed_sec} ثانية!</b><br>` +
        `الحجم قبل: ${escHtml(d.orig_size)} ← بعد: <b>${escHtml(d.new_size)}</b>${diffText}` +
        warningsHtml + previewHtml +
        `<div class="action-btns">` +
        `<a class="dl-btn" id="resultDlLink" href="${escHtml(d.download_url)}" download="${safeName}">⬇️ تحميل عبر المتصفح (${safeName})</a>` +
        `<button type="button" class="save-btn" id="saveLocalNowBtn">📁 حفظ فوري في ${escHtml(exportFolderLabel)}</button>` +
        `<button type="button" class="new-task-btn" id="resultNewTaskBtn">🆕 مهمة جديدة</button>` +
        `</div>`;
    }
    const dlEl = document.getElementById("resultDlLink");
    if (dlEl) dlEl.addEventListener("click", () => showToast("⬇️ بدأ تحميل الملف — راجع إشعارات المتصفح."));
    const saveBtn = document.getElementById("saveLocalNowBtn");
    if (saveBtn) saveBtn.addEventListener("click", () => saveToDevice(d.job_id, saveBtn));
    const newBtn = document.getElementById("resultNewTaskBtn");
    if (newBtn) newBtn.addEventListener("click", startNewTask);
    loadHistory();
  }

  async function loadHistory() {
    try {
      const r = await apiFetch("/api/jobs");
      if (r.status === 403) {
        triggerSafeAutoReload("🔄 انتهت الجلسة السابقة — جاري تنشيط الصفحة...");
        return;
      }
      if (!r.ok) return;
      const d = await r.json();
      const list = (d.jobs || []).filter(j => j.status === "done");
      const card = document.getElementById("historyCard");
      const el = document.getElementById("historyList");
      if (!list.length) {
        histPlayer.pause();
        histPlayer.classList.add("hidden");
        card.classList.add("hidden");
        el.innerHTML = "";
        return;
      }
      card.classList.remove("hidden");
      el.innerHTML = list.slice(0, 10).map(j => `
        <div class="hist-item">
          <div class="hist-top">
            <div class="hist-meta">
              <div class="hist-name">${escHtml(j.filename)}</div>
              <div class="hist-sub">${escHtml(j.action)} • ${escHtml(j.new_size)} • ${j.elapsed_sec}ث</div>
            </div>
            <div class="hist-actions">
              ${j.is_audio_playable ? `<button type="button" class="mini-btn-inline" data-hplay="${escHtml(j.stream_url)}" title="تشغيل">▶️</button>` : ""}
              <button type="button" class="mini-btn-inline" data-hsave="${escHtml(j.job_id)}" title="حفظ على الجهاز">📁</button>
              <a class="mini-btn-inline mini-btn-ok" href="${escHtml(j.download_url)}" download="${escHtml(j.filename)}" title="تحميل">⬇️</a>
              <button type="button" class="mini-btn-inline mini-btn-danger" data-hdel="${escHtml(j.job_id)}" title="حذف">🗑️</button>
            </div>
          </div>
        </div>
      `).join("");
      el.querySelectorAll("[data-hplay]").forEach(btn => {
        btn.addEventListener("click", () => {
          histPlayer.src = btn.dataset.hplay;
          histPlayer.classList.remove("hidden");
          histPlayer.play().catch(() => {});
        });
      });
      el.querySelectorAll("[data-hsave]").forEach(btn => {
        btn.addEventListener("click", () => saveToDevice(btn.dataset.hsave, btn));
      });
      el.querySelectorAll("[data-hdel]").forEach(btn => {
        btn.addEventListener("click", async () => {
          try {
            const dr = await apiFetch(`/api/jobs/${btn.dataset.hdel}/delete`, { method: "POST" });
            const dd = await dr.json();
            if (!dr.ok || !dd.ok) throw new Error(dd.error || "تعذر الحذف.");
            if (dd.free_disk) document.getElementById("diskBadge").textContent = `💾 متاح: ${dd.free_disk}`;
            showToast("🗑️ تم حذف الملف المؤقت من السجل.");
            loadHistory();
          } catch (e) {
            showToast(e.message, true);
          }
        });
      });
    } catch (_) {}
  }
  document.getElementById("refreshHistBtn").addEventListener("click", loadHistory);
  document.getElementById("clearHistBtn").addEventListener("click", async () => {
    try {
      const r = await apiFetch("/api/cleanup", { method: "POST" });
      const d = await r.json();
      if (d.free_disk) document.getElementById("diskBadge").textContent = `💾 متاح: ${d.free_disk}`;
      showToast(`🧹 تم مسح السجل وتنظيف ${d.removed} عناصر.`);
      loadHistory();
    } catch (_) {
      showToast("تعذر مسح السجل.", true);
    }
  });
  loadHistory();

  function startPolling(jobId) {
    if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
    stopUploadTicker();
    const myEpoch = ++taskEpoch;
    activeJobId = jobId;
    activeUploadId = null;
    activeUploadIsMerge = false;
    isBusyStarting = false;
    uploadCancelled = false;
    pollErrors = 0;
    pollInFlight = false;
    localStorage.setItem("af_active_job", jobId);
    document.getElementById("runBtn").disabled = true;
    document.getElementById("cancelBtn").disabled = false;
    document.getElementById("progWrap").style.display = "block";
    if (document.getElementById("progPct").textContent === "0%") {
      document.getElementById("progPct").textContent = "1%";
      document.getElementById("barFill").style.width = "2%";
    }

    const scheduleNext = (delayMs) => {
      if (myEpoch !== taskEpoch || activeJobId !== jobId) return;
      pollTimer = setTimeout(pollOnce, delayMs);
    };

    const pollOnce = async () => {
      if (myEpoch !== taskEpoch || activeJobId !== jobId || pollInFlight) return;
      pollInFlight = true;
      const ctrl = new AbortController();
      const timeoutId = setTimeout(() => { try { ctrl.abort(); } catch (_) {} }, 4500);
      try {
        const r = await apiFetch(`/api/jobs/${jobId}?t=${Date.now()}`, { signal: ctrl.signal });
        if (myEpoch !== taskEpoch || activeJobId !== jobId) return;
        if (r.status === 404) { resetRunningUi(""); return; }
        if (r.status === 403) {
          triggerSafeAutoReload("🔄 أُعيد تشغيل المحرك — جاري تنشيط الصفحة تلقائياً...");
          resetRunningUi("⚠️ انتهت الجلسة — جاري إعادة تحميل الصفحة...");
          return;
        }
        const d = await r.json();
        if (myEpoch !== taskEpoch || activeJobId !== jobId) return;
        pollErrors = 0;
        document.getElementById("progMsg").textContent = d.message || "جاري المعالجة...";
        document.getElementById("progPct").textContent = `${d.progress}%`;
        document.getElementById("barFill").style.width = `${d.progress}%`;
        const parts = [];
        if (d.processed_time && d.processed_time !== "00:00:00") parts.push(`الوقت المعالج: ${d.processed_time}`);
        if (d.speed_text) parts.push(`السرعة: ${d.speed_text}`);
        if (d.eta_sec !== null && d.eta_sec !== undefined && d.eta_sec > 0) parts.push(`المتبقي ≈ ${fmtSec(d.eta_sec)}`);
        if (d.elapsed_sec > 0) parts.push(`منذ: ${d.elapsed_sec}ث`);
        document.getElementById("progLive").textContent = parts.join("  •  ");

        if (d.status === "done") {
          resetRunningUi("");
          renderJobResult(d);
          return;
        }
        if (d.status === "error" || d.status === "cancelled") {
          resetRunningUi((d.status === "cancelled" ? "🛑 " : "❌ ") + (d.error || d.message), d.status === "cancelled");
          return;
        }
        scheduleNext(500);
      } catch (_) {
        if (myEpoch !== taskEpoch || activeJobId !== jobId) return;
        pollErrors++;
        if (pollErrors >= 8) {
          resetRunningUi("❌ انقطع الاتصال بسيرفر Termux. تأكد أنه ما زال يعمل في الخلفية.");
          return;
        }
        scheduleNext(800);
      } finally {
        clearTimeout(timeoutId);
        pollInFlight = false;
      }
    };

    pollNowFn = () => {
      if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
      pollOnce();
    };
    pollOnce();
  }

  const savedJob = localStorage.getItem("af_active_job");
  if (savedJob) startPolling(savedJob);

  function collectCfg() {
    return {
      action: currentAction,
      custom_name: document.getElementById("customName").value,
      compress_mode: compressMode,
      target_mb: document.getElementById("targetMb").value,
      format: document.getElementById("outFormat").value,
      bitrate: document.getElementById("bitrate").value,
      channel_mode: document.getElementById("channelMode").value,
      sample_rate: document.getElementById("sampleRate").value,
      mp3_mode: document.getElementById("mp3Mode").value,
      mp3_vbr_q: document.getElementById("mp3VbrQ").value,
      opus_app: document.getElementById("opusApp").value,
      wav_depth: document.getElementById("wavDepth").value,
      flac_level: document.getElementById("flacLevel").value,
      threads: document.getElementById("threadsSel").value,
      fast_mode: document.getElementById("fastModeCheck").checked,
      clean_preset: document.getElementById("cleanPreset").value,
      loudnorm_target: document.getElementById("loudnormTarget").value,
      denoise_nr: document.getElementById("denoiseNr").value,
      highpass_hz: document.getElementById("highpassHz").value,
      lowpass_hz: document.getElementById("lowpassHz").value,
      norm_toggle: document.getElementById("normToggle").checked,
      noise_gate: document.getElementById("noiseGateCheck").checked,
      deesser_warm: document.getElementById("deesserCheck").checked,
      auto_limiter: document.getElementById("autoLimiterCheck").checked,
      volume_db: document.getElementById("volumeDb").value,
      audio_track: document.getElementById("audioTrackSelect").value,
      fast_extract: document.getElementById("fastExtractCheck").checked,
      trim_mode: document.getElementById("trimMode").value,
      start: document.getElementById("startTime").value,
      end: document.getElementById("endTime").value,
      trim_fade: document.getElementById("trimFade").value,
      fast_copy: document.getElementById("fastCopyCheck").checked,
      split_by: document.getElementById("splitBy").value,
      chunk_minutes: document.getElementById("chunkMins").value,
      num_parts: document.getElementById("numParts").value,
      part_mb: document.getElementById("partMb").value,
      chapters_text: document.getElementById("chaptersText").value,
      split_overlap: document.getElementById("splitOverlap").value,
      fast_split: document.getElementById("fastSplitCheck").checked,
      min_silence: document.getElementById("minSilence").value,
      stop_silence: document.getElementById("stopSilence").value,
      silence_db: document.getElementById("silenceDb").value,
      silence_detect: document.getElementById("silenceDetect").value,
      remove_start_silence: document.getElementById("removeStartSil").checked,
      auto_silence_threshold: document.getElementById("autoSilenceThresh").checked,
      analyze_silence: document.getElementById("analyzeSilenceCheck").checked,
      speed: document.getElementById("speedRange").value,
      pitch_semitones: document.getElementById("pitchSemi").value,
      echo_mode: document.getElementById("echoMode").value,
      bass_db: document.getElementById("bassDb").value,
      treble_db: document.getElementById("trebleDb").value,
      fade_in: document.getElementById("fadeInSec").value,
      fade_out: document.getElementById("fadeOutSec").value,
      pan_mode: document.getElementById("panMode").value,
      merge_gap: document.getElementById("mergeGap").value,
      merge_crossfade: document.getElementById("mergeCrossfade").value,
      fast_merge: document.getElementById("fastMergeCheck").checked,
      strip_metadata: document.getElementById("stripMetaCheck").checked,
      meta_title: document.getElementById("metaTitle").value,
      meta_artist: document.getElementById("metaArtist").value,
      meta_album: document.getElementById("metaAlbum").value,
      meta_year: document.getElementById("metaYear").value,
    };
  }

  async function startJob() {
    if (isBusyStarting || activeJobId || activeUploadId || activeXhr) {
      showToast("توجد عملية جارية حالياً — اضغط إلغاء العملية أولاً.", true);
      return;
    }
    const progWrap = document.getElementById("progWrap");
    const runBtn = document.getElementById("runBtn");
    statusBox.className = "status";
    statusBox.innerHTML = "";
    const cfg = collectCfg();

    if (sourceMode === "local") {
      if (currentAction === "merge") {
        if (localMergeItems.length < 2) {
          resetRunningUi("أضف ملفين على الأقل لقائمة الدمج باستخدام زر ➕.");
          return;
        }
        const myEpoch = ++taskEpoch;
        uploadCancelled = false;
        isBusyStarting = true;
        activeAbortCtrl = new AbortController();
        runBtn.disabled = true;
        document.getElementById("cancelBtn").disabled = false;
        progWrap.style.display = "block";
        document.getElementById("progMsg").textContent = "⚡ جاري بدء الدمج المباشر من الجهاز...";
        document.getElementById("progPct").textContent = "1%";
        document.getElementById("barFill").style.width = "2%";
        startUploadTicker(sec => `⏳ جاري تجهيز المحرك... (${sec}ث)`);
        try {
          const res = await apiFetchWithTimeout(
            "/api/jobs/local-merge",
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ local_paths: localMergeItems.map(x => x.path), cfg }),
            },
            15000,
            activeAbortCtrl.signal
          );
          if (res.status === 403) {
            triggerSafeAutoReload("🔄 أُعيد تشغيل المحرك — جاري تنشيط الصفحة...");
            return;
          }
          const data = await res.json().catch(() => ({}));
          if (myEpoch !== taskEpoch || uploadCancelled) {
            if (data && data.job_id) fireCancelCleanup(`/api/jobs/${data.job_id}/cancel`);
            return;
          }
          if (res.status === 409) {
            resetRunningUi(data.error || "توجد عملية قيد التنفيذ حالياً.");
            syncWithServer("conflict");
            return;
          }
          if (!res.ok || !data.ok) throw new Error(data.error || "تعذر بدء الدمج.");
          startPolling(data.job_id);
        } catch (e) {
          if (myEpoch !== taskEpoch || uploadCancelled || e.name === "AbortError") return;
          resetRunningUi("❌ " + e.message);
        }
        return;
      }
      const idx = localSelect.value;
      if (idx === "" || !filteredLocalFiles[idx]) {
        resetRunningUi("اختر ملفاً من القائمة المحلية أولاً.");
        return;
      }
      const myEpoch = ++taskEpoch;
      uploadCancelled = false;
      isBusyStarting = true;
      activeAbortCtrl = new AbortController();
      runBtn.disabled = true;
      document.getElementById("cancelBtn").disabled = false;
      progWrap.style.display = "block";
      document.getElementById("progMsg").textContent = "⚡ جاري بدء المعالجة المباشرة...";
      document.getElementById("progPct").textContent = "1%";
      document.getElementById("barFill").style.width = "2%";
      startUploadTicker(sec => `⏳ جاري تجهيز المحرك... (${sec}ث)`);
      try {
        const res = await apiFetchWithTimeout(
          "/api/jobs/local",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ local_path: filteredLocalFiles[idx].path, cfg }),
          },
          15000,
          activeAbortCtrl.signal
        );
        if (res.status === 403) {
          triggerSafeAutoReload("🔄 أُعيد تشغيل المحرك — جاري تنشيط الصفحة...");
          return;
        }
        const data = await res.json().catch(() => ({}));
        if (myEpoch !== taskEpoch || uploadCancelled) {
          if (data && data.job_id) fireCancelCleanup(`/api/jobs/${data.job_id}/cancel`);
          return;
        }
        if (res.status === 409) {
          resetRunningUi(data.error || "توجد عملية قيد التنفيذ حالياً.");
          syncWithServer("conflict");
          return;
        }
        if (!res.ok || !data.ok) throw new Error(data.error || "تعذر بدء المعالجة المباشرة.");
        startPolling(data.job_id);
      } catch (e) {
        if (myEpoch !== taskEpoch || uploadCancelled || e.name === "AbortError") return;
        resetRunningUi("❌ " + e.message);
      }
      return;
    }

    if (!selectedFiles.length) {
      resetRunningUi("اختر ملفاً صوتياً أو فيديو أولاً.");
      return;
    }
    if (currentAction === "merge" && selectedFiles.length < 2) {
      resetRunningUi("للدمج يرجى اختيار ملفين صوتيين على الأقل.");
      return;
    }

    const myEpoch = ++taskEpoch;
    uploadCancelled = false;
    isBusyStarting = true;
    activeAbortCtrl = new AbortController();
    const signal = activeAbortCtrl.signal;
    runBtn.disabled = true;
    document.getElementById("cancelBtn").disabled = false;
    progWrap.style.display = "block";
    document.getElementById("progMsg").textContent = "جاري تجهيز الملف...";
    document.getElementById("progPct").textContent = "1%";
    document.getElementById("barFill").style.width = "2%";

    let mergeJobId = null;
    try {
      let jobId = null;
      if (currentAction === "merge") {
        startUploadTicker(sec => `⏳ جاري تهيئة الدمج... (${sec}ث)`);
        const initRes = await apiFetchWithTimeout(
          "/api/jobs/init",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ orig_name: selectedFiles[0].name, cfg }),
          },
          15000,
          signal
        );
        if (initRes.status === 403) {
          triggerSafeAutoReload("🔄 أُعيد تشغيل المحرك — جاري تنشيط الصفحة...");
          return;
        }
        const initData = await initRes.json().catch(() => ({}));
        if (myEpoch !== taskEpoch || uploadCancelled) {
          if (initData && initData.job_id) fireCancelCleanup(`/api/jobs/${initData.job_id}/abort`);
          return;
        }
        if (initRes.status === 409) {
          resetRunningUi(initData.error || "توجد عملية قيد التنفيذ حالياً.");
          syncWithServer("conflict");
          return;
        }
        if (!initData.ok) throw new Error(initData.error || "فشل تهيئة الدمج.");
        jobId = initData.job_id;
        mergeJobId = jobId;
        activeUploadId = jobId;
        activeUploadIsMerge = true;
        stopUploadTicker();
        for (let i = 0; i < selectedFiles.length; i++) {
          if (myEpoch !== taskEpoch || uploadCancelled) throw new Error("ABORTED");
          await uploadFileWithProgress(
            `/api/jobs/${jobId}/upload`,
            selectedFiles[i],
            { "X-Filename": encodeURIComponent(selectedFiles[i].name) },
            `جاري نقل الملف ${i + 1} من ${selectedFiles.length}`,
            myEpoch
          );
        }
        if (myEpoch !== taskEpoch || uploadCancelled) throw new Error("ABORTED");
        const st = await apiFetchWithTimeout(`/api/jobs/${jobId}/start`, { method: "POST" }, 20000, signal);
        const stData = await st.json().catch(() => ({}));
        if (myEpoch !== taskEpoch || uploadCancelled) {
          fireCancelCleanup(`/api/jobs/${jobId}/cancel`);
          return;
        }
        if (!stData.ok) throw new Error(stData.error || "فشل بدء الدمج.");
        if (activeUploadId === jobId) { activeUploadId = null; activeUploadIsMerge = false; }
      } else {
        releaseAudioPreview();
        const data = await uploadFileChunked(selectedFiles[0], cfg, "جاري نقل الملف للمحرك", myEpoch, signal);
        if (myEpoch !== taskEpoch || uploadCancelled) {
          if (data && data.job_id) fireCancelCleanup(`/api/jobs/${data.job_id}/cancel`);
          return;
        }
        jobId = data.job_id;
      }
      if (myEpoch === taskEpoch && !uploadCancelled) startPolling(jobId);
    } catch (e) {
      stopUploadTicker();
      if (mergeJobId && (myEpoch !== taskEpoch || uploadCancelled || (e && (e.name === "AbortError" || e.message === "ABORTED")))) {
        fireCancelCleanup(`/api/jobs/${mergeJobId}/abort`);
      } else if (mergeJobId && activeUploadId === mergeJobId) {
        activeUploadId = null;
        activeUploadIsMerge = false;
        fireCancelCleanup(`/api/jobs/${mergeJobId}/abort`);
      }
      if (myEpoch !== taskEpoch || uploadCancelled || (e && (e.message === "ABORTED" || e.name === "AbortError"))) return;
      resetRunningUi("❌ " + (e.message || "تعذر الاتصال بالسيرفر المحلي."));
    }
  }

  document.getElementById("runBtn").addEventListener("click", startJob);
</script>
</body>
</html>
"""


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64


def guess_audio_mime(name: str) -> str:
    ext = Path(name).suffix.lower()
    if ext in EXTRA_MIME_TYPES:
        return EXTRA_MIME_TYPES[ext]
    mt, _ = mimetypes.guess_type(name)
    return mt or "application/octet-stream"


class AudioFactoryProHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    rbufsize = 1024 * 1024  # 1 MB قراءة أسرع بكثير للملفات الضخمة

    def setup(self) -> None:
        super().setup()
        try:
            import socket
            self.connection.settimeout(60.0)
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 * 1024 * 1024)
        except Exception:
            pass

    def log_message(self, format: str, *args) -> None:
        if not self.path.startswith("/api/jobs/"):
            print(f"[AudioFactoryPro] {self.command} {self.path}")

    def _add_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")

    def _is_same_origin(self) -> bool:
        sec_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_site == "cross-site":
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            parsed = urllib.parse.urlparse(origin)
            allowed_hosts = {BOUND_HOST, "127.0.0.1", "localhost", "::1"}
            if parsed.hostname not in allowed_hosts:
                return False
            if parsed.port is not None and parsed.port != BOUND_PORT:
                return False
        return True

    def _check_csrf(self, require_token: bool = True) -> bool:
        if not self._is_same_origin():
            self._send_json({"ok": False, "error": "طلب غير مصرح به (Origin مرفوض)."}, status=403)
            return False
        if require_token:
            tok = (self.headers.get("X-AF-Token") or "").strip()
            if not tok or not hmac.compare_digest(tok, INSTANCE_TOKEN):
                self._send_json({"ok": False, "error": "رمز الجلسة غير صالح — أعد تحميل الصفحة."}, status=403)
                return False
        return True

    def _read_json_body(self) -> dict[str, Any] | None:
        raw_len = (self.headers.get("Content-Length") or "0").strip()
        try:
            length = int(raw_len)
        except ValueError:
            self._send_json({"ok": False, "error": "Content-Length غير صالح."}, status=400)
            return None
        if length < 0 or length > MAX_JSON_BODY_BYTES:
            self._send_json({"ok": False, "error": "حجم الطلب يتجاوز الحد المسموح."}, status=413)
            return None
        raw = self.rfile.read(length).decode("utf-8", errors="replace") if length > 0 else "{}"
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                self._send_json({"ok": False, "error": "تنسيق JSON غير صالح."}, status=400)
                return None
            return data
        except json.JSONDecodeError:
            self._send_json({"ok": False, "error": "طلب JSON غير صالح."}, status=400)
            return None

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self._add_security_headers()
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _serve_file_with_range(self, fpath: Path, as_attachment: bool, head_only: bool = False) -> None:
        file_size = fpath.stat().st_size
        content_type = "application/octet-stream" if as_attachment else guess_audio_mime(fpath.name)
        range_hdr = self.headers.get("Range")

        if file_size == 0:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", "0")
            self._add_security_headers()
            self.send_header("Connection", "close")
            self.end_headers()
            return

        start = 0
        end = file_size - 1
        status = HTTPStatus.OK

        if range_hdr and not as_attachment:
            m = re.match(r"^bytes=(\d*)-(\d*)$", range_hdr.strip())
            if m:
                s_str, e_str = m.group(1), m.group(2)
                if s_str and e_str:
                    start = int(s_str)
                    end = min(file_size - 1, int(e_str))
                elif s_str:
                    start = int(s_str)
                    end = file_size - 1
                elif e_str:
                    # HTTP Suffix-byte-range: آخر N بايت
                    suffix_len = int(e_str)
                    if suffix_len <= 0:
                        start = file_size
                    else:
                        start = max(0, file_size - suffix_len)
                        end = file_size - 1
                if start > end or start >= file_size:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{file_size}")
                    self._add_security_headers()
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                status = HTTPStatus.PARTIAL_CONTENT

        length = (end - start) + 1
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self._add_security_headers()
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        if as_attachment:
            encoded = urllib.parse.quote(fpath.name)
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{encoded}")
        self.send_header("Connection", "close")
        self.end_headers()

        if head_only:
            return
        try:
            with open(fpath, "rb") as fh:
                fh.seek(start)
                rem = length
                while rem > 0:
                    chunk = fh.read(min(STREAM_CHUNK_SIZE, rem))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    rem -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _stream_body_to_file(self, dst: Path, abort_event: threading.Event | None = None) -> tuple[int, str]:
        if self.headers.get("Expect", "").lower() == "100-continue":
            self.send_response_only(100, "Continue")
            self.end_headers()

        te = self.headers.get("Transfer-Encoding", "").lower()
        written = 0
        next_disk_check = 8 * 1024 * 1024
        try:
            if "chunked" in te:
                completed = False
                with open(dst, "wb") as out_f:
                    while True:
                        if abort_event is not None and abort_event.is_set():
                            break
                        size_line = self.rfile.readline(128)
                        if not size_line:
                            break
                        size_tok = size_line.strip().split(b";", 1)[0]
                        if not size_tok:
                            continue
                        chunk_len = int(size_tok, 16)
                        if chunk_len < 0:
                            break
                        if chunk_len == 0:
                            self.rfile.readline(128)
                            completed = True
                            break
                        rem = chunk_len
                        while rem > 0:
                            if abort_event is not None and abort_event.is_set():
                                break
                            buf = self.rfile.read(min(STREAM_CHUNK_SIZE, rem))
                            if not buf:
                                break
                            out_f.write(buf)
                            written += len(buf)
                            rem -= len(buf)
                            if written >= next_disk_check:
                                ok_d, _ = check_disk_space(32 * 1024 * 1024)
                                if not ok_d:
                                    dst.unlink(missing_ok=True)
                                    return 0, "المساحة الحرة غير كافية أثناء الرفع."
                                next_disk_check = written + 8 * 1024 * 1024
                        if rem != 0:
                            break
                        self.rfile.readline(128)
                if abort_event is not None and abort_event.is_set():
                    dst.unlink(missing_ok=True)
                    return 0, "تم إلغاء الرفع فوراً."
                if not completed:
                    dst.unlink(missing_ok=True)
                    return 0, "انقطع الرفع قبل اكتمال الملف."
                return written, ""

            try:
                length = int((self.headers.get("Content-Length") or "0").strip())
            except ValueError:
                return 0, "Content-Length غير صالح."
            if length <= 0:
                return 0, "الملف فارغ."
            ok_d, free = check_disk_space(length + 32 * 1024 * 1024)
            if not ok_d:
                return 0, f"المساحة الحرة غير كافية ({format_size(free)} متبقية)."
            with open(dst, "wb", buffering=1024 * 1024) as out_f:
                while written < length:
                    if abort_event is not None and abort_event.is_set():
                        break
                    chunk = self.rfile.read(min(STREAM_CHUNK_SIZE, length - written))
                    if not chunk:
                        break
                    out_f.write(chunk)
                    written += len(chunk)
            if abort_event is not None and abort_event.is_set():
                dst.unlink(missing_ok=True)
                return 0, "تم إلغاء الرفع فوراً."
            if written < length:
                dst.unlink(missing_ok=True)
                return 0, "انقطع الرفع قبل اكتمال الملف."
            return written, ""
        except (BrokenPipeError, ConnectionResetError, TimeoutError, ValueError, OSError):
            dst.unlink(missing_ok=True)
            return 0, "فشل استقبال الملف."

    def _stream_chunk_to_file(
        self,
        dst: Path,
        offset: int,
        total_size: int,
        abort_event: threading.Event | None = None,
    ) -> tuple[int, str]:
        """يكتب شريحة محددة عند موضع offset بالضبط (آمن لإعادة المحاولة بدون تكرار البيانات)."""
        if abort_event is not None and abort_event.is_set():
            return 0, "تم إلغاء الرفع فوراً."
        try:
            length = int((self.headers.get("Content-Length") or "0").strip())
        except ValueError:
            return 0, "Content-Length غير صالح."
        if length <= 0 or length > MAX_UPLOAD_CHUNK_BYTES:
            return 0, "حجم الشريحة غير صالح."
        if offset < 0 or offset + length > total_size:
            return 0, "موضع الشريحة خارج حدود الملف."
        ok_d, free = check_disk_space(length + 32 * 1024 * 1024)
        if not ok_d:
            return 0, f"المساحة الحرة غير كافية ({format_size(free)} متبقية)."
        written = 0
        try:
            mode = "r+b" if dst.exists() else "w+b"
            with open(dst, mode, buffering=1024 * 1024) as out_f:
                out_f.seek(offset)
                while written < length:
                    if abort_event is not None and abort_event.is_set():
                        return 0, "تم إلغاء الرفع فوراً."
                    buf = self.rfile.read(min(STREAM_CHUNK_SIZE, length - written))
                    if not buf:
                        break
                    out_f.write(buf)
                    written += len(buf)
            if abort_event is not None and abort_event.is_set():
                return 0, "تم إلغاء الرفع فوراً."
            if written < length:
                return 0, "انقطعت الشريحة قبل اكتمالها."
            return written, ""
        except (BrokenPipeError, ConnectionResetError, TimeoutError, ValueError, OSError) as exc:
            return 0, f"تعذر حفظ الشريحة: {exc}"

    def _resolve_download_path(self, clean_path: str) -> Path | None:
        parts = clean_path.split("/", 3)
        if len(parts) != 4:
            return None
        job_id = parts[2]
        if not is_valid_job_id(job_id):
            return None
        fname = urllib.parse.unquote(parts[3])
        if not fname or "/" in fname or "\\" in fname or "\x00" in fname:
            return None
        job_dir = (WORK_ROOT / job_id).resolve()
        if not is_path_within(job_dir, WORK_ROOT):
            return None
        fpath = (job_dir / fname).resolve()
        if not is_path_within(fpath, job_dir) or not fpath.is_file():
            return None
        # منع تحميل ملفات الإدخال الخام أو ملفات مساعدة
        if fpath.name.startswith("input_") or fpath.name == "concat_list.txt":
            return None
        return fpath

    def do_HEAD(self) -> None:
        clean_path = self.path.split("?", 1)[0]
        if clean_path.startswith("/download/") or clean_path.startswith("/stream/"):
            fpath = self._resolve_download_path(clean_path)
            if fpath:
                self._serve_file_with_range(fpath, as_attachment=clean_path.startswith("/download/"), head_only=True)
                return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_GET(self) -> None:
        clean_path = self.path.split("?", 1)[0]

        if clean_path in ("/", "/index.html"):
            body = (
                HTML_PAGE
                .replace("__AF_TOKEN__", INSTANCE_TOKEN)
                .replace("__AF_INSTANCE__", INSTANCE_ID)
                .encode("utf-8")
            )
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                "media-src 'self' blob: data:; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'",
            )
            self._add_security_headers()
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        if clean_path == "/api/health":
            free = get_free_disk_bytes()
            self._send_json({
                "ok": True,
                "app": "audio_factory_pro",
                "version": APP_VERSION,
                "instance_id": INSTANCE_ID,
                "ffmpeg": shutil.which("ffmpeg") is not None,
                "ffprobe": shutil.which("ffprobe") is not None,
                "encoders": detect_available_encoders(),
                "free_disk_bytes": free,
                "free_disk": format_size(free) if free > 0 else "",
                "export_dir": str(resolve_export_dir()),
                "busy": has_active_job(),
            })
            return

        if clean_path == "/api/local-files":
            if not self._check_csrf(require_token=True):
                return
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            force_ref = qs.get("refresh", ["0"])[0] in ("1", "true", "yes")
            payload = get_local_media_files_payload(force_refresh=force_ref)
            payload["ok"] = True
            self._send_json(payload)
            return

        if clean_path == "/api/jobs":
            if not self._check_csrf(require_token=True):
                return
            with JOBS_LOCK:
                items = sorted(JOBS.values(), key=lambda j: j.created_at, reverse=True)[:MAX_HISTORY_ITEMS]
            self._send_json({"ok": True, "jobs": [j.to_dict() for j in items]})
            return

        if clean_path.startswith("/api/jobs/"):
            if not self._check_csrf(require_token=True):
                return
            job_id = clean_path.split("/", 3)[3].strip("/")
            if not is_valid_job_id(job_id):
                self._send_json({"ok": False, "error": "معرّف المهمة غير صالح."}, status=400)
                return
            with JOBS_LOCK:
                job = JOBS.get(job_id)
            if not job:
                self._send_json({"ok": False, "error": "المهمة غير موجودة."}, status=404)
                return
            self._send_json(job.to_dict())
            return

        if clean_path.startswith("/download/") or clean_path.startswith("/stream/"):
            is_download = clean_path.startswith("/download/")
            fpath = self._resolve_download_path(clean_path)
            if fpath:
                self._serve_file_with_range(fpath, as_attachment=is_download)
                return
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        clean_path = self.path.split("?", 1)[0]

        if clean_path == "/api/shutdown":
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                self._send_json({"ok": False}, status=403)
                return
            if not self._check_csrf(require_token=True):
                return
            self._send_json({"ok": True, "shutting_down": True})
            def _stop() -> None:
                time.sleep(0.1)
                with JOBS_LOCK:
                    for st in JOBS.values():
                        kill_process_tree(st.proc)
                if SERVER_INSTANCE is not None:
                    SERVER_INSTANCE.shutdown()
            threading.Thread(target=_stop, daemon=True).start()
            return

        if not self._check_csrf(require_token=True):
            return

        if clean_path == "/api/cleanup":
            n = cleanup_old_jobs(force_all=True)
            free = get_free_disk_bytes()
            self._send_json({"ok": True, "removed": n, "free_disk": format_size(free) if free > 0 else ""})
            return

        if clean_path == "/api/probe":
            body = self._read_json_body()
            if body is None:
                return
            local_p = validate_local_path(str(body.get("local_path") or ""))
            if not local_p:
                self._send_json({"ok": False, "error": "الملف غير موجود أو خارج مجلدات الوسائط المصرح بها."}, status=400)
                return
            self._send_json({"ok": True, "info": probe_media(local_p, full=True)})
            return

        if clean_path == "/api/jobs/local":
            cleanup_old_jobs(force_all=False)
            body = self._read_json_body()
            if body is None:
                return
            local_p = validate_local_path(str(body.get("local_path") or ""))
            if not local_p:
                self._send_json({"ok": False, "error": "الملف غير موجود أو خارج مجلدات الوسائط المصرح بها."}, status=400)
                return
            try:
                local_sz = local_p.stat().st_size
            except OSError:
                self._send_json({"ok": False, "error": "تعذر الوصول للملف المحلي — ربما نُقل أو حُذف."}, status=400)
                return
            cfg = body.get("cfg") if isinstance(body.get("cfg"), dict) else {}
            job_id = uuid.uuid4().hex[:12]
            job_dir = WORK_ROOT / job_id
            job = reserve_job(job_id, job_dir, str(cfg.get("action", "compress")), local_p.name, local_sz)
            if not job:
                self._send_json({"ok": False, "error": "توجد عملية قيد التنفيذ حالياً. انتظر انتهاءها أو ألغِها أولاً."}, status=409)
                return
            job_dir.mkdir(parents=True, exist_ok=True)
            threading.Thread(
                target=execute_job_worker,
                args=(job, [local_p], cfg, False),
                daemon=True,
            ).start()
            self._send_json({"ok": True, "job_id": job_id})
            return

        if clean_path == "/api/jobs/local-merge":
            cleanup_old_jobs(force_all=False)
            body = self._read_json_body()
            if body is None:
                return
            raw_paths = body.get("local_paths")
            if not isinstance(raw_paths, list) or len(raw_paths) < 2:
                self._send_json({"ok": False, "error": "اختر ملفين صوتيين على الأقل للدمج."}, status=400)
                return
            if len(raw_paths) > MAX_MERGE_FILES:
                self._send_json({"ok": False, "error": f"الحد الأقصى للدمج هو {MAX_MERGE_FILES} ملفات."}, status=400)
                return
            resolved_paths: list[Path] = []
            total_sz = 0
            for rp in raw_paths:
                vp = validate_local_path(str(rp or ""))
                if not vp:
                    self._send_json({"ok": False, "error": "أحد الملفات المختارة غير صالح أو خارج المجلدات المصرح بها."}, status=400)
                    return
                try:
                    total_sz += vp.stat().st_size
                except OSError:
                    self._send_json({"ok": False, "error": "تعذر قراءة أحد الملفات المحلية — ربما نُقل أو حُذف."}, status=400)
                    return
                resolved_paths.append(vp)
            cfg = body.get("cfg") if isinstance(body.get("cfg"), dict) else {"action": "merge"}
            cfg["action"] = "merge"
            job_id = uuid.uuid4().hex[:12]
            job_dir = WORK_ROOT / job_id
            job = reserve_job(job_id, job_dir, "merge", resolved_paths[0].name, total_sz)
            if not job:
                self._send_json({"ok": False, "error": "توجد عملية قيد التنفيذ حالياً. انتظر انتهاءها أو ألغِها أولاً."}, status=409)
                return
            job_dir.mkdir(parents=True, exist_ok=True)
            threading.Thread(
                target=execute_job_worker,
                args=(job, resolved_paths, cfg, False),
                daemon=True,
            ).start()
            self._send_json({"ok": True, "job_id": job_id})
            return

        if clean_path == "/api/jobs":
            cleanup_old_jobs(force_all=False)
            if has_active_job():
                self._send_json({"ok": False, "error": "توجد عملية قيد التنفيذ حالياً. انتظر انتهاءها أو ألغِها أولاً."}, status=409)
                return
            raw_fn = self.headers.get("X-Filename", "audio.mp3")
            raw_cf = self.headers.get("X-Config", "{}")
            if len(raw_fn) > 2048 or len(raw_cf) > MAX_HEADER_BYTES:
                self._send_json({"ok": False, "error": "ترويسات الطلب أكبر من الحد المسموح."}, status=400)
                return
            orig_name = safe_filename_raw(urllib.parse.unquote(raw_fn))
            try:
                cfg_obj = json.loads(urllib.parse.unquote(raw_cf))
                cfg = cfg_obj if isinstance(cfg_obj, dict) else {}
            except (json.JSONDecodeError, ValueError):
                cfg = {}

            job_id = uuid.uuid4().hex[:12]
            job_dir = WORK_ROOT / job_id
            job_dir.mkdir(parents=True, exist_ok=True)
            in_path = job_dir / f"input_0{safe_ext(orig_name)}"
            size, up_err = self._stream_body_to_file(in_path)
            if size <= 0:
                shutil.rmtree(job_dir, ignore_errors=True)
                self._send_json({"ok": False, "error": up_err or "تم إلغاء الرفع أو الملف فارغ."}, status=400)
                return

            job = reserve_job(job_id, job_dir, str(cfg.get("action", "compress")), orig_name, size)
            if not job:
                shutil.rmtree(job_dir, ignore_errors=True)
                self._send_json({"ok": False, "error": "توجد عملية قيد التنفيذ حالياً."}, status=409)
                return
            threading.Thread(target=execute_job_worker, args=(job, [in_path], cfg, True), daemon=True).start()
            self._send_json({"ok": True, "job_id": job_id})
            return

        if clean_path == "/api/jobs/upload-init":
            cleanup_old_jobs(force_all=False)
            if has_active_job():
                self._send_json({"ok": False, "error": "توجد عملية قيد التنفيذ حالياً. انتظر انتهاءها أو ألغِها أولاً."}, status=409)
                return
            body = self._read_json_body()
            if body is None:
                return
            orig_name = safe_filename_raw(str(body.get("orig_name") or "audio.mp3"))
            try:
                total_size = int(body.get("total_size") or 0)
            except (TypeError, ValueError):
                total_size = 0
            if total_size <= 0 or total_size > 8 * 1024 * 1024 * 1024:
                self._send_json({"ok": False, "error": "حجم الملف غير صالح."}, status=400)
                return
            ok_d, free = check_disk_space(total_size + MIN_FREE_DISK_BYTES)
            if not ok_d:
                self._send_json({
                    "ok": False,
                    "error": f"المساحة الحرة غير كافية للرفع ({format_size(free)} متاحة، والمطلوب {format_size(total_size + MIN_FREE_DISK_BYTES)}). استخدم وضع «⚡ مباشر من الجهاز» لتجنب نسخ الملف!",
                }, status=507)
                return
            cfg = body.get("cfg") if isinstance(body.get("cfg"), dict) else {"action": "compress"}
            job_id = uuid.uuid4().hex[:12]
            job_dir = WORK_ROOT / job_id
            job_dir.mkdir(parents=True, exist_ok=True)
            dst = job_dir / f"input_0{safe_ext(orig_name)}"
            now = time.time()
            with STAGED_LOCK:
                STAGED_UPLOADS[job_id] = {
                    "job_dir": job_dir,
                    "dst": dst,
                    "orig_name": orig_name,
                    "total_size": total_size,
                    "ranges": [],
                    "cfg": cfg,
                    "uploading": 0,
                    "abort_event": threading.Event(),
                    "created_at": now,
                    "updated_at": now,
                }
            self._send_json({"ok": True, "job_id": job_id})
            return

        if clean_path == "/api/jobs/init":
            cleanup_old_jobs(force_all=False)
            if has_active_job():
                self._send_json({"ok": False, "error": "توجد عملية قيد التنفيذ حالياً. انتظر انتهاءها أو ألغِها أولاً."}, status=409)
                return
            body = self._read_json_body()
            if body is None:
                return
            job_id = uuid.uuid4().hex[:12]
            job_dir = WORK_ROOT / job_id
            job_dir.mkdir(parents=True, exist_ok=True)
            cfg = body.get("cfg") if isinstance(body.get("cfg"), dict) else {"action": "merge"}
            cfg["action"] = "merge"
            now = time.time()
            with STAGED_LOCK:
                STAGED_MERGES[job_id] = {
                    "job_dir": job_dir,
                    "orig_name": safe_filename_raw(str(body.get("orig_name") or "merged.mp3")),
                    "cfg": cfg,
                    "files": [],
                    "total_size": 0,
                    "next_idx": 0,
                    "uploading": 0,
                    "abort_event": threading.Event(),
                    "created_at": now,
                    "updated_at": now,
                }
            self._send_json({"ok": True, "job_id": job_id})
            return

        parts = clean_path.split("/")
        if len(parts) == 5 and parts[1] == "api" and parts[2] == "jobs":
            job_id = parts[3]
            sub = parts[4]
            if not is_valid_job_id(job_id):
                self._send_json({"ok": False, "error": "معرّف المهمة غير صالح."}, status=400)
                return

            if sub == "chunk":
                try:
                    offset = int((self.headers.get("X-Offset") or "-1").strip())
                except ValueError:
                    offset = -1
                if offset < 0:
                    self._send_json({"ok": False, "error": "موضع الشريحة (X-Offset) غير صالح."}, status=400)
                    return
                with STAGED_LOCK:
                    st_up = STAGED_UPLOADS.get(job_id)
                    if not st_up:
                        self._send_json({"ok": False, "error": "جلسة الرفع غير موجودة أو أُلغيت."}, status=404)
                        return
                    abort_ev = st_up["abort_event"]
                    if abort_ev.is_set():
                        self._send_json({"ok": False, "error": "تم إلغاء الرفع فوراً."}, status=400)
                        return
                    st_up["uploading"] = int(st_up["uploading"]) + 1
                    st_up["updated_at"] = time.time()
                    dst = st_up["dst"]
                    total_sz = int(st_up["total_size"])
                try:
                    written, up_err = self._stream_chunk_to_file(dst, offset, total_sz, abort_event=abort_ev)
                finally:
                    with STAGED_LOCK:
                        cur = STAGED_UPLOADS.get(job_id)
                        if cur:
                            cur["uploading"] = max(0, int(cur["uploading"]) - 1)
                            cur["updated_at"] = time.time()
                            if written > 0 and not abort_ev.is_set():
                                cur["ranges"].append((offset, offset + written))
                if abort_ev.is_set():
                    self._send_json({"ok": False, "error": "تم إلغاء الرفع فوراً."}, status=400)
                    return
                if written <= 0:
                    self._send_json({"ok": False, "error": up_err or "فشل حفظ الشريحة."}, status=400)
                    return
                self._send_json({"ok": True, "written": written, "offset": offset})
                return

            if sub == "upload-finish":
                with STAGED_LOCK:
                    st_up = STAGED_UPLOADS.get(job_id)
                    if not st_up:
                        self._send_json({"ok": False, "error": "جلسة الرفع غير موجودة."}, status=404)
                        return
                    if int(st_up["uploading"]) > 0:
                        self._send_json({"ok": False, "error": "انتظر اكتمال الشريحة الحالية أولاً."}, status=409)
                        return
                    dst = st_up["dst"]
                    expected = int(st_up["total_size"])
                    actual = dst.stat().st_size if dst.is_file() else 0
                    # التحقق من اكتمال تغطية كل البايتات [0, expected) دون فجوات
                    covered = 0
                    for a, b in sorted(st_up.get("ranges") or []):
                        if a <= covered and b > covered:
                            covered = b
                    if actual != expected or covered < expected:
                        self._send_json({
                            "ok": False,
                            "error": f"حجم الملف غير مكتمل ({format_size(covered)} من {format_size(expected)}).",
                        }, status=400)
                        return
                    job = reserve_job(
                        job_id, st_up["job_dir"],
                        str(st_up["cfg"].get("action", "compress")),
                        st_up["orig_name"], actual,
                    )
                    if not job:
                        self._send_json({"ok": False, "error": "توجد عملية قيد التنفيذ حالياً."}, status=409)
                        return
                    STAGED_UPLOADS.pop(job_id, None)
                    cfg = st_up["cfg"]
                threading.Thread(
                    target=execute_job_worker, args=(job, [dst], cfg, True), daemon=True
                ).start()
                self._send_json({"ok": True, "job_id": job_id})
                return

            if sub in ("upload-abort", "abort"):
                with STAGED_LOCK:
                    st_up = STAGED_UPLOADS.pop(job_id, None)
                    st_mg = STAGED_MERGES.pop(job_id, None)
                for st_any in (st_up, st_mg):
                    if st_any:
                        ev = st_any.get("abort_event")
                        if ev is not None:
                            ev.set()
                        jd = st_any.get("job_dir")
                        if isinstance(jd, Path):
                            shutil.rmtree(jd, ignore_errors=True)
                self._send_json({"ok": True, "aborted": True})
                return

            if sub == "upload":
                raw_fn = self.headers.get("X-Filename", "part.mp3")
                if len(raw_fn) > 2048:
                    self._send_json({"ok": False, "error": "اسم الملف طويل جداً."}, status=400)
                    return
                fname = safe_filename_raw(urllib.parse.unquote(raw_fn))
                with STAGED_LOCK:
                    stage = STAGED_MERGES.get(job_id)
                    if not stage:
                        self._send_json({"ok": False, "error": "جلسة الدمج غير موجودة."}, status=404)
                        return
                    abort_ev = stage["abort_event"]
                    if abort_ev.is_set():
                        self._send_json({"ok": False, "error": "تم إلغاء الرفع فوراً."}, status=400)
                        return
                    if int(stage["next_idx"]) >= MAX_MERGE_FILES:
                        self._send_json({"ok": False, "error": f"الحد الأقصى للدمج هو {MAX_MERGE_FILES} ملفات."}, status=400)
                        return
                    idx = int(stage["next_idx"])
                    stage["next_idx"] = idx + 1
                    stage["uploading"] = int(stage["uploading"]) + 1
                    stage["updated_at"] = time.time()
                    dst = stage["job_dir"] / f"input_{idx}{safe_ext(fname)}"
                try:
                    sz, up_err = self._stream_body_to_file(dst, abort_event=abort_ev)
                finally:
                    with STAGED_LOCK:
                        st_cur = STAGED_MERGES.get(job_id)
                        if st_cur:
                            st_cur["uploading"] = max(0, int(st_cur["uploading"]) - 1)
                            st_cur["updated_at"] = time.time()
                if abort_ev.is_set():
                    dst.unlink(missing_ok=True)
                    self._send_json({"ok": False, "error": "تم إلغاء الرفع فوراً."}, status=400)
                    return
                if sz <= 0:
                    self._send_json({"ok": False, "error": up_err or "فشل الرفع أو ملف فارغ."}, status=400)
                    return
                with STAGED_LOCK:
                    st_cur = STAGED_MERGES.get(job_id)
                    if not st_cur:
                        dst.unlink(missing_ok=True)
                        self._send_json({"ok": False, "error": "انتهت جلسة الدمج."}, status=404)
                        return
                    st_cur["files"].append((idx, dst))
                    st_cur["total_size"] += sz
                    st_cur["updated_at"] = time.time()
                    cnt = len(st_cur["files"])
                self._send_json({"ok": True, "count": cnt})
                return

            if sub == "start":
                with STAGED_LOCK:
                    stage = STAGED_MERGES.get(job_id)
                    if not stage or len(stage["files"]) < 2:
                        self._send_json({"ok": False, "error": "يجب رفع ملفين على الأقل للدمج."}, status=400)
                        return
                    if int(stage["uploading"]) > 0:
                        self._send_json({"ok": False, "error": "انتظر اكتمال رفع الملفات أولاً."}, status=409)
                        return
                    ordered_files = [p for _, p in sorted(stage["files"], key=lambda t: t[0])]
                    job = reserve_job(job_id, stage["job_dir"], "merge", stage["orig_name"], stage["total_size"])
                    if not job:
                        self._send_json({"ok": False, "error": "توجد عملية قيد التنفيذ حالياً."}, status=409)
                        return
                    STAGED_MERGES.pop(job_id, None)
                    cfg = stage["cfg"]
                threading.Thread(
                    target=execute_job_worker, args=(job, ordered_files, cfg, True), daemon=True
                ).start()
                self._send_json({"ok": True, "job_id": job_id})
                return

            if sub == "save-local":
                with JOBS_LOCK:
                    job = JOBS.get(job_id)
                if not job or job.status != "done" or not job.out_filename:
                    self._send_json({"ok": False, "error": "الملف غير جاهز للحفظ."}, status=404)
                    return
                src = (job.job_dir / job.out_filename).resolve()
                if not is_path_within(src, job.job_dir) or not src.is_file():
                    self._send_json({"ok": False, "error": "الملف المؤقت غير موجود."}, status=404)
                    return
                try:
                    dst = save_output_to_device(src)
                    self._send_json({"ok": True, "saved_path": str(dst)})
                except Exception as exc:
                    self._send_json({"ok": False, "error": f"تعذر الحفظ: {exc}"}, status=500)
                return

            if sub == "cancel":
                with JOBS_LOCK:
                    job = JOBS.get(job_id)
                if job:
                    with job.lock:
                        job.cancel_requested = True
                        job.status = "cancelled"
                        job.message = "تم إلغاء العملية فوراً."
                        job.finished_at = time.time()
                        proc = job.proc
                    kill_process_tree(proc)
                    self._send_json({"ok": True, "status": "cancelled"})
                    return
                self._send_json({"ok": False, "error": "المهمة غير موجودة."}, status=404)
                return

            if sub == "delete":
                with JOBS_LOCK:
                    job = JOBS.get(job_id)
                    if not job:
                        self._send_json({"ok": False, "error": "المهمة غير موجودة."}, status=404)
                        return
                    if job.status in ("queued", "running"):
                        self._send_json({"ok": False, "error": "لا يمكن حذف مهمة قيد التنفيذ — ألغِها أولاً."}, status=409)
                        return
                    JOBS.pop(job_id, None)
                if job.job_dir.exists():
                    shutil.rmtree(job.job_dir, ignore_errors=True)
                free = get_free_disk_bytes()
                self._send_json({"ok": True, "free_disk": format_size(free) if free > 0 else ""})
                return

        self.send_error(HTTPStatus.NOT_FOUND)


def write_instance_file(port: int) -> None:
    try:
        data = json.dumps({"pid": os.getpid(), "port": port, "token": INSTANCE_TOKEN, "instance_id": INSTANCE_ID})
        fd = os.open(INSTANCE_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
    except OSError:
        pass


def try_takeover_default_port(host: str, port: int) -> None:
    """إذا كانت هناك نسخة قديمة من مصنع الصوتيات على نفس المنفذ، يغلقها بأمان."""
    token = ""
    try:
        if INSTANCE_FILE.is_file():
            meta = json.loads(INSTANCE_FILE.read_text(encoding="utf-8"))
            if int(meta.get("port", 0)) == port:
                token = str(meta.get("token") or "")
    except Exception:
        pass

    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/health", timeout=1.0) as r:
            data = json.loads(r.read().decode("utf-8", errors="ignore"))
            if data.get("app") == "audio_factory_pro" or "ffmpeg" in data:
                headers = {"X-AF-Token": token} if token else {}
                req = urllib.request.Request(
                    f"http://{host}:{port}/api/shutdown", method="POST", headers=headers
                )
                try:
                    urllib.request.urlopen(req, timeout=1.5).read()
                except Exception:
                    pass
                for _ in range(10):
                    time.sleep(0.2)
                    try:
                        urllib.request.urlopen(f"http://{host}:{port}/api/health", timeout=0.3).read()
                    except Exception:
                        break
    except Exception:
        pass


def bind_server(host: str = DEFAULT_HOST, preferred_port: int = DEFAULT_PORT) -> tuple[ReusableThreadingHTTPServer, int]:
    try_takeover_default_port(host, preferred_port)
    for port in range(preferred_port, preferred_port + 11):
        try:
            srv = ReusableThreadingHTTPServer((host, port), AudioFactoryProHandler)
            return srv, port
        except OSError:
            continue
    raise RuntimeError(f"تعذر فتح أي منفذ بين {preferred_port} و {preferred_port + 10}.")


def termux_helper(cmd: list[str]) -> None:
    if shutil.which(cmd[0]):
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            threading.Thread(target=lambda: proc.wait(), daemon=True).start()
        except Exception:
            pass


def parse_cli_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=f"Audio Factory Pro v{APP_VERSION}")
    ap.add_argument("--host", default=DEFAULT_HOST, help="عنوان الاستماع (الافتراضي: 127.0.0.1)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="المنفذ المفضل (الافتراضي: 8080)")
    ap.add_argument("--scan-dir", action="append", default=[], help="إضافة مجلد محلي إضافي للفحص")
    ap.add_argument("--work-dir", default="", help="تحديد مجلد مؤقت مخصص للمعالجة")
    ap.add_argument("--no-wake-lock", action="store_true", help="تعطيل termux-wake-lock")
    return ap.parse_args()


def main() -> None:
    global SERVER_INSTANCE, BOUND_PORT, BOUND_HOST, WORK_ROOT, INSTANCE_FILE
    args = parse_cli_args()
    if args.work_dir:
        WORK_ROOT = Path(args.work_dir).resolve()
        WORK_ROOT.mkdir(parents=True, exist_ok=True)
        INSTANCE_FILE = WORK_ROOT / ".instance.json"
    for extra_d in args.scan_dir:
        p = Path(extra_d).resolve()
        if p.is_dir():
            LOCAL_SCAN_DIRS.append((p, 2))

    cleanup_old_jobs(force_all=False)
    server, port = bind_server(args.host, args.port)
    SERVER_INSTANCE = server
    BOUND_HOST = args.host
    BOUND_PORT = port
    write_instance_file(port)
    warm_local_files_cache_async()
    if not args.no_wake_lock:
        termux_helper(["termux-wake-lock"])

    def _shutdown_handler(*_args) -> None:
        with JOBS_LOCK:
            for st in JOBS.values():
                kill_process_tree(st.proc)
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _shutdown_handler)
    url = f"http://{args.host}:{port}"
    print("=" * 56)
    print(f"🏭  مصنع الصوتيات الاحترافي Pro v{APP_VERSION} يعمل الآن!")
    print(f"🌐  افتح المتصفح على: {url}")
    print(f"💾  المساحة الحرة: {format_size(get_free_disk_bytes())}")
    print(f"📁  مجلد الحفظ المباشر: {resolve_export_dir()}")
    print("🛑  للإيقاف الآمن اضغط: Ctrl + C")
    print("=" * 56)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nتم إيقاف مصنع الصوتيات بأمان.")
    finally:
        with JOBS_LOCK:
            for st in JOBS.values():
                kill_process_tree(st.proc)
        server.server_close()
        try:
            INSTANCE_FILE.unlink(missing_ok=True)
        except OSError:
            pass
        if not args.no_wake_lock:
            termux_helper(["termux-wake-unlock"])


if __name__ == "__main__":
    main()
