# 🏭 مصنع الصوتيات الاحترافي — Audio Factory Pro v6.1

داش بورد ويب محلي أوفلاين 100% لـ **Termux (Android)** و Linux/Windows/macOS — بدون أي مكتبات `pip` خارجية (فقط Python 3 + FFmpeg).

## التحديث والتشغيل الفوري على Termux

```bash
curl -fsSL https://raw.githubusercontent.com/hadithnotebooklm-rgb/audio-factory-pro/main/Audio_Factory_Pro_v6.py -o /sdcard/Download/Audio_Factory_Pro_v6.py && \
cat << 'EOT' > $PREFIX/bin/af
#!/data/data/com.termux/files/usr/bin/bash
python3 /sdcard/Download/Audio_Factory_Pro_v6.py "$@"
EOT
chmod +x $PREFIX/bin/af && \
pkill -f Audio_Factory_Pro 2>/dev/null || true; af
```

## أبرز المميزات في v6.1
- **10 أدوات + محلّل شامل (`info`)**: ضغط، تحويل الصيغ، قص (احتفاظ أو حذف منتصف + Fade)، تقسيم ZIP، استخراج صوت فيديو متعدد المسارات، تنقية (11 قالب)، حذف الصمت المتقدم، سرعة (`0.5x–4.0x`)، تأثيرات (Pitch/Echo/EQ/Pan)، ودمج ذكي (يدعم الملفات المحلية مباشرة + فاصل صمت + Crossfade + دمج فوري Copy).
- **رفع مجزّأ ذكي 8 MB** مع إعادة محاولة تلقائية 4 مرات + التحقق من اكتمال تغطية البايتات + شريط تحويل فوري لوضع **«⚡ مباشر من الجهاز»** للملفات الكبيرة (> 25 MB).
- **فحص صوتي فوري (3 عينات × 10ث)** قبل حذف الصمت لتوفير الوقت على ملفات الـ 3–4 ساعات.
- **إصلاح استهلاك الرام في `remove_range`**: انخفض من 3.2 GB إلى **~63 MB** على ملفات 3 ساعات.
- **تحصين أمني كامل**: حماية CSRF (`X-AF-Token` + `Origin`/`Sec-Fetch-Site`)، منع Path Traversal وSymlink escapes، مخزن `stderr` محدود، وقفل تزامن ذرّي.
