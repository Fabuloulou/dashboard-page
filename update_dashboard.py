#!/usr/bin/env python3
"""
Met à jour webcam-dashboard-optimized.html (corrections de bugs + performance).

Usage : python3 update_dashboard.py [fichier.html] [--no-tailwind]

- Sauvegarde horodatée créée avant écriture.
- Relançable : la correction n'est appliquée qu'une fois, la CSS Tailwind est régénérée à chaque passage.
"""
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

DEFAULT_FILE = 'webcam-dashboard-optimized.html'
MARKER = 'STORAGE_KEYS'
TAILWIND_CDN_TAG = '<script src="https://cdn.tailwindcss.com"></script>'
HLS_OLD_TAG = '<script src="https://cdn.jsdelivr.net/npm/hls.js@latest"></script>'
HLS_NEW_TAG = '<script src="https://cdn.jsdelivr.net/npm/hls.js@1.5.17/dist/hls.min.js"></script>'


class PatchError(Exception):
    pass


def flex(literal):
    """Regex tolérante aux différences d'espaces / indentation."""
    return r'\s+'.join(re.escape(tok) for tok in literal.split())


def find_one(text, pattern, label):
    matches = list(re.finditer(pattern, text))
    if len(matches) != 1:
        state = 'introuvable' if not matches else f'ambigu ({len(matches)} occurrences)'
        raise PatchError(f'Motif {state} : {label}')
    return matches[0]


def sub_once(text, literal, replacement):
    m = find_one(text, flex(literal), literal.strip()[:70])
    return text[:m.start()] + replacement + text[m.end():]


def replace_between(text, start_pattern, end_pattern, new_block, label):
    m_start = find_one(text, start_pattern, f'début {label}')
    m_end = re.compile(end_pattern).search(text, m_start.end())
    if not m_end:
        raise PatchError(f'Fin de bloc introuvable : {label}')
    return text[:m_start.start()] + new_block + text[m_end.start():]


def block(js, trailing):
    return js.strip('\n').lstrip() + trailing


# ---------------------------------------------------------------------------
# Bloc 1 : chargement des villes, config, état
# ---------------------------------------------------------------------------
R1_JS = r"""
    // Clés de stockage local (fonctionne aussi en file://)
    const STORAGE_KEYS = {
        CITIES_STATE: 'dashboard-cities-state',
        LEGACY_CITIES: 'dashboard-cities',
        WEATHER_CACHE: 'dashboard-weather-cache',
        WEBCAMS: 'dashboard-webcams'
    };

    function readStorage(key, fallback) {
        try {
            const raw = localStorage.getItem(key);
            return raw === null ? fallback : JSON.parse(raw);
        } catch (e) {
            console.warn(`localStorage illisible (${key})`, e);
            return fallback;
        }
    }

    function writeStorage(key, value) {
        try {
            localStorage.setItem(key, JSON.stringify(value));
        } catch (e) {
            console.warn(`localStorage indisponible (${key})`, e);
        }
    }

    /**
     * Fusionne DEFAULT_CITIES avec l'état d'activation sauvegardé (clé = nom).
     * Les villes / webcams ajoutées dans le code apparaissent donc toujours.
     * Migre l'ancien format qui stockait la liste complète.
     */
    function loadCities() {
        let state = readStorage(STORAGE_KEYS.CITIES_STATE, null);
        if (!state) {
            const legacy = readStorage(STORAGE_KEYS.LEGACY_CITIES, null);
            if (Array.isArray(legacy)) {
                state = Object.fromEntries(legacy.map(c => [c.name, !!c.activated]));
                writeStorage(STORAGE_KEYS.CITIES_STATE, state);
                try { localStorage.removeItem(STORAGE_KEYS.LEGACY_CITIES); } catch (e) {}
            }
        }
        state = state || {};
        return DEFAULT_CITIES
            .map(city => ({...city, activated: state[city.name] ?? city.activated}))
            .sort((a, b) => a.order - b.order);
    }

    let CITIES = loadCities();

    // Configuration globale
    const CONFIG = {
        WEATHER_REFRESH_INTERVAL: 15 * 60 * 1000,  // 15 minutes
        WEATHER_API_URL: 'https://api.open-meteo.com/v1/forecast',
        WEATHER_MAX_RETRIES: 3,                    // Réessais en cas d'erreur 429
        WEATHER_RETRY_DELAY: 1500,                 // Délai initial du backoff (ms)
        STALE_MARGIN: 5 * 60 * 1000,               // Tolérance avant badge "données anciennes"
        TEMP_MIN: -5,
        TEMP_MAX: 35,
        DEBOUNCE_DELAY: 300
    };

    const WEATHER_FIELDS = {
        current: 'temperature_2m,apparent_temperature,is_day,precipitation,weather_code,wind_speed_10m,wind_direction_10m,wind_gusts_10m,relative_humidity_2m,surface_pressure',
        hourly: 'temperature_2m,apparent_temperature,precipitation_probability,precipitation,weather_code,wind_speed_10m,wind_direction_10m,wind_gusts_10m',
        daily: 'weather_code,temperature_2m_max,temperature_2m_min,apparent_temperature_max,apparent_temperature_min,sunrise,sunset,uv_index_max,precipitation_sum,precipitation_probability_max,wind_speed_10m_max,wind_gusts_10m_max'
    };

    // Cache des données météo complètes par ville (clé = order)
    const rawWeatherDataCache = {};
    // Horodatage (ms) de la dernière récupération réussie par ville
    const weatherFetchedAt = {};
    // Lecteurs HLS actifs par ville
    const hlsInstances = {};

    // État global
    let appState = {
        camsPlaying: readStorage(STORAGE_KEYS.WEBCAMS, false) === true,
        weatherIntervalId: null,
        lastUpdateTime: null,
        activeModalCityOrder: null,
        refreshPromise: null
    };
"""

