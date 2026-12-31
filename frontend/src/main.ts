import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import "./style.css";

import {
  createLastMilePoint,
  fetchBuildings,
  fetchChangelog,
  fetchHealth,
  fetchLastMileRoute,
  fetchLayer,
  fetchStats,
  searchPlaces,
} from "./api";
import { CaptureController } from "./capture";
import { ICONS } from "./icons";
import { clearRegisteredPatterns, prepareProceduralBuildings } from "./procedural3d";
import type {
  BuildingFeature,
  BuildingProps,
  BuildingsGeoJSON,
  LastMileKind,
  LastMilePoint,
  RouteResponse,
  SearchResultItem,
} from "./types";

const ASTANA_CENTER: [number, number] = [71.4258, 51.1278];
const SHOWCASE_BOUNDS: [[number, number], [number, number]] = [
  [71.416, 51.119],
  [71.445, 51.137],
];

// 100% open-source, keyless vector basemaps powered by OpenFreeMap + OpenStreetMap
const LIGHT_STYLE_URL = "https://tiles.openfreemap.org/styles/liberty";
const DARK_STYLE_URL = "https://tiles.openfreemap.org/styles/dark";

type SidebarView = "home" | "building" | "route" | "pin" | "capture";
type BuildingTab = "info" | "inside" | "entrances";

let map: maplibregl.Map;
let theme: "light" | "dark" = "light";
let viewMode: "before" | "after" = "after";
let activeView: SidebarView = "home";
let activeBuildingTab: BuildingTab = "info";

let buildingsData: BuildingsGeoJSON | null = null;
let cachedWays: GeoJSON.FeatureCollection | null = null;
let cachedEntrances: GeoJSON.FeatureCollection | null = null;
let cachedBarriers: GeoJSON.FeatureCollection | null = null;
let cachedLastMile: GeoJSON.FeatureCollection | null = null;
let cachedPois: GeoJSON.FeatureCollection | null = null;
let activeDriveFc: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };
let activeWalkFc: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };

const buildingsIndex = new Map<string, BuildingFeature>();
let selectedOsmId: string | null = null;
let userMarker: maplibregl.Marker | null = null;
let userCoords: [number, number] | null = null;
let searchMarker: maplibregl.Marker | null = null;
let draftPinMarker: maplibregl.Marker | null = null;

// Door-to-door routing state
let routeOriginPickMode = false;
let routeOrigin: [number, number] = [71.4197, 51.1314]; // Default start: Konaeva 4
let routeOriginName = "Ул. Қонаева, 4 (старт)";
let routeMode: "car_to_door" | "foot" = "car_to_door";
let activeRouteTarget: {
  osmId?: string | null;
  entranceRef?: string | null;
  endCoord?: [number, number] | null;
} | null = null;
const routeMarkers: maplibregl.Marker[] = [];

// Last-mile 2-tap pin placer state
let pinPickMode = false;
let pinKind: LastMileKind = "entrance";
let pinCoord: { lat: number; lon: number; osmId?: string | null } | null = null;

const layerState: Record<"ways" | "entrances" | "barriers" | "last_mile" | "pois", boolean> = {
  ways: true,
  entrances: true,
  barriers: true,
  last_mile: true,
  pois: true,
};

// DOM references
const sidebarEl = document.getElementById("sidebar")!;
const viewHome = document.getElementById("view-home")!;
const viewBuilding = document.getElementById("view-building")!;
const viewRoute = document.getElementById("view-route")!;
const viewPin = document.getElementById("view-pin")!;
const viewCapture = document.getElementById("capture-drawer")!;

const inspBadge = document.getElementById("insp-status-badge")!;
const inspTitle = document.getElementById("insp-title")!;
const inspSubtitle = document.getElementById("insp-subtitle")!;
const inspTabBody = document.getElementById("insp-tab-body")!;
const tabInsideCount = document.getElementById("tab-inside-count")!;
const tabEntCount = document.getElementById("tab-ent-count")!;

const routeOriginLabel = document.getElementById("route-origin-label")!;
const routeEngineBadge = document.getElementById("route-engine-badge")!;
const routeTitleEl = document.getElementById("route-title")!;
const routeStatsEl = document.getElementById("route-stats")!;
const routeNotesEl = document.getElementById("route-notes")!;

const pinCoordDisplay = document.getElementById("pin-coord-display")!;
const pinRefLabel = document.getElementById("pin-ref-label")!;
const pinRefInput = document.getElementById("pin-ref-input") as HTMLInputElement;
const pinFlatsWrap = document.getElementById("pin-flats-wrap")!;
const pinFlatsInput = document.getElementById("pin-flats-input") as HTMLInputElement;
const pinAccessSelect = document.getElementById("pin-access-select") as HTMLSelectElement;
const pinSideSelect = document.getElementById("pin-side-select") as HTMLSelectElement;
const pinNoteInput = document.getElementById("pin-note-input") as HTMLInputElement;
const pinContributorInput = document.getElementById("pin-contributor-input") as HTMLInputElement;
const submitPinBtn = document.getElementById("submit-pin-btn") as HTMLButtonElement;
const pinStatusMsg = document.getElementById("pin-status-msg")!;

const pickToast = document.getElementById("pick-toast")!;
const pickToastText = document.getElementById("pick-toast-text")!;

const openDataModal = document.getElementById("open-data-modal")!;
const changelogList = document.getElementById("changelog-list")!;
const cardModal = document.getElementById("card-modal")!;
const cardModalImg = document.getElementById("card-modal-img") as HTMLImageElement;
const cardDownloadLink = document.getElementById("card-download-link") as HTMLAnchorElement;

function showSidebarView(view: SidebarView): void {
  activeView = view;
  sidebarEl.classList.remove("collapsed");
  viewHome.classList.toggle("hidden", view !== "home");
  viewBuilding.classList.toggle("hidden", view !== "building");
  viewRoute.classList.toggle("hidden", view !== "route");
  viewPin.classList.toggle("hidden", view !== "pin");
  viewCapture.classList.toggle("hidden", view !== "capture");
}

function openCardModal(url: string): void {
  cardModalImg.src = url;
  cardDownloadLink.href = url;
  cardModal.classList.remove("hidden");
}

document.getElementById("close-card-modal")?.addEventListener("click", () => {
  cardModal.classList.add("hidden");
});
cardModal.addEventListener("click", (ev) => {
  if (ev.target === cardModal) cardModal.classList.add("hidden");
});

const capture = new CaptureController({
  onOpenView: () => showSidebarView("capture"),
  onCloseView: () => showSidebarView(selectedOsmId ? "building" : "home"),
  onSelectBuilding: (osmId, fly) => {
    selectBuildingById(osmId, Boolean(fly), false);
  },
  onUserLocation: (lon, lat) => {
    showUserMarker(lon, lat);
    map.flyTo({ center: [lon, lat], zoom: 17.2, pitch: 54, duration: 900 });
  },
  onPickModeChange: (active) => {
    if (active) {
      pinPickMode = false;
      routeOriginPickMode = false;
      pickToastText.textContent = "Кликните по зданию на карте, чтобы привязать 3D-съёмку";
    }
    map.getCanvas().style.cursor = active ? "crosshair" : "";
  },
  onCaptureDone: async (job) => {
    await reloadAllData();
    setViewMode("after");
    if (job.osm_id) {
      selectBuildingById(job.osm_id, true, false);
    }
  },
  onOpenCardModal: openCardModal,
});

function showUserMarker(lon: number, lat: number): void {
  userCoords = [lon, lat];
  routeOrigin = [lon, lat];
  routeOriginName = `Моё место (${lat.toFixed(4)}, ${lon.toFixed(4)})`;
  routeOriginLabel.textContent = routeOriginName;
  if (!userMarker) {
    const el = document.createElement("div");
    el.className = "user-gps-dot";
    userMarker = new maplibregl.Marker({ element: el }).setLngLat([lon, lat]).addTo(map);
  } else {
    userMarker.setLngLat([lon, lat]);
  }
}

