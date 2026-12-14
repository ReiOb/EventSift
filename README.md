# EventSift

Rīks, kas automātiski **grupē video (un neobligāti arī foto) pa notikumiem** (pēc laika, ierīces un GPS) un **novērtē katra kadra lietderību (0–100)**, lai ātri atlasītu labāko materiālu montāžai.  
Bakalaura darbs: *„Notikumos balstīta video materiāla organizēšanas un kvalitātes filtrēšanas rīka izstrāde”* (angl. *Development of an Event-Based Video Organization and Quality Filtering Tool*).

## Projekta struktūra

```
EventSift/
├─ run_gui.bat                # Ātrā palaišana Windows vidē (automātiski izveido .venv)
├─ config.yaml                # Vērtēšanas svari, laika sprīdis, formāti, burst sliekšņi
├─ requirements.txt
├─ pytest.ini
├─ event_sift/                # Programmas kodols
│  ├─ models.py               # VideoMetadata, SubScores, VideoItem, Event
│  ├─ config.py               # config.yaml ielāde, validācija, svaru saglabāšana
│  ├─ scanner.py              # Rekursīva failu meklēšana
│  ├─ metadata.py             # ffprobe + AVCHD (.MTS) SEI MDPM + faila nosaukuma laiks
│  ├─ photo.py                # Foto EXIF/GPS, asums, HEIC, 64 bitu dHash sēriju (burst) dublikāti
│  ├─ scoring.py              # Apakšvērtējumi, kopējais vērtējums, hibrīda kadru analīze (OpenCV / FFmpeg)
│  ├─ grouping.py             # Laika sprīdis / DBSCAN, ierīce, GPS, Latvijas vietu nosaukumu ieteikumi
│  ├─ filtering.py            # Filtri un kārtošana
│  ├─ comparison.py           # Salīdzināšana ar manuālo atlasi (precision / recall / F1)
│  ├─ organizer.py            # Gads/Notikums_nr_datums; dry-run / copy / move
│  ├─ exporter.py             # CSV un JSON eksports montāžai
│  ├─ cache.py                # SQLite starprezultātu kešs
│  ├─ pipeline.py             # Paralēlā analīzes plūsma
│  ├─ cli.py                  # Komandrindas saskarne
│  └─ gui.py                  # PySide6 grafiskā saskarne (tabula, priekšskatījums, svari, statistika)
├─ research/                  # Pētnieciskie skripti bakalaura darbam
│  ├─ evaluate.py             # ARI, pāru precision/recall, Spearman ρ, sliekšņu līknes un grafiki
│  ├─ run_experiment.py       # Pilna arhīva eksperimenta palaišanas skripts
│  └─ templates/              # ground_truth.csv un time_log.csv šabloni
├─ tests/                     # Automātiskie testi (pytest – 41 tests)
└─ docs/                      # GUI priekšskatījuma ekrānšāviņi
```

Grupēšanas, vērtēšanas, filtrēšanas un salīdzināšanas loģika ir pilnībā atdalīta no UI un nosegta ar vienībtestiem.

## Instalācija (Windows 10/11)

1. **Python 3.10+**: https://www.python.org/downloads/ → instalētājā atķeksē **„Add python.exe to PATH”**.
2. **FFmpeg** *(video analīzei; foto režīmā nav obligāts)*: lejupielādē „release essentials” no https://www.gyan.dev/ffmpeg/builds/ , izpako uz `C:\ffmpeg` un pievieno `C:\ffmpeg\bin` sistēmas `PATH` (pārbaude jaunā terminālī: `ffprobe -version`), vai norādi ceļu `config.yaml` → `ffprobe_path`.
3. **Ātrā palaišana Windows testētājiem:** lejupielādē un **izpako** projektu parastā mapē (piem., `C:\EventSift`), tad veic dubultklikšķi uz **`run_gui.bat`** (tas automātiski atradīs Python, izveidos `.venv`, uzinstalēs bibliotēkas un atvērs GUI).

Manuāli terminālī:
```powershell
git clone https://github.com/ReiOb/EventSift.git
cd EventSift
python -m venv .venv
.venv\Scripts\Activate.ps1      # ja bloķē: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt
python -m event_sift.gui
```

**Linux:** `sudo apt install python3-venv ffmpeg`, `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`.  
**Testu pārbaude:** `python -m pytest`

## Lietošana (CLI)

```powershell
# Video saraksts ar vērtējumiem (30 min sprīdis)
python -m event_sift list "D:\Video" --gap 30

# Tikai labākie (≥60), kārtoti pēc vērtējuma, eksports DaVinci Resolve / Premiere
python -m event_sift list "D:\Video" --min-score 60 --sort score --desc --csv out.csv --json out.json

# Notikumu nosaukumu ieteikumi no datuma/GPS, augsts jutīgums, DBSCAN alternatīva
python -m event_sift list "D:\Video" --sensitivity high --use-gps --suggest-names
python -m event_sift list "D:\Video" --method dbscan --gap 20

# Foto un jauktā režīma lietošana (ar sērijveida dublikātu paslēpšanu)
python -m event_sift list "D:\Atvalinajums" --media both --hide-burst-duplicates --min-score 60
python -m event_sift list "D:\Foto" --media photo --sort score --desc

# Mapju struktūra (Gads/Notikums_nr_datums): pēc noklusējuma drošais DRY-RUN
python -m event_sift organize "D:\Video" --dest "D:\Sakartots"
python -m event_sift organize "D:\Video" --dest "D:\Sakartots" --mode copy --min-score 50 --rename
python -m event_sift organize "D:\Video" --dest "D:\Sakartots" --mode move
```