# ---------------------------------------------------------------------------
# Bloc 2 : utilitaires, API, rendu des cartes, villes, webcams, rafraîchissement
# ---------------------------------------------------------------------------
R2_JS = r"""
    const wait = (ms) => new Promise(resolve => setTimeout(resolve, ms));

    /**
     * Date locale au format YYYY-MM-DD (évite le décalage UTC de toISOString)
     */
    function localIsoDate(offsetDays = 0) {
        const d = new Date();
        d.setDate(d.getDate() + offsetDays);
        return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    }

    /**
     * Index du jour courant dans les données journalières (0 par défaut)
     */
    function todayIndex(daily) {
        const idx = Array.isArray(daily?.time) ? daily.time.indexOf(localIsoDate()) : -1;
        return idx === -1 ? 0 : idx;
    }

    const fmtRound = (v) => (typeof v === 'number' && !isNaN(v) ? Math.round(v) : '--');

    function formatCoords(lat, lon) {
        return `${Math.abs(lat).toFixed(2)}°${lat >= 0 ? 'N' : 'S'}, ${Math.abs(lon).toFixed(2)}°${lon >= 0 ? 'E' : 'O'}`;
    }

    function escapeHtml(value) {
        return String(value).replace(/[&<>"']/g, ch => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[ch]));
    }

    function formatStamp(ts) {
        return new Date(ts).toLocaleString('fr-FR', {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'});
    }

    function isStale(order) {
        const fetchedAt = weatherFetchedAt[order];
        return !fetchedAt || Date.now() - fetchedAt > CONFIG.WEATHER_REFRESH_INTERVAL + CONFIG.STALE_MARGIN;
    }

    // ============================================
    // CACHE MÉTÉO PERSISTANT
    // ============================================

    function persistWeatherCache() {
        const cities = {};
        CITIES.forEach(city => {
            const data = rawWeatherDataCache[city.order];
            if (data) {
                cities[city.name] = {lat: city.lat, lon: city.lon, fetchedAt: weatherFetchedAt[city.order], data};
            }
        });
        writeStorage(STORAGE_KEYS.WEATHER_CACHE, {version: 1, cities});
    }

    function restoreWeatherCache() {
        const stored = readStorage(STORAGE_KEYS.WEATHER_CACHE, null);
        if (!stored || !stored.cities) return;
        let latest = 0;
        CITIES.forEach(city => {
            const entry = stored.cities[city.name];
            if (!entry || !entry.data || entry.lat !== city.lat || entry.lon !== city.lon) return;
            rawWeatherDataCache[city.order] = entry.data;
            weatherFetchedAt[city.order] = entry.fetchedAt;
            latest = Math.max(latest, entry.fetchedAt || 0);
        });
        if (latest) setLastUpdated(new Date(latest));
    }

    // ============================================
    // API MÉTÉO (une seule requête pour toutes les villes)
    // ============================================

    async function fetchWeatherBatch(cities, retryCount = 0) {
        if (!cities.length) return [];
        const params = new URLSearchParams({
            latitude: cities.map(c => c.lat).join(','),
            longitude: cities.map(c => c.lon).join(','),
            ...WEATHER_FIELDS,
            forecast_days: '7',
            timezone: 'auto',
            wind_speed_unit: 'kmh'
        });

        const response = await fetch(`${CONFIG.WEATHER_API_URL}?${params}`);
        if (response.status === 429 && retryCount < CONFIG.WEATHER_MAX_RETRIES) {
            const backoff = CONFIG.WEATHER_RETRY_DELAY * 2 ** retryCount;
            console.warn(`HTTP 429 : nouvel essai dans ${backoff}ms (tentative ${retryCount + 1}/${CONFIG.WEATHER_MAX_RETRIES})`);
            await wait(backoff);
            return fetchWeatherBatch(cities, retryCount + 1);
        }
        if (!response.ok) {
            let reason = '';
            try { reason = (await response.json()).reason || ''; } catch (e) {}
            throw new Error(`HTTP ${response.status}${reason ? ' – ' + reason : ''}`);
        }

        const json = await response.json();
        const results = Array.isArray(json) ? json : [json];
        if (results.length !== cities.length) throw new Error('Réponse API inattendue');

        const now = Date.now();
        cities.forEach((city, i) => {
            rawWeatherDataCache[city.order] = results[i];
            weatherFetchedAt[city.order] = now;
        });
        persistWeatherCache();
        return results;
    }

    async function fetchCityWeather(city) {
        const [data] = await fetchWeatherBatch([city]);
        return data;
    }

    /**
     * Extrait les données utiles pour la carte du dashboard
     */
    function extractWeatherData(data) {
        const current = data.current || {};
        const daily = data.daily || {};
        const t = todayIndex(daily);
        const [desc, icon] = getWeatherDescription(current.weather_code);
        const round1 = (v) => (typeof v === 'number' ? Math.round(v * 10) / 10 : null);
        const currentTemp = typeof current.temperature_2m === 'number' ? Math.round(current.temperature_2m) : null;
        const feelTemp = typeof current.apparent_temperature === 'number' ? Math.round(current.apparent_temperature) : null;

        return {
            currentTemp,
            feelTemp,
            minTemp: fmtRound(daily.temperature_2m_min?.[t]),
            maxTemp: fmtRound(daily.temperature_2m_max?.[t]),
            weatherDesc: desc,
            weatherIcon: icon,
            tempColor: tempToColor(currentTemp),
            windSpeed: round1(current.wind_speed_10m),
            windDirection: typeof current.wind_direction_10m === 'number' ? Math.round(current.wind_direction_10m) : null,
            windGusts: round1(current.wind_gusts_10m)
        };
    }

    /**
     * Génère le HTML de la météo pour la carte principale
     */
    function renderWeatherHtml(weatherData) {
        return `
            <span class="text-2xl font-bold" style="color: ${weatherData.tempColor}">
                ${weatherData.currentTemp !== null ? weatherData.currentTemp + '°C' : '--°C'}
            </span>
            <span class="text-sm text-slate-400">${weatherData.weatherDesc}</span>
            <span class="text-xs text-slate-500">Ressenti : ${weatherData.feelTemp !== null ? weatherData.feelTemp + '°C' : '--°C'}</span>
            <span class="text-xs text-slate-400">Min: ${weatherData.minTemp}°C - Max: ${weatherData.maxTemp}°C</span>
        `;
    }

    // ============================================
    // WEBCAMS
    // ============================================

    const isHlsStream = (url) => /\.m3u8(\?|$)/i.test(url || '');

    /**
     * HTML du lecteur : placeholder, <video> HLS ou iframe
     */
    function renderWebcamHtml(city) {
        if (!city.webcam) {
            return `
                <div class="absolute inset-0 flex flex-col items-center justify-center text-slate-400 select-none">
                    <i class="fa-solid fa-ban fa-3x mb-2" aria-hidden="true"></i>
                    <span class="text-sm font-medium">Pas de webcam</span>
                </div>
            `;
        }

        if (isHlsStream(city.webcam)) {
            return `
                <video id="webcam-video-${city.order}" title="Webcam ${escapeHtml(city.name)}"
                       class="absolute inset-0 w-full h-full bg-black" muted autoplay playsinline controls></video>
            `;
        }

        return `
            <iframe
                id="webcam-iframe-${city.order}"
                title="Webcam ${escapeHtml(city.name)}"
                loading="lazy"
                src="${escapeHtml(city.webcam)}"
                class="absolute inset-0 w-full h-full border-0"
                allow="autoplay; fullscreen"
                allowfullscreen
            ></iframe>
        `;
    }

    function destroyWebcamPlayer(order) {
        if (hlsInstances[order]) {
            hlsInstances[order].destroy();
            delete hlsInstances[order];
        }
    }

    function showWebcamError(city, message) {
        const container = document.getElementById(`webcam-${city.order}`);
        if (!container) return;
        container.innerHTML = `
            <div class="absolute inset-0 flex flex-col items-center justify-center gap-2 text-slate-400 select-none">
                <i class="fa-solid fa-video-slash fa-2x" aria-hidden="true"></i>
                <span class="text-sm font-medium">${escapeHtml(message)}</span>
                <a href="${escapeHtml(city.webcam)}" target="_blank" rel="noopener" class="text-xs text-sky-400 hover:underline">Ouvrir le flux</a>
            </div>
        `;
    }

    function attachHlsPlayer(city) {
        const video = document.getElementById(`webcam-video-${city.order}`);
        if (!video) return;

        if (window.Hls && Hls.isSupported()) {
            const hls = new Hls();
            hlsInstances[city.order] = hls;
            hls.on(Hls.Events.ERROR, (_, data) => {
                if (data.fatal) {
                    destroyWebcamPlayer(city.order);
                    showWebcamError(city, 'Flux vidéo indisponible');
                }
            });
            hls.loadSource(city.webcam);
            hls.attachMedia(video);
        } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
            video.src = city.webcam;
        } else {
            showWebcamError(city, 'Lecture HLS non supportée');
        }
    }

    /**
     * Monte / démonte le lecteur d'une ville sans jamais recharger un lecteur déjà actif.
     * Webcams coupées ou ville désactivée => lecteur supprimé (plus de flux en arrière-plan).
     */
    function mountWebcam(city) {
        const container = document.getElementById(`webcam-${city.order}`);
        if (!container) return;
        container.classList.toggle('hidden', !appState.camsPlaying);

        if (!city.webcam) {
            if (!container.dataset.mounted) {
                container.innerHTML = renderWebcamHtml(city);
                container.dataset.mounted = 'placeholder';
            }
            return;
        }

        if (!appState.camsPlaying || !city.activated) {
            destroyWebcamPlayer(city.order);
            container.innerHTML = '';
            delete container.dataset.mounted;
            return;
        }

        if (container.dataset.mounted) return;
        container.innerHTML = renderWebcamHtml(city);
        container.dataset.mounted = 'player';
        if (isHlsStream(city.webcam)) attachHlsPlayer(city);
    }

    /**
     * Bascule l'état des webcams (mémorisé)
     */
    function toggleWebcams(forceState) {
        appState.camsPlaying = typeof forceState === 'boolean' ? forceState : !appState.camsPlaying;
        writeStorage(STORAGE_KEYS.WEBCAMS, appState.camsPlaying);

        const toggleInput = document.getElementById('webcam-toggle');
        if (toggleInput) toggleInput.checked = appState.camsPlaying;

        CITIES.forEach(mountWebcam);
    }

    // ============================================
    // CARTES DES VILLES
    // ============================================

    function renderLoadingHtml(city) {
        return `
            <div class="p-6 text-center text-slate-500 flex flex-col items-center justify-center min-h-[140px]">
                <i class="fa-solid fa-circle-notch fa-spin text-sky-500 text-xl mb-2"></i>
                <span class="text-sm font-medium text-slate-400">${escapeHtml(city.name)}</span>
                <span class="text-xs text-slate-500 mt-1">Chargement météo...</span>
            </div>
        `;
    }

    /**
     * Met à jour uniquement la partie météo de la carte (la webcam n'est pas touchée)
     */
    function renderCityCard(city, weatherData) {
        const container = document.getElementById(`city-weather-${city.order}`);
        if (!container) return;

        const extracted = extractWeatherData(weatherData);
        const fetchedAt = weatherFetchedAt[city.order];
        const staleBadge = fetchedAt && isStale(city.order)
            ? `<span class="text-[10px] text-amber-300 bg-amber-950/60 border border-amber-800/60 px-1.5 py-0.5 rounded" title="Données non rafraîchies">${formatStamp(fetchedAt)}</span>`
            : '';

        container.innerHTML = `
            <div class="temp-strip" style="background: ${extracted.tempColor};"></div>
            <div class="p-4 weather-card-clickable cursor-pointer" onclick="openWeatherModal(${city.order})" title="Cliquer pour voir la météo détaillée">
                <div class="flex justify-between items-center mb-3">
                    <div class="flex items-center gap-2">
                        <h3 class="font-bold text-lg text-white">${escapeHtml(city.name)}</h3>
                        <span class="text-xs text-sky-400 bg-sky-950/60 border border-sky-800/60 px-1.5 py-0.5 rounded flex items-center gap-1" title="Météo détaillée disponible">
                            <i class="fa-solid fa-chart-simple text-[10px]"></i>
                        </span>
                        ${staleBadge}
                    </div>
                    <div class="flex items-center gap-2">
                        <i class="fa-solid ${extracted.weatherIcon} text-sky-400 text-2xl" aria-hidden="true"></i>
                        ${renderWindElement(extracted.windSpeed, extracted.windDirection)}
                    </div>
                </div>
                <div id="weather-city-${city.order}" class="px-1 flex justify-between items-center">${renderWeatherHtml(extracted)}</div>
            </div>
        `;
    }

    function renderCityError(city, error) {
        const container = document.getElementById(`city-weather-${city.order}`);
        if (!container) return;
        container.innerHTML = `
            <div class="p-4 text-center text-rose-400">
                <i class="fa-solid fa-triangle-exclamation fa-2x mb-2" aria-hidden="true"></i>
                <div class="font-semibold">${escapeHtml(city.name)}</div>
                <div class="text-xs text-slate-500 mt-1">Erreur : ${escapeHtml(error.message)}</div>
            </div>
        `;
    }

    /**
     * Construit la grille une seule fois (toutes les villes, inactives masquées)
     */
    function buildDataGrid() {
        const dataGrid = document.getElementById('data-grid');
        if (!dataGrid) return;

        dataGrid.innerHTML = CITIES.map(city => `
            <div id="city-card-${city.order}" class="bg-slate-900 rounded-xl border border-slate-800 overflow-hidden shadow-lg hover:border-slate-700 transition-all ${city.activated ? '' : 'hidden'}">
                <div id="city-weather-${city.order}">${renderLoadingHtml(city)}</div>
                <div id="webcam-${city.order}" class="relative aspect-video bg-slate-800 border-t border-slate-800/80 hidden"></div>
            </div>
        `).join('');

        CITIES.forEach(city => {
            if (rawWeatherDataCache[city.order]) renderCityCard(city, rawWeatherDataCache[city.order]);
            mountWebcam(city);
        });
    }

    // ============================================
    // GESTION DES VILLES (ACTIVATION/DÉSACTIVATION)
    // ============================================

    function saveCitiesToStorage() {
        writeStorage(STORAGE_KEYS.CITIES_STATE, Object.fromEntries(CITIES.map(c => [c.name, c.activated])));
    }

    function applyCityVisibility(city) {
        const card = document.getElementById(`city-card-${city.order}`);
        if (card) card.classList.toggle('hidden', !city.activated);
        mountWebcam(city);
    }

    function toggleCityActivation(order) {
        const city = CITIES.find(c => c.order === order);
        if (!city) return;
        city.activated = !city.activated;
        saveCitiesToStorage();
        refreshCityListUI();
        applyCityVisibility(city);
        if (city.activated && isStale(city.order)) {
            loadWeatherFor([city]);
        }
        populateModalCitySelect();
    }

    function toggleAllCities(activate) {
        CITIES.forEach(city => {
            city.activated = activate;
            applyCityVisibility(city);
        });
        saveCitiesToStorage();
        refreshCityListUI();
        populateModalCitySelect();
        if (activate) refreshAll();
    }

    function refreshCityListUI() {
        const citiesList = document.getElementById('cities-list');
        if (!citiesList) return;

        citiesList.innerHTML = [...CITIES]
            .sort((a, b) => a.order - b.order)
            .map(city => `
                <div class="flex items-center justify-between p-2 hover:bg-slate-700 rounded transition-colors">
                    <div class="flex items-center gap-2">
                        <input
                            type="checkbox"
                            id="city-toggle-${city.order}"
                            ${city.activated ? 'checked' : ''}
                            onchange="toggleCityActivation(${city.order})"
                            class="h-4 w-4 rounded border-slate-600 text-sky-500 focus:ring-sky-500"
                            aria-label="${city.activated ? 'Désactiver' : 'Activer'} ${escapeHtml(city.name)}"
                        >
                        <label for="city-toggle-${city.order}" class="text-sm cursor-pointer">${escapeHtml(city.name)}</label>
                    </div>
                    ${city.webcam ? '<i class="fa-solid fa-video text-slate-500 text-xs" aria-hidden="true" title="Webcam disponible"></i>' : ''}
                </div>
            `)
            .join('');

        const toggleAllBtn = document.getElementById('toggle-all-cities');
        if (toggleAllBtn) {
            toggleAllBtn.textContent = CITIES.every(c => c.activated) ? 'Tout désactiver' : 'Tout activer';
        }
    }

    // ============================================
    // CHARGEMENT ET RAFRAÎCHISSEMENT
    // ============================================

    /**
     * Charge la météo d'un ensemble de villes en une requête.
     * En cas d'échec, les données en cache restent affichées (badge horodaté).
     */
    async function loadWeatherFor(cities) {
        if (!cities.length) return true;
        try {
            const results = await fetchWeatherBatch(cities);
            cities.forEach((city, i) => renderCityCard(city, results[i]));
            return true;
        } catch (error) {
            console.error('Erreur météo :', error);
            cities.forEach(city => {
                if (rawWeatherDataCache[city.order]) renderCityCard(city, rawWeatherDataCache[city.order]);
                else renderCityError(city, error);
            });
            return false;
        }
    }

    /**
     * Rafraîchit toutes les villes actives (un seul rafraîchissement à la fois)
     */
    function refreshAll() {
        if (appState.refreshPromise) return appState.refreshPromise;

        appState.refreshPromise = (async () => {
            const ok = await loadWeatherFor(getActiveCities());
            setLastUpdated(ok ? new Date() : null, !ok);
            if (appState.activeModalCityOrder !== null) {
                const city = CITIES.find(c => c.order === appState.activeModalCityOrder);
                if (city) await renderModalWeather(city);
            }
        })().finally(() => {
            appState.refreshPromise = null;
        });

        return appState.refreshPromise;
    }

    function setLastUpdated(date, failed = false) {
        if (date) appState.lastUpdateTime = date;
        const el = document.getElementById('weather-last-updated');
        if (!el) return;
        const stamp = appState.lastUpdateTime ? appState.lastUpdateTime.toLocaleString('fr-FR') : '--';
        el.textContent = `Dernière mise à jour : ${stamp}${failed ? ' (échec du dernier rafraîchissement)' : ''}`;
        el.classList.toggle('text-amber-400', failed);
        el.classList.toggle('text-slate-400', !failed);
    }

    function startAutoRefresh() {
        stopAutoRefresh();
        appState.weatherIntervalId = setInterval(refreshAll, CONFIG.WEATHER_REFRESH_INTERVAL);
    }

    function stopAutoRefresh() {
        if (appState.weatherIntervalId) {
            clearInterval(appState.weatherIntervalId);
            appState.weatherIntervalId = null;
        }
    }

    /**
     * Pause du rafraîchissement onglet masqué, reprise (et mise à jour si nécessaire) au retour
     */
    function handleVisibilityChange() {
        if (document.hidden) {
            stopAutoRefresh();
            return;
        }
        const age = appState.lastUpdateTime ? Date.now() - appState.lastUpdateTime.getTime() : Infinity;
        if (age >= CONFIG.WEATHER_REFRESH_INTERVAL) refreshAll();
        startAutoRefresh();
    }
"""

