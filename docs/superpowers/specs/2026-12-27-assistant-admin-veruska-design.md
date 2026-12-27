# Assistant Personnel Administratif Telegram — Veruska (avec Filet de Sécurité Karim)

**Date :** 2026-12-27  
**Statut :** Prêt pour validation utilisateur (revu par relecteur technique)  
**Approche retenue :** Approche 1 — Bot Python dédié, empaqueté en add-on local sur Home Assistant OS (`aarch64`).

---

## 1. Intention et « Pourquoi »

Veruska et Karim vivent à **Barcelone (Espagne)**. Veruska est hispanophone (`castellano`), ne s'y connaît pas en démarches administratives et se sent vite dépassée par les courriers et emails officiels — d'autant plus que beaucoup arrivent en **catalan** (Generalitat de Catalunya, Ajuntament de Barcelona, CatSalut, écoles, Agència Tributària de Catalunya, fournisseurs locaux) ou dans un espagnol administratif dense.

Par réflexe d'évitement, elle ignore ou **supprime ses emails sans les lire**, ce qui crée des oublis de factures, de rendez-vous, de délais ou de justificatifs.

L'objectif est de créer un **assistant personnel Telegram bienveillant, simple et ultra-complet** qui :
1. **Protège automatiquement** tous ses documents importants avant qu'elle ne les perde ou les supprime.
2. **Supprime la barrière de la langue et du jargon** en lui résumant chaque sujet important en espagnol courant, en 2-3 phrases, avec des boutons d'action simples.
3. **L'accompagne sur les courriers papier et les réponses** (photo d'une lettre, message vocal pour dicter une réponse formelle en catalan ou en espagnol).
4. **Assure un filet de sécurité discret via Karim** : Veruska garde son espace privé, mais Karim est alerté sur son propre Telegram uniquement si une échéance urgente reste sans réponse ou si Veruska appuie sur « Passer à Karim ».

---

## 2. Objectifs, Non-Objectifs et Anti-Objectifs

### Objectifs
- **Zéro perte de documents** : surveillance en continu de `votre-compte@gmail.com` (`INBOX` **et** filet de sécurité sur `TRASH`) + archivage automatique de tous les emails importants et pièces jointes (PDF, images) dans un Google Drive proprement structuré (`votre-compte@gmail.com`).
- **Zéro barrière linguistique / administrative** : traduction automatique (catalan, français, anglais, espagnol administratif → espagnol simple et chaleureux) avec extraction structurée : émetteur, résumé simple, action requise, montant, coordonnées de paiement (IBAN/référence), date limite.
- **Prise en charge du courrier papier** : envoi d'une photo ou d'un PDF dans Telegram → OCR + traduction + explication simple + classement Drive + suivi d'échéance.
- **Interaction naturelle (voix + texte + recherche)** : Veruska peut envoyer des **messages vocaux** ou du texte en espagnol pour poser une question, demander une explication plus détaillée, consulter ses tâches en cours ou retrouver un document archivé (le bot renvoie directement le PDF dans Telegram).
- **Aide à la rédaction de réponses** : à partir d'un vocal ou d'un texte simple de Veruska, le bot rédige un email formel dans la langue attendue par l'interlocuteur (**catalan ou espagnol formel**), affiche une traduction simple pour contrôle, et n'envoie l'email (ou ne crée le brouillon) qu'après validation explicite par bouton.
- **Suivi anti-oubli et escalade discrète vers Karim** : rappels progressifs avant échéance (J-7, J-3, J-1, Jour J), résumé calme le dimanche soir, escalade vers Karim uniquement sur les urgences non traitées ou sur demande explicite de Veruska.
- **Boucliers proactifs** : alerte immédiate sur les emails suspects (**phishing / arnaques** type fausse poste/banque) et préavis avant **renouvellement d'abonnement / fin d'essai gratuit**.
- **Intégration Google Calendar & Home Assistant** : ajout automatique des rendez-vous détectés dans Google Calendar, synchronisation des tâches urgentes avec la liste Home Assistant `todo.cosas_que_hacer_urgente`, et annonce vocale Alexa optionnelle pour les urgences critiques du jour.

