import { useEffect, useEffectEvent, useRef } from 'react';
import { api, ApiError } from './api';
import {
  extractPastedAttachmentFiles,
  isSupportedDrawing,
  MAX_ATTACHMENTS,
  MAX_FILE_BYTES,
} from './attachmentClipboard';

export {
  extractPastedAttachmentFiles,
  fileExt,
  isEditablePasteTarget,
  isSupportedDrawing,
  MAX_ATTACHMENTS,
  MAX_FILE_BYTES,
} from './attachmentClipboard';

export function useAttachmentPaste(onFiles: ((files: File[]) => void) | null) {
  const inputRef = useRef<HTMLInputElement>(null);
  const handlePaste = useEffectEvent((event: ClipboardEvent) => {
    const input = inputRef.current;
    const clipboard = event.clipboardData;
    if (!input || !onFiles || event.defaultPrevented || !clipboard) return;

    // The detail drawer stays mounted underneath the preview and its native revision dialog.
    const modal = document.querySelector('dialog:modal') ?? Array.from(document.querySelectorAll('[aria-modal="true"]')).at(-1);
    if (modal && !modal.contains(input)) return;

    const files = extractPastedAttachmentFiles(clipboard, event.target);
    if (!files.length) return;
    event.preventDefault();
    onFiles(files);
  });

  useEffect(() => {
    const onPaste = (event: ClipboardEvent) => handlePaste(event);
    document.addEventListener('paste', onPaste);
    return () => document.removeEventListener('paste', onPaste);
  }, []);

  return inputRef;
}

export async function uploadTaskAttachments(taskId: number, files: File[], currentCount: number, note: string) {
  const errors: string[] = [];
  let uploaded = 0;
  for (const [index, file] of files.entries()) {
    if (currentCount + uploaded >= MAX_ATTACHMENTS) {
      errors.push(`单份图纸最多上传 ${MAX_ATTACHMENTS} 个补充附件（已忽略多余文件）`);
      break;
    }
    if (!isSupportedDrawing(file)) {
      errors.push(`不支持的附件格式：${file.name}（仅支持 PDF / PNG / JPG / WEBP）`);
      continue;
    }
    if (file.size > MAX_FILE_BYTES) {
      errors.push(`单个补充附件不能超过 32 MiB：${file.name}`);
      continue;
    }
    const body = new FormData();
    body.append('file', file);
    if (!uploaded && note.trim()) body.append('note', note.trim());
    try {
      await api(`/tasks/${taskId}/attachments`, { method: 'POST', body });
      uploaded++;
    } catch (err) {
      errors.push(`${file.name}：${(err as Error).message || '上传补充附件失败'}`);
      if (!(err instanceof ApiError) || ![413, 422].includes(err.status)) {
        if (index < files.length - 1) errors.push('已停止上传剩余附件');
        break;
      }
    }
  }
  return { uploaded, error: errors.join('；') };
}
