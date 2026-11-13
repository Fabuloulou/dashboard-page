# Audit et améliorations — Dashboard Webcams & Météo

> Fichier concerné : `webcam-dashboard-optimized.html`
> Date de l'audit : 13/11/2026
> Contrainte : la page doit rester utilisable **sans serveur web** (ouverture directe en `file://`).

Les changements sont appliqués par le script `update_dashboard.py`. Ce script n'a pas encore été exécuté ni testé.

---

## 1. Constats

### 1.1 Bugs

| # | Constat | Impact |
|---|---------|--------|
| B1 | La case « Webcams » est cochée dans le HTML (`checked`) mais le script démarre avec `camsPlaying: false`. | L'interrupteur affiche « activé » alors que les webcams sont masquées. |
| B2 | `renderCityCard` réécrit toute la carte, y compris l'`iframe` de la webcam, à chaque rafraîchissement. Activer ou désactiver une ville reconstruit toute la grille. | Toutes les webcams se rechargent toutes les 15 min ou à chaque action : clignotement et bande passante gaspillée. |
| B3 | La liste complète des villes est enregistrée dans `localStorage` (`dashboard-cities`) et remplace `DEFAULT_CITIES`. | Une ville ajoutée ou une URL de webcam modifiée dans le code n'apparaît pas tant que le stockage n'est pas vidé. |
| B4 | Le flux `.m3u8` de Fécamp est placé dans une `iframe`. hls.js est chargé, mais jamais utilisé, et en version `@latest` non figée. | La webcam ne se lit pas (sauf dans Safari). Une mise à jour majeure de hls.js peut casser la page. |
| B5 | Les coordonnées s'affichent en `${lon}°E` même quand la longitude est négative. | Affichage incorrect, par exemple `-1.75°E` au lieu de `1.75°O`. |
| B6 | Le Min/Max du jour n'est pas arrondi dans la modale, alors qu'il l'est sur les cartes. | Valeurs incohérentes entre les deux vues. |
| B7 | Quand la récupération météo échoue, la carte affiche une erreur et efface les données valides précédentes. | Perte d'information à la moindre panne réseau. |
| B8 | Rien n'empêche de lancer plusieurs `refreshAll()` en même temps (clics répétés, minuterie). | Requêtes en double et risque d'erreur HTTP 429. |
| B9 | Le texte « Tout activer / Tout désactiver » n'est mis à jour qu'au clic. | Texte incorrect au chargement de la page. |
| B10 | La date du jour est calculée avec `toISOString()`, donc en UTC, et `new Date('YYYY-MM-DD')` est interprété en UTC. Le 1er jour de données est toujours considéré comme « aujourd'hui ». | Jour décalé autour de minuit. Avec des données anciennes, l'affichage est faux. |

### 1.2 Performance et fiabilité

| # | Constat | Impact |
|---|---------|--------|
| P1 | Une requête Open‑Meteo par ville, lancées l'une après l'autre avec 400 ms d'attente entre chaque. | Chargement lent (environ 11 requêtes et plus de 4 s) et risque d'erreur HTTP 429. |
| P2 | Le rafraîchissement automatique continue quand l'onglet est en arrière‑plan. | Requêtes inutiles. |
| P3 | Aucune donnée météo n'est gardée entre deux ouvertures. | Page vide jusqu'à la fin du chargement ; inutilisable hors ligne. |
| P4 | Tailwind est chargé via le « Play CDN » (`cdn.tailwindcss.com`). | Environ 300 Ko de JS, CSS compilée dans le navigateur, avertissement en console ; déconseillé en production. |
| P5 | Paramètre `windspeed_unit` (ancien nom) et `timezone` fixé en dur. | Risque de rupture avec les évolutions de l'API. |

### 1.3 Autres pistes (non traitées)

- **Fonctionnalités**
    - afficher l'indice UV (`uv_index_max`) et le jour/nuit (`is_day`), déjà récupérés mais inutilisés ;
    - barre de température relative sur 7 jours ;
    - graphique horaire en SVG ;
    - API Marine et qualité de l'air d'Open‑Meteo ;
    - gestion des villes dans l'interface, export/import JSON.
- **Accessibilité**
    - cartes non accessibles au clavier ;
    - pas de `aria-expanded` sur le menu ;
    - le focus n'est pas maintenu dans la modale.
- **Code** : gestionnaires `onclick` écrits dans le HTML ; JS et CSS pourraient être séparés en fichiers classiques (`<script src>`, compatible `file://`, contrairement aux modules ES).
- **Dépôt**
    - `.idea/` n'est pas ignoré par Git ;
    - fichier à renommer en `index.html`.

---

## 2. Changements apportés

### 2.1 Corrections

