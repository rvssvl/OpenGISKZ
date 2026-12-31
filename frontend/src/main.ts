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
import { prepareProceduralBuildings } from "./procedural3d";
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

// 100% open-source, keyless vector basemap powered by OpenFreeMap + OpenStreetMap
const DARK_STYLE_URL = "https://tiles.openfreemap.org/styles/dark";

let map: maplibregl.Map;
let buildingsData: BuildingsGeoJSON | null = null;
const buildingsIndex = new Map<string, BuildingFeature>();
let viewMode: "before" | "after" = "after";
let selectedOsmId: string | null = null;
let userMarker: maplibregl.Marker | null = null;
let userCoords: [number, number] | null = null;
let searchMarker: maplibregl.Marker | null = null;
let draftPinMarker: maplibregl.Marker | null = null;

// Door-to-door routing state
let routeOriginPickMode = false;
let routeOrigin: [number, number] = [71.4197, 51.1314]; // Default Left Bank start (Kazmedia / Konaeva)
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

const routeCard = document.getElementById("route-card")!;
const routeEngineBadge = document.getElementById("route-engine-badge")!;
const routeTitleEl = document.getElementById("route-title")!;
const routeStatsEl = document.getElementById("route-stats")!;
const routeNotesEl = document.getElementById("route-notes")!;

const inspectorEl = document.getElementById("inspector-panel")!;
const inspBadge = document.getElementById("insp-status-badge")!;
const inspTitle = document.getElementById("insp-title")!;
const inspSubtitle = document.getElementById("insp-subtitle")!;
const inspBody = document.getElementById("insp-body")!;

const pinDrawer = document.getElementById("pin-drawer")!;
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

document.getElementById("close-inspector-btn")?.addEventListener("click", () => {
  inspectorEl.classList.add("hidden");
  setSelectedHighlight(null);
});

