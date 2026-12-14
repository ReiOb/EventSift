# Video-sorteris

Rīks, kas automātiski **grupē video pa notikumiem** (pēc laika, neobligāti ierīces un GPS) un **novērtē katra video lietderību (0–100)**, lai ātri atlasītu labākos kadrus montāžai.
Bakalaura darbs: „Notikumos balstīta video materiāla organizēšanas un kvalitātes filtrēšanas rīka izstrāde".

## Plāns un struktūra

```
video-sorter/
├─ config.yaml            # svari, sprīdis, ideālais garums u.c.
├─ requirements.txt
├─ pytest.ini
├─ evaluate.py            # novērtēšana bakalaura darbam
├─ templates/             # ground_truth.csv, time_log.csv šabloni
├─ video_sorter/
│  ├─ models.py           # VideoMetadata, SubScores, VideoItem, Event
│  ├─ config.py           # config.yaml ielāde + validācija
│  ├─ scanner.py          # rekursīva failu meklēšana
│  ├─ metadata.py         # ffprobe + AVCHD (.MTS) SEI MDPM + faila nosaukuma laiks
│  ├─ scoring.py          # apakšvērtējumi, kopējais vērtējums, kadru analīze (OpenCV / FFmpeg)
│  ├─ photo.py            # foto: EXIF/GPS, asums, dHash sēriju (burst) dublikāti, HEIC
│  ├─ grouping.py         # laika sprīdis / DBSCAN, ierīce, GPS, nosaukumu ieteikumi
│  ├─ filtering.py        # filtri un kārtošana
│  ├─ comparison.py       # salīdzināšana ar manuālo atlasi (precision / recall / F1)
│  ├─ organizer.py        # Gads/Notikums_nr_datums; dry-run/copy/move
│  ├─ exporter.py         # CSV, JSON
│  ├─ cache.py            # SQLite kešs
│  ├─ pipeline.py         # visa analīzes plūsma
│  ├─ cli.py              # komandrinda
│  └─ gui.py              # PySide6 GUI (tabula, priekšskatījums, svari, salīdzināšana)
└─ tests/                 # pytest (39 testi)
```

Loģika (`grouping`, `scoring`, `filtering`, `organizer`, `exporter`) nav atkarīga no UI.

## Foto atbalsts (neobligāts)

Papildus video rīks spēj vērtēt un grupēt **fotoattēlus** (`.jpg`, `.jpeg`, `.png`, `.webp`, `.heic`, `.heif`):

- **Režīms:** `config.yaml` → `media_mode: video | both | photo` (noklusējums `video`); CLI `--media both`; GUI nolaidējamā izvēlē „Tikai video / Video + Foto / Tikai foto”. Foto režīmā `ffprobe` nav vajadzīgs.
- **Metadati:** uzņemšanas laiks (EXIF `DateTimeOriginal`), ierīce (Make/Model), izšķirtspēja (MP, ar EXIF orientāciju) un GPS. Foto un video vienā pasākumā automātiski nokļūst vienā notikumā.
- **Vērtējums:** tehniskā daļa (megapikseļi pret `photo_technical.ref_megapixels`), asums (Laplacian variance) un ekspozīcija; video kritēriji (garums, kustība) foto netiek vērtēti, un svari tiek pārnormēti.
- **Sērijveida (burst) foto:** līdzīgi foto (laika sprīdis ≤ 45 s un 64 bitu `dHash` atšķirība ≤ 10 biti) tiek apvienoti sērijā, asākais/labākais atzīmēts ar ★, pārējie ir dublikāti. Filtrs `--hide-burst-duplicates` (GUI: „Bez sēriju dubl.”) paslēpj dublikātus.
- **Piemēri:**
  ```powershell
  python -m video_sorter list "D:\Atvaļinājums" --media both --hide-burst-duplicates --min-score 60
  python -m video_sorter list "D:\Foto" --media photo --sort score --desc
  ```

## Instalācija (Windows 10/11)