### Non-Objectifs
- **Aucun paiement bancaire automatique** : le bot extrait montant, IBAN, référence et échéance, mais n'effectue jamais de virement ni de connexion bancaire.
- **Aucun envoi d'email autonome** : aucune réponse n'est jamais envoyée sans un clic explicite `[📤 Enviar email]` de Veruska.
- **Pas de gestion de la boîte mail de Karim** en v1 (uniquement `votre-compte@gmail.com`).
- **Pas de pilotage domotique depuis Telegram** : le chat de Veruska reste 100 % dédié à la sérénité administrative (pas de confusion avec les lumières/chauffage).

### Anti-Objectifs (ce qui ferait échouer le produit même s'il tourne sans bug)
- **Fatigue de notifications / spam** : envoyer des alertes pour des promos, newsletters ou confirmations banales → Veruska mettrait le bot en sourdine.
- **Pavés de texte ou jargon** : dépasser ~8-10 lignes sur une carte d'alerte ou utiliser des termes juridiques/fiscaux sans les traduire en langage courant.
- **Réveils nocturnes** : envoyer des rappels ou déclencher Alexa la nuit.
- **Panne silencieuse** : si un jeton Google expire ou si une API échoue, le bot ne doit jamais s'arrêter en silence sans prévenir Karim.
- **Intrusion envers Karim** : transférer tous les emails routiniers à Karim au lieu de respecter le « filet de sécurité discret ».

---

## 3. Contraintes et Environnement Existant

