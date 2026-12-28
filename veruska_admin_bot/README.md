# Add-on Home Assistant — Assistant Admin Veruska

Cet add-on local exécute 24h/24 sur votre Raspberry Pi le bot Telegram administratif de Veruska :

- **Surveillance Gmail** (`INBOX` + filet anti-suppression `TRASH`) avec rattrapage silencieux `/scan <jours>`.
- **Traduction catalan / administratif → espagnol simple** + réponses audio TTS via Gemini.
- **Archivage Google Drive** (`Administración Veruska/<Catégorie>/<Année>/`), coffre `00_Documentos_Importantes`, dossier école `07_Escuela_Aythana` et Google Sheet `Control_Facturas_Veruska`.
- **Module École Esemtia (`/notas` & `/colegio`)** : lecture automatique des emails Esemtia et des bulletins PDF/captures (traduction catalan → espagnol, suivi par matière et trimestre, alerte discrète en français pour Karim en cas d'absence ou note < 5 / `NA`), plus synchronisation optionnelle d'un calendrier iCal via `esemtia_ical_url`.
- **Coffre d'identité local (`/perfil`)** : stocké uniquement sur votre Raspberry Pi pour pré-remplir les emails formels et copier ses numéros en 1 tap.
- **Emails formels HTML + pièces jointes Drive + suivi de réponse à 5 jours ouvrés**.
- **Gardien budget (`/gastos`)** : détection de hausses de factures (≥ 20%), alertes fin d'essai gratuit et capteur Home Assistant `sensor.veruska_depenses_mois_eur`.
- **Annonces matinales douces sur Alexa** (ex. `notify.alexa_media_echo_pop_salon`, sans jamais lire de montant ni de numéro privé à voix haute).
- **Filet de sécurité discret vers Karim** en français sur Telegram.

## Installation du jeton Google

Collez le contenu JSON généré via `scripts/authorize_google.py` dans le champ `google_token_json` de l'onglet **Configuration** (ou placez `google_token.json` dans `/addon_configs/local_veruska_admin_bot/`), renseignez les autres options puis démarrez l'add-on.
