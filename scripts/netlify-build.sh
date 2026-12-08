#!/bin/sh
# Netlify derlemesi: paneli statik site olarak yayınlar, veriyi Render'daki OmniLog sunucusundan çeker.
#
# Netlify Python sunucusunu çalıştıramaz; bu yüzden sayfalar Netlify'dan, /api/* istekleri ise
# Netlify'ın vekil (proxy) yönlendirmesiyle OmniLog sunucusuna gider. Tarayıcı için her şey aynı
# adresten gelir, CSP'deki connect-src 'self' olduğu gibi kalır.
#
# Sunucu adresi: OMNILOG_API_URL (Netlify ortam değişkeni). Verilmezse Render demosu varsayılır.
set -eu

API="${OMNILOG_API_URL:-https://omnilog-demo.onrender.com}"
API="${API%/}"
OUT=dist

rm -rf "$OUT"
mkdir -p "$OUT"
cp omnilog/ui/static/* "$OUT"/

# Sayfalar /ui/... yollarıyla birbirine bağlıdır; bunları statik dosyalara eşle.
# Sondaki "!" var olan dosyayı da ezer; 200 = adres çubuğu değişmez (yeniden yazma / vekil).
cat > "$OUT/_redirects" <<EOF
/api/*          $API/api/:splat     200!
/health         $API/health         200!
/ui/static/*    /:splat             200
/               /home.html          200
/ui             /home.html          200
/ui/            /home.html          200
/ui/overview    /overview.html      200
/ui/logs        /logs.html          200
/ui/anomalies   /anomalies.html     200
/ui/config      /config.html        200
/*              /home.html          404
EOF

# Sunucunun panelde gönderdiği güvenlik başlıklarının aynısı.
cat > "$OUT/_headers" <<'EOF'
/*
  Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'
  X-Content-Type-Options: nosniff
  Referrer-Policy: no-referrer
  Cache-Control: no-cache
EOF

echo "Netlify paneli hazır: $OUT/ (veri kaynağı: $API)"