const capture = new CaptureController({
  onSelectBuilding: (osmId, fly) => {
    selectBuildingById(osmId, Boolean(fly), false);
  },
  onUserLocation: (lon, lat) => {
    showUserMarker(lon, lat);
    map.flyTo({ center: [lon, lat], zoom: 17.2, pitch: 58, duration: 900 });
  },
  onPickModeChange: (active) => {
    if (active) {
      pinPickMode = false;
      pinDrawer.classList.add("hidden");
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

  map.setFilter(
    "buildings-osm-grey",
    isAfter ? ["!=", ["get", "is_digitized"], true] : ["all"]
  );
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
  };
  return m[access] || access;
}

function renderInspector(props: BuildingProps): void {
  pinDrawer.classList.add("hidden");
  capture.close();
  inspectorEl.classList.remove("hidden");
  inspTitle.textContent = props.display_name || props.osm_id;
  inspSubtitle.textContent = props.address || props.osm_id;

  const exactPts = props.last_mile_points || [];
  const exactEntrances = exactPts.filter((pt) => pt.kind === "entrance");

  const exactPointsHtml = exactPts.length
    ? `
      <div class="insp-section">
        <div class="section-label">Точки последней мили (${exactPts.length})</div>
        <div class="list-stack">
          ${exactPts
            .map((pt) => {
              const km = kindMeta(pt.kind);
              return `
                <div class="list-row">
                  <div>
                    <div class="row-head">
                      <span class="inline-icon">${km.icon}</span>
                      <strong>${km.label}${pt.ref ? ` ${esc(pt.ref)}` : ""}</strong>
                      ${pt.flats ? `<span class="muted mono-text">кв. ${esc(pt.flats)}</span>` : ""}
                    </div>
                    ${pt.note ? `<div class="muted">${esc(pt.note)}</div>` : ""}
                  </div>
                  <span class="tag-mono">${formatAccessRu(pt.access)}</span>
                </div>
              `;
            })
            .join("")}
        </div>
      </div>
    `
    : "";

  const entranceRouteButtons = exactEntrances.length
    ? `<div class="ent-route-row">${exactEntrances
        .map(
          (pt) =>
            `<button class="btn-secondary btn-sm insp-ent-route" data-ref="${esc(
              pt.ref
            )}" type="button">${ICONS.route}<span>Подъезд ${esc(pt.ref)}</span></button>`
        )
        .join("")}</div>`
    : "";

  if (props.is_digitized && props.passport) {
    const p = props.passport;
    inspBadge.textContent = "Оцифрован · 3D-паспорт и логистика";
    inspBadge.className = "status-dot-label is-live";

    const signageHtml = p.ground_floor.signage.length
      ? `<div class="list-stack">${p.ground_floor.signage
          .map(
            (s) =>
              `<div class="list-row"><strong>${esc(s.name)}</strong><span class="tag-mono">${esc(
                s.category
              )} · ${s.floor} эт.</span></div>`
          )
          .join("")}</div>`
      : `<div class="muted">${
          p.ground_floor.has_commercial ? "Коммерческий 1-й этаж (вывески уточняются)" : "Жилой 1-й этаж"
        }</div>`;

    const barriersHtml = p.logistics.barriers.length
      ? p.logistics.barriers
          .map(
            (b) =>
              `<div class="note-line note-warn"><span class="inline-icon">${ICONS.alert}</span><span>${esc(
                b.note || `${b.kind} (${b.access})`
              )}</span></div>`
          )
          .join("")
      : "";

    inspBody.innerHTML = `
      ${
        p.meta.preview_url
          ? `<img class="preview-thumb" src="${p.meta.preview_url}" alt="Заблюренный кадр фасада" />`
          : ""
      }

      <div class="action-stack">
        <button id="insp-route-btn" class="btn-primary" type="button">${ICONS.route}<span>Маршрут до подъезда</span></button>
        ${entranceRouteButtons}
      </div>

      ${p.meta.summary_ru ? `<p class="body-copy">${esc(p.meta.summary_ru)}</p>` : ""}

      <div class="kv-grid">
        <div class="kv-cell"><span>Этажность</span><strong>${p.levels} эт. / ${p.height_m} м</strong></div>
        <div class="kv-cell"><span>Материал</span><strong>${esc(p.facade.material)}</strong></div>
        <div class="kv-cell"><span>Остекление</span><strong>${esc(p.facade.window_style)}</strong></div>
        <div class="kv-cell"><span>Источник</span><strong>${esc(p.meta.contributor)}</strong></div>
      </div>

      ${exactPointsHtml}

      ${
        barriersHtml || p.logistics.dropoff_note
          ? `<div class="insp-section">
              <div class="section-label">Подъезд и высадка</div>
              ${barriersHtml}
              ${
                p.logistics.dropoff_note
                  ? `<div class="note-line note-info"><span class="inline-icon">${ICONS.car}</span><span>${esc(
                      p.logistics.dropoff_note
                    )}</span></div>`
                  : ""
              }
            </div>`
          : ""
      }

      <div class="insp-section">
        <div class="section-label">1-й этаж и вывески</div>
        ${signageHtml}
      </div>

      <div class="swatch-row">
        <span class="swatch-chip"><i style="background:${p.facade.primary_color}"></i>${p.facade.primary_color}</span>
        <span class="swatch-chip"><i style="background:${p.facade.accent_color}"></i>Акцент</span>
        <span class="swatch-chip"><i style="background:${p.ground_floor.color}"></i>1-й эт.</span>
      </div>

      <div class="action-stack">
        <button id="insp-add-pin-btn" class="btn-secondary" type="button">${ICONS.pin}<span>Добавить точку логистики</span></button>
        <div class="two-col">
          ${
            p.meta.card_url
              ? `<button id="insp-open-card" class="btn-subtle btn-sm" type="button">${ICONS.card}<span>Было / Стало</span></button>`
              : ""
          }
          <button id="insp-update-btn" class="btn-subtle btn-sm" type="button">${ICONS.video}<span>Обновить 3D</span></button>
        </div>
      </div>
    `;

    if (p.meta.card_url) {
      document.getElementById("insp-open-card")?.addEventListener("click", () => {
        openCardModal(p.meta.card_url!);
      });
    }
  } else {
    inspBadge.textContent = "Базовый контур OSM · нет 3D-паспорта";
    inspBadge.className = "status-dot-label";
    inspBody.innerHTML = `
      <div class="action-stack">
        <button id="insp-route-btn" class="btn-primary" type="button">${ICONS.route}<span>Маршрут до здания</span></button>
        ${entranceRouteButtons}
      </div>

      <p class="body-copy">
        У этого здания ещё нет фасадного паспорта и размеченных входов. Можно отметить подъезд за 2 клика или снять 15-секундное видео на месте.
      </p>

      ${exactPointsHtml}

      <div class="kv-grid">
        <div class="kv-cell"><span>Высота OSM</span><strong>${
          props.has_osm_height ? `${props.osm_height} м (${props.osm_levels || "?"} эт.)` : "нет данных"
        }</strong></div>
        <div class="kv-cell"><span>Фасад OSM</span><strong>${props.has_osm_facade ? "есть" : "нет"}</strong></div>
        <div class="kv-cell"><span>Тип</span><strong>${esc(props.building_type)}</strong></div>
        <div class="kv-cell"><span>OSM ID</span><strong>${esc(props.osm_id)}</strong></div>
      </div>

      <div class="action-stack">
        <button id="insp-add-pin-btn" class="btn-secondary" type="button">${ICONS.pin}<span>Отметить подъезд / шлагбаум</span></button>
        <button id="insp-update-btn" class="btn-subtle" type="button">${ICONS.video}<span>Оцифровать 3D-фасад</span></button>
      </div>
    `;
  }

  document.getElementById("insp-route-btn")?.addEventListener("click", () => {
    void buildAndDrawRoute({ osmId: props.osm_id });
  });
  document.querySelectorAll<HTMLButtonElement>(".insp-ent-route").forEach((b) => {
    b.addEventListener("click", () => {
      void buildAndDrawRoute({ osmId: props.osm_id, entranceRef: b.dataset.ref || null });
    });
  });
  document.getElementById("insp-add-pin-btn")?.addEventListener("click", () => {
    openPinDrawer(props.osm_id);
  });
  document.getElementById("insp-update-btn")?.addEventListener("click", () => {
    inspectorEl.classList.add("hidden");
    capture.open(props);
  });
}

function selectBuildingById(osmId: string, fly: boolean, openPanel = true): void {
  const feat = buildingsIndex.get(osmId);
  if (!feat) return;
  setSelectedHighlight(osmId);
  if (openPanel) renderInspector(feat.properties);
  if (fly && feat.properties.centroid) {
    map.flyTo({
      center: feat.properties.centroid,
      zoom: 17.4,
      pitch: 56,
      bearing: -18,
      duration: 900,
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
    pinDrawer.classList.add("hidden");
    inspectorEl.classList.add("hidden");
    pickToastText.textContent = "Кликните по стене подъезда, шлагбауму или месту остановки авто";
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

function openPinDrawer(prelinkedOsmId?: string | null): void {
  capture.close();
  inspectorEl.classList.add("hidden");
  pinDrawer.classList.remove("hidden");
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
    openPinDrawer(selectedOsmId);
    if (!pinCoord) setPinPickMode(true);
  });
  document.getElementById("close-pin-btn")?.addEventListener("click", () => {
    pinDrawer.classList.add("hidden");
    setPinPickMode(false);
  });
  document.getElementById("btn-pin-pick")?.addEventListener("click", () => setPinPickMode(true));
  document.getElementById("cancel-pick-btn")?.addEventListener("click", () => {
    if (pinPickMode) {
      setPinPickMode(false);
      pinDrawer.classList.remove("hidden");
    }
    if (routeOriginPickMode) {
      setRouteOriginPickMode(false);
    }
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
      if (saved.osm_id) selectBuildingById(saved.osm_id, false, true);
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
        map.flyTo({ center: [lon, lat], zoom: 17.8, pitch: 52, duration: 850 });
        if (item.type === "building" && item.osm_id) {
          selectBuildingById(item.osm_id, false, true);
          if (item.matched_entrance?.ref) {
            void buildAndDrawRoute({
              osmId: item.osm_id,
              entranceRef: item.matched_entrance.ref,
            });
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

/* ---------- Door-to-Door Last-Mile Routing ---------- */

function clearRoute(): void {
  activeRouteTarget = null;
  routeCard.classList.add("hidden");
  while (routeMarkers.length) {
    routeMarkers.pop()?.remove();
  }
  const emptyFc: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };
  if (map?.getSource("route-drive")) {
    (map.getSource("route-drive") as maplibregl.GeoJSONSource).setData(emptyFc);
  }
  if (map?.getSource("route-walk")) {
    (map.getSource("route-walk") as maplibregl.GeoJSONSource).setData(emptyFc);
  }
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
  const mins = Math.round(s / 60);
  return `${mins} мин`;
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
  const origin = userCoords || routeOrigin;
  routeCard.classList.remove("hidden");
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

    const driveFc: GeoJSON.FeatureCollection = res.drive_geojson
      ? {
          type: "FeatureCollection",
          features: [{ type: "Feature", properties: {}, geometry: res.drive_geojson }],
        }
      : { type: "FeatureCollection", features: [] };

    const walkFc: GeoJSON.FeatureCollection = {
      type: "FeatureCollection",
      features: [{ type: "Feature", properties: {}, geometry: res.walk_geojson }],
    };

    (map.getSource("route-drive") as maplibregl.GeoJSONSource)?.setData(driveFc);
    (map.getSource("route-walk") as maplibregl.GeoJSONSource)?.setData(walkFc);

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
      padding: { top: 120, bottom: 120, left: 70, right: 420 },
      pitch: 50,
      duration: 850,
    });

    const entLabel = res.target.entrance_ref
      ? ` · Подъезд ${res.target.entrance_ref}${res.target.flats ? ` (кв. ${res.target.flats})` : ""}`
      : "";
    routeEngineBadge.textContent =
      res.engine === "osrm+local_osm_walkway"
        ? "OSRM + OSM дворы"
        : "Локальный граф OSM";
    routeTitleEl.textContent = `${res.target.title}${entLabel}`;

    if (res.mode === "car_to_door") {
      routeStatsEl.innerHTML = `
        <div class="route-metric">
          <span class="route-metric-label">${ICONS.car} Авто до высадки</span>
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

