import { fetchJob, fetchNearestBuildings, submitCapture } from "./api";
import type { BuildingProps, CaptureJobStatus, NearestCandidate } from "./types";

export interface CaptureControllerDeps {
  onOpenView?: () => void;
  onCloseView?: () => void;
  onSelectBuilding: (osmId: string, fly?: boolean) => void;
  onUserLocation: (lon: number, lat: number) => void;
  onPickModeChange: (active: boolean) => void;
  onCaptureDone: (job: CaptureJobStatus) => Promise<void>;
  onOpenCardModal: (cardUrl: string) => void;
}

export class CaptureController {
  private drawer = document.getElementById("capture-drawer")!;
  private geoStatus = document.getElementById("geo-status")!;
  private nearestList = document.getElementById("nearest-list")!;
  private selectedTargetEl = document.getElementById("selected-target")!;
  private mediaInput = document.getElementById("media-input") as HTMLInputElement;
  private mediaLabel = document.getElementById("media-label")!;
  private contributorInput = document.getElementById("contributor-input") as HTMLInputElement;
  private noteInput = document.getElementById("note-input") as HTMLInputElement;
  private submitBtn = document.getElementById("submit-capture-btn") as HTMLButtonElement;
  private form = document.getElementById("capture-form") as HTMLFormElement;
  private jobBox = document.getElementById("job-progress-box")!;
  private jobStage = document.getElementById("job-stage")!;
  private jobPct = document.getElementById("job-pct")!;
  private jobBar = document.getElementById("job-bar")!;
  private jobResult = document.getElementById("job-result")!;
  private pickToast = document.getElementById("pick-toast")!;

  private selectedOsmId: string | null = null;
  private selectedLabel = "";
  private userLat: number | null = null;
  private userLon: number | null = null;
  private compassHeading: number | null = null;
  private pickMode = false;

  constructor(private deps: CaptureControllerDeps) {
    this.bindEvents();
    this.listenCompass();
  }

