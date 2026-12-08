# Aurore pour Telegram

Votre plateforme de streaming publique. Vous publiez vos vidéos dans votre propre chaîne Telegram, et Aurore les affiche à tous les visiteurs, avec jaquettes, reprise de lecture, « Ma liste », profils et recherche.

- **Visiteurs :** ils regardent librement, sans compte.
- **Administrateur (vous) :** cliquez sur le cadenas du dock et entrez `ADMIN_PASSWORD` pour ajouter ou retirer des chaînes et actualiser le catalogue. Seules les chaînes dont votre compte Telegram est créateur ou administrateur peuvent être publiées.

Telegram stocke les fichiers. Le serveur Aurore les lit avec votre compte et les envoie au navigateur par morceaux, ce qui permet d'avancer et de reculer dans la vidéo sans attendre son téléchargement complet.

> À utiliser avec vos propres chaînes ou avec des vidéos que vous avez le droit de diffuser.

## Version GitHub Pages (gratuite, sans serveur)

Le dossier `docs/` contient une version d'Aurore qui fonctionne sans serveur. Pour l'activer, une seule manipulation :

1. Sur GitHub, ouvrez le dépôt, puis **Settings** et **Pages**.
2. Dans **Source**, choisissez **Deploy from a branch**. Sélectionnez la branche **main** et le dossier **/docs**, puis cliquez sur **Save**.
3. Une à deux minutes plus tard, le site est en ligne à l'adresse **https://warma226.github.io/Aurore/**.

Ce que contient cette version :

- Les films du domaine public d'Internet Archive, chargés directement, avec la reprise de lecture.
- Les vidéos de vos chaînes Telegram **publiques**. Pour les ajouter, ouvrez `docs/telegram.json` sur GitHub, cliquez sur le crayon ✏️, collez les liens des messages vidéo (`https://t.me/ma_chaine/12`), puis cliquez sur **Commit changes**. Elles se lisent avec le lecteur officiel de Telegram.
- La version GitHub Pages ne peut pas lire les chaînes privées, ni lister automatiquement les vidéos d'une chaîne. Pour cela, il faut la version serveur (Render ou VPS, ci-dessous).

À n'utiliser qu'avec vos propres chaînes ou des contenus dont vous avez les droits de diffusion.

## Mise en ligne gratuite en 5 minutes, sans code

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/Warma226/Aurore)

