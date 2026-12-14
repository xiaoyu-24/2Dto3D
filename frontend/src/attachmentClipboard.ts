export const MAX_ATTACHMENTS = 5;
export const MAX_FILE_BYTES = 32 * 1024 * 1024;
const ALLOWED_EXTS = new Set(['pdf', 'png', 'jpg', 'jpeg', 'webp']);
const ALLOWED_MIMES = new Set(['application/pdf', 'image/png', 'image/jpeg', 'image/webp']);
const NON_TEXT_INPUT_TYPES = new Set([
  'button',
  'checkbox',
  'color',
  'file',
  'hidden',
  'image',
  'radio',
  'range',
  'reset',
  'submit',
]);

export function fileExt(name: string): string {
  const idx = name.lastIndexOf('.');
  return idx >= 0 ? name.slice(idx + 1).toLowerCase() : '';
}

export function isSupportedDrawing(file: Pick<File, 'name' | 'type'>): boolean {
  return ALLOWED_EXTS.has(fileExt(file.name)) || ALLOWED_MIMES.has(file.type);
}

type PasteTargetLike = {
  tagName?: unknown;
  type?: unknown;
  isContentEditable?: unknown;
};

export function isEditablePasteTarget(target: unknown): boolean {
  if (!target || typeof target !== 'object') return false;
  const el = target as PasteTargetLike;
  if (el.isContentEditable === true) return true;
  const tag = typeof el.tagName === 'string' ? el.tagName.toUpperCase() : '';
  if (tag === 'TEXTAREA') return true;
  if (tag === 'INPUT') {
    const inputType = typeof el.type === 'string' ? el.type.toLowerCase() : 'text';
    return !NON_TEXT_INPUT_TYPES.has(inputType);
  }
  return false;
}

type ClipboardItemLike = {
  kind: string;
  getAsFile: () => File | null;
};

type ClipboardLike = {
  files: ArrayLike<File>;
  items: Iterable<ClipboardItemLike>;
  getData?: (format: string) => string;
};

export function extractPastedAttachmentFiles(clipboard: ClipboardLike, target: unknown): File[] {
  // Excel/Word rich-text copies put both text/plain and a rendered image on the clipboard.
  // When pasting inside a text input/textarea, keep native text paste instead of hijacking it.
  if (isEditablePasteTarget(target) && Boolean(clipboard.getData?.('text/plain'))) {
    return [];
  }
  const files = Array.from(clipboard.files);
  if (!files.length) {
    for (const item of clipboard.items) {
      const file = item.kind === 'file' ? item.getAsFile() : null;
      if (file) files.push(file);
    }
  }
  return files;
}