| # | Correction |
|---|------------|
| B1 | Attribut `checked` retiré. L'état des webcams est mémorisé (`dashboard-webcams`) et appliqué à l'interrupteur au démarrage. |
| B2 | La grille est construite **une seule fois** (`buildDataGrid`). Chaque carte contient une zone météo (`city-weather-{order}`) et une zone webcam (`webcam-{order}`) indépendantes. Le rafraîchissement ne touche que la météo. `mountWebcam` ne recharge jamais un lecteur déjà actif et supprime le lecteur quand les webcams sont coupées ou la ville désactivée. Les villes désactivées sont masquées, pas supprimées. |
| B3 | Seul l'état activé/désactivé est enregistré (`dashboard-cities-state`, indexé par nom), puis fusionné avec `DEFAULT_CITIES`. L'ancien format est converti automatiquement puis supprimé. |
| B4 | Les flux `.m3u8` sont lus dans un `<video>` avec hls.js figé en **1.5.17** (lecture native sous Safari). En cas d'erreur, un message s'affiche avec un lien « Ouvrir le flux ». |
| B5 | `formatCoords()` affiche N/S et E/O avec des valeurs positives. |
| B6 | Min/Max arrondis dans la modale via `fmtRound()`. |
| B7 | En cas d'échec, les données en cache restent affichées avec un badge horodaté. La ligne de statut indique « échec du dernier rafraîchissement ». |
| B8 | `refreshAll()` ne lance qu'un rafraîchissement à la fois : un appel pendant un rafraîchissement en cours attend simplement la fin de celui‑ci. L'icône du bouton tourne jusqu'à la fin. |
| B9 | Le texte du bouton est recalculé à chaque mise à jour de la liste des villes. |
| B10 | `localIsoDate()` et `todayIndex()` utilisent l'heure locale. « Aujourd'hui », « Demain », les créneaux horaires et les valeurs du jour se basent sur la date réelle. |

### 2.2 Performance

| # | Changement |
|---|------------|
| P1 | **Une seule requête** Open‑Meteo pour toutes les villes (coordonnées séparées par des virgules). Nouvel essai avec délai croissant conservé en cas d'erreur 429. File d'attente supprimée. |
| P2 | Le rafraîchissement automatique se met en pause quand l'onglet est caché (`visibilitychange`). Au retour, il reprend et rafraîchit les données si elles ont plus de 15 min. |
| P3 | Cache météo persistant (`dashboard-weather-cache`), vérifié par nom et coordonnées. Affichage immédiat à l'ouverture, consultation possible hors ligne. |
| P4 | Si `npx` est disponible, le script génère la CSS Tailwind v3 réellement utilisée et l'intègre dans `<style id="tailwind-css">`. La page reste un fichier unique. Sinon, le CDN est conservé. |
| P5 | `wind_speed_unit=kmh` et `timezone=auto`. |

### 2.3 Divers

- `escapeHtml()` appliqué aux noms de villes, URL et messages d'erreur insérés dans le HTML.
- Les écouteurs d'événements sont posés **avant** le premier chargement : l'interface répond tout de suite.
- `[...CITIES].sort()` remplace `CITIES.sort()`, qui modifiait le tableau d'origine.
- `*.bak-*` est ajouté au `.gitignore`.

---

## 3. Clés `localStorage`

| Clé | Contenu |
|-----|---------|
| `dashboard-cities-state` | `{ "<nom de ville>": true/false }` |
| `dashboard-webcams` | `true` / `false` |
| `dashboard-weather-cache` | `{ version, cities: { "<nom>": { lat, lon, fetchedAt, data } } }` |
| `dashboard-cities` | Ancien format, converti puis supprimé automatiquement |

---

## 4. Points d'attention

- Le flux HLS de Fécamp dépend des en‑têtes CORS du serveur distant. En `file://` (origine `null`), il peut être refusé ; le lien « Ouvrir le flux » est alors proposé.
- Font Awesome et hls.js restent chargés depuis un CDN : il faut une connexion pour les icônes et la lecture HLS.
- Après avoir ajouté des classes Tailwind dans le HTML, relancer `python3 update_dashboard.py` pour régénérer la CSS.

---

## 5. Validation à effectuer

- [ ] Exécuter `python3 update_dashboard.py` et vérifier la sortie (aucun « ✘ »).
- [ ] Ouvrir la page en `file://` : les cartes s'affichent et une seule requête Open‑Meteo apparaît dans l'onglet Réseau.
- [ ] Recharger la page : les données en cache s'affichent immédiatement.
- [ ] Activer les webcams, attendre un rafraîchissement ou cliquer « Rafraîchir » : les webcams ne se rechargent pas.
- [ ] Désactiver puis réactiver une ville : seule sa carte est concernée.
- [ ] Couper le réseau puis rafraîchir : les données restent affichées avec un badge et le statut est en orange.
- [ ] Modale : coordonnées N/O, Min/Max arrondis, « Aujourd'hui » et « Demain » corrects.
- [ ] Fécamp : la vidéo HLS se lit, ou le message de repli s'affiche.