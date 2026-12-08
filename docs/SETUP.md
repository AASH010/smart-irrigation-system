# AeroSoil --- SETUP

دليل تشغيل الـESP32 والـBackend وMosquitto على Windows باستخدام
PowerShell.

## 1. تشغيل ESP32

افتح Terminal رقم 1 في VS Code ونفّذ:

``` powershell
cd "D:\projects\uni.project AeroSoil\AeroSoilMAIN\smart-irrigation-system-git\01_hardware\firmware"
```

### Build

``` powershell
python -m platformio run -e esp32dev
```

### Upload

``` powershell
python -m platformio run -e esp32dev -t upload
```

### Serial Monitor

``` powershell
python -m platformio device monitor -b 115200
```

## 2. تشغيل Mosquitto

افتح Terminal رقم 2 ونفّذ:

``` powershell
& "C:\Program Files\Mosquitto\mosquitto.exe" -c "C:\Program Files\Mosquitto\Settings\AEROSOIL.conf" -v
```

اترك النافذة مفتوحة لمراقبة اتصالات MQTT.

## 3. تشغيل Backend

افتح Terminal رقم 3 ونفّذ:

``` powershell
cd "D:\projects\uni.project AeroSoil\AeroSoilMAIN\smart-irrigation-system-git\02_software\backend"
```

فعّل البيئة الافتراضية:

``` powershell
.\venv\Scripts\Activate.ps1
```

ثم شغّل الـBackend:

``` powershell
cd /d "D:\projects\uni.project AeroSoil\AeroSoilMAIN\smart-irrigation-system-git\02_software\backend"

python -m uvicorn api.main:app --reload --env-file .env
```

> إذا ظهر أن مجلد `venv` غير موجود، لا تنشئ بيئة جديدة تلقائيًا؛ تحقق من
> اسم ومكان البيئة الافتراضية المستخدمة في المشروع أولًا.

## 4. ترتيب التشغيل

1.  شغّل Mosquitto.
2.  شغّل Backend.
3.  شغّل ESP32 وافتح Serial Monitor.

## 5. ملاحظات تشخيص MQTT

-   اترك نافذة Mosquitto مفتوحة أثناء الاختبار.
-   لا تشغّل نسخة Mosquitto الثانية كـWindows Service بالتوازي مع النسخة
    اليدوية أثناء هذا الاختبار؛ نريد مراقبة Broker واحد فقط.
-   لا تغيّر عناوين IP أو بيانات الدخول أثناء الاختبار إلا بعد تحديد سبب
    المشكلة.
-   بعد التشغيل، راقب:
    -   السطور الجديدة في نافذة Mosquitto عند محاولة اتصال ESP32.
    -   السطور التي تبدأ بـ`[MQTT]` في Serial Monitor.
    -   أي أخطاء تظهر في نافذة Backend.

### مؤشرات اتصال ESP32

-   `state -2`: فشل اتصال TCP بالـBroker.
-   `state 4` أو `state 5`: مشكلة مصادقة.
-   `[MQTT] connected`: اتصال ESP32 بالـMQTT نجح، ويمكن الانتقال لفحص
    اتصال الـBackend واستقبال الرسائل.

------------------------------------------------------------------------

**ملاحظة:** هذا الملف يحتوي أوامر التشغيل والاختبار فقط؛ لا يحتوي على
عناوين IP أو أسماء مستخدمين أو كلمات مرور.
