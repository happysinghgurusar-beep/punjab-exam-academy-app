[app]
title = RxBank: Pharma Quiz
package.name = punjabexamacademy
package.domain = org.punjabpharmacy
source.dir = .
source.include_exts = py,png,jpg,kv,atlas,db,ttf
icon.filename = %(source.dir)s/assets/logo.png
presplash.filename = %(source.dir)s/assets/splash.png
version = 1.0
requirements = python3,kivy,sqlite3,openssl,certifi,pillow,fpdf2,fonttools,androidstorage4kivy
orientation = portrait
fullscreen = 0
android.permissions = INTERNET
android.api = 33
android.minapi = 21
android.ndk = 25b
android.archs = arm64-v8a
android.accept_sdk_license = True

[buildozer]
log_level = 2
warn_on_root = 1