- **Localisation & fuseau horaire** : Barcelone, Espagne (`Europe/Madrid`, bien que l'instance HA affiche actuellement `Europe/Zurich` — même décalage CET/CEST ; le bot utilisera explicitement `Europe/Madrid`).
- **Compte Google cible** : `votre-compte@gmail.com` (Gmail, Google Drive, Google Calendar).
- **Matériel & plateforme existants** :
  - Raspberry Pi (`aarch64`) exécutant **Home Assistant OS 18.5** (`Core 2026.12.3`, `Supervisor 2026.12.4`) 24h/24.
  - Add-ons déjà actifs : `Matter Server`, `Mosquitto broker`, `n8n`, `Terminal & SSH`, `Zigbee2MQTT`.
  - Intégrations pertinentes existantes : `local_todo` (`todo.cosas_que_hacer_urgente`), `alexa_media` (ex. `2º Echo Pop de Aythana`, groupe `En todas partes`), `google_generative_ai_conversation`, Nabu Casa Cloud.
  - Contrainte mémoire : le bot doit rester léger (~50–100 Mo de RAM) ; toute l'inférence IA (texte, vision/OCR, audio) est déléguée à l'API Gemini.
- **Réseau** : Telegram en mode **long-polling** (aucun port entrant ni reverse-proxy à configurer sur la box). Accès local direct à l'API Home Assistant via `http://supervisor/core/api` (`SUPERVISOR_TOKEN`).
- **Sécurité & confidentialité** :
  - Liste blanche stricte d'identifiants Telegram (`VERUSKA_TELEGRAM_ID`, `KARIM_TELEGRAM_ID`) : tout autre utilisateur est silencieusement ignoré.
  - Aucun secret dans le dépôt Git ; tokens OAuth et base SQLite stockés dans `/data/` (volume persistant sauvegardé par les backups Home Assistant).

---

## 4. Approches Envisagées

| Approche | Résumé | Compromis | Statut |
|---|---|---|---|
| **Approche 1 — Bot Python dédié en add-on local Home Assistant** | Programme Python asynchrone empaqueté en add-on Docker local HA OS (`aarch64`), connecté aux API Google, Gemini, Telegram (long-polling), SQLite et Home Assistant. | Configuration OAuth Google initiale à faire une fois ; évolutions via code plutôt que glisser-déposer. **0 € d'hébergement**, expérience conversationnelle/boutons/vocaux/Corbeille/escalade ultra-fiable et testable. | **Retenue par Karim** |
| **Approche 2 — 100 % n8n (add-on déjà présent)** | Workflows visuels dans n8n + Google Sheets comme stockage. | Facile à éditer visuellement, mais rigide et fragile pour la gestion d'état des boutons multi-étapes, la mémoire conversationnelle, la recherche Drive, les vocaux et l'escalade. Nécessite un webhook HTTPS pour Telegram. | Écartée |
| **Approche 3 — Bot Python hébergé dans le cloud (Cloud Run / Fly.io / Railway)** | Même code Python, déployé hors domicile. | Indépendant de la box/du Pi, mais coût mensuel potentiel et lien HA via Nabu Casa. Le code de l'Approche 1 restera toutefois portable vers le cloud sans réécriture. | Écartée (portable plus tard) |

---

## 5. Architecture et Fonctionnement Détaillé

```
                        ┌────────────────────────────────────┐
                        │   Google Workspace (Veruska)       │
                        │  Gmail (INBOX+TRASH) · Drive · Cal │
                        └─────────────────▲──────────────────┘
                                          │ OAuth 2.0 (google_token.json)
┌──────────────────────┐                  │                  ┌───────────────────────┐
│  Telegram Veruska    │◄── Long-Poll ────┼──── HTTPS ──────►│  Gemini API           │
│  (ES simple, audio,  │                  │                  │  (Texte, Vision/OCR,  │
│   photos, boutons)   │     ┌────────────▼────────────┐     │   Audio, JSON strict) │
└──────────────────────┘     │  Add-on Local HA OS     │     └───────────────────────┘
                             │  veruska_admin_bot      │
┌──────────────────────┐     │  (Python 3.12 asyncio)  │     ┌───────────────────────┐
│  Telegram Karim      │◄────┤  + SQLite (/data/bot.db)├────►│  Home Assistant Core  │
│  (FR, escalades,     │     └─────────────────────────┘     │  todo + Alexa (opt.)  │
│   handoffs, santé)   │                                     └───────────────────────┘
└──────────────────────┘
```

### 5.1 Surveillance Gmail & Filet Anti-Suppression (`gmail_watcher.py`)
- **Fréquence** *(mon choix)* : interrogation toutes les **3 minutes** (léger, quasi temps réel, très loin des quotas Gmail).
- **Périmètre des onglets Gmail** *(mon choix)* : surveillance de `Primary` et `Updates` en priorité ; les messages classés `CATEGORY_PROMOTIONS` ou `CATEGORY_SOCIAL` sont pré-filtrés avant appel IA (ignorés sauf présence de mots-clés de facturation, renouvellement ou abonnement) afin de limiter le bruit tout en attrapant les factures mal classées.
- **Double surveillance (`INBOX` + `TRASH`)** :
  1. `INBOX` : capture les nouveaux messages non encore présents dans `processed_emails`.
  2. `TRASH` (`in:trash`, fenêtre glissante 48h) : capture les messages que Veruska aurait supprimés avant le scan, avec un comportement adapté à la classification *(mon choix)* :
     - **`phishing_warning`** : laissé dans la Corbeille sans récupération ni alerte (Veruska a déjà eu le bon réflexe).
     - **`info_archive_only`** : sauvegardé silencieusement dans Google Drive + retiré de la Corbeille vers les Archives Gmail avec le libellé `AdminBot/Recuperado` (évite la purge automatique Google à 30 jours), **sans notification immédiate** (inclus uniquement dans le résumé du dimanche soir).
     - **`action_needed` et `appointment`** : sauvegardé dans Google Drive + retiré de la Corbeille vers les Archives Gmail (`AdminBot/Recuperado`) + notification douce à Veruska (*« Vi que borraste este correo, pero parece importante, así que lo guardé por si acaso »*).
- **Premier démarrage** *(mon choix)* : lookback limité aux **7 derniers jours** (configurable via `INITIAL_LOOKBACK_DAYS`) afin d'éviter une avalanche de vieux emails à la mise en service.
- **Libellés Gmail gérés automatiquement** : `AdminBot/Archivado`, `AdminBot/Urgente`, `AdminBot/Recuperado`, `AdminBot/Ignorado`. Le bot ne supprime jamais rien dans Gmail.

### 5.2 Moteur IA Multimodal (`ai_engine.py`)
- **SDK, Modèle & Facturation** : SDK officiel `google-genai` avec `gemini-2.5-flash` par défaut (paramétrable dans la config de l'add-on), sur **clé API Gemini niveau payant** (via Google Cloud Billing / crédits mensuels inclus dans Google AI Ultra) afin de garantir des quotas larges et la **confidentialité contractuelle** des documents sensibles (pas d'entraînement sur les données).
- **Quatre pipelines distincts** :
  1. **Triage & Extraction d'email (JSON strict)** :
     - Classification : `ignore` (pub, promo, newsletter, réseau social), `phishing_warning`, `info_archive_only` (reçu, relevé sans action, confirmation), `action_needed` (facture, convocation, formulaire, relance, réponse requise), `appointment` (RDV médical, école, livraison, voyage).
     - Extraction structurée : `detected_language`, `sender_org`, `category` (parmi les 10 catégories Drive), `urgency` (`low` | `medium` | `high` | `critical`), `title_es`, `summary_es` (max 3 phrases simples), `action_es`, `amount`, `currency`, `due_date` (ISO `YYYY-MM-DD`), `iban_or_payment_ref`, `contact_email` (si différent d'un `no-reply@` ou extrait d'un courrier papier), `is_subscription_renewal`, `calendar_event` (`title`, `start_iso`, `end_iso`, `location`), `phishing_reasons`, `keywords` (pour la recherche ultérieure).
  2. **Analyse de courrier papier (Photo / PDF Telegram)** :
     - Envoie directement les octets image/PDF à Gemini multimodal → OCR + traduction du catalan/espagnol administratif + même extraction JSON structurée + création de tâche/rappel + archivage Drive.
  3. **Assistant conversationnel & vocaux** :
     - Veruska peut envoyer un **message vocal Telegram** (`.ogg` passé directement à Gemini) ou un message texte.
     - Le bot détecte l'intention :
       - **Question sur ses affaires** (*« ¿Qué me falta por pagar? »*, *« ¿Cuándo es la cita del médico? »*) → interroge SQLite (`tasks`, `documents`) et répond simplement.
       - **Recherche de document** (*« Búscame el contrato del alquiler / seguro »*) → recherche plein texte (`FTS5` / mots-clés + catégories) dans SQLite, télécharge le fichier depuis Google Drive et le renvoie directement en pièce jointe Telegram.
       - **Explication / conseil administratif** (*« ¿Qué significa este papel del Ajuntament? »*) → explique pas à pas sans jargon.
       - **Rédaction de réponse** → déclenche le pipeline 4.
  4. **Rédacteur de réponses formelles** *(règles d'envoi : mon choix)* :
     - Prend l'email d'origine (ou le courrier papier) + l'intention orale/écrite de Veruska.
     - Rédige un email poli et professionnel dans la **langue du destinataire** (**catalan** si l'administration écrit en catalan, sinon **espagnol formel** ou langue demandée) + un résumé court en espagnol simple pour contrôle.
     - **Destination selon le cas** :
       - *Fil Gmail répondable* : envoi ou brouillon directement dans le fil (`[📤 Enviar email]` `[📝 Guardar borrador]` `[✏️ Cambiar algo]` `[❌ Cancelar]`).
       - *Email `no-reply@` ou courrier papier* : si une adresse email de contact a été extraite du document, propose l'envoi vers cette adresse (affichée explicitement avant confirmation) ; si aucune adresse n'existe (portail web / téléphone), renvoie le texte formel prêt à copier-coller (sans bouton d'envoi email).
       - *Nouvel email initié depuis le chat* (*« Escríbele al colegio »*) : recherche dans les expéditeurs déjà enregistrés (SQLite / historique Gmail) et demande l'adresse à Veruska si inconnue (pas de scope Google Contacts supplémentaire requis).

### 5.3 Archivage Automatique Google Drive (`drive_archiver.py`)
- Dossier racine dans le Drive de `votre-compte@gmail.com` : `Administración Veruska/`
- Sous-dossiers créés automatiquement à la demande :
  - `01_Salud_y_Seguros`
  - `02_Hacienda_e_Impuestos`
  - `03_Ayuntamiento_y_Generalitat`
  - `04_Banco_y_Finanzas`
  - `05_Vivienda_y_Suministros`
  - `06_Facturas_y_Pagos`
  - `07_Colegio_y_Familia`
  - `08_Trabajo_y_Contratos`
  - `09_Suscripciones_y_Compras`
  - `10_Otros_Documentos`
- Organisation interne : `<Catégorie>/<YYYY>/YYYY-MM-DD_<Emetteur>_<TitreCourt>.<ext>`.
- Pour chaque email important :
  - Sauvegarde toutes les pièces jointes pertinentes (PDF, images, docs ; ignore les petites icônes/signatures < 15 Ko).
  - Sauvegarde aussi un fichier récapitulatif lisible (PDF ou texte/Markdown généré contenant métadonnées, texte original et traduction espagnole) pour qu'un email sans pièce jointe soit tout de même archivé et retrouvable.
- Pour chaque photo/PDF envoyé sur Telegram : sauvegardé dans la catégorie correspondante et indexé dans SQLite (`documents.drive_file_id`) pour pouvoir être renvoyé instantanément à la demande.

### 5.4 Expérience Utilisateur Telegram (`telegram_bot.py`)

#### Chat privé de Veruska (100 % espagnol simple et rassurant)
- **Règle de calme** :
  - `ignore` → silence total.
  - `info_archive_only` → archivé silencieusement dans Drive, mentionné uniquement dans le **résumé du dimanche soir** (sauf si abonnement/renouvellement proche).
  - `action_needed` / `appointment` / `phishing_warning` → notification immédiate (respectant les heures calmes pour `low`/`medium`, immédiate même en soirée pour `phishing_warning`).
- **Boutons interactifs sur chaque alerte** :
  - `[✅ Ya está hecho]` : clôt la tâche, coche l'élément dans Home Assistant `Cosas que hacer urgente`.
  - `[⏰ En 3 días]` : reporte les rappels de 72h.
  - `[❓ Explícame mejor]` : donne une explication pas-à-pas plus détaillée (comment payer, quoi préparer, où cliquer).
  - `[✍️ Responder]` : invite Veruska à envoyer un vocal ou un message pour préparer la réponse.
  - `[📩 Pasar a Karim]` : transfère immédiatement un résumé en français + document/lien Drive à Karim.
- **Commandes simples dans le menu Telegram** (facultatives, tout marche aussi en langage naturel ou vocal) : `/pendientes`, `/buscar`, `/resumen`, `/ayuda`.

#### Filet de sécurité discret de Karim (en français)
Karim ne reçoit **jamais** le flux normal. Il reçoit un message uniquement dans 4 cas :
1. **Demande explicite de Veruska** (`[📩 Pasar a Karim]`) : résumé clair en français, extrait/traduction, montant, échéance, et **document original envoyé directement en pièce jointe Telegram** *(mon choix : évite tout problème d'accès refusé sur le Google Drive privé de Veruska et préserve sa confidentialité)*.
2. **Escalade automatique d'urgence** *(règles validées par Karim)* :
   - **Tâche `high` ou `critical` avec `due_date`** : escalade vers Karim à **≤ 48 h avant l'échéance** (ou en retard) si elle n'est pas `done` / `handled_by_karim`.
   - **Délai de grâce courte échéance** : si un email urgent arrive *déjà* à ≤ 48 h de sa date limite, Veruska dispose d'abord de **6 h de grâce en journée** (`09:00–20:30`) pour le traiter seule avant déclenchement de l'escalade.
   - **Report (`[⏰ En 3 días]`)** : si Veruska reporte une tâche `high`/`critical` dont l'échéance est à ≤ 48 h (ou dépassée), le report suspend ses rappels à elle mais **ne bloque pas le filet de sécurité vers Karim**.
   - **Tâche `high` ou `critical` sans `due_date`** *(ex. alerte bancaire, compte bloqué)* : escalade automatique vers Karim si aucune action de Veruska au bout de **48 h**.
3. **Résumé hebdomadaire calme** *(dimanche 19h00, désactivable dans les options)* : uniquement le nombre de documents archivés + la liste des éventuelles urgences en attente.
4. **Alerte technique (Watchdog)** : si le token Google expire ou si le bot rencontre des erreurs répétées (>30 min).

Boutons côté Karim sur une escalade / demande :
- `[✅ Je m'en occupe]` : marque la tâche comme prise en charge par Karim (`handled_by_karim`), coche l'élément dans Home Assistant, stoppe les relances envers Veruska et lui envoie un petit message rassurant (*« Karim ya se encarga de esto 👍 »*).
- `[⏰ Relancer Veruska demain]` : programme un rappel doux le lendemain matin pour Veruska.
- `[📄 Voir le document]` : télécharge le PDF/photo original depuis Drive et l'envoie directement en pièce jointe dans le chat Telegram de Karim.
- Commande `/status` pour Karim : vérifie d'un coup d'œil l'état du bot (dernier scan Gmail, tâches urgentes en cours, état Google/HA).

### 5.5 Planificateur, Rappels & Heures Calmes (`scheduler.py`)
- **Heures calmes** *(mon choix)* : les rappels planifiés et annonces Alexa n'ont lieu qu'entre **09:00 et 20:30 (`Europe/Madrid`)**.
- **Rappels progressifs** pour les tâches `pending` avec `due_date` :
  - **J-7** (rappel doux)
  - **J-3** (rappel clair avec boutons)
  - **J-1** (rappel prioritaire)
  - **Jour J** (rappel urgent + option Alexa)
  - **J+1 / retard** (rappel + escalade Karim si pas encore escaladé)
- Pour les tâches `pending` **sans** `due_date` : rappel doux au bout de 3 jours, puis inclusion dans le digest du dimanche.
- **Digest du dimanche soir** : dimanche à **19:00 (`Europe/Madrid`)**.

### 5.6 Intégrations Google Calendar & Home Assistant (`calendar_sync.py`, `ha_bridge.py`)
- **Google Calendar** : dès qu'un rendez-vous (`appointment`) est détecté avec une date/heure fiable, création automatique dans le calendrier principal de `votre-compte@gmail.com` (rappels 24h et 2h avant), dédupliqué par `source_id`.
- **Home Assistant (`local_todo`)** *(filtrage et synchro bidirectionnelle : mon choix)* :
  - Lorsqu'une tâche `action_needed` de priorité **`high` ou `critical`** est créée, ajout dans `todo.cosas_que_hacer_urgente` (configurable via `ha_todo_entity`) avec date d'échéance et court titre espagnol, en sauvegardant son identifiant (`ha_todo_uid`).
  - **Synchronisation bidirectionnelle légère** : toutes les 5 minutes (et juste avant tout rappel ou escalade Karim), le bot interroge `todo.cosas_que_hacer_urgente` ; si un élément a été coché dans l'application Home Assistant, la tâche correspondante passe automatiquement à `done` dans SQLite (arrêt immédiat des rappels et de l'escalade).
  - Inversement, lorsque la tâche est clôturée depuis Telegram (par Veruska ou Karim), l'élément est coché automatiquement dans Home Assistant.
- **Home Assistant (Alexa — optionnel, désactivable)** :
  - Configurable via `ha_alexa_notify_service` et `enable_alexa_alerts` (désactivé par défaut ou réservé aux `critical` Jour J entre 10:00 et 20:00 pour éviter toute gêne).

### 5.7 Persistance SQLite (`db.py`)
Base locale `/data/bot.db` (SQLite + FTS5 pour la recherche rapide de documents) :
- `processed_emails` : déduplication Gmail (`gmail_message_id` unique), boîte source (`inbox`/`trash`), statut, lien vers `documents`.
- `documents` + `documents_fts` : métadonnées, texte indexé/résumé pour la recherche instantanée, `drive_file_id`, `drive_web_link`.
- `tasks` : suivi complet du cycle de vie (`pending`, `snoozed`, `done`, `handled_by_karim`, `ignored`), étapes de rappel déjà envoyées (idempotence après redémarrage), `grace_until` (délai de grâce 6h en journée pour urgences courte échéance), `ha_todo_uid`, `calendar_event_id`, `escalated_to_karim_at`.
- `draft_replies` : brouillons de réponses en attente de validation par Veruska.
- `conversation_history` : fenêtre glissante des derniers échanges (ex. 12 derniers messages par utilisateur) pour une conversation naturelle multi-tours.
- `system_state` : curseurs de polling, horodatages des derniers digests et alertes santé.

### 5.8 Empaquetage Add-on Local Home Assistant & Authentification Google
- **Structure du dépôt** :
  - `src/veruska_bot/` : code applicatif Python 3.12+ (`asyncio`).
  - `tests/` : tests unitaires et d'intégration (avec mocks complets Gmail/Drive/Calendar/Gemini/Telegram/HA).
  - `scripts/authorize_google.py` : assistant exécuté une seule fois sur Mac pour connecter `votre-compte@gmail.com` via navigateur OAuth et générer `google_token.json` (scopes : `gmail.modify`, `drive.file`, `calendar.events`).
  - `addon/` : `config.yaml`, `Dockerfile` (multi-arch `aarch64`/`amd64`), `run.sh`, `README.md` (`homeassistant_api: true`, volume `/data` persistant).
  - `scripts/deploy_to_ha.sh` : déploiement simple vers `/addons/veruska_admin_bot` via SSH (Terminal & SSH déjà actif sur votre Pi).
  - `docs/SETUP_GUIDE.md` : guide pas-à-pas en français (création du bot via `@BotFather`, récupération des Telegram IDs, création des identifiants OAuth Google, clé API Gemini, déploiement sur Home Assistant).

---

## 6. Décisions Prises par Défaut (à valider ou ajuster)

- **Stack technique** : Python 3.12+, `python-telegram-bot` (v21+, long-polling), `google-genai` (`gemini-2.5-flash` sur clé API payante), `google-api-python-client`, `aiosqlite`, `httpx`.
- **Langues** : 100 % espagnol simple pour Veruska ; français pour les alertes filet-de-sécurité de Karim.
- **Heures calmes** : `09:00–20:30` (`Europe/Madrid`) pour tous les rappels planifiés, le décompte du délai de grâce de 6h et les annonces Alexa.
- **Lookback initial & onglets Gmail** : 7 derniers jours au premier démarrage ; `Primary` + `Updates` (+ `TRASH`), avec pré-filtrage léger des onglets `Promotions`/`Social` (sauf mots-clés de facturation/abonnement).
- **Corbeille Gmail (`TRASH`)** : `phishing_warning` laissé dans la Corbeille ; `info_archive_only` sauvegardé silencieusement dans Drive + archivé (`AdminBot/Recuperado`) sans alerte immédiate ; seuls `action_needed`/`appointment` déclenchent un message doux à Veruska.
- **Documents transmis à Karim** : envoyés directement en pièce jointe Telegram (PDF/photo) plutôt que par lien Drive, pour préserver la confidentialité du Drive de Veruska et éviter toute erreur d'autorisation.
- **Réponses hors fil Gmail** : envoi direct sur les fils répondables ou adresses extraites d'un courrier papier ; texte prêt à copier-coller si pas d'adresse email ; recherche d'expéditeurs déjà vus sans demander d'accès Google Contacts.
- **Home Assistant `todo.cosas_que_hacer_urgente`** : synchronise les tâches urgentes (`high`/`critical`) dans les deux sens (cocher dans HA arrête les rappels Telegram et l'escalade).
- **Prise en charge par Karim** : quand Karim clique `[✅ Je m'en occupe]`, Veruska reçoit une confirmation douce et ne reçoit plus de relances pour cette tâche.
- **Alexa** : activable en option dans la config de l'add-on, réservée uniquement aux urgences critiques du Jour J en journée.

---

## 7. Points Laissés au Constructeur (Plan d'Implémentation)

- Rédaction fine des prompts système et schémas Pydantic pour Gemini.
- Choix de la bibliothèque légère de génération PDF pour archiver le corps des emails (ex. `fpdf2` ou archive `.html`/`.md` propre sans dépendances système lourdes sur `aarch64`).
- Format exact des `callback_data` Telegram (limite 64 octets) et gestion des timeouts/retries/backoff réseau.
- Découpage détaillé des tests automatisés et fixtures de courriers types (facture catalane, convocation CatSalut, phishing Correos, renouvellement d'abonnement).