function esc(s: string): string {
  return String(s).replace(/[&<>"']/g, (ch) => {
    const m: Record<string, string> = {
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    };
    return m[ch] || ch;
  });
}

function stripLeadingEmoji(text: string): string {
  return text.replace(/^[\p{Extended_Pictographic}\uFE0F\s]+/u, "").trim();
}

function setSelectedHighlight(osmId: string | null): void {
  selectedOsmId = osmId;
  if (!map || !map.getLayer("buildings-selected-outline")) return;
  const filter: maplibregl.FilterSpecification = osmId
    ? ["==", ["get", "osm_id"], osmId]
    : ["==", ["get", "osm_id"], "__none__"];
  map.setFilter("buildings-selected-outline", filter);
}

function setViewMode(mode: "before" | "after"): void {
  viewMode = mode;
  document.getElementById("mode-before")?.classList.toggle("active", mode === "before");
  document.getElementById("mode-after")?.classList.toggle("active", mode === "after");

  if (!map || !map.getLayer("buildings-osm-grey")) return;
  const isAfter = mode === "after";

  map.setFilter("buildings-osm-grey", isAfter ? ["!=", ["get", "is_digitized"], true] : ["all"]);
  map.setLayoutProperty("buildings-ground-floor", "visibility", isAfter ? "visible" : "none");
  map.setLayoutProperty("buildings-facade-3d", "visibility", isAfter ? "visible" : "none");
  map.setLayoutProperty("buildings-roof-cap", "visibility", isAfter ? "visible" : "none");
  map.setLayoutProperty("buildings-digitized-outline", "visibility", isAfter ? "visible" : "none");
}

function kindMeta(kind: LastMileKind): { icon: string; label: string } {
  const m: Record<LastMileKind, { icon: string; label: string }> = {
    entrance: { icon: ICONS.door, label: "Подъезд" },
    barrier: { icon: ICONS.barrier, label: "Шлагбаум" },
    dropoff: { icon: ICONS.car, label: "Высадка авто" },
    passage: { icon: ICONS.walk, label: "Калитка / проход" },
    driveway_note: { icon: ICONS.route, label: "Заезд / дорога" },
    business_entry: { icon: ICONS.store, label: "Вход в бизнес" },
  };
  return m[kind] || { icon: ICONS.pin, label: kind };
}

function formatAccessRu(access: LastMilePoint["access"]): string {
  const m: Record<LastMilePoint["access"], string> = {
    yes: "свободно",
    delivery_ok: "доставка ок",
    customers: "клиентам",
    private: "по пропускам",
    no_cars: "без машин",
    blocked: "перекрыто / тупик",
  };
  return m[access] || access;
}

/* ---------- 2GIS-Style Tabbed Building Card ---------- */

function renderBuildingCard(props: BuildingProps, tab: BuildingTab = activeBuildingTab): void {
  activeBuildingTab = tab;
  showSidebarView("building");

  inspTitle.textContent = props.display_name || props.osm_id;
  inspSubtitle.textContent = props.address || props.osm_id;

  const p = props.passport;
  const exactPts = props.last_mile_points || [];
  const exactEntrances = exactPts.filter((pt) => pt.kind === "entrance");
  const signageList = p?.ground_floor.signage || [];
  const bizPins = exactPts.filter((pt) => pt.kind === "business_entry");

  const insideTotal = signageList.length + bizPins.length;
  const entTotal = Math.max(exactEntrances.length, p?.logistics.entrances.length || 0);

  tabInsideCount.textContent = String(insideTotal);
  tabEntCount.textContent = String(entTotal);

  if (props.is_digitized && p) {
    inspBadge.textContent = `3D · ${p.levels} эт.`;
    inspBadge.className = "status-tag is-live";
  } else {
    inspBadge.textContent = props.has_osm_height ? `OSM · ${props.osm_levels || "?"} эт.` : "OSM";
    inspBadge.className = "status-tag";
  }

  document.querySelectorAll<HTMLButtonElement>(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tab);
  });

  if (tab === "info") {
    if (props.is_digitized && p) {
      const barriersHtml = p.logistics.barriers
        .map(
          (b) =>
            `<div class="note-line note-warn"><span class="inline-icon">${ICONS.alert}</span><span>${esc(
              b.note || `${b.kind} (${b.access})`
            )}</span></div>`
        )
        .join("");

      inspTabBody.innerHTML = `
        ${
          p.meta.preview_url
            ? `<img class="preview-thumb" src="${p.meta.preview_url}" alt="Заблюренный кадр фасада" />`
            : ""
        }
        ${p.meta.summary_ru ? `<p class="body-copy">${esc(p.meta.summary_ru)}</p>` : ""}

        ${barriersHtml}
        ${
          p.logistics.dropoff_note
            ? `<div class="note-line note-info"><span class="inline-icon">${ICONS.car}</span><span>${esc(
                p.logistics.dropoff_note
              )}</span></div>`
            : ""
        }

        <div class="kv-grid">
          <div class="kv-cell"><span>Этажность</span><strong>${p.levels} эт. / ${p.height_m} м</strong></div>
          <div class="kv-cell"><span>Материал</span><strong>${esc(p.facade.material)}</strong></div>
          <div class="kv-cell"><span>Остекление</span><strong>${esc(p.facade.window_style)}</strong></div>
          <div class="kv-cell"><span>Источник</span><strong>${esc(p.meta.contributor)}</strong></div>
        </div>

        <div class="swatch-row">
          <span class="swatch-chip"><i style="background:${p.facade.primary_color}"></i>${p.facade.primary_color}</span>
          <span class="swatch-chip"><i style="background:${p.facade.accent_color}"></i>Акцент</span>
          <span class="swatch-chip"><i style="background:${p.ground_floor.color}"></i>1-й эт.</span>
        </div>

        ${
          p.meta.card_url
            ? `<button id="insp-open-card" class="btn-secondary" type="button">${ICONS.card}<span>Карточка «Было → Стало»</span></button>`
            : ""
        }
      `;
      if (p.meta.card_url) {
        document.getElementById("insp-open-card")?.addEventListener("click", () => {
          openCardModal(p.meta.card_url!);
        });
      }
    } else {
      inspTabBody.innerHTML = `
        <p class="body-copy">
          Базовый контур OpenStreetMap. Можно отметить точные подъезды и шлагбаумы за 2 клика или оцифровать 3D-фасад по 15-секундному видео.
        </p>
        <div class="kv-grid">
          <div class="kv-cell"><span>Высота OSM</span><strong>${
            props.has_osm_height ? `${props.osm_height} м (${props.osm_levels || "?"} эт.)` : "нет данных"
          }</strong></div>
          <div class="kv-cell"><span>Фасад OSM</span><strong>${props.has_osm_facade ? "есть" : "нет"}</strong></div>
          <div class="kv-cell"><span>Тип</span><strong>${esc(props.building_type)}</strong></div>
          <div class="kv-cell"><span>OSM ID</span><strong>${esc(props.osm_id)}</strong></div>
        </div>
      `;
    }
  } else if (tab === "inside") {
    const rows: string[] = [];
    for (const s of signageList) {
      rows.push(
        `<div class="list-row">
          <div class="row-head"><span class="inline-icon">${ICONS.store}</span><strong>${esc(s.name)}</strong></div>
          <span class="tag-mono">${esc(s.category)} · ${s.floor} эт.</span>
        </div>`
      );
    }
    for (const bp of bizPins) {
      rows.push(
        `<div class="list-row">
          <div>
            <div class="row-head"><span class="inline-icon">${ICONS.store}</span><strong>${esc(bp.ref || "Вход в организацию")}</strong></div>
            ${bp.note ? `<div class="muted">${esc(bp.note)}</div>` : ""}
          </div>
          <span class="tag-mono">Точный вход</span>
        </div>`
      );
    }
    inspTabBody.innerHTML = rows.length
      ? `<div class="list-stack">${rows.join("")}</div>`
      : `<p class="body-copy">Организации 1-го этажа пока не отмечены. Добавьте вход в бизнес через «+ Точка» или 3D-съёмку.</p>`;
  } else {
    // Tab: Entrances & Courtyard Logistics
    const entRows: string[] = [];
    for (const pt of exactEntrances) {
      entRows.push(
        `<div class="list-row">
          <div>
            <div class="row-head"><span class="inline-icon">${ICONS.door}</span><strong>Подъезд ${esc(pt.ref || "?")}</strong>${
              pt.flats ? `<span class="muted mono-sm">кв. ${esc(pt.flats)}</span>` : ""
            }</div>
            ${pt.note ? `<div class="muted">${esc(pt.note)}</div>` : ""}
          </div>
          <button class="btn-secondary btn-xs ent-route-go" data-ref="${esc(pt.ref)}" type="button">Маршрут →</button>
        </div>`
      );
    }
    if (!exactEntrances.length && p?.logistics.entrances.length) {
      for (const e of p.logistics.entrances) {
        entRows.push(
          `<div class="list-row">
            <div class="row-head"><span class="inline-icon">${ICONS.door}</span><strong>Подъезд ${esc(e.number)}</strong></div>
            <span class="tag-mono">${esc(e.side)}${e.has_ramp ? " · пандус" : ""}</span>
          </div>`
        );
      }
    }

    const otherLm = exactPts.filter((pt) => pt.kind !== "entrance" && pt.kind !== "business_entry");
    const otherRows = otherLm
      .map((pt) => {
        const km = kindMeta(pt.kind);
        return `<div class="list-row">
          <div>
            <div class="row-head"><span class="inline-icon">${km.icon}</span><strong>${km.label}${
              pt.ref ? ` · ${esc(pt.ref)}` : ""
            }</strong></div>
            ${pt.note ? `<div class="muted">${esc(pt.note)}</div>` : ""}
          </div>
          <span class="tag-mono">${formatAccessRu(pt.access)}</span>
        </div>`;
      })
      .join("");

    inspTabBody.innerHTML = `
      ${
        entRows.length
          ? `<div class="section-title">Подъезды</div><div class="list-stack">${entRows.join("")}</div>`
          : `<p class="body-copy">Точные точки подъездов ещё не отмечены.</p>`
      }
      ${otherRows ? `<div class="section-title">Двор, шлагбаумы и высадка</div><div class="list-stack">${otherRows}</div>` : ""}
      <button id="tab-add-entrance-btn" class="btn-secondary" type="button">${ICONS.pin}<span>Добавить подъезд / шлагбаум</span></button>
    `;

    inspTabBody.querySelectorAll<HTMLButtonElement>(".ent-route-go").forEach((b) => {
      b.addEventListener("click", () => {
        void buildAndDrawRoute({ osmId: props.osm_id, entranceRef: b.dataset.ref || null });
      });
    });
    document.getElementById("tab-add-entrance-btn")?.addEventListener("click", () => {
      openPinView(props.osm_id);
    });
  }
}