function wireRouteControls(): void {
  document.getElementById("close-route-btn")?.addEventListener("click", () => clearRoute());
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
}

/* ---------- Open Data Transparency Modal ---------- */

function wireOpenDataModal(): void {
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
          <div class="log-row">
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

/* ---------- Map Layers ---------- */

function initShowcaseBoundaryLayer(): void {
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
      "line-color": "#FFFFFF",
      "line-width": 1.2,
      "line-dasharray": [4, 4],
      "line-opacity": 0.22,
    },
  });
}

function addMapLayers(
  buildings: BuildingsGeoJSON,
  ways: GeoJSON.FeatureCollection,
  entrances: GeoJSON.FeatureCollection,
  barriers: GeoJSON.FeatureCollection,
  lastMile: GeoJSON.FeatureCollection,
  pois: GeoJSON.FeatureCollection
): void {
  initShowcaseBoundaryLayer();

  map.addSource("ways", { type: "geojson", data: ways });
  map.addSource("buildings", { type: "geojson", data: buildings as unknown as GeoJSON.GeoJSON });
  map.addSource("entrances", { type: "geojson", data: entrances });
  map.addSource("barriers", { type: "geojson", data: barriers });
  map.addSource("last_mile", { type: "geojson", data: lastMile });
  map.addSource("pois", { type: "geojson", data: pois });
  map.addSource("route-drive", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
  map.addSource("route-walk", { type: "geojson", data: { type: "FeatureCollection", features: [] } });

  // 0. Last-mile courtyard driveways & pedestrian walkways
  map.addLayer({
    id: "layer-ways-driveway",
    type: "line",
    source: "ways",
    filter: ["==", ["get", "category"], "driveway"],
    paint: {
      "line-color": "#7A8694",
      "line-width": ["interpolate", ["linear"], ["zoom"], 14, 1, 17, 2.6],
      "line-opacity": 0.42,
    },
  });

  map.addLayer({
    id: "layer-ways-footway",
    type: "line",
    source: "ways",
    filter: ["==", ["get", "category"], "footway"],
    paint: {
      "line-color": "#5EEAD4",
      "line-width": ["interpolate", ["linear"], ["zoom"], 14, 0.8, 17, 1.8],
      "line-dasharray": [2.5, 2.5],
      "line-opacity": 0.45,
    },
  });

  // 1. Matte architectural carbon-grey OSM baseline buildings
  map.addLayer({
    id: "buildings-osm-grey",
    type: "fill-extrusion",
    source: "buildings",
    filter: ["!=", ["get", "is_digitized"], true],
    paint: {
      "fill-extrusion-color": [
        "interpolate",
        ["linear"],
        ["get", "osm_height"],
        6,
        "#252830",
        25,
        "#2E323C",
        60,
        "#383D49",
      ],
      "fill-extrusion-height": ["get", "osm_height"],
      "fill-extrusion-base": 0,
      "fill-extrusion-opacity": 0.9,
      "fill-extrusion-vertical-gradient": true,
    },
  });

  // 2. Subtle hairline base outline for digitized buildings (no neon glow)
  map.addLayer({
    id: "buildings-digitized-outline",
    type: "line",
    source: "buildings",
    filter: ["==", ["get", "is_digitized"], true],
    paint: {
      "line-color": "#FFFFFF",
      "line-width": 1.2,
      "line-opacity": 0.28,
    },
  });

  // 3. Digitized building ground-floor plinth
  map.addLayer({
    id: "buildings-ground-floor",
    type: "fill-extrusion",
    source: "buildings",
    filter: ["all", ["==", ["get", "is_digitized"], true], [">", ["get", "ground_height"], 0]],
    paint: {
      "fill-extrusion-color": ["get", "ground_color"],
      "fill-extrusion-base": 0,
      "fill-extrusion-height": ["get", "ground_height"],
      "fill-extrusion-opacity": 0.98,
      "fill-extrusion-vertical-gradient": true,
    },
  });

  // 4. Digitized building parametric facade shaft
  map.addLayer({
    id: "buildings-facade-3d",
    type: "fill-extrusion",
    source: "buildings",
    filter: ["==", ["get", "is_digitized"], true],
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
    paint: {
      "fill-extrusion-color": ["get", "roof_color"],
      "fill-extrusion-base": ["max", 1, ["-", ["get", "render_height"], 0.7]],
      "fill-extrusion-height": ["get", "render_height"],
      "fill-extrusion-opacity": 1,
    },
  });

  // 6. Selected building crisp white outline
  map.addLayer({
    id: "buildings-selected-outline",
    type: "line",
    source: "buildings",
    filter: ["==", ["get", "osm_id"], "__none__"],
    paint: {
      "line-color": "#FFFFFF",
      "line-width": 2.6,
    },
  });

  // 7. Entrances layer
  map.addLayer({
    id: "layer-entrances",
    type: "circle",
    source: "entrances",
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 14, 3, 17, 6.5],
      "circle-color": "#34C77B",
      "circle-stroke-color": "#0C0D0F",
      "circle-stroke-width": 1.6,
    },
  });

  // 8. Barriers / lift gates layer
  map.addLayer({
    id: "layer-barriers",
    type: "circle",
    source: "barriers",
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 14, 2.6, 17, 5.5],
      "circle-color": [
        "match",
        ["get", "access"],
        "delivery_ok",
        "#4DA3FF",
        "private",
        "#E05252",
        "#E5953A",
      ],
      "circle-stroke-color": "#0C0D0F",
      "circle-stroke-width": 1.4,
    },
  });

  // 9. Exact Drop-offs & Pedestrian Passages
  map.addLayer({
    id: "layer-last_mile",
    type: "circle",
    source: "last_mile",
    filter: ["in", ["get", "kind"], ["literal", ["dropoff", "passage"]]],
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 14, 3.5, 17, 7],
      "circle-color": [
        "match",
        ["get", "kind"],
        "dropoff",
        "#4DA3FF",
        "passage",
        "#C4B5FD",
        "#94A3B8",
      ],
      "circle-stroke-color": "#FFFFFF",
      "circle-stroke-width": 1.6,
    },
  });

  // 10. POIs & ground-floor signage layer
  map.addLayer({
    id: "layer-pois",
    type: "circle",
    source: "pois",
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 14, 2.2, 17, 4.5],
      "circle-color": "#CBD5E1",
      "circle-stroke-color": "#0C0D0F",
      "circle-stroke-width": 1.2,
    },
  });

  // 11. Active Door-to-Door Route: Car leg + Pedestrian tail
  map.addLayer({
    id: "route-drive-casing",
    type: "line",
    source: "route-drive",
    layout: { "line-cap": "round", "line-join": "round" },
    paint: {
      "line-color": "#0C0D0F",
      "line-width": 8,
      "line-opacity": 0.65,
    },
  });
  map.addLayer({
    id: "route-drive-line",
    type: "line",
    source: "route-drive",
    layout: { "line-cap": "round", "line-join": "round" },
    paint: {
      "line-color": "#4DA3FF",
      "line-width": 4.2,
      "line-opacity": 0.96,
    },
  });
  map.addLayer({
    id: "route-walk-line",
    type: "line",
    source: "route-walk",
    layout: { "line-cap": "round", "line-join": "round" },
    paint: {
      "line-color": "#34C77B",
      "line-width": 3.6,
      "line-dasharray": [1.5, 1.8],
      "line-opacity": 0.98,
    },
  });

  const interactiveLayers = [
    "buildings-facade-3d",
    "buildings-roof-cap",
    "buildings-ground-floor",
    "buildings-osm-grey",
  ];
  const pointLayers = ["layer-last_mile", "layer-entrances", "layer-barriers"];

  for (const lid of [...interactiveLayers, ...pointLayers]) {
    map.on("mouseenter", lid, () => {
      if (!capture.isPickMode() && !pinPickMode && !routeOriginPickMode) {
        map.getCanvas().style.cursor = "pointer";
      }
    });
    map.on("mouseleave", lid, () => {
      if (!capture.isPickMode() && !pinPickMode && !routeOriginPickMode) {
        map.getCanvas().style.cursor = "";
      }
    });
  }

  map.on("click", (ev) => {
    if (routeOriginPickMode) {
      routeOrigin = [ev.lngLat.lng, ev.lngLat.lat];
      userCoords = null;
      setRouteOriginPickMode(false);
      if (activeRouteTarget) void buildAndDrawRoute(activeRouteTarget);
      return;
    }

    if (pinPickMode) {
      const hits = map.queryRenderedFeatures(ev.point, { layers: interactiveLayers });
      const linkedOsm = hits[0]?.properties?.osm_id ? String(hits[0].properties.osm_id) : null;
      setPinPickMode(false);
      pinDrawer.classList.remove("hidden");
      setPinCoordinate(ev.lngLat.lng, ev.lngLat.lat, linkedOsm);
      return;
    }

    if (capture.isPickMode()) {
      const hits = map.queryRenderedFeatures(ev.point, { layers: interactiveLayers });
      const top = hits[0];
      if (!top) return;
      const osmId = String(top.properties?.osm_id || "");
      const feat = buildingsIndex.get(osmId);
      if (!feat) return;
      setSelectedHighlight(osmId);
      capture.handleMapPickedBuilding(feat.properties);
      return;
    }

    const pinHits = map.queryRenderedFeatures(ev.point, { layers: pointLayers });
    if (pinHits.length) {
      const props = pinHits[0].properties || {};
      const coords = (pinHits[0].geometry as GeoJSON.Point).coordinates as [number, number];
      const title =
        props.kind === "dropoff"
          ? `Высадка авто${props.ref ? ` · ${props.ref}` : ""}`
          : props.kind === "passage"
          ? `Пеший проход${props.ref ? ` · ${props.ref}` : ""}`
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
        selectBuildingById(String(props.osm_id), false, true);
      }
      return;
    }

    const hits = map.queryRenderedFeatures(ev.point, { layers: interactiveLayers });
    const top = hits[0];
    if (!top) return;
    const osmId = String(top.properties?.osm_id || "");
    const feat = buildingsIndex.get(osmId);
    if (!feat) return;

    setSelectedHighlight(osmId);
    renderInspector(feat.properties);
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

  buildingsData = prepareProceduralBuildings(map, rawBuildings);
  buildingsIndex.clear();
  for (const f of buildingsData.features) {
    buildingsIndex.set(f.properties.osm_id, f);
  }

  const covText = document.getElementById("coverage-text")!;
  const covFill = document.getElementById("coverage-fill")!;
  const vlmBadge = document.getElementById("vlm-badge");
  const lmCount = stats.community_added.total_last_mile_points || 0;
  covText.textContent = `3D ${stats.digitized_buildings}/${stats.total_buildings} · точки +${lmCount} · проезды ${
    (stats.osm_baseline as { ways?: number }).ways || 0
  }`;
  covFill.style.width = `${Math.max(3, stats.coverage_pct)}%`;
  if (vlmBadge) {
    vlmBadge.textContent =
      health.vlm_mode === "local_color_fallback" ? "VLM: локальный" : health.vlm_mode;
  }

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
    addMapLayers(buildingsData, ways, entrances, barriers, lastMile, pois);
  }

  if (selectedOsmId && buildingsIndex.has(selectedOsmId)) {
    renderInspector(buildingsIndex.get(selectedOsmId)!.properties);
  }
}

