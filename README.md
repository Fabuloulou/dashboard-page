# Dashboard Webcams & Météo

Tableau de bord **en une seule page HTML** affichant la météo en temps réel (Open‑Meteo) et des webcams pour une sélection de villes françaises.
**Aucun serveur requis** : il suffit d'ouvrir le fichier dans un navigateur.

> Généré avec l'aide de l'IA.

## Fonctionnalités

- 🌡️ Météo actuelle par ville : température, ressenti, min/max, conditions, vent (flèche orientée)
- 🎨 Bandeau de couleur selon la température
- 📊 Fenêtre détaillée par ville :
    - vent et rafales
    - pluie prévue et humidité
    - lever et coucher du soleil, durée du jour
    - phase lunaire et pression
    - météo par moments de la journée (matin, après‑midi, soirée, nuit)
    - prévisions sur 7 jours
- 🎥 Webcams intégrées (iframe ou flux HLS `.m3u8`), activables d'un clic
- ✅ Activation/désactivation des villes, choix mémorisé
- 🔄 Rafraîchissement automatique toutes les 15 min, en pause quand l'onglet est masqué
- 💾 Dernières données météo conservées : affichage immédiat et consultation hors ligne
- ⚡ Une seule requête API pour toutes les villes

## Utilisation

1. Cloner ou télécharger le dépôt.
2. Ouvrir `webcam-dashboard-optimized.html` dans un navigateur récent (double‑clic suffit).

Une connexion Internet est nécessaire pour l'API météo, les webcams et les icônes. Hors ligne, la dernière météo connue reste affichée.

## Configuration des villes

Les villes sont définies dans la constante `DEFAULT_CITIES` du fichier HTML :

```js
{order: 2, name: "Saint-Malo", lat: 48.6474, lon: -2.0088, webcam: "https://…", activated: true},
```

| Champ | Description |
|-------|-------------|
| `order` | Position d'affichage (identifiant unique) |
| `name` | Nom affiché, sert aussi de clé de sauvegarde |
| `lat`, `lon` | Coordonnées GPS (longitude négative = Ouest) |
| `webcam` | *(optionnel)* URL d'une page à intégrer en iframe ou d'un flux `.m3u8` |
| `activated` | État par défaut |

Les modifications de `DEFAULT_CITIES` sont prises en compte au rechargement. Seul l'état activé/désactivé choisi dans l'interface est mémorisé. Le bouton 🗑️ du menu des villes rétablit les valeurs par défaut.

## Paramètres

Dans l'objet `CONFIG` :

| Clé | Défaut | Rôle |
|-----|--------|------|
| `WEATHER_REFRESH_INTERVAL` | 15 min | Fréquence de rafraîchissement |
| `WEATHER_MAX_RETRIES` / `WEATHER_RETRY_DELAY` | 3 / 1500 ms | Nouveaux essais en cas d'erreur HTTP 429 |
| `STALE_MARGIN` | 5 min | Délai au‑delà duquel un badge « données anciennes » s'affiche |
| `TEMP_MIN` / `TEMP_MAX` | -5 / 35 °C | Bornes de l'échelle de couleurs |

## Données stockées localement

| Clé `localStorage` | Contenu |
|--------------------|---------|
| `dashboard-cities-state` | Villes activées/désactivées |
| `dashboard-webcams` | Webcams affichées ou non |
| `dashboard-weather-cache` | Dernières données météo |

## Styles (Tailwind)

Le CSS Tailwind est intégré dans le fichier quand le script de mise à jour a pu le générer. Après l'ajout de nouvelles classes Tailwind, régénérer le CSS (Node.js requis) :

```bash
python3 update_dashboard.py
```

Sans Node.js, la page utilise le CDN Tailwind (`--no-tailwind` pour ignorer cette étape).

## Script de mise à jour

`update_dashboard.py` applique les corrections décrites dans [AUDIT.md](AUDIT.md) :

```bash
python3 update_dashboard.py [fichier.html] [--no-tailwind]
```

- crée une sauvegarde `*.bak-AAAAMMJJ-HHMMSS` ;
- peut être relancé sans risque ;
- s'arrête sans rien modifier si le fichier ne correspond pas à la version attendue ;
- vérifie la syntaxe JavaScript si Node.js est présent.

## Limites connues

- Certains flux HLS refusent la lecture depuis un fichier local (restriction CORS du serveur distant). Un lien « Ouvrir le flux » est alors proposé.
- Les webcams tierces peuvent changer d'URL ou disparaître.

## Crédits

- Météo : [Open‑Meteo](https://open-meteo.com/) (CC BY 4.0)
- Icônes : [Font Awesome](https://fontawesome.com/)
- Lecture HLS : [hls.js](https://github.com/video-dev/hls.js)
- Styles : [Tailwind CSS](https://tailwindcss.com/)
- Webcams : Viewsurf, Skaping, Vision Environnement