function selectBuildingById(osmId: string, fly: boolean, openPanel = true): void {
  const feat = buildingsIndex.get(osmId);
  if (!feat) return;
  setSelectedHighlight(osmId);
  if (openPanel) renderBuildingCard(feat.properties, "info");
  if (fly && feat.properties.centroid) {
    map.flyTo({
      center: feat.properties.centroid,
      zoom: 17.3,
      pitch: 54,
      bearing: -16,
      duration: 850,
    });
  }
}

/* ---------- 2-Tap Last-Mile Pin Placer ---------- */

function updatePinKindUI(kind: LastMileKind): void {
  pinKind = kind;
  document.querySelectorAll<HTMLButtonElement>(".kind-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.kind === kind);
  });
  const labels: Record<LastMileKind, { label: string; ph: string; showFlats: boolean }> = {
    entrance: { label: "Номер подъезда", ph: "Например: 3", showFlats: true },
    barrier: { label: "Название / сторона шлагбаума", ph: "Въезд со стороны Достык", showFlats: false },
    dropoff: { label: "Ориентир точки высадки", ph: "Карман у 2-го подъезда", showFlats: false },
    passage: { label: "Описание прохода / калитки", ph: "Сквозная арка на Сауран", showFlats: false },
    driveway_note: { label: "Ориентир заезда / перекрытия", ph: "Тупик, объезд с ул. Сауран", showFlats: false },
    business_entry: { label: "Название бизнеса на 1-м этаже", ph: "Coffee Boom", showFlats: false },
  };
  const cfg = labels[kind];
  pinRefLabel.textContent = cfg.label;
  pinRefInput.placeholder = cfg.ph;
  pinFlatsWrap.classList.toggle("hidden", !cfg.showFlats);
}

function setPinPickMode(active: boolean): void {
  pinPickMode = active;
  if (active) {
    capture.setPickMode(false);
    routeOriginPickMode = false;
    pickToastText.textContent = "Кликните по стене подъезда, шлагбауму или точке высадки";
  }
  pickToast.classList.toggle("hidden", !active);
  map.getCanvas().style.cursor = active ? "crosshair" : "";
}

function setPinCoordinate(lon: number, lat: number, osmId?: string | null): void {
  pinCoord = { lat, lon, osmId: osmId || pinCoord?.osmId || null };
  if (!draftPinMarker) {
    const el = document.createElement("div");
    el.className = "draft-pin-dot";
    draftPinMarker = new maplibregl.Marker({ element: el }).setLngLat([lon, lat]).addTo(map);
  } else {
    draftPinMarker.setLngLat([lon, lat]);
  }
  pinCoordDisplay.classList.remove("hidden");
  pinCoordDisplay.innerHTML = `
    <div>
      <div class="target-kicker">Координата зафиксирована</div>
      <strong class="mono-text">${lat.toFixed(6)}, ${lon.toFixed(6)}</strong>
      ${pinCoord.osmId ? `<span class="muted mono-text"> · ${esc(pinCoord.osmId)}</span>` : ""}
    </div>
    <span class="badge-ok">Ок</span>
  `;
  submitPinBtn.disabled = false;
}

function openPinView(prelinkedOsmId?: string | null): void {
  showSidebarView("pin");
  pinStatusMsg.textContent = "";
  if (prelinkedOsmId) {
    pinCoord = pinCoord ? { ...pinCoord, osmId: prelinkedOsmId } : null;
  }
  if (!pinCoord) {
    submitPinBtn.disabled = true;
  }
}