Kešs (`.eventsift_cache.sqlite`) paātrina atkārtotu analīzi; vērtējuma svaru maiņa kešu neinvalidē.

## Vērtēšanas kritēriji (0–100)

| Kritērijs | Noklusējuma svars | Kā aprēķina |
|---|---|---|
| **Asums** (`sharpness`) | 30% | Laplacian variance mediāna (kadrs samazināts līdz 480 px), logaritmiska skala |
| **Tehniskais** (`technical`) | 25% | Video: izšķirtspēja pret 1080p (60%) + bitreits pret 8 Mb/s (40%). Foto: megapikseļi pret 12 MP |
| **Kustība** (`motion`) | 20% | Tikai video: vidējā kadru starpība ~1 kadrs/s (trapece — pārāk statisks vai haotisks = zems) |
| **Garums** (`duration`) | 15% | Tikai video: <3 s ļoti zems; ideāls 6–60 s = 100; >60 s pakāpeniski krīt |
| **Ekspozīcija** (`exposure`) | 10% | Vidējais spilgtums (pārāk tumšs/pārgaismots = zems); var izslēgt (`use_exposure: false`) |

*Fotoattēliem `Garums` un `Kustība` netiek vērtēti, un pārējie svari automātiski pārnormējas uz 100%. Līdzīgas sērijveida (burst) bildes (≤ 45 s, `dHash` ≤ 10 biti) tiek sagrupētas, izceļot asāko kadru (★).*

## Grafiskā saskarne (PySide6)

```powershell
python -m event_sift.gui
```
- **Mediju režīms:** `Tikai video` (noklusējums), `Video + Foto` vai `Tikai foto` (`.jpg`, `.jpeg`, `.png`, `.webp`, `.heic`).
- **Tabula un filtri:** krāsu kodēti vērtējumi, kārtošana, filtri pēc vērtējuma, notikuma, ierīces, tipa un sēriju dublikātiem.
- **Priekšskatījums un notikumu nosaukumi:** hibrīds video/foto sīktēls (OpenCV / `ffmpeg -ss` / `Pillow+HEIF`), bezsaistes Latvijas GPS vietu nosaukumu ieteikumi un tieša pārsaukšana.
- **Reāllaika svaru slīdņi:** acumirklīga pārrēķināšana bez kadru pārlasīšanas un saglabāšana `config.yaml`.
- **Statistika un salīdzināšana:** iebūvēts grafiku panelis (`Statistika…`) un manuālās atlases `Precision / Recall / F1` novērtēšana (`Precision / Recall…`).

![EventSift GUI](docs/gui_preview.png)
![EventSift Precision / Recall salīdzināšana](docs/gui_comparison_preview.png)

## Novērtēšana bakalaura pētnieciskajai daļai

```powershell
# Grupēšanas (ARI, pāru precision/recall/F1), Spearman korelācijas un atlases sliekšņa analīze
python research/evaluate.py "D:\Video" ground_truth.csv --out results --min-score 60 --manual-min 4 --sweep-gaps 5,10,20,30,60,120

# Manuālās atlases laika salīdzinājums pret EventSift lietošanu
python research/evaluate.py --time-log research/templates/time_log.csv --out results
```
Šabloni atrodas mapē `research/templates/`. Laika mērījumiem neizmanto kešu (noklusējumā izslēgts).

## Formātu atbalsts un zināmie ierobežojumi

- **Hibrīdā kadru analīze (`analysis.backend: auto`):** `.mp4`/`.mov` failiem lieto ātro OpenCV meklēšanu, bet `.mts`/`.m2ts`/`.ts`/`.avi`/`.mkv` — secīgu/logu `ffmpeg` dekodēšanu ar `yadif=0:-1:1` rindpārlēces noņemšanu.
- **Laika zīmogu atgūšana:** konteinera `creation_time` → AVCHD H.264 SEI `MDPM` (`.mts`/`.m2ts`) / EXIF `DateTimeOriginal` (foto) → datums faila nosaukumā (WhatsApp, `VID_YYYYMMDD_HHMMSS`) → faila `mtime`.
- Dažādu kameru pulksteņu nobīdes (piem., izlādējusies kameras baterija un datums `2013-01-01`) ietekmē laika grupēšanu; statistikas panelis par to automātiski brīdina.
- Asums un kustība ir heiristikas (asumu ietekmē ainas tekstūra un sekls asuma dziļums; kustība neatšķir kameras trīcēšanu no objekta kustības).
