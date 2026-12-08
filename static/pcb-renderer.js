/**
 * Interactive 2D PCB Canvas Renderer
 * Supports Edge.Cuts, F.Cu, B.Cu, Pads & Drills, Silkscreen, Vias, Zoom/Pan, and Hover/Click Inspection.
 */
export class PCBViewer {
  constructor(canvas, options = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.interactive = options.interactive !== false;
    this.onSelectComponent = options.onSelectComponent || (() => {});
    this.data = null;
    this.layers = {
      grid: true,
      edge: true,
      fcu: true,
      bcu: true,
      pads: true,
      silk: true,
    };
    this.zoom = 1.0;
    this.panX = 0;
    this.panY = 0;
    this.selectedRef = null;
    this.hoverRef = null;
    this._dragging = false;
    this._dragStart = { x: 0, y: 0 };

    if (this.interactive) {
      this._bindEvents();
    }
    this._resizeObserver = new ResizeObserver(() => this.render());
    this._resizeObserver.observe(this.canvas);
  }

  setData(pcbData) {
    this.data = pcbData;
    this.selectedRef = null;
    this.hoverRef = null;
    this.resetView();
  }

  setLayer(name, visible) {
    this.layers[name] = visible;
    this.render();
  }

  resetView() {
    this.zoom = 1.0;
    this.panX = 0;
    this.panY = 0;
    this.render();
  }

  zoomBy(factor) {
    this.zoom = Math.max(0.4, Math.min(6.0, this.zoom * factor));
    this.render();
  }

  _getTransform() {
    const rect = this.canvas.getBoundingClientRect();
    const w = rect.width || 600;
    const h = rect.height || 360;
    const board = (this.data && this.data.board) || { width_mm: 60, height_mm: 40 };
    const bw = Math.max(10, board.width_mm || 60);
    const bh = Math.max(10, board.height_mm || 40);
    const pad = 28;
    const baseScale = Math.min((w - pad * 2) / bw, (h - pad * 2) / bh);
    const scale = baseScale * this.zoom;
    const ox = (w - bw * scale) / 2 + this.panX;
    const oy = (h - bh * scale) / 2 + this.panY;
    return { w, h, bw, bh, scale, ox, oy };
  }

  _screenToBoard(sx, sy) {
    const t = this._getTransform();
    return {
      x: (sx - t.ox) / t.scale,
      y: (sy - t.oy) / t.scale,
    };
  }

  _findComponentAt(bx, by) {
    if (!this.data || !this.data.components) return null;
    for (let i = this.data.components.length - 1; i >= 0; i--) {
      const c = this.data.components[i];
      const hw = Math.max(2.6, (c.w || 4) / 2 + 1.0);
      const hh = Math.max(2.0, (c.h || 4) / 2 + 1.0);
      if (bx >= c.x - hw && bx <= c.x + hw && by >= c.y - hh && by <= c.y + hh) {
        return c;
      }
    }
    return null;
  }