function wirePinControls(): void {
  document.getElementById("open-pin-btn")?.addEventListener("click", () => {
    openPinView(selectedOsmId);
    if (!pinCoord) setPinPickMode(true);
  });
  document.getElementById("pin-back-btn")?.addEventListener("click", () => {
    setPinPickMode(false);
    showSidebarView(selectedOsmId ? "building" : "home");
  });
  document.getElementById("btn-pin-pick")?.addEventListener("click", () => setPinPickMode(true));
  document.getElementById("cancel-pick-btn")?.addEventListener("click", () => {
    if (pinPickMode) setPinPickMode(false);
    if (routeOriginPickMode) setRouteOriginPickMode(false);
  });

  document.getElementById("btn-pin-gps")?.addEventListener("click", () => {
    if (!navigator.geolocation) {
      pinStatusMsg.textContent = "GPS недоступен — укажите точку на карте.";
      return;
    }
    pinStatusMsg.textContent = "Определяем GPS-координату...";
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        showUserMarker(pos.coords.longitude, pos.coords.latitude);
        setPinCoordinate(pos.coords.longitude, pos.coords.latitude, selectedOsmId);
        map.flyTo({ center: [pos.coords.longitude, pos.coords.latitude], zoom: 18, pitch: 45, duration: 800 });
        pinStatusMsg.textContent = `GPS получен (±${Math.round(pos.coords.accuracy)} м).`;
      },
      (err) => {
        pinStatusMsg.textContent = `Ошибка GPS: ${err.message}. Укажите точку на карте.`;
      },
      { enableHighAccuracy: true, timeout: 10000 }
    );
  });

  document.querySelectorAll<HTMLButtonElement>(".kind-btn").forEach((btn) => {
    btn.addEventListener("click", () => updatePinKindUI(btn.dataset.kind as LastMileKind));
  });

  document.getElementById("pin-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (!pinCoord) return;
    submitPinBtn.disabled = true;
    pinStatusMsg.textContent = "Сохраняем точку в открытую базу...";

    try {
      const saved = await createLastMilePoint({
        kind: pinKind,
        lat: pinCoord.lat,
        lon: pinCoord.lon,
        osm_id: pinCoord.osmId || undefined,
        ref: pinRefInput.value.trim(),
        flats: pinFlatsInput.value.trim() || undefined,
        access: pinAccessSelect.value as LastMilePoint["access"],
        side: pinSideSelect.value as LastMilePoint["side"],
        note: pinNoteInput.value.trim() || undefined,
        contributor: pinContributorInput.value.trim() || "Житель Астаны",
      });
      pinStatusMsg.textContent = `Сохранено (${saved.id}) и добавлено в экспорт OpenStreetMap (.osc).`;
      pinRefInput.value = "";
      pinFlatsInput.value = "";
      pinNoteInput.value = "";
      pinCoord = null;
      pinCoordDisplay.classList.add("hidden");
      draftPinMarker?.remove();
      draftPinMarker = null;
      await reloadAllData();
      if (saved.osm_id) {
        selectBuildingById(saved.osm_id, false, false);
        const feat = buildingsIndex.get(saved.osm_id);
        if (feat) renderBuildingCard(feat.properties, "entrances");
      }
    } catch (err) {
      pinStatusMsg.textContent = `Ошибка: ${err instanceof Error ? err.message : String(err)}`;
      submitPinBtn.disabled = false;
    }
  });
}

/* ---------- Courier / Taxi Search ---------- */

function wireSearch(): void {
  const input = document.getElementById("search-input") as HTMLInputElement;
  const box = document.getElementById("search-results")!;
  let timer: number | undefined;

  const renderResults = (items: SearchResultItem[]) => {
    if (!items.length) {
      box.innerHTML = `<div class="search-empty">Ничего не найдено в квадрате Левого берега</div>`;
      box.classList.remove("hidden");
      return;
    }
    box.innerHTML = "";
    for (const item of items) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "search-item";
      const badges: string[] = [];
      if (item.matched_entrance?.exact) badges.push(`<span class="s-badge s-ok">Подъезд</span>`);
      if (item.dropoff_coordinates) badges.push(`<span class="s-badge s-sky">Высадка</span>`);
      if (item.barrier_warning) badges.push(`<span class="s-badge s-warn">Шлагбаум</span>`);

      row.innerHTML = `
        <div class="search-item-top">
          <strong>${esc(item.title)}</strong>
          <div class="s-badges">${badges.join("")}</div>
        </div>
        <div class="muted">${esc(item.subtitle)}</div>
        ${item.dropoff_note ? `<div class="search-dropoff">${esc(item.dropoff_note)}</div>` : ""}
      `;
      row.addEventListener("click", () => {
        box.classList.add("hidden");
        const [lon, lat] = item.coordinates;
        if (!searchMarker) {
          const el = document.createElement("div");
          el.className = "search-target-pin";
          searchMarker = new maplibregl.Marker({ element: el }).setLngLat([lon, lat]).addTo(map);
        } else {
          searchMarker.setLngLat([lon, lat]);
        }
        map.flyTo({ center: [lon, lat], zoom: 17.6, pitch: 52, duration: 850 });
        if (item.type === "building" && item.osm_id) {
          if (item.matched_entrance?.ref) {
            selectBuildingById(item.osm_id, false, false);
            void buildAndDrawRoute({
              osmId: item.osm_id,
              entranceRef: item.matched_entrance.ref,
            });
          } else {
            selectBuildingById(item.osm_id, false, true);
          }
        }
      });
      box.appendChild(row);
    }
    box.classList.remove("hidden");
  };

  input.addEventListener("input", () => {
    window.clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) {
      box.classList.add("hidden");
      return;
    }
    timer = window.setTimeout(async () => {
      try {
        const items = await searchPlaces(q);
        renderResults(items);
      } catch {
        box.classList.add("hidden");
      }
    }, 180);
  });

  document.addEventListener("click", (ev) => {
    if (!(ev.target as HTMLElement).closest(".search-wrap")) {
      box.classList.add("hidden");
    }
  });
}

/* ---------- 2GIS-Style A -> B Routing ---------- */

function clearRoute(): void {
  activeRouteTarget = null;
  activeDriveFc = { type: "FeatureCollection", features: [] };
  activeWalkFc = { type: "FeatureCollection", features: [] };
  while (routeMarkers.length) {
    routeMarkers.pop()?.remove();
  }
  (map?.getSource("route-drive") as maplibregl.GeoJSONSource)?.setData(activeDriveFc);
  (map?.getSource("route-walk") as maplibregl.GeoJSONSource)?.setData(activeWalkFc);
  routeTitleEl.textContent = "Выберите дом или подъезд";
  routeStatsEl.innerHTML = "";
  routeNotesEl.innerHTML = "";
}

function setRouteOriginPickMode(active: boolean): void {
  routeOriginPickMode = active;
  if (active) {
    capture.setPickMode(false);
    setPinPickMode(false);
    pickToastText.textContent = "Кликните на карте, чтобы задать точку старта (А)";
  }
  pickToast.classList.toggle("hidden", !active);
  map.getCanvas().style.cursor = active ? "crosshair" : "";
}

function formatDist(m: number): string {
  return m >= 1000 ? `${(m / 1000).toFixed(2)} км` : `${Math.round(m)} м`;
}

function formatDur(s: number): string {
  if (s < 60) return `${Math.max(10, Math.round(s))} сек`;
  return `${Math.round(s / 60)} мин`;
}

function addRoutePin(coord: [number, number], label: string, cls: string): void {
  const el = document.createElement("div");
  el.className = `route-pin ${cls}`;
  el.textContent = label;
  const m = new maplibregl.Marker({ element: el }).setLngLat(coord).addTo(map);
  routeMarkers.push(m);
}

