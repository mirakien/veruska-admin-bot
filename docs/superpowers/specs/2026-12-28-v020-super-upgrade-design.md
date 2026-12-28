# Assistant Admin Veruska — Design v0.2.0 (Pack Complet 8 Améliorations)

**Date :** 2026-12-28  
**Statut :** Approuvé par Karim  
**Base :** `veruska_admin_bot` v0.1.3 sur `main`

## 1. Objectif
Enrichir l'assistant administratif Telegram de Veruska (Barcelone) avec 8 améliorations concrètes : audio TTS espagnol, paiement/IBAN copiable en 1 clic, passage Google OAuth en Production, guide officiel bureaucratie Barcelone/Espagne, coffre-fort documents importants + alertes d'expiration (60/30/7j), rattrapage silencieux `/scan <jours>`, Google Sheet natif + capteurs Home Assistant, et mini « Bonjour du matin » (09h30 les jours actifs uniquement).

## 2. Approche retenue
Extension modulaire directe de l'add-on Python existant (`veruska_admin_bot`) sans aucun nouveau serveur externe ni nouveau scope OAuth (`drive.file` suffit pour créer/mettre à jour un Google Sheet natif via conversion CSV → `application/vnd.google-apps.spreadsheet`, et `SUPERVISOR_TOKEN` suffit pour pousser les capteurs Home Assistant).

## 3. Spécification des 8 fonctionnalités

1. **Audio TTS espagnol (`ai_engine.py`, `telegram_bot.py`)**
   - Bouton `[🔊 Escuchar]` (`tts:<task_id>`) sur les fiches et `/pendientes`.
   - Réponse audio automatique quand Veruska envoie un vocal si `enable_voice_replies: true` (défaut `true`).
   - Modèle : `gemini-3.8-flash-lite-tts` (`v1beta` Interactions API, voix `Kore`, style chaleureux espagnol) → WAV envoyé via `send_audio` (zéro dépendance `ffmpeg`).

2. **IBAN / référence copiable en 1 tap + boutons dans `/pendientes` (`telegram_bot.py`)**
   - Rendu Telegram `parse_mode="HTML"` avec échappement strict (`html.escape`) : `<code>IBAN</code>`, `<code>référence</code>` et montant cliquables en 1 tap.
   - `/pendientes` envoie jusqu'à 8 cartes individuelles avec `[✅ Ya está hecho]`, `[🔊 Escuchar]`, `[📩 Pasar a Karim]` (et un résumé condensé au-delà de 8).

3. **Google Cloud OAuth en Production (opération console)**
   - Publication de l'app `Assistant Veruska` (`tensile-yen-519123-q0`) de *Test* vers *In production* dans Google Cloud Console, puis génération d'un nouveau `google_token.json` permanent via `scripts/authorize_google.py`.

4. **Guide bureaucratie Barcelone / Espagne (`barcelona_guide.py`)**
   - Référentiel intégré d'organismes officiels : **Ajuntament de Barcelona** (`seu.barcelona.cat`), **Generalitat de Catalunya** (`web.gencat.cat`), **CatSalut / La Meva Salut** (`lamevasalut.gencat.cat`), **Agència Tributària de Catalunya** (`atc.gencat.cat`), **AEAT / Hacienda** (`sede.agenciatributaria.gob.es`), **Seguridad Social** (`sede.seg-social.gob.es`), **Extranjería / Cita Previa** (`icp.administracionelectronica.gob.es`).
   - Injecte lien officiel + check-list courte des papiers à préparer (NIE/TIE, padrón, TSI…) dans la carte et dans `[❓ Explícame mejor]`.
   - Pour tout rendez-vous (`appointment`) avec date détectée, crée un rappel automatique la veille (`PREP_EVE`) pour préparer les documents.

5. **Coffre-fort `00_Documentos_Importantes` & alertes d'expiration (`models.py`, `db.py`, `scheduler.py`)**
   - Nouvelle 11e catégorie Drive `00_Documentos_Importantes` (NIE, passeport, TSI, bail, assurances, garanties).
   - Extraction structurée `expiry_date` (`YYYY-MM-DD | None`) par Gemini sur emails/photos/PDF.
   - Rappels progressifs d'expiration à **J-60 (`EXP-60`)**, **J-30 (`EXP-30`)** et **J-7 (`EXP-7`)** en journée, dédupliqués en base (`documents.expiry_reminded_stages`).

6. **Rattrapage silencieux historique `/scan <jours>` (`orchestrator.py`, `telegram_bot.py`)**
   - Commande réservée à **Karim** (`/scan 30`, `/scan 60`, borné `[1..90]`).
   - Parcourt `INBOX` + `TRASH` sur `N` jours (max 200 messages), archive silencieusement dans Drive, enregistre tâches/expirations/calendrier/capteurs **sans notifier Veruska pour chaque email**, puis renvoie un seul bilan consolidé à Karim (nombre archivés, factures/impayés trouvés, expirations repérées).

7. **Tableau de bord Finances automatique (`drive_archiver.py`, `ha_bridge.py`)**
   - **Google Sheet natif** `Control_Facturas_Veruska` à la racine de `Administración Veruska/` : créé ou mis à jour en place (`files().create` / `files().update` avec CSV converti en `application/vnd.google-apps.spreadsheet`, `file_id` persisté dans `system_state["finance_sheet_file_id"]`).
   - **3 capteurs Home Assistant** via `POST /states/<entity_id>` :
     - `sensor.veruska_factures_en_attente` (nombre + liste des titres/échéances en attributs)
     - `sensor.veruska_total_a_payer_eur` (somme arrondie en `EUR`)
     - `sensor.veruska_prochaine_echeance` (date ISO ou `none` + titre en attributs)

8. **Mini « Bonjour du matin » à 09h30 (`scheduler.py`)**
   - Déclenché une fois par jour (`09:30–11:30 Europe/Madrid`, dédupliqué via `system_state["last_morning_brief_date"]`) **uniquement** si Veruska a au moins 1 RDV aujourd'hui, 1 échéance aujourd'hui ou 1 tâche en retard (silence total sinon ; désactivable via `enable_morning_brief: true`).
