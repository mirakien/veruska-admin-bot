# Add-on Home Assistant — Assistant Admin Veruska

Cet add-on local exécute 24h/24 sur votre Raspberry Pi le bot Telegram administratif de Veruska :

- **Surveillance Gmail** (`INBOX` + filet de sécurité `TRASH`) pour `votre-compte@gmail.com`.
- **Traduction catalan / administratif → espagnol simple** via Gemini 2.5 Flash.
- **Archivage automatique Google Drive** (`Administración Veruska/<Catégorie>/<Année>/`).
- **Photos de courriers papier & messages vocaux** (rédaction de réponses formelles en catalan/espagnol avec confirmation manuelle avant envoi).
- **Synchronisation bidirectionnelle** avec `todo.cosas_que_hacer_urgente` et Google Calendar.
- **Filet de sécurité discret vers Karim** en français sur Telegram.

## Installation du jeton Google

Placez le fichier `google_token.json` généré via `scripts/authorize_google.py` dans le dossier de configuration de l'add-on (`/addon_configs/local_veruska_admin_bot/google_token.json`), renseignez les options dans l'onglet **Configuration**, puis démarrez l'add-on.