async function buildAndDrawRoute(target: {
  osmId?: string | null;
  entranceRef?: string | null;
  endCoord?: [number, number] | null;
}): Promise<void> {
  activeRouteTarget = target;
  showSidebarView("route");
  const origin = userCoords || routeOrigin;
  routeOriginLabel.textContent = routeOriginName;
  routeTitleEl.textContent = "Расчёт маршрута...";
  routeStatsEl.innerHTML = `<span class="muted">OSRM (дороги) + граф дворовых проходов OSM...</span>`;
  routeNotesEl.innerHTML = "";

  try {
    const res: RouteResponse = await fetchLastMileRoute({
      start_lat: origin[1],
      start_lon: origin[0],
      target_osm_id: target.osmId || undefined,
      entrance_ref: target.entranceRef || undefined,
      end_lat: target.endCoord ? target.endCoord[1] : undefined,
      end_lon: target.endCoord ? target.endCoord[0] : undefined,
      mode: routeMode,
    });

    activeDriveFc = res.drive_geojson
      ? {
          type: "FeatureCollection",
          features: [{ type: "Feature", properties: {}, geometry: res.drive_geojson }],
        }
      : { type: "FeatureCollection", features: [] };

    activeWalkFc = {
      type: "FeatureCollection",
      features: [{ type: "Feature", properties: {}, geometry: res.walk_geojson }],
    };

    (map.getSource("route-drive") as maplibregl.GeoJSONSource)?.setData(activeDriveFc);
    (map.getSource("route-walk") as maplibregl.GeoJSONSource)?.setData(activeWalkFc);

    while (routeMarkers.length) routeMarkers.pop()?.remove();
    addRoutePin(origin, "А", "route-pin-start");
    if (res.target.dropoff_coord) {
      addRoutePin(res.target.dropoff_coord, "P", "route-pin-dropoff");
    }
    addRoutePin(
      res.target.door_coord,
      res.target.entrance_ref ? `П${res.target.entrance_ref}` : "Б",
      "route-pin-door"
    );

    const allCoords: [number, number][] = [origin, res.target.door_coord];
    if (res.drive_geojson) {
      for (const c of res.drive_geojson.coordinates) allCoords.push([c[0], c[1]]);
    }
    for (const c of res.walk_geojson.coordinates) allCoords.push([c[0], c[1]]);
    const bounds = allCoords.reduce(
      (b, c) => b.extend(c),
      new maplibregl.LngLatBounds(allCoords[0], allCoords[0])
    );
    map.fitBounds(bounds, {
      padding: { top: 90, bottom: 90, left: window.innerWidth > 768 ? 430 : 40, right: 80 },
      pitch: 48,
      duration: 850,
    });

    const entLabel = res.target.entrance_ref
      ? ` · Подъезд ${res.target.entrance_ref}${res.target.flats ? ` (кв. ${res.target.flats})` : ""}`
      : "";
    routeEngineBadge.textContent =
      res.engine === "osrm+local_osm_walkway"
        ? "OSRM (авто) + граф дворов OSM (пешком)"
        : "Локальный граф OSM";
    routeTitleEl.textContent = `${res.target.title}${entLabel}`;

    if (res.mode === "car_to_door") {
      routeStatsEl.innerHTML = `
        <div class="route-metric">
          <span class="route-metric-label">${ICONS.car} Авто до точки высадки</span>
          <strong>${formatDist(res.summary.drive_distance_m)} · ${formatDur(res.summary.drive_duration_s)}</strong>
        </div>
        <div class="route-metric">
          <span class="route-metric-label">${ICONS.walk} Пешком до двери</span>
          <strong>${formatDist(res.summary.walk_distance_m)} · ${formatDur(res.summary.walk_duration_s)}</strong>
        </div>
      `;
    } else {
      routeStatsEl.innerHTML = `
        <div class="route-metric">
          <span class="route-metric-label">${ICONS.walk} Пеший маршрут</span>
          <strong>${formatDist(res.summary.walk_distance_m)} · ${formatDur(res.summary.walk_duration_s)}</strong>
        </div>
      `;
    }

    const notesHtml = [
      ...res.warnings.map(
        (w) =>
          `<div class="note-line note-warn"><span class="inline-icon">${ICONS.alert}</span><span>${esc(
            stripLeadingEmoji(w)
          )}</span></div>`
      ),
      ...res.tips.map(
        (t) =>
          `<div class="note-line note-info"><span class="inline-icon">${ICONS.car}</span><span>${esc(
            stripLeadingEmoji(t)
          )}</span></div>`
      ),
    ].join("");
    routeNotesEl.innerHTML = notesHtml;
  } catch (err) {
    routeTitleEl.textContent = "Не удалось построить маршрут";
    routeStatsEl.innerHTML = `<span class="muted">${esc(String(err))}</span>`;
  }
}

/* ---------- Map Layer Attachment (Reusable across Light <-> Dark Theme Switches) ---------- */