# ---------------------------------------------------------------------------
# Bloc 4 : initialisation
# ---------------------------------------------------------------------------
R4_JS = r"""
    // ============================================
    // INITIALISATION
    // ============================================
    document.addEventListener("DOMContentLoaded", () => {
        restoreWeatherCache();
        refreshCityListUI();

        const webcamToggle = document.getElementById("webcam-toggle");
        if (webcamToggle) {
            webcamToggle.checked = appState.camsPlaying;
            webcamToggle.addEventListener("change", (e) => toggleWebcams(e.target.checked));
        }

        buildDataGrid();
        refreshAll();
        startAutoRefresh();
        document.addEventListener("visibilitychange", handleVisibilityChange);

        const refreshBtn = document.getElementById("refresh-btn");
        refreshBtn.addEventListener("click", () => {
            const icon = refreshBtn.querySelector('i');
            icon.style.animation = "spin 0.6s linear infinite";
            refreshAll().finally(() => {
                icon.style.animation = "";
            });
        });

        // Modal event listeners
        document.getElementById("close-modal-btn").addEventListener("click", closeWeatherModal);

        const modal = document.getElementById("weather-modal");
        modal.addEventListener("click", (e) => {
            if (e.target === modal) closeWeatherModal();
        });

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape") closeWeatherModal();
        });

        const modalSelect = document.getElementById("modal-city-select");
        modalSelect.addEventListener("change", (e) => {
            const order = parseInt(e.target.value, 10);
            const city = CITIES.find(c => c.order === order);
            if (city) {
                appState.activeModalCityOrder = order;
                renderModalWeather(city);
            }
        });

        // Gestion du menu déroulant
        const dropdownBtn = document.getElementById('cities-toggle-btn');
        const dropdownMenu = document.getElementById('cities-dropdown-menu');
        const toggleAllBtn = document.getElementById('toggle-all-cities');

        dropdownBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            dropdownMenu.classList.toggle('show');
        });

        toggleAllBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            toggleAllCities(!CITIES.every(c => c.activated));
        });

        const clearStorageBtn = document.getElementById('clear-cities-storage');
        if (clearStorageBtn) {
            clearStorageBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                if (confirm('Êtes-vous sûr de vouloir réinitialiser toutes les villes aux paramètres par défaut ?\n\nCette action supprimera vos préférences sauvegardées.')) {
                    try {
                        localStorage.removeItem(STORAGE_KEYS.CITIES_STATE);
                        localStorage.removeItem(STORAGE_KEYS.LEGACY_CITIES);
                    } catch (err) {
                        console.warn(err);
                    }
                    location.reload();
                }
            });
        }

        // Ferme le menu si on clique ailleurs
        document.addEventListener('click', () => {
            dropdownMenu.classList.remove('show');
        });

        // Empêche la fermeture si on clique dans le menu
        dropdownMenu.addEventListener('click', (e) => {
            e.stopPropagation();
        });
    });

    // Cleanup au déchargement
    window.addEventListener("beforeunload", stopAutoRefresh);
"""

