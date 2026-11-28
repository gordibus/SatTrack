# TODO_LIST.md - SatRX

> Aligne sur `Cahier_des_charges_PA_5SIJ.pdf`. [ ] a faire, [~] en cours, [x] fait (implementation reelle + tests verts, comparaison SatDump documentee pour `decode/`).

## Chaine principale (priorite MoSCoW)

- [x] MUST F1 - Acquisition IQ reelle via SDR (enregistrement) - commun - `src/satrx/acquisition/`
- [x] MUST F2 - Suivi orbital : prediction de passage + correction Doppler - Gordibus - `src/satrx/tracking/`
- [~] MUST F3 - Decodage LRPT (Meteor-M, 137 MHz) + reconstruction image meteo - Naywvi - `src/satrx/decode/`, `demod/`, `image/` (decision de symboles QPSK/OQPSK + synchro trame + Viterbi + Reed-Solomon (FEC complet) + degroupage CCSDS + infrastructure de decompression JPEG/DCT pretes ; **constantes reelles confirmees par recherche le 16/08** : ASM 0x1ACFFC1D, CADU 1024 octets, Viterbi K=7 (171,133 octal), RS(255,223) polynome primitif 0x187, symbol rate 72kBd, frequence 137.9MHz, mapping APID 65-70 → canaux MSU-MR ; assemblage MCU→image complet pret (`image/mcu.py`) ; deentrelacement Reed-Solomon profondeur 4 pret (`interleave_codewords`/`rs_decode_interleaved`, coherence verifiee avec la taille CADU : 4×255=1020 octets = 1024-4(ASM)) ; **tables de Huffman/quantification JPEG reelles trouvees et integrees** (source : decodeur LRPT open source artlav/meteor_decoder, tables standard JPEG ITU T.81 Annexe K, confirmees luminance DC/AC + table de quantification + formule d'echelle IJG) ; **derandomisation CCSDS ajoutee** (`decode/derandomize.py`, algorithme retrouve par recherche exhaustive et verifie contre le decodeur LRPT reel - periode 255 confirmee, chainon manquant identifie entre Viterbi et Reed-Solomon) ; entrelacement RS confirme correspondre exactement a l'algorithme du decodeur reel (pas de parametres I/J separes a trouver, resolu) ; **recouvrement de porteuse (Costas loop QPSK) fait et valide** (`demod/costas.py` - estimation grossiere puissance-4, PLL decision-dirigee, resolution d'ambiguite de phase via ASM ; 0 erreur sur banc de test synthetique bruite, applique au fichier reel de la 2e tentative sans trouver de trame verrouillee - signal probablement absent de cet enregistrement, tres probablement un artefact de fuite d'oscillateur local HackRF au lieu d'un vrai signal LRPT, cf. CONTEXT.md) ; **recouvrement de timing fait et valide** (`demod/timing_recovery.py` - estimation non-adaptative par maximisation d'energie, par bloc ; une premiere tentative de boucle de Gardner/Mueller-Muller adaptative a ete debuggee en profondeur (bug de signe corrige, S-curve tracee) mais sans converger de facon fiable en temps utile - abandonnee au profit de cette approche plus simple, 0 erreur sur bancs de test synthetiques avec mise en forme RRC et bruit ; limite documentee : ne suit pas une derive d'horloge continue sur un enregistrement tres long) ; **`viterbi_decode`/`rs_decode` vectorises numpy** (traitement d'un enregistrement reel de plusieurs minutes desormais realiste : Viterbi sans boucle Python sur les etats via une structure de predecesseurs precalculee, `rs_decode_batch` calcule les syndromes de tout un lot de mots de code en une fois, ~5.6x plus rapide mesure empiriquement) ; restent a faire : parametre de qualite JPEG reel transmis par Meteor-M, nouvelle capture reelle avec desaccord de frequence volontaire)
- [x] MUST F4 - Reimplementation d'un maillon de decodage (synchro trame / FEC / degroupage CCSDS) - Naywvi - `src/satrx/decode/` (deux maillons reimplementes : synchro trame par correlation ASM + degroupage CCSDS)
- [x] MUST F5 - Composition multi-canaux, image couleur - Naywvi - `src/satrx/image/` (composition RGB + normalisation + selection de canaux par APID + ecriture fichier image reelle, teste de bout en bout)
- [ ] SHOULD F6 - Reception bande L HRPT (parabole + suivi), haute resolution - Gordibus - `src/satrx/tracking/`, `antenna/`
- [~] SHOULD F7 - Decodage trame de telemetrie CCSDS - Naywvi - `src/satrx/telemetry/` (moteur d'extraction generique pret : temps CUC + `parse_onboard_time` (structure heure/min/sec/ms confirmee dans le decodeur LRPT reel), extraction de parametres bit a bit avec echelle/offset ; synchro+degroupage deja couverts par F4 ; **APID 70 = telemetrie confirme** (conflit initial resolu par une 3e source), mapping image `METEOR_LRPT_APID_CHANNELS` corrige avec le mapping reel de METEOR-M2 3 (64,65,67))
- [x] SHOULD F8 - Analyse de securite "clair vs protege" + demonstration - Naywvi - `src/satrx/security/` (classification par entropie de Shannon, demo AES-256-GCM, doc `docs/analyse_securite_f8.md` ; pas encore exerce sur de vraies donnees LRPT/telemetrie decodees, seulement synthetiques)
- [x] SHOULD F9 - Pointage d'antenne assiste ou motorise - Gordibus - `src/satrx/antenna/` (architecture + 12 STL + 12 STEP + BOM + protocole Hamlib serial dans `docs/f9_rotateur/` ; implementation Python `rotator.py` + `serial_backend.py` + `az_el_clamp`/`RotatorController.track_pass` consommant les `TrajectoryPoint` de F2 ; `antenna/bandtest.py` (test SNR par bande) + `antenna/profiles.py` (CRUD profils d'antenne JSON) ; tests verts, mypy/ruff propres. Reste couvert par tests/integration : aller-retour serie reel Arduino)
- [x] COULD F10 - Automatisation de la capture sur passage programme - commun - `src/satrx/acquisition/`, `scripts/`, `src/satrx/tui/` (capture programmee a une heure donnee + TUI cyberpunk en direct via Textual, satellite anime sur trajectoire reelle ; valide par une vraie capture le 16/08)
- [x] COULD F11 - Tableau de bord de visualisation (images et metadonnees) - commun - `src/satrx/dashboard/` (scan des sidecars de capture + images decodees, rapport HTML statique autonome, images encodees en donnees embarquees), `scripts/generate_dashboard.py` ; teste de bout en bout sur les 4 vraies captures du 16/08/2026
- [x] COULD F12 - Comparaison avec un reseau resilient (Meshtastic) - commun - `docs/comparaison_reseau_resilient_f12.md` (analyse documentaire/architecturale : topologie diffusion vs maillage, resilience aux pannes, disponibilite temporelle, debit, securite ; aucun materiel Meshtastic teste, explicitement signale comme tel)