  private bindEvents(): void {
    document.getElementById("open-capture-btn")?.addEventListener("click", () => this.open());
    document.getElementById("close-capture-btn")?.addEventListener("click", () => this.close());
    document.getElementById("btn-locate")?.addEventListener("click", () => this.locateUser());
    document.getElementById("btn-pick-map")?.addEventListener("click", () => this.setPickMode(true));
    document.getElementById("cancel-pick-btn")?.addEventListener("click", () => this.setPickMode(false));

    this.mediaInput.addEventListener("change", () => {
      const file = this.mediaInput.files?.[0];
      if (file) {
        const sizeMb = (file.size / (1024 * 1024)).toFixed(1);
        this.mediaLabel.textContent = `Выбран файл: ${file.name} (${sizeMb} МБ)`;
      } else {
        this.mediaLabel.textContent = "Снять на камеру или выбрать файл";
      }
      this.syncSubmitEnabled();
    });

    this.form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      void this.handleSubmit();
    });
  }

  private listenCompass(): void {
    if (typeof window === "undefined") return;
    window.addEventListener("deviceorientation", (ev) => {
      const anyEv = ev as DeviceOrientationEvent & { webkitCompassHeading?: number };
      if (typeof anyEv.webkitCompassHeading === "number") {
        this.compassHeading = Math.round(anyEv.webkitCompassHeading);
      } else if (typeof ev.alpha === "number") {
        this.compassHeading = Math.round((360 - ev.alpha) % 360);
      }
    });
  }

  open(preselected?: BuildingProps): void {
    this.deps.onOpenView?.();
    this.drawer.classList.remove("hidden");
    this.setPickMode(false);
    if (preselected) {
      this.setSelectedBuilding(preselected.osm_id, preselected.display_name || preselected.osm_id);
    }
  }

  close(notify = true): void {
    this.drawer.classList.add("hidden");
    this.setPickMode(false);
    if (notify) this.deps.onCloseView?.();
  }

  isPickMode(): boolean {
    return this.pickMode;
  }

  setPickMode(active: boolean): void {
    this.pickMode = active;
    this.deps.onPickModeChange(active);
    this.pickToast.classList.toggle("hidden", !active);
  }

  handleMapPickedBuilding(props: BuildingProps): void {
    this.setPickMode(false);
    this.deps.onOpenView?.();
    this.drawer.classList.remove("hidden");
    this.setSelectedBuilding(props.osm_id, props.display_name || props.address || props.osm_id);
    this.geoStatus.textContent = "Дом выбран вручную на карте — погрешность GPS исключена.";
  }

  setSelectedBuilding(osmId: string, label: string): void {
    this.selectedOsmId = osmId;
    this.selectedLabel = label;
    this.selectedTargetEl.classList.remove("hidden");
      this.selectedTargetEl.innerHTML = `
      <div>
        <div class="target-kicker">Выбранный дом</div>
        <strong>${this.escape(label)}</strong>
        <span class="muted mono-text"> · ${this.escape(osmId)}</span>
      </div>
      <span class="badge-ok">Привязан</span>
    `;
    this.syncSubmitEnabled();
  }

  private syncSubmitEnabled(): void {
    const hasFile = Boolean(this.mediaInput.files?.[0]);
    const hasTarget = Boolean(this.selectedOsmId || (this.userLat !== null && this.userLon !== null));
    this.submitBtn.disabled = !(hasFile && hasTarget);
  }

  private async locateUser(): Promise<void> {
    if (!navigator.geolocation) {
      this.geoStatus.textContent = "Геолокация не поддерживается браузером — выбери дом тапом на карте.";
      return;
    }
    this.geoStatus.textContent = "Определяем GPS-позицию и ближайшие дома...";
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        const lat = pos.coords.latitude;
        const lon = pos.coords.longitude;
        this.userLat = lat;
        this.userLon = lon;
        this.deps.onUserLocation(lon, lat);

        try {
          const candidates = await fetchNearestBuildings(lat, lon, this.compassHeading);
          const compassText =
            this.compassHeading !== null ? ` · компас ${this.compassHeading}°` : "";
          this.geoStatus.textContent = `GPS: ${lat.toFixed(5)}, ${lon.toFixed(5)} (±${Math.round(
            pos.coords.accuracy
          )} м${compassText}). Подтверди нужный дом:`;
          this.renderNearest(candidates);
          if (candidates[0] && candidates[0].distance_m < 350) {
            this.setSelectedBuilding(candidates[0].osm_id, candidates[0].label);
            this.deps.onSelectBuilding(candidates[0].osm_id, true);
          } else {
            this.geoStatus.textContent += " Вы далеко от квадрата Левого берега — можно выбрать дом прямо на карте.";
          }
        } catch (err) {
          this.geoStatus.textContent = `Ошибка подбора зданий: ${String(err)}`;
        }
      },
      (err) => {
        this.geoStatus.textContent = `GPS недоступен (${err.message}). Нажми «Выбрать тапом на карте».`;
      },
      { enableHighAccuracy: true, timeout: 10000 }
    );
  }

  private renderNearest(items: NearestCandidate[]): void {
    this.nearestList.innerHTML = "";
    for (const c of items.slice(0, 4)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "nearest-item";
      btn.innerHTML = `
        <span><strong>${this.escape(c.label)}</strong></span>
        <span class="muted mono-text">${c.distance_m} м · ${c.is_digitized ? "3D" : "OSM"}</span>
      `;
      btn.addEventListener("click", () => {
        this.setSelectedBuilding(c.osm_id, c.label);
        this.deps.onSelectBuilding(c.osm_id, true);
      });
      this.nearestList.appendChild(btn);
    }
  }

  private async handleSubmit(): Promise<void> {
    const file = this.mediaInput.files?.[0];
    if (!file) return;

    this.submitBtn.disabled = true;
    this.jobBox.classList.remove("hidden");
    this.jobResult.classList.add("hidden");
    this.jobStage.textContent = "Загружаем файл на сервер...";
    this.jobPct.textContent = "5%";
    this.jobBar.style.width = "5%";

    try {
      const initial = await submitCapture({
        file,
        osm_id: this.selectedOsmId,
        lat: this.userLat,
        lon: this.userLon,
        heading: this.compassHeading,
        contributor: this.contributorInput.value.trim() || "Житель Астаны",
        note: this.noteInput.value.trim() || undefined,
      });

      await this.pollJob(initial.job_id);
    } catch (err) {
      this.jobStage.textContent = `Ошибка: ${err instanceof Error ? err.message : String(err)}`;
      this.submitBtn.disabled = false;
    }
  }

  private async pollJob(jobId: string): Promise<void> {
    for (let attempt = 0; attempt < 180; attempt++) {
      const job = await fetchJob(jobId);
      this.jobStage.textContent = job.stage_label;
      this.jobPct.textContent = `${job.progress}%`;
      this.jobBar.style.width = `${job.progress}%`;

      if (job.status === "done") {
        await this.deps.onCaptureDone(job);
        this.renderSuccess(job);
        this.submitBtn.disabled = false;
        return;
      }
      if (job.status === "pending_review") {
        this.renderPendingOrRejected(job, false);
        this.submitBtn.disabled = false;
        return;
      }
      if (job.status === "rejected") {
        this.renderPendingOrRejected(job, true);
        this.submitBtn.disabled = false;
        return;
      }
      if (job.status === "failed") {
        this.jobStage.textContent = `Ошибка воркера: ${job.error || "неизвестно"}`;
        this.submitBtn.disabled = false;
        return;
      }
      await new Promise((r) => setTimeout(r, 450));
    }
    this.jobStage.textContent = "Таймаут ожидания задачи";
    this.submitBtn.disabled = false;
  }

  private renderSuccess(job: CaptureJobStatus): void {
    const p = job.passport;
    this.jobResult.classList.remove("hidden");
    this.jobResult.innerHTML = `
      <div class="success-banner">
        <strong>Дом обновлён в 3D</strong>
        <p class="muted">${this.escape(p?.meta.summary_ru || "Паспорт сохранён и применён к карте.")}</p>
        <div class="swatch-row">
          <span class="swatch-chip"><i style="background:${p?.facade.primary_color || "#ccc"}"></i>${p?.facade.primary_color || ""}</span>
          <span class="swatch-chip"><i style="background:${p?.facade.accent_color || "#666"}"></i>Акцент</span>
          <span class="swatch-chip">${p?.levels || "?"} эт. · ${p?.facade.material || ""}</span>
        </div>
        ${
          job.card_url
            ? `<div class="two-col">
                <button id="open-generated-card" class="btn-primary btn-sm" type="button">Карточка «Было → Стало»</button>
                <a class="btn-secondary btn-sm" href="${job.card_url}" download="opengiskz-${job.job_id}.png">Скачать PNG</a>
               </div>`
            : ""
        }
      </div>
    `;

    if (job.card_url) {
      document.getElementById("open-generated-card")?.addEventListener("click", () => {
        this.deps.onOpenCardModal(job.card_url!);
      });
    }
  }

  private renderPendingOrRejected(job: CaptureJobStatus, isRejected: boolean): void {
    const reasons = job.validation?.reasons?.length
      ? job.validation.reasons.map((r) => `<li>${this.escape(r)}</li>`).join("")
      : `<li>${this.escape(job.error || job.stage_label)}</li>`;
    this.jobResult.classList.remove("hidden");
    this.jobResult.innerHTML = `
      <div class="success-banner">
        <strong>${
          isRejected
            ? "Отклонено открытым анти-фейк валидатором"
            : "Отправлено на проверку комьюнити (pending_review)"
        }</strong>
        <p class="muted">Протокол: ${this.escape(job.validation?.validator_version || "v1.0")}</p>
        <ul class="muted" style="margin:0;padding-left:18px;">${reasons}</ul>
      </div>
    `;
  }

  private escape(s: string): string {
    return s.replace(/[&<>"']/g, (ch) => {
      const map: Record<string, string> = {
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      };
      return map[ch] || ch;
    });
  }
}