# Corrections ciblées dans renderModalWeather
MODAL_PATCHES = [
    ('const hourly = data.hourly || {};',
     'const hourly = data.hourly || {};\n'
     '        const t = todayIndex(daily);\n'
     '        const today = localIsoDate();\n'
     '        const tomorrowDate = localIsoDate(1);'),
    ('data = await fetchWeather(city);', 'data = await fetchCityWeather(city);'),
    ('hourIdx = hourly.time.findIndex(t => t.endsWith(`T${slot.timeSlot}`));',
     'hourIdx = hourly.time.indexOf(`${today}T${slot.timeSlot}`);\n'
     '                if (hourIdx === -1) hourIdx = hourly.time.findIndex(h => h.endsWith(`T${slot.timeSlot}`));'),
    ('const daysCount = daily.time ? Math.min(daily.time.length, 7) : 0;',
     'const daysCount = daily.time ? Math.min(daily.time.length, t + 7) : 0;'),
    ("const todayDate = new Date().toISOString().split('T')[0];", 'const todayDate = today;'),
    ('for (let i = 0; i < daysCount; i++) {', 'for (let i = t; i < daysCount; i++) {'),
    ('const dateObj = new Date(dayIso);', 'const dateObj = new Date(`${dayIso}T12:00:00`);'),
    ('const isToday = dayIso === todayDate || i === 0;', 'const isToday = dayIso === todayDate;'),
    ('(i === 1 ? "Demain" :', '(dayIso === tomorrowDate ? "Demain" :'),
    ("${daily.temperature_2m_min?.[0] ?? '--'}", '${fmtRound(daily.temperature_2m_min?.[t])}'),
    ("${daily.temperature_2m_max?.[0] ?? '--'}", '${fmtRound(daily.temperature_2m_max?.[t])}'),
    ('${city.lat.toFixed(2)}°N, ${city.lon.toFixed(2)}°E', '${formatCoords(city.lat, city.lon)}'),
]


