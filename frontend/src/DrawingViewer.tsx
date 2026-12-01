import { useCallback, useEffect, useRef, useState } from 'react';

export type DrawingImageItem = {
  key: string;
  label: string;
  shortLabel: string;
  kind: 'page' | 'zoom';
  url: string;
};

const MIN_ZOOM = 0.25;
const MAX_ZOOM = 8;

function clampZoom(z: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, z));
}

export function DrawingViewer({
  items,
  activeKey,
  onSelect,
  theme = 'light',
  className = '',
}: {
  items: DrawingImageItem[];
  activeKey: string;
  onSelect: (key: string) => void;
  theme?: 'light' | 'dark';
  className?: string;
}) {
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);
  const dragRef = useRef<{ active: boolean; startX: number; startY: number; origCx: number; origCy: number }>({
    active: false,
    startX: 0,
    startY: 0,
    origCx: 0,
    origCy: 0,
  });

  const [scale, setScale] = useState(1);
  const [cx, setCx] = useState(0);
  const [cy, setCy] = useState(0);
  const [imgSize, setImgSize] = useState<{ w: number; h: number }>({ w: 0, h: 0 });
  const [rotation, setRotation] = useState(0);
  const [isFitMode, setIsFitMode] = useState(true);
  const [dragging, setDragging] = useState(false);

  const activeItem = items.find((item) => item.key === activeKey) || items[0] || null;
  const imgSrc = activeItem?.url ?? '';

  const fitWithRotation = useCallback((rot: number) => {
    const box = canvasRef.current;
    const img = imgRef.current;
    if (!box || !img || !img.naturalWidth || !img.naturalHeight) return;
    const cw = box.clientWidth;
    const ch = box.clientHeight;
    if (!cw || !ch) return;
    const nw = img.naturalWidth;
    const nh = img.naturalHeight;
    const effW = rot % 180 === 0 ? nw : nh;
    const effH = rot % 180 === 0 ? nh : nw;
    const nextScale = clampZoom(Math.min((cw - 16) / effW, (ch - 16) / effH));
    setImgSize({ w: nw, h: nh });
    setScale(nextScale);
    setCx(cw / 2);
    setCy(ch / 2);
    setIsFitMode(true);
  }, []);

  const fitToWindow = useCallback(() => {
    fitWithRotation(rotation);
  }, [fitWithRotation, rotation]);

  const zoomToOne = useCallback(
    (anchorX?: number, anchorY?: number) => {
      const box = canvasRef.current;
      const img = imgRef.current;
      if (!box || !img || !img.naturalWidth || !img.naturalHeight) {
        setScale(1);
        setIsFitMode(false);
        return;
      }
      const cw = box.clientWidth;
      const ch = box.clientHeight;
      if (anchorX !== undefined && anchorY !== undefined && scale > 0) {
        const ratio = 1 / scale;
        setCx(anchorX - (anchorX - cx) * ratio);
        setCy(anchorY - (anchorY - cy) * ratio);
      } else {
        setCx(cw / 2);
        setCy(ch / 2);
      }
      setScale(1);
      setIsFitMode(false);
    },
    [scale, cx, cy],
  );

  const zoomBy = useCallback((factor: number, anchorX?: number, anchorY?: number) => {
    const box = canvasRef.current;
    if (!box) return;
    const rect = box.getBoundingClientRect();
    const mx = anchorX ?? rect.width / 2;
    const my = anchorY ?? rect.height / 2;
    setScale((prev) => {
      const next = clampZoom(prev * factor);
      if (next === prev) return prev;
      const ratio = next / prev;
      setCx((curCx) => mx - (mx - curCx) * ratio);
      setCy((curCy) => my - (my - curCy) * ratio);
      setIsFitMode(false);
      return next;
    });
  }, []);

  const rotateBy = useCallback(
    (delta: number) => {
      const nextRot = (rotation + delta + 360) % 360;
      setRotation(nextRot);
      fitWithRotation(nextRot);
    },
    [rotation, fitWithRotation],
  );

  useEffect(() => {
    setRotation(0);
    setIsFitMode(true);
  }, [imgSrc]);

  useEffect(() => {
    const el = canvasRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
      zoomBy(factor, mx, my);
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [zoomBy]);

  useEffect(() => {
    const el = canvasRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => {
      if (isFitMode) {
        fitWithRotation(rotation);
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [isFitMode, rotation, fitWithRotation]);

  if (!activeItem) return null;

  const translateX = cx - imgSize.w / 2;
  const translateY = cy - imgSize.h / 2;

  return (
    <div className={`drawing-viewer ${theme === 'dark' ? 'is-dark' : ''} ${className}`.trim()}>
      <div className="dv-thumbs" aria-label="图纸页面与局部图">
        {items.map((item) => (
          <button
            key={item.key}
            type="button"
            className={`dv-thumb ${activeItem.key === item.key ? 'is-active' : ''}`}
            title={item.label}
            aria-pressed={activeItem.key === item.key}
            onClick={() => onSelect(item.key)}
          >
            <img src={item.url} alt={item.label} loading="lazy" />
            <span className="dv-thumb-label mono">{item.shortLabel}</span>
          </button>
        ))}
      </div>

      <div className="dv-stage">
        <div className="dv-toolbar">
          <div className="dv-toolbar-group">
            <button
              type="button"
              className={`secondary btn-sm ${isFitMode ? 'is-active-tool' : ''}`}
              onClick={fitToWindow}
            >
              适应
            </button>
            <button
              type="button"
              className={`secondary btn-sm ${!isFitMode && Math.abs(scale - 1) < 0.01 ? 'is-active-tool' : ''}`}
              onClick={() => zoomToOne()}
            >
              1:1
            </button>
            <button type="button" className="secondary btn-sm" aria-label="缩小" title="缩小" onClick={() => zoomBy(0.8)}>
              −
            </button>
            <button type="button" className="secondary btn-sm" aria-label="放大" title="放大" onClick={() => zoomBy(1.25)}>
              +
            </button>
            <button
              type="button"
              className="secondary btn-sm"
              aria-label="逆时针旋转 90°"
              title="逆时针旋转 90°"
              onClick={() => rotateBy(-90)}
            >
              ↺
            </button>
            <button
              type="button"
              className="secondary btn-sm"
              aria-label="顺时针旋转 90°"
              title="顺时针旋转 90°"
              onClick={() => rotateBy(90)}
            >
              ↻
            </button>
          </div>
          <a className="action-chip" href={imgSrc} target="_blank" rel="noreferrer">
            新标签打开
          </a>
        </div>

        <div
          ref={canvasRef}
          className={`dv-canvas ${dragging ? 'is-dragging' : ''}`}
          onPointerDown={(e) => {
            if (e.button !== 0) return;
            e.currentTarget.setPointerCapture(e.pointerId);
            dragRef.current = {
              active: true,
              startX: e.clientX,
              startY: e.clientY,
              origCx: cx,
              origCy: cy,
            };
            setDragging(true);
          }}
          onPointerMove={(e) => {
            if (!dragRef.current.active) return;
            const dx = e.clientX - dragRef.current.startX;
            const dy = e.clientY - dragRef.current.startY;
            setCx(dragRef.current.origCx + dx);
            setCy(dragRef.current.origCy + dy);
            setIsFitMode(false);
          }}
          onPointerUp={(e) => {
            if (!dragRef.current.active) return;
            dragRef.current.active = false;
            setDragging(false);
            if (e.currentTarget.hasPointerCapture(e.pointerId)) {
              e.currentTarget.releasePointerCapture(e.pointerId);
            }
          }}
          onPointerCancel={() => {
            dragRef.current.active = false;
            setDragging(false);
          }}
          onDoubleClick={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            if (isFitMode) {
              zoomToOne(e.clientX - rect.left, e.clientY - rect.top);
            } else {
              fitToWindow();
            }
          }}
        >
          <img
            ref={imgRef}
            className="dv-img"
            src={imgSrc}
            alt={activeItem.label}
            draggable={false}
            onLoad={() => fitWithRotation(rotation)}
            style={{
              transform: `translate(${translateX}px, ${translateY}px) scale(${scale}) rotate(${rotation}deg)`,
              transformOrigin: 'center center',
            }}
          />
        </div>

        <div className="dv-foot">
          <span className="num mono">
            {Math.round(scale * 100)}%{rotation ? ` · ${rotation}°` : ''}
          </span>
          <span>{activeItem.label} · 滚轮缩放 / 拖拽平移 / 双击切换</span>
        </div>
      </div>
    </div>
  );
}