  _bindEvents() {
    this.canvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      this.zoomBy(e.deltaY < 0 ? 1.14 : 0.88);
    }, { passive: false });

    this.canvas.addEventListener("mousedown", (e) => {
      this._dragging = true;
      this._moved = false;
      this._dragStart = { x: e.clientX, y: e.clientY };
    });

    window.addEventListener("mousemove", (e) => {
      const rect = this.canvas.getBoundingClientRect();
      if (this._dragging) {
        const dx = e.clientX - this._dragStart.x;
        const dy = e.clientY - this._dragStart.y;
        if (Math.abs(dx) > 2 || Math.abs(dy) > 2) this._moved = true;
        this.panX += dx;
        this.panY += dy;
        this._dragStart = { x: e.clientX, y: e.clientY };
        this.render();
        return;
      }
      if (e.target === this.canvas && this.data) {
        const pt = this._screenToBoard(e.clientX - rect.left, e.clientY - rect.top);
        const hit = this._findComponentAt(pt.x, pt.y);
        const nextHover = hit ? hit.ref : null;
        if (nextHover !== this.hoverRef) {
          this.hoverRef = nextHover;
          this.render();
        }
      }
    });

    window.addEventListener("mouseup", (e) => {
      if (!this._dragging) return;
      this._dragging = false;
      if (!this._moved && e.target === this.canvas && this.data) {
        const rect = this.canvas.getBoundingClientRect();
        const pt = this._screenToBoard(e.clientX - rect.left, e.clientY - rect.top);
        const hit = this._findComponentAt(pt.x, pt.y);
        this.selectedRef = hit ? hit.ref : null;
        this.onSelectComponent(hit);
        this.render();
      }
    });
  }

  render() {
    const dpr = window.devicePixelRatio || 1;
    const rect = this.canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    this.canvas.width = Math.round(rect.width * dpr);
    this.canvas.height = Math.round(rect.height * dpr);

    const ctx = this.ctx;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#06090f";
    ctx.fillRect(0, 0, rect.width, rect.height);

    if (!this.data) {
      ctx.fillStyle = "#64748b";
      ctx.font = "13px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("等待加载 PCB 数据或生成测试板设计", rect.width / 2, rect.height / 2);
      return;
    }

    const t = this._getTransform();
    const toX = (bx) => t.ox + bx * t.scale;
    const toY = (by) => t.oy + by * t.scale;

    // 1. Engineering Grid (5mm)
    if (this.layers.grid) {
      ctx.strokeStyle = "rgba(51, 65, 85, 0.35)";
      ctx.lineWidth = 1;
      for (let gx = 0; gx <= t.bw; gx += 5) {
        const sx = toX(gx);
        ctx.beginPath();
        ctx.moveTo(sx, toY(0));
        ctx.lineTo(sx, toY(t.bh));
        ctx.stroke();
      }
      for (let gy = 0; gy <= t.bh; gy += 5) {
        const sy = toY(gy);
        ctx.beginPath();
        ctx.moveTo(toX(0), sy);
        ctx.lineTo(toX(t.bw), sy);
        ctx.stroke();
      }
    }

    // 2. Substrate & Edge.Cuts
    if (this.layers.edge) {
      ctx.fillStyle = "#0e221b";
      ctx.fillRect(toX(0), toY(0), t.bw * t.scale, t.bh * t.scale);
      ctx.strokeStyle = "#f59e0b";
      ctx.lineWidth = 1.8;
      ctx.strokeRect(toX(0), toY(0), t.bw * t.scale, t.bh * t.scale);

      // Dimensions label
      ctx.fillStyle = "#fbbf24";
      ctx.font = "11px monospace";
      ctx.textAlign = "left";
      ctx.fillText(`${t.bw} × ${t.bh} mm`, toX(0) + 4, toY(0) - 6);
    }

    // 3. Copper Traces (B.Cu first, then F.Cu)
    const tracks = this.data.tracks || [];
    for (const layerName of ["B.Cu", "F.Cu"]) {
      if (layerName === "B.Cu" && !this.layers.bcu) continue;
      if (layerName === "F.Cu" && !this.layers.fcu) continue;
      ctx.strokeStyle = layerName === "F.Cu" ? "rgba(239, 68, 68, 0.85)" : "rgba(59, 130, 246, 0.85)";
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      for (const tr of tracks) {
        if ((tr.layer || "F.Cu") !== layerName) continue;
        const pts = tr.points || [];
        if (pts.length < 2) continue;
        ctx.lineWidth = Math.max(1.5, (tr.width || 0.25) * t.scale);
        ctx.beginPath();
        ctx.moveTo(toX(pts[0][0]), toY(pts[0][1]));
        for (let i = 1; i < pts.length; i++) {
          ctx.lineTo(toX(pts[i][0]), toY(pts[i][1]));
        }
        ctx.stroke();
      }
    }

    // 4. Vias
    for (const v of this.data.vias || []) {
      const vx = toX(v.x);
      const vy = toY(v.y);
      ctx.fillStyle = "#eab308";
      ctx.beginPath();
      ctx.arc(vx, vy, Math.max(2.5, 0.45 * t.scale), 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#06090f";
      ctx.beginPath();
      ctx.arc(vx, vy, Math.max(1.2, 0.2 * t.scale), 0, Math.PI * 2);
      ctx.fill();
    }

    // 5. Components, Silkscreen, and Pads
    for (const c of this.data.components || []) {
      const isSelected = c.ref === this.selectedRef;
      const isHovered = c.ref === this.hoverRef;
      const cw = (c.w || (c.ref.startsWith("U") ? 6 : 3.5)) * t.scale;
      const ch = (c.h || (c.ref.startsWith("J") ? 10 : 3.5)) * t.scale;
      const cx = toX(c.x);
      const cy = toY(c.y);

      if (this.layers.silk) {
        ctx.fillStyle = isSelected ? "rgba(59, 130, 246, 0.22)" : (isHovered ? "rgba(255, 255, 255, 0.1)" : "rgba(15, 23, 42, 0.55)");
        ctx.strokeStyle = isSelected ? "#60a5fa" : (isHovered ? "#fef08a" : "#cbd5e1");
        ctx.lineWidth = isSelected || isHovered ? 2 : 1.1;
        ctx.fillRect(cx - cw / 2, cy - ch / 2, cw, ch);
        ctx.strokeRect(cx - cw / 2, cy - ch / 2, cw, ch);

        ctx.fillStyle = isSelected ? "#93c5fd" : "#f8fafc";
        ctx.font = `bold ${Math.max(9, Math.min(13, 1.5 * t.scale))}px monospace`;
        ctx.textAlign = "center";
        ctx.fillText(c.ref, cx, cy - ch / 2 - 4);
      }

      if (this.layers.pads) {
        for (let idx = 0; idx < (c.pins || []).length; idx++) {
          const p = c.pins[idx];
          const px = toX(p.x);
          const py = toY(p.y);
          const pw = Math.max(4, (p.w || 1.2) * t.scale);
          const ph = Math.max(4, (p.h || 1.2) * t.scale);

          if (p.type === "thru_hole") {
            ctx.fillStyle = idx === 0 ? "#f59e0b" : "#fbbf24";
            ctx.fillRect(px - pw / 2, py - ph / 2, pw, ph);
            ctx.fillStyle = "#05080d";
            ctx.beginPath();
            ctx.arc(px, py, Math.max(1.6, Math.min(pw, ph) * 0.28), 0, Math.PI * 2);
            ctx.fill();
          } else {
            ctx.fillStyle = "#ef4444";
            ctx.fillRect(px - pw / 2, py - ph / 2, pw, ph);
          }

          if ((t.scale >= 14 || isSelected || isHovered) && p.net) {
            ctx.fillStyle = isSelected || isHovered ? "#fef08a" : "rgba(226, 232, 240, 0.85)";
            ctx.font = "9px monospace";
            if ((c.pins || []).length > 4 && Math.abs(p.dx || 0) > 0.5) {
              const isLeft = p.dx < 0;
              ctx.textAlign = isLeft ? "right" : "left";
              ctx.fillText(p.net, px + (isLeft ? -pw / 2 - 4 : pw / 2 + 4), py + 3);
            } else {
              ctx.textAlign = "center";
              ctx.fillText(p.net, px, py + ph / 2 + 9);
            }
          }
        }
      }
    }
  }
}