def apply_patch(html):
    html = sub_once(html, HLS_OLD_TAG, HLS_NEW_TAG)
    html = sub_once(html, 'id="webcam-toggle" class="sr-only peer" checked',
                    'id="webcam-toggle" class="sr-only peer"')

    html = replace_between(
        html,
        flex('// Charge les villes depuis le localStorage ou utilise les valeurs par défaut'),
        flex('// WMO Weather Code Map'),
        block(R1_JS, '\n\n    '), 'chargement des villes')

    html = replace_between(
        html,
        flex('/** * Utilitaire pour temporiser / attendre un délai en ms'),
        r'//\s*=+\s*//\s*MODALE MÉTÉO DÉTAILLÉE',
        block(R2_JS, '\n\n    '), 'utilitaires / chargement')

    html = replace_between(
        html,
        r'//\s*=+\s*//\s*INITIALISATION',
        r'</script>\s*</body>',
        block(R4_JS, '\n'), 'initialisation')

    for old, new in MODAL_PATCHES:
        html = sub_once(html, old, new)

    # Toutes les valeurs "du jour" de la modale utilisent l'index du jour courant
    start = html.index('async function renderModalWeather')
    end = html.index('// INITIALISATION', start)
    segment = re.sub(r'(daily\.\w+)(\?\.)?\[0\]', r'\1\2[t]', html[start:end])
    return html[:start] + segment + html[end:]