## Modules additionnels (integration travaux Nagib - 28/11/2026)

- [x] ADS-B - Reception 1090 MHz, demodulation PPM, decodage Mode S (DF17/18/19), tracker avions - Naywvi - `src/satrx/adsb/` (crc.py, decode.py, demod.py, receiver.py, tracker.py ; 4 modules de tests)
- [x] GNSS - Acquisition GPS correlateur, carte du ciel, mesure Doppler vs prevu (skyfield) - Naywvi - `src/satrx/gnss/` (acquire.py, sky.py ; 2 modules de tests)
- [x] Radio - FM+RDS, AM large bande, bande aviation, scanner, jeux de frequences - Naywvi - `src/satrx/radio/` (airband.py, am.py, bands.py, fm.py, frequencies.py, rds.py, receiver.py ; 6 modules de tests)
- [x] Geostats - Satellites geostationnaires (azimut/elevation fixes, Europe) - Naywvi - `src/satrx/tracking/orbit.py`
- [x] Categories - Categorisation automatique satellites NORAD (10 categories) - Naywvi - `src/satrx/acquisition/categories.py`
- [x] Webapp - Interface web React+TypeScript+Vite + backend FastAPI (12 pages, 11 composants, 11 routes API) - commun - `webapp/`

## Extension bonus - module IoT "SatScan" (palier Could, a engager seulement apres Must/Should valides)

- [ ] PASSIF B1 - Scan periodique du spectre RF environnant - `rust/satscan-noyau/`
- [ ] PASSIF B2 - Identification des frequences et modulations detectees
- [ ] PASSIF B3 - Identification des satellites (correlation TLE + signatures)
- [ ] PASSIF B4 - Catalogue horodate et exportable
- [ ] GESTION B5 - Administration a distance authentifiee et chiffree (mTLS)
- [ ] GESTION B6 - Rapatriement a la demande des donnees collectees
- [ ] GESTION B7 - Remontee automatique store-and-forward (serveur/e-mail)
- [ ] AUDIT B8 - Evaluation de securite cadree - volet passif (equipements de l'equipe / autorisation ecrite) + volet audit lab operateur (cf. cahier des charges § B8)
  - [~] B8-LAB-CAPTURE  : capture IQ GMR-1/GMR-2 - simulation pure Python faite ; volet HackRF cage Faraday reste a faire
  - [x] B8-LAB-DEMOD    : demodulation + extraction de trames (reverse-engineering protocolaire GMR-1/GMR-2)
  - [x] B8-LAB-CRYPTO   : cryptanalyse A5/GMR-1 sur trafic capte en lab (recover_keystream + brute_force_r1 + verify_state)
  - [x] B8-LAB-FRAUD    : analyse de patterns de fraude (sessions simulees : clonage identifiant, usage sans facturation)
  - [x] B8-LAB-REPORT   : rapport d'audit complet + playbook Blue Team + regles SIEM pour l'operateur