function attachAllLayersToMap(): void {
  if (!buildingsData || !cachedWays || !cachedEntrances || !cachedBarriers || !cachedLastMile || !cachedPois) {
    return;
  }

  // Hide OpenFreeMap Liberty's built-in 3D buildings so there is zero Z-fighting with ours
  if (map.getLayer("building-3d")) {
    map.setLayoutProperty("building-3d", "visibility", "none");
  }

  clearRegisteredPatterns();
  buildingsData = prepareProceduralBuildings(map, buildingsData);

  const isDark = theme === "dark";
  const [[w, s], [e, n]] = SHOWCASE_BOUNDS;

  map.addSource("showcase-bbox", {
    type: "geojson",
    data: {
      type: "Feature",
      properties: {},
      geometry: {
        type: "Polygon",
        coordinates: [
          [
            [w, s],
            [e, s],
            [e, n],
            [w, n],
            [w, s],
          ],
        ],
      },
    },
  });
  map.addLayer({
    id: "showcase-bbox-line",
    type: "line",
    source: "showcase-bbox",
    paint: {
      "line-color": isDark ? "#FFFFFF" : "#1C9A4B",
      "line-width": 1.3,
      "line-dasharray": [4, 4],
      "line-opacity": isDark ? 0.22 : 0.38,
    },
  });

  map.addSource("ways", { type: "geojson", data: cachedWays });
  map.addSource("buildings", { type: "geojson", data: buildingsData as unknown as GeoJSON.GeoJSON });
  map.addSource("entrances", { type: "geojson", data: cachedEntrances });
  map.addSource("barriers", { type: "geojson", data: cachedBarriers });
  map.addSource("last_mile", { type: "geojson", data: cachedLastMile });
  map.addSource("pois", { type: "geojson", data: cachedPois });
  map.addSource("route-drive", { type: "geojson", data: activeDriveFc });
  map.addSource("route-walk", { type: "geojson", data: activeWalkFc });

  // 0. Last-mile courtyard driveways & pedestrian walkways
  map.addLayer({
    id: "layer-ways-driveway",
    type: "line",
    source: "ways",
    filter: ["==", ["get", "category"], "driveway"],
    layout: { visibility: layerState.ways ? "visible" : "none" },
    paint: {
      "line-color": isDark ? "#7A8694" : "#94A3B8",
      "line-width": ["interpolate", ["linear"], ["zoom"], 14, 1, 17, 2.8],
      "line-opacity": isDark ? 0.42 : 0.65,
    },
  });

  map.addLayer({
    id: "layer-ways-footway",
    type: "line",
    source: "ways",
    filter: ["==", ["get", "category"], "footway"],
    layout: { visibility: layerState.ways ? "visible" : "none" },
    paint: {
      "line-color": isDark ? "#5EEAD4" : "#1C9A4B",
      "line-width": ["interpolate", ["linear"], ["zoom"], 14, 0.9, 17, 2],
      "line-dasharray": [2.5, 2.2],
      "line-opacity": isDark ? 0.48 : 0.55,
    },
  });

  // 1. Baseline OSM buildings (warm architectural light grey in Day mode like 2GIS; matte carbon in Night mode)
  map.addLayer({
    id: "buildings-osm-grey",
    type: "fill-extrusion",
    source: "buildings",
    filter: viewMode === "after" ? ["!=", ["get", "is_digitized"], true] : ["all"],
    paint: {
      "fill-extrusion-color": isDark
        ? ["interpolate", ["linear"], ["get", "osm_height"], 6, "#252830", 25, "#2F343E", 60, "#3A404D"]
        : ["interpolate", ["linear"], ["get", "osm_height"], 6, "#E2DDD5", 25, "#D6D1C7", 60, "#C9C3B8"],
      "fill-extrusion-height": ["get", "osm_height"],
      "fill-extrusion-base": 0,
      "fill-extrusion-opacity": isDark ? 0.9 : 0.92,
      "fill-extrusion-vertical-gradient": true,
    },
  });

  // 2. Digitized outline
  map.addLayer({
    id: "buildings-digitized-outline",
    type: "line",
    source: "buildings",
    filter: ["==", ["get", "is_digitized"], true],
    layout: { visibility: viewMode === "after" ? "visible" : "none" },
    paint: {
      "line-color": isDark ? "#FFFFFF" : "#1C9A4B",
      "line-width": 1.2,
      "line-opacity": isDark ? 0.25 : 0.45,
    },
  });

  // 3. Ground-floor plinth
  map.addLayer({
    id: "buildings-ground-floor",
    type: "fill-extrusion",
    source: "buildings",
    filter: ["all", ["==", ["get", "is_digitized"], true], [">", ["get", "ground_height"], 0]],
    layout: { visibility: viewMode === "after" ? "visible" : "none" },
    paint: {
      "fill-extrusion-color": ["get", "ground_color"],
      "fill-extrusion-base": 0,
      "fill-extrusion-height": ["get", "ground_height"],
      "fill-extrusion-opacity": 0.98,
      "fill-extrusion-vertical-gradient": true,
    },
  });

  // 4. Procedural 3D facade shaft
  map.addLayer({
    id: "buildings-facade-3d",
    type: "fill-extrusion",
    source: "buildings",
    filter: ["==", ["get", "is_digitized"], true],
    layout: { visibility: viewMode === "after" ? "visible" : "none" },
    paint: {
      "fill-extrusion-pattern": ["get", "facade_pattern"],
      "fill-extrusion-base": ["get", "ground_height"],
      "fill-extrusion-height": ["max", ["+", ["get", "ground_height"], 1], ["-", ["get", "render_height"], 0.7]],
      "fill-extrusion-opacity": 0.98,
      "fill-extrusion-vertical-gradient": true,
    },
  });

  // 5. Roof cap
  map.addLayer({
    id: "buildings-roof-cap",
    type: "fill-extrusion",
    source: "buildings",
    filter: ["==", ["get", "is_digitized"], true],
    layout: { visibility: viewMode === "after" ? "visible" : "none" },
    paint: {
      "fill-extrusion-color": ["get", "roof_color"],
      "fill-extrusion-base": ["max", 1, ["-", ["get", "render_height"], 0.7]],
      "fill-extrusion-height": ["get", "render_height"],
      "fill-extrusion-opacity": 1,
    },
  });

  // 6. Selected building highlight
  map.addLayer({
    id: "buildings-selected-outline",
    type: "line",
    source: "buildings",
    filter: selectedOsmId ? ["==", ["get", "osm_id"], selectedOsmId] : ["==", ["get", "osm_id"], "__none__"],
    paint: {
      "line-color": isDark ? "#FFFFFF" : "#1C9A4B",
      "line-width": 3,
    },
  });

  // 7. Entrances circles + 2GIS-style entrance number labels right on the map!
  map.addLayer({
    id: "layer-entrances",
    type: "circle",
    source: "entrances",
    layout: { visibility: layerState.entrances ? "visible" : "none" },
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 14, 3.5, 16.5, 8.5],
      "circle-color": "#1C9A4B",
      "circle-stroke-color": "#FFFFFF",
      "circle-stroke-width": 1.8,
    },
  });

  map.addLayer({
    id: "layer-entrances-label",
    type: "symbol",
    source: "entrances",
    minzoom: 15.6,
    layout: {
      visibility: layerState.entrances ? "visible" : "none",
      "text-field": ["get", "ref"],
      "text-font": ["Noto Sans Bold"],
      "text-size": 10.5,
      "text-allow-overlap": true,
    },
    paint: {
      "text-color": "#FFFFFF",
    },
  });

  // 8. Barriers / lift gates
  map.addLayer({
    id: "layer-barriers",
    type: "circle",
    source: "barriers",
    layout: { visibility: layerState.barriers ? "visible" : "none" },
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 14, 2.8, 17, 6],
      "circle-color": [
        "match",
        ["get", "access"],
        "delivery_ok",
        "#2563EB",
        "private",
        "#DC2626",
        "#D97706",
      ],
      "circle-stroke-color": "#FFFFFF",
      "circle-stroke-width": 1.4,
    },
  });

  // 9. Exact Drop-offs, Pedestrian Passages & Driveway/Roadblock Notes
  map.addLayer({
    id: "layer-last_mile",
    type: "circle",
    source: "last_mile",
    filter: ["in", ["get", "kind"], ["literal", ["dropoff", "passage", "driveway_note"]]],
    layout: { visibility: layerState.last_mile ? "visible" : "none" },
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 14, 4, 17, 7.5],
      "circle-color": [
        "match",
        ["get", "kind"],
        "dropoff",
        "#2563EB",
        "passage",
        "#7C3AED",
        "driveway_note",
        "#E11D48",
        "#64748B",
      ],
      "circle-stroke-color": "#FFFFFF",
      "circle-stroke-width": 1.8,
    },
  });

  // 10. POIs & 1st-floor organizations + clean labels on high zoom
  map.addLayer({
    id: "layer-pois",
    type: "circle",
    source: "pois",
    layout: { visibility: layerState.pois ? "visible" : "none" },
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 14, 2.4, 17, 4.8],
      "circle-color": isDark ? "#38BDF8" : "#0F766E",
      "circle-stroke-color": "#FFFFFF",
      "circle-stroke-width": 1.2,
    },
  });

  map.addLayer({
    id: "layer-pois-label",
    type: "symbol",
    source: "pois",
    minzoom: 16.8,
    layout: {
      visibility: layerState.pois ? "visible" : "none",
      "text-field": ["get", "name"],
      "text-font": ["Noto Sans Regular"],
      "text-size": 11,
      "text-offset": [0, 1.25],
      "text-anchor": "top",
    },
    paint: {
      "text-color": isDark ? "#E2E8F0" : "#1E293B",
      "text-halo-color": isDark ? "#0F172A" : "#FFFFFF",
      "text-halo-width": 1.4,
    },
  });

  // 11. Active Door-to-Door Route: Car leg (blue) + Walking tail (dashed green)
  map.addLayer({
    id: "route-drive-casing",
    type: "line",
    source: "route-drive",
    layout: { "line-cap": "round", "line-join": "round" },
    paint: {
      "line-color": "#FFFFFF",
      "line-width": 8.5,
      "line-opacity": isDark ? 0.35 : 0.85,
    },
  });
  map.addLayer({
    id: "route-drive-line",
    type: "line",
    source: "route-drive",
    layout: { "line-cap": "round", "line-join": "round" },
    paint: {
      "line-color": isDark ? "#4DA3FF" : "#2563EB",
      "line-width": 4.8,
      "line-opacity": 0.96,
    },
  });
  map.addLayer({
    id: "route-walk-line",
    type: "line",
    source: "route-walk",
    layout: { "line-cap": "round", "line-join": "round" },
    paint: {
      "line-color": isDark ? "#34C77B" : "#1C9A4B",
      "line-width": 4,
      "line-dasharray": [1.6, 1.8],
      "line-opacity": 0.98,
    },
  });
}