1. **Python 3.10+**: https://www.python.org/downloads/ → instalētājā atķeksē **„Add python.exe to PATH"**. Pārbaude: `python --version`.
2. **FFmpeg**: lejupielādē „release essentials" no https://www.gyan.dev/ffmpeg/builds/ , izpako uz `C:\ffmpeg`, pievieno `C:\ffmpeg\bin` PATH
   (Start → „Edit the system environment variables" → Environment Variables → Path → New). Atver **jaunu** termināli un pārbaudi:
   ```
   ffprobe -version
   ```
   Ja nevēlies mainīt PATH, norādi ceļu `config.yaml` → `ffprobe_path: "C:/ffmpeg/bin/ffprobe.exe"`.
3. **Ātrā palaišana Windows testētājiem:** dubultklikšķis uz `run_gui.bat` (tas automātiski izveidos `.venv`, uzinstalēs bibliotēkas un atvērs GUI), vai manuāli terminālī:
   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1      # ja bloķē: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
   pip install -r requirements.txt
   python -m video_sorter.gui
   ```
4. Pārbaude: `python -m pytest`

**Linux:** `sudo apt install python3-venv ffmpeg`, `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`.

**VS Code:** paplašinājumi *Python* un *Pylance*; `Ctrl+Shift+P` → *Python: Select Interpreter* → `.venv`; testi: *Testing* panelis (pytest).

## Lietošana

```powershell
# Saraksts ar vērtējumiem, notikumi pēc 30 min sprīža
python -m video_sorter list "D:\Video" --gap 30

# Tikai labākie (≥60), kārtoti pēc vērtējuma, eksports montāžai
python -m video_sorter list "D:\Video" --min-score 60 --sort score --desc --csv out.csv --json out.json

# Filtri: notikums, ierīce; augsts jutīgums; GPS/ierīce + automātiski nosaukumu ieteikumi
python -m video_sorter list "D:\Video" --event 2 --device sony
python -m video_sorter list "D:\Video" --sensitivity high --use-gps --suggest-names

# DBSCAN alternatīva
python -m video_sorter list "D:\Video" --method dbscan --gap 20

# Mapju struktūra: pēc noklusējuma DRY-RUN (nekas netiek mainīts)
python -m video_sorter organize "D:\Video" --dest "D:\Sakartots"
python -m video_sorter organize "D:\Video" --dest "D:\Sakartots" --mode copy --min-score 50 --rename
python -m video_sorter organize "D:\Video" --dest "D:\Sakartots" --mode move
```

Rezultāts: `D:\Sakartots\2024\Notikums_01_2024-05-01\fails.mp4`.
Ja konsolē redzami jautājuma zīmes, palaid `chcp 65001`.
Kešs (`.video_sorter_cache.sqlite`) paātrina atkārtotu analīzi; svaru maiņa kešu neinvalidē, `analysis` iestatījumu maiņa – invalidē kadru statistiku.

### Vērtējuma izskaidrojums
Kolonnas `Teh / Gar / Kust / Asum / Eksp` ir apakšvērtējumi (0–100). Kopējais = svērtais vidējais (svari `config.yaml`); ja rādītājs nav pieejams vai izslēgts (`use_exposure: false`), tas tiek izlaists un svari pārnormēti.

| Rādītājs | Kā aprēķina |
|---|---|
| technical | izšķirtspēja pret 1080p un bitreits pret 8 Mb/s (svars `resolution_share`) |
| duration | <3 s strauji zems; ideāls 6–60 s; >60 s lineāri krīt, >300 s ~ 40/garums |
| motion | vidējā absolūtā kadru starpība ~1 kadrs/s; trapece (pārāk statisks vai haotisks = zems) |
| sharpness | Laplacian variance mediāna (kadrs samazināts līdz 480 px), logaritmiska skala |
| exposure | vidējais spilgtums; pārāk tumšs/gaišs = zems |

## Novērtēšana bakalaura darbam

1. Sagatavo `ground_truth.csv` (sk. `templates/ground_truth.csv`): `file,true_event,manual_score` (1–5).
2. ```powershell
   python evaluate.py "D:\Video" ground_truth.csv --out results --min-score 60 --manual-min 4 --sweep-gaps 5,10,20,30,60,120
   ```
   Iegūsti: `metrics.csv` (ARI, pāru precision/recall/F1, Spearman ρ, atlases precision/recall/F1 un optimālais slieksnis, laiki), `per_video.csv`, `gap_sweep.csv`, `selection_threshold_sweep.csv`, grafikus `score_vs_manual.png`, `gap_sweep.png`, `selection_pr_curve.png`, `processing_time.png`.
3. **Manuālās atlases laiks pret rīku**: aizpildi `templates/time_log.csv` (katram scenārijam vairākas reizes: `manual` – ar hronometru atlasi pats, `tool` – rīka palaišana + rezultātu pārskatīšana), tad:
   ```powershell
   python evaluate.py --time-log templates/time_log.csv --out results
   ```
   → `time_comparison.csv/.png` (vidējais laiks, ietaupījums %, paātrinājums ×).

Laika mērījumiem **neizmanto kešu** (noklusējums evaluate.py – izslēgts).

## Testēšanas scenāriji ar saviem video

1. **Viens pasākums** (kāzas/koncerts vienā dienā): sagaidāms 1 notikums vai dažas loģiskas daļas. Pamēģini `--gap 15/30/60` un salīdzini ar `evaluate.py --sweep-gaps`.
2. **Vairākas dienas** (ceļojums): jābūt vismaz vienam notikumam dienā; pārbaudi, ka gadu/datumu mapes ir pareizas (`organize` dry-run).
3. **Vairākas kameras** (telefons + kamera vienā pasākumā): ar `--use-device` katra kamera atsevišķi; bez tā – kopā. Pārbaudi, vai kameru pulksteņi sakrīt (bieža problēma!).
4. **Slikta kvalitāte** (tumši, trīcoši, izplūduši, ļoti īsi klipi): pārbaudi, vai tie saņem zemu vērtējumu (`--sort score`) un salīdzini ar savu 1–5 vērtējumu.

## Zināmie ierobežojumi un formātu atbalsts

- **Hibrīdā kadru analīze (`analysis.backend: auto`)**: `.mp4`/`.mov` failiem izmanto ātru OpenCV kadru meklēšanu, bet transporta straumēm un vecākiem konteineriem (`.mts`, `.m2ts`, `.ts`, `.avi`, `.mkv`) – secīgu dekodēšanu caur `ffmpeg` ar automātisku rindpārlēces noņemšanu (`yadif=0:-1:1`), novēršot H.264 atsauces kadru kļūdas un `1080i` ķemmes artefaktus.
- **Laika zīmogu atgūšana**: ja konteinerā nav `creation_time`, rīks vispirms nolasa AVCHD H.264 SEI `MDPM` laika zīmogu (`.mts`/`.m2ts`) vai datumu no faila nosaukuma (piem., WhatsApp, `VID_YYYYMMDD_HHMMSS`), un tikai tad krīt atpakaļ uz faila `mtime`.
- Dažādu kameru pulksteņu nobīdes (piem., izlādējusies kameras baterija un noklusējuma datums `2013-01-01`) un laika joslas (`creation_time` UTC → pārvērš uz lokālo laiku).
- Asums/kustība ir heiristikas: kustība neatšķir kameras trīcēšanu no darbības; asumu ietekmē ainas saturs (piem., tīra debess vai sekls asuma dziļums).
- Apstrāde ir viena procesa; liela arhīva paātrināšanai var pievienot `ProcessPoolExecutor` paralēlismu.

## Idejas tālākai attīstībai
Sejas/skaņas (runa, mūzika) analīze, līdzīgu kadru dublikātu noteikšana, tiešsaistes OpenStreetMap reverse geocoding ārpus Latvijas, svaru automātiska regresijas kalibrēšana pēc manuālās atlases, EDL/FCPXML laika skalas eksports.

## GUI (PySide6)

```powershell
python -m video_sorter.gui
```
- **Galvenā tabula un filtri:** krāsu kodēti vērtējumi (zaļš ≥70, dzeltens ≥45, sarkans <45), kārtošana ar klikšķi uz jebkuras kolonnas, filtri pēc min. vērtējuma, notikuma un ierīces, jutīguma/sprīža maiņa bez atkārtotas analīzes.
- **Priekšskatījums:** vidējā kadra sīktēls (hibrīds OpenCV / `ffmpeg -ss`), pilni metadati un apakšvērtējumi.
- **Notikumu nosaukumu ieteikumi un pārsaukšana:** ķeksis `Ieteikt nosaukumus` automātiski veido nosaukumu no datuma, Latvijas svētkiem / diennakts laika un bezsaistes GPS vietu kataloga (piem., `Notikums_01_2024-07-12_Sigulda_Diena`), kā arī jebkuru notikumu var manuāli pārsaukt pirms eksporta vai organizēšanas.
- **Reāllaika vērtējuma svari:** 5 slīdņi (`Tehniskais`, `Garums`, `Kustība`, `Asums`, `Ekspozīcija`) + ekspozīcijas ieslēgšana/izslēgšana acumirklī pārrēķina visus vērtējumus bez kadru pārlasīšanas un ļauj saglabāt svarus `config.yaml`.
- **Salīdzināšana ar manuālo atlasi (`Precision / Recall…`):** kolonna `Manuāli` ļauj atzīmēt labākos kadrus tieši tabulā (vai ielādēt `ground_truth.csv`), aprēķināt `Precision`, `Recall`, `F1`, `TP/FP/FN/TN` un ar vienu klikšķi pielietot optimālo `Min. vērtējums` slieksni.

![GUI](docs/gui_preview.png)
![Precision / Recall salīdzināšana](docs/gui_comparison_preview.png)
