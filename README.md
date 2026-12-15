# OmniLog

Uygulamalardan, sunuculardan ve cihazlardan log toplayan; ayrıştıran, filtreleyen, hassas veriyi
maskeleyen, zenginleştiren ve anomali yakaladığında Slack / e-posta / imzalı webhook ile uyarı
gönderen asyncio tabanlı bir log motoru.

**Canlı demo:** [omnilog-pkzj.netlify.app](https://omnilog-pkzj.netlify.app) — örnek trafikle çalışan panel
(ücretsiz sunucu uykudaysa ilk açılış 30–60 sn sürebilir).

- Python 3.11+, `mypy --strict` temiz
- 175 test, %98.9 satır kapsamı (hedef %85)
- Tek çekirdekte ~5.700–6.000 olay/sn (tam pipeline, maskeleme dahil; bkz. [Performans](#performans))

Mimari, desen haritası ve varsayımlar: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

```mermaid
flowchart LR
    HTTP[POST /ingest] & SYS[Syslog 5514] & TAIL[Dosya takibi] --> Q[[Sınırlı kuyruk / 429]]
    Q --> PF[ParserFactory] --> F[Filter] --> M[Mask] --> E[Enrich] --> A[Anomaly]
    A -- anomaly.detected --> BUS((EventBus)) --> AM[AlertManager<br/>cooldown + yönlendirme]
    AM -- alert.routed --> BUS --> S[Slack] & EM[E-posta] & W[Webhook]
    S & EM & W -.-> DLQ[(Dead-letter)]
```

## Kurulum

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Linux/macOS'ta `source .venv/bin/activate`.

## Çalıştırma

```powershell
Copy-Item config.example.yaml config.yaml
$env:SLACK_WEBHOOK_URL = "https://hooks.slack.com/services/..."
$env:SMTP_HOST = "smtp.example.com"
$env:ALERT_WEBHOOK_URL = "https://ops.example.com/omnilog"
$env:WEBHOOK_SECRET = "uzun-rastgele-bir-deger"
python -m omnilog --config config.yaml
```

Log gönderme örnekleri:

```bash
# Tekli JSON
curl -X POST "localhost:8080/ingest?source=payment-api" -H "Content-Type: application/json" \
     -d '{"level":"error","message":"db timeout","trace_id":"abc12345"}'

# Toplu (NDJSON)
curl -X POST "localhost:8080/ingest?source=payment-api" -H "Content-Type: application/x-ndjson" \
     --data-binary @events.ndjson

# CSV
curl -X POST "localhost:8080/ingest?source=legacy-billing" -H "Content-Type: text/csv" \
     --data-binary $'2026-01-01T10:00:00Z,ERROR,billing,invoice failed\n'

# Syslog (UDP)
echo '<11>1 2026-01-01T10:00:00Z router1 bgpd - - - peer down' | nc -u -w1 localhost 5514
```

| Uç | Açıklama |
|---|---|
| `POST /ingest` | Tekli JSON, JSON dizisi, NDJSON, CSV ya da satır satır metin. Kaynak `?source=` veya `X-Source-Id`. Yanıt `202 {"accepted": n}`; kuyruk doluysa `429` + `Retry-After` (toplu istek ya tamamen kabul edilir ya hiç). |
| `GET /health` | Durum, kuyruk derinliği/kapasitesi, DLQ boyutu. Kuyruk %90 doluysa `degraded`. |
| `GET /metrics` | Prometheus metin formatı (`omnilog_events_dropped_total{reason="queue_full"}` vb.). |
| `GET /alerts/dead-letter` | Teslim edilemeyen uyarılar. |
| `GET /ui/` | Web paneli (bkz. [Panel](#panel)). |

### Docker ile demo

```powershell
Copy-Item .env.example .env
docker compose up --build
```

Bu, OmniLog'u, normal trafik + anomali patlaması üreten `log-generator`'ı, imzayı doğrulayan sahte
Slack/webhook alıcısını (`mock-receiver`) ve SMTP yakalayıcı Mailpit'i başlatır.
Uyarıları `docker compose logs -f mock-receiver` ile, e-postaları <http://localhost:8025> adresinde görürsünüz.
Panel <http://localhost:8080/ui/> adresindedir.

### Canlı demo (tek kapsayıcı)

Tek port açan barındırma servisleri (Render, Railway, Fly.io) için her şey tek kapsayıcıdadır:
OmniLog, kapsayıcı içinde dinleyen sahte Slack/webhook alıcısı ve kesintisiz örnek trafik.
Açılıştan ~20 sn sonra ilk anomali gelir, sonra her ~4 dakikada bir yeni ERROR patlaması olur.

```powershell
python -m examples.demo                     # yerelde: http://localhost:8080/ui/
docker build -f docker/Dockerfile.demo -t omnilog-demo .
docker run --rm -p 8080:8080 omnilog-demo   # aynısı kapsayıcıda
```

[![Render'a dağıt](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/Zeynepkaya28/omnilog)

**Render'a almak:** yukarıdaki düğmeye basın ya da Render panelinde *New → Blueprint* deyip bu repoyu seçin; kökteki
`render.yaml` demoyu ücretsiz planda kurar ve her push'ta yeniden dağıtır. Panel
`https://<servis-adı>.onrender.com/ui/` adresinde açılır. Ücretsiz plan 15 dakika boşta kalınca
uyur; ilk ziyarette yaklaşık bir dakikada uyanır ve bellekteki veriler sıfırdan başlar.

[![Netlify'a dağıt](https://www.netlify.com/img/deploy/button.svg)](https://app.netlify.com/start/deploy?repository=https://github.com/Zeynepkaya28/omnilog)

**Netlify'dan sunmak:** Netlify Python sunucusunu çalıştıramaz, ama paneli sunabilir. Kökteki
`netlify.toml`, `scripts/netlify-build.sh` ile panel sayfalarını statik site olarak yayınlar ve
`/api/*` isteklerini Netlify'ın vekil yönlendirmesiyle Render'daki sunucuya aktarır; tarayıcı için
her şey tek adresten gelir. Önce Render demosunu kurun, sonra yukarıdaki düğmeyle Netlify'a alın.
Render adresiniz `https://omnilog-demo.onrender.com` değilse Netlify'da `OMNILOG_API_URL` ortam
değişkenini o adrese ayarlayıp yeniden dağıtın.

> Demo herkese açıktır: panelde kimlik doğrulama yoktur ve `/ingest` ucuna herkes log
> gönderebilir. Yalnızca örnek veriyle kullanın; gerçek loglarınızı bu kurulumla göndermeyin.
> Webhook imza anahtarı her açılışta rastgele üretilir, repoda gizli değer yoktur.

## Panel

OmniLog aynı porttan küçük bir web paneli sunar (derleme adımı ve harici bağımlılık yok).
`/ui/` ana sayfasında imleci izleyen bir su yüzeyi, canlı nabız ve modül kartları bulunur; her modülün
kendi sayfası vardır ve hepsi aynı cam menüyü ve su şeridi başlığını paylaşır.

| Sayfa | İçerik |
|---|---|
| Genel bakış (`/ui/overview`) | Anlık işleme hızı, kuyruk doluluğu, sayaçlar, son 5 dakikanın hız grafiği (işlenen / düşürülen), kaynağa ve seviyeye göre dağılım, nedene göre düşürülen olaylar. Her grafiğin bir tablo görünümü vardır. |
| Canlı loglar (`/ui/logs`) | Pipeline'dan çıkmış (maskelenmiş) olayların canlı akışı; kaynak, en düşük seviye ve metin filtresi, duraklat/temizle. Satıra tıklayınca öznitelikler ve ham kayıt açılır. |
| Anomaliler (`/ui/anomalies`) | Her anomalinin hangi kanala gönderildiği, başarısız olduğu ya da cooldown ile susturulduğu; örnek loglar ve dead-letter kuyruğu. |
| Yapılandırma (`/ui/config`) | Çalışan yapılandırmanın salt okunur görünümü. Gizli alanlar karartılır, URL'lerin yalnızca şema ve host'u gösterilir. |

```yaml
ui:
  enabled: true                 # false: /ui ve /api/* hiç açılmaz
  max_logs: 1000                # panelin bellekte tuttuğu son olay sayısı
  max_anomalies: 200
```

Güvenlik notları:

- Panel yalnızca okur; hiçbir uç yapılandırmayı ya da veriyi değiştirmez.
- Panelin gördüğü her olay maskeleme adımından **sonra** alınır; maskelenmemiş veri panele ulaşmaz.
- Sayfalar sıkı bir CSP ile sunulur (`script-src 'self'`, satır içi betik yok, `frame-ancestors 'none'`).
  Sunucudan gelen değerler DOM'a yalnızca `textContent` ile yazılır.
- Su efekti `prefers-reduced-motion` ayarına uyar, sekme gizliyken durur.
- **Panelde kimlik doğrulama yoktur.** Panel ve `/api/*` uçları portu görebilen herkese açıktır.
  Servisi yerel makine dışına açıyorsanız paneli `ui.enabled: false` ile kapatın ya da önüne
  kimlik doğrulayan bir ters vekil (ör. nginx + basic auth) koyun.

API (panelin kullandığı uçlar): `GET /api/overview`,
`/api/logs?source=&min_level=&q=&limit=`, `/api/anomalies`, `/api/config`, `/api/stream`
(Server-Sent Events: `logs` olayları 0,5 sn'lik gruplar halinde gelir, hızdan dolayı atlananlar
`missed` alanıyla bildirilir; `anomaly` olayları durum değiştikçe gelir).

Görsel ayrıntılar: menü, altından kayan içeriği büken yüzen bir cam şerittir (Chromium'da SVG
yer değiştirme filtresiyle gerçek kırılma, diğer tarayıcılarda buzlu cam); kaydırma hızlandıkça
bükülme kısa süre artar. Sayfa imlecin altında su gibi dalgalanır (düşük çözünürlüklü dalga
denklemi, hareket durunca kendiliğinden söner). İşletim sisteminde "hareketi azalt" açıksa dalga
ve kırılma kapanır; yüksek karşıtlık modunda cam efektleri devre dışı kalır. Açık ve koyu tema
vardır; seçim tarayıcıda hatırlanır.

## Yapılandırma

[config.example.yaml](config.example.yaml) görevdeki örneğin aynısıdır. Önemli kurallar:

- **Gizli değerler yalnızca ortam değişkeninden.** `secret`, `password`, `webhook_url`, `token`,
  `api_key` adlı alanlara düz metin yazılırsa yükleme hata verir. `${VAR}` tanımsızsa hata;
  `${VAR:-varsayılan}` ile isteğe bağlı yapılabilir.
- **Pipeline sırası YAML'daki sıradır**; adımlar yeniden sıralanabilir ya da çıkarılabilir.
  `engine.failure_mode: fail_open | fail_closed` hata politikasını seçer.
- Kaynak tanımındaki bilinmeyen alanlar (ör. `csv_columns`, `delimiter`, `field_map`) parser'a iletilir.

### İşlemci seçenekleri

| Adım | Seçenekler |
|---|---|
| `filter` | `min_level`, `sources_allow` / `sources_deny` (glob), `include` / `exclude` (regex), `sample: {DEBUG: 0.1}` |
| `mask` | `rules` (password, token, api_key, authorization, email, phone, tckn, iban, credit_card), `mode: full \| partial \| hash`, `rule_modes`, `custom: [{name, pattern, secret}]`, `mask_raw` |
| `enrich` | `environment`, `hostname`, `service_map`, `geoip: {provider: static \| "paket.modul:Sinif", ...}` |
| `anomaly` | `detectors: [threshold: {level, count, window_seconds, severity, group_by}, rate_spike: {sigma, window_seconds, history, method: zscore \| ewma}]` |

Notlar: `token` kuralı `api_key` ve `authorization`'ı da açar. `partial` modda parola/token gibi
kimlik bilgileri yine tamamen gizlenir; son 4 hane yalnızca kart, IBAN, TCKN, telefon ve e-postada
gösterilir. `hash` modunda `OMNILOG_HASH_SALT` ile tuz eklenebilir.

### Uyarılar

```yaml
alerts:
  cooldown_seconds: 300        # aynı (tür + kaynak) için susturma; daha yüksek önem susturulmaz
  routes:
    - { severity: CRITICAL, channels: [slack, email] }
    - { severity: WARNING,  channels: [slack] }
    - { severity: "*",      channels: [webhook] }   # isteğe bağlı: her şey
  retry: { max_attempts: 5, base_delay_seconds: 0.5, max_delay_seconds: 30, timeout_seconds: 10 }
  circuit_breaker: { failure_threshold: 5, reset_seconds: 60 }   # enabled: false ile kapatılır
  dead_letter: { max_items: 1000, path: /var/lib/omnilog/dead-letters.jsonl }
```

**Devre kesici:** Bir kanal art arda `failure_threshold` kez ulaşılamaz olursa (zaman aşımı, ağ
hatası, 429/5xx) `reset_seconds` boyunca hiç denenmez; uyarılar doğrudan dead-letter kuyruğuna
gider. Süre dolunca tek bir deneme yapılır, başarılıysa kanal normale döner. Kanal bazında
değiştirmek için kanal ayarına `circuit_breaker: { failure_threshold: 2 }` ya da
`circuit_breaker: false` eklenir. Durum panelde *Genel bakış → Bildirim kanalları* altında görünür.

Webhook istekleri `X-OmniLog-Signature: sha256=HMAC(secret, "<timestamp>." + gövde)` ve
`X-OmniLog-Timestamp` başlıklarını taşır. Alıcı tarafta doğrulama:

```python
from omnilog.notifiers.webhook import verify_signature
ok = verify_signature(secret, body, headers["X-OmniLog-Timestamp"], headers["X-OmniLog-Signature"])
```

## Genişletme

Her iki örnek de çekirdek dosyalara dokunmaz: yeni bir modül yazılır ve `plugins:` listesine eklenir.
Factory'ler somut sınıfları değil kayıtları (`Registry`) kullanır. Çalışan kodları
[examples/plugins/](examples/plugins/) altında, testleri [tests/unit/test_plugins.py](tests/unit/test_plugins.py) içinde.

### Yeni bir format: Logfmt

1. `LogParser`'dan türeyen bir sınıf yazın ve `@register_parser` ile kaydedin. Ortak normalizasyon
   (`build_event`: zaman damgası, seviye, eksik alan etiketleri) hazırdır.

   ```python
   # mycompany/omnilog_logfmt.py
   import re
   from omnilog.core.models import LogEvent
   from omnilog.parsers import LogParser, ParseError, register_parser

   _PAIR = re.compile(r'([\w.\-/]+)=("(?:[^"\\]|\\.)*"|\S*)')

   @register_parser("logfmt")
   class LogfmtParseStrategy(LogParser):
       content_types = ("text/logfmt",)        # Content-Type ile otomatik eşleşme

       def parse(self, raw: bytes | str) -> LogEvent:
           text = self.decode(raw).strip()
           pairs = {k: v.strip('"') for k, v in _PAIR.findall(text)}
           if not pairs:
               raise ParseError("logfmt değil")   # factory otomatik algılama → RawTextParser'a düşer
           return self.build_event(raw=text, timestamp=pairs.pop("ts", None),
                                   level=pairs.pop("level", None), message=pairs.pop("msg", None),
                                   attributes=pairs)

       @classmethod
       def sniff(cls, text: str) -> float:      # isteğe bağlı: otomatik algılamaya katıl
           return 0.6 if "level=" in text and "=" in text else 0.0
   ```

2. Yapılandırmaya ekleyin:

   ```yaml
   plugins: [mycompany.omnilog_logfmt]
   sources:
     - id: go-service
       format: logfmt
   ```

### Yeni bir kanal: Microsoft Teams

1. `Notifier`'dan türeyen bir sınıf ve `@register_notifier` ile kaydedilen bir fabrika fonksiyonu
   yazın. Yeniden deneme, zaman aşımı, DLQ, cooldown ve yönlendirme otomatik olarak gelir; notifier
   yalnızca tek bir gönderim denemesinden sorumludur.

   ```python
   # mycompany/omnilog_teams.py
   from pydantic import BaseModel, SecretStr
   from omnilog.core.interfaces import Notifier
   from omnilog.notifiers import NotifierContext, register_notifier
   from omnilog.notifiers.base import raise_for_response   # 429/5xx → retry, diğer 4xx → DLQ
   from omnilog.notifiers.formatting import summary_lines, title

   class TeamsOptions(BaseModel):
       webhook_url: SecretStr

   class TeamsNotifier(Notifier):
       def __init__(self, options: TeamsOptions, ctx: NotifierContext) -> None:
           self._url, self._http = options.webhook_url, ctx.http

       async def send(self, alert) -> None:
           card = {"type": "message", "attachments": [{
               "contentType": "application/vnd.microsoft.card.adaptive",
               "content": {"type": "AdaptiveCard", "version": "1.4", "body": [
                   {"type": "TextBlock", "weight": "Bolder", "text": title(alert)},
                   {"type": "TextBlock", "wrap": True, "text": "\n\n".join(summary_lines(alert))}]}}]}
           raise_for_response(await self._http.post(self._url.get_secret_value(), json=card), "teams")

   @register_notifier("teams")
   def build_teams(options, ctx: NotifierContext) -> Notifier:
       return TeamsNotifier(TeamsOptions.model_validate(dict(options)), ctx)
   ```

2. Yapılandırma:

   ```yaml
   plugins: [mycompany.omnilog_teams]
   alerts:
     channels:
       teams: { webhook_url: ${TEAMS_WEBHOOK_URL} }
     routes:
       - { severity: CRITICAL, channels: [slack, teams] }
   ```

Aynı türden iki kanal gerekiyorsa `type` alanı kullanılır:
`ops-hook: { type: webhook, url: ${OPS_URL}, secret: ${OPS_SECRET} }`.

Aynı yaklaşım işlemciler (`@register_processor`), dedektörler (`@register_detector`) ve GeoIP
sağlayıcıları (`geoip: {provider: "paket.modul:Sinif"}`) için de geçerlidir.

## Testler ve kalite

```powershell
pytest --cov                 # 175 test, kapsam eşiği %85 (pyproject.toml)
mypy                         # --strict
python -m scripts.benchmark --events 50000
```

Kapsanan senaryolar: her parser için geçerli/bozuk/eksik alanlı girdiler; iç içe JSON, URL query
string ve çok satırlı stack trace içinde maskeleme; eşik aşımı ve cooldown boyunca tekrar uyarı
gitmemesi; httpx mock ile zaman aşımı ve üstel geri çekilmeli yeniden deneme; gerçek UDP/TCP syslog
soketi; uçtan uca "log üret → anomali → sahte alıcıya imzalı webhook" ve "alıcı çökük → DLQ".

## Performans

`scripts/benchmark.py`, HTTP katmanı dışındaki yolu (parse + filter + mask + enrich + iki dedektör)
tek bir asyncio döngüsünde sürer. Geliştirme makinesinde (Windows, Python 3.13) 50.000 karışık olay
(JSON/CSV/syslog, %5'i hassas veri içeren) için 5.700–6.000 olay/sn ölçüldü. Maliyetin büyük kısmı
maskelemedir (`message` + iç içe `attributes` + `raw` üç kez taranır). Daha fazla verim için:
`mask_raw: false` (ham kaydı saklamıyorsanız), daha az maske kuralı ya da `ingest.workers` yerine
birden fazla OmniLog süreci.

## Proje yapısı

```
omnilog/
  core/           LogEvent, AnomalyEvent, EventBus, arayüzler, Registry
  parsers/        ParserFactory + JSON/CSV/Syslog/Raw stratejileri
  pipeline/       Pipeline (CoR), filter/mask/enrich/anomaly işlemcileri, GeoIP
  anomaly/        ThresholdDetector, RateSpikeDetector
  notifiers/      AlertManager, ChannelWorker (retry/DLQ), Slack, e-posta, webhook
  ingest/         IngestService (kuyruk), FastAPI, syslog, dosya takibi
  config/         Pydantic şemaları, YAML + ortam değişkeni yükleyici
  observability/  Prometheus metrikleri, JSON iç loglama, panelin canlı durumu (ActivityStore)
  ui/             Panel API'si (/api/*, SSE) ve statik dosyalar (index.html, app.css, app.js)
  app.py          Composition root
tests/  unit/ integration/ fixtures/
examples/  log_generator.py, mock_receiver.py, plugins/ (logfmt, teams)
scripts/   benchmark.py
```
