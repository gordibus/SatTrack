# SatRX web app

Interface web à côté du TUI. Elle ne modifie rien dans `src/` : le backend importe
le paquet `satrx` en lecture seule.

- `backend/` : FastAPI (`main.py`), sur http://127.0.0.1:8000
  - `GET /api/status` : état de la monture EXOS-II, du HackRF, du RTL-SDR et de la station
  - `WS /ws/status` : le même état, poussé en direct (monture toutes les 5 s, SDR toutes les 15 s)
- `frontend/` : Vite + React + TypeScript, sur http://127.0.0.1:5173 (relaie `/api` et `/ws` vers le backend)

## Lancer

```powershell
powershell -ExecutionPolicy Bypass -File webapp\start.ps1
```

ou à la main :

```powershell
.venv\Scripts\python -m pip install -r webapp\backend\requirements.txt   # une seule fois
.venv\Scripts\python -m uvicorn main:app --app-dir webapp/backend --port 8000
cd webapp\frontend; npm install; npm run dev
```

## Ce que le dashboard fait sur le matériel

Il ne fait que lire. Pour la monture : ouverture de COM3, requête GET_SITE (0x1F), lecture
d'un rapport de position, fermeture. Aucun mouvement, aucune trame de lieu ou d'heure.
Si le TUI tient déjà le port (capture en cours), la monture apparaît « Port occupé ».

## Pages

| Espace / onglet | Backend | Ce qui se passe |
|---|---|---|
| Dashboard | `main.py`, `drivers.py`, `mount_control.py` | état monture / HackRF / pilotes USB, manette |
| Passages | `passes_api.py` | passages 24 h, géostationnaires, catégories, favoris, planifier |
| Planifié | `capture_api.py` | file `data/scheduled_tasks.json`, annuler, lancer maintenant, déclenchement auto |
| En cours | `capture_api.py` | hackrf_transfer + suivi monture (GOTO 5 s), Doppler, puissance, journal |
| Décodage | `files_api.py` | `scripts/decode_lrpt.py` dans un processus, étapes et images |
| GPS | `gnss_api.py` + `src/satrx/gnss` | capture de quelques secondes sur 1575,42 MHz, corrélation avec le code de chaque satellite GPS visible (10 ms cohérentes), carte du ciel, Doppler mesuré / prévu, erreur du HackRF en ppm |
| Sécurité | `files_api.py` | entropie globale et par bloc, constats B8 |
| Archives | `files_api.py` | enregistrements, images, rapport HTML |
| Config | `config_api.py`, `antennas_api.py` + `src/satrx/antenna/profiles.py` | `data/config.json` validé avant écriture ; antennes et antenne branchée (`data/antennas.json`) : les passages hors de sa bande sont signalés |
| Suivi d'avions | `adsb_service.py` + `src/satrx/adsb` | ADS-B 1090 MHz au HackRF |
| Écoute radio | `radio_service.py` + `src/satrx/radio` | AM (aviation), FM étroite, radio FM avec RDS (nom, texte, type ; noms mémorisés dans `data/rds_names.json`) ; son en direct (`/ws/radio`), réduction de bruit, scanner de bandes (FM, aviation, 2 m, marine, 70 cm, PMR446, plage libre) ; fréquences par jeux `data/frequencies/*.json` (CDG fourni, les tiens créés / importés / exportés), choix selon la phase de vol ; enregistrement audio à la demande en WAV (`data/recordings/`) |

Le backend déclenche lui-même les captures planifiées (monture pré-positionnée 2 min avant).
Ne pas lancer le dashboard du TUI en même temps : il déclencherait les mêmes tâches.