function wireMapInteractions(): void {
  const interactiveLayers = [
    "buildings-facade-3d",
    "buildings-roof-cap",
    "buildings-ground-floor",
    "buildings-osm-grey",
  ];
  const pointLayers = ["layer-last_mile", "layer-entrances", "layer-barriers"];

  map.on("mousemove", (ev) => {
    if (capture.isPickMode() || pinPickMode || routeOriginPickMode) {
      map.getCanvas().style.cursor = "crosshair";
      return;
    }
    const existing = [...interactiveLayers, ...pointLayers].filter((id) => map.getLayer(id));
    if (!existing.length) return;
    const hits = map.queryRenderedFeatures(ev.point, { layers: existing });
    map.getCanvas().style.cursor = hits.length ? "pointer" : "";
  });

  map.on("click", (ev) => {
    if (routeOriginPickMode) {
      routeOrigin = [ev.lngLat.lng, ev.lngLat.lat];
      userCoords = null;
      routeOriginName = `Точка на карте (${ev.lngLat.lat.toFixed(4)}, ${ev.lngLat.lng.toFixed(4)})`;
      routeOriginLabel.textContent = routeOriginName;
      setRouteOriginPickMode(false);
      if (activeRouteTarget) void buildAndDrawRoute(activeRouteTarget);
      return;
    }

    const existingInteractive = interactiveLayers.filter((id) => map.getLayer(id));
    const existingPoints = pointLayers.filter((id) => map.getLayer(id));

    if (pinPickMode) {
      const hits = existingInteractive.length
        ? map.queryRenderedFeatures(ev.point, { layers: existingInteractive })
        : [];
      const linkedOsm = hits[0]?.properties?.osm_id ? String(hits[0].properties.osm_id) : null;
      setPinPickMode(false);
      showSidebarView("pin");
      setPinCoordinate(ev.lngLat.lng, ev.lngLat.lat, linkedOsm);
      return;
    }

    if (capture.isPickMode()) {
      const hits = existingInteractive.length
        ? map.queryRenderedFeatures(ev.point, { layers: existingInteractive })
        : [];
      const top = hits[0];
      if (!top) return;
      const osmId = String(top.properties?.osm_id || "");
      const feat = buildingsIndex.get(osmId);
      if (!feat) return;
      setSelectedHighlight(osmId);
      capture.handleMapPickedBuilding(feat.properties);
      return;
    }

    const pinHits = existingPoints.length
      ? map.queryRenderedFeatures(ev.point, { layers: existingPoints })
      : [];
    if (pinHits.length) {
      const props = pinHits[0].properties || {};
      const coords = (pinHits[0].geometry as GeoJSON.Point).coordinates as [number, number];
      const title =
        props.kind === "dropoff"
          ? `Высадка авто${props.ref ? ` · ${props.ref}` : ""}`
          : props.kind === "passage"
          ? `Пеший проход${props.ref ? ` · ${props.ref}` : ""}`
          : props.kind === "driveway_note"
          ? `Заезд / проезд${props.ref ? ` · ${props.ref}` : ""}`
          : props.entrance
          ? `Подъезд ${props.ref || "?"}${props.flats ? ` (кв. ${props.flats})` : ""}`
          : `Шлагбаум / ворота${props.name ? ` · ${props.name}` : ""}`;
      const details = [
        props.access ? `Доступ: ${props.access}` : "",
        props.side ? `Сторона: ${props.side}` : "",
        props.note || "",
      ]
        .filter(Boolean)
        .join(" · ");

      new maplibregl.Popup({ closeButton: true, maxWidth: "260px" })
        .setLngLat(coords)
        .setHTML(
          `<div class="map-popup"><strong>${esc(title)}</strong>${
            details ? `<div class="muted">${esc(details)}</div>` : ""
          }</div>`
        )
        .addTo(map);
      if (props.osm_id && buildingsIndex.has(String(props.osm_id))) {
        selectBuildingById(String(props.osm_id), false, false);
        const feat = buildingsIndex.get(String(props.osm_id));
        if (feat) renderBuildingCard(feat.properties, "entrances");
      }
      return;
    }

    const hits = existingInteractive.length
      ? map.queryRenderedFeatures(ev.point, { layers: existingInteractive })
      : [];
    const top = hits[0];
    if (!top) return;
    const osmId = String(top.properties?.osm_id || "");
    const feat = buildingsIndex.get(osmId);
    if (!feat) return;

    setSelectedHighlight(osmId);
    renderBuildingCard(feat.properties, "info");
  });
}

async function reloadAllData(): Promise<void> {
  const [health, stats, rawBuildings, ways, entrances, barriers, lastMile, pois] = await Promise.all([
    fetchHealth(),
    fetchStats(),
    fetchBuildings(),
    fetchLayer("ways"),
    fetchLayer("entrances"),
    fetchLayer("barriers"),
    fetchLayer("last_mile"),
    fetchLayer("pois"),
  ]);

  cachedWays = ways;
  cachedEntrances = entrances;
  cachedBarriers = barriers;
  cachedLastMile = lastMile;
  cachedPois = pois;

  buildingsData = prepareProceduralBuildings(map, rawBuildings);
  buildingsIndex.clear();
  for (const f of buildingsData.features) {
    buildingsIndex.set(f.properties.osm_id, f);
  }

  // Update home coverage & recent captures feed
  const covText = document.getElementById("coverage-text")!;
  const covPct = document.getElementById("coverage-pct-label")!;
  const covFill = document.getElementById("coverage-fill")!;
  const vlmBadge = document.getElementById("vlm-badge");
  const recentList = document.getElementById("recent-list")!;

  const lmCount = stats.community_added.total_last_mile_points || 0;
  covPct.textContent = `${stats.coverage_pct}%`;
  covText.textContent = `${stats.digitized_buildings} из ${stats.total_buildings} домов в 3D · +${lmCount} точек логистики · ${
    (stats.osm_baseline as { ways?: number }).ways || 0
  } проездов`;
  covFill.style.width = `${Math.max(4, stats.coverage_pct)}%`;

  if (vlmBadge) {
    vlmBadge.textContent =
      health.vlm_mode === "local_color_fallback" ? "VLM: локальный" : health.vlm_mode;
  }

  recentList.innerHTML = stats.recent_captures
    .slice(0, 6)
    .map(
      (rc) => `
      <button class="list-row list-row-btn recent-jump" data-osm="${esc(rc.osm_id)}" type="button">
        <div>
          <strong>${esc(rc.name)}</strong>
          <div class="muted">${esc(rc.address || rc.osm_id)}</div>
        </div>
        <span class="tag-mono">${rc.levels} эт.</span>
      </button>
    `
    )
    .join("");

  recentList.querySelectorAll<HTMLButtonElement>(".recent-jump").forEach((b) => {
    b.addEventListener("click", () => {
      if (b.dataset.osm) selectBuildingById(b.dataset.osm, true, true);
    });
  });

  if (map.getSource("buildings")) {
    (map.getSource("buildings") as maplibregl.GeoJSONSource).setData(
      buildingsData as unknown as GeoJSON.GeoJSON
    );
    (map.getSource("ways") as maplibregl.GeoJSONSource).setData(ways);
    (map.getSource("entrances") as maplibregl.GeoJSONSource).setData(entrances);
    (map.getSource("barriers") as maplibregl.GeoJSONSource).setData(barriers);
    (map.getSource("last_mile") as maplibregl.GeoJSONSource).setData(lastMile);
    (map.getSource("pois") as maplibregl.GeoJSONSource).setData(pois);
  } else {
    attachAllLayersToMap();
  }

  if (selectedOsmId && activeView === "building" && buildingsIndex.has(selectedOsmId)) {
    renderBuildingCard(buildingsIndex.get(selectedOsmId)!.properties, activeBuildingTab);
  }
}

/* ---------- Theme Switcher (Daylight 2GIS <-> Night) & Controls ---------- */

function switchTheme(next: "light" | "dark"): void {
  if (theme === next) return;
  theme = next;
  document.documentElement.dataset.theme = next;
  document.getElementById("theme-icon-moon")?.classList.toggle("hidden", next === "dark");
  document.getElementById("theme-icon-sun")?.classList.toggle("hidden", next === "light");

  map.setStyle(next === "light" ? LIGHT_STYLE_URL : DARK_STYLE_URL);
  map.once("style.load", () => {
    attachAllLayersToMap();
  });
}

