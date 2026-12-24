"use client";
import L from "leaflet";
import { useEffect, useRef } from "react";
import type { FeedEvent, MapData } from "@/lib/api";

const LEVEL = { CRITICAL: "#ff5a5f", HIGH: "#e9b44c", MEDIUM: "#e9b44c", LOW: "#2b2b2e" };
const esc = (s: unknown) => String(s).replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);

export default function LiveMap({ data, events, focus }: { data: MapData | null; events: FeedEvent[]; focus: string }) {
  const el = useRef<HTMLDivElement>(null), map = useRef<L.Map>(null), base = useRef<L.LayerGroup>(null), fx = useRef<L.LayerGroup>(null), seen = useRef(-1);

  useEffect(() => {
    const m = L.map(el.current!, { zoomControl: false, preferCanvas: false, zoomSnap: 0.5 }).setView([18, 78], 5);
    m.attributionControl.setPrefix("Map data: Natural Earth");
    L.control.zoom({ position: "topright" }).addTo(m);
    // Our own land shape (Natural Earth, public domain) and place names: no API key, no outside service,
    // works offline. Coastline only, no borders.
    m.createPane("land").style.zIndex = "150";
    fetch("/land.json").then((r) => r.json()).then((g) => { if (map.current === m) L.geoJSON(g, { pane: "land", interactive: false, style: { color: "#3a3a3e", weight: 1, fillColor: "#121213", fillOpacity: 1 } }).addTo(m); }).catch(() => {});
    const zoomed = () => el.current?.classList.toggle("near", m.getZoom() >= 6);
    m.on("zoomend", zoomed);
    const ro = new ResizeObserver(() => m.invalidateSize({ pan: false }));
    ro.observe(el.current!);
    map.current = m; base.current = L.layerGroup().addTo(m); fx.current = L.layerGroup().addTo(m);
    return () => { ro.disconnect(); map.current = null; m.remove(); };
  }, []);

  useEffect(() => {
    const g = base.current;
    if (!g || !data) return;
    g.clearLayers();
    for (const d of data.districts) L.marker([d.lat, d.lon], { interactive: false, icon: L.divIcon({ className: "place", html: esc(d.name), iconSize: [140, 16], iconAnchor: [70, -14] }) }).addTo(g);
    for (const d of data.districts) if (d.level !== "LOW")
      L.circle([d.lat, d.lon], { radius: 26000, color: LEVEL[d.level], weight: 1, dashArray: d.level === "CRITICAL" ? undefined : "4 4", className: d.level === "CRITICAL" ? "alert-pulse" : "", fillOpacity: d.level === "CRITICAL" ? 0.16 : 0.07 })
        .bindTooltip(`<b>${esc(d.name)}</b><br>${esc(d.note ?? `${d.grp} red cells: ${d.days_cover} days of cover`)}<br>${d.level.toLowerCase()} shortage level`).addTo(g);
    for (const b of data.banks)
      L.circleMarker([b.lat, b.lon], { radius: 3 + Math.sqrt(b.available) / 7, weight: 1, color: b.is_operational ? "#55c08f" : "#a3a09a", fillOpacity: b.is_operational ? 0.55 : 0 })
        .bindTooltip(`<b>${esc(b.name)}</b><br>${b.is_operational ? `${b.available} units available` : "Not operational"}`).addTo(g);
  }, [data]);

  useEffect(() => {
    const m = map.current;
    if (!m || !data) return;
    const pts = (data.banks.length ? data.banks : (data.districts as { state?: string; lat: number; lon: number }[])).filter((b) => !focus || b.state === focus).map((b) => [b.lat, b.lon] as [number, number]);
    if (pts.length) m.flyToBounds(L.latLngBounds(pts), { padding: [40, 40], duration: 0.8 });
  }, [focus, !data]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const g = fx.current;
    if (!g) return;
    if (seen.current < 0) { seen.current = events[0]?.id ?? 0; return; }
    const fresh = events.filter((e) => e.id > seen.current).reverse();
    if (events[0]) seen.current = Math.max(seen.current, events[0].id);
    for (const e of fresh.slice(-60)) {
      const p = e.payload, add = (l: L.Path, ms: number) => { l.addTo(g); setTimeout(() => g.removeLayer(l), ms); };
      if (e.event_type === "RequestCreated" && p.lat) add(L.circleMarker([p.lat, p.lon], { radius: 9, weight: 2, color: "#f4f0e8", fill: false, className: "ring" }), 1700);
      if (e.event_type === "RequestUnmet" && p.lat) add(L.circleMarker([p.lat, p.lon], { radius: 7, weight: 2, color: "#ff5a5f", fillOpacity: 0.7 }), 15000);
      if (e.event_type === "UnitsReserved" && p.bank_lat) {
        const from = L.latLng(p.bank_lat, p.bank_lon), to = L.latLng(p.lat, p.lon), calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
        const line = L.polyline([from, calm ? to : from], { color: "#f4f0e8", weight: 1.5, opacity: 0.75 }), drop = L.circleMarker(from, { radius: 4, weight: 0, fillColor: "#ff5a5f", fillOpacity: 1 });
        add(line, 4200); add(drop, 4200);
        // Leaflet redraws paths on zoom, so move real coordinates instead of animating the SVG.
        const t0 = performance.now(), step = (t: number) => {
          if (!g.hasLayer(line)) return;
          const e = t - t0, k = Math.min(1, e / 1100), s = calm ? 1 : k * k * (3 - 2 * k), at = L.latLng(from.lat + (to.lat - from.lat) * s, from.lng + (to.lng - from.lng) * s);
          drop.setLatLng(at); line.setLatLngs([from, at]);
          if (e > 3200) line.setStyle({ opacity: Math.max(0, 0.75 * (1 - (e - 3200) / 900)) });
          if (e < 4200) requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
      }
    }
  }, [events]);

  return <div ref={el} className="size-full min-h-[380px]" role="region" aria-label="Map of blood banks, shortages and live requests" />;
}
