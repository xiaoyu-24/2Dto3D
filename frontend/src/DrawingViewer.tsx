import { useCallback, useEffect, useRef, useState } from 'react';

export type DrawingImageItem = {
  key: string;
  label: string;
  shortLabel: string;
  kind: 'page' | 'zoom' | 'attachment';
  url: string;
};

export type DrawingHighlight = {
  id: string;
  page: number;
  bbox: [number, number, number, number];
  confidence: 'vector_calibrated' | 'low_confidence_vision' | string;
  label: string;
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
  activeHighlight = null,
  theme = 'light',
  className = '',
}: {
  items: DrawingImageItem[];
  activeKey: string;
  onSelect: (key: string) => void;
  activeHighlight?: DrawingHighlight | null;
  theme?: 'light' | 'dark';
  className?: string;
}) {
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);
  const loadedSrcRef = useRef<string>('');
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

  const focusHighlightBox = useCallback((hl: DrawingHighlight, rot: number) => {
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
    const fitScale = clampZoom(Math.min((cw - 16) / effW, (ch - 16) / effH));
    const [x0, y0, x1, y1] = hl.bbox;
    const bw = Math.max(16, (x1 - x0) * nw);
    const bh = Math.max(16, (y1 - y0) * nh);
    const contextFit = Math.min((cw * 0.36) / bw, (ch * 0.36) / bh);
    const minFocus = Math.min(3.0, fitScale * 1.35);
    const targetScale = clampZoom(Math.min(3.0, Math.max(minFocus, contextFit)));

    const dx = ((x0 + x1) / 2 - 0.5) * nw;
    const dy = ((y0 + y1) / 2 - 0.5) * nh;
    const normRot = ((rot % 360) + 360) % 360;
    let rx = dx;
    let ry = dy;
    if (normRot === 90) {
      rx = -dy;
      ry = dx;
    } else if (normRot === 180) {
      rx = -dx;
      ry = -dy;
    } else if (normRot === 270) {
      rx = dy;
      ry = -dx;
    }
    setImgSize({ w: nw, h: nh });
    setScale(targetScale);
    setCx(cw / 2 - rx * targetScale);
    setCy(ch / 2 - ry * targetScale);
    setIsFitMode(false);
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

  const highlightMatchesPage = Boolean(
    activeHighlight && activeItem && activeItem.key === `page-${activeHighlight.page}`,
  );

  useEffect(() => {
    if (!activeHighlight || !highlightMatchesPage) return;
    const img = imgRef.current;
    if (img && img.complete && img.naturalWidth > 0 && loadedSrcRef.current === imgSrc) {
      focusHighlightBox(activeHighlight, rotation);
    }
  }, [activeHighlight, highlightMatchesPage, imgSrc, rotation, focusHighlightBox]);

  const handleImageLoad = useCallback(() => {
    loadedSrcRef.current = imgSrc;
    if (activeHighlight && activeItem && activeItem.key === `page-${activeHighlight.page}`) {
      focusHighlightBox(activeHighlight, 0);
    } else {
      fitWithRotation(rotation);
    }
  }, [imgSrc, activeHighlight, activeItem, focusHighlightBox, fitWithRotation, rotation]);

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
            className={`dv-thumb ${activeItem.key === item.key ? 'is-active' : ''} ${item.kind === 'attachment' ? 'is-attachment' : ''}`}
            data-image-key={item.key}
            data-image-kind={item.kind}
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
          <div
            className="dv-stage-layer"
            style={{
              width: imgSize.w ? `${imgSize.w}px` : undefined,
              height: imgSize.h ? `${imgSize.h}px` : undefined,
              transform: `translate(${translateX}px, ${translateY}px) scale(${scale}) rotate(${rotation}deg)`,
              transformOrigin: 'center center',
            }}
          >
            <img
              ref={imgRef}
              className="dv-img"
              src={imgSrc}
              alt={activeItem.label}
              draggable={false}
              onLoad={handleImageLoad}
            />
            {highlightMatchesPage && activeHighlight && imgSize.w > 0 && imgSize.h > 0 && (
              <div
                className={`dv-bbox-overlay ${
                  activeHighlight.confidence === 'vector_calibrated' ? 'is-vector' : 'is-vision'
                }`}
                data-testid="drawing-bbox-overlay"
                data-confidence={activeHighlight.confidence}
                data-highlight-id={activeHighlight.id}
                style={{
                  left: `${activeHighlight.bbox[0] * 100}%`,
                  top: `${activeHighlight.bbox[1] * 100}%`,
                  width: `${Math.max(0.005, activeHighlight.bbox[2] - activeHighlight.bbox[0]) * 100}%`,
                  height: `${Math.max(0.005, activeHighlight.bbox[3] - activeHighlight.bbox[1]) * 100}%`,
                }}
              >
                <span className="dv-bbox-tag">
                  {activeHighlight.label} · {activeHighlight.confidence === 'vector_calibrated' ? '矢量精准' : '视觉估测'}
                </span>
              </div>
            )}
          </div>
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