function wireHudControls(): void {
  document.getElementById("mode-before")?.addEventListener("click", () => setViewMode("before"));
  document.getElementById("mode-after")?.addEventListener("click", () => setViewMode("after"));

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

      const activeTotal = Object.values(layerState).filter(Boolean).length;
      layersCount.textContent = String(activeTotal);

      const vis = layerState[key] ? "visible" : "none";
      if (key === "ways") {
        if (map.getLayer("layer-ways-driveway")) map.setLayoutProperty("layer-ways-driveway", "visibility", vis);
        if (map.getLayer("layer-ways-footway")) map.setLayoutProperty("layer-ways-footway", "visibility", vis);
      } else {
        const lid = `layer-${key}`;
        if (map.getLayer(lid)) map.setLayoutProperty(lid, "visibility", vis);
      }
    });
  });

  document.querySelectorAll<HTMLButtonElement>(".quick-btn[data-fly]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.fly!;
      if (target === "overview") {
        map.flyTo({ center: ASTANA_CENTER, zoom: 15.1, pitch: 56, bearing: -20, duration: 900 });
        return;
      }
      selectBuildingById(target, true, true);
    });
  });
}

function bootstrap(): void {
  map = new maplibregl.Map({
    container: "map",
    style: DARK_STYLE_URL,
    center: ASTANA_CENTER,
    zoom: 15.3,
    pitch: 55,
    bearing: -20,
    antialias: true,
    maxPitch: 78,
  });

  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "bottom-right");
  wireHudControls();
  wirePinControls();
  wireSearch();
  wireOpenDataModal();
  wireRouteControls();

  map.on("load", () => {
    void reloadAllData().catch((err) => {
      const covText = document.getElementById("coverage-text")!;
      covText.textContent = `Ошибка API: ${String(err)}`;
    });
  });
}

bootstrap();