def check_js(html):
    node = shutil.which('node')
    if not node:
        print('ℹ  node absent : vérification syntaxique JS ignorée')
        return
    scripts = re.findall(r'<script>(.*?)</script>', html, flags=re.S)
    with tempfile.TemporaryDirectory() as tmp:
        js_file = Path(tmp) / 'check.js'
        js_file.write_text('\n'.join(scripts), encoding='utf-8')
        res = subprocess.run([node, '--check', str(js_file)], capture_output=True, text=True)
    if res.returncode != 0:
        raise PatchError('Erreur de syntaxe JS :\n' + res.stderr)
    print('✔  Syntaxe JS valide')


def build_tailwind(html):
    npx = shutil.which('npx')
    if not npx:
        print('ℹ  npx absent : Tailwind CDN conservé')
        return html
    if TAILWIND_CDN_TAG not in html and '<style id="tailwind-css">' not in html:
        print('ℹ  Aucune balise Tailwind trouvée : étape ignorée')
        return html

    # Scan sans l'ancienne CSS intégrée pour ne pas conserver de classes obsolètes
    content = re.sub(r'<style id="tailwind-css">.*?</style>', '', html, flags=re.S)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / 'content.html'
        out = Path(tmp) / 'tailwind.css'
        src.write_text(content, encoding='utf-8')
        print('…  Génération de la CSS Tailwind (npx tailwindcss@3)')
        res = subprocess.run(
            [npx, '-y', 'tailwindcss@3', '--content', str(src), '-o', str(out), '--minify'],
            capture_output=True, text=True)
        if res.returncode != 0 or not out.exists():
            print('⚠  Échec Tailwind, CDN conservé :\n' + res.stderr[-800:])
            return html
        css = out.read_text(encoding='utf-8').strip()

    style_tag = f'<style id="tailwind-css">{css}</style>'
    if '<style id="tailwind-css">' in html:
        html = re.sub(r'<style id="tailwind-css">.*?</style>', lambda _: style_tag, html, flags=re.S)
    else:
        html = html.replace(TAILWIND_CDN_TAG, style_tag)
    print(f'✔  CSS Tailwind intégrée ({len(css) // 1024} Ko)')
    return html