function wireControls(): void {
  document.getElementById("brand-home-btn")?.addEventListener("click", () => {
    showSidebarView("home");
    setSelectedHighlight(null);
  });

  document.getElementById("sidebar-collapse-btn")?.addEventListener("click", () => {
    sidebarEl.classList.toggle("collapsed");
  });

  document.getElementById("building-back-btn")?.addEventListener("click", () => {
    showSidebarView("home");
    setSelectedHighlight(null);
  });

  document.getElementById("insp-route-btn")?.addEventListener("click", () => {
    if (selectedOsmId) void buildAndDrawRoute({ osmId: selectedOsmId });
  });
  document.getElementById("insp-add-pin-btn")?.addEventListener("click", () => {
    openPinView(selectedOsmId);
  });
  document.getElementById("insp-update-btn")?.addEventListener("click", () => {
    const feat = selectedOsmId ? buildingsIndex.get(selectedOsmId) : null;
    capture.open(feat?.properties);
  });

  document.querySelectorAll<HTMLButtonElement>(".tab-btn").forEach((b) => {
    b.addEventListener("click", () => {
      if (!selectedOsmId) return;
      const feat = buildingsIndex.get(selectedOsmId);
      if (feat) renderBuildingCard(feat.properties, b.dataset.tab as BuildingTab);
    });
  });

  // Route panel controls
  document.getElementById("quick-route-btn")?.addEventListener("click", () => {
    showSidebarView("route");
    if (!activeRouteTarget && selectedOsmId) {
      void buildAndDrawRoute({ osmId: selectedOsmId });
    }
  });
  document.getElementById("route-back-btn")?.addEventListener("click", () => {
    showSidebarView(selectedOsmId ? "building" : "home");
  });
  document.getElementById("clear-route-btn")?.addEventListener("click", () => clearRoute());
  document.getElementById("route-mode-car")?.addEventListener("click", () => {
    routeMode = "car_to_door";
    document.getElementById("route-mode-car")?.classList.add("active");
    document.getElementById("route-mode-foot")?.classList.remove("active");
    if (activeRouteTarget) void buildAndDrawRoute(activeRouteTarget);
  });
  document.getElementById("route-mode-foot")?.addEventListener("click", () => {
    routeMode = "foot";
    document.getElementById("route-mode-foot")?.classList.add("active");
    document.getElementById("route-mode-car")?.classList.remove("active");
    if (activeRouteTarget) void buildAndDrawRoute(activeRouteTarget);
  });
  document.getElementById("route-pick-origin")?.addEventListener("click", () => {
    setRouteOriginPickMode(true);
  });

  // Top-right map controls
  document.getElementById("mode-before")?.addEventListener("click", () => setViewMode("before"));
  document.getElementById("mode-after")?.addEventListener("click", () => setViewMode("after"));
  document.getElementById("theme-toggle-btn")?.addEventListener("click", () => {
    switchTheme(theme === "light" ? "dark" : "light");
  });

  document.getElementById("locate-me-btn")?.addEventListener("click", () => {
    if (!navigator.geolocation) return;
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        showUserMarker(pos.coords.longitude, pos.coords.latitude);
        map.flyTo({ center: [pos.coords.longitude, pos.coords.latitude], zoom: 17, pitch: 48, duration: 850 });
      },
      () => {},
      { enableHighAccuracy: true, timeout: 8000 }
    );
  });

  const layersBtn = document.getElementById("layers-toggle-btn")!;
  const layersPopover = document.getElementById("layers-popover")!;
  const layersCount = document.getElementById("layers-count")!;

  layersBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const isHidden = layersPopover.classList.toggle("hidden");
    layersBtn.setAttribute("aria-expanded", String(!isHidden));
  });

  document.addEventListener("click", (ev) => {
    if (!(ev.target as HTMLElement).closest(".layers-menu-wrap")) {
      layersPopover.classList.add("hidden");
      layersBtn.setAttribute("aria-expanded", "false");
    }
  });

  document.querySelectorAll<HTMLButtonElement>(".layer-row[data-layer]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.dataset.layer as keyof typeof layerState;
      layerState[key] = !layerState[key];
      btn.classList.toggle("active", layerState[key]);
      const checkEl = btn.querySelector(".row-check");
      if (checkEl) checkEl.textContent = layerState[key] ? "Вкл" : "Выкл";
      layersCount.textContent = String(Object.values(layerState).filter(Boolean).length);

      const vis = layerState[key] ? "visible" : "none";
      if (key === "ways") {
        if (map.getLayer("layer-ways-driveway")) map.setLayoutProperty("layer-ways-driveway", "visibility", vis);
        if (map.getLayer("layer-ways-footway")) map.setLayoutProperty("layer-ways-footway", "visibility", vis);
      } else if (key === "entrances") {
        if (map.getLayer("layer-entrances")) map.setLayoutProperty("layer-entrances", "visibility", vis);
        if (map.getLayer("layer-entrances-label")) map.setLayoutProperty("layer-entrances-label", "visibility", vis);
      } else if (key === "pois") {
        if (map.getLayer("layer-pois")) map.setLayoutProperty("layer-pois", "visibility", vis);
        if (map.getLayer("layer-pois-label")) map.setLayoutProperty("layer-pois-label", "visibility", vis);
      } else {
        const lid = `layer-${key}`;
        if (map.getLayer(lid)) map.setLayoutProperty(lid, "visibility", vis);
      }
    });
  });

  // Home landmark tiles
  document.querySelectorAll<HTMLButtonElement>(".landmark-tile[data-fly]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.fly!;
      if (target === "overview") {
        map.flyTo({ center: ASTANA_CENTER, zoom: 15.2, pitch: 54, bearing: -18, duration: 900 });
        return;
      }
      selectBuildingById(target, true, true);
    });
  });

  // Open Data Modal
  document.getElementById("open-data-btn")?.addEventListener("click", async () => {
    openDataModal.classList.remove("hidden");
    changelogList.textContent = "Загружаем публичный журнал...";
    try {
      const entries = await fetchChangelog();
      if (!entries.length) {
        changelogList.innerHTML = `<div class="muted" style="padding:10px">Журнал пуст.</div>`;
        return;
      }
      changelogList.innerHTML = entries
        .map(
          (e) => `
          <div class="list-row">
            <div>
              <strong>${esc(e.summary)}</strong>
              <div class="muted">${esc(e.contributor)} · ${esc(e.source)}</div>
            </div>
            <span class="log-time">${esc(e.created_at.replace("T", " ").slice(0, 16))}</span>
          </div>
        `
        )
        .join("");
    } catch (err) {
      changelogList.textContent = `Ошибка загрузки: ${String(err)}`;
    }
  });

  document.getElementById("close-open-data-modal")?.addEventListener("click", () => {
    openDataModal.classList.add("hidden");
  });
  openDataModal.addEventListener("click", (ev) => {
    if (ev.target === openDataModal) openDataModal.classList.add("hidden");
  });
}

function bootstrap(): void {
  map = new maplibregl.Map({
    container: "map",
    style: LIGHT_STYLE_URL,
    center: ASTANA_CENTER,
    zoom: 15.4,
    pitch: 54,
    bearing: -18,
    antialias: true,
    maxPitch: 75,
  });

  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "bottom-right");
  wireControls();
  wirePinControls();
  wireSearch();
  wireMapInteractions();

  map.on("load", () => {
    void reloadAllData().catch((err) => {
      const covText = document.getElementById("coverage-text")!;
      covText.textContent = `Ошибка API: ${String(err)}`;
    });
  });
}

bootstrap();