1. Créez un compte gratuit sur [render.com](https://render.com) avec « Sign in with GitHub ».
2. Cliquez sur le bouton **Deploy to Render** ci-dessus.
3. Render demande quelques réglages. Remplissez seulement **ADMIN_PASSWORD** (votre mot de passe d'administrateur) et laissez les autres vides pour l'instant. Cliquez sur **Apply** / **Deploy**.
4. Après 3 à 5 minutes, Render affiche l'adresse de votre site, du type `https://aurore-xxxx.onrender.com`. Les films du domaine public y sont déjà visibles.

### Brancher votre Telegram (une seule fois)

1. Sur [my.telegram.org](https://my.telegram.org), connectez-vous avec votre numéro. Ouvrez **API development tools**, créez une application (n'importe quel nom), puis notez l'`api_id` et l'`api_hash`.
2. Dans Render, ouvrez votre service, puis l'onglet **Environment**. Collez-les dans `TG_API_ID` et `TG_API_HASH`, puis cliquez sur **Save**. Le site redémarre tout seul.
3. Sur votre site, cliquez sur le **cadenas** du dock, entrez votre mot de passe administrateur, puis suivez **Connectez votre compte Telegram** : votre numéro, puis le code reçu dans Telegram.
4. Le site affiche un long code de session. Copiez-le dans Render, onglet **Environment**, champ `TG_SESSION`, puis cliquez sur **Save**. Ainsi, la connexion survit aux redémarrages.
5. Ajoutez vos chaînes avec le cadenas. Leur liste est gardée dans vos « Messages enregistrés » Telegram, et elle n'est donc jamais perdue.

**Bon à savoir sur l'offre gratuite de Render :**

- Le site s'endort après 15 minutes sans visite. La visite suivante attend environ une minute pendant qu'il se réveille.
- Les vidéos Telegram passent par Render, donc leur lecture consomme le quota gratuit de bande passante.
- Les films du domaine public, eux, sont lus directement depuis Internet Archive et ne consomment rien.

Pour un site toujours éveillé, il existe deux solutions : l'offre payante de Render, ou un VPS (voir plus bas).

## Films gratuits inclus

Dès le premier lancement, Aurore affiche des films du **domaine public** venant d'[Internet Archive](https://archive.org) : classiques, films noirs, science-fiction et épouvante anciens. Ils sont libres de droits et gratuits, et se lisent directement depuis Internet Archive, sans passer par Telegram ni consommer la bande passante de votre VPS.

Vous choisissez les collections dans `.env` (`FREE_SOURCES`). Chaque collection apparaît comme un onglet. Pour en trouver d'autres, cherchez sur archive.org : l'identifiant d'une collection est la fin de son adresse, `archive.org/details/IDENTIFIANT`.

## Installation sur votre propre VPS (option avancée)

## 1. Ce qu'il vous faut

- Un VPS sous Linux (1 vCPU et 1 Go de RAM suffisent) avec Docker installé.
  Pour installer Docker : `curl -fsSL https://get.docker.com | sh`
- Vos identifiants d'application Telegram :
  1. Ouvrez https://my.telegram.org et connectez-vous avec votre numéro.
  2. Allez dans **API development tools**.
  3. Créez une application (le nom n'a pas d'importance).
  4. Notez l'`api_id` et l'`api_hash`.

## 2. Installation

```bash
unzip aurore-telegram.zip && cd aurore-telegram
cp .env.example .env
nano .env          # renseignez TG_API_ID, TG_API_HASH et ADMIN_PASSWORD
docker compose build
```

## 3. Connexion à votre compte Telegram (une seule fois)

```bash
docker compose run --rm aurore python login.py
```

Saisissez votre numéro au format international (+225…, +33…), puis le code reçu dans l'application Telegram, puis votre mot de passe de double authentification si vous en avez un. La session est enregistrée dans `data/aurore.session`.

**Gardez ce fichier secret :** il donne accès à votre compte Telegram.

## 4. Lancement

```bash
docker compose up -d
```

Ouvrez `http://IP_DE_VOTRE_VPS:8000`. Le site est public.

Pour ajouter une chaîne, cliquez sur le cadenas du dock, entrez votre `ADMIN_PASSWORD`, puis collez le lien de la chaîne :

- `https://t.me/ma_chaine` ou `@ma_chaine` pour une chaîne publique ;
- `https://t.me/+AbCdEf…` pour une chaîne privée dont votre compte est déjà membre ;
- `https://t.me/c/1234567890/12` pour un lien vers un message d'une chaîne privée.

Bon à savoir :

- Le titre d'une vidéo correspond à la première ligne de sa légende sur Telegram. Le reste de la légende devient sa description.
- La miniature affichée est celle créée par Telegram.
- Le bouton ↻ du dock actualise le catalogue. Sinon, il se met à jour toutes les 5 minutes.

## 5. HTTPS avec un nom de domaine (recommandé)

1. Faites pointer votre domaine (par exemple `films.mondomaine.com`) vers l'IP du VPS.
2. Dans `.env`, renseignez `DOMAIN=films.mondomaine.com`.
3. Dans `docker-compose.yml` :
   - décommentez les blocs `caddy` et `volumes` ;
   - supprimez les lignes `ports` du service `aurore`.
4. Relancez avec `docker compose up -d`.

Caddy obtient le certificat HTTPS automatiquement.

## Formats de vidéo

Le navigateur lit directement les vidéos **MP4 en H.264 avec du son AAC**, ce qui est le cas de la plupart des vidéos envoyées sur Telegram. Les fichiers MKV, HEVC ou AVI peuvent ne pas se lire sur tous les navigateurs. Pour les convertir avant de les publier :

```bash
ffmpeg -i entree.mkv -c:v libx264 -crf 22 -c:a aac -movflags +faststart sortie.mp4
```

## Commandes utiles

| Action | Commande |
|---|---|
| Voir les journaux | `docker compose logs -f aurore` |
| Mettre à jour après modification | `docker compose up -d --build` |
| Arrêter | `docker compose down` |

## Fichiers

| Fichier | Rôle |
|---|---|
| `app/main.py` | serveur : catalogue public, miniatures, streaming avec reprise (HTTP Range), connexion administrateur |
| `app/login.py` | connexion unique à Telegram |
| `app/static/index.html` | interface Aurore |
| `data/` | session Telegram, clé de signature admin, liste des chaînes, miniatures en cache |

La liste personnelle et la progression de lecture de chaque profil sont enregistrées dans le navigateur de chaque appareil.

## Plateforme publique : à savoir

- Chaque visiteur qui regarde une vidéo la fait passer par votre VPS et par votre compte Telegram. Avec beaucoup de visiteurs, la bande passante du VPS et les limites de Telegram peuvent ralentir la lecture.
- Utilisez de préférence un compte Telegram dédié à la plateforme, membre et administrateur de vos chaînes.
- Activez le HTTPS (section 5) : sans lui, votre mot de passe administrateur circule en clair.
