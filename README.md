# 🏭 مصنع الصوتيات الاحترافي — Audio Factory Pro v6.5

داش بورد ويب محلي أوفلاين 100% لـ **Termux (Android)** و Linux/Windows/macOS — بدون أي مكتبات `pip` خارجية (فقط Python 3 + FFmpeg).

## التحديث والتشغيل الفوري على Termux (عبر GitHub)

```bash
curl -fsSL https://raw.githubusercontent.com/hadithnotebooklm-rgb/audio-factory-pro/main/Audio_Factory_Pro_v6.py -o /sdcard/Download/Audio_Factory_Pro_v6.py && \
cat << 'EOT' > $PREFIX/bin/af
#!/data/data/com.termux/files/usr/bin/bash
python3 /sdcard/Download/Audio_Factory_Pro_v6.py "$@"
EOT
cat << 'EOT' > $PREFIX/bin/af-update
#!/data/data/com.termux/files/usr/bin/bash
curl -fsSL https://raw.githubusercontent.com/hadithnotebooklm-rgb/audio-factory-pro/main/Audio_Factory_Pro_v6.py -o /sdcard/Download/Audio_Factory_Pro_v6.py && echo "✅ تم التحديث!" && grep '^APP_VERSION' /sdcard/Download/Audio_Factory_Pro_v6.py
EOT
chmod +x $PREFIX/bin/af $PREFIX/bin/af-update && \
pkill -f Audio_Factory_Pro 2>/dev/null || true; af
```

## أبرز المميزات في v6.5
- **إصلاح شامل للنوافذ والتخطيط**: منع تداخل النصوص (`lbl-row` بدل `float:left`)، منع التمرير الأفقي والفراغات (`min-width:0` + `.flex-row`)، واختبار كل الـ10 تبويبات على مقاس موبايل `390×844` وسطح المكتب.
- **زر «🆕 مهمة جديدة»** في الشريط العلوي وداخل بطاقة النتيجة ورسائل الخطأ/الإلغاء لتفريغ الصفحة بالكامل فوراً.
- **التقسيم بالفصول / العلامات الزمنية (`chapters`)** + اكتشاف الفصول المدمجة داخل `M4A/M4B/MKV` + نسخها للتقسيم بضغطة واحدة.
- **خيارات احترافية إضافية**: اسم مخصص للملف الناتج، **نغمة رنين 30ث + Fade**، **Noise Gate**، **De-Esser خفيف**، **اختيار مستوى معيار البث (`-14 / -16 / -19 / -23 LUFS`)**، وتطبيق حساسية حذف الصمت المقترحة من تقرير التحليل بضغطة واحدة.
- **سجل مهام تفاعلي**: تشغيل معاينة صوتية، حفظ على الجهاز، تحميل، وحذف أي مهمة فردية أو مسح الكل.
- **رفع مجزّأ ذكي 8 MB** مع إعادة محاولة 4 مرات + فحص سريع 3 عينات قبل حذف الصمت + انخفاض رام `remove_range` من `3.2 GB` إلى `~63 MB`.


## أبرز تحسينات v6.5
- إلغاء فوري (0ms) لا يعلّق الصفحة أبداً أثناء الرفع أو المعالجة أو الفحص أو الدمج.
- مسح فائق السرعة للصوتيات المحلية عبر `os.scandir()` + منع التكرار + كاش ذكي بالذاكرة + تحديث استباقي بالخلفية.
- إصلاح سباقات التزامن أثناء الإلغاء (تحليل `info`، الفحص المسبق للصمت، دمج الملفات، وحالة الانتهاء).


## أبرز إصلاحات v6.5
- كشف تلقائي لإعادة تشغيل السيرفر (`INSTANCE_ID`) وتحديث الصفحة تلقائياً بدون خطأ 403 أو تعليق.
- استئناف تلقائي لأي مهمة جارية مباشرة من السيرفر عند إغلاق الصفحة وفتحها من جديد (أو فتح تبويب جديد بـ `afo`).
- إصلاح حالات الوقوف عند 0% عبر شرائح 4MB + عدّاد حي بالثواني + مهلات اتصال + قراءة احتياطية لـ `out_time=` و`total_size=` في FFmpeg.


## أبرز إصلاحات سلامة الصوت في v6.5
- حماية تلقائية ضد **إلغاء الطور (Stereo→Mono Phase Cancellation)**: يفحص 7 نقاط في التسجيل الستيريو قبل التحويل لـ Mono ويُبقي على Stereo تلقائياً لو كان هناك خطر اختفاء كلام.
- **فحص سلامة الصوت بـ 7 نقاط زمنية** بعد الضغط/التحويل/التنقية مع **إعادة معالجة آمنة تلقائية (Stereo + جودة عالية + بدون فلاتر كاتمة)** لو ظهر أي انقطاع أو اختلاف في المدة.
- حدود دنيا آمنة لمعدل البت جاهزة لتفريغ الذكاء الاصطناعي (**Gemini**): MP3/M4A/AAC ≥ 32 kbps، OPUS ≥ 24 kbps، OGG ≥ 40 kbps.
- ترقية جودة الترميز (MP3 `compression_level 4/2` وOPUS `3/5`)، وتلطيف `noise_gate` (`-52dB, range=0.25`)، وإضافة `-fflags +genpts` ورصد أخطاء فك الترميز.
