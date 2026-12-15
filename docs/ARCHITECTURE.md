# OmniLog — Mimari Özeti

## Bileşen diyagramı

```mermaid
flowchart LR
    subgraph Ingest["ingest/"]
        HTTP["FastAPI<br/>POST /ingest<br/>GET /health /metrics"]
        SYS["Syslog UDP/TCP :5514"]
        TAIL["FileTailer (opsiyonel)"]
    end

    Q[["asyncio.Queue (sınırlı)<br/>dolarsa → 429 + metrik"]]

    subgraph Core["IngestService worker'ları"]
        PF["ParserFactory<br/>(Factory Method + registry)"]
        subgraph Strategies["parsers/ (Strategy)"]
            J[JsonParseStrategy]
            C[CsvParseStrategy]
            S[SyslogParseStrategy]
            R[RawTextParser]
        end
        subgraph Pipeline["pipeline/ (Chain of Responsibility)"]
            F[FilterProcessor] --> M[MaskingProcessor] --> E[EnrichmentProcessor] --> A[AnomalyDetectionProcessor]
        end
    end

    subgraph Anom["anomaly/ (Strategy)"]
        TD[ThresholdDetector]
        RS[RateSpikeDetector]
    end

    BUS(("EventBus<br/>(Observer / Pub-Sub)"))

    subgraph Alerts["notifiers/"]
        AM["AlertManager<br/>cooldown + tekilleştirme + yönlendirme"]
        W1["ChannelWorker: slack"]
        W2["ChannelWorker: email"]
        W3["ChannelWorker: webhook"]
        DLQ[("Dead-letter kuyruğu")]
    end

    ACT["ActivityStore<br/>(panelin bellek sınırlı canlı durumu)"]
    UI["/ui/ panel + /api/* (SSE)"]

    HTTP --> Q
    SYS --> Q
    TAIL --> Q
    Q --> PF --> Strategies --> F
    A --> TD & RS
    A -- anomaly.detected --> BUS
    Pipeline -- log.processed / pipeline.error --> BUS
    BUS --> AM -- alert.routed --> BUS
    BUS --> W1 & W2 & W3
    W1 & W2 & W3 -. 5 deneme ya da devre açık .-> DLQ
    W1 & W2 & W3 -- alert.delivered --> BUS
    AM -- alert.suppressed --> BUS
    BUS --> ACT --> UI
```

## Veri akışı

1. **Ingest**: HTTP (tekli / JSON dizi / NDJSON), syslog (UDP+TCP, RFC 6587 çerçeveleme) veya
   dosya takibi ham kaydı `(source_id, raw, content_type, transport)` olarak sınırlı
   `asyncio.Queue`'ya koyar. Kuyruk doluysa HTTP **429** döner (toplu istekte "ya hepsi ya hiçbiri"),
   UDP paketi düşer; ikisi de `omnilog_events_dropped_total{reason="queue_full"}` metriğine yazılır.
2. **Ayrıştırma**: Worker, `ParserFactory`'den kaynağa uygun parser'ı ister. Çözümleme sırası:
   kaynak yapılandırması → Content-Type → transport/port (syslog) → otomatik algılama (`sniff`) →
   `RawTextParser` (`parse_error=True`). Factory asla istisna fırlatmaz.