def update_gitignore(directory):
    gitignore = directory / '.gitignore'
    entry = '*.bak-*'
    existing = gitignore.read_text(encoding='utf-8') if gitignore.exists() else ''
    if entry not in existing.split():
        sep = '' if not existing or existing.endswith('\n') else '\n'
        gitignore.write_text(f'{existing}{sep}{entry}\n', encoding='utf-8')
        print(f'✔  {entry} ajouté à .gitignore')


def main():
    positional = [a for a in sys.argv[1:] if not a.startswith('--')]
    no_tailwind = '--no-tailwind' in sys.argv

    path = Path(positional[0]) if positional else Path(__file__).resolve().with_name(DEFAULT_FILE)
    if not path.exists():
        path = Path.cwd() / DEFAULT_FILE
    if not path.exists():
        sys.exit(f'Fichier introuvable : {path}')

    raw = path.read_bytes().decode('utf-8')
    crlf = '\r\n' in raw
    html = original = raw.replace('\r\n', '\n')

    try:
        if MARKER in html:
            print('ℹ  Correctif déjà appliqué')
        else:
            html = apply_patch(html)
            print('✔  Correctif appliqué')
        check_js(html)
        if not no_tailwind:
            html = build_tailwind(html)
    except PatchError as e:
        sys.exit(f'✘  {e}\nAucune modification écrite.')

    if html == original:
        print('Aucun changement.')
        return

    backup = path.with_name(f'{path.name}.bak-{datetime.now():%Y%m%d-%H%M%S}')
    shutil.copy2(path, backup)
    out = html.replace('\n', '\r\n') if crlf else html
    path.write_bytes(out.encode('utf-8'))
    update_gitignore(path.parent)
    print(f'✔  {path.name} mis à jour (sauvegarde : {backup.name})')


if __name__ == '__main__':
    main()