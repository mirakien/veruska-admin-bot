# Guide d'installation — Assistant Personnel Administratif Telegram (Veruska & Karim)

Ce guide vous accompagne pas à pas pour mettre en route le bot sur votre **Home Assistant OS** (Raspberry Pi) en ~15 minutes.

---

## Étape 1 — Créer le bot Telegram (2 min)

1. Sur Telegram, ouvrez **@BotFather** et envoyez `/newbot`.
2. Choisissez un nom (ex. `Asistente Veruska`) puis un identifiant finissant par `bot` (ex. `veruska_admin_bot`).
3. Copiez le **token** (`123456789:AAF...`) — gardez-le pour l'étape 5.
4. Récupérez les **Telegram IDs** numériques de Veruska et de Karim :
   - Chacun envoie `/start` à **@userinfobot** sur Telegram et note son `Id` numérique.
5. **Important :** Veruska et Karim doivent tous les deux ouvrir le nouveau bot et cliquer sur **Démarrer (`/start`)** une fois pour l'autoriser à leur écrire.

---

## Étape 2 — Clé API Gemini (avec vos crédits Google AI Ultra)

1. Allez sur [Google AI Studio](https://aistudio.google.com/apikey) avec votre compte Google AI Ultra.
2. Vérifiez que le projet est bien lié à votre compte **Google Cloud Billing** (vos crédits mensuels inclus Google AI Ultra couvrent l'usage, et le niveau payant garantit que Google n'utilise pas les PDF sensibles pour entraîner ses modèles).
3. Créez (ou réutilisez) une **clé API Gemini** (`AIza...`).

---

## Étape 3 — Autoriser le compte Google de Veruska (`votre-compte@gmail.com`)

1. Dans [Google Cloud Console](https://console.cloud.google.com/), créez un projet (ex. `veruska-admin-bot`).
2. Activez les **3 APIs** suivantes (*APIs & Services > Library*) :
   - **Gmail API**
   - **Google Drive API**
   - **Google Calendar API**
3. Configurez l'**écran de consentement OAuth** (*Google Auth Platform > Audience*) :
   - Type : **External** (mode Test).
   - Ajoutez `votre-compte@gmail.com` dans **Test users** (très important).
4. Créez des identifiants OAuth (*Clients > Create Client*) :
   - Type d'application : **Desktop app**.
   - Téléchargez le fichier JSON et enregistrez-le sous `credentials.json` à la racine de ce dossier.
5. Depuis votre Mac, dans ce dossier, lancez :
   ```bash
   uv run python scripts/authorize_google.py --credentials credentials.json --output data/google_token.json
   ```
6. Le navigateur s'ouvre : connectez-vous avec **`votre-compte@gmail.com`** et acceptez les 3 autorisations (Gmail, Drive, Calendar).
   Le fichier `data/google_token.json` est généré automatiquement (il n'est jamais envoyé sur Git).

*(Astuce : tant que votre app Google Cloud est en mode « Testing », Google expire parfois le refresh token au bout de 7 jours. Si le bot vous envoie une alerte Watchdog, il suffit soit de relancer `authorize_google.py`, soit de passer l'app en statut « In production » dans Google Cloud Console sans demander de vérification publique.)*

---

## Étape 4 — Déployer l'add-on local sur Home Assistant

Votre add-on **Terminal & SSH** est déjà installé sur Home Assistant :

```bash
chmod +x scripts/deploy_to_ha.sh
./scripts/deploy_to_ha.sh root@homeassistant.local
```

*(Remplacez `homeassistant.local` par l'IP locale de votre Raspberry Pi si nécessaire.)*

---

## Étape 5 — Installer et configurer dans Home Assistant

1. Dans Home Assistant, ouvrez **Paramètres > Modules complémentaires (Apps) > Boutique des modules complémentaires**.
2. Cliquez sur **`⋮` (en haut à droite) > Vérifier les mises à jour**.
3. Dans la section **Modules complémentaires locaux**, cliquez sur **Assistant Admin Veruska** puis **Installer** (le build Docker `aarch64` prend ~2 à 3 minutes la première fois).
4. Ouvrez l'onglet **Configuration** et remplissez :
   - `telegram_bot_token` : token BotFather
   - `veruska_telegram_id` : ID Telegram de Veruska
   - `karim_telegram_id` : ID Telegram de Karim
   - `gemini_api_key` : votre clé API Gemini
   - `gemini_model` : `gemini-2.5-flash`
   - `ha_todo_entity` : `todo.cosas_que_hacer_urgente`
   - `enable_alexa_alerts` : `false` (ou `true` + ex. `notify.alexa_media_2o_echo_pop_de_aythana`)
   - `karim_weekly_digest` : `true`
5. Cliquez sur **Enregistrer**, puis dans **Infos** activez **Démarrer au démarrage** et **Watchdog**, et cliquez sur **Démarrer**.

---

## Tester en local sur Mac avant déploiement (optionnel)

1. Copiez `.env.example` vers `.env` et renseignez vos clés.
2. Lancez :
   ```bash
   uv run python -m veruska_bot.main
   ```
3. Envoyez `/ayuda` depuis le Telegram de Veruska et `/status` depuis le Telegram de Karim !