3. **Öz-döngü koruması**: `omnilog*` önekli kaynaklar ve `omnilog_internal: true` işaretli kayıtlar
   (OmniLog'un kendi JSON logları) düşürülür.
4. **Pipeline**: YAML'daki sıraya göre kurulan işlemciler. Bir adım hata verirse olay
   `processing_errors` ile devam eder (fail-open) ya da düşürülür (fail-closed). Maskeleme adımı
   "kritik"tir: çökerse olayın metin alanları tamamen karartılır, hassas veri asla sızmaz.
5. **Anomali**: Dedektörler kaynak/servis başına sınırlı bellekli pencereler tutar ve
   `AnomalyEvent` üretir → `anomaly.detected`.
6. **Uyarı**: `AlertManager` (tür+kaynak) bazında cooldown uygular, önem derecesine göre kanal seçer
   ve `alert.routed` yayınlar. Her kanal kendi kuyruğu ve worker'ı olan bir abonedir. Asıl kanal
   (Slack, e-posta, webhook) yalnızca tek bir gönderim dener; üstüne katmanlar giydirilir:
   `Yeniden deneme( Devre kesici( Zaman aşımı( kanal ) ) )`. Yeniden deneme üstel geri çekilmelidir
   (en fazla 5). Devre kesici art arda hatalardan sonra kanalı bir süre dinlendirir; o sırada uyarılar
   denenmeden DLQ'ya gider. Her teslim sonucu `alert.delivered`, cooldown'a takılan uyarı
   `alert.suppressed` olarak yayınlanır.
7. **Panel**: `ActivityStore` de yalnızca bir abonedir: işlenmiş (maskelenmiş) son olayları,
   anomalilerin yaşam döngüsünü ve saniyelik hız serisini sınırlı bellekte tutar. Canlı akış
   istemcilerinin her birinin kendi sınırlı tamponu vardır; yavaş bir tarayıcı hattı yavaşlatamaz,
   yalnızca kendi tamponundaki en eski olayları kaybeder (`missed`).

## Desen haritası

| Desen | Yer | Neden |
|---|---|---|
| Factory Method + Registry | `parsers/factory.py`, `parsers/registry.py` | Yeni format eklemek için factory'ye dokunmadan `@register_parser` |
| Strategy | `parsers/*_parser.py`, `anomaly/*.py` | Aynı arayüz (`LogParser`, `AnomalyDetector`), değiştirilebilir algoritmalar |
| Chain of Responsibility | `pipeline/chain.py` | Sırası YAML'dan gelen, birbirinden bağımsız adımlar |
| Observer / Pub-Sub | `core/bus.py`, `notifiers/delivery.py` | Kanallar birbirinden habersiz aboneler; biri çökse diğerleri çalışır |
| Decorator | `notifiers/decorators.py` | Zaman aşımı, yeniden deneme ve devre kesici aynı `Notifier` arayüzünü uygulayan katmanlar; kanal sınıfları bunlardan habersiz |
| State | `notifiers/circuit.py` | Devre kesicinin kapalı / açık / yarı açık davranışı ayrı sınıflarda; geçişlere durumlar kendisi karar verir |
| Composition Root | `app.py` | Tüm bağımlılıklar tek yerde kurulur; testlerde saat, rng, HTTP istemcisi enjekte edilir |

## Varsayımlar

1. **Zaman**: Anomali pencereleri olay zaman damgasına değil *işleme zamanına* (monotonic saat)
   göre tutulur. Geç gelen/yeniden oynatılan loglar sahte alarm üretmez.
2. **Örnekleme ve `min_level`**: `sample` içinde adı geçen seviyeler `min_level` altında olsa bile o
   oranda kabul edilir. (Örnekteki `min_level: INFO` + `sample: {DEBUG: 0.1}` aksi halde anlamsız olurdu.)
3. **`token` maske kuralı** bir takma addır: `token`, `api_key`, `authorization` kurallarını birlikte
   açar. `phone` yalnızca listede varsa uygulanır. `rules` verilmezse tüm kurallar açıktır.
4. **`partial` mod** kimlik bilgisi türündeki kurallarda (parola, token, API anahtarı, Authorization)
   güvenlik gereği `full` davranır; son 4 hane yalnızca kart/IBAN/TCKN/telefon/e-postada gösterilir.
5. **Hash modu**: `sha256:<ilk 16 hex>`; düşük entropili değerlere (kart no) karşı
   `OMNILOG_HASH_SALT` ortam değişkeniyle tuz eklenebilir.
6. **Gizli değerler**: `secret`, `password`, `webhook_url`, `token`, `api_key` adlı yapılandırma
   alanları YAML'da düz metin olamaz, yalnızca `${ENV}` referansı kabul edilir. Tanımsız ortam
   değişkeni yükleme hatasıdır; `${VAR:-varsayılan}` ile isteğe bağlı yapılabilir.
7. **Önem derecesi**: `ThresholdDetector` varsayılan `CRITICAL`, `RateSpikeDetector` varsayılan
   `WARNING` üretir; ikisi de yapılandırılabilir. Hiçbir rotayla eşleşmeyen uyarı gönderilmez,
   `omnilog_alerts_unrouted_total` sayılır.
8. **Cooldown yükseltmesi**: Aynı (tür+kaynak) için cooldown içindeyken daha *yüksek* önemde bir
   anomali gelirse susturulmaz (WARNING → CRITICAL yükselmesi kaçırılmaz).
9. **Dedektör tekrar tetiklenmesi**: Eşik dedektörü bir kez tetiklendikten sonra koşul ortadan
   kalkana kadar yeni anomali üretmez; cooldown ikinci savunma hattıdır.
10. **Seviye normalizasyonu**: 0–7 arası tamsayılar syslog severity, 10/20/30/40/50 Python logging
    seviyeleri olarak yorumlanır.
11. **HTTP gövdesi**: `text/plain`/`text/csv`/NDJSON satır satır bölünür. Çok satırlı kayıtlar
    (stack trace) için JSON gövde kullanılmalıdır.

## Kanal teslimatı: Decorator + State

```mermaid
stateDiagram-v2
    [*] --> Kapalı
    Kapalı --> Açık: art arda failure_threshold yeniden denenebilir hata
    Açık --> YarıAçık: reset_seconds doldu (ilk gönderim deneme olur)
    YarıAçık --> Kapalı: deneme başarılı (ya da 4xx: kanal ayakta)
    YarıAçık --> Açık: deneme başarısız
```

* **Katman sırası sabittir** (`build_delivery_stack`). Zaman aşımı en içte olduğu için takılan istek
  devre kesiciye hata olarak görünür. Devre kesici yeniden denemenin içinde olduğu için devre bir
  uyarının denemeleri sırasında açılırsa kalan denemeler beklenmeden kesilir (`CircuitOpenError`
  yeniden denenemez). Sırayı yapılandırmaya açmadım: yanlış sıra (ör. zaman aşımının yeniden
  denemeyi sarması) sessizce yanlış davranış üretir.
* **Ne sayılır?** Yalnızca yeniden denenebilir hatalar (zaman aşımı, ağ, 429, 5xx). HTTP 400 gibi
  hatalar kanalın ayakta olduğunu gösterir, devreyi açmaz.
* **Yarı açık durumda** tek bir deneme gönderimi yapılır; o sürerken gelen diğer uyarılar beklemeden
  reddedilir. Kanal başına tek worker olduğu için bu normalde yaşanmaz, ama koruma vardır.
* **Gözlem**: `omnilog_circuit_state{channel}` (0/1/2) ve `omnilog_circuit_transitions_total`
  metrikleri; panelde Genel bakış → *Bildirim kanalları* ve Yapılandırma sayfasındaki katman zinciri.